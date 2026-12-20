"""Engine A: hard eligibility filter + smoothed (conditional) popularity. Design §5.1–5.2.

p0(i)       = (n_i + beta) / (N + beta*M)
p(i|s)      = (n_is + alpha_s * p0(i))   / (N_s + alpha_s)
p(i|s,r)    = (n_isr + alpha_sr * p(i|s)) / (N_sr + alpha_sr)

Counts come ONLY from the history frame passed to fit() (caller guarantees it is strictly earlier
than every query). Sorting: score desc, then frame_id asc (stable, deterministic). No padding.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
import pandas as pd

from framewise.config import Config
from framewise.data.adapter import rx_group
from framewise.schemas import LOCK_KEYS, Restrictions

ALL = "__all__"


@dataclass
class RankResult:
    frame_ids: list[str]
    scores: list[float]
    eligible_count: int
    underfill_reason: Optional[str] = None
    model: str = ""
    reasons: dict[str, list[str]] = field(default_factory=dict)


class _Base:
    name = "base"

    def __init__(self, catalog: pd.DataFrame, cfg: Config):
        self.cfg = cfg
        self.ids = catalog["frame_id"].astype(str).to_numpy()
        self.idx = {f: i for i, f in enumerate(self.ids)}
        self.M = len(self.ids)
        self.band = catalog["size_band"].to_numpy(dtype=object)
        self.attrs = {k: catalog[k].to_numpy(dtype=object) for k in LOCK_KEYS}
        self.price = pd.to_numeric(catalog["price_inr"], errors="coerce").to_numpy(dtype=float)
        self.id_rank = np.argsort(np.argsort(self.ids, kind="stable"), kind="stable")  # lexical tie-break
        self.n_hist = 0

    # ---- eligibility: hard facts first; unknown never passes a restriction ----
    def eligible_mask(self, band: Optional[str], restrictions: Optional[Restrictions], allow_unbanded=False) -> np.ndarray:
        if band is None:
            if not allow_unbanded:
                return np.zeros(self.M, dtype=bool)
            m = np.ones(self.M, dtype=bool)
        else:
            m = self.band == band
        if restrictions:
            for k, v in restrictions.locks.items():
                m &= self.attrs[k] == v
            for k, vals in restrictions.exclusions.items():
                a = self.attrs[k]
                known = np.array([isinstance(x, str) for x in a])
                m &= known & ~np.isin(a.astype(str), vals)
            for k, vals in restrictions.allows.items():
                a = self.attrs[k]
                known = np.array([isinstance(x, str) for x in a])
                m &= known & np.isin(a.astype(str), vals)
            if restrictions.budget_max is not None:
                m &= ~np.isnan(self.price) & (self.price <= restrictions.budget_max)
        return m

    def scores(self, band: Optional[str], rx: str) -> np.ndarray:
        raise NotImplementedError

    def rank(self, band: Optional[str], rx: str, restrictions: Optional[Restrictions] = None,
             allow_unbanded: bool = False, top_k: Optional[int] = None) -> RankResult:
        return self._rank_with(lambda: self.scores(band, rx), band, restrictions, allow_unbanded, top_k)

    def _rank_with(self, score_fn, band, restrictions, allow_unbanded, top_k) -> RankResult:
        k = top_k or self.cfg.scoring.top_k
        m = self.eligible_mask(band, restrictions, allow_unbanded)
        n_el = int(m.sum())
        if n_el == 0:
            reason = "SIZE_BAND_UNKNOWN" if band is None and not allow_unbanded else "NO_ELIGIBLE_ITEMS"
            return RankResult([], [], 0, reason, self.name)
        s = score_fn()
        cand = np.flatnonzero(m)
        order = np.lexsort((self.id_rank[cand], -s[cand]))[:k]
        top = cand[order]
        under = None if len(top) == k else f"UNDERFILL: only {n_el} eligible items satisfy band + active restrictions"
        return RankResult([str(x) for x in self.ids[top]], [float(x) for x in s[top]], n_el, under, self.name)


class GlobalPopularity(_Base):
    """Eligible global frequency baseline (smoothed)."""
    name = "global_popularity"

    def fit(self, hist: pd.DataFrame, shoppers: pd.DataFrame) -> "GlobalPopularity":
        n = np.zeros(self.M)
        idx = hist["frame_id"].map(self.idx).dropna().astype(int).to_numpy()
        np.add.at(n, idx, 1)
        self.n_hist = len(idx)
        b = self.cfg.scoring.beta
        self.p0 = (n + b) / (len(idx) + b * self.M)
        return self

    def scores(self, band, rx):
        return self.p0


class ConditionalPopularity(GlobalPopularity):
    """Hierarchy global -> shopper size band -> size band + Rx statistical group."""
    name = "conditional_popularity"

    def fit(self, hist: pd.DataFrame, shoppers: pd.DataFrame) -> "ConditionalPopularity":
        super().fit(hist, shoppers)
        src = self.cfg.size_policy.shopper_band_source
        bands = set(self.cfg.size_policy.bands)
        sh = shoppers.set_index("shopper_id")
        h = hist[["shopper_id", "frame_id"]].copy()
        h["i"] = h["frame_id"].map(self.idx)
        h = h.dropna(subset=["i"])
        h["i"] = h["i"].astype(int)
        fs = sh["face_size"].reindex(h["shopper_id"]).to_numpy()
        h["band"] = [b if (src == "dataset" and isinstance(b, str) and b in bands) else ALL for b in fs]
        od = sh["sph_od"].reindex(h["shopper_id"]).to_numpy()
        os_ = sh["sph_os"].reindex(h["shopper_id"]).to_numpy()
        h["rx"] = [rx_group(a, b, self.cfg) for a, b in zip(od, os_)]
        self._n_s: dict[str, np.ndarray] = {}
        self._n_sr: dict[tuple[str, str], np.ndarray] = {}
        for b, g in h.groupby("band"):
            v = np.zeros(self.M); np.add.at(v, g["i"].to_numpy(), 1); self._n_s[b] = v
        for (b, r), g in h.groupby(["band", "rx"]):
            v = np.zeros(self.M); np.add.at(v, g["i"].to_numpy(), 1); self._n_sr[(b, r)] = v
        self._cache: dict[tuple[str, str], np.ndarray] = {}
        return self

    def scores(self, band: Optional[str], rx: str) -> np.ndarray:
        b = band if (band is not None and band in self._n_s) else ALL
        key = (b, rx)
        if key in self._cache:
            return self._cache[key]
        a_s, a_sr = self.cfg.scoring.alpha_size, self.cfg.scoring.alpha_size_rx
        n_s = self._n_s.get(b)
        if n_s is None and b == ALL:  # no ALL group when bands come from data: pool everything
            n_s = sum(self._n_s.values()) if self._n_s else np.zeros(self.M)
        p_s = (n_s + a_s * self.p0) / (n_s.sum() + a_s)
        n_sr = self._n_sr.get((b, rx))
        p = p_s if n_sr is None else (n_sr + a_sr * p_s) / (n_sr.sum() + a_sr)
        self._cache[key] = p
        return p
