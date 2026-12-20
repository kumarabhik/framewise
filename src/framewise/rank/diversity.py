"""Optional "More variety" view: maximal marginal relevance over the ELIGIBLE pool (design §5 "Diversity without
losing relevance"). Never the official list: `recommend_frames` does not import this module.

utility(i) = lam * rel(i) - (1 - lam) * max_sim(i, selected)

- rel(i): the champion's popularity score divided by the catalogue-wide maximum, a fixed mapping computed once at
  fit time (never re-normalised per page, so a frame's relevance does not depend on what else is shown).
- sim(a, b): weighted equality of the four style attributes (shape .35, colour .30, material .20, frame_type .15).
  An unknown value never counts as similar. Images, measured contours and families are NOT used (we hold no
  licensed geometry); this is disclosed in the UI and the eval.
- Relevance floor: only the top `pool` eligible frames by relevance are considered, so an irrelevant frame is never
  added just to increase variety.
- Position 1 is always the most relevant eligible frame (max_sim = 0). Ties break on frame_id ascending.
- Incremental: one running max-similarity per candidate, updated against the latest pick only (O(pool*k)).
  `mmr_reference` recomputes from scratch and must agree exactly (tested).
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np

from framewise.schemas import LOCK_KEYS

SIM_WEIGHTS = {"shape": 0.35, "colour": 0.30, "material": 0.20, "frame_type": 0.15}
DEFAULT_LAMBDA = 0.8
DEFAULT_POOL = 50


def check_lambda(lam: object) -> float:
    if isinstance(lam, bool) or not isinstance(lam, (int, float)) or not np.isfinite(lam) or not (0.0 <= lam <= 1.0):
        raise ValueError("lambda must be a number in [0, 1]")
    return float(lam)


def _attr_matrix(attrs: dict[str, Sequence], idx: np.ndarray) -> list[np.ndarray]:
    return [np.asarray(attrs[k], dtype=object)[idx] for k in LOCK_KEYS]


def _sim_to(cols: list[np.ndarray], j: int) -> np.ndarray:
    s = np.zeros(len(cols[0]))
    for k, col in zip(LOCK_KEYS, cols):
        v = col[j]
        if isinstance(v, str):
            s += SIM_WEIGHTS[k] * np.array([isinstance(x, str) and x == v for x in col], dtype=float)
    return s


def pair_sim(a: dict, b: dict) -> float:
    return float(sum(w for k, w in SIM_WEIGHTS.items()
                     if isinstance(a.get(k), str) and a.get(k) == b.get(k)))


def mmr_select(ids: Sequence[str], rel: Sequence[float], attrs: dict[str, Sequence], k: int,
               lam: float = DEFAULT_LAMBDA) -> list[int]:
    """Return positions (into ids) of up to k picks. Inputs are the already-eligible, floor-limited pool."""
    lam = check_lambda(lam)
    n = len(ids)
    if n == 0 or k <= 0:
        return []
    rel = np.asarray(rel, dtype=float)
    ids_a = np.asarray(ids, dtype=object)
    id_rank = np.argsort(np.argsort(ids_a.astype(str), kind="stable"), kind="stable")
    cols = _attr_matrix(attrs, np.arange(n))
    maxsim = np.zeros(n)
    free = np.ones(n, dtype=bool)
    out: list[int] = []
    for _ in range(min(k, n)):
        u = lam * rel - (1.0 - lam) * maxsim
        cand = np.flatnonzero(free)
        j = int(cand[np.lexsort((id_rank[cand], -u[cand]))[0]])
        out.append(j)
        free[j] = False
        maxsim = np.maximum(maxsim, _sim_to(cols, j))
    return out


def mmr_reference(ids: Sequence[str], rel: Sequence[float], attrs: dict[str, Sequence], k: int,
                  lam: float = DEFAULT_LAMBDA) -> list[int]:
    """Naive oracle: recompute max similarity to every selected item each round."""
    lam = check_lambda(lam)
    rows = [{key: attrs[key][i] for key in LOCK_KEYS} for i in range(len(ids))]
    sel: list[int] = []
    left = list(range(len(ids)))
    while left and len(sel) < k:
        def key(i):
            ms = max((pair_sim(rows[i], rows[j]) for j in sel), default=0.0)
            return (-(lam * rel[i] - (1 - lam) * ms), str(ids[i]))
        best = min(left, key=key)
        sel.append(best)
        left.remove(best)
    return sel


def intra_list_similarity(rows: list[dict]) -> Optional[float]:
    if len(rows) < 2:
        return None
    s = [pair_sim(rows[i], rows[j]) for i in range(len(rows)) for j in range(i + 1, len(rows))]
    return float(np.mean(s))


def diverse_rank(model, band: Optional[str], rxg: str, restrictions, top_k: int, lam: float = DEFAULT_LAMBDA,
                 pool: int = DEFAULT_POOL, allow_unbanded: bool = False):
    """Same eligibility and relevance as `model.rank`, then MMR over the top `pool` eligible frames."""
    from framewise.rank.popularity import RankResult
    lam = check_lambda(lam)
    m = model.eligible_mask(band, restrictions, allow_unbanded)
    n_el = int(m.sum())
    if n_el == 0:
        reason = "SIZE_BAND_UNKNOWN" if band is None and not allow_unbanded else "NO_ELIGIBLE_ITEMS"
        return RankResult([], [], 0, reason, f"mmr:{model.name}")
    s = model.scores(band, rxg)
    smax = float(np.max(s)) if len(s) and np.max(s) > 0 else 1.0
    cand = np.flatnonzero(m)
    cand = cand[np.lexsort((model.id_rank[cand], -s[cand]))][: max(pool, top_k)]
    rel = s[cand] / smax
    attrs = {k: model.attrs[k][cand] for k in LOCK_KEYS}
    picks = cand[mmr_select(model.ids[cand], rel, attrs, top_k, lam)]
    under = None if len(picks) == top_k else f"UNDERFILL: only {n_el} eligible items satisfy band + active restrictions"
    return RankResult([str(x) for x in model.ids[picks]], [float(x) for x in s[picks]], n_el, under,
                      f"mmr:{model.name}:lam={lam:g}")
