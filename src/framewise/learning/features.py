"""Interpretable frame features for the in-session preference learner (at most 24 columns).

One-hot shape / colour / material / frame_type (most frequent values, the rest pooled as `other`), a price
bucket (catalogue terciles) and a standardised frame width. Every column has a readable name, so learned
weights explain themselves ("colour=black +0.8"). Unknown values encode as all-zeros for that attribute:
an unknown value never earns an advantage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

# per-attribute cap on one-hot columns (incl. `other` when values are pooled); total <= 24 by construction
CAPS = {"shape": 7, "colour": 7, "material": 4, "frame_type": 2}
PRICE_BUCKETS = ("price=low", "price=mid", "price=high")
MAX_FEATURES = 24


@dataclass
class FrameEncoder:
    names: list[str]
    vocab: dict[str, list[str]]            # attr -> kept values (others map to f"{attr}=other" when present)
    price_cuts: tuple[float, float]
    width_mu: float
    width_sd: float
    X: np.ndarray = field(repr=False)       # (n_frames, n_features) in catalogue order
    index: dict[str, int] = field(repr=False)

    @classmethod
    def fit(cls, catalog: pd.DataFrame) -> "FrameEncoder":
        vocab, names = {}, []
        for a, cap in CAPS.items():
            vc = catalog[a].dropna().astype(str).value_counts()
            vals = sorted(vc.index, key=lambda v: (-vc[v], v))
            if len(vals) > cap:
                keep = vals[: cap - 1]
                names += [f"{a}={v}" for v in keep] + [f"{a}=other"]
            else:
                keep = vals
                names += [f"{a}={v}" for v in keep]
            vocab[a] = keep
        price = pd.to_numeric(catalog["price_inr"], errors="coerce")
        cuts = (float(price.quantile(1 / 3)), float(price.quantile(2 / 3))) if price.notna().any() else (np.inf, np.inf)
        names += list(PRICE_BUCKETS)
        w = pd.to_numeric(catalog.get("frame_width_mm", pd.Series(dtype=float)), errors="coerce")
        mu = float(w.mean()) if w.notna().any() else 0.0
        sd = float(w.std()) if w.notna().sum() > 1 and w.std() > 0 else 1.0
        names.append("width_z")
        assert len(names) <= MAX_FEATURES, names
        col = {n: i for i, n in enumerate(names)}
        X = np.zeros((len(catalog), len(names)))
        for r, row in enumerate(catalog.itertuples(index=False)):
            d = row._asdict()
            for a in CAPS:
                v = d.get(a)
                if isinstance(v, str):
                    key = f"{a}={v}" if v in vocab[a] else f"{a}=other"
                    if key in col:
                        X[r, col[key]] = 1.0
            p = pd.to_numeric(d.get("price_inr"), errors="coerce")
            if p == p:
                X[r, col[PRICE_BUCKETS[0 if p <= cuts[0] else 1 if p <= cuts[1] else 2]]] = 1.0
            wv = pd.to_numeric(d.get("frame_width_mm"), errors="coerce")
            if wv == wv:
                X[r, col["width_z"]] = float(np.clip((wv - mu) / sd, -3, 3))
        ids = catalog["frame_id"].astype(str).tolist()
        return cls(names, vocab, cuts, mu, sd, X, {f: i for i, f in enumerate(ids)})

    def x(self, frame_id: str) -> np.ndarray:
        i = self.index.get(str(frame_id))
        return np.zeros(len(self.names)) if i is None else self.X[i]

    def matrix(self, frame_ids: list[str]) -> np.ndarray:
        return np.vstack([self.x(f) for f in frame_ids]) if frame_ids else np.zeros((0, len(self.names)))

    def explain(self, theta: np.ndarray, top: int = 4) -> list[dict[str, Any]]:
        order = np.argsort(-np.abs(theta), kind="stable")[:top]
        return [{"feature": self.names[i], "weight": round(float(theta[i]), 3)} for i in order if theta[i] != 0]
