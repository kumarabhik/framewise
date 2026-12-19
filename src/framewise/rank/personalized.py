"""Personalized challenger (experimental; NOT the official champion). Reuses GlobalPopularity + the same hard
eligibility mask, then re-scores ONLY eligible candidates:

    score = w_pop * P + w_exp * E + w_hist * H        (owner-given defaults 0.50 / 0.30 / 0.20, not learned)

  P  popularity: smoothed global frequency / max over the eligible set              -> [0, 1]
  E  explicit soft preferences confirmed by the shopper (never hard locks, which already filter):
       mean over supplied signals of: attribute match (1/0) for soft preferred values, and
       width closeness 1 - min(|w - preferred_width| / 10 mm, 1)                     -> [0, 1]
  H  history: for each style attribute, share of the shopper's PAST purchases (strictly before the
       prediction cutoff) with the candidate's value; mean over attributes           -> [0, 1]

Missing signals are absent, not negative: their weight is redistributed proportionally over the available
components. With neither E nor H, the ranking is exactly the champion's (pure P, same tie-break).
No optical estimate, Rx or suitability claim enters the score.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from framewise.rank.popularity import GlobalPopularity, RankResult
from framewise.schemas import LOCK_KEYS, Restrictions

DEFAULT_WEIGHTS = {"pop": 0.50, "explicit": 0.30, "history": 0.20}


class PersonalizedRanker(GlobalPopularity):
    name = "personalized_v0"

    def __init__(self, catalog: pd.DataFrame, cfg, weights: Optional[dict] = None):
        super().__init__(catalog, cfg)
        self.weights = dict(weights or DEFAULT_WEIGHTS)
        self.width = pd.to_numeric(catalog["frame_width_mm"], errors="coerce").to_numpy(dtype=float)

    def fit(self, hist: pd.DataFrame, shoppers: pd.DataFrame) -> "PersonalizedRanker":
        super().fit(hist, shoppers)
        self.hist_attrs: dict[str, dict[str, dict[str, float]]] = {}
        h = hist[hist["frame_id"].isin(self.idx)][["shopper_id", "frame_id"]].copy()
        ii = h["frame_id"].map(self.idx).to_numpy()
        h["shopper_id"] = h["shopper_id"].astype(str)
        for k in LOCK_KEYS:  # vectorised: share of each value among a shopper's known past values
            h[k] = self.attrs[k][ii]
            g = h.dropna(subset=[k]).groupby(["shopper_id", k]).size()
            share = g / g.groupby(level=0).transform("sum")
            for (sid, val), x in share.items():
                self.hist_attrs.setdefault(sid, {}).setdefault(k, {})[val] = float(x)
        return self

    def _history(self, shopper_id: Optional[str], cand: np.ndarray) -> Optional[np.ndarray]:
        prof = self.hist_attrs.get(str(shopper_id)) if shopper_id else None
        if not prof:
            return None
        parts = [np.array([prof[k].get(v, 0.0) for v in self.attrs[k][cand]]) for k in prof]
        return np.mean(parts, axis=0)

    def _explicit(self, prefs: Optional[dict], width_mm: Optional[float], cand: np.ndarray) -> Optional[np.ndarray]:
        parts = []
        for k, v in (prefs or {}).items():
            if k in LOCK_KEYS and isinstance(v, str):
                parts.append((self.attrs[k][cand] == v).astype(float))
        if width_mm is not None:
            w = self.width[cand]
            parts.append(np.where(np.isnan(w), 0.0, 1 - np.minimum(np.abs(w - width_mm) / 10.0, 1.0)))
        return np.mean(parts, axis=0) if parts else None

    def rank_for(self, shopper_id: Optional[str], band: Optional[str], restrictions: Optional[Restrictions] = None,
                 allow_unbanded: bool = False, soft_prefs: Optional[dict] = None,
                 preferred_width_mm: Optional[float] = None, top_k: Optional[int] = None) -> RankResult:
        k = top_k or self.cfg.scoring.top_k
        m = self.eligible_mask(band, restrictions, allow_unbanded)  # hard constraints BEFORE scoring
        n_el = int(m.sum())
        if n_el == 0:
            reason = "SIZE_BAND_UNKNOWN" if band is None and not allow_unbanded else "NO_ELIGIBLE_ITEMS"
            return RankResult([], [], 0, reason, self.name)
        cand = np.flatnonzero(m)
        p = self.p0[cand]
        comps = {"pop": p / p.max()}
        e = self._explicit(soft_prefs, preferred_width_mm, cand)
        h = self._history(shopper_id, cand)
        if e is not None:
            comps["explicit"] = e
        if h is not None:
            comps["history"] = h
        wsum = sum(self.weights[c] for c in comps)
        s = sum(self.weights[c] / wsum * v for c, v in comps.items())
        order = np.lexsort((self.id_rank[cand], -s))[:k]
        top = cand[order]
        under = None if len(top) == k else f"UNDERFILL: only {n_el} eligible items satisfy band + active restrictions"
        res = RankResult([str(x) for x in self.ids[top]], [float(x) for x in s[order]], n_el, under, self.name)
        res.reasons = {"_components": sorted(comps)}
        return res
