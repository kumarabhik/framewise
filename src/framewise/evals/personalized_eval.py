"""Offline challenger comparison: personalized_v0 vs global popularity (champion), VALIDATION ONLY.

Same queries, same frozen pre-validation history, same eligibility protocol as rank_eval (ODIN: unconstrained;
fixture: constrained by shopper band). Explicit preferences do not exist in historical data, so offline only the
history component can personalise (weights redistribute 0.50/0.20 -> 0.714/0.286 for warm shoppers; cold
shoppers get exactly the champion ranking). Weights are the owner's experimental defaults, evaluated ONCE,
not tuned. The final test split is refused.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np

from framewise.evals.stats import clustered_bootstrap
from framewise.rank.personalized import PersonalizedRanker
from framewise.rank.popularity import GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10


def _metrics(ranks: list) -> dict[str, float]:
    n = len(ranks)
    if n == 0:  # empty cohort (e.g. no warm shoppers on a new dataset): report it, never divide by zero (QA F7)
        return {"n": 0, "hit_at_5": None, "hit_at_10": None, "mrr_status": "EMPTY_COHORT", "ndcg_status": "EMPTY_COHORT"}
    r = [x for x in ranks if x is not None]
    out = {"hit_at_5": round(sum(1 for x in r if x <= 5) / n, 4), "hit_at_10": round(sum(1 for x in r if x <= 10) / n, 4),
           }
    from framewise.flags import enabled
    if enabled("ENABLE_MRR"):  # optional; on failure keep the remaining metrics
        try:
            out["mrr_at_10"] = round(sum(1 / x for x in r if x <= 10) / n, 4)
        except Exception as exc:  # noqa: BLE001
            out["mrr_status"] = f"FAILED_SKIPPED: {type(exc).__name__}"
    else:
        out["mrr_status"] = "DISABLED"
    if enabled("ENABLE_NDCG"):  # optional; on failure fall back to Hit@10-only metrics
        try:
            out["ndcg_at_10"] = round(sum(1 / math.log2(x + 1) for x in r if x <= 10) / n, 4)
        except Exception as exc:  # noqa: BLE001
            out["ndcg_status"] = f"FAILED_FALLBACK_HIT10_ONLY: {type(exc).__name__}"
    else:
        out["ndcg_status"] = "DISABLED"
    return out


def compare(ds, cfg, split: str = "validation", out_dir: str = "artifacts/eval") -> dict[str, Any]:
    if split == "test":
        raise ValueError("final held-out test is frozen: challenger comparisons use validation only")
    hist, q = ds.history_before(split), ds.split_purchases(split)
    unbanded = cfg.size_policy.shopper_band_source == "declared_live"
    t0 = time.perf_counter()
    champ = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    t_champ = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    chal = PersonalizedRanker(ds.catalog, cfg).fit(hist, ds.shoppers)
    t_chal = (time.perf_counter() - t0) * 1000
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    warm_set = set(hist["shopper_id"])
    res = {m: {"rank": [], "lat": [], "viol": 0} for m in ("global_popularity", "personalized_v0")}
    clusters, warm = [], []
    for row in q.itertuples(index=False):
        band = ds.shopper_band(row.shopper_id)
        outs = {"global_popularity": None, "personalized_v0": None}
        t = time.perf_counter(); outs["global_popularity"] = champ.rank(band, "x", None, allow_unbanded=unbanded, top_k=10)
        res["global_popularity"]["lat"].append((time.perf_counter() - t) * 1000)
        t = time.perf_counter(); outs["personalized_v0"] = chal.rank_for(row.shopper_id, band, None, allow_unbanded=unbanded, top_k=10)
        res["personalized_v0"]["lat"].append((time.perf_counter() - t) * 1000)
        for m, o in outs.items():
            if band is not None or unbanded:
                res[m]["viol"] += 0 if verify_top10(o.frame_ids, band, None, snap, allow_unbanded=unbanded).passed else 1
            res[m]["rank"].append(o.frame_ids.index(row.frame_id) + 1 if row.frame_id in o.frame_ids else None)
        clusters.append(row.shopper_id)
        warm.append(row.shopper_id in warm_set)
    warm = np.array(warm)
    out: dict[str, Any] = {"split": split, "dataset_mode": cfg.dataset_mode, "dataset_hash": ds.manifest["dataset_sha256"],
                           "protocol": "UNCONSTRAINED (ODIN, no shopper band)" if unbanded else "CONSTRAINED (shopper band)",
                           "n": int(len(q)), "n_warm": int(warm.sum()), "weights": chal.weights,
                           "weights_note": "owner experimental defaults; not learned; evaluated once, not tuned",
                           "models": {}}
    for m, r in res.items():
        rk = r["rank"]
        lat = sorted(r["lat"])
        out["models"][m] = {**_metrics(rk),
                            "cold": _metrics([x for x, w in zip(rk, warm) if not w]),
                            "warm": _metrics([x for x, w in zip(rk, warm) if w]),
                            "verifier_violations": r["viol"],
                            "fit_ms": round(t_champ if m == "global_popularity" else t_chal, 1),
                            "latency_ms": {"p50": round(lat[len(lat) // 2], 4), "p95": round(lat[int(0.95 * (len(lat) - 1))], 4)}}
    hit = {m: np.array([1.0 if (x is not None and x <= 10) else 0.0 for x in r["rank"]]) for m, r in res.items()}
    out["paired_bootstrap_hit10"] = clustered_bootstrap(hit["global_popularity"], hit["personalized_v0"], np.array(clusters))
    wm = warm.astype(bool)
    out["paired_bootstrap_hit10_warm"] = clustered_bootstrap(hit["global_popularity"][wm], hit["personalized_v0"][wm],
                                                             np.array(clusters)[wm]) if wm.any() else None
    b = out["paired_bootstrap_hit10"]
    out["gate"] = {"ci_lower_gt_0": b["ci95"][0] > 0, "delta_ge_1pp": b["delta"] >= 0.01,
                   "zero_violations": out["models"]["personalized_v0"]["verifier_violations"] == 0,
                   "decision": "NOT PROMOTED: champion unchanged (final test already used; any promotion needs a separate "
                               "authorised evaluation)"}
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    p = Path(out_dir) / f"personalized_vs_global_{cfg.dataset_mode}_{split}.json"
    p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    out["report"] = str(p)
    return out
