"""Independent swap checker (design §6.3). Does NOT import the swap search or optics module.

Recomputes from its own catalogue snapshot: existence, distinct from original, band, locks, exclusions,
budget, style score, lower price (fallback), and the full per-eye arithmetic with tolerance, both-eye
non-worsening and threshold (optical). Any mismatch -> fail; caller blocks the alternative.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from framewise.schemas import CheckResult, Restrictions
from framewise.verify.rank import CatalogSnapshot, passes

_ATTRS = ("shape", "colour", "material", "frame_type")


def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _rx_inputs(rx: dict, assumed_index: float):
    """Independent re-derivation of supported spherical-minus inputs; None if not supported."""
    sph = [_f(rx.get("sph_od")), _f(rx.get("sph_os"))]
    cyl = [_f(rx.get("cyl_od")) or 0.0, _f(rx.get("cyl_os")) or 0.0]
    if None in sph or any(c != 0.0 for c in cyl) or any(s >= 0 for s in sph):
        return None  # only both-eye minus sphere, zero cylinder, is supported without approval
    pod, pos, pb = _f(rx.get("pd_od_mm")), _f(rx.get("pd_os_mm")), _f(rx.get("pd_binocular_mm"))
    if pod is not None and pos is not None:
        pds = [pod, pos]
    elif pb is not None:
        pds = [pb / 2, pb / 2]
    else:
        return None
    n = _f(rx.get("lens_index")) or assumed_index
    return sph, pds, n


def _sag(F: float, A: float, DBL: float, pd_e: float, n: float) -> float:
    r = A / 2 + abs((A + DBL) / 2 - pd_e)
    return abs(F) * r ** 2 / (2000 * (n - 1))


def check_swap(result: dict[str, Any], band: str, locks: dict[str, str], restrictions: Restrictions,
               rx: Optional[dict], snap: CatalogSnapshot, weights: dict[str, float], floor: float,
               threshold_mm: float, tol: float, assumed_index: float,
               preferred_width_mm: Optional[float] = None, widths: Optional[dict] = None) -> CheckResult:
    fails: list[str] = []
    orig = snap.get(result.get("original_id", ""))
    if orig is None:
        return CheckResult(passed=False, failures=["ORIGINAL_UNKNOWN"], checker="check_swap-v1")
    if orig.size_band != band:
        fails.append("ORIGINAL_OUT_OF_BAND")
    if result.get("locks") != locks:
        fails.append("LOCKS_MODIFIED")
    lock_r = Restrictions(locks=locks, exclusions=restrictions.exclusions, allows=restrictions.allows,
                          budget_max=restrictions.budget_max)
    mode = result.get("mode")
    rx_in = _rx_inputs(rx or {}, assumed_index)
    if mode == "optical_illustrative" and rx_in is None:
        fails.append("OPTICAL_MODE_WITHOUT_SUPPORTED_RX")
    seen = set()
    for alt in result.get("alternatives", []):
        fid = alt.get("frame_id")
        f = snap.get(fid)
        if f is None:
            fails.append(f"UNKNOWN_SKU:{fid}")
            continue
        if fid == orig.frame_id or fid in seen:
            fails.append(f"NOT_DISTINCT:{fid}")
        seen.add(fid)
        fails += [f"{b}:{fid}" for b in passes(f, band, lock_r)]
        style = sum(weights[k] for k in _ATTRS if getattr(f, k) is not None and getattr(f, k) == getattr(orig, k))
        if abs(style - alt.get("style", -1)) > 1e-6 or style + 1e-9 < floor:
            fails.append(f"STYLE_MISMATCH:{fid}")
        if alt.get("kind") == "lower_price_fallback":
            if alt.get("delta_max_mm") is not None:
                fails.append(f"OPTICAL_CLAIM_ON_FALLBACK:{fid}")
            if f.price is None or orig.price is None or not f.price < orig.price:
                fails.append(f"NOT_LOWER_PRICE:{fid}")
        elif alt.get("kind") == "closer_width_fallback":
            if alt.get("delta_max_mm") is not None:
                fails.append(f"OPTICAL_CLAIM_ON_FALLBACK:{fid}")
            cw, ow = (widths or {}).get(fid), (widths or {}).get(orig.frame_id)
            if preferred_width_mm is None or cw is None or ow is None or \
                    not abs(cw - preferred_width_mm) < abs(ow - preferred_width_mm):
                fails.append(f"NOT_CLOSER_WIDTH:{fid}")
        elif alt.get("kind") == "optical_illustrative":
            if rx_in is None or None in (f.lens_width_mm, f.bridge_mm, orig.lens_width_mm, orig.bridge_mm):
                fails.append(f"OPTICAL_INPUTS_MISSING:{fid}")
                continue
            sph, pds, n = rx_in
            o = [_sag(sph[i], orig.lens_width_mm, orig.bridge_mm, pds[i], n) for i in range(2)]
            c = [_sag(sph[i], f.lens_width_mm, f.bridge_mm, pds[i], n) for i in range(2)]
            if any(c[i] > o[i] + tol for i in range(2)):
                fails.append(f"EYE_WORSENS:{fid}")
            delta = max(o) - max(c)
            if abs(delta - alt.get("delta_max_mm", float("nan"))) > 1e-4:
                fails.append(f"ARITHMETIC_MISMATCH:{fid}")
            if delta + tol < threshold_mm:
                fails.append(f"BELOW_THRESHOLD:{fid}")
        else:
            fails.append(f"UNKNOWN_KIND:{fid}")
    return CheckResult(passed=not fails, failures=fails, checker="check_swap-v1")
