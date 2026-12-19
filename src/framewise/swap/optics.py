"""Engine B optical arithmetic (design §6.1). ILLUSTRATIVE ONLY: no optician-approved method.

Per eye, conventional symmetric frame-centre reference:
  frame_half = (A + DBL)/2 ; d = |frame_half - PD_e| ; r = A/2 + d
  sag ≈ |F| r² / (2000 (n-1))          (added edge over centre, NOT finished thickness)
Cylinder horizontal meridian: F_h = SPH + CYL sin²(AXIS)  — computed for tests, customer use gated.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

from framewise.config import OpticalCfg

LABEL = ("Illustrative horizontal lens-geometry comparison under simplified assumptions (educational fixture). "
         "Actual finished lens thickness must be assessed by an optician. Not clinical advice; no fit guarantee.")


def _num(x: Any) -> Optional[float]:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def horizontal_power(sph: float, cyl: float, axis_deg: Optional[float]) -> float:
    if not cyl:
        return sph
    return sph + cyl * math.sin(math.radians(axis_deg)) ** 2


def eye_estimate(F: float, A: float, DBL: float, pd_e: float, n: float) -> dict[str, float]:
    half = (A + DBL) / 2.0
    d = abs(half - pd_e)
    r = A / 2.0 + d
    sag = abs(F) * r * r / (2000.0 * (n - 1.0))
    return {"d_mm": d, "r_mm": r, "sag_mm": sag}


@dataclass
class RxSupport:
    supported: bool
    abstain: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    F: dict[str, float] = field(default_factory=dict)
    pd: dict[str, float] = field(default_factory=dict)
    index: Optional[float] = None


def assess_rx(rx: Optional[dict[str, Any]], cfg: OpticalCfg) -> RxSupport:
    """Decide whether the illustrative estimate may run. Never repairs or infers Rx values."""
    if not rx:
        return RxSupport(False, ["NO_RX"])
    ab: list[str] = []
    asm: list[str] = []
    sph = {e: _num(rx.get(f"sph_{e}")) for e in ("od", "os")}
    cyl = {e: _num(rx.get(f"cyl_{e}")) or 0.0 for e in ("od", "os")}
    axis = {e: _num(rx.get(f"axis_{e}")) for e in ("od", "os")}
    if any(v is None for v in sph.values()):
        ab.append("MISSING_SPH")
    for e in ("od", "os"):
        if cyl[e] != 0.0:
            if axis[e] is None:
                ab.append("CYL_MISSING_AXIS")
            elif not (1 <= axis[e] <= 180):
                ab.append("AXIS_OUT_OF_RANGE")
            elif not cfg.allow_cylinder:
                ab.append("CYLINDER_METHOD_NOT_APPROVED")
    vals = [v for v in sph.values() if v is not None]
    if any(v > 0 for v in vals) and any(v < 0 for v in vals):
        ab.append("UNSUPPORTED_MIXED_SIGN")
    elif any(v > 0 for v in vals):
        ab.append("UNSUPPORTED_PLUS")
    elif vals and all(v == 0 for v in vals) and all(c == 0 for c in cyl.values()):
        ab.append("ZERO_POWER_NO_ESTIMATE")
    pd_od, pd_os, pd_b = _num(rx.get("pd_od_mm")), _num(rx.get("pd_os_mm")), _num(rx.get("pd_binocular_mm"))
    pd: dict[str, float] = {}
    if pd_od is not None and pd_os is not None:
        pd = {"od": pd_od, "os": pd_os}
    elif pd_b is not None:
        pd = {"od": pd_b / 2, "os": pd_b / 2}
        asm.append("BINOCULAR_PD_SYMMETRY_ASSUMED")
    else:
        ab.append("MISSING_PD")
    n = _num(rx.get("lens_index"))
    if n is None:
        n = cfg.assumed_index
        asm.append(f"LENS_INDEX_ASSUMED_{n}")
    asm.append("SAME_INDEX_BOTH_FRAMES")
    ab = sorted(set(ab))
    if ab:
        return RxSupport(False, ab, asm)
    F = {e: horizontal_power(sph[e], cyl[e], axis[e]) for e in ("od", "os")}
    return RxSupport(True, [], asm, F, pd, n)


def frame_estimates(sup: RxSupport, A: Optional[float], DBL: Optional[float]) -> Optional[dict[str, dict[str, float]]]:
    if not sup.supported or A is None or DBL is None:
        return None
    return {e: eye_estimate(sup.F[e], A, DBL, sup.pd[e], sup.index) for e in ("od", "os")}
