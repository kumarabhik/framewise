"""intent_popularity vs the champion, under the design §5.4 promotion gate.

Split: validation by default. `split="test"` is the single final held-out run after promotion, reported once and
never used to tune. History = purchases of earlier splits only. Interactions = browsing strictly before the split
start. Every list goes through the independent verifier.

"Browsed" (instead of the usual warm/cold) = the shopper has any prior browsing event. Shoppers without it get the
champion's list by construction, so the cold-start check is on them.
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
from framewise.rank.intent import IntentPopularity
from framewise.rank.popularity import ConditionalPopularity, GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10

DEV_P95_MS = 150.0


def run_intent_tournament(ds, cfg: Config, split: str = "validation", report_dir: str = "artifacts/eval",
                          reps: int = 1000) -> dict[str, Any]:
    if split not in ("validation", "test"):
        raise ValueError("split must be validation or test")
    if ds.interactions is None:
        raise ValueError("no interactions loaded: set scoring.use_interactions (Track 2 adapter)")
    t0 = time.perf_counter()
    hist, q = ds.history_before(split), ds.split_purchases(split)
    cutoff = ds.split_start(split)
    unb = cfg.size_policy.shopper_band_source == "declared_live"
    champ_name = "global_popularity" if cfg.scoring.champion == "intent_popularity" else cfg.scoring.champion
    champ = (GlobalPopularity if champ_name == "global_popularity" else ConditionalPopularity)(ds.catalog, cfg) \
        .fit(hist, ds.shoppers)
    chal = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, ds.interactions, cutoff)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    res = {m: {"hit": [], "lat": []} for m in (champ_name, "intent_popularity")}
    viol = {m: 0 for m in res}
    sids, browsed = [], []
    for r in q.itertuples(index=False):
        band = ds.shopper_band(r.shopper_id)
        sids.append(r.shopper_id)
        browsed.append(str(r.shopper_id) in chal.intent)
        for name in res:
            s0 = time.perf_counter()
            out = (chal.rank_for(r.shopper_id, band, None, allow_unbanded=unb) if name == "intent_popularity"
                   else champ.rank(band, ds.shopper_rx_group(r.shopper_id), None, allow_unbanded=unb))
            res[name]["lat"].append((time.perf_counter() - s0) * 1000)
            res[name]["hit"].append(int(r.frame_id in out.frame_ids))
            if band is not None or unb:
                if not verify_top10(out.frame_ids, band, None, snap, cfg.scoring.top_k, allow_unbanded=unb).passed:
                    viol[name] += 1
    br, sa = np.array(browsed), np.array(sids)
    summary = {}
    for name, d in res.items():
        h = np.array(d["hit"])
        summary[name] = {"hit_at_10": round(float(h.mean()), 4), "hits": int(h.sum()), "n": int(len(h)),
                         "browsed": round(float(h[br].mean()), 4) if br.any() else None,
                         "not_browsed": round(float(h[~br].mean()), 4) if (~br).any() else None,
                         "violations": viol[name],
                         "latency_ms": {"p50": round(float(np.percentile(d["lat"], 50)), 3),
                                        "p95": round(float(np.percentile(d["lat"], 95)), 3)}}
    a, b = np.array(res[champ_name]["hit"]), np.array(res["intent_popularity"]["hit"])
    boot = clustered_bootstrap(a, b, sa, reps=reps, seed=cfg.scoring.seed)
    cold_delta = float(b[~br].mean() - a[~br].mean()) if (~br).any() else 0.0
    gate = {"ci_lower_gt_0": boot["ci95"][0] > 0, "delta_ge_1pp": boot["delta"] >= 0.01,
            "zero_violations": viol["intent_popularity"] == 0, "no_material_cold_decline": cold_delta >= -0.01,
            "latency_within_dev_target": summary["intent_popularity"]["latency_ms"]["p95"] <= DEV_P95_MS}
    promote = all(gate.values())
    report = {
        "run_utc": datetime.now(timezone.utc).isoformat(), "dataset_mode": cfg.dataset_mode,
        "dataset_hash": ds.manifest["dataset_sha256"], "config_hash": cfg.config_hash, "split": split,
        "cutoff": str(cutoff), "browsed_share": round(float(br.mean()), 4), "models": summary,
        "champion": champ_name, "challenger": "intent_popularity",
        "settings": {"weights": cfg.scoring.intent_weights, "half_life_days": cfg.scoring.intent_half_life_days,
                     "gamma": cfg.scoring.intent_gamma, "frozen_on": "inner train holdout (last 20% of train by time)"},
        "bootstrap_vs_champion": boot, "cold_delta": round(cold_delta, 4), "gate": gate,
        "decision": ("FINAL HELD-OUT REPORT (not a selection step)" if split == "test"
                     else ("PROMOTE intent_popularity" if promote else f"KEEP {champ_name}")),
        "latency_limit": "internal dev target p95 <= 150 ms (not an official limit)",
        "cap_checks": check_caps(cfg.official_limits, {"latency_p95_ms": summary["intent_popularity"]["latency_ms"]["p95"],
                                                       "cost_per_1k_sessions": None}),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
    Path(report_dir).mkdir(parents=True, exist_ok=True)
    stem = f"intent_tournament_{cfg.dataset_mode}_{split}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    (Path(report_dir) / f"{stem}.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    report["report_path"] = str(Path(report_dir) / f"{stem}.json")
    return report
