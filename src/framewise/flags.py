"""Centralised OPTIONAL-feature flags (env vars; '0/false/no/off' disables). Default: all enabled.

Mandatory controls are deliberately NOT flags and cannot be switched off here: the action guard,
independent rank/swap verifiers, owner authorisation, and the size-band hard filter.
ENABLE_BEDROCK is a kill switch only: it can turn the provider off, never on (that still needs
FRAMEWISE_BEDROCK_ENABLED / config, unchanged).
"""
from __future__ import annotations

import os

FLAGS = ("ENABLE_NDCG", "ENABLE_WEIGHTED_EVALUATION", "ENABLE_PERSONALIZATION",
         "ENABLE_AB_TESTING", "ENABLE_BEDROCK", "ENABLE_REGRET_SWAP")
FALSY = {"0", "false", "no", "off"}


def enabled(name: str) -> bool:
    if name not in FLAGS:
        raise KeyError(f"unknown flag {name}")
    return os.environ.get(name, "1").strip().lower() not in FALSY


def snapshot() -> dict[str, bool]:
    return {f: enabled(f) for f in FLAGS}


def combined_scores(models: dict[str, dict], w_hit: float = 0.7) -> tuple[list[dict], float, str]:
    """Experimental selection score = w_hit*Hit@10 + (1-w_hit)*NDCG@10 over CACHED metrics (no re-evaluation).
    Falls back to 100% Hit@10 when weighting or NDCG is disabled, or NDCG is missing for any model."""
    use_ndcg = enabled("ENABLE_NDCG") and enabled("ENABLE_WEIGHTED_EVALUATION") and \
        all(isinstance(m.get("ndcg_at_10"), (int, float)) for m in models.values())
    w = min(max(float(w_hit), 0.0), 1.0) if use_ndcg else 1.0
    mode = "weighted" if use_ndcg else "FALLBACK: 100% Hit@10 (" + (
        "NDCG disabled" if not enabled("ENABLE_NDCG") else "weighting disabled" if not enabled("ENABLE_WEIGHTED_EVALUATION")
        else "NDCG unavailable") + ")"
    rows = [{"model": k, "Hit@10": m["hit_at_10"], "NDCG@10": m.get("ndcg_at_10") if use_ndcg else None,
             "combined": round(w * m["hit_at_10"] + (1 - w) * (m.get("ndcg_at_10") or 0.0 if use_ndcg else 0.0), 5)}
            for k, m in models.items()]
    rows.sort(key=lambda r: (-r["combined"], r["model"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows, w, mode
