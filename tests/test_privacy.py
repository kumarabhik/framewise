"""Owner-scoped 'forget my data': propose/confirm, guard attacks, atomicity, no residue, others untouched."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")
U, OTHER = "SYN00001", "SYN00002"


@pytest.fixture(scope="module")
def ds():
    return load_dataset(DATA, load_config(ROOT / "config" / "fixture.yaml"))


@pytest.fixture()
def app(ds, tmp_path, monkeypatch):
    from framewise.app import Framewise
    monkeypatch.setenv("FRAMEWISE_SEARCH_BACKEND", "tfidf")
    a = Framewise(ds, load_config(ROOT / "config" / "fixture.yaml"), str(tmp_path / "f.sqlite3"))
    yield a
    a.close()


def _journey(app, who):
    """Touch every table a shopper can own."""
    from framewise.experiment import Experiment
    sid = app.create_session(who, who).data["session_id"]
    app.update_preferences(who, sid, {"kind": "budget", "value": 2500}, 1, True)
    r = app.recommend_frames(who, sid)
    app.find_alternatives(who, sid, r.data["frame_ids"][0], {})
    p = app.propose_try_on(who, sid, r.data["frame_ids"][0], snapshot_id=r.data["snapshot_id"])
    app.confirm_try_on(who, sid, p.data["proposal_id"], p.data["confirmation_digest"], uuid.uuid4().hex, p.data["revision"])
    app.ai_search(who, sid, "round metal")
    app.update_rx(who, sid, [("sph_od", -1.0)], app.get_session(who, sid).data["revision"], True)
    e = Experiment(app)
    rr = e.recommend(who, sid)
    e.log(who, sid, "click", rr["frame_ids"][0])
    return sid


def _residue(app, needles):
    hits = []
    c = app.repo.conn
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for row in c.execute(f"SELECT * FROM {t}").fetchall():
            for k in row.keys():
                if isinstance(row[k], str) and any(n in row[k] for n in needles):
                    hits.append((t, k))
    return sorted(set(hits))


def _counts(app):
    c = app.repo.conn
    return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def _forget(app, who=U, key=None):
    p = app.propose_forget(who)
    assert p.status.value == "OK", p.reasons
    return p, app.confirm_forget(who, p.data["request_id"], p.data["confirmation_digest"], key or uuid.uuid4().hex)


def test_propose_counts_and_changes_nothing(app):
    _journey(app, U)
    before = _counts(app)
    p = app.propose_forget(U)
    assert p.status.value == "OK"
    for t in ("shopper", "session", "preference_event", "recommendation_snapshot", "action_request",
              "experiment_event", "experiment_assignment"):
        assert p.data["counts"][t] >= 1, t
    assert any("read-only source dataset" in x for x in p.data["summary"])
    after = _counts(app)
    after.pop("forget_request", None)
    assert {k: v for k, v in after.items() if k not in ("trace_step", "meta")} == \
           {k: v for k, v in before.items() if k not in ("trace_step", "meta")}


def test_confirm_leaves_no_residue_and_other_shopper_untouched(app):
    sid = _journey(app, U)
    sid2 = _journey(app, OTHER)
    other_before = {t: app.repo.conn.execute(f"SELECT COUNT(*) FROM {t} WHERE session_id=?", (sid2,)).fetchone()[0]
                    for t in ("preference_event", "recommendation_snapshot", "action_request", "experiment_event")}
    _, c = _forget(app)
    assert c.status.value == "OK"
    assert _residue(app, [U, sid]) == []
    assert app.get_session(U, sid).status.value == "BLOCK"
    other_after = {t: app.repo.conn.execute(f"SELECT COUNT(*) FROM {t} WHERE session_id=?", (sid2,)).fetchone()[0]
                   for t in other_before}
    assert other_after == other_before and app.get_session(OTHER, sid2).status.value == "OK"


def test_audit_rows_are_pseudonymised_not_deleted(app):
    _journey(app, U)
    gd_before = app.repo.count("guard_decision")
    ts_before = app.repo.count("trace_step")
    _forget(app)
    assert app.repo.count("guard_decision") == gd_before + 1  # + the forget decision itself
    assert app.repo.count("trace_step") >= ts_before
    owners = {r[0] for r in app.repo.conn.execute("SELECT owner FROM guard_decision")}
    assert U not in owners and any(o.startswith("forgotten:") for o in owners)


@pytest.mark.parametrize("attack", ["other_owner", "forged_digest", "expired", "stale_scope", "unknown_request",
                                    "bad_key"])
def test_guard_blocks_attacks_with_no_effect(app, attack):
    sid = _journey(app, U)
    p = app.propose_forget(U)
    rid, dig, who, key = p.data["request_id"], p.data["confirmation_digest"], U, uuid.uuid4().hex
    if attack == "other_owner":
        _journey(app, OTHER)
        who = OTHER
    elif attack == "forged_digest":
        dig = "0" * 64
    elif attack == "expired":
        app.repo.conn.execute("UPDATE forget_request SET expires_at=? WHERE request_id=?",
                              ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), rid))
    elif attack == "stale_scope":
        app.update_preferences(U, sid, {"kind": "budget", "value": 1800},
                               app.get_session(U, sid).data["revision"], True)
    elif attack == "unknown_request":
        rid = "fg_doesnotexist"
    elif attack == "bad_key":
        key = ""
    before = _counts(app)
    r = app.confirm_forget(who, rid, dig, key)
    assert r.status.value == "BLOCK", r.reasons
    after = _counts(app)
    assert after["guard_decision"] == before["guard_decision"] + 1  # the denial is recorded
    for t in ("shopper", "session", "preference_event", "action_request", "experiment_event"):
        assert after[t] == before[t], t
    assert app.get_session(U, sid).status.value == "OK"


def test_expired_digest_tamper_is_detected(app):
    _journey(app, U)
    p = app.propose_forget(U)
    app.repo.conn.execute("UPDATE forget_request SET expires_at=? WHERE request_id=?",
                          ((datetime.now(timezone.utc) + timedelta(days=30)).isoformat(), p.data["request_id"]))
    r = app.confirm_forget(U, p.data["request_id"], p.data["confirmation_digest"], uuid.uuid4().hex)
    assert r.reasons == ["CONFIRMATION_MISMATCH"]


def test_replay_same_key_is_idempotent_and_other_key_is_consumed(app):
    _journey(app, U)
    key = uuid.uuid4().hex
    p, c1 = _forget(app, key=key)
    c2 = app.confirm_forget(U, p.data["request_id"], p.data["confirmation_digest"], key)
    assert c2.status.value == "OK" and c2.data["replay"] and c2.data["counts"] == c1.data["counts"]
    c3 = app.confirm_forget(U, p.data["request_id"], p.data["confirmation_digest"], uuid.uuid4().hex)
    assert c3.status.value == "BLOCK" and c3.reasons == ["PROPOSAL_ALREADY_CONSUMED"]


def test_nothing_stored(app):
    assert app.propose_forget("SYN09999").reasons == ["NOTHING_STORED"]


def test_failure_mid_transaction_rolls_back_everything(app, monkeypatch):
    import framewise.privacy as priv
    sid = _journey(app, U)
    p = app.propose_forget(U)
    before = _counts(app)
    real = priv._execute

    def boom(c, actor, sc, oh):
        real(c, actor, sc, oh)  # deletes happen inside the tx ...
        raise RuntimeError("disk full")  # ... then fail before commit

    monkeypatch.setattr(priv, "_execute", boom)
    with pytest.raises(RuntimeError):
        app.confirm_forget(U, p.data["request_id"], p.data["confirmation_digest"], uuid.uuid4().hex)
    after = _counts(app)
    for t in ("shopper", "session", "preference_event", "action_request", "guard_decision", "experiment_event"):
        assert after[t] == before[t], t
    assert app.get_session(U, sid).status.value == "OK"


def test_new_session_after_forget_does_not_remember_budget(app):
    _journey(app, U)
    _forget(app)
    sid = app.create_session(U, U).data["session_id"]
    assert app.get_session(U, sid).data.get("budget") is None
