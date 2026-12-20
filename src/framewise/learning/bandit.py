"""M1: context-aware bandit (LinUCB), OFFLINE and SYNTHETIC only. Serves nothing.

No logged propensities exist for Framewise, so every number here comes from the authored, seeded click model
used in L2 (framewise.evals.feedback_eval) and is labelled SYNTHETIC. No real-world or off-policy claim holds
for real traffic.

Per simulated shopper (validation buyers with a band; history = train split only):
  arms     = eligible frames in the shopper's band (no restrictions); every served slate goes through verify_top10
  context  = z(f) = [x(f), x(f) * profile, pop_pct(f)]: x = the 24 interpretable features (learning/features.py),
             profile = mean x over the shopper's TRAIN-split purchases (zeros when cold), pop_pct = popularity percentile
  reaction = common random numbers per (shopper, round, frame, kind): click p = 0.10 + 0.50*match,
             like p = 0.4 if match >= 0.75, dislike p = 0.3 if match <= 0.25. Every policy sees the same draws for the
             same frame, so differences come from which frames a policy shows, not from luck.
  reward   = click + like - dislike for each shown frame (bandits); session learners get the same events.
  regret   = expected clicks of the best possible slate (top 10 by click p in the pool) - expected clicks shown.
Policies: popularity (official list, fixed), LinUCB (alpha grid), epsilon-greedy, additive and pairwise session
learners (session weight 0.5), and a taste-blind control (LinUCB alpha 0.5 fed rewards on random shown frames).
LinUCB/epsilon-greedy are session-scoped (state resets per shopper) with a popularity prior (theta_0 = pop weight 1).

Off-policy: IPS / SNIPS on OUR OWN synthetic logging policy whose propensities we set (0.5 uniform over the official
top 10 + 0.5 uniform over the pool), single-item impressions, against known simulator truth.
"""
from __future__ import annotations

import hashlib
import time
from datetime import datetime, timezone
from typing import Any

import numpy as np

from framewise.config import Config
from framewise.data.adapter import Dataset
from framewise.evals import feedback_eval as fe
from framewise.feedback import ATTRS, session_rank
from framewise.learning.features import FrameEncoder
from framewise.learning.pairwise import PairwiseLearner, pairs_from_events
from framewise.rank.personalized import PersonalizedRanker
from framewise.rank.popularity import GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10

LABEL = "SYNTHETIC"
NOTE = ("Synthetic rewards from an authored click model. No logged propensities exist, so no off-policy or "
        "real-world claim holds for real traffic.")
ALPHAS = (0.1, 0.5, 1.0)
EPSILON = 0.1
LAMBDA = 1.0
ROUNDS = 5
SESSION_W = 0.5
LOG_PER_SHOPPER = 20
LOG_MIX = 0.5                 # logging policy: LOG_MIX uniform over official top-10, rest uniform over the pool
CLIP_W = 50.0


def _seed(*parts) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16], 16)


class LinUCB:
    """Shared-parameter ridge LinUCB over context vectors; Sherman-Morrison updates."""

    def __init__(self, d: int, alpha: float, lam: float = LAMBDA, prior: np.ndarray | None = None):
        if alpha < 0 or lam <= 0:
            raise ValueError("alpha >= 0 and lambda > 0")
        self.alpha, self.Ainv = alpha, np.eye(d) / lam
        self.b = lam * (prior if prior is not None else np.zeros(d))

    @property
    def theta(self) -> np.ndarray:
        return self.Ainv @ self.b

    def ucb(self, Z: np.ndarray) -> np.ndarray:
        mean = Z @ self.theta
        if self.alpha == 0:
            return mean
        return mean + self.alpha * np.sqrt(np.maximum(np.einsum("ij,jk,ik->i", Z, self.Ainv, Z), 0))

    def update(self, z: np.ndarray, r: float) -> None:
        Az = self.Ainv @ z
        self.Ainv -= np.outer(Az, Az) / (1.0 + z @ Az)
        self.b = self.b + r * z


def _slate(scores: np.ndarray, tie: np.ndarray, k: int) -> np.ndarray:
    return np.lexsort((tie, -scores))[:k]


def _reactions(U: np.ndarray, r: int, idx: np.ndarray, p: np.ndarray, m: np.ndarray):
    """Events for shown pool indices `idx` in round r from the common random numbers U[r, kind, pool_index]."""
    click = U[r, 0, idx] < p[idx]
    like = (m[idx] >= fe.LIKE_MIN_MATCH) & (U[r, 1, idx] < fe.LIKE_P)
    dis = (m[idx] <= fe.DISLIKE_MAX_MATCH) & (U[r, 2, idx] < fe.DISLIKE_P)
    return click, like, dis


def evaluate(ds: Dataset, cfg: Config, n: int = 300, seed: int = 20261220, rounds: int = ROUNDS,
             alphas: tuple[float, ...] = ALPHAS, epsilon: float = EPSILON) -> dict[str, Any]:
    t0 = time.perf_counter()
    if not (0 <= epsilon <= 1) or any(a < 0 for a in alphas):
        raise ValueError("epsilon in [0,1], alpha >= 0")
    hist = ds.history_before("validation")
    official = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    chal = PersonalizedRanker(ds.catalog, cfg).fit(hist, ds.shoppers)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    enc = FrameEncoder.fit(ds.catalog)
    attrs_of = ds.catalog.set_index("frame_id")[list(ATTRS)].to_dict("index")
    owned = {s: g["frame_id"].map(official.idx).dropna().astype(int).to_numpy() for s, g in hist.groupby("shopper_id")}
    k = cfg.scoring.top_k
    shoppers = sorted({s for s in ds.split_purchases("validation")["shopper_id"] if ds.shopper_band(s)})[:n]
    policies = ["popularity", *[f"linucb_a{a}" for a in alphas], f"egreedy_e{epsilon}", "additive", "pairwise", "control"]
    rec: dict[str, dict[str, list]] = {pname: {"regret": [], "match": [], "overlap": [], "verified": []} for pname in policies}
    ope_rows: list[dict] = []
    n_used = 0
    with fe._live_feedback_on():
        for sid in shoppers:
            band = ds.shopper_band(sid)
            off = official.rank(band, "x", None).frame_ids
            if len(off) < k:
                continue
            n_used += 1
            cand = np.flatnonzero(official.eligible_mask(band, None))
            pool = [str(x) for x in official.ids[cand]]
            pos = {f: i for i, f in enumerate(pool)}
            taste = fe.simulate_taste([attrs_of[f] for f in pool], fe._rng(seed, sid, "taste"))
            m = np.array([fe.match(attrs_of[f], taste) for f in pool])
            p = fe.CLICK_BASE + fe.CLICK_SLOPE * m
            best = np.sort(p)[::-1][:k].sum()
            pp = official.p0[cand]
            pop_pct = (np.argsort(np.argsort(pp, kind="stable"), kind="stable")) / max(len(pp) - 1, 1)
            tie = official.id_rank[cand]
            X = enc.X[cand]
            prof = enc.X[owned[sid]].mean(axis=0) if sid in owned else np.zeros(X.shape[1])
            Z = np.hstack([X, X * prof, pop_pct[:, None]])
            prior = np.zeros(Z.shape[1]); prior[-1] = 1.0
            U = np.random.default_rng(_seed(seed, sid, "crn")).random((rounds, 3, len(pool)))
            off_set = set(off)

            def log_round(pname, idx):
                ids = [pool[i] for i in idx]
                rec_p = rec[pname]
                rec_p["regret"].append(best - p[idx].sum())
                rec_p["match"].append(m[idx].mean())
                rec_p["overlap"].append(len(set(ids) & off_set) / k)
                rec_p["verified"].append(verify_top10(ids, band, None, snap, top_k=k).passed and len(set(ids)) == k)

            per = {pname: {"regret": [], "match": [], "overlap": [], "verified": []} for pname in policies}
            # popularity: fixed official list
            off_idx = np.array([pos[f] for f in off])
            for pname in policies:
                rec_backup = rec[pname]
                rec[pname] = per[pname]
                if pname == "popularity":
                    for r in range(rounds):
                        log_round(pname, off_idx)
                elif pname.startswith(("linucb", "egreedy")) or pname == "control":
                    alpha = 0.5 if pname == "control" else (float(pname[8:]) if pname.startswith("linucb") else 0.0)
                    bandit = LinUCB(Z.shape[1], alpha, prior=prior)
                    erng = np.random.default_rng(_seed(seed, sid, "eps"))
                    crng = np.random.default_rng(_seed(seed, sid, "control"))
                    for r in range(rounds):
                        idx = _slate(bandit.ucb(Z), tie, k)
                        if pname.startswith("egreedy"):
                            idx = idx.copy()
                            for j in range(k):
                                if erng.random() < epsilon:
                                    rest = np.setdiff1d(np.arange(len(pool)), idx)
                                    if len(rest):
                                        idx[j] = rest[int(erng.integers(len(rest)))]
                        log_round(pname, idx)
                        c, lk, ds_ = _reactions(U, r, idx, p, m)
                        rew = c.astype(float) + lk - ds_
                        if pname == "control":                # same reward values, random shown frames
                            rew = rew[crng.permutation(len(rew))]
                        for j, i in enumerate(idx):
                            bandit.update(Z[i], float(rew[j]))
                else:
                    wts = fe.weights_for(SESSION_W)
                    events: list[tuple[str, str]] = []
                    seen: list[str] = []
                    fn = None
                    for r in range(rounds):
                        ids, _, _ = session_rank(chal, sid, band, None, events, attrs_of, top_k=k, weights=wts,
                                                 session_fn=fn)
                        idx = np.array([pos[f] for f in ids])
                        log_round(pname, idx)
                        c, lk, ds_ = _reactions(U, r, idx, p, m)
                        for j, f in enumerate(ids):
                            if c[j]: events.append(("click", f))
                            if lk[j]: events.append(("like", f))
                            if ds_[j]: events.append(("dislike", f))
                        events = list(dict.fromkeys(events))
                        seen = list(dict.fromkeys(seen + ids))
                        if pname == "pairwise":
                            fn = PairwiseLearner(enc).fit_pairs(pairs_from_events(events, seen)).scores
                rec[pname] = rec_backup
                for key, v in per[pname].items():
                    rec[pname][key].append(v)

            # ---------------- off-policy (our own synthetic logging policy, known propensities)
            lrng = np.random.default_rng(_seed(seed, sid, "log"))
            top10 = set(off_idx.tolist())
            prop = np.array([LOG_MIX * (i in top10) / k + (1 - LOG_MIX) / len(pool) for i in range(len(pool))])
            prof_score = X @ prof + 0.01 * pop_pct
            targets = {"pop_top1": {int(off_idx[0]): 1.0},
                       "profile_top1": {int(_slate(prof_score, tie, 1)[0]) if sid in owned else int(off_idx[0]): 1.0},
                       "uniform_official_top10": {int(i): 1.0 / k for i in off_idx}}
            acts = lrng.choice(len(pool), size=LOG_PER_SHOPPER, p=prop / prop.sum())
            clicks = (lrng.random(LOG_PER_SHOPPER) < p[acts]).astype(float)
            ope_rows.append({"sid": sid, "acts": acts, "clicks": clicks, "prop": prop[acts] / prop.sum(),
                             "targets": targets, "truth": {t: sum(w * p[a] for a, w in pi.items()) for t, pi in targets.items()}})

    def curve(pname):
        R_ = np.array(rec[pname]["regret"])            # (shoppers, rounds)
        M_ = np.array(rec[pname]["match"])
        cum = R_.cumsum(axis=1)
        return {"cum_regret": [round(float(x), 4) for x in cum.mean(axis=0)],
                "cum_regret_final_ci95": fe._boot_ci(cum[:, -1], seed),
                "taste_match": [round(float(x), 4) for x in M_.mean(axis=0)],
                "taste_match_final_ci95": fe._boot_ci(M_[:, -1], seed),
                "overlap_with_official_final": round(float(np.mean(np.array(rec[pname]["overlap"])[:, -1])), 4),
                "verifier_pass_rate": round(float(np.mean(rec[pname]["verified"])), 4)}

    curves = {pname: curve(pname) for pname in policies} if n_used else {}
    ref = "additive"
    paired = {}
    if n_used:
        base = np.array(rec[ref]["regret"]).sum(axis=1)
        for pname in policies:
            if pname != ref:
                d = np.array(rec[pname]["regret"]).sum(axis=1) - base
                paired[f"{pname}_minus_{ref}"] = {"delta_cum_regret": round(float(d.mean()), 4), "ci95": fe._boot_ci(d, seed)}
    return {"label": LABEL, "note": NOTE, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dataset": {"mode": cfg.dataset_mode, "sha256": ds.manifest["dataset_sha256"], "history": "train split only"},
            "seed": seed, "n_shoppers": n_used, "rounds": rounds, "alphas": list(alphas), "epsilon": epsilon,
            "session_weight": SESSION_W, "context_dim": int(Z.shape[1]) if n_used else None,
            "click_model": {"click_p": f"{fe.CLICK_BASE} + {fe.CLICK_SLOPE} * match",
                            "like_p": f"{fe.LIKE_P} if match >= {fe.LIKE_MIN_MATCH}",
                            "dislike_p": f"{fe.DISLIKE_P} if match <= {fe.DISLIKE_MAX_MATCH}"},
            "curves": curves, "paired_cum_regret": paired, "ope": ope(ope_rows, seed),
            "runtime_s": round(time.perf_counter() - t0, 2)}


def ope(rows: list[dict], seed: int, clip: float = CLIP_W) -> dict[str, Any]:
    """IPS / SNIPS per target policy on our own synthetic logs; truth from the simulator (known click p)."""
    if not rows:
        return {}
    out = {"label": LABEL, "logging_policy": f"{LOG_MIX} uniform over official top-10 + {1 - LOG_MIX} uniform over pool",
           "impressions": int(sum(len(r["acts"]) for r in rows)), "clip_weight": clip,
           "note": "valid only for this synthetic logging policy; no real logs exist", "targets": {}}
    for t in rows[0]["targets"]:
        w_all, r_all, wc_all, per_shopper, truth = [], [], [], [], []
        for r in rows:
            pi = r["targets"][t]
            w = np.array([pi.get(int(a), 0.0) for a in r["acts"]]) / r["prop"]
            wc = np.minimum(w, clip)
            w_all.append(w); wc_all.append(wc); r_all.append(r["clicks"])
            per_shopper.append((wc * r["clicks"]).mean())
            truth.append(r["truth"][t])
        w, wc, c = np.concatenate(w_all), np.concatenate(wc_all), np.concatenate(r_all)
        nz = w > 0
        out["targets"][t] = {
            "truth": round(float(np.mean(truth)), 4),
            "ips_clipped": round(float((wc * c).mean()), 4),
            "ips_ci95_by_shopper": fe._boot_ci(np.array(per_shopper), seed),
            "snips": round(float((wc * c).sum() / wc.sum()), 4) if wc.sum() > 0 else None,
            "effective_n": round(float(wc.sum() ** 2 / (wc ** 2).sum()), 1) if (wc ** 2).sum() > 0 else 0.0,
            "matched_impressions": int(nz.sum()),
            "clipped_share_of_nonzero": round(float((w[nz] > clip).mean()), 4) if nz.any() else 0.0}
    return out


def to_markdown(res: dict[str, Any]) -> str:
    L = [f"# Bandit simulation ({res['label']}): offline only, serves nothing", "", res["note"], "",
         f"- dataset {res['dataset']['mode']} sha {res['dataset']['sha256'][:16]}, history = {res['dataset']['history']}; "
         f"seed {res['seed']}; n = {res['n_shoppers']}; {res['rounds']} rounds of 10; context dim {res['context_dim']}; "
         f"runtime {res['runtime_s']} s", "",
         f"| policy ({res['label']}) | cum. regret r1..r{res['rounds']} | final cum. regret [95% CI] | taste-match r1..r{res['rounds']} | "
         "final match [95% CI] | overlap w/ official | verifier |", "|---|---|---|---|---|---|---|"]
    for pname, c in res["curves"].items():
        L.append(f"| {pname} | {' / '.join(f'{x:.2f}' for x in c['cum_regret'])} | {c['cum_regret'][-1]:.3f} {c['cum_regret_final_ci95']} | "
                 f"{' / '.join(f'{x:.3f}' for x in c['taste_match'])} | {c['taste_match'][-1]:.3f} {c['taste_match_final_ci95']} | "
                 f"{c['overlap_with_official_final']} | {c['verifier_pass_rate']:.0%} |")
    L += ["", f"Paired difference in final cumulative regret vs additive ({res['label']}; negative = less regret):", ""]
    for kk, v in res["paired_cum_regret"].items():
        L.append(f"- {kk}: {v['delta_cum_regret']:+.4f} {v['ci95']}")
    o = res["ope"]
    L += ["", f"## Off-policy on our own synthetic logs ({res['label']})", "", f"- {o['logging_policy']}; "
          f"{o['impressions']} impressions; weights clipped at {o['clip_weight']}; {o['note']}", "",
          "| target | truth | IPS (clipped) [95% CI] | SNIPS | effective n | matched impressions | clipped share |",
          "|---|---|---|---|---|---|---|"]
    for t, v in o["targets"].items():
        L.append(f"| {t} | {v['truth']} | {v['ips_clipped']} {v['ips_ci95_by_shopper']} | {v['snips']} | {v['effective_n']} | "
                 f"{v['matched_impressions']} | {v['clipped_share_of_nonzero']} |")
    return "\n".join(L) + "\n"
