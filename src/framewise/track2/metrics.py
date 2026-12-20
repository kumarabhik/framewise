"""Independent scorer for Track 2 lists. Mirrors the organiser's rules as written in the README:

- hit@10: share of buyers (shoppers with >= 1 order in the label window) with at least one purchased
  frame in their 10. Non-buyers are in the request set but not in the denominator.
- A recommended frame outside the shopper's fit window is a miss and never counts as a hit.
- first-time buyers (no events before the cutoff) and returning buyers are reported separately.
- fit_miss_rate: share of all recommended frames that fall outside the fit window.

This module does not import any recommender; it checks lists, it does not build them.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def check_lists(recs: dict[str, list[int]], n_items: int, k: int = 10) -> list[str]:
    """Structural problems: too long, duplicates, out-of-range ids. Empty list = valid."""
    bad = []
    for sid, items in recs.items():
        if len(items) > k:
            bad.append(f"{sid}: {len(items)} > {k} items")
        if len(set(items)) != len(items):
            bad.append(f"{sid}: duplicate items")
        if any((i < 0 or i >= n_items) for i in items):
            bad.append(f"{sid}: item id out of range")
    return bad


def score(recs: dict[str, list[int]], truth: dict[str, set[int]], width: np.ndarray,
          fit_lo: pd.Series, fit_hi: pd.Series, first_time: set[str], k: int = 10) -> dict[str, Any]:
    """recs: shopper -> item indices (best first). truth: buyer -> purchased item indices.
    fit_lo / fit_hi: indexed by shopper_id. width: catalog frame_width_mm by item index."""
    hits = {"all": [], "first_time": [], "returning": []}
    recall = []
    n_rec = n_unfit = n_short = 0
    for sid, items in recs.items():
        items = list(items)[:k]
        lo, hi = float(fit_lo[sid]), float(fit_hi[sid])
        ok = [i for i in items if lo <= width[i] <= hi]
        n_rec += len(items)
        n_unfit += len(items) - len(ok)
        n_short += len(items) < k
        if sid not in truth:
            continue
        bought = truth[sid]
        got = len(bought.intersection(ok))
        h = 1.0 if got else 0.0
        hits["all"].append(h)
        hits["first_time" if sid in first_time else "returning"].append(h)
        recall.append(got / len(bought))
    buyers_missing = [s for s in truth if s not in recs]
    for s in buyers_missing:  # a buyer with no list is a miss, never dropped from the denominator
        hits["all"].append(0.0)
        hits["first_time" if s in first_time else "returning"].append(0.0)
        recall.append(0.0)
    mean = lambda x: round(float(np.mean(x)), 4) if x else None
    return {
        "hit@10": mean(hits["all"]), "recall@10": mean(recall),
        "hit@10_returning": mean(hits["returning"]), "hit@10_first_time": mean(hits["first_time"]),
        "n_buyers": len(hits["all"]), "n_returning": len(hits["returning"]), "n_first_time": len(hits["first_time"]),
        "n_requests": len(recs), "buyers_without_list": len(buyers_missing),
        "fit_miss_rate": round(n_unfit / n_rec, 4) if n_rec else None, "short_lists": n_short,
    }
