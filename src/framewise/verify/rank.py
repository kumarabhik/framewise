"""Independent top-k verifier. Does NOT import or trust the ranker.

Rebuilds eligibility from its own catalogue snapshot and checks: count <= k, distinct, known SKU,
mandatory band, every active lock/exclusion/budget, and that any underfill is justified by an
independently computed eligible count.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional

import pandas as pd

from framewise.schemas import CheckResult, Restrictions

_ATTRS = ("shape", "colour", "material", "frame_type")


@dataclass(frozen=True)
class FrameFact:
    frame_id: str
    size_band: Optional[str]
    shape: Optional[str]
    colour: Optional[str]
    material: Optional[str]
    frame_type: Optional[str]
    price: Optional[float]
    lens_width_mm: Optional[float]
    bridge_mm: Optional[float]


def _clean(x: Any) -> Any:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return x


class CatalogSnapshot:
    def __init__(self, facts: dict[str, FrameFact], version: str = ""):
        self.facts = facts
        self.version = version

    @classmethod
    def from_dataframe(cls, df: pd.DataFrame, version: str = "") -> "CatalogSnapshot":
        facts = {}
        for r in df.to_dict("records"):
            fid = str(r["frame_id"])
            facts[fid] = FrameFact(fid, _clean(r.get("size_band")), *(_clean(r.get(a)) for a in _ATTRS),
                                   _clean(r.get("price_inr")), _clean(r.get("lens_width_mm")), _clean(r.get("bridge_mm")))
        return cls(facts, version)

    def get(self, frame_id: str) -> Optional[FrameFact]:
        return self.facts.get(frame_id)


def passes(f: FrameFact, band: Optional[str], r: Optional[Restrictions], allow_unbanded: bool = False) -> list[str]:
    """Reasons this frame is NOT eligible (empty list = eligible)."""
    bad = []
    if band is None:
        if not allow_unbanded:
            bad.append("BAND_UNKNOWN")
    elif f.size_band != band:
        bad.append("OUT_OF_BAND" if f.size_band is not None else "FRAME_BAND_UNKNOWN")
    if r:
        for k, v in r.locks.items():
            if getattr(f, k) != v:
                bad.append(f"LOCK_VIOLATION:{k}")
        for k, vals in r.exclusions.items():
            fv = getattr(f, k)
            if fv is None or fv in vals:
                bad.append(f"EXCLUSION_VIOLATION:{k}")
        for k, vals in r.allows.items():
            fv = getattr(f, k)
            if fv is None or fv not in vals:
                bad.append(f"ALLOW_VIOLATION:{k}")
        if r.budget_max is not None and (f.price is None or f.price > r.budget_max):
            bad.append("BUDGET_VIOLATION")
    return bad


def verify_top10(frame_ids: list[str], required_band: Optional[str], restrictions: Optional[Restrictions],
                 snap: CatalogSnapshot, top_k: int = 10, allow_unbanded: bool = False) -> CheckResult:
    fails: list[str] = []
    if len(frame_ids) > top_k:
        fails.append(f"TOO_MANY:{len(frame_ids)}>{top_k}")
    seen = set()
    for fid in frame_ids:
        if fid in seen:
            fails.append(f"DUPLICATE:{fid}")
        seen.add(fid)
        f = snap.get(fid)
        if f is None:
            fails.append(f"UNKNOWN_SKU:{fid}")
            continue
        for b in passes(f, required_band, restrictions, allow_unbanded):
            fails.append(f"{b}:{fid}")
    eligible = sum(1 for f in snap.facts.values() if not passes(f, required_band, restrictions, allow_unbanded))
    expected = min(top_k, eligible)
    if len(seen) < expected:
        fails.append(f"UNJUSTIFIED_UNDERFILL:{len(seen)}<{expected}")
    return CheckResult(passed=not fails, failures=fails, checker="verify_top10-v1")
