"""Official hard caps: unknown caps are UNVERIFIED and never a pass; only verified + measured values compare."""
from __future__ import annotations

import pytest

from framewise.config import OfficialLimits, load_config
from framewise.evals import caps
from framewise.evals.caps import FAIL, NOT_MEASURED, PASS, UNVERIFIED, check_caps, verdict

VER = dict(status="VERIFIED", source_reference="brief §4")


@pytest.mark.parametrize("cap,measured,verified,expected", [
    (None, 10.0, True, UNVERIFIED),            # no cap at all
    (None, None, False, UNVERIFIED),
    (200.0, 10.0, False, UNVERIFIED),          # cap present but not verified: never PASS
    (200.0, 999.0, False, UNVERIFIED),         # ... and never FAIL either
    ("fast", 10.0, True, UNVERIFIED),          # non-numeric cap
    (200.0, None, True, NOT_MEASURED),
    (200.0, "UNMEASURED_RATE", True, NOT_MEASURED),
    (200.0, float("nan"), True, NOT_MEASURED),
    (200.0, True, True, NOT_MEASURED),         # bool is not a measurement
    (200.0, 150.0, True, PASS),
    (200.0, 200.0, True, PASS),                # boundary: equal is within
    (200.0, 200.01, True, FAIL),
    (0.0, 0.0, True, PASS),                    # a cap of 0 is a real cap (no `or` fallback)
    (0.0, 0.01, True, FAIL),
])
def test_verdict(cap, measured, verified, expected):
    assert verdict(cap, measured, verified)["verdict"] == expected


@pytest.mark.parametrize("limits,expected_verified", [
    (OfficialLimits(), False),
    (OfficialLimits(status="VERIFIED"), False),                       # status without a source
    (OfficialLimits(status="UNVERIFIED", source_reference="x"), False),
    (OfficialLimits(status="verified", source_reference="x"), True),
    (OfficialLimits(**VER), True),
])
def test_is_verified_needs_status_and_source(limits, expected_verified):
    assert caps.is_verified(limits) is expected_verified


@pytest.mark.parametrize("limits,measured,overall", [
    (None, {}, UNVERIFIED),
    (OfficialLimits(), {"latency_p95_ms": 1.0, "cost_per_1k_sessions": 0.0}, UNVERIFIED),
    (OfficialLimits(latency_p95_ms=300, cost_per_1k_sessions=5), {"latency_p95_ms": 1.0, "cost_per_1k_sessions": 0.0}, UNVERIFIED),
    (OfficialLimits(latency_p95_ms=300, cost_per_1k_sessions=5, **VER), {"latency_p95_ms": 1.0, "cost_per_1k_sessions": 0.0}, PASS),
    (OfficialLimits(latency_p95_ms=300, cost_per_1k_sessions=5, **VER), {"latency_p95_ms": 301.0, "cost_per_1k_sessions": 0.0}, FAIL),
    (OfficialLimits(latency_p95_ms=300, cost_per_1k_sessions=5, **VER), {"latency_p95_ms": 1.0}, NOT_MEASURED),
    (OfficialLimits(latency_p95_ms=300, **VER), {"latency_p95_ms": 1.0, "cost_per_1k_sessions": 0.0}, UNVERIFIED),  # one cap missing
])
def test_check_caps_overall(limits, measured, overall):
    assert check_caps(limits, measured)["overall"] == overall


@pytest.mark.parametrize("cfg_path", ["config/fixture.yaml", "config/odin.yaml"])
def test_shipped_configs_never_report_a_pass(cfg_path):
    from pathlib import Path
    if not Path(cfg_path).exists():
        pytest.skip(f"{cfg_path} not present (gitignored)")
    cfg = load_config(cfg_path)
    c = check_caps(cfg.official_limits, {"latency_p95_ms": 0.001, "cost_per_1k_sessions": 0.0})
    assert c["overall"] == UNVERIFIED
    assert all(v["verdict"] == UNVERIFIED for v in c["checks"].values())


def test_summary_line_mentions_every_cap():
    line = caps.summary_line(check_caps(OfficialLimits(), {}))
    assert line.startswith("official caps: UNVERIFIED")
    for f in caps.CAP_FIELDS:
        assert f"{f}=UNVERIFIED" in line


def test_reports_wire_cap_checks():
    """Every report that prints latency/cost goes through check_caps (no ad-hoc `or 'UNVERIFIED'` fallbacks)."""
    from pathlib import Path
    src = {p: Path(p).read_text(encoding="utf-8") for p in
           ["src/framewise/evals/runner.py", "src/framewise/evals/bench.py", "src/framewise/evals/tournament.py",
            "src/framewise/track2/__main__.py"]}
    for p, s in src.items():
        assert "check_caps(" in s, p
        assert 'or "UNVERIFIED"' not in s, p


def test_track2_submit_summary_caps_unverified(tmp_path):
    """Track 2 has no official caps in the data; the summary must say UNVERIFIED for both."""
    c = check_caps(OfficialLimits(), {"latency_p95_ms": None, "cost_per_1k_sessions": None})
    assert c["overall"] == UNVERIFIED
