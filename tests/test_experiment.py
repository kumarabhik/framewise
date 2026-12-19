"""A/B demo mode: stable assignment, same verifier, dedup, owner isolation, honest stats."""
from __future__ import annotations

from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.experiment import Experiment, bucket, compare_rates, srm

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture()
def app(tmp_path):
    from framewise.app import Framewise
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    a = Framewise(load_dataset(DATA, cfg), cfg, str(tmp_path / "e.sqlite3"))
    yield a
    a.close()


def test_assignment_is_stable_persisted_and_balanced(app):
    e = Experiment(app)
    ids = [f"SYN{i:05d}" for i in range(1, 401)]
    first = {s: e.assign(s) for s in ids}
    assert all(e.assign(s) == v for s, v in first.items())  # returning shopper keeps the arm
    assert all(bucket(s) == v for s, v in first.items())
    a = sum(v == "A" for v in first.values())
    assert not srm(a, len(ids) - a)["srm_flag_p_lt_0.001"]


def test_both_arms_verified_and_constrained(app):
    e = Experiment(app)
    seen = set()
    for s in ("SYN00001", "SYN00002", "SYN00003", "SYN00004", "SYN00005", "SYN00006"):
        sid = app.create_session(s, s).data["session_id"]
        r = e.recommend(s, sid)
        assert r["status"] == "OK" and r["verifier"]["passed"] and len(r["frame_ids"]) == 10
        seen.add(r["variant"])
    assert seen == {"A", "B"}


def test_events_deduplicated_and_owner_scoped(app):
    e = Experiment(app)
    sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
    assert e.log("SYN00001", sid, "click", "FW0001") is True
    assert e.log("SYN00001", sid, "click", "FW0001") is False  # duplicate ignored
    assert e.log("SYN00002", sid, "click", "FW0001") is False  # other owner: nothing recorded
    assert e.recommend("SYN00002", sid)["status"] == "BLOCK"
    with pytest.raises(ValueError):
        e.log("SYN00001", sid, "purchase", "FW0001")  # a sandbox request is not a sale; no such event


def test_stats_are_honest_on_small_samples():
    assert compare_rates(0, 0, 1, 3)["status"] == "NOT ENOUGH DATA"
    r = compare_rates(0, 5, 1, 5)
    assert r["relative_uplift_pct"] is None and r["valid_inference"] is False


def _shopper_in(e, arm):
    return next(s for s in (f"SYN{i:05d}" for i in range(1, 200)) if bucket(s) == arm)


def test_arm_b_rescores_on_likes_stays_eligible_and_verified(app):
    e = Experiment(app)
    s = _shopper_in(e, "B")
    sid = app.create_session(s, s).data["session_id"]
    before = e.recommend(s, sid)
    assert before["status"] == "OK" and before["engagement_events"] == 0
    cat = app.ds.catalog.set_index("frame_id")
    liked = before["frame_ids"][-1]
    for f in before["frame_ids"][-3:]:
        e.log(s, sid, "like", f)
    after = e.recommend(s, sid)
    assert after["status"] == "OK" and after["verifier"]["passed"] and after["engagement_events"] == 3
    band = app.get_session(s, sid).data["band"]
    assert all(cat.loc[f, "size_band"] == band for f in after["frame_ids"])
    assert len(set(after["frame_ids"])) == len(after["frame_ids"])
    assert after["frame_ids"] != before["frame_ids"]
    assert after["frame_ids"].index(liked) < before["frame_ids"].index(liked)


def test_arm_a_ignores_engagement_and_other_owners_events_ignored(app):
    e = Experiment(app)
    a_user, b_user = _shopper_in(e, "A"), _shopper_in(e, "B")
    sa = app.create_session(a_user, a_user).data["session_id"]
    sb = app.create_session(b_user, b_user).data["session_id"]
    a0, b0 = e.recommend(a_user, sa)["frame_ids"], e.recommend(b_user, sb)["frame_ids"]
    for f in a0[-3:]:
        e.log(a_user, sa, "like", f)
    assert e.recommend(a_user, sa)["frame_ids"] == a0  # arm A: no feedback
    assert e.recommend(b_user, sb)["frame_ids"] == b0  # A's likes never leak into B's scores
