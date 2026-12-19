"""Swap coverage by number of locked attributes (GPT review §6). Fixed, documented protocol — no per-case
cherry-picking of lock combinations:
  * locks = first k of LOCK_KEYS in fixed order (shape, colour, material, frame_type), k = 0..4,
    taken from the purchased frame (stands in for "the frame the shopper liked");
  * preferred width = purchased frame width - 3 mm (synthetic protocol: "slightly narrower");
  * population A: validation rows with supported illustrative Rx + known geometry (optical-eligible);
  * population B: first N validation rows with a known frame band (fallback-eligible, any Rx);
  * every result is re-verified by the independent checker; rejected results count as failures.
Counts are descriptive facts about this synthetic data, not shopper prevalence or uplift.
"""
from __future__ import annotations

import math
import time
from typing import Any

from framewise.config import Config
from framewise.schemas import LOCK_KEYS, Restrictions
from framewise.swap.search import find_alternatives
from framewise.verify.rank import CatalogSnapshot
from framewise.verify.swap import check_swap

RX_KEYS = ("sph_od", "sph_os", "cyl_od", "cyl_os", "axis_od", "axis_os", "pd_binocular_mm", "pd_od_mm", "pd_os_mm",
           "lens_index")


def _nan(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def lock_coverage(ds, cfg: Config, split: str = "validation", max_rows: int = 400) -> dict[str, Any]:
    t0 = time.perf_counter()
    cat = ds.catalog.set_index("frame_id")
    sh = ds.shoppers.set_index("shopper_id")
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    widths = {str(f): float(w) for f, w in zip(ds.catalog["frame_id"], ds.catalog["frame_width_mm"]) if w == w}
    o = cfg.optical
    q = ds.split_purchases(split).sort_values("purchase_id")
    known = q[q["frame_id"].map(lambda f: f in cat.index and isinstance(cat.loc[f, "size_band"], str))]

    def rx_of(sid):
        s = sh.loc[sid]
        return {k: (None if _nan(s.get(k)) else float(s[k])) for k in RX_KEYS if k in s}

    def supported(sid):
        r = rx_of(sid)
        sph = [r.get("sph_od"), r.get("sph_os")]
        cyl = [r.get("cyl_od") or 0.0, r.get("cyl_os") or 0.0]
        pd_ok = r.get("pd_binocular_mm") is not None or (r.get("pd_od_mm") is not None and r.get("pd_os_mm") is not None)
        return all(x is not None and x < 0 for x in sph) and all(c == 0 for c in cyl) and pd_ok

    geo = lambda f: not _nan(cat.loc[f, "lens_width_mm"]) and not _nan(cat.loc[f, "bridge_mm"])
    pops = {"A_optical_eligible": known[known["shopper_id"].map(supported) & known["frame_id"].map(geo)].head(max_rows),
            "B_fallback_eligible": known.head(max_rows)}
    out: dict[str, Any] = {"split": split, "dataset_mode": cfg.dataset_mode, "protocol": __doc__.strip().split("\n")[0],
                           "similarity_floor": cfg.swap.similarity_floor, "results": {}}
    for pname, rows in pops.items():
        table = {}
        for k in range(len(LOCK_KEYS) + 1):
            c = {"n": 0, "optical": 0, "price": 0, "width": 0, "any_verified": 0, "none": 0, "checker_rejected": 0,
                 "empty_at": {}}
            for r in rows.itertuples(index=False):
                f = r.frame_id
                band = cat.loc[f, "size_band"]
                locks = {a: cat.loc[f, a] for a in LOCK_KEYS[:k] if isinstance(cat.loc[f, a], str)}
                pw = widths.get(f, None)
                pw = pw - 3 if pw is not None else None
                rx = rx_of(r.shopper_id)
                lr = Restrictions(locks=locks)
                res = find_alternatives(f, band, locks, lr, rx, ds.catalog, cfg, preferred_width_mm=pw)
                chk = check_swap(res, band, locks, lr, rx, snap, cfg.swap.style_weights, cfg.swap.similarity_floor,
                                 o.threshold_mm, o.tolerance, o.assumed_index, preferred_width_mm=pw, widths=widths)
                c["n"] += 1
                if not chk.passed:
                    c["checker_rejected"] += 1
                    continue
                kinds = {a.get("kind") for a in res.get("alternatives", [])}
                c["optical"] += "optical_illustrative" in kinds
                c["price"] += "lower_price_fallback" in kinds
                c["width"] += "closer_width_fallback" in kinds
                if kinds:
                    c["any_verified"] += 1
                else:
                    c["none"] += 1
                    e = next((x.split(":", 1)[1] for x in res.get("reasons", []) if x.startswith("EMPTY_AT:")),
                             "candidates_exist_but_not_cheaper_or_closer")
                    c["empty_at"][e] = c["empty_at"].get(e, 0) + 1
            n = c["n"] or 1
            c["rates"] = {x: round(c[x] / n, 4) for x in ("optical", "price", "width", "any_verified")}
            table[f"{k}_locks"] = c
        out["results"][pname] = table
    out["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return out
