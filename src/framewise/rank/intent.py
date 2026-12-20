"""intent_popularity: smoothed popularity, lifted by the shopper's OWN prior browsing (post-hackathon challenger).

    score(i | u) = log p0(i) + gamma * log(1 + I_u(i))
    I_u(i)       = sum over u's events e on item i with ts(e) < cutoff of  w(type_e) * 0.5 ** (age_days(e) / half_life)

- p0 is GlobalPopularity's smoothed purchase frequency (same history, same tie-break).
- Event types and weights: view 1, try_on 3, add_to_cart 5. Orders and returns are never intent signals.
- Past-only: `fit` drops every event at or after `cutoff`. Offline, the cutoff is the split start. Live, it is
  "now" (every stored event is in the past).
- A shopper with no prior browsing gets exactly the popularity ranking. Hard eligibility (band, locks, allows,
  exclusions, budget) is applied first, unchanged, and the top ten still goes through the independent verifier.
- Settings were frozen on the inner train holdout (last 20% of train by time) before one validation check
  (docs/DECISIONS.md, 20 Dec 2026). They are not tuned on validation or test.
- No optical score, trend article, demographic field or post-event information enters the score.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from framewise.rank.popularity import GlobalPopularity, RankResult
from framewise.schemas import Restrictions


class IntentPopularity(GlobalPopularity):
    name = "intent_popularity"

    def __init__(self, catalog: pd.DataFrame, cfg, weights: Optional[dict] = None,
                 half_life_days: Optional[float] = None, gamma: Optional[float] = None):
        super().__init__(catalog, cfg)
        sc = cfg.scoring
        self.weights = dict(weights or sc.intent_weights)
        self.half_life = float(half_life_days if half_life_days is not None else sc.intent_half_life_days)
        self.gamma = float(gamma if gamma is not None else sc.intent_gamma)
        self.intent: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self.cutoff: Optional[pd.Timestamp] = None

    def fit(self, hist: pd.DataFrame, shoppers: pd.DataFrame, interactions: Optional[pd.DataFrame] = None,
            cutoff: Optional[pd.Timestamp] = None) -> "IntentPopularity":
        super().fit(hist, shoppers)
        self.logp = np.log(self.p0)
        self.intent = {}
        if interactions is None or interactions.empty:
            return self
        ev = interactions
        if cutoff is not None:
            ev = ev[ev["ts"] < cutoff]
        ev = ev[ev["event_type"].astype(str).isin(self.weights)]
        ii = ev["frame_id"].astype(str).map(self.idx)
        ev, ii = ev[ii.notna()], ii[ii.notna()].astype(int)
        if ev.empty:
            return self
        ref = cutoff if cutoff is not None else ev["ts"].max()
        self.cutoff = ref
        age = (ref - ev["ts"]).dt.total_seconds().to_numpy() / 86400.0
        w = ev["event_type"].astype(str).map(self.weights).to_numpy(dtype=float) * 0.5 ** (age / self.half_life)
        g = pd.DataFrame({"s": ev["shopper_id"].astype(str).to_numpy(), "i": ii.to_numpy(), "w": w}) \
            .groupby(["s", "i"], sort=True)["w"].sum()
        for s, grp in g.groupby(level=0, sort=False):
            self.intent[s] = (grp.index.get_level_values(1).to_numpy(), grp.to_numpy())
        return self

    def scores_for(self, shopper_id: Optional[str]) -> np.ndarray:
        s = self.logp.copy()
        got = self.intent.get(str(shopper_id)) if shopper_id is not None else None
        if got is not None:
            ii, ww = got
            s[ii] += self.gamma * np.log1p(ww)
        return s

    def browsed(self, shopper_id: Optional[str]) -> set[str]:
        got = self.intent.get(str(shopper_id)) if shopper_id is not None else None
        return set() if got is None else {str(self.ids[i]) for i in got[0]}

    def rank_for(self, shopper_id: Optional[str], band: Optional[str], restrictions: Optional[Restrictions] = None,
                 allow_unbanded: bool = False, top_k: Optional[int] = None) -> RankResult:
        res = self._rank_with(lambda: self.scores_for(shopper_id), band, restrictions, allow_unbanded, top_k)
        res.model = self.name
        return res
