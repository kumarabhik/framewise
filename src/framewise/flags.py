"""Centralised OPTIONAL-feature flags (env vars; '0/false/no/off' disables). Default: all enabled.

Mandatory controls are deliberately NOT flags and cannot be switched off here: the action guard,
independent rank/swap verifiers, owner authorisation, and the size-band hard filter.
ENABLE_BEDROCK is a kill switch only: it can turn the provider off, never on (that still needs
FRAMEWISE_BEDROCK_ENABLED / config, unchanged).
"""
from __future__ import annotations

import os

FLAGS = ("ENABLE_NDCG", "ENABLE_MRR", "ENABLE_WEIGHTED_EVALUATION", "ENABLE_PERSONALIZATION",
         "ENABLE_AB_TESTING", "ENABLE_BEDROCK", "ENABLE_REGRET_SWAP",
         "ENABLE_LIVE_FEEDBACK", "ENABLE_AB_ACTIONS", "ENABLE_EXPLANATIONS", "ENABLE_AI_SEARCH")
FALSY = {"0", "false", "no", "off"}


def enabled(name: str) -> bool:
    if name not in FLAGS:
        raise KeyError(f"unknown flag {name}")
    return os.environ.get(name, "1").strip().lower() not in FALSY


def snapshot() -> dict[str, bool]:
    return {f: enabled(f) for f in FLAGS}


DEFAULT_WEIGHTS = {"hit_at_10": 0.60, "ndcg_at_10": 0.25, "mrr_at_10": 0.15}
METRIC_FLAG = {"ndcg_at_10": "ENABLE_NDCG", "mrr_at_10": "ENABLE_MRR"}


def normalize(weights: dict[str, float]) -> dict[str, float]:
    w = {k: max(float(v), 0.0) for k, v in weights.items()}
    t = sum(w.values())
    return {k: v / t for k, v in w.items()} if t > 0 else {"hit_at_10": 1.0}


def combined_scores(models: dict[str, dict], weights: dict[str, float] | None = None
                    ) -> tuple[list[dict], dict[str, float], str, list[str]]:
    """Experimental selection score = sum_m w_m * metric_m over CACHED metrics (no retraining/re-evaluation).
    Unavailable metrics (flag off, missing or non-numeric for any model) are dropped and their weight is
    redistributed proportionally over the remaining ones; weighting disabled or nothing left => 100% Hit@10.
    Returns (rows, weights_used, mode, fallbacks). Never promotes a model."""
    w = normalize(weights or DEFAULT_WEIGHTS)
    fallbacks: list[str] = []
    if not enabled("ENABLE_WEIGHTED_EVALUATION"):
        used, fallbacks = {"hit_at_10": 1.0}, ["WEIGHTED_EVALUATION_DISABLED:HIT10_ONLY"]
    else:
        avail = {}
        for m, x in w.items():
            if m in METRIC_FLAG and not enabled(METRIC_FLAG[m]):
                fallbacks.append(f"{m.upper()}_DISABLED:WEIGHT_REDISTRIBUTED")
            elif not all(isinstance(r.get(m), (int, float)) for r in models.values()):
                fallbacks.append(f"{m.upper()}_UNAVAILABLE:WEIGHT_REDISTRIBUTED")
            else:
                avail[m] = x
        used = normalize(avail) if sum(avail.values()) > 0 else {"hit_at_10": 1.0}
        if "hit_at_10" not in used:
            used = {"hit_at_10": 1.0}
            fallbacks.append("HIT10_WEIGHT_ZERO_OR_MISSING:HIT10_ONLY")
    mode = "weighted" if not fallbacks else "FALLBACK: " + "; ".join(fallbacks)
    rows = []
    for k, r in models.items():
        row = {"model": k, "Hit@10": r.get("hit_at_10"), "NDCG@10": r.get("ndcg_at_10"), "MRR@10": r.get("mrr_at_10")}
        row["combined"] = round(sum(wt * float(r[m]) for m, wt in used.items()), 5)
        rows.append(row)
    rows.sort(key=lambda r: (-r["combined"], r["model"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows, {k: round(v, 4) for k, v in used.items()}, mode, fallbacks
