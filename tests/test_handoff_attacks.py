"""LANE B attack suite for the "Try these in store" handoff (sandbox). Wider than LANE A's tests/test_handoff.py:
API X-Actor spoofing, DB constraint proofs, concurrency across connections, rate-limit window timing, code format and
entropy, no code at rest, forget with correction chains, cross-handoff supersedes, replay after revoke, mutations.

DB-level invariants were strict xfails until LANE A added the constraints (stage/issue/liked/reason CHECKs, REDEEMED needs
a redeemer, one live observation chain per frame); they are now plain tests. What remains guard-only (an unoffered
frame, a non-redeemer associate) is shown by the observe mutation test.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.guard import CODE_ALPHABET, REDEEM_FAIL_LIMIT, code_hash

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")
G, G2, S1, S2 = "GUEST-atk0001", "GUEST-atk0002", "STORE-atk01", "STORE-atk02"
CODE_RE = re.compile(rf"^[{CODE_ALPHABET}]{{4}}-[{CODE_ALPHABET}]{{4}}$")


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "atk.sqlite3")


@pytest.fixture()
def app(ds, cfg, db):
    from framewise.app import Framewise
    a = Framewise(ds, cfg, db)
    yield a
    a.close()


def ok(r):
    return r.status.value == "OK"


def session(app, who=G, band="medium"):
    sid = app.create_session(who, who).data["session_id"]
    rev = app.get_session(who, sid).data["revision"]
    assert ok(app.update_preferences(who, sid, {"kind": "size_band", "value": band}, rev, True))
    rec = app.recommend_frames(who, sid).data
    return sid, rec["snapshot_id"], rec["frame_ids"], app.get_session(who, sid).data["revision"]


def create(app, who=G, key="atk-key-0001", n=3):
    sid, snap, ids, rev = session(app, who)
    r = app.handoff_create(who, sid, ids[:n], snap, rev, True, key)
    assert ok(r), r.reasons
    return sid, snap, ids, rev, r.data


def redeemed(app, who=G, assoc=S1, key="atk-key-0001"):
    sid, snap, ids, rev, h = create(app, who, key)
    assert ok(app.handoff_redeem(assoc, h["code"]))
    return h


def rows(app, table):
    return app.repo.all(f"SELECT * FROM {table}")


# ====================================================================== API: X-Actor spoofing and leakage
@pytest.fixture()
def client(app):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from framewise.api import create_api
    return TestClient(create_api(app))


def test_api_requires_x_actor_on_every_handoff_route(client, app):
    sid, snap, ids, rev, h = create(app)
    calls = [("post", f"/api/session/{sid}/handoff", {"frame_ids": ids[:1], "snapshot_id": snap, "expected_revision": rev,
                                                      "confirmed": True, "idempotency_key": "api-key-0001"}),
             ("get", f"/api/handoff/{h['handoff_id']}", None), ("post", f"/api/handoff/{h['handoff_id']}/revoke", None),
             ("post", "/api/store/redeem", {"code": h["code"]}),
             ("post", f"/api/store/handoff/{h['handoff_id']}/observe", {"event_id": "e1", "offered_frame_id": ids[0],
                                                                         "outcome": "tried", "scanned_frame_id": ids[0]})]
    for m, url, body in calls:
        r = getattr(client, m)(url, json=body) if body is not None else getattr(client, m)(url)
        assert r.status_code == 401, (url, r.status_code)
    assert rows(app, "handoff")[0]["status"] == "ISSUED"  # nothing happened


def test_api_spoofed_actor_cannot_touch_another_shoppers_handoff(client, app):
    sid, snap, ids, rev, h = create(app)
    hid = h["handoff_id"]
    for who in (G2, S1, "", " ", G.lower(), G + " "):
        hdr = {"X-Actor": who} if who.strip() else {}
        st = client.get(f"/api/handoff/{hid}", headers=hdr)
        rv = client.post(f"/api/handoff/{hid}/revoke", headers=hdr)
        cr = client.post(f"/api/session/{sid}/handoff", headers=hdr, json={
            "frame_ids": ids[3:4], "snapshot_id": snap, "expected_revision": rev, "confirmed": True,
            "idempotency_key": "spoof-key-0001"})
        for r in (st, rv, cr):
            assert r.status_code == 401 or r.json()["status"] == "BLOCK", (who, r.status_code, r.text[:200])
    assert [x["status"] for x in rows(app, "handoff")] == ["ISSUED"] and len(rows(app, "handoff")) == 1


def test_api_shopper_cannot_redeem_or_observe_and_associate_cannot_read_status(client, app):
    sid, snap, ids, rev, h = create(app)
    assert client.post("/api/store/redeem", headers={"X-Actor": G}, json={"code": h["code"]}).json()["reasons"] == ["NOT_STORE_ASSOCIATE"]
    assert client.post("/api/store/redeem", headers={"X-Actor": "STORE-"}, json={"code": h["code"]}).json()["reasons"] == ["NOT_STORE_ASSOCIATE"]
    assert client.get(f"/api/handoff/{h['handoff_id']}", headers={"X-Actor": S1}).json()["reasons"] == ["NOT_OWNER"]
    r = client.post("/api/store/redeem", headers={"X-Actor": S1}, json={"code": h["code"]}).json()
    assert r["status"] == "OK"
    ob = client.post(f"/api/store/handoff/{h['handoff_id']}/observe", headers={"X-Actor": G},
                     json={"event_id": "e-shopper", "offered_frame_id": ids[0], "outcome": "tried", "scanned_frame_id": ids[0]})
    assert ob.json()["status"] == "BLOCK" and rows(app, "handoff_observation") == []


def test_api_redeem_response_carries_no_identity_session_or_rx(client, app):
    sid, snap, ids, rev, h = create(app)
    r = client.post("/api/store/redeem", headers={"X-Actor": S1}, json={"code": h["code"]}).json()
    text = json.dumps(r)
    assert G not in text and sid not in text
    for k in ("owner", "shopper_id", "session_id", "sph_od", "sph_os", "cyl_od", "pd_binocular_mm", "budget", "locks"):
        assert f'"{k}"' not in text, k


def test_api_body_poisoning_is_rejected_without_effect(client, app):
    sid, snap, ids, rev = session(app)
    hdr = {"X-Actor": G}
    bad = [{"frame_ids": "not-a-list", "expected_revision": rev, "confirmed": True, "idempotency_key": "poison-0001"},
           {"frame_ids": ids[:4], "expected_revision": rev, "confirmed": True, "idempotency_key": "poison-0002"},
           {"frame_ids": ids[:1], "expected_revision": rev, "confirmed": True, "idempotency_key": "short"},
           {"frame_ids": ids[:1], "expected_revision": rev, "confirmed": True, "idempotency_key": "poison-0003", "owner": G2},
           {"frame_ids": ["x' OR '1'='1"], "snapshot_id": snap, "expected_revision": rev, "confirmed": True,
            "idempotency_key": "poison-0004"}]
    for b in bad:
        r = client.post(f"/api/session/{sid}/handoff", headers=hdr, json=b)
        assert r.status_code == 422 or r.json()["status"] == "BLOCK", (b, r.status_code)
    assert rows(app, "handoff") == []


# ====================================================================== DB constraints (bypassing the guard)
def _raw_handoff(app, **over):
    did = app.repo.one("SELECT decision_id FROM guard_decision LIMIT 1")["decision_id"]
    row = {"handoff_id": "ho_raw", "owner": G, "session_id": app.repo.one("SELECT session_id FROM session LIMIT 1")["session_id"],
           "frame_ids": "[]", "band": "medium", "code_hash": "h_raw", "status": "ISSUED", "redeemed_by": None,
           "redeemed_at": None, "idempotency_key": "raw-key", "idempotency_digest": "d", "guard_decision_id": did,
           "revision": 1, "created_at": "2026-01-01T00:00:00+00:00", "expires_at": "2099-01-01T00:00:00+00:00"} | over
    with app.repo.tx() as c:
        app.repo.insert(c, "handoff", row)


def _raw_obs(app, hid, **over):
    did = app.repo.one("SELECT decision_id FROM guard_decision LIMIT 1")["decision_id"]
    row = {"event_id": "ev_raw", "handoff_id": hid, "associate": S1, "offered_frame_id": "F", "scanned_frame_id": "F",
           "outcome": "tried", "substitution_reason": None, "stage": "not_recorded", "issue": "none", "liked": "unknown",
           "supersedes": None, "payload_digest": "d", "guard_decision_id": did, "created_at": "2026-01-01T00:00:00+00:00"} | over
    with app.repo.tx() as c:
        app.repo.insert(c, "handoff_observation", row)


@pytest.mark.parametrize("over", [{"status": "ACTIVE"}, {"code_hash": None}, {"owner": None},
                                  {"session_id": "se_does_not_exist"}, {"guard_decision_id": "gd_missing"}],
                         ids=["status_check", "code_hash_not_null", "owner_not_null", "session_fk", "guard_decision_fk"])
def test_db_rejects_bad_handoff_rows(app, over):
    create(app)
    with pytest.raises(sqlite3.IntegrityError):
        _raw_handoff(app, **over)


def test_db_unique_code_hash_and_idempotency_key(app):
    sid, snap, ids, rev, h = create(app)
    real = rows(app, "handoff")[0]
    with pytest.raises(sqlite3.IntegrityError):
        _raw_handoff(app, code_hash=real["code_hash"])
    with pytest.raises(sqlite3.IntegrityError):
        _raw_handoff(app, idempotency_key=real["idempotency_key"])


@pytest.mark.parametrize("over", [{"outcome": "loved_it"}, {"handoff_id": "ho_missing"}, {"supersedes": "ev_missing"}],
                         ids=["outcome_check", "handoff_fk", "supersedes_fk"])
def test_db_rejects_bad_observation_rows(app, over):
    h = redeemed(app)
    with pytest.raises(sqlite3.IntegrityError):
        _raw_obs(app, h["handoff_id"], **over)


def test_db_supersedes_is_unique_so_a_double_correction_cannot_land(app):
    h = redeemed(app)
    _raw_obs(app, h["handoff_id"], event_id="ev1")
    _raw_obs(app, h["handoff_id"], event_id="ev2", supersedes="ev1")
    with pytest.raises(sqlite3.IntegrityError):
        _raw_obs(app, h["handoff_id"], event_id="ev3", supersedes="ev1")


@pytest.mark.parametrize("over", [{"stage": "DROP TABLE"}, {"issue": "x"}, {"liked": "maybe"},
                                  {"substitution_reason": "bribe"}], ids=["stage", "issue", "liked", "reason"])
def test_db_enum_columns_have_check_constraints(app, over):
    h = redeemed(app)
    with pytest.raises(sqlite3.IntegrityError):
        _raw_obs(app, h["handoff_id"], **over)


def test_db_one_root_observation_per_offered_frame(app):
    h = redeemed(app)
    _raw_obs(app, h["handoff_id"], event_id="ev1")
    with pytest.raises(sqlite3.IntegrityError):
        _raw_obs(app, h["handoff_id"], event_id="ev2")  # second live record for the same frame


@pytest.mark.parametrize("over", [{"redeemed_by": None, "redeemed_at": "2026-01-01T00:00:00+00:00"},
                                  {"redeemed_by": S1, "redeemed_at": None}], ids=["no_redeemer", "no_time"])
def test_db_redeemed_rows_need_redeemer_and_time(app, over):
    create(app)
    with pytest.raises(sqlite3.IntegrityError):
        _raw_handoff(app, handoff_id="ho_r", code_hash="h2", idempotency_key="k2", status="REDEEMED", **over)


def test_db_correction_chain_still_allowed(app):
    h = redeemed(app)  # the partial unique index must not block a legitimate correction
    _raw_obs(app, h["handoff_id"], event_id="ev1")
    _raw_obs(app, h["handoff_id"], event_id="ev2", supersedes="ev1")
    _raw_obs(app, h["handoff_id"], event_id="ev3", supersedes="ev2")
    assert len(rows(app, "handoff_observation")) == 3


# ====================================================================== concurrency across connections
def _race(fns):
    barrier, out = threading.Barrier(len(fns)), [None] * len(fns)

    def run(i, f):
        barrier.wait()
        try:
            out[i] = f()
        except Exception as e:  # noqa: BLE001
            out[i] = e
    ts = [threading.Thread(target=run, args=(i, f)) for i, f in enumerate(fns)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    return out


@pytest.fixture()
def twin(ds, cfg, db, app):
    """A second Framewise on the SAME database file (a second server process)."""
    from framewise.app import Framewise
    b = Framewise(ds, cfg, db)
    yield b
    b.close()


def test_parallel_redeem_by_two_associates_exactly_one_wins(app, twin):
    wins = 0
    for i in range(10):
        _, _, _, _, h = create(app, who=f"GUEST-race{i:03d}", key=f"race-key-{i:04d}")
        s1, s2 = f"STORE-ra{i:03d}", f"STORE-rb{i:03d}"  # fresh ids: a lost race counts toward the redeem lockout
        a, b = _race([lambda: app.handoff_redeem(s1, h["code"]), lambda: twin.handoff_redeem(s2, h["code"])])
        assert not isinstance(a, Exception) and not isinstance(b, Exception), (a, b)
        res = sorted([(x.status.value, tuple(x.reasons)) for x in (a, b)])
        assert res == [("BLOCK", ("ALREADY_REDEEMED",)), ("OK", ())], res
        wins += 1
        row = app.repo.one("SELECT * FROM handoff WHERE handoff_id=?", (h["handoff_id"],))
        assert row["status"] == "REDEEMED" and row["redeemed_by"] in (s1, s2)
    assert wins == 10


def test_parallel_creates_in_one_session_give_one_handoff(app, twin):
    sid, snap, ids, rev = session(app)
    a, b = _race([lambda: app.handoff_create(G, sid, ids[:2], snap, rev, True, "par-key-0001"),
                  lambda: twin.handoff_create(G, sid, ids[2:4], snap, rev, True, "par-key-0002")])
    assert not isinstance(a, Exception) and not isinstance(b, Exception), (a, b)
    assert sorted(x.status.value for x in (a, b)) == ["BLOCK", "OK"]
    assert [x for x in (a, b) if x.status.value == "BLOCK"][0].reasons == ["ACTIVE_HANDOFF_EXISTS"]
    assert len(rows(app, "handoff")) == 1


def test_parallel_same_key_creates_one_and_replays_without_code(app, twin):
    sid, snap, ids, rev = session(app)
    a, b = _race([lambda: app.handoff_create(G, sid, ids[:2], snap, rev, True, "same-key-0001"),
                  lambda: twin.handoff_create(G, sid, ids[:2], snap, rev, True, "same-key-0001")])
    codes = [x.data.get("code") for x in (a, b)]
    assert all(ok(x) for x in (a, b)) and sum(c is not None for c in codes) == 1
    assert len(rows(app, "handoff")) == 1


def test_parallel_observations_on_one_frame_keep_one_live_record(app, twin):
    h = redeemed(app)
    f = h["frame_ids"][0]
    a, b = _race([lambda: app.handoff_observe(S1, h["handoff_id"], "par-e1", f, "tried", f),
                  lambda: twin.handoff_observe(S1, h["handoff_id"], "par-e2", f, "unavailable")])
    assert sorted(x.status.value for x in (a, b)) == ["BLOCK", "OK"]
    assert len(rows(app, "handoff_observation")) == 1


# ====================================================================== rate-limit window timing
def _age_fails(app, assoc, minutes):
    t = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    with app.repo.tx() as c:
        c.execute("UPDATE guard_decision SET created_at=? WHERE owner=? AND action_kind='handoff_redeem' AND decision='BLOCK'",
                  (t, assoc))


def _fail(app, assoc, n):
    for i in range(n):
        assert app.handoff_redeem(assoc, f"ZZZZ-ZZZ{i % 10 if i < 8 else 'Z'}").reasons == ["CODE_INVALID"]


def test_rate_limit_window_edges(app):
    _, _, _, _, h = create(app)
    _fail(app, S1, REDEEM_FAIL_LIMIT - 1)
    assert app.handoff_redeem(S1, "ZZZZ-ZZZZ").reasons == ["CODE_INVALID"]  # 5th failure is still a normal answer
    assert app.handoff_redeem(S1, h["code"]).reasons == ["RATE_LIMITED"]  # now locked, even with the right code
    _age_fails(app, S1, 14)  # still inside the 15-minute window
    assert app.handoff_redeem(S1, h["code"]).reasons == ["RATE_LIMITED"]
    _age_fails(app, S1, 16)  # all failures aged out
    assert ok(app.handoff_redeem(S1, h["code"]))


def test_attempts_while_locked_keep_the_lock(app):
    _, _, _, _, h = create(app)
    _fail(app, S1, REDEEM_FAIL_LIMIT)
    _age_fails(app, S1, 10)
    for _ in range(REDEEM_FAIL_LIMIT):  # hammering while locked adds fresh failures
        assert app.handoff_redeem(S1, h["code"]).reasons == ["RATE_LIMITED"]
    with app.repo.tx() as c:  # age only the original five past the window
        c.execute("UPDATE guard_decision SET created_at=? WHERE owner=? AND action_kind='handoff_redeem' "
                  "AND decision='BLOCK' AND created_at<?", ((datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat(),
                                                           S1, (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()))
    assert app.handoff_redeem(S1, h["code"]).reasons == ["RATE_LIMITED"]


def test_rotating_ids_below_the_global_cap_still_redeem(app):
    """Finding 2 scenario: per-associate budgets reset with a new id, but wrong codes now also count globally."""
    _, _, _, _, h = create(app)
    _fail(app, S1, REDEEM_FAIL_LIMIT)
    assert app.handoff_redeem(S1, h["code"]).reasons == ["RATE_LIMITED"]
    _fail(app, S2, REDEEM_FAIL_LIMIT - 1)
    assert ok(app.handoff_redeem("STORE-atk03", h["code"]))  # 9 wrong codes total < global cap


def test_global_cap_stops_rotating_ids_at_the_real_limit(app):
    from framewise.guard import REDEEM_GLOBAL_INVALID_LIMIT as CAP
    _, _, _, _, h = create(app)
    per = REDEEM_FAIL_LIMIT - 1  # stay just under each associate's own limit
    n, i = 0, 0
    while n < CAP:
        k = min(per, CAP - n)
        _fail(app, f"STORE-rot{i:03d}", k)
        n, i = n + k, i + 1
    assert n == CAP and i == math.ceil(CAP / per)
    # a fresh associate with the RIGHT code is paused: the cap is global, not per id
    assert app.handoff_redeem("STORE-fresh01", h["code"]).reasons == ["RATE_LIMITED_GLOBAL"]
    # the cap counts wrong codes only: the RATE_LIMITED_GLOBAL refusals do not extend it
    for _ in range(3):
        assert app.handoff_redeem("STORE-fresh02", h["code"]).reasons == ["RATE_LIMITED_GLOBAL"]
    with app.repo.tx() as c:  # age every wrong code past the 15-minute window
        c.execute("UPDATE guard_decision SET created_at=? WHERE action_kind='handoff_redeem' AND reasons LIKE '%CODE_INVALID%'",
                  ((datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat(),))
    assert ok(app.handoff_redeem("STORE-fresh03", h["code"]))


def test_global_cap_one_below_the_limit_does_not_trip(app):
    from framewise.guard import REDEEM_GLOBAL_INVALID_LIMIT as CAP
    _, _, _, _, h = create(app)
    n, i = 0, 0
    while n < CAP - 1:
        k = min(REDEEM_FAIL_LIMIT - 1, CAP - 1 - n)
        _fail(app, f"STORE-below{i:03d}", k)
        n, i = n + k, i + 1
    assert ok(app.handoff_redeem("STORE-fresh04", h["code"]))


def test_non_store_failures_do_not_lock_an_associate(app):
    _, _, _, _, h = create(app)
    for _ in range(REDEEM_FAIL_LIMIT + 2):
        assert app.handoff_redeem("GUEST-mallory", "ZZZZ-ZZZZ").reasons == ["NOT_STORE_ASSOCIATE"]
    assert ok(app.handoff_redeem(S1, h["code"]))


# ====================================================================== code format, entropy, no code at rest
def test_code_format_alphabet_and_entropy():
    from framewise.handoff import _new_code
    codes = [_new_code() for _ in range(3000)]
    assert all(CODE_RE.match(c) for c in codes)
    assert len(set(codes)) == len(codes)
    chars = "".join(c.replace("-", "") for c in codes)
    assert set(chars) == set(CODE_ALPHABET) and not set("01OIL") & set(chars)
    freq = [chars.count(a) / len(chars) for a in CODE_ALPHABET]
    assert max(freq) < 1.5 / len(CODE_ALPHABET) and min(freq) > 0.5 / len(CODE_ALPHABET)  # roughly uniform
    assert 8 * math.log2(len(CODE_ALPHABET)) > 39  # ~39.6 bits; 15 min TTL + 5 fails per associate


def test_code_normalisation_accepts_case_spaces_and_dash_only(app):
    _, _, _, _, h = create(app)
    c = h["code"]
    assert CODE_RE.match(c)
    assert ok(app.handoff_redeem(S1, f"  {c.lower().replace('-', ' ')} "))
    assert app.handoff_redeem(S1, c).reasons == ["IDEMPOTENT_REPLAY"]
    assert app.handoff_redeem(S2, c + "X").reasons in (["CODE_INVALID"], ["ALREADY_REDEEMED"])


def test_code_never_stored_or_traced(app):
    sid, snap, ids, rev, h = create(app)
    code, norm = h["code"], h["code"].replace("-", "")
    app.handoff_redeem(S2, code[:-1] + ("A" if code[-1] != "A" else "B"))  # a wrong code is not stored either
    app.handoff_redeem(S1, code)
    app.handoff_status(G, h["handoff_id"])
    app.handoff_create(G, sid, ids[:3], snap, rev, True, "atk-key-0001")  # replay
    hits = []
    for (t,) in app.repo.conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        for r in app.repo.conn.execute(f"SELECT * FROM {t}").fetchall():
            for v in tuple(r):
                if isinstance(v, str) and (code in v or norm in v or code.lower() in v or norm.lower() in v):
                    hits.append(t)
    assert hits == [], hits
    assert rows(app, "handoff")[0]["code_hash"] == code_hash(code)


def test_replay_after_revoke_does_not_resurrect(app):
    sid, snap, ids, rev, h = create(app)
    assert ok(app.handoff_revoke(G, h["handoff_id"]))
    r = app.handoff_create(G, sid, ids[:3], snap, rev, True, "atk-key-0001")
    assert ok(r) and r.data["replay"] and r.data["code"] is None and r.data["status"] == "REVOKED"
    assert app.handoff_redeem(S1, h["code"]).reasons == ["CODE_REVOKED"]


def test_expiry_frees_the_session_and_blocks_the_code(app):
    sid, snap, ids, rev, h = create(app)
    with app.repo.tx() as c:
        c.execute("UPDATE handoff SET expires_at=? WHERE handoff_id=?",
                  ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), h["handoff_id"]))
    assert app.handoff_redeem(S1, h["code"]).reasons == ["CODE_EXPIRED"]
    assert app.handoff_status(G, h["handoff_id"]).data["status"] == "EXPIRED"
    assert ok(app.handoff_create(G, sid, ids[3:4], snap, rev, True, "atk-key-0002"))  # a new one may be issued


def test_revoke_after_redeem_is_refused_and_stranger_revoke_blocked(app):
    h = redeemed(app)
    assert app.handoff_revoke(G, h["handoff_id"]).reasons == ["ALREADY_REDEEMED"]
    assert app.handoff_revoke(G2, h["handoff_id"]).reasons == ["NOT_OWNER"]
    assert app.handoff_revoke(S1, h["handoff_id"]).reasons == ["NOT_OWNER"]


# ====================================================================== observations: cross-handoff, replay, chains
def test_supersedes_cannot_point_into_another_handoff_or_frame(app):
    h1 = redeemed(app, who=G, key="k-h1-00001")
    h2 = redeemed(app, who=G2, key="k-h2-00001")
    f1, f2 = h1["frame_ids"][0], h1["frame_ids"][1]
    assert ok(app.handoff_observe(S1, h1["handoff_id"], "e-h1", f1, "tried", f1))
    assert ok(app.handoff_observe(S1, h2["handoff_id"], "e-h2", h2["frame_ids"][0], "tried", h2["frame_ids"][0]))
    x = app.handoff_observe(S1, h2["handoff_id"], "e-x", h2["frame_ids"][0], "unavailable", supersedes="e-h1")
    assert x.reasons == ["SUPERSEDES_INVALID"]
    y = app.handoff_observe(S1, h1["handoff_id"], "e-y", f2, "unavailable", supersedes="e-h1")  # other frame
    assert y.reasons == ["SUPERSEDES_INVALID"]


def test_event_id_reused_on_another_handoff_is_a_conflict_not_a_replay(app):
    h1 = redeemed(app, who=G, key="k-h1-00002")
    h2 = redeemed(app, who=G2, key="k-h2-00002")
    f = h1["frame_ids"][0]
    assert ok(app.handoff_observe(S1, h1["handoff_id"], "same-ev", f, "tried", f))
    r = app.handoff_observe(S1, h2["handoff_id"], "same-ev", h2["frame_ids"][0], "tried", h2["frame_ids"][0])
    assert r.reasons == ["IDEMPOTENCY_CONFLICT"]
    assert len(rows(app, "handoff_observation")) == 1


def test_a_second_associate_cannot_observe_or_correct(app):
    h = redeemed(app)
    f = h["frame_ids"][0]
    assert ok(app.handoff_observe(S1, h["handoff_id"], "e1", f, "tried", f))
    assert app.handoff_observe(S2, h["handoff_id"], "e2", f, "unavailable", supersedes="e1").reasons == ["NOT_REDEEMER"]
    assert app.handoff_observe(S2, h["handoff_id"], "e1", f, "tried", f).reasons == ["NOT_REDEEMER"]  # no replay either


@pytest.mark.parametrize("kw,reason", [
    ({"outcome": "tried", "scanned_frame_id": None}, "TRIED_MUST_SCAN_OFFERED"),
    ({"outcome": "tried", "substitution_reason": "other"}, "TRIED_MUST_SCAN_OFFERED"),
    ({"outcome": "substituted", "scanned_frame_id": "SELF", "substitution_reason": "other"}, "SUBSTITUTE_MUST_DIFFER"),
    ({"outcome": "unavailable", "liked": "yes"}, "UNAVAILABLE_HAS_NO_FIT"),
    ({"outcome": "TRIED"}, "BAD_OUTCOME"),
    ({"outcome": "tried", "stage": "before_adjustment ", "scanned_frame_id": "SELF"}, "BAD_STAGE"),
    ({"outcome": "tried", "issue": "too_wide;--", "scanned_frame_id": "SELF"}, "BAD_ISSUE"),
    ({"outcome": "tried", "liked": None, "scanned_frame_id": "SELF"}, "BAD_LIKED"),
], ids=["tried_no_scan", "tried_with_reason", "sub_same", "unavailable_liked", "case_outcome", "stage_space",
        "issue_sql", "liked_none"])
def test_observation_poisoning(app, kw, reason):
    h = redeemed(app)
    f = h["frame_ids"][0]
    kw = {k: (f if v == "SELF" else v) for k, v in kw.items()}
    kw.setdefault("scanned_frame_id", None if kw["outcome"] != "tried" else f)
    r = app.handoff_observe(S1, h["handoff_id"], "e-p", f, **kw)
    assert r.status.value == "BLOCK" and reason in r.reasons, r.reasons
    assert rows(app, "handoff_observation") == []


# ====================================================================== forget
def test_forget_removes_correction_chains_and_the_code_stops_working(app):
    h = redeemed(app)
    f = h["frame_ids"][0]
    assert ok(app.handoff_observe(S1, h["handoff_id"], "c1", f, "tried", f))
    assert ok(app.handoff_observe(S1, h["handoff_id"], "c2", f, "unavailable", supersedes="c1"))
    assert ok(app.handoff_observe(S1, h["handoff_id"], "c3", f, "tried", f, issue="too_wide", supersedes="c2"))
    other = redeemed(app, who=G2, key="k-other-0001")  # someone else's handoff must survive
    p = app.propose_forget(G)
    assert ok(p), p.reasons
    c = app.confirm_forget(G, p.data["request_id"], p.data["confirmation_digest"], "forget-key-0001")
    assert ok(c), c.reasons
    assert [r["handoff_id"] for r in rows(app, "handoff")] == [other["handoff_id"]]
    assert rows(app, "handoff_observation") == []
    assert app.repo.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert app.handoff_status(G, h["handoff_id"]).reasons == ["NOT_OWNER"]
    assert app.handoff_redeem("STORE-atk09", h["code"]).reasons == ["CODE_INVALID"]
    assert app.handoff_observe(S1, h["handoff_id"], "c4", f, "tried", f).reasons == ["NOT_REDEEMER"]


# ====================================================================== mutations: the checker matters
def test_mutation_skipping_owner_check_lets_a_stranger_issue_a_code_for_someone_elses_session(app, monkeypatch):
    import framewise.handoff as ho
    sid, snap, ids, rev = session(app)
    assert app.handoff_create(G2, sid, ids[:1], snap, rev, True, "mut-key-0001").reasons == ["NOT_OWNER"]
    real = ho.handoff_create_check
    monkeypatch.setattr(ho, "handoff_create_check",
                        lambda g, c, actor, s, *a: real(g, c, G, s, *a))  # guard "forgets" who is asking
    r = app.handoff_create(G2, sid, ids[:1], snap, rev, True, "mut-key-0001")
    assert ok(r) and r.data["code"]  # the effect occurs without the check
    assert rows(app, "handoff")[0]["owner"] == G2


def test_mutation_skipping_revoke_check_lets_a_stranger_revoke(app, monkeypatch):
    import framewise.guard as gd
    import framewise.handoff as ho
    _, _, _, _, h = create(app)
    monkeypatch.setattr(ho, "handoff_revoke_check", lambda c, actor, hid: gd.Verdict(gd.GuardDecision.ALLOW, data={}))
    assert ok(app.handoff_revoke(G2, h["handoff_id"]))
    assert rows(app, "handoff")[0]["status"] == "REVOKED"


def test_mutation_skipping_observe_check_db_stops_bad_enums_but_not_unoffered_frames(app, monkeypatch):
    import framewise.guard as gd
    import framewise.handoff as ho
    h = redeemed(app)
    f = h["frame_ids"][0]
    monkeypatch.setattr(ho, "handoff_observe_check",
                        lambda g, c, a, o: gd.Verdict(gd.GuardDecision.ALLOW, data={"payload_digest": "x"}))
    # defence in depth: with the guard skipped, the DB CHECKs refuse poisoned enums and outcomes
    for kw in ({"stage": "DROP TABLE"}, {"issue": "x"}, {"liked": "maybe"}):
        with pytest.raises(sqlite3.IntegrityError):
            app.handoff_observe(S2, h["handoff_id"], f"m-{list(kw)[0]}", f, "tried", f, **kw)
    with pytest.raises(sqlite3.IntegrityError):
        app.handoff_observe(S1, h["handoff_id"], "m-out", f, "loved_it", f)
    assert rows(app, "handoff_observation") == []
    # still guard-only: an unoffered frame from an associate who never redeemed lands when the check is skipped
    assert ok(app.handoff_observe(S2, h["handoff_id"], "m1", "NOT-OFFERED", "tried", "NOT-OFFERED"))
    r = rows(app, "handoff_observation")
    assert len(r) == 1 and r[0]["offered_frame_id"] == "NOT-OFFERED" and r[0]["associate"] == S2
