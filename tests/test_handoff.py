"""Innovation 5 "Try these in store" handoff (sandbox): happy path, guard blocks, idempotency, corrections, forget.

Lane B writes the wider attack suite (tests/test_handoff_attacks.py); these are Lane A's own acceptance checks.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.guard import REDEEM_FAIL_LIMIT, code_hash

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")
G, S1, S2 = "GUEST-ho0001", "STORE-blr01", "STORE-blr02"


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


@pytest.fixture()
def app(ds, cfg, tmp_path):
    from framewise.app import Framewise
    a = Framewise(ds, cfg, str(tmp_path / "h.sqlite3"))
    yield a
    a.close()


def _session(app, who=G):
    sid = app.create_session(who, who).data["session_id"]
    rev = app.get_session(who, sid).data["revision"]
    assert app.update_preferences(who, sid, {"kind": "size_band", "value": "medium"}, rev, True).status.value == "OK"
    rec = app.recommend_frames(who, sid).data
    return sid, rec["snapshot_id"], rec["frame_ids"], app.get_session(who, sid).data["revision"]


def _create(app, sid, snap, ids, rev, key="key-00000001", who=G, confirmed=True):
    return app.handoff_create(who, sid, ids, snap, rev, confirmed, key)


@pytest.fixture()
def issued(app):
    sid, snap, ids, rev = _session(app)
    r = _create(app, sid, snap, ids[:3], rev)
    assert r.status.value == "OK", r.reasons
    return sid, snap, ids, rev, r.data


def test_create_shows_code_once_and_stores_only_its_hash(app, issued):
    _, _, ids, _, d = issued
    assert d["code"] and len(d["code"]) == 9 and d["frame_ids"] == ids[:3]
    row = app.repo.one("SELECT * FROM handoff WHERE handoff_id=?", (d["handoff_id"],))
    assert row["code_hash"] == code_hash(d["code"]) and d["code"] not in str(row)
    assert row["status"] == "ISSUED" and row["band"] == "medium"
    traces = str(app.repo.all("SELECT input_summary, output_summary FROM trace_step"))
    assert d["code"] not in traces and d["code"].replace("-", "") not in traces


def test_replay_same_key_does_not_reshow_code_and_conflict_blocks(app, issued):
    sid, snap, ids, rev, d = issued
    again = _create(app, sid, snap, ids[:3], rev)
    assert again.status.value == "OK" and again.data["replay"] and again.data["code"] is None
    assert again.data["handoff_id"] == d["handoff_id"] and app.repo.count("handoff") == 1
    assert _create(app, sid, snap, ids[:2], rev).reasons == ["IDEMPOTENCY_CONFLICT"]


@pytest.mark.parametrize("mut,reason", [
    (lambda ids: [], "FRAME_COUNT_OUT_OF_RANGE"),
    (lambda ids: ids[:4], "FRAME_COUNT_OUT_OF_RANGE"),
    (lambda ids: [ids[0], ids[0]], "DUPLICATE_FRAMES"),
    (lambda ids: ["NOT-A-SKU"], "UNKNOWN_SKU"),
])
def test_create_blocks_bad_frame_lists(app, mut, reason):
    sid, snap, ids, rev = _session(app)
    r = _create(app, sid, snap, mut(ids), rev)
    assert r.status.value == "BLOCK" and reason in r.reasons and app.repo.count("handoff") == 0


def test_create_blocks_unoffered_out_of_band_unconfirmed_stale_and_cross_owner(app, ds):
    sid, snap, ids, rev = _session(app)
    cat = ds.catalog
    other_band = str(cat[cat["size_band"] != "medium"]["frame_id"].iloc[0])
    unoffered = str(cat[(cat["size_band"] == "medium") & ~cat["frame_id"].isin(ids)]["frame_id"].iloc[0])
    assert "OUT_OF_BAND" in _create(app, sid, snap, [other_band], rev).reasons
    assert "SKU_NOT_OFFERED" in _create(app, sid, snap, [unoffered], rev).reasons
    assert _create(app, sid, snap, ids[:1], rev, confirmed=False).reasons == ["CONFIRMATION_REQUIRED"]
    assert _create(app, sid, snap, ids[:1], rev - 1).reasons == ["STALE_REVISION"]
    assert _create(app, sid, snap, ids[:1], rev, who="GUEST-intruder").reasons == ["NOT_OWNER"]
    assert app.repo.count("handoff") == 0


def test_one_active_handoff_per_session_until_revoked(app, issued):
    sid, snap, ids, rev, d = issued
    assert _create(app, sid, snap, ids[3:5], rev, key="key-00000002").reasons == ["ACTIVE_HANDOFF_EXISTS"]
    assert app.handoff_revoke("GUEST-intruder", d["handoff_id"]).reasons == ["NOT_OWNER"]
    assert app.handoff_revoke(G, d["handoff_id"]).status.value == "OK"
    assert app.handoff_redeem(S1, d["code"]).reasons == ["CODE_REVOKED"]
    assert _create(app, sid, snap, ids[3:5], rev, key="key-00000002").status.value == "OK"


def test_redeem_only_by_store_once_and_exposes_no_identity(app, issued):
    _, _, ids, _, d = issued
    assert app.handoff_redeem(G, d["code"]).reasons == ["NOT_STORE_ASSOCIATE"]
    r = app.handoff_redeem(S1, d["code"].lower().replace("-", " "))
    assert r.status.value == "OK" and r.data["frame_ids"] == ids[:3] and r.data["band"] == "medium"
    assert G not in str(r.data) and "session" not in str(r.data).lower()
    assert app.handoff_redeem(S1, d["code"]).data["replay"] is True
    assert app.handoff_redeem(S2, d["code"]).reasons == ["ALREADY_REDEEMED"]
    assert app.handoff_revoke(G, d["handoff_id"]).reasons == ["ALREADY_REDEEMED"]


def test_expired_code_blocks(app, issued):
    d = issued[4]
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    app.repo.conn.execute("UPDATE handoff SET expires_at=? WHERE handoff_id=?", (past, d["handoff_id"]))
    assert app.handoff_redeem(S1, d["code"]).reasons == ["CODE_EXPIRED"]
    assert app.handoff_status(G, d["handoff_id"]).data["status"] == "EXPIRED"


def test_brute_force_rate_limit_locks_even_the_right_code(app, issued):
    d = issued[4]
    for i in range(REDEEM_FAIL_LIMIT):
        assert app.handoff_redeem(S1, f"ZZZZ-ZZZ{i + 2}").reasons == ["CODE_INVALID"]
    assert app.handoff_redeem(S1, d["code"]).reasons == ["RATE_LIMITED"]
    assert app.handoff_redeem(S2, d["code"]).status.value == "OK"  # a different associate is not locked


def _redeemed(app, issued):
    d = issued[4]
    assert app.handoff_redeem(S1, d["code"]).status.value == "OK"
    return d["handoff_id"], issued[2]


def test_observation_rules_and_outcome_attaches_to_scanned_variant(app, ds, issued):
    hid, ids = _redeemed(app, issued)
    sub = str(ds.catalog[~ds.catalog["frame_id"].isin(ids[:3])]["frame_id"].iloc[0])
    ob = app.handoff_observe
    assert ob(S2, hid, "ev-1", ids[0], "tried", ids[0]).reasons == ["NOT_REDEEMER"]
    assert "TRIED_MUST_SCAN_OFFERED" in ob(S1, hid, "ev-1", ids[0], "tried", sub).reasons
    assert "SUBSTITUTION_REASON_REQUIRED" in ob(S1, hid, "ev-1", ids[0], "substituted", sub).reasons
    assert "UNKNOWN_SKU" in ob(S1, hid, "ev-1", ids[0], "substituted", "NOPE", "size_unavailable").reasons
    assert "NOT_OFFERED" in ob(S1, hid, "ev-1", ids[5], "tried", ids[5]).reasons
    assert "BAD_ISSUE" in ob(S1, hid, "ev-1", ids[0], "tried", ids[0], issue="diagnosis").reasons
    assert "UNAVAILABLE_HAS_NO_FIT" in ob(S1, hid, "ev-1", ids[0], "unavailable", liked="yes").reasons
    assert app.repo.count("handoff_observation") == 0
    ok = ob(S1, hid, "ev-1", ids[0], "substituted", sub, "size_unavailable", "before_adjustment", "slips_down", "no")
    assert ok.status.value == "OK" and ok.data["outcome_frame_id"] == sub
    assert ob(S1, hid, "ev-1", ids[0], "substituted", sub, "size_unavailable", "before_adjustment",
              "slips_down", "no").data["replay"] is True
    assert ob(S1, hid, "ev-1", ids[0], "tried", ids[0]).reasons == ["IDEMPOTENCY_CONFLICT"]
    assert ob(S1, hid, "ev-2", ids[0], "tried", ids[0]).reasons == ["CORRECTION_MUST_SUPERSEDE"]
    assert ob(S1, hid, "ev-u", ids[1], "unavailable").status.value == "OK"


def test_correction_supersedes_once_and_status_shows_live_rows(app, issued):
    hid, ids = _redeemed(app, issued)
    ob = app.handoff_observe
    assert ob(S1, hid, "ev-1", ids[0], "tried", ids[0], issue="too_wide").status.value == "OK"
    assert "SUPERSEDES_INVALID" in ob(S1, hid, "ev-x", ids[1], "tried", ids[1], supersedes="ev-1").reasons
    assert ob(S1, hid, "ev-2", ids[0], "tried", ids[0], issue="none", liked="yes", supersedes="ev-1").status.value == "OK"
    assert "ALREADY_SUPERSEDED" in ob(S1, hid, "ev-3", ids[0], "tried", ids[0], supersedes="ev-1").reasons
    st = app.handoff_status(G, hid)
    assert [(o["issue"], o["corrected"]) for o in st.data["observations"]] == [("none", True)]
    assert app.handoff_status(S1, hid).reasons == ["NOT_OWNER"]
    assert app.repo.count("handoff_observation") == 2  # the original is kept, not overwritten


def test_observation_window_closes(app, issued):
    hid, ids = _redeemed(app, issued)
    old = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    app.repo.conn.execute("UPDATE handoff SET redeemed_at=? WHERE handoff_id=?", (old, hid))
    assert app.handoff_observe(S1, hid, "ev-1", ids[0], "tried", ids[0]).reasons == ["OBSERVATION_WINDOW_CLOSED"]


def test_forget_my_data_removes_handoff_and_observations(app, issued):
    hid, ids = _redeemed(app, issued)
    assert app.handoff_observe(S1, hid, "ev-1", ids[0], "tried", ids[0]).status.value == "OK"
    p = app.propose_forget(G)
    assert p.data["counts"]["handoff"] == 1 and p.data["counts"]["handoff_observation"] == 1
    r = app.confirm_forget(G, p.data["request_id"], p.data["confirmation_digest"], "forget-key-0001")
    assert r.status.value == "OK", r.reasons
    assert app.repo.count("handoff") == 0 and app.repo.count("handoff_observation") == 0


def test_mutation_skipping_the_guard_would_let_a_stranger_redeem(app, issued, monkeypatch):
    """The checker matters: with the redeem check stubbed to ALLOW, a non-store actor gets the frames."""
    from framewise import handoff as mod
    from framewise.guard import GuardDecision, Verdict
    d = issued[4]
    h = app.repo.one("SELECT * FROM handoff WHERE handoff_id=?", (d["handoff_id"],))
    monkeypatch.setattr(mod, "handoff_redeem_check", lambda c, a, code: Verdict(GuardDecision.ALLOW, data={"handoff": h}))
    assert app.handoff_redeem(G, "anything").status.value == "OK"


def test_global_wrong_code_cap_survives_rotating_associate_ids(app, issued, monkeypatch):
    from framewise import guard
    monkeypatch.setattr(guard, "REDEEM_GLOBAL_INVALID_LIMIT", 6)
    for i in range(6):  # 2 wrong codes each from 3 ids: no single id reaches the per-associate limit
        assert app.handoff_redeem(f"STORE-r{i // 2}", f"ZZZZ-ZZZ{i + 2}").reasons == ["CODE_INVALID"]
    assert app.handoff_redeem("STORE-fresh", issued[4]["code"]).reasons == ["RATE_LIMITED_GLOBAL"]


def test_db_constraints_hold_without_the_guard(app, issued):
    import sqlite3
    hid, ids = _redeemed(app, issued)
    did = app.repo.one("SELECT decision_id FROM guard_decision LIMIT 1")["decision_id"]
    base = {"handoff_id": hid, "associate": S1, "offered_frame_id": ids[0], "scanned_frame_id": ids[0],
            "outcome": "tried", "substitution_reason": None, "stage": "not_recorded", "issue": "none", "liked": "unknown",
            "supersedes": None, "payload_digest": "x", "guard_decision_id": did, "created_at": "t"}
    ins = lambda **kw: app.repo.insert(app.repo.conn, "handoff_observation", {**base, **kw})
    for bad in ({"stage": "DROP TABLE"}, {"issue": "glaucoma"}, {"liked": "maybe"}, {"substitution_reason": "whim"}):
        with pytest.raises(sqlite3.IntegrityError):
            ins(event_id="b-" + next(iter(bad)), **bad)
    ins(event_id="e1")
    with pytest.raises(sqlite3.IntegrityError):  # a second live record for the same offered frame
        ins(event_id="e2")
    with pytest.raises(sqlite3.IntegrityError):
        app.repo.conn.execute("UPDATE handoff SET redeemed_by=NULL WHERE handoff_id=?", (hid,))


def test_old_handoff_tables_are_rebuilt_with_constraints(tmp_path):
    import sqlite3
    from framewise.repository import Repository
    db = str(tmp_path / "old.sqlite3")
    c = sqlite3.connect(db)
    c.executescript("""
      CREATE TABLE handoff (handoff_id TEXT PRIMARY KEY, owner TEXT NOT NULL, session_id TEXT NOT NULL,
        frame_ids TEXT NOT NULL, band TEXT NOT NULL, code_hash TEXT NOT NULL UNIQUE, status TEXT NOT NULL,
        redeemed_by TEXT, redeemed_at TEXT, idempotency_key TEXT NOT NULL, idempotency_digest TEXT NOT NULL,
        guard_decision_id TEXT NOT NULL, revision INTEGER NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
      CREATE TABLE handoff_observation (event_id TEXT PRIMARY KEY, handoff_id TEXT NOT NULL REFERENCES handoff(handoff_id),
        associate TEXT NOT NULL, offered_frame_id TEXT NOT NULL, scanned_frame_id TEXT, outcome TEXT NOT NULL,
        substitution_reason TEXT, stage TEXT NOT NULL, issue TEXT NOT NULL, liked TEXT NOT NULL, supersedes TEXT UNIQUE,
        payload_digest TEXT NOT NULL, guard_decision_id TEXT NOT NULL, created_at TEXT NOT NULL);
      INSERT INTO handoff VALUES ('h1','o','s','[]','medium','hash','REDEEMED','STORE-a','t','k','d','g',1,'t','t');
      INSERT INTO handoff_observation VALUES ('e1','h1','STORE-a','f','f','tried',NULL,'not_recorded','none','unknown',
        NULL,'p','g','t');""")
    c.commit(); c.close()
    r = Repository(db)
    sql = " ".join(x[0] for x in r.conn.execute("SELECT sql FROM sqlite_master WHERE name LIKE '%handoff%'") if x[0])
    assert "stage IN" in sql and "redeemed_by IS NOT NULL" in sql and "ux_handoff_obs_one_chain" in sql
    assert r.count("handoff") == 1 and r.count("handoff_observation") == 1
    fk = r.conn.execute("SELECT sql FROM sqlite_master WHERE name='handoff_observation'").fetchone()[0]
    assert "REFERENCES handoff(handoff_id)" in fk and "handoff_old" not in fk
    r.close()
