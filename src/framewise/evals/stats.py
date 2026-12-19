"""Paired, shopper-clustered bootstrap for Hit@10 deltas (design §5.4 promotion gate)."""
from __future__ import annotations

from typing import Any

import numpy as np


def clustered_bootstrap(hits_a: np.ndarray, hits_b: np.ndarray, clusters: np.ndarray, reps: int = 1000,
                        seed: int = 20261219) -> dict[str, Any]:
    """delta = mean(b) - mean(a); resample shoppers (clusters) with replacement, keep their queries paired."""
    a, b = np.asarray(hits_a, float), np.asarray(hits_b, float)
    uc, inv = np.unique(clusters, return_inverse=True)
    sa = np.bincount(inv, weights=a)
    sb = np.bincount(inv, weights=b)
    cnt = np.bincount(inv)
    rng = np.random.default_rng(seed)
    deltas = np.empty(reps)
    for r in range(reps):
        pick = rng.integers(0, len(uc), len(uc))
        w = np.bincount(pick, minlength=len(uc))
        n = (w * cnt).sum()
        deltas[r] = ((w * sb).sum() - (w * sa).sum()) / n
    return {"delta": float(b.mean() - a.mean()), "ci95": [float(np.percentile(deltas, 2.5)), float(np.percentile(deltas, 97.5))],
            "reps": reps, "clusters": int(len(uc)), "n": int(len(a)), "seed": seed}
