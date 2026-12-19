"""In-session engagement feedback for A/B arm B ONLY (demo mode; never the official Engine A rank).

The shopper's OWN clicks / likes / shortlists in this experiment build an attribute affinity
(shape, colour, material, frame_type). Arm B re-scores a larger ALREADY-ELIGIBLE candidate pool:

    score(f) = (1 - w) * base(f) + w * affinity(f)
    base(f)     = 1 - rank_in_pool / pool_size          (the arm's own model order)
    affinity(f) = mean over the 4 attributes of share of engagement weight on f's value

Guarantees (tested): output is a subset of the eligible pool (never adds an ineligible frame), no
duplicates, deterministic ties, empty engagement => identical to the base order, other owners'
events are ignored. Weights are authored demo choices, not learned or validated (no real traffic).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

WEIGHTS = {"click": 1.0, "shortlist": 2.0, "like": 3.0}
ATTRS = ("shape", "colour", "material", "frame_type")
FEEDBACK_WEIGHT = 0.35


def affinity(events: Iterable[tuple[str, str]], attrs_of: dict[str, dict[str, Any]]) -> dict[str, dict[str, float]]:
    """events: (event, frame_id) for ONE owner. Returns {attr: {value: share of engagement weight}}."""
    tot: dict[str, float] = defaultdict(float)
    acc: dict[str, dict[str, float]] = {a: defaultdict(float) for a in ATTRS}
    for ev, fid in events:
        w = WEIGHTS.get(ev, 0.0)
        if w == 0 or fid not in attrs_of:
            continue
        for a in ATTRS:
            v = attrs_of[fid].get(a)
            if isinstance(v, str):
                acc[a][v] += w
                tot[a] += w
    return {a: {v: x / tot[a] for v, x in acc[a].items()} for a in ATTRS if tot[a] > 0}


def rerank(pool: list[str], attrs_of: dict[str, dict[str, Any]], aff: dict[str, dict[str, float]],
           k: int = 10, weight: float = FEEDBACK_WEIGHT) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Re-score an eligible pool; return top-k ids and a per-frame explanation."""
    pool = list(dict.fromkeys(pool))
    n = len(pool)
    if not aff or n == 0:
        return pool[:k], {f: {"base": round(1 - i / max(n, 1), 4), "affinity": 0.0, "score": round(1 - i / max(n, 1), 4),
                              "because": []} for i, f in enumerate(pool[:k])}
    rows = []
    for i, f in enumerate(pool):
        base = 1 - i / n
        hits = [(a, attrs_of[f].get(a), aff[a].get(attrs_of[f].get(a), 0.0)) for a in ATTRS if a in aff]
        af = sum(h[2] for h in hits) / len(ATTRS)
        rows.append((-(1 - weight) * base - weight * af, i, f, base, af, [f"{a}={v}" for a, v, s in hits if s > 0]))
    rows.sort()
    top = rows[:k]
    return [r[2] for r in top], {r[2]: {"base": round(r[3], 4), "affinity": round(r[4], 4),
                                        "score": round(-r[0], 4), "because": r[5]} for r in top}
