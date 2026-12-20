"""Model tournament on VALIDATION only (test untouched). Design §5.4 promotion gate:
  lower 95% CI of Hit@10 delta > 0 AND observed delta >= 1 pp AND 0 verifier violations AND
  no material cold-start decline (cold delta >= -1 pp) AND latency within configured limits
  (official cap UNVERIFIED -> internal dev target p95 <= 150 ms recorded as such).
ALS: skipped with a logged reason (see report). Model failure at load -> popularity fallback (app.py).
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from framewise.config import Config
from framewise.evals.caps import check_caps
from framewise.evals.stats import clustered_bootstrap
from framewise.rank.lightgbm_ranker import LightGBMRanker, frozen_state, save_artifact, train
from framewise.rank.popularity import ConditionalPopularity, GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10

DEV_P95_MS = 150.0


def run_tournament(ds, cfg: Config, out_dir: str = "artifacts/models", report_dir: str = "artifacts/eval",
                   variant: str = "v1") -> dict[str, Any]:
    t0 = time.perf_counter()
    split = "validation"
    hist, q = ds.history_before(split), ds.split_purchases(split)
    seed = cfg.scoring.seed
    unb = cfg.size_policy.shopper_band_source == "declared_live"
    variants = {"v1": {}, "v2_uniform_fixed150": {"n_uniform": 40, "n_pop": 0, "early_stopping": False, "n_estimators": 150}}
    model, meta = train(ds, cfg, hist, seed, **variants[variant])
    meta["variant"] = variant
    st = frozen_state(ds, cfg, hist)
    lgbm = LightGBMRanker(ds.catalog, cfg, model.booster_, st)
    gp = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    cp = ConditionalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    warm_set = set(hist["shopper_id"])
    res: dict[str, dict[str, list]] = {m: {"hit": [], "lat": []} for m in ("global_popularity", "conditional_popularity", "lightgbm")}
    viol = {m: 0 for m in res}
    sids, warm = [], []
    for r in q.itertuples(index=False):
        band = ds.shopper_band(r.shopper_id)
        rxg = ds.shopper_rx_group(r.shopper_id)
        sids.append(r.shopper_id)
        warm.append(r.shopper_id in warm_set)
        for name in res:
            s0 = time.perf_counter()
            if name == "lightgbm":
                out = lgbm.rank_for(r.shopper_id, band, None, allow_unbanded=unb)
            else:
                out = (gp if name == "global_popularity" else cp).rank(band, rxg, None, allow_unbanded=unb)
            res[name]["lat"].append((time.perf_counter() - s0) * 1000)
            res[name]["hit"].append(int(r.frame_id in out.frame_ids))
            if band is not None or unb:
                if not verify_top10(out.frame_ids, band, None, snap, cfg.scoring.top_k, allow_unbanded=unb).passed:
                    viol[name] += 1
    warm_a, sids_a = np.array(warm), np.array(sids)
    summary = {}
    for name, d in res.items():
        h = np.array(d["hit"])
        summary[name] = {"hit_at_10": round(float(h.mean()), 4), "hits": int(h.sum()), "n": int(len(h)),
                         "cold": round(float(h[~warm_a].mean()), 4), "warm": round(float(h[warm_a].mean()), 4),
                         "violations": viol[name],
                         "latency_ms": {"p50": round(float(np.percentile(d["lat"], 50)), 3),
                                        "p95": round(float(np.percentile(d["lat"], 95)), 3)}}
    champ = cfg.scoring.champion
    a, b = np.array(res[champ]["hit"]), np.array(res["lightgbm"]["hit"])
    boot = clustered_bootstrap(a, b, sids_a, reps=1000, seed=seed)
    cold_delta = float(b[~warm_a].mean() - a[~warm_a].mean())
    gate = {
        "ci_lower_gt_0": boot["ci95"][0] > 0,
        "delta_ge_1pp": boot["delta"] >= 0.01,
        "zero_violations": viol["lightgbm"] == 0,
        "no_material_cold_decline": cold_delta >= -0.01,
        "latency_within_dev_target": summary["lightgbm"]["latency_ms"]["p95"] <= DEV_P95_MS,
    }
    promote = all(gate.values())
    art = save_artifact(model, {**meta, "validation": summary["lightgbm"], "promoted": promote},
                        out_dir, ds.manifest["dataset_sha256"], cfg.config_hash)
    report = {
        "run_utc": datetime.now(timezone.utc).isoformat(), "dataset_mode": cfg.dataset_mode,
        "dataset_hash": ds.manifest["dataset_sha256"], "config_hash": cfg.config_hash, "split": split,
        "band_filter": "NOT APPLIED (no shopper band in source)" if unb else cfg.size_policy.version,
        "models": summary, "champion_before": champ, "challenger": "lightgbm",
        "bootstrap_vs_champion": boot, "cold_delta": round(cold_delta, 4), "gate": gate,
        "decision": "PROMOTE lightgbm" if promote else f"KEEP {champ}",
        "latency_limit": "internal dev target p95 <= 150 ms (not an official limit); official cap: see cap_checks",
        "cap_checks": check_caps(cfg.official_limits, {"latency_p95_ms": summary["lightgbm"]["latency_ms"]["p95"],
                                                       "cost_per_1k_sessions": None}),
        "als": "SKIPPED: implicit library not installed; exact-SKU repurchase is ~0 in validation "
               "(ODIN 1/1572, fixture 14/1571) so item-factor recall from repeats adds little; LightGBM covers "
               "attribute affinity. Logged cut (system.md §9).",
        "variant": variant,
        "lightgbm_meta": {k: meta[k] for k in ("train_queries", "early_stop_queries", "rows", "best_iteration",
                                               "early_stop_ndcg10", "train_ms", "importance_gain")},
        "artifact": str(art), "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "test_split": "UNTOUCHED (final held-out run happens once, after freeze)",
    }
    Path(report_dir).mkdir(parents=True, exist_ok=True)
    stem = f"tournament_{cfg.dataset_mode}_{variant}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    (Path(report_dir) / f"{stem}.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    report["report_path"] = str(Path(report_dir) / f"{stem}.json")
    return report
