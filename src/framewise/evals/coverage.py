"""Roadmap 12:00 'inspect': in-band targets, repeat users, supported optical cases, verified swap coverage.

Swap coverage runs the REAL swap search + independent checker on validation purchases whose shopper Rx
is in the supported illustrative scope (both SPH < 0, both CYL = 0, PD known) and whose frame geometry is
known, locking all four attributes of the purchased frame. Counts are descriptive fixture facts, not prevalence.
"""
from __future__ import annotations

import math
import time
from typing import Any

import numpy as np

from framewise.config import Config
from framewise.data.adapter import Dataset
from framewise.schemas import LOCK_KEYS, Restrictions
from framewise.swap.search import find_alternatives
from framewise.verify.rank import CatalogSnapshot
from framewise.verify.swap import check_swap


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def coverage_report(ds: Dataset, cfg: Config, split: str = "validation", max_swaps: int = 400) -> dict[str, Any]:
    t0 = time.perf_counter()
    p = ds.purchases
    q = ds.split_purchases(split)
    hist = ds.history_before(split)
    cat = ds.catalog.set_index("frame_id")
    sh = ds.shoppers.set_index("shopper_id")
    out: dict[str, Any] = {"split": split, "dataset_mode": cfg.dataset_mode}
    pc = p["shopper_id"].value_counts()
    out["repeat_shoppers"] = int((pc > 1).sum())
    out["shoppers_with_purchases"] = int(len(pc))
    out["warm_query_share"] = round(float(q["shopper_id"].isin(set(hist["shopper_id"])).mean()), 4)
    # in-band targets
    if cfg.size_policy.shopper_band_source == "dataset":
        bands = q["shopper_id"].map(ds.shopper_band)
        tb = q["frame_id"].map(cat["size_band"])
        out["in_band_targets"] = int((bands == tb).sum())
        out["out_of_band_targets"] = int(((bands != tb) & bands.notna()).sum())
        out["unknown_shopper_band"] = int(bands.isna().sum())
    else:
        out["in_band_targets"] = "N/A: source has no shopper band (declared live)"
        out["target_frame_band_unknown"] = int(q["frame_id"].map(cat["size_band"]).isna().sum())
    # repurchase of an identical SKU (does history-only ranking even help?)
    seen: dict[str, set] = {}
    for r in hist.itertuples(index=False):
        seen.setdefault(r.shopper_id, set()).add(r.frame_id)
    out["validation_repurchase_same_sku"] = int(sum(r.frame_id in seen.get(r.shopper_id, set()) for r in q.itertuples(index=False)))
    # supported optical scope
    def supported(sid: str) -> bool:
        s = sh.loc[sid]
        sph = [s["sph_od"], s["sph_os"]]
        cyl = [0.0 if _nan(s["cyl_od"]) else s["cyl_od"], 0.0 if _nan(s["cyl_os"]) else s["cyl_os"]]
        pd_ok = not _nan(s["pd_binocular_mm"]) or (not _nan(s["pd_od_mm"]) and not _nan(s["pd_os_mm"]))
        return all(not _nan(x) and x < 0 for x in sph) and all(c == 0 for c in cyl) and pd_ok
    geo = cat["lens_width_mm"].notna() & cat["bridge_mm"].notna() & cat["size_band"].notna()
    rows = q[q["shopper_id"].map(supported) & q["frame_id"].map(geo)]
    out["validation_rows"] = int(len(q))
    out["supported_optical_rows"] = int(len(rows))
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    o = cfg.optical
    counts = {"optical_illustrative": 0, "price_fallback": 0, "none": 0, "checker_rejected": 0}
    deltas = []
    sample = rows.sort_values("purchase_id").head(max_swaps)
    for r in sample.itertuples(index=False):
        s = sh.loc[r.shopper_id]
        rx = {k: (None if _nan(s[k]) else float(s[k])) for k in ("sph_od", "sph_os", "cyl_od", "cyl_os", "axis_od",
                                                                  "axis_os", "pd_binocular_mm", "pd_od_mm", "pd_os_mm", "lens_index")}
        band = cat.loc[r.frame_id, "size_band"]
        locks = {k: cat.loc[r.frame_id, k] for k in LOCK_KEYS if isinstance(cat.loc[r.frame_id, k], str)}
        lr = Restrictions(locks=locks)
        res = find_alternatives(r.frame_id, band, locks, lr, rx, ds.catalog, cfg)
        chk = check_swap(res, band, locks, lr, rx, snap, cfg.swap.style_weights, cfg.swap.similarity_floor,
                         o.threshold_mm, o.tolerance, o.assumed_index)
        if not chk.passed:
            counts["checker_rejected"] += 1
            continue
        counts[res["mode"]] += 1
        if res["mode"] == "optical_illustrative":
            deltas.append(res["alternatives"][0]["delta_max_mm"])
    n = len(sample)
    out["swap_sample_n"] = n
    out["swap_outcomes"] = counts
    out["optical_coverage_of_supported"] = round(counts["optical_illustrative"] / n, 4) if n else None
    out["optical_delta_mm"] = {"median": round(float(np.median(deltas)), 3) if deltas else None, "n": len(deltas)}
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    out["note"] = ("Four exact locks, same band, ≥1 mm illustrative threshold, both eyes non-worsening; fixture facts, "
                   "not prevalence or clinical claims.")
    return out
