"""L1 + L2: seeded multi-round evaluation of session-view learners on SIMULATED clicks.

Everything here is SIMULATED (authored click model from framewise.evals.feedback_eval); no real shopper clicked
anything and no real-world uplift is claimed.

Per simulated shopper (validation buyers with a band; history = train split only):
  round 0: the session view with no feedback is shown (identical for every method).
  round r = 1..R: the shopper reacts to the list shown in round r-1 (common random numbers: the same seeded RNG
  stream per shopper and round for every method), events accumulate (deduplicated per (event, frame), like the
  experiment table), and each method re-orders the session view inside the SAME eligible set.
Methods (same session weight, same pop/history components; only the session component differs):
  additive  current `feedback.session_signal` (likes +, dislikes -, attribute shares)
  wml       winner-minus-loser sum over the pairs derived from the same events
  pairwise  L1 pairwise logistic learner over the same pairs
  control   pairwise learner fed taste-blind events (same types/count, random shown frames)
Round 1 is the L1 comparison (identical events for every method); rounds 1..R form the L2 learning curve.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import numpy as np

from framewise.config import Config
from framewise.data.adapter import Dataset
from framewise.evals import feedback_eval as fe
from framewise.feedback import ATTRS, session_rank
from framewise.learning.features import FrameEncoder
from framewise.learning.pairwise import PairwiseLearner, WinnerMinusLoser, pairs_from_events
from framewise.rank.personalized import PersonalizedRanker
from framewise.rank.popularity import GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10

LABEL = "SIMULATED"
METHODS = ("additive", "wml", "pairwise", "control")
ROUNDS = 5
WEIGHTS = (0.15, 0.50)        # shipped session weight, and the bound (fe.MAX_SESSION_WEIGHT)


def _dedupe(events):
    return list(dict.fromkeys(events))


def _session_fn(method: str, enc: FrameEncoder, events, shown):
    if method == "additive":
        return None                                           # session_rank's built-in additive signal
    pairs = pairs_from_events(events, shown)
    model = WinnerMinusLoser(enc) if method == "wml" else PairwiseLearner(enc)
    model.fit_pairs(pairs)
    return model.scores


def evaluate(ds: Dataset, cfg: Config, n: int = 300, seed: int = 20261220, rounds: int = ROUNDS,
             weights: tuple[float, ...] = WEIGHTS) -> dict[str, Any]:
    t0 = time.perf_counter()
    for w in weights:
        fe.weights_for(w)                                     # bounds checked before any work
    hist = ds.history_before("validation")
    official = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    chal = PersonalizedRanker(ds.catalog, cfg).fit(hist, ds.shoppers)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    enc = FrameEncoder.fit(ds.catalog)
    attrs_of = ds.catalog.set_index("frame_id")[list(ATTRS)].to_dict("index")
    k = cfg.scoring.top_k
    shoppers = sorted({s for s in ds.split_purchases("validation")["shopper_id"] if ds.shopper_band(s)})[:n]

    cells: dict[tuple, list[dict]] = {}
    n_used, ev_counts, pair_counts = 0, [], []
    with fe._live_feedback_on():
        for sid in shoppers:
            band = ds.shopper_band(sid)
            off = official.rank(band, "x", None).frame_ids
            if len(off) < k:
                continue
            n_used += 1
            pool = [str(x) for x in official.ids[official.eligible_mask(band, None)]]
            taste = fe.simulate_taste([attrs_of[f] for f in pool], fe._rng(seed, sid, "taste"))

            def measure(ids, shown0):
                chk = verify_top10(ids, band, None, snap, top_k=k)
                return {"match": float(np.mean([fe.match(attrs_of[f], taste) for f in ids])),
                        "overlap_official": len(set(ids) & set(off)) / k,
                        "overlap_round0": len(set(ids) & set(shown0)) / k,
                        "verified": bool(chk.passed), "eligible": set(ids) <= set(pool),
                        "distinct": len(ids) == len(set(ids)) and len(ids) == k}

            for w in weights:
                wts = fe.weights_for(w)
                shown0, _, _ = session_rank(chal, sid, band, None, [], attrs_of, top_k=k, weights=wts)
                base = measure(shown0, shown0)
                for m in METHODS:
                    cells.setdefault((w, m, 0), []).append(base)
                    shown, events, seen = shown0, [], list(shown0)
                    for r in range(1, rounds + 1):
                        ev = fe.simulate_events(shown, attrs_of, taste, fe._rng(seed, sid, f"events{r}"))
                        if m == "control":
                            ev = fe.taste_blind(ev, shown, fe._rng(seed, sid, f"control{r}"))
                        events = _dedupe(events + ev)
                        fn = _session_fn("pairwise" if m == "control" else m, enc, events, seen)
                        shown, _, _ = session_rank(chal, sid, band, None, events, attrs_of, top_k=k, weights=wts,
                                                   session_fn=fn)
                        seen = list(dict.fromkeys(seen + shown))
                        cells.setdefault((w, m, r), []).append(measure(shown, shown0))
                        if w == weights[0] and m == "pairwise" and r == rounds:
                            ev_counts.append(len(events))
                            pair_counts.append(len(pairs_from_events(events, seen)))

    def agg(w, m, r):
        c = cells[(w, m, r)]
        x = np.array([v["match"] for v in c])
        x0 = np.array([v["match"] for v in cells[(w, m, 0)]])
        d = x - x0
        return {"taste_match_at10": round(float(x.mean()), 4), "delta_vs_round0": round(float(d.mean()), 4),
                "delta_ci95": fe._boot_ci(d, seed),
                "overlap_with_official": round(float(np.mean([v["overlap_official"] for v in c])), 4),
                "overlap_with_round0": round(float(np.mean([v["overlap_round0"] for v in c])), 4),
                "verifier_pass_rate": round(float(np.mean([v["verified"] for v in c])), 4),
                "all_eligible": all(v["eligible"] for v in c), "all_distinct_full": all(v["distinct"] for v in c)}

    def paired(w, r, a, b):
        xa = np.array([v["match"] for v in cells[(w, a, r)]])
        xb = np.array([v["match"] for v in cells[(w, b, r)]])
        d = xb - xa
        return {"delta": round(float(d.mean()), 4), "ci95": fe._boot_ci(d, seed)}

    curve = {str(w): {m: [agg(w, m, r) for r in range(rounds + 1)] for m in METHODS} for w in weights}
    comps = {str(w): {f"round{r}": {"pairwise_minus_additive": paired(w, r, "additive", "pairwise"),
                                     "pairwise_minus_wml": paired(w, r, "wml", "pairwise"),
                                     "pairwise_minus_control": paired(w, r, "control", "pairwise")}
                      for r in (1, rounds)} for w in weights}
    return {
        "label": LABEL, "note": "Simulated clicks from an authored click model; no real-world uplift is claimed.",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": {"mode": cfg.dataset_mode, "sha256": ds.manifest["dataset_sha256"], "history": "train split only"},
        "seed": seed, "n_shoppers": n_used, "rounds": rounds, "features": enc.names,
        "learner": {"eta": 0.5, "clip": 3.0, "prior_precision": 1.0, "prior": "neutral (theta = 0)"},
        "pairs_rule": "positive (click/like/shortlist) beats disliked; like/shortlist beats click-only; shown frames only",
        "mean_events_after_last_round": round(float(np.mean(ev_counts)), 2) if ev_counts else 0.0,
        "mean_pairs_after_last_round": round(float(np.mean(pair_counts)), 2) if pair_counts else 0.0,
        "click_model": {"click_p": f"{fe.CLICK_BASE} + {fe.CLICK_SLOPE} * match",
                        "like_p": f"{fe.LIKE_P} if match >= {fe.LIKE_MIN_MATCH}",
                        "dislike_p": f"{fe.DISLIKE_P} if match <= {fe.DISLIKE_MAX_MATCH}"},
        "weights": {str(w): fe.weights_for(w) for w in weights}, "curve": curve, "paired": comps,
        "runtime_s": round(time.perf_counter() - t0, 2),
    }


def to_markdown(res: dict[str, Any]) -> str:
    L = [f"# Session learners, multi-round ({res['label']})", "", res["note"], "",
         f"- dataset {res['dataset']['mode']} sha {res['dataset']['sha256'][:16]}, history = {res['dataset']['history']}; "
         f"seed {res['seed']}; n = {res['n_shoppers']}; {res['rounds']} rounds; runtime {res['runtime_s']} s",
         f"- after the last round: {res['mean_events_after_last_round']} events, "
         f"{res['mean_pairs_after_last_round']} derived pairs per shopper (pairwise arm)", ""]
    for w, by_m in res["curve"].items():
        L += [f"## session weight {w}", "",
              "| method | " + " | ".join(f"r{r}" for r in range(res["rounds"] + 1)) + " | Δ r5 vs r0 [95% CI] | overlap w/ official r5 | verifier |",
              "|---|" + "---|" * (res["rounds"] + 1) + "---|---|---|"]
        for m, rows in by_m.items():
            last = rows[-1]
            L.append(f"| {m} | " + " | ".join(f"{x['taste_match_at10']:.3f}" for x in rows) +
                     f" | {last['delta_vs_round0']:+.4f} {last['delta_ci95']} | {last['overlap_with_official']} | "
                     f"{min(x['verifier_pass_rate'] for x in rows):.0%} |")
        L.append("")
        for rr, cmp in res["paired"][w].items():
            L.append(f"- {rr}: " + "; ".join(f"{k} {v['delta']:+.4f} {v['ci95']}" for k, v in cmp.items()))
        L.append("")
    return "\n".join(L)
