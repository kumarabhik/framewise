"""Owner-scoped "forget my data": propose (exact counts, nothing changes) -> explicit confirm -> one transaction.

What is removed: every app-stored row the actor owns (shopper record, prescription revisions, sessions, preferences,
recommendation/search snapshots, swap assessments, try-on proposals and pending sandbox requests, reviews,
A/B assignment and events).
What is kept, pseudonymised: guard decisions (owner -> salted hash, session link removed) and trace steps (the
actor's and their session IDs replaced by "[forgotten]"), so safety evidence stays countable without identifying anyone.
What cannot be forgotten here: the read-only source dataset this app was started with (here: synthetic files). A new
session for the same ID reads it again; that is disclosed in the summary, never hidden.
All checks are in guard.py (forget_propose_check / forget_confirm_check); this module only executes an ALLOW.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from framewise.guard import FORGET_DOMAIN, forget_confirm_check, forget_digest, forget_propose_check
from framewise.repository import dumps, new_id, now
from framewise.schemas import SkillResult, Status

DDL = """
CREATE TABLE IF NOT EXISTS forget_request (
  request_id TEXT PRIMARY KEY, owner TEXT, owner_hash TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PROPOSED','DONE')), scope_digest TEXT NOT NULL, counts TEXT NOT NULL,
  digest TEXT NOT NULL, idempotency_key TEXT, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, completed_at TEXT,
  UNIQUE (owner_hash, idempotency_key));
"""
REDACTED = "[forgotten]"
TRACE_TEXT_COLS = ("input_summary", "output_summary", "effect_id", "verifier", "guard")


def _ensure(app) -> None:
    app.repo.conn.executescript(DDL)
    app.repo.conn.execute("INSERT OR IGNORE INTO meta VALUES ('forget_salt', ?)", (secrets.token_hex(16),))


def owner_hash(app, actor: str) -> str:
    """Salted per database, so the pseudonym cannot be recomputed from a guessable shopper ID elsewhere."""
    salt = app.repo.conn.execute("SELECT v FROM meta WHERE k='forget_salt'").fetchone()[0]
    return "forgotten:" + hashlib.sha256(f"{salt}:{actor}".encode()).hexdigest()[:16]


def _summary(counts: dict[str, int]) -> list[str]:
    lab = {"shopper": "shopper record", "prescription_revision": "prescription version(s)", "session": "session(s)",
           "preference_event": "saved preference(s)", "recommendation_snapshot": "recommendation/search list(s)",
           "swap_assessment": "swap comparison(s)", "action_proposal": "try-on proposal(s)",
           "action_request": "pending sandbox try-on request(s)", "review": "human review item(s)",
           "experiment_assignment": "A/B assignment(s)", "handoff": "store handoff code(s)",
           "handoff_observation": "in-store fit note(s)", "experiment_event": "A/B event(s)"}
    out = [f"Delete {counts[t]} {lab[t]}" for t in FORGET_DOMAIN if counts.get(t)]
    if counts.get("guard_decision"):
        out.append(f"Keep {counts['guard_decision']} safety-check record(s), with your ID replaced by an anonymous code")
    if counts.get("trace_step"):
        out.append(f"Keep {counts['trace_step']} audit-trail step(s), with your IDs replaced by '{REDACTED}'")
    out.append("Not changed: the read-only source dataset this demo started from (synthetic). A new session with the "
               "same ID will read it again.")
    return out


def propose_forget(app, actor: str) -> SkillResult:
    _ensure(app)
    tr = app._tracer()
    with tr.step("propose_forget") as st:
        v = forget_propose_check(app.repo.conn, actor)
        st.guard = {"decision": v.decision.value, "reasons": v.reasons}
        if not v.allowed:
            st.status = "BLOCK"
            return app._done(tr, Status.NO_MATCH if v.reasons == ["NOTHING_STORED"] else Status.BLOCK, reasons=v.reasons)
        sc = v.data["scope"]
        r = {"request_id": new_id("fg"), "owner": actor, "owner_hash": owner_hash(app, actor), "status": "PROPOSED",
             "scope_digest": sc["scope_digest"], "counts": dumps(sc["counts"]), "created_at": now(),
             "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=app.cfg.action.confirmation_ttl_seconds)).isoformat()}
        r["digest"] = forget_digest(r)
        with app.repo.tx() as c:  # forget_request is privacy-module owned, not in repository.TABLES
            c.execute(f"INSERT INTO forget_request ({','.join(r)}) VALUES ({','.join('?' * len(r))})", tuple(r.values()))
        st.effect_id = r["request_id"]
        st.out = {"counts": sc["counts"]}
    return app._done(tr, Status.OK, {"request_id": r["request_id"], "confirmation_digest": r["digest"],
                                     "counts": sc["counts"], "summary": _summary(sc["counts"]),
                                     "expires_at": r["expires_at"]})


def confirm_forget(app, actor: str, request_id: str, confirmation_digest: str, idempotency_key: str) -> SkillResult:
    _ensure(app)
    tr = app._tracer()
    oh = owner_hash(app, actor)
    with tr.step("confirm_forget") as st:
        with app.repo.tx() as c:  # guard re-check and every write under one BEGIN IMMEDIATE; rollback on any error
            v = forget_confirm_check(c, actor, request_id, confirmation_digest, idempotency_key, oh)
            st.guard = {"decision": v.decision.value, "reasons": v.reasons}
            app.repo.insert(c, "guard_decision", {
                "decision_id": new_id("gd"), "owner": oh, "session_id": None, "action_kind": "forget_my_data",
                "decision": v.decision.value, "reasons": dumps(v.reasons),
                "policy_version": app.cfg.action.policy_version, "created_at": now()})
            if not v.allowed:
                st.status = "BLOCK"
                blocked = v.reasons
            elif "IDEMPOTENT_REPLAY" in v.reasons:
                blocked, counts = None, json_counts(v.data["replay"]["counts"])
            else:
                blocked, counts = None, _execute(c, actor, v.data["scope"], oh)
                c.execute("UPDATE forget_request SET owner=NULL, status='DONE', idempotency_key=?, completed_at=?, "
                          "counts=? WHERE request_id=?", (idempotency_key, now(), dumps(counts), request_id))
        if blocked:
            return app._done(tr, Status.BLOCK, reasons=blocked)
        st.effect_id = request_id
        st.out = {"deleted_or_redacted": counts}
    return app._done(tr, Status.OK, {"request_id": request_id, "counts": counts, "replay": "IDEMPOTENT_REPLAY" in v.reasons,
                                     "note": "Your data stored by this app was deleted; audit records were anonymised."},
                     [r for r in v.reasons if r == "IDEMPOTENT_REPLAY"])


def json_counts(s: str) -> dict[str, int]:
    import json
    return json.loads(s)


def _execute(c, actor: str, sc: dict, oh: str) -> dict[str, int]:
    done: dict[str, int] = {}
    for t in FORGET_DOMAIN:
        w, a = sc["where"][t]
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
            done[t] = c.execute(f"DELETE FROM {t} WHERE {w}", a).rowcount
    sids = sc["sessions"]
    ph = ",".join("?" * len(sids)) or "''"
    done["guard_decision"] = c.execute(
        f"UPDATE guard_decision SET owner=CASE WHEN owner=? THEN ? ELSE owner END, "
        f"session_id=CASE WHEN session_id IN ({ph}) THEN NULL ELSE session_id END "
        f"WHERE owner=? OR session_id IN ({ph})", (actor, oh, *sids, actor, *sids)).rowcount
    n = 0
    for tok in sorted({actor, *sids}, key=len, reverse=True):  # longest first: session ids may contain the actor
        for col in TRACE_TEXT_COLS:
            n += c.execute(f"UPDATE trace_step SET {col}=replace({col}, ?, ?) WHERE instr({col}, ?) > 0",
                           (tok, REDACTED, tok)).rowcount
    done["trace_step_fields"] = n
    return done
