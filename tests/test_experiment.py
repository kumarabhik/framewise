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
    shown = e.recommend("SYN00001", sid)["frame_ids"][0]  # feedback is accepted only for frames actually shown
    assert e.log("SYN00001", sid, "click", shown) is True
    assert e.log("SYN00001", sid, "click", shown) is False  # duplicate ignored
    assert e.log("SYN00002", sid, "click", shown) is False  # other owner: nothing recorded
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


def test_both_arms_reach_try_on_through_unchanged_guard(app):
    e = Experiment(app)
    for arm in ("A", "B"):
        s = _shopper_in(e, arm)
        sid = app.create_session(s, s).data["session_id"]
        r = e.recommend(s, sid)
        assert r["snapshot_id"] and r["verifier"]["passed"]
        f = r["frame_ids"][0]
        p = app.propose_try_on(s, sid, f, snapshot_id=r["snapshot_id"])
        assert p.status.value == "OK", (arm, p.reasons)
        c = app.confirm_try_on(s, sid, p.data["proposal_id"], p.data["confirmation_digest"], f"k-{arm}", p.data["revision"])
        assert c.data.get("guard_decision") == "ALLOW"
        # poisoned: another owner cannot use this snapshot; out-of-list frame is not offered
        other = _shopper_in(e, "A" if arm == "B" else "B")
        osid = app.create_session(other, other).data["session_id"]
        assert app.propose_try_on(other, osid, f, snapshot_id=r["snapshot_id"]).status.value == "BLOCK"
        band = app.get_session(s, sid).data["band"]
        not_offered = next(x for x in app.ds.catalog[app.ds.catalog.size_band == band].frame_id if x not in r["frame_ids"])
        assert app.propose_try_on(s, sid, not_offered, snapshot_id=r["snapshot_id"]).reasons == ["SKU_NOT_OFFERED"]


def test_ab_actions_flag_off_means_no_snapshot_and_guard_blocks(app, monkeypatch):
    monkeypatch.setenv("ENABLE_AB_ACTIONS", "0")
    e = Experiment(app)
    s = _shopper_in(e, "B")
    sid = app.create_session(s, s).data["session_id"]
    r = e.recommend(s, sid)
    assert r["snapshot_id"] is None
    assert app.propose_try_on(s, sid, r["frame_ids"][0]).reasons == ["SKU_NOT_OFFERED"]


def test_dislike_pushes_matching_frames_down_and_constraints_hold(app):
    e = Experiment(app)
    s = _shopper_in(e, "B")
    sid = app.create_session(s, s).data["session_id"]
    b = e.recommend(s, sid)
    top = b["frame_ids"][0]
    e.log(s, sid, "dislike", top)
    after = e.recommend(s, sid)
    assert after["verifier"]["passed"] and len(set(after["frame_ids"])) == len(after["frame_ids"])
    fb = after["feedback"]
    if top in fb:  # still shown (15% weight + soft price order) but its score fell and the reason says so
        assert fb[top]["session"] < 0.5 and fb[top]["score"] < b["feedback"][top]["score"]
        assert any("disliked" in x for x in after["reasons"][top])
    assert all(fb[f]["session"] <= 0.5 or f not in fb for f in fb if fb[f].get("disliked"))


def test_explanations_are_factual(app):
    e = Experiment(app)
    s = _shopper_in(e, "B")
    sid = app.create_session(s, s).data["session_id"]
    app.update_preferences(s, sid, {"kind": "budget", "value": 2000}, app.get_session(s, sid).data["revision"], True)
    r = e.recommend(s, sid)
    cat = app.ds.catalog.set_index("frame_id")
    band = app.get_session(s, sid).data["band"]
    for f, rs in r["reasons"].items():
        assert rs[0] == f"In your frame size ({band})"
        assert any(x.startswith(f"Rs {cat.loc[f, 'price_inr']:,.0f} is within your budget of Rs 2,000") for x in rs)
        n = app.counts.get(f, 0)
        assert any((f"Bought {n} time(s)" in x) if n else ("No past purchases" in x) for x in rs)
        assert not any("confidence" in x.lower() or "%" in x for x in rs)


def test_challenger_is_fit_on_pre_test_history_only(app, monkeypatch):
    """Demo arm B must not see test-split (post-cutoff) purchases (Lane B finding, 2026-12-20)."""
    from framewise.rank.personalized import PersonalizedRanker
    seen = {}
    orig = PersonalizedRanker.fit

    def spy(self, purchases, shoppers):
        seen["splits"] = set(purchases["split"].unique())
        return orig(self, purchases, shoppers)

    monkeypatch.setattr(PersonalizedRanker, "fit", spy)
    assert (app.ds.purchases["split"] == "test").any()  # the fixture really has test rows to leak
    Experiment(app)._challenger()
    assert "test" not in seen["splits"] and seen["splits"]
