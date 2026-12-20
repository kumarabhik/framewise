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


# ---------------------------------------------------------------- live adaptive scoring (arm B, experimental)
SESSION_WEIGHTS = {"pop": 0.60, "history": 0.25, "session": 0.15}
SIGN = {"like": 1.0, "shortlist": 1.0, "click": 0.5, "dislike": -1.0}


def session_signal(events, attrs_of, cand_ids):
    """Per-candidate session score in [0,1] from explicit likes(+)/dislikes(-) on this session's frames.
    0.5 = neutral. None when there is no usable feedback (weight is then redistributed)."""
    acc: dict[str, dict[str, float]] = {a: defaultdict(float) for a in ATTRS}
    used = 0
    for ev, fid in events:
        s = SIGN.get(ev)
        if s is None or fid not in attrs_of:
            continue
        used += 1
        for a in ATTRS:
            v = attrs_of[fid].get(a)
            if isinstance(v, str):
                acc[a][v] += s
    if used == 0:
        return None, {}
    scale = {a: max((abs(x) for x in acc[a].values()), default=0.0) or 1.0 for a in ATTRS}
    out, why = [], {}
    for f in cand_ids:
        parts, pos, neg = [], [], []
        for a in ATTRS:
            v = attrs_of.get(f, {}).get(a)
            x = acc[a].get(v, 0.0) / scale[a] if isinstance(v, str) else 0.0
            parts.append(x)
            if x > 0:
                pos.append(f"{a}={v}")
            elif x < 0:
                neg.append(f"{a}={v}")
        out.append((sum(parts) / len(ATTRS) + 1) / 2)
        why[f] = {"liked": pos, "disliked": neg}
    return out, why


def session_rank(ranker, shopper_id, band, restrictions, events, attrs_of, top_k=10, weights=None,
                 preferred_width_mm=None, session_fn=None, dismissed=()):
    """60% popularity + 25% the shopper's past-purchase attributes + 15% live session feedback over the SAME
    eligible set (hard constraints applied first). Missing components are redistributed. No training.

    session_fn(ids) -> list[float] in [0,1] | None replaces the additive session signal (e.g. the L1 pairwise
    learner). `dismissed` ("neither") removes frames from THIS session view only; the result is still a subset
    of the eligible set."""
    import numpy as np
    w = dict(weights or SESSION_WEIGHTS)
    m = ranker.eligible_mask(band, restrictions)
    cand = np.flatnonzero(m)
    if dismissed:
        gone = {str(x) for x in dismissed}
        cand = np.array([c for c in cand if str(ranker.ids[c]) not in gone], dtype=int)
    if len(cand) == 0:
        return [], {}, sorted(w)
    p = ranker.p0[cand]
    comps = {"pop": p / p.max() if p.max() > 0 else np.zeros(len(cand))}
    h = ranker._history(shopper_id, cand)
    if h is not None:
        comps["history"] = h
    ids = [str(x) for x in ranker.ids[cand]]
    from framewise.flags import enabled
    if not enabled("ENABLE_LIVE_FEEDBACK"):
        sv, swhy = None, {}
    elif session_fn is not None:
        sv, swhy = session_fn(ids), {}
    else:
        sv, swhy = session_signal(events, attrs_of, ids)
    if sv is not None:
        comps["session"] = np.asarray(sv)
    wsum = sum(w[c] for c in comps)
    score = sum(w[c] / wsum * v for c, v in comps.items())
    order = np.lexsort((ranker.id_rank[cand], -score))[:top_k]
    top = [ids[i] for i in order]
    detail = {ids[i]: {"score": round(float(score[i]), 4),
                       **{f"{c}": round(float(v[i]), 4) for c, v in comps.items()},
                       **(swhy.get(ids[i]) or {})} for i in order}
    return top, detail, sorted(comps)
