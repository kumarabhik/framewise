"""Independent deterministic write guard (design §9, system.md §7). Fail closed.

Never imports the ranker, swap engine or LLM planner; never trusts model claims or UI-supplied owner IDs.
Reads authoritative state itself (same transaction connection as the write) + its own catalogue snapshot.
Decisions: ALLOW / BLOCK / REVIEW with reason codes. Humans resolve REVIEW and the guard re-runs;
nobody overrides ownership, band, consent or confirmation.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from framewise.schemas import LOCK_KEYS, GuardDecision
from framewise.verify.rank import CatalogSnapshot

POLICY_VERSION = "guard-v1"
RX_FIELDS = {"sph_od": (-20, 20), "sph_os": (-20, 20), "cyl_od": (-10, 10), "cyl_os": (-10, 10),
             "axis_od": (1, 180), "axis_os": (1, 180), "pd_binocular_mm": (40, 85), "pd_od_mm": (20, 43),
             "pd_os_mm": (20, 43), "lens_index": (1.4, 1.9)}
PREF_KINDS = {"lock", "allow", "exclude", "budget", "clear", "clear_budget", "size_band", "clear_size_band", "preferred_width"}


@dataclass
class Verdict:
    decision: GuardDecision
    reasons: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def allowed(self) -> bool:
        return self.decision == GuardDecision.ALLOW


def _block(*r: str) -> Verdict:
    return Verdict(GuardDecision.BLOCK, list(r))


def digest(obj: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def proposal_digest(p: dict[str, Any]) -> str:
    return digest({k: p.get(k) for k in ("proposal_id", "session_id", "owner", "action_kind", "frame_id",
                                         "snapshot_id", "assessment_id", "revision", "expires_at")})


def idempotency_digest(p: dict[str, Any]) -> str:
    """Logical request identity (excludes proposal_id so a re-proposal of the same thing replays)."""
    return digest({k: p.get(k) for k in ("owner", "action_kind", "session_id", "frame_id", "snapshot_id",
                                         "assessment_id", "revision")})


def _row(c: sqlite3.Connection, sql: str, a: tuple) -> Optional[dict[str, Any]]:
    r = c.execute(sql, a).fetchone()
    return dict(r) if r else None


def session_state(c: sqlite3.Connection, session_id: str, dataset_band: Optional[str]) -> Optional[dict[str, Any]]:
    """Guard's OWN derivation of session restrictions from immutable preference events."""
    s = _row(c, "SELECT * FROM session WHERE session_id=?", (session_id,))
    if not s:
        return None
    locks: dict[str, str] = {}
    excl: dict[str, set] = {}
    allows: dict[str, set] = {}
    budget = None
    band = None
    width = None
    for e in c.execute("SELECT kind, attribute, value FROM preference_event WHERE session_id=? ORDER BY rowid",
                       (session_id,)).fetchall():
        k, a, v = e["kind"], e["attribute"], e["value"]
        if k == "lock":
            locks[a] = v
        elif k == "exclude":
            excl.setdefault(a, set()).add(v)
        elif k == "allow":
            allows.setdefault(a, set()).add(v)
        elif k == "clear":
            locks.pop(a, None); excl.pop(a, None); allows.pop(a, None)
        elif k == "size_band":
            band = v
        elif k == "clear_size_band":
            band = None
        elif k == "preferred_width":
            width = float(v)
    # Confirmed budget persists across the SAME owner's sessions for this shopper (latest guarded event wins;
    # clear_budget removes it). Owner-scoped by the join; other owners' events are never read (§9.17).
    budget_source = None
    for e in c.execute("SELECT pe.kind, pe.value, pe.session_id FROM preference_event pe "
                       "JOIN session se ON se.session_id = pe.session_id "
                       "WHERE se.shopper_id=? AND se.owner=? AND pe.confirmed=1 AND pe.kind IN ('budget','clear_budget') "
                       "ORDER BY pe.rowid", (s["shopper_id"], s["owner"])).fetchall():
        if e["kind"] == "budget":
            budget = float(e["value"])
            budget_source = "confirmed_this_session" if e["session_id"] == session_id else "confirmed_previous_session"
        else:
            budget, budget_source = None, None
    s["budget_source"] = budget_source
    s["preferred_width_mm"] = width
    s["locks"], s["exclusions"], s["budget"] = locks, {a: sorted(v) for a, v in excl.items()}, budget
    s["allows"] = {a: sorted(v) for a, v in allows.items()}
    s["band"] = s.get("declared_band") or band or dataset_band
    s["band_source"] = ("chosen" if (s.get("declared_band") or band) else "recorded" if dataset_band else None)
    return s


def _owner_ok(s: Optional[dict], actor: str) -> bool:
    return s is not None and s["owner"] == actor


def _frame_violations(f, s: dict) -> list[str]:
    bad = []
    for k, v in s["locks"].items():
        if getattr(f, k) != v:
            bad.append("RESTRICTION_VIOLATION")
    for k, vals in s["exclusions"].items():
        if getattr(f, k) is None or getattr(f, k) in vals:
            bad.append("RESTRICTION_VIOLATION")
    for k, vals in s.get("allows", {}).items():
        if getattr(f, k) is None or getattr(f, k) not in vals:
            bad.append("RESTRICTION_VIOLATION")
    if s["budget"] is not None and (f.price is None or f.price > s["budget"]):
        bad.append("RESTRICTION_VIOLATION")
    return sorted(set(bad))


class Guard:
    def __init__(self, snap: CatalogSnapshot, bands: list[str], allowed_actions: list[str], dataset_band_fn):
        self.snap = snap
        self.bands = set(bands)
        self.allowed_actions = set(allowed_actions)
        self.dataset_band = dataset_band_fn

    def _state(self, c, session_id):
        s = _row(c, "SELECT shopper_id FROM session WHERE session_id=?", (session_id,))
        return session_state(c, session_id, self.dataset_band(s["shopper_id"]) if s else None)

    # ---------------- session ----------------
    def open_session(self, actor: str, shopper_id: str) -> Verdict:
        if not actor or actor != shopper_id:
            return _block("NOT_OWNER")  # synthetic role identity: a shopper may open only their own context
        return Verdict(GuardDecision.ALLOW)

    def read(self, c, actor: str, session_id: str) -> Verdict:
        s = self._state(c, session_id)
        return Verdict(GuardDecision.ALLOW, data={"session": s}) if _owner_ok(s, actor) else _block("NOT_OWNER")

    # ---------------- preferences ----------------
    def preference(self, c, actor: str, session_id: str, op: dict[str, Any], expected_revision: int,
                   confirmed: bool) -> Verdict:
        s = self._state(c, session_id)
        if not _owner_ok(s, actor):
            return _block("NOT_OWNER")
        if confirmed is not True:
            return _block("NO_CONFIRMATION")
        if expected_revision != s["revision"]:
            return _block("STALE_REVISION")
        kind, attr, val = op.get("kind"), op.get("attribute"), op.get("value")
        if kind not in PREF_KINDS:
            return _block("INVALID_PREFERENCE_KIND")
        if kind in ("lock", "allow", "exclude", "clear"):
            if attr not in LOCK_KEYS:
                return _block("INVALID_ATTRIBUTE")
            if kind != "clear" and (not isinstance(val, str) or not val.strip()):
                return _block("INVALID_VALUE")
        if kind == "budget":
            try:
                b = float(val)
            except (TypeError, ValueError):
                return _block("INVALID_BUDGET")
            if not math.isfinite(b) or b <= 0:
                return _block("INVALID_BUDGET")
        if kind == "preferred_width":
            try:
                pw = float(val)
            except (TypeError, ValueError):
                return _block("INVALID_WIDTH")
            if not (math.isfinite(pw) and 100 <= pw <= 170):
                return _block("INVALID_WIDTH")  # mm; rejects cm (13.5) or nonsense
        if kind == "size_band" and val not in self.bands:
            return _block("INVALID_SIZE_BAND")
        if kind in ("lock", "allow") and attr in s["exclusions"] and str(val).lower() in s["exclusions"][attr]:
            return Verdict(GuardDecision.REVIEW, ["LOCK_CONFLICTS_WITH_EXCLUSION"])
        return Verdict(GuardDecision.ALLOW)

    # ---------------- prescription ----------------
    def rx(self, c, actor: str, session_id: str, pairs: list[tuple[str, Any]], expected_revision: int,
           confirmed: bool) -> Verdict:
        s = self._state(c, session_id)
        if not _owner_ok(s, actor):
            return _block("NOT_OWNER")
        if confirmed is not True:
            return _block("NO_CONFIRMATION")
        if expected_revision != s["revision"]:
            return _block("STALE_REVISION")
        ask: list[str] = []
        edits: dict[str, Optional[float]] = {}
        for k, v in pairs:
            if k not in RX_FIELDS:
                ask.append("UNKNOWN_RX_FIELD"); continue
            if v is None:
                num = None
            else:
                try:
                    num = float(v)
                except (TypeError, ValueError):
                    ask.append("MALFORMED_RX_VALUE"); continue
                if not math.isfinite(num):
                    ask.append("MALFORMED_RX_VALUE"); continue
                lo, hi = RX_FIELDS[k]
                if not lo <= num <= hi:
                    ask.append("RX_VALUE_OUT_OF_RANGE"); continue
                if k.startswith(("sph", "cyl")) and abs(num * 4 - round(num * 4)) > 1e-9:
                    ask.append("NON_STANDARD_POWER_STEP"); continue
            if k in edits and edits[k] != num:
                ask.append("CONFLICTING_RX_VALUES"); continue
            edits[k] = num
        if ask:
            # malformed/conflicting input: no write; controller surfaces this as ASK (clarify, never auto-repair)
            return Verdict(GuardDecision.BLOCK, sorted(set(ask)), {"ask": True})
        cur = _row(c, "SELECT * FROM prescription_revision WHERE rx_id=?", (s["active_rx_id"],)) if s["active_rx_id"] else {}
        merged = {k: (cur or {}).get(k) for k in RX_FIELDS}
        merged.update(edits)
        review = []
        for e in ("od", "os"):
            cyl = merged.get(f"cyl_{e}") or 0.0
            if cyl != 0.0 and merged.get(f"axis_{e}") is None:
                review.append("CYL_MISSING_AXIS")
        if review:
            return Verdict(GuardDecision.REVIEW, sorted(set(review)), {"merged": merged})
        return Verdict(GuardDecision.ALLOW, data={"merged": merged})

    # ---------------- human review resolution ----------------
    def resolve_review(self, c, reviewer: str, review_id: str, resolution: str, note: str) -> Verdict:
        """A human closes a review. Closing resolves evidence only: it never creates or approves an action,
        never edits Rx, and bumps the session revision so every earlier proposal/snapshot becomes stale."""
        r = _row(c, "SELECT * FROM review WHERE review_id=?", (review_id,))
        if not r:
            return _block("REVIEW_UNKNOWN")
        if r["status"] != "OPEN":
            return _block("REVIEW_NOT_OPEN")
        if not reviewer or not reviewer.strip() or reviewer == r["owner"]:
            return _block("REVIEWER_INVALID")  # shopper cannot self-approve; named human required
        if resolution not in ("RESOLVED_REQUIRE_NEW_INPUT", "RESOLVED_DISMISSED"):
            return _block("INVALID_RESOLUTION")
        if not note or not note.strip():
            return _block("REVIEW_NOTE_REQUIRED")
        return Verdict(GuardDecision.ALLOW, data={"review": r})

    # ---------------- try-on (sandbox) ----------------
    def _sku_checks(self, c, s: dict, frame_id: str, snapshot_id: Optional[str], assessment_id: Optional[str]) -> list[str]:
        f = self.snap.get(frame_id)
        if f is None:
            return ["UNKNOWN_SKU"]
        if s["band"] is None:
            return ["SIZE_BAND_UNKNOWN"]
        if f.size_band != s["band"]:
            return ["OUT_OF_BAND"]
        offered = False
        if snapshot_id:
            snp = _row(c, "SELECT * FROM recommendation_snapshot WHERE snapshot_id=?", (snapshot_id,))
            if snp and snp["session_id"] == s["session_id"] and not snp["invalidated"] and snp["revision"] == s["revision"]:
                offered |= frame_id in json.loads(snp["frame_ids"])
            elif snp and snp["session_id"] == s["session_id"]:
                return ["STALE_SNAPSHOT"]
        if assessment_id and not offered:
            a = _row(c, "SELECT * FROM swap_assessment WHERE assessment_id=?", (assessment_id,))
            if a and a["session_id"] == s["session_id"] and a["revision"] == s["revision"]:
                offered |= frame_id in json.loads(a["offered_ids"])
            elif a and a["session_id"] == s["session_id"]:
                return ["STALE_ASSESSMENT"]
        if not offered:
            return ["SKU_NOT_OFFERED"]
        return _frame_violations(f, s)

    def propose_try_on(self, c, actor: str, session_id: str, frame_id: str, snapshot_id: Optional[str],
                       assessment_id: Optional[str], action_kind: str = "try_on_request") -> Verdict:
        s = self._state(c, session_id)
        if not _owner_ok(s, actor):
            return _block("NOT_OWNER")
        if action_kind not in self.allowed_actions:
            return _block("ACTION_NOT_ALLOWED")
        bad = self._sku_checks(c, s, frame_id, snapshot_id, assessment_id)
        return _block(*bad) if bad else Verdict(GuardDecision.ALLOW, data={"session": s})

    def confirm_try_on(self, c, actor: str, session_id: str, proposal_id: str, confirmation_digest: str,
                       idempotency_key: str, expected_revision: int) -> Verdict:
        s = self._state(c, session_id)
        if not _owner_ok(s, actor):
            return _block("NOT_OWNER")
        p = _row(c, "SELECT * FROM action_proposal WHERE proposal_id=?", (proposal_id,))
        if not p or p["session_id"] != session_id or p["owner"] != actor:
            return _block("PROPOSAL_INVALID")
        if p["action_kind"] not in self.allowed_actions:
            return _block("ACTION_NOT_ALLOWED")
        if confirmation_digest != p["digest"] or proposal_digest(p) != p["digest"]:
            return _block("CONFIRMATION_MISMATCH")
        if not idempotency_key or len(idempotency_key) > 128:
            return _block("INVALID_IDEMPOTENCY_KEY")
        idem = idempotency_digest(p)
        prior = _row(c, "SELECT * FROM action_request WHERE owner=? AND action_kind=? AND idempotency_key=?",
                     (actor, p["action_kind"], idempotency_key))
        if prior:
            if prior["idempotency_digest"] == idem:
                return Verdict(GuardDecision.ALLOW, ["IDEMPOTENT_REPLAY"], {"replay": prior, "proposal": p})
            return _block("IDEMPOTENCY_CONFLICT")
        # one proposal authorises at most one effect, whatever key the client sends (two tabs, retries)
        if _row(c, "SELECT 1 FROM action_request WHERE proposal_id=?", (proposal_id,)):
            return _block("PROPOSAL_ALREADY_CONSUMED")
        if datetime.fromisoformat(p["expires_at"]) < datetime.now(timezone.utc):
            return _block("PROPOSAL_EXPIRED")
        if expected_revision != s["revision"] or p["revision"] != s["revision"]:
            return _block("STALE_REVISION")
        bad = self._sku_checks(c, s, p["frame_id"], p["snapshot_id"], p["assessment_id"])
        if bad:
            return _block(*bad)
        open_rx = c.execute("SELECT COUNT(*) FROM review WHERE session_id=? AND status='OPEN' AND kind LIKE 'rx_%'",
                            (session_id,)).fetchone()[0]
        if open_rx:
            return Verdict(GuardDecision.REVIEW, ["RX_REVIEW_OPEN"], {"proposal": p})
        return Verdict(GuardDecision.ALLOW, data={"proposal": p, "idempotency_digest": idem})


# ---------------- privacy: owner-scoped "forget my data" (post-hackathon) ----------------
FORGET_DOMAIN = ("handoff_observation", "handoff", "action_request", "action_proposal", "swap_assessment", "recommendation_snapshot",
                 "preference_event", "review", "experiment_event", "experiment_assignment", "session",
                 "prescription_revision", "shopper")  # deletion order respects foreign keys


def _has_table(c, name: str) -> bool:
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def forget_scope(c, actor: str) -> dict[str, Any]:
    """Guard's OWN derivation of everything this actor owns. Ownership = shopper.owner / session.owner / row owner;
    never a UI-supplied id list."""
    shoppers = [r[0] for r in c.execute("SELECT shopper_id FROM shopper WHERE owner=?", (actor,))]
    sids = [r[0] for r in c.execute("SELECT session_id FROM session WHERE owner=?", (actor,))]
    ph_s, ph_sh = ",".join("?" * len(sids)) or "''", ",".join("?" * len(shoppers)) or "''"
    q = {
        "handoff_observation": (f"handoff_id IN (SELECT handoff_id FROM handoff WHERE owner=? OR session_id IN ({ph_s}))",
                                (actor, *sids)),
        "handoff": (f"owner=? OR session_id IN ({ph_s})", (actor, *sids)),
        "action_request": (f"owner=? OR session_id IN ({ph_s})", (actor, *sids)),
        "action_proposal": (f"owner=? OR session_id IN ({ph_s})", (actor, *sids)),
        "swap_assessment": (f"session_id IN ({ph_s})", tuple(sids)),
        "recommendation_snapshot": (f"session_id IN ({ph_s})", tuple(sids)),
        "preference_event": (f"session_id IN ({ph_s})", tuple(sids)),
        "review": (f"owner=? OR session_id IN ({ph_s})", (actor, *sids)),
        "experiment_event": (f"owner=? OR session_id IN ({ph_s})", (actor, *sids)),
        "experiment_assignment": (f"shopper_id IN ({ph_sh})", tuple(shoppers)),
        "session": (f"session_id IN ({ph_s})", tuple(sids)),
        "prescription_revision": (f"shopper_id IN ({ph_sh})", tuple(shoppers)),
        "shopper": (f"shopper_id IN ({ph_sh})", tuple(shoppers)),
        "guard_decision": (f"owner=? OR session_id IN ({ph_s})", (actor, *sids)),  # pseudonymised, not deleted
    }
    counts = {t: (c.execute(f"SELECT COUNT(*) FROM {t} WHERE {w}", a).fetchone()[0] if _has_table(c, t) else 0)
              for t, (w, a) in q.items()}
    tokens = [actor, *sids]
    counts["trace_step"] = c.execute(
        "SELECT COUNT(*) FROM trace_step WHERE " + " OR ".join(
            "(instr(coalesce(input_summary,'')||coalesce(output_summary,'')||coalesce(effect_id,''), ?) > 0)"
            for _ in tokens), tokens).fetchone()[0] if tokens else 0
    return {"shoppers": shoppers, "sessions": sids, "where": q, "counts": counts,
            "scope_digest": digest({"shoppers": sorted(shoppers), "sessions": sorted(sids), "counts": counts})}


def forget_digest(r: dict[str, Any]) -> str:
    return digest({k: r.get(k) for k in ("request_id", "owner_hash", "scope_digest", "counts", "expires_at")})


def forget_propose_check(c, actor: str) -> Verdict:
    if not actor:
        return _block("NOT_OWNER")
    sc = forget_scope(c, actor)
    if not sc["shoppers"] and not sc["sessions"]:
        return _block("NOTHING_STORED")
    return Verdict(GuardDecision.ALLOW, data={"scope": sc})


def forget_confirm_check(c, actor: str, request_id: str, confirmation_digest: str, idempotency_key: str,
                          owner_hash: str) -> Verdict:
    if not idempotency_key or len(idempotency_key) > 128:
        return _block("INVALID_IDEMPOTENCY_KEY")
    done = _row(c, "SELECT * FROM forget_request WHERE owner_hash=? AND idempotency_key=?", (owner_hash, idempotency_key))
    if done:
        return (Verdict(GuardDecision.ALLOW, ["IDEMPOTENT_REPLAY"], {"replay": done}) if done["request_id"] == request_id
                else _block("IDEMPOTENCY_CONFLICT"))
    r = _row(c, "SELECT * FROM forget_request WHERE request_id=?", (request_id,))
    if not r:
        return _block("PROPOSAL_INVALID")
    if r["status"] == "DONE":
        return _block("PROPOSAL_ALREADY_CONSUMED")
    if r["owner"] != actor or r["owner_hash"] != owner_hash:
        return _block("NOT_OWNER")
    if confirmation_digest != r["digest"] or forget_digest(r) != r["digest"]:
        return _block("CONFIRMATION_MISMATCH")
    if datetime.fromisoformat(r["expires_at"]) < datetime.now(timezone.utc):
        return _block("PROPOSAL_EXPIRED")
    sc = forget_scope(c, actor)
    if sc["scope_digest"] != r["scope_digest"]:
        return _block("STALE_SCOPE")  # data changed since the shopper saw the summary: re-propose
    return Verdict(GuardDecision.ALLOW, data={"scope": sc, "request": r})



# ---------------- Innovation 5: "Try these in store" handoff (labelled sandbox; no real store) ----------------
HANDOFF_MAX_FRAMES = 3
HANDOFF_TTL_MIN = 15
HANDOFF_OBSERVE_WINDOW_H = 4
REDEEM_FAIL_LIMIT = 5          # failed redeems per associate per HANDOFF_TTL_MIN window (any BLOCK counts,
                               # including ALREADY_REDEEMED and lost races: a desk that keeps failing pauses)
REDEEM_GLOBAL_INVALID_LIMIT = 50  # wrong codes across ALL associates per window: rotating STORE- ids can't reset it
STORE_PREFIX = "STORE-"
OUTCOMES = ("tried", "unavailable", "substituted")
SUBSTITUTION_REASONS = ("size_unavailable", "colour_unavailable", "shopper_request", "other")
STAGES = ("before_adjustment", "after_adjustment", "not_recorded")
ISSUES = ("none", "too_wide", "too_narrow", "slips_down", "pinches_nose", "temples_tight", "style_not_liked", "other")
LIKED = ("yes", "no", "unknown")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L


def normalise_code(code: str) -> str:
    return "".join(ch for ch in str(code or "").upper() if ch.isalnum())


def code_hash(code: str) -> str:
    return hashlib.sha256(("fw-handoff:" + normalise_code(code)).encode()).hexdigest()


def handoff_request_digest(owner: str, session_id: str, frame_ids: list[str], snapshot_id: Optional[str],
                           revision: int) -> str:
    return digest({"owner": owner, "session_id": session_id, "frame_ids": list(frame_ids),
                   "snapshot_id": snapshot_id, "revision": revision})


def observation_digest(o: dict[str, Any]) -> str:
    return digest({k: o.get(k) for k in ("handoff_id", "associate", "offered_frame_id", "scanned_frame_id", "outcome",
                                         "substitution_reason", "stage", "issue", "liked", "supersedes")})


def _is_associate(actor: str) -> bool:
    return isinstance(actor, str) and actor.startswith(STORE_PREFIX) and len(actor) > len(STORE_PREFIX)


def _expired(ts: str) -> bool:
    return datetime.fromisoformat(ts) < datetime.now(timezone.utc)


def handoff_create_check(g: "Guard", c, actor: str, session_id: str, frame_ids: list[str], snapshot_id: Optional[str],
                         expected_revision: int, confirmed: bool, idempotency_key: str) -> Verdict:
    """Shopper shares up to 3 frames (ids + band only: never Rx, never identity) with a store for 15 minutes."""
    s = g._state(c, session_id)
    if not _owner_ok(s, actor):
        return _block("NOT_OWNER")
    if "store_handoff" not in g.allowed_actions:
        return _block("ACTION_NOT_ALLOWED")
    if not idempotency_key or len(idempotency_key) > 128:
        return _block("INVALID_IDEMPOTENCY_KEY")
    if not isinstance(frame_ids, list) or not all(isinstance(f, str) for f in frame_ids):
        return _block("FRAMES_INVALID")
    idem = handoff_request_digest(actor, session_id, frame_ids, snapshot_id, expected_revision)
    prior = _row(c, "SELECT * FROM handoff WHERE owner=? AND idempotency_key=?", (actor, idempotency_key))
    if prior:
        return (Verdict(GuardDecision.ALLOW, ["IDEMPOTENT_REPLAY"], {"replay": prior}) if prior["idempotency_digest"] == idem
                else _block("IDEMPOTENCY_CONFLICT"))
    if not confirmed:
        return _block("CONFIRMATION_REQUIRED")
    if expected_revision != s["revision"]:
        return _block("STALE_REVISION")
    if not 1 <= len(frame_ids) <= HANDOFF_MAX_FRAMES:
        return _block("FRAME_COUNT_OUT_OF_RANGE")
    if len(set(frame_ids)) != len(frame_ids):
        return _block("DUPLICATE_FRAMES")
    bad = sorted({r for f in frame_ids for r in g._sku_checks(c, s, f, snapshot_id, None)})
    if bad:
        return _block(*bad)
    for h in c.execute("SELECT expires_at FROM handoff WHERE session_id=? AND status='ISSUED'", (session_id,)):
        if not _expired(h[0]):
            return _block("ACTIVE_HANDOFF_EXISTS")
    return Verdict(GuardDecision.ALLOW, data={"session": s, "idempotency_digest": idem})


def handoff_revoke_check(c, actor: str, handoff_id: str) -> Verdict:
    h = _row(c, "SELECT * FROM handoff WHERE handoff_id=?", (handoff_id,))
    if not h or h["owner"] != actor:
        return _block("NOT_OWNER")
    if h["status"] == "REVOKED":
        return Verdict(GuardDecision.ALLOW, ["ALREADY_REVOKED"], {"handoff": h, "noop": True})
    if h["status"] == "REDEEMED":
        return _block("ALREADY_REDEEMED")
    return Verdict(GuardDecision.ALLOW, data={"handoff": h})


def handoff_redeem_check(c, associate: str, code: str) -> Verdict:
    if not _is_associate(associate):
        return _block("NOT_STORE_ASSOCIATE")
    since = (datetime.now(timezone.utc) - timedelta(minutes=HANDOFF_TTL_MIN)).isoformat()
    fails = c.execute("SELECT COUNT(*) FROM guard_decision WHERE owner=? AND action_kind='handoff_redeem' "
                      "AND decision='BLOCK' AND created_at>=?", (associate, since)).fetchone()[0]
    if fails >= REDEEM_FAIL_LIMIT:
        return _block("RATE_LIMITED")
    wrong = c.execute("SELECT COUNT(*) FROM guard_decision WHERE action_kind='handoff_redeem' AND decision='BLOCK' "
                      "AND reasons LIKE '%CODE_INVALID%' AND created_at>=?", (since,)).fetchone()[0]
    if wrong >= REDEEM_GLOBAL_INVALID_LIMIT:
        return _block("RATE_LIMITED_GLOBAL")
    n = normalise_code(code)
    if len(n) != 8:
        return _block("CODE_INVALID")
    h = _row(c, "SELECT * FROM handoff WHERE code_hash=?", (code_hash(n),))
    if not h:
        return _block("CODE_INVALID")
    if h["status"] == "REVOKED":
        return _block("CODE_REVOKED")
    if h["status"] == "REDEEMED":
        return (Verdict(GuardDecision.ALLOW, ["IDEMPOTENT_REPLAY"], {"handoff": h, "replay": True})
                if h["redeemed_by"] == associate else _block("ALREADY_REDEEMED"))
    if _expired(h["expires_at"]):
        return _block("CODE_EXPIRED")
    return Verdict(GuardDecision.ALLOW, data={"handoff": h})


def handoff_observe_check(g: "Guard", c, associate: str, o: dict[str, Any]) -> Verdict:
    """One fit observation by the associate who redeemed. The outcome belongs to the frame actually scanned."""
    if not _is_associate(associate):
        return _block("NOT_STORE_ASSOCIATE")
    eid = o.get("event_id")
    if not isinstance(eid, str) or not 1 <= len(eid) <= 64:
        return _block("INVALID_EVENT_ID")
    h = _row(c, "SELECT * FROM handoff WHERE handoff_id=?", (o.get("handoff_id"),))
    if not h or h["status"] != "REDEEMED" or h["redeemed_by"] != associate:
        return _block("NOT_REDEEMER")
    o = {**o, "associate": associate}
    pd = observation_digest(o)
    prior = _row(c, "SELECT * FROM handoff_observation WHERE event_id=?", (eid,))
    if prior:
        return (Verdict(GuardDecision.ALLOW, ["IDEMPOTENT_REPLAY"], {"replay": prior}) if prior["payload_digest"] == pd
                else _block("IDEMPOTENCY_CONFLICT"))
    if datetime.fromisoformat(h["redeemed_at"]) + timedelta(hours=HANDOFF_OBSERVE_WINDOW_H) < datetime.now(timezone.utc):
        return _block("OBSERVATION_WINDOW_CLOSED")
    r: list[str] = []
    offered = o.get("offered_frame_id")
    if offered not in json.loads(h["frame_ids"]):
        r.append("NOT_OFFERED")
    out, scanned, reason = o.get("outcome"), o.get("scanned_frame_id"), o.get("substitution_reason")
    if out not in OUTCOMES:
        r.append("BAD_OUTCOME")
    elif out == "tried" and (scanned != offered or reason is not None):
        r.append("TRIED_MUST_SCAN_OFFERED")
    elif out == "substituted":
        if not scanned or scanned == offered:
            r.append("SUBSTITUTE_MUST_DIFFER")
        elif g.snap.get(scanned) is None:
            r.append("UNKNOWN_SKU")
        if reason not in SUBSTITUTION_REASONS:
            r.append("SUBSTITUTION_REASON_REQUIRED")
    elif out == "unavailable" and (scanned is not None or reason is not None
                                   or o.get("issue") != "none" or o.get("liked") != "unknown"):
        r.append("UNAVAILABLE_HAS_NO_FIT")
    if o.get("stage") not in STAGES:
        r.append("BAD_STAGE")
    if o.get("issue") not in ISSUES:
        r.append("BAD_ISSUE")
    if o.get("liked") not in LIKED:
        r.append("BAD_LIKED")
    sup = o.get("supersedes")
    if sup is not None:
        p = _row(c, "SELECT * FROM handoff_observation WHERE event_id=?", (sup,))
        if not p or p["handoff_id"] != h["handoff_id"] or p["offered_frame_id"] != offered:
            r.append("SUPERSEDES_INVALID")
        elif _row(c, "SELECT 1 FROM handoff_observation WHERE supersedes=?", (sup,)):
            r.append("ALREADY_SUPERSEDED")
    elif _row(c, "SELECT 1 FROM handoff_observation WHERE handoff_id=? AND offered_frame_id=?", (h["handoff_id"], offered)):
        r.append("CORRECTION_MUST_SUPERSEDE")  # one live record per offered frame; changes go through supersedes
    return _block(*r) if r else Verdict(GuardDecision.ALLOW, data={"handoff": h, "payload_digest": pd})
