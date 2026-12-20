"""Engine B swap search (design §6.3). Original stays where it was; locks exact; never relaxed.

Candidate passes: same mandatory band, different SKU, all locked attributes known & equal, budget,
exclusions. style = Σ w_k [attr_k match] (missing unlocked value contributes 0). Floor 0.75.
Optical mode (illustrative): both eyes non-worsening AND Δmax >= τ. Otherwise price fallback:
known lower price, labelled, no safety/optical claim. Otherwise NO_MATCH with reason.
"""
from __future__ import annotations

import math
from typing import Any, Optional

import pandas as pd

from framewise.config import Config
from framewise.schemas import LOCK_KEYS, Restrictions
from framewise.swap.optics import LABEL, assess_rx, frame_estimates


def _v(x: Any) -> Any:
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else x


def style_score(c: dict, ref: dict, w: dict[str, float]) -> float:
    return round(sum(w[k] for k in LOCK_KEYS if _v(c.get(k)) is not None and c.get(k) == ref.get(k)), 6)


def _find_alternatives(original_id: str, band: Optional[str], locks: dict[str, str], restrictions: Restrictions,
                      rx: Optional[dict], catalog: pd.DataFrame, cfg: Config,
                      preferred_width_mm: Optional[float] = None) -> dict[str, Any]:
    cat = catalog.set_index("frame_id")
    if original_id not in cat.index:
        return {"status": "BLOCK", "reasons": ["UNKNOWN_SKU"], "alternatives": [], "mode": "none"}
    ref = cat.loc[original_id].to_dict()
    if band is None or ref.get("size_band") != band:
        return {"status": "BLOCK", "reasons": ["ORIGINAL_OUT_OF_BAND" if band else "SIZE_BAND_UNKNOWN"],
                "alternatives": [], "mode": "none"}
    w, floor = cfg.swap.style_weights, cfg.swap.similarity_floor
    pool = []
    funnel = {"same_band_other_sku": 0, "after_locks": 0, "after_exclusions": 0, "after_budget": 0, "after_style_floor": 0}
    for fid, row in cat.iterrows():
        c = row.to_dict()
        if fid == original_id or c.get("size_band") != band:
            continue
        funnel["same_band_other_sku"] += 1
        if any(_v(c.get(k)) is None or c.get(k) != v for k, v in locks.items()):
            continue
        if any(_v(c.get(k)) is None or c.get(k) not in vals for k, vals in restrictions.allows.items()):
            continue
        funnel["after_locks"] += 1
        if any(_v(c.get(k)) is None or c.get(k) in vals for k, vals in restrictions.exclusions.items()):
            continue
        funnel["after_exclusions"] += 1
        price = _v(c.get("price_inr"))
        if restrictions.budget_max is not None and (price is None or price > restrictions.budget_max):
            continue
        funnel["after_budget"] += 1
        s = style_score(c, ref, w)
        if s + 1e-9 < floor:
            continue
        funnel["after_style_floor"] += 1
        pool.append((fid, c, s, price))

    sup = assess_rx(rx, cfg.optical)
    ref_est = frame_estimates(sup, _v(ref.get("lens_width_mm")), _v(ref.get("bridge_mm")))
    out: dict[str, Any] = {"label": LABEL, "assumptions": sup.assumptions, "locks": dict(locks),
                           "optical_abstain_reasons": list(sup.abstain), "original_id": original_id,
                           "original_price": _v(ref.get("price_inr")), "funnel": funnel,
                           "preferred_width_mm": preferred_width_mm}
    if sup.supported and ref_est is None:
        out["optical_abstain_reasons"].append("ORIGINAL_GEOMETRY_UNKNOWN")
    optical = []
    if ref_est is not None:
        ref_max = max(ref_est["od"]["sag_mm"], ref_est["os"]["sag_mm"])
        for fid, c, s, price in pool:
            est = frame_estimates(sup, _v(c.get("lens_width_mm")), _v(c.get("bridge_mm")))
            if est is None:
                continue
            if any(est[e]["sag_mm"] > ref_est[e]["sag_mm"] + cfg.optical.tolerance for e in ("od", "os")):
                continue  # never conceal a worsened eye
            delta = ref_max - max(est["od"]["sag_mm"], est["os"]["sag_mm"])
            if delta + cfg.optical.tolerance < cfg.optical.threshold_mm:
                continue
            optical.append({"frame_id": fid, "style": s, "delta_max_mm": round(delta, 6), "price_inr": price,
                            "per_eye": {e: {k: round(v, 6) for k, v in est[e].items()} for e in est},
                            "kind": "optical_illustrative"})
        rp = out["original_price"] or 0
        optical.sort(key=lambda x: (-x["style"], -x["delta_max_mm"],
                                    abs((x["price_inr"] or 1e12) - rp), x["frame_id"]))
        out["original_per_eye"] = {e: {k: round(v, 6) for k, v in ref_est[e].items()} for e in ref_est}
    k = cfg.swap.max_alternatives
    if optical:
        out.update(status="OK", mode="optical_illustrative", alternatives=optical[:k], reasons=["OPTICAL_ILLUSTRATIVE_MATCH"])
        return out
    rp = out["original_price"]
    cheaper = [{"frame_id": fid, "style": s, "delta_max_mm": None, "price_inr": price, "kind": "lower_price_fallback"}
               for fid, c, s, price in pool if rp is not None and price is not None and price < rp]
    cheaper.sort(key=lambda x: (-x["style"], x["price_inr"], x["frame_id"]))
    closer = []
    ow = _v(ref.get("frame_width_mm"))
    if preferred_width_mm is not None and ow is not None:
        for fid, c, s, price in pool:
            cw = _v(c.get("frame_width_mm"))
            if cw is not None and abs(cw - preferred_width_mm) < abs(ow - preferred_width_mm):
                closer.append({"frame_id": fid, "style": s, "delta_max_mm": None, "price_inr": price,
                               "frame_width_mm": cw, "kind": "closer_width_fallback"})
        closer.sort(key=lambda x: (-x["style"], abs(x["frame_width_mm"] - preferred_width_mm), x["frame_id"]))
    if cheaper or closer:
        alts = (closer[:k] + [c for c in cheaper if c["frame_id"] not in {x["frame_id"] for x in closer[:k]}])[:k] \
            if closer else cheaper[:k]
        mode = "width_fallback" if alts[0]["kind"] == "closer_width_fallback" else "price_fallback"
        reasons = ["NO_VERIFIED_OPTICAL_ALTERNATIVE"] + (["CLOSER_PREFERRED_WIDTH_WITHIN_BAND"] if closer else []) + \
                  (["LOWER_PRICE_SAME_LOCKS_FALLBACK"] if cheaper else [])
        out.update(status="OK", mode=mode, alternatives=alts, reasons=reasons)
        return out
    why = [k for k, v in funnel.items() if v == 0]
    out.update(status="NO_MATCH", mode="none", alternatives=[],
               reasons=["NO_VERIFIED_ALTERNATIVE_UNDER_EXACT_LOCKS", "LOCKS_NOT_RELAXED"] +
                       ([f"EMPTY_AT:{why[0]}"] if why else ["NO_CANDIDATE_LOWER_PRICE_OR_CLOSER_WIDTH"]))
    return out


FALLBACK_LABELS = {
    "lower_price_fallback": "Lower frame price, same locked style (frame price only; lenses not included)",
    "closer_width_fallback": "Closer to your preferred frame width (not a fit or comfort claim)",
    "optical_illustrative": "Illustrative horizontal lens-geometry comparison (educational; not a thickness promise)",
}


def find_alternatives(original_id, band, locks, restrictions, rx, catalog, cfg, preferred_width_mm=None):
    """Public entry: same result, plus an explicit price trade-off and plain-language label per alternative.
    Alternatives never replace the original; 'Keep my choice' stays available."""
    out = _find_alternatives(original_id, band, locks, restrictions, rx, catalog, cfg,
                             preferred_width_mm=preferred_width_mm)
    op = out.get("original_price")
    for a in out.get("alternatives", []):
        a["price_delta_inr"] = None if (op is None or a.get("price_inr") is None) else round(a["price_inr"] - op, 2)
        a["label"] = FALLBACK_LABELS.get(a.get("kind"), a.get("kind"))
        if a.get("kind") == "closer_width_fallback" and (a["price_delta_inr"] or 0) > 0:
            a["trade_off"] = f"closer width but costs Rs {a['price_delta_inr']:g} more"
    return out
