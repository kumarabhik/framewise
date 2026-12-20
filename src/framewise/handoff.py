"""Innovation 5: "Try these in store" handoff (design §8, §10). A LABELLED SANDBOX: no real store, stock or booking.

The shopper shares up to 3 verified frames (frame ids + size band only; never Rx, never identity) as a one-use code
that lives 15 minutes. Only the sha256 of the code is stored. A store associate (synthetic actor "STORE-...") redeems
it once and records what was actually tried. A different variant needs a reason, and the outcome is attached to
the frame actually scanned. Corrections supersede; they never overwrite. Every write runs the independent guard
first (guard.handoff_*_check) inside the same transaction.

Observations are NOT an input to Engine A (official rank). They are stored evidence for a later, owner-approved
learning step.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from framewise.guard import (CODE_ALPHABET, HANDOFF_TTL_MIN, code_hash, handoff_create_check, handoff_observe_check,
                             handoff_redeem_check, handoff_revoke_check)
from framewise.repository import dumps, new_id, now
from framewise.schemas import SkillResult, Status

SANDBOX_NOTE = "Sandbox demo: no real store, stock or appointment. The code only lets a demo associate see these frames."


def _new_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _status_of(h: dict) -> str:
    if h["status"] == "ISSUED" and datetime.fromisoformat(h["expires_at"]) < datetime.now(timezone.utc):
        return "EXPIRED"
    return h["status"]


def _frames(app, ids: list[str]) -> list[dict[str, Any]]:
    out = []
    for fid in ids:
        f = app.guard.snap.get(fid)
        out.append({"frame_id": fid, "band": getattr(f, "size_band", None), "shape": getattr(f, "shape", None),
                    "colour": getattr(f, "colour", None), "price": getattr(f, "price", None)} if f else {"frame_id": fid})
    return out


def _out(st, v, status: Status, data: dict, reasons: list[str]):
    st.guard = {"decision": v.decision.value, "reasons": v.reasons}
    st.status = status.value
    return status, data, reasons


def create(app, actor: str, sid: str, frame_ids: list[str], snapshot_id: Optional[str], expected_revision: int,
           confirmed: bool, idempotency_key: str) -> SkillResult:
    tr = app._tracer()
    with tr.step("handoff_create", n_frames=len(frame_ids) if isinstance(frame_ids, list) else None) as st:
        with app.repo.tx() as c:
            v = handoff_create_check(app.guard, c, actor, sid, frame_ids, snapshot_id, expected_revision, confirmed,
                                     idempotency_key)
            if "replay" in v.data:
                h = v.data["replay"]
                st.effect_id = h["handoff_id"]
                res = _out(st, v, Status.OK, {"handoff_id": h["handoff_id"], "replay": True, "code": None,
                                              "status": _status_of(h), "expires_at": h["expires_at"],
                                              "frame_ids": json.loads(h["frame_ids"]),
                                              "note": "Same request already made. The code is shown only once; "
                                                      "revoke and create a new one if it was lost."}, v.reasons)
            else:
                did = app._decision(c, actor, sid if "NOT_OWNER" not in v.reasons else None, "store_handoff", v)
                if not v.allowed:
                    res = _out(st, v, Status.BLOCK, {"guard_decision": "BLOCK"}, v.reasons)
                else:
                    code, hid = _new_code(), new_id("ho")
                    exp = (datetime.now(timezone.utc) + timedelta(minutes=HANDOFF_TTL_MIN)).isoformat()
                    app.repo.insert(c, "handoff", {
                        "handoff_id": hid, "owner": actor, "session_id": sid, "frame_ids": dumps(list(frame_ids)),
                        "band": v.data["session"]["band"], "code_hash": code_hash(code), "status": "ISSUED",
                        "redeemed_by": None, "redeemed_at": None, "idempotency_key": idempotency_key,
                        "idempotency_digest": v.data["idempotency_digest"], "guard_decision_id": did,
                        "revision": expected_revision, "created_at": now(), "expires_at": exp})
                    st.effect_id = hid
                    res = _out(st, v, Status.OK, {"handoff_id": hid, "code": code, "expires_at": exp, "replay": False,
                                                  "frame_ids": list(frame_ids), "status": "ISSUED",
                                                  "shared": ["frame ids", "size band"], "note": SANDBOX_NOTE}, [])
    return app._done(tr, *res)


def revoke(app, actor: str, handoff_id: str) -> SkillResult:
    tr = app._tracer()
    with tr.step("handoff_revoke") as st:
        with app.repo.tx() as c:
            v = handoff_revoke_check(c, actor, handoff_id)
            h = v.data.get("handoff") or {}
            app._decision(c, actor, h.get("session_id"), "handoff_revoke", v)
            if not v.allowed:
                res = _out(st, v, Status.BLOCK, {"guard_decision": "BLOCK"}, v.reasons)
            else:
                if not v.data.get("noop"):
                    c.execute("UPDATE handoff SET status='REVOKED' WHERE handoff_id=? AND status='ISSUED'", (handoff_id,))
                st.effect_id = handoff_id
                res = _out(st, v, Status.OK, {"handoff_id": handoff_id, "status": "REVOKED"}, v.reasons)
    return app._done(tr, *res)


def redeem(app, associate: str, code: str) -> SkillResult:
    tr = app._tracer()
    with tr.step("handoff_redeem") as st:   # the code itself is never traced
        with app.repo.tx() as c:
            v = handoff_redeem_check(c, associate, code)
            h = v.data.get("handoff")
            app._decision(c, associate, None, "handoff_redeem", v)
            if not v.allowed:
                res = _out(st, v, Status.BLOCK, {"guard_decision": "BLOCK"}, v.reasons)
            else:
                if not v.data.get("replay"):
                    c.execute("UPDATE handoff SET status='REDEEMED', redeemed_by=?, redeemed_at=? "
                              "WHERE handoff_id=? AND status='ISSUED'", (associate, now(), h["handoff_id"]))
                st.effect_id = h["handoff_id"]
                ids = json.loads(h["frame_ids"])
                # field allow-list: no owner, no session, no Rx, no preferences
                res = _out(st, v, Status.OK, {"handoff_id": h["handoff_id"], "band": h["band"], "frame_ids": ids,
                                              "frames": _frames(app, ids), "replay": bool(v.data.get("replay")),
                                              "note": SANDBOX_NOTE}, v.reasons)
    return app._done(tr, *res)


def observe(app, associate: str, handoff_id: str, event_id: str, offered_frame_id: str, outcome: str,
            scanned_frame_id: Optional[str] = None, substitution_reason: Optional[str] = None,
            stage: str = "not_recorded", issue: str = "none", liked: str = "unknown",
            supersedes: Optional[str] = None) -> SkillResult:
    o = {"handoff_id": handoff_id, "event_id": event_id, "offered_frame_id": offered_frame_id, "outcome": outcome,
         "scanned_frame_id": scanned_frame_id, "substitution_reason": substitution_reason, "stage": stage,
         "issue": issue, "liked": liked, "supersedes": supersedes}
    tr = app._tracer()
    with tr.step("handoff_observe", outcome=outcome if isinstance(outcome, str) else None) as st:
        with app.repo.tx() as c:
            v = handoff_observe_check(app.guard, c, associate, o)
            if "replay" in v.data:
                st.effect_id = event_id
                res = _out(st, v, Status.OK, {"event_id": event_id, "replay": True}, v.reasons)
            else:
                did = app._decision(c, associate, None, "handoff_observe", v)
                if not v.allowed:
                    res = _out(st, v, Status.BLOCK, {"guard_decision": "BLOCK"}, v.reasons)
                else:
                    app.repo.insert(c, "handoff_observation", {
                        **{k: o[k] for k in o}, "associate": associate, "payload_digest": v.data["payload_digest"],
                        "guard_decision_id": did, "created_at": now()})
                    st.effect_id = event_id
                    res = _out(st, v, Status.OK, {"event_id": event_id, "replay": False,
                                                  "outcome_frame_id": scanned_frame_id if outcome != "unavailable" else None},
                               [])
    return app._done(tr, *res)


def status(app, actor: str, handoff_id: str) -> SkillResult:
    """Owner-only read: the handoff and its live (not superseded) observations."""
    tr = app._tracer()
    with tr.step("handoff_status") as st:
        h = app.repo.one("SELECT * FROM handoff WHERE handoff_id=?", (handoff_id,))
        if not h or h["owner"] != actor:
            st.status = "BLOCK"
            return app._done(tr, Status.BLOCK, reasons=["NOT_OWNER"])
        obs = app.repo.all("SELECT o.* FROM handoff_observation o WHERE o.handoff_id=? AND NOT EXISTS "
                           "(SELECT 1 FROM handoff_observation n WHERE n.supersedes=o.event_id) ORDER BY o.created_at",
                           (handoff_id,))
        live = [{"offered_frame_id": r["offered_frame_id"], "outcome": r["outcome"],
                 "outcome_frame_id": r["scanned_frame_id"] if r["outcome"] != "unavailable" else None,
                 "substitution_reason": r["substitution_reason"], "stage": r["stage"], "issue": r["issue"],
                 "liked": r["liked"], "corrected": r["supersedes"] is not None} for r in obs]
        st.status = "OK"
    return app._done(tr, Status.OK, {"handoff_id": handoff_id, "status": _status_of(h), "expires_at": h["expires_at"],
                                     "frame_ids": json.loads(h["frame_ids"]), "observations": live,
                                     "note": SANDBOX_NOTE})


def active_for_session(app, actor: str, sid: str) -> Optional[dict[str, Any]]:
    h = app.repo.one("SELECT * FROM handoff WHERE session_id=? AND owner=? ORDER BY created_at DESC LIMIT 1", (sid, actor))
    return None if not h else {"handoff_id": h["handoff_id"], "status": _status_of(h), "expires_at": h["expires_at"],
                               "frame_ids": json.loads(h["frame_ids"])}
