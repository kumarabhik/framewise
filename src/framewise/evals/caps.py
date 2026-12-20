"""Official hard-cap checks. One rule for every report and CLI:

- cap is null / missing                        -> UNVERIFIED (no official cap supplied)
- cap given but limits not VERIFIED with a source -> UNVERIFIED (value present, not verified)
- cap verified but measurement unknown         -> NOT MEASURED
- cap verified and measured                    -> PASS (measured <= cap) or FAIL

Only PASS/FAIL compare numbers. UNVERIFIED and NOT MEASURED are never a pass, and a cap of 0 is a real cap
(no `or` fallbacks). Internal development targets are not official caps and are reported separately by callers.
"""
from __future__ import annotations

import math
from typing import Any, Optional

PASS, FAIL, UNVERIFIED, NOT_MEASURED = "PASS", "FAIL", "UNVERIFIED", "NOT MEASURED"
CAP_FIELDS = {  # OfficialLimits field -> unit
    "latency_p95_ms": "ms",
    "cost_per_1k_sessions": "USD per 1k sessions",
}


def _number(x: Any) -> Optional[float]:
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)) and math.isfinite(float(x)):
        return float(x)
    return None


def verdict(cap: Any, measured: Any, verified: bool, unit: str = "") -> dict[str, Any]:
    c, m = _number(cap), _number(measured)
    out: dict[str, Any] = {"cap": cap, "measured": measured, "unit": unit}
    if cap is None:
        out["verdict"], out["why"] = UNVERIFIED, "no official cap supplied"
    elif c is None:
        out["verdict"], out["why"] = UNVERIFIED, f"cap is not a number: {cap!r}"
    elif not verified:
        out["verdict"], out["why"] = UNVERIFIED, "cap present but official limits are not VERIFIED with a source"
    elif m is None:
        out["verdict"], out["why"] = NOT_MEASURED, f"measurement unavailable: {measured!r}"
    else:
        out["verdict"] = PASS if m <= c else FAIL
        out["why"] = f"{m:g} {'<=' if m <= c else '>'} {c:g} {unit}".strip()
    return out


def is_verified(limits: Any) -> bool:
    """VERIFIED needs both the status and a source reference; anything else stays UNVERIFIED."""
    status = str(getattr(limits, "status", "") or "").strip().upper()
    return status == "VERIFIED" and bool(getattr(limits, "source_reference", None))


def check_caps(limits: Any, measured: dict[str, Any]) -> dict[str, Any]:
    """limits: OfficialLimits (or None). measured: {field: value or None or 'UNMEASURED…'}.
    Returns per-field verdicts plus an `overall` that is PASS only when every cap is PASS."""
    ok = limits is not None and is_verified(limits)
    res = {f: verdict(getattr(limits, f, None) if limits is not None else None, measured.get(f), ok, unit)
           for f, unit in CAP_FIELDS.items()}
    vs = [r["verdict"] for r in res.values()]
    if FAIL in vs:
        overall = FAIL
    elif all(v == PASS for v in vs):
        overall = PASS
    elif NOT_MEASURED in vs and UNVERIFIED not in vs:
        overall = NOT_MEASURED
    else:
        overall = UNVERIFIED
    return {"limits_status": getattr(limits, "status", None) if limits is not None else None,
            "source_reference": getattr(limits, "source_reference", None) if limits is not None else None,
            "checks": res, "overall": overall}


def summary_line(c: dict[str, Any]) -> str:
    parts = [f"{k}={v['verdict']}" for k, v in c["checks"].items()]
    return f"official caps: {c['overall']} ({', '.join(parts)})"
