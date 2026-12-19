"""Shopper budget context: declared budget (with provenance) and a SOFT suggested spending range.

Policy (owner instruction 19 Dec 2026, logged in system.md §9.17):
* The only HARD budget is a shopper-confirmed `budget` preference event (guarded, revisioned, owner-scoped).
* A dataset-declared budget (`shoppers.budget_inr`) is shown with provenance and pre-filled, but is applied only
  once the shopper confirms it. Nothing is enforced silently, and nothing is relaxed silently.
* The suggested range uses only the shopper's own EARLIER purchases: train split AND purchased before the session
  time. The actual purchase price is a target-side column that is dropped at ingest, so the range uses each
  purchased frame's listed catalogue price (labelled). The range is never a filter and never feeds Engine A.
Pure functions only: no I/O, no writes.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Optional

import numpy as np
import pandas as pd

DECLARED_PROVENANCE = "dataset_record:shoppers.budget_inr"
SUGGESTED_BASIS = "listed catalogue price of your earlier purchases (train split, before this session)"


def _positive(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0 else None


def declared_budget(row: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Explicit dataset budget if present and valid; never invented."""
    v = _positive((row or {}).get("budget_inr"))
    if v is None:
        return None
    return {"value": v, "provenance": DECLARED_PROVENANCE, "status": "DECLARED_UNCONFIRMED"}


def past_prices(purchases: pd.DataFrame, catalog: pd.DataFrame, shopper_id: str, as_of: datetime) -> list[float]:
    """Listed prices of the shopper's purchases strictly before `as_of`, train split only. Unknown prices dropped."""
    if purchases is None or purchases.empty or not shopper_id:
        return []
    ts = pd.Timestamp(as_of)
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    p = purchases[(purchases["shopper_id"] == shopper_id) & (purchases["split"] == "train")
                  & (purchases["purchased_at"] < ts)]
    if p.empty:
        return []
    price = catalog.set_index("frame_id")["price_inr"] if "frame_id" in catalog.columns else catalog["price_inr"]
    vals = p["frame_id"].map(price)
    return [float(x) for x in vals if _positive(x) is not None]


def suggested_range(prices: list[float]) -> Optional[dict[str, Any]]:
    """Soft personalisation signal from earlier prices (p25..p75). None when there is no usable history."""
    xs = [x for x in (prices or []) if _positive(x) is not None]
    if not xs:
        return None
    a = np.asarray(xs, dtype=float)
    low, high = float(np.percentile(a, 25)), float(np.percentile(a, 75))
    return {"low": round(low, 2), "high": round(high, 2), "median": round(float(np.median(a)), 2), "n": len(xs),
            "suggested_cap": float(math.ceil(high / 100.0) * 100), "basis": SUGGESTED_BASIS,
            "status": "SUGGESTED_SOFT"}


def budget_context(row: Optional[dict[str, Any]], prices: list[float], confirmed: Optional[float],
                   confirmed_source: Optional[str]) -> dict[str, Any]:
    """What the UI shows. `display` is 'Not specified' when nothing is confirmed (never 'No limit')."""
    dec = declared_budget(row)
    sug = None if dec else suggested_range(prices)
    return {"confirmed": confirmed, "confirmed_source": confirmed_source, "declared": dec, "suggested": sug,
            "display": f"₹{confirmed:,.0f}" if confirmed else "Not specified",
            "enforced": confirmed is not None}


def soft_price_order(frame_ids: list[str], price_of: dict[str, Any], rng: Optional[dict[str, Any]]) -> list[str]:
    """Stable reorder: frames inside the suggested range first, original order otherwise. Same set, no filter."""
    if not rng:
        return list(frame_ids)
    lo, hi = rng["low"], rng["high"]

    def inside(f: str) -> int:
        p = _positive(price_of.get(f))
        return 0 if p is not None and lo <= p <= hi else 1
    return sorted(frame_ids, key=inside)
