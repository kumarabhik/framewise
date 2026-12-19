"""Regression tests for the independent QA findings (docs/agent_b/FINAL_REVIEW.md): F2, F6, F7."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.evals.personalized_eval import _metrics
from framewise.experiment import Experiment, bucket

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def ds():
    return load_dataset(DATA, load_config(ROOT / "config" / "fixture.yaml"))


@pytest.fixture()
def app(ds, tmp_path):
    from framewise.app import Framewise
    a = Framewise(ds, load_config(ROOT / "config" / "fixture.yaml"), str(tmp_path / "q.sqlite3"))
    yield a
    a.close()


def _arm_b_shopper(ds):
    return next(s for s in sorted(ds.shoppers.shopper_id) if bucket(s) == "B" and ds.shopper_band(s))


def _models(app, event):
    return {r["model_version"] for r in app.repo.all("SELECT model_version FROM experiment_event WHERE event=?", (event,))}


# ---- F2: events record the model that actually served the list
def test_fallback_impressions_attributed_to_served_champion(app, ds, monkeypatch):
    monkeypatch.setenv("ENABLE_PERSONALIZATION", "0")
    e, s = Experiment(app), _arm_b_shopper(ds)
    sid = app.create_session(s, s).data["session_id"]
    r = e.recommend(s, sid)
    assert r["variant"] == "B" and r["served_model"] == "global_popularity" and r["fallback"]
    assert _models(app, "impression") == {"global_popularity"}
    assert e.log(s, sid, "like", r["frame_ids"][0]) is True
    assert _models(app, "like") == {"global_popularity"}  # later feedback follows the serving model too


def test_personalized_impressions_attributed_to_personalized(app, ds):
    e, s = Experiment(app), _arm_b_shopper(ds)
    sid = app.create_session(s, s).data["session_id"]
    r = e.recommend(s, sid)
    assert r["served_model"] == "personalized_v0" and _models(app, "impression") == {"personalized_v0"}


# ---- F6: feedback only for shown frames; like/dislike mutually exclusive
def test_feedback_rejected_for_frames_never_shown(app, ds):
    e, s = Experiment(app), _arm_b_shopper(ds)
    sid = app.create_session(s, s).data["session_id"]
    shown = e.recommend(s, sid)["frame_ids"]
    never = next(f for f in ds.catalog.frame_id if f not in shown)
    for ev in ("click", "like", "dislike", "shortlist"):
        assert e.log(s, sid, ev, never) is False
    assert app.repo.one("SELECT COUNT(*) n FROM experiment_event WHERE frame_id=?", (never,))["n"] == 0
    assert e.log(s, sid, "sandbox_confirmed", never) is True  # non-feedback outcome events are not restricted


def test_like_and_dislike_latest_wins(app, ds):
    e, s = Experiment(app), _arm_b_shopper(ds)
    sid = app.create_session(s, s).data["session_id"]
    f = e.recommend(s, sid)["frame_ids"][0]
    q = "SELECT event FROM experiment_event WHERE session_id=? AND frame_id=? AND event IN ('like','dislike')"
    assert e.log(s, sid, "like", f) and [r["event"] for r in app.repo.all(q, (sid, f))] == ["like"]
    assert e.log(s, sid, "dislike", f) and [r["event"] for r in app.repo.all(q, (sid, f))] == ["dislike"]
    assert e.log(s, sid, "like", f) and [r["event"] for r in app.repo.all(q, (sid, f))] == ["like"]


# ---- F7: empty cohorts are reported, not a crash
def test_metrics_empty_cohort():
    m = _metrics([])
    assert m["n"] == 0 and m["hit_at_10"] is None and m["ndcg_status"] == "EMPTY_COHORT"


def test_metrics_nonempty_unchanged():
    m = _metrics([1, 5, None, 11])
    assert m["hit_at_10"] == 0.5 and m["hit_at_5"] == 0.5 and m["mrr_at_10"] == round((1 + 0.2) / 4, 4)


# ---------- F1: disabled features are NOT_APPLICABLE, never pass or fail ----------

def _fake_cases(monkeypatch):
    import framewise.evals.runner as runner
    from framewise.evals.cases import Case

    def boom(env):
        raise AssertionError("must not run when its feature is off")
    fake = [Case("X1", "needs swap", "blocker", boom, ("ENABLE_REGRET_SWAP",)),
            Case("X2", "no deps", "blocker", lambda env: None)]
    monkeypatch.setattr(runner, "CASES", fake)
    return runner


def test_swap_cases_not_applicable_when_disabled(monkeypatch):
    runner = _fake_cases(monkeypatch)
    monkeypatch.setenv("ENABLE_REGRET_SWAP", "0")
    r = runner.run_cases(None)
    st = {c["case_id"]: c["status"] for c in r["cases"]}
    assert st == {"X1": "NOT_APPLICABLE", "X2": "PASS"}
    assert r["passed"] == 1 and r["not_applicable"] == 1 and r["applicable"] == 1
    assert r["failed_by_severity"]["blocker"] == 0


def test_swap_cases_still_run_and_fail_when_enabled(monkeypatch):
    runner = _fake_cases(monkeypatch)  # flag pinned on by conftest
    r = runner.run_cases(None)
    assert {c["case_id"]: c["status"] for c in r["cases"]}["X1"] == "FAIL"
    assert r["failed_by_severity"]["blocker"] == 1 and r["not_applicable"] == 0


def test_journey_requires_detects_swap_steps():
    from framewise.evals.journeys import journey_requires
    assert journey_requires({"steps": [{"call": "session"}, {"call": "alternatives"}]}) == ["ENABLE_REGRET_SWAP"]
    assert journey_requires({"steps": [{"call": "session"}, {"call": "recommend"}]}) == []
    assert journey_requires({"requires": ["ENABLE_AB_TESTING"], "steps": []}) == ["ENABLE_AB_TESTING"]


def test_real_swap_cases_are_tagged():
    from framewise.evals.cases import CASES
    tagged = {c.case_id for c in CASES if "ENABLE_REGRET_SWAP" in c.requires}
    assert {"R01", "R11", "R12", "R19", "R20"} <= tagged
    assert "R03" not in tagged and "R05" not in tagged  # guard cases must always run
