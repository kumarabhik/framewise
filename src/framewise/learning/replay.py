"""L3: learning from new purchases over time. Real historical PURCHASES only (no simulation, no clicks).

The pre-test history (train + validation splits; the test split is never read) is cut into W chronological
windows of equal purchase count. For each window t = 1..W-1:
  champion   frozen: the configured champion model fitted on purchases before cutoff_1, never refitted
  candidate  the same model class retrained on ALL purchases before cutoff_t
  both score window t+1 (purchases in [cutoff_t, cutoff_{t+1})): Hit@10 in the shopper's exact band,
  every list checked by the independent verifier. Paired shopper-clustered bootstrap (evals.stats) and the
  existing promotion gate (design §5.4): ci_lower > 0, delta >= 1pp, 0 violations, no material cold decline.
Cold = buyer has no purchase before cutoff_t; warm = has one. Reported separately.

Equal-timestamp groups never straddle a cutoff (a cutoff is a timestamp; "before" means ts < cutoff).
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd

from framewise.config import Config
from framewise.data.adapter import Dataset
from framewise.evals.stats import clustered_bootstrap
from framewise.rank.popularity import ConditionalPopularity, GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10

MODELS = {"global_popularity": GlobalPopularity, "conditional_popularity": ConditionalPopularity}
GATE = {"ci_lower_gt_0": 0.0, "delta_ge_pp": 0.01, "max_violations": 0, "cold_decline_tolerance": -0.01}


def pretest_history(ds: Dataset) -> pd.DataFrame:
    """train + validation purchases, chronological. The test split is excluded here and nowhere re-added."""
    h = ds.history_before("test")
    assert not (h["split"] == "test").any()
    return h.sort_values(["purchased_at", "purchase_id"], kind="stable").reset_index(drop=True)


def cutoffs(hist: pd.DataFrame, windows: int) -> list[pd.Timestamp]:
    """W+1 boundaries: first ts, W-1 interior equal-count timestamps, and (last ts + 1 ns)."""
    if windows < 3:
        raise ValueError("need at least 3 windows (one frozen-fit window + >= 2 scored windows)")
    ts = pd.to_datetime(hist["purchased_at"], utc=True)
    inner = [ts.iloc[int(len(ts) * i / windows)] for i in range(1, windows)]
    out = [ts.iloc[0]] + inner + [ts.iloc[-1] + pd.Timedelta(1, "ns")]
    if len(set(out)) != len(out):
        raise ValueError("windows collapse onto equal timestamps; use fewer windows")
    return out


def before(hist: pd.DataFrame, cutoff) -> pd.DataFrame:
    return hist[pd.to_datetime(hist["purchased_at"], utc=True) < cutoff]


def fit_model(ds: Dataset, cfg: Config, hist: pd.DataFrame, model: str):
    return MODELS[model](ds.catalog, cfg).fit(hist, ds.shoppers)


def feature_state(m) -> dict[str, Any]:
    """Everything the fitted model ranks with (the 'features'): used by the leakage check and the registry."""
    out = {"p0": np.asarray(m.p0), "n_hist": m.n_hist}
    for k, v in sorted(getattr(m, "_n_s", {}).items()):
        out[f"n_s:{k}"] = np.asarray(v)
    for k, v in sorted(getattr(m, "_n_sr", {}).items()):
        out[f"n_sr:{k[0]}|{k[1]}"] = np.asarray(v)
    return out


def score_window(ds: Dataset, cfg: Config, models: dict[str, Any], q: pd.DataFrame, snap) -> dict[str, Any]:
    """Hit@10 per purchase for each model; lists cached per (model, band, rx) since these models do not
    personalise beyond band/rx. Verifier runs once per distinct list."""
    unb = cfg.size_policy.shopper_band_source == "declared_live"
    cache: dict[tuple, tuple[set, bool]] = {}
    hits = {n: np.zeros(len(q), dtype=int) for n in models}
    viol = {n: 0 for n in models}
    scored = np.zeros(len(q), dtype=bool)
    for i, (sid, fid) in enumerate(zip(q["shopper_id"].to_numpy(), q["frame_id"].to_numpy())):
        band = ds.shopper_band(sid)
        if band is None and not unb:
            continue                                   # no authoritative band: counts as a miss for every model
        scored[i] = True
        rxg = ds.shopper_rx_group(sid)
        for n, m in models.items():
            key = (n, band, rxg if isinstance(m, ConditionalPopularity) else "")
            if key not in cache:
                ids = m.rank(band, rxg, None, allow_unbanded=unb).frame_ids
                ok = verify_top10(ids, band, None, snap, cfg.scoring.top_k, allow_unbanded=unb).passed
                cache[key] = (set(ids), ok)
            top, ok = cache[key]
            hits[n][i] = int(fid in top)
            viol[n] += int(not ok)
    return {"hits": hits, "violations": viol, "scored": scored}


def gate(boot: dict[str, Any], violations: int, cold_delta: Optional[float]) -> dict[str, bool]:
    return {"ci_lower_gt_0": boot["ci95"][0] > GATE["ci_lower_gt_0"],
            "delta_ge_1pp": boot["delta"] >= GATE["delta_ge_pp"],
            "zero_violations": violations <= GATE["max_violations"],
            "no_material_cold_decline": cold_delta is None or cold_delta >= GATE["cold_decline_tolerance"]}


def compare(ds: Dataset, cfg: Config, champion, candidate, q: pd.DataFrame, warm_set: set, snap,
            seed: int) -> dict[str, Any]:
    s = score_window(ds, cfg, {"champion": champion, "candidate": candidate}, q, snap)
    a, b = s["hits"]["champion"], s["hits"]["candidate"]
    sids = q["shopper_id"].to_numpy()
    warm = np.array([x in warm_set for x in sids], dtype=bool)
    boot = clustered_bootstrap(a, b, sids, reps=1000, seed=seed)

    def rate(h, mask):
        return round(float(h[mask].mean()), 4) if mask.any() else None
    cold_delta = None if (~warm).sum() == 0 else float(b[~warm].mean() - a[~warm].mean())
    g = gate(boot, s["violations"]["candidate"], cold_delta)
    return {"n": int(len(q)), "shoppers": int(len(set(sids))), "scored_with_band": int(s["scored"].sum()),
            "cold_n": int((~warm).sum()), "warm_n": int(warm.sum()),
            "champion": {"hit_at_10": rate(a, np.ones(len(a), bool)), "cold": rate(a, ~warm), "warm": rate(a, warm),
                         "violations": s["violations"]["champion"]},
            "candidate": {"hit_at_10": rate(b, np.ones(len(b), bool)), "cold": rate(b, ~warm), "warm": rate(b, warm),
                          "violations": s["violations"]["candidate"]},
            "delta": round(boot["delta"], 4), "ci95": [round(x, 4) for x in boot["ci95"]],
            "cold_delta": None if cold_delta is None else round(cold_delta, 4),
            "warm_delta": None if not warm.any() else round(float(b[warm].mean() - a[warm].mean()), 4),
            "gate": g, "gate_passed": all(g.values()),
            "_paired": {"champion": a.tolist(), "candidate": b.tolist(), "shoppers": [str(x) for x in sids],
                        "warm": warm.tolist()}}


def run(ds: Dataset, cfg: Config, windows: int = 5, model: Optional[str] = None,
        seed: Optional[int] = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    model = model or cfg.scoring.champion
    if model not in MODELS:
        raise ValueError(f"replay supports {sorted(MODELS)}; got {model!r}")
    seed = cfg.scoring.seed if seed is None else seed
    hist = pretest_history(ds)
    cuts = cutoffs(hist, windows)
    ts = pd.to_datetime(hist["purchased_at"], utc=True)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    champion = fit_model(ds, cfg, before(hist, cuts[1]), model)
    rows = []
    for t in range(1, windows):
        lo, hi = cuts[t], cuts[t + 1]
        train = before(hist, lo)
        q = hist[(ts >= lo) & (ts < hi)]
        t1 = time.perf_counter()
        cand = fit_model(ds, cfg, train, model)
        fit_ms = (time.perf_counter() - t1) * 1000
        r = compare(ds, cfg, champion, cand, q, set(train["shopper_id"]), snap, seed)
        r.pop("_paired")
        rows.append({"window": t + 1, "fit_before": str(lo), "score_from": str(lo), "score_to": str(hi),
                     "candidate_train_purchases": int(len(train)), "champion_train_purchases": int(champion.n_hist),
                     "fit_ms": round(fit_ms, 1), **r})
    return {"label": "REAL HISTORICAL PURCHASES (no simulation)",
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dataset": {"mode": cfg.dataset_mode, "sha256": ds.manifest["dataset_sha256"],
                        "pretest_purchases": int(len(hist)), "test_split": "not read"},
            "config_hash": cfg.config_hash, "model": model, "windows": windows, "seed": seed,
            "cutoffs": [str(c) for c in cuts], "gate_rule": GATE, "rows": rows,
            "runtime_s": round(time.perf_counter() - t0, 2)}


def to_markdown(res: dict[str, Any]) -> str:
    L = [f"# Chronological replay ({res['label']})", "",
         f"- dataset {res['dataset']['mode']} sha {res['dataset']['sha256'][:16]}; {res['dataset']['pretest_purchases']} "
         f"pre-test purchases; test split {res['dataset']['test_split']}; model {res['model']}; {res['windows']} windows; "
         f"seed {res['seed']}; runtime {res['runtime_s']} s",
         "- champion = fitted once before cutoff_1 (frozen); candidate = retrained on everything before the window", "",
         "| window | train (cand / champ) | n | champ Hit@10 | cand Hit@10 | Δ [95% CI] | cold n | cold champ→cand | warm n | warm champ→cand | viol | gate |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["rows"]:
        c, d = r["champion"], r["candidate"]
        L.append(f"| {r['window']} | {r['candidate_train_purchases']} / {r['champion_train_purchases']} | {r['n']} | "
                 f"{c['hit_at_10']} | {d['hit_at_10']} | {r['delta']:+.4f} {r['ci95']} | {r['cold_n']} | {c['cold']}→{d['cold']} | "
                 f"{r['warm_n']} | {c['warm']}→{d['warm']} | {d['violations']} | {'PASS' if r['gate_passed'] else 'FAIL'} |")
    return "\n".join(L) + "\n"


def model_state_json(m) -> dict[str, Any]:
    st = feature_state(m)
    return {"p0": [float(x) for x in st["p0"]]}


def sha_json(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
