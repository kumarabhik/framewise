"""Perturbation suite: >=50 generated tasks, deterministic generation, redacted export, zero blockers on fixture."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from framewise.evals.perturb import SEED, generate, redact_export

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"


def test_generation_is_seeded_and_large_enough():
    a, b = generate(SEED), generate(SEED)
    assert a == b and len(a) >= 50
    assert len({t["family"] for t in a}) >= 8


def test_redaction_removes_ids_contacts_and_rx_numbers():
    rec = {"id": "P001", "family": "rx_in_text", "input": "sph -2.5 cyl -1 axis 90 for SYN00001, mail a@b.co 9876543210",
           "detail": "session se_0123456789abcdef by GUEST_deadbeef", "pd_binocular_mm": 62}
    out = json.dumps(redact_export(rec))
    for leak in ("SYN00001", "GUEST_deadbeef", "se_0123456789abcdef", "a@b.co", "9876543210", "-2.5", "62"):
        assert leak not in out, leak
    assert "shopper_" in out and "<se_id>" in out and "<num>" in out and "P001" in out
    # non-Rx inputs keep their numbers (budgets are not personal data)
    assert "2500" in json.dumps(redact_export({"family": "budget_units", "input": "2500 tak"}))


@pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture missing")
def test_suite_runs_with_zero_blockers(monkeypatch):
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    from framewise.evals.perturb import run_perturbation_suite
    monkeypatch.setenv("FRAMEWISE_SEARCH_BACKEND", "tfidf")
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    r = run_perturbation_suite(load_dataset(DATA, cfg), cfg, str(DATA))
    assert r["total"] >= 50 and r["failed_by_severity"]["blocker"] == 0, \
        [x for x in r["results"] if x["status"] == "FAIL"]


def test_dashboard_failure_tab_renders(tmp_path, monkeypatch):
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    monkeypatch.chdir(ROOT)
    t = AppTest.from_file(str(ROOT / "src" / "framewise" / "dashboard.py"), default_timeout=120)
    t.run()
    assert not t.exception, t.exception


def test_dashboard_lists_and_redacts_failures(tmp_path, monkeypatch):
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    (tmp_path / "artifacts" / "eval").mkdir(parents=True)
    (tmp_path / "artifacts" / "perturb").mkdir(parents=True)
    ev = {"regression": {"passed": 0, "total": 1, "cases": [
        {"case_id": "R99", "severity": "blocker", "status": "FAIL", "detail": "SYN00001 se_0123456789abcdef broke"}]},
        "journeys": {"passed": 0, "total": 0, "journeys": []}}
    (tmp_path / "artifacts" / "eval" / "latest.json").write_text(json.dumps(ev), encoding="utf-8")
    pt = {"passed": 0, "total": 1, "by_family": {"rx_in_text": {"pass": 0, "n": 1}}, "results": [
        {"id": "P001", "family": "rx_in_text", "status": "FAIL", "severity": "blocker", "input": "sph -2.5",
         "detail": "Rx written"}]}
    (tmp_path / "artifacts" / "perturb" / "perturb_20260101T000000Z.json").write_text(json.dumps(pt), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    t = AppTest.from_file(str(ROOT / "src" / "framewise" / "dashboard.py"), default_timeout=120)
    t.run()
    assert not t.exception, t.exception
    shown = " ".join(str(x) for df in t.dataframe for x in df.value.astype(str).values.ravel())
    assert "R99" in shown and "P001" in shown
    assert "SYN00001" not in shown and "se_0123456789abcdef" not in shown and "-2.5" not in shown
