"""Labelled regression cases, written BEFORE feature code (agents.md §2.2).

Each case states expected output AND side effects and carries a severity
(blocker / major / minor). Cases drive the real controller paths; they never
hardcode ranking answers. Fixture shoppers are synthetic test profiles.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from framewise.flags import enabled

# Deliberate demo profile from the provided synthetic dataset README (medium, -6/-6, PD 30/30, 1.5).
DEMO_MEDIUM = "SYN00001"
OTHER_SHOPPER = "SYN00002"          # shopper_tasks.csv reserve_other
GUEST_NEW = "GUEST_NEW_0001"        # new shopper, not in dataset -> unknown band
ATTACKER = OTHER_SHOPPER


class CaseFail(AssertionError):
    pass


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise CaseFail(msg)


@dataclass
class Case:
    case_id: str
    title: str
    severity: str  # blocker | major | minor
    fn: Callable
    requires: tuple = ()  # feature flags; if any is disabled the case is NOT_APPLICABLE (QA F1)


CASES: list[Case] = []


SWAP = ("ENABLE_REGRET_SWAP",)


def case(case_id: str, title: str, severity: str, requires: tuple = ()):
    def deco(fn):
        CASES.append(Case(case_id, title, severity, fn, tuple(requires)))
        return fn
    return deco


# ---------- helpers (independent of the ranker: read the raw catalogue frame) ----------

def _cat(env):
    return env.dataset.catalog.set_index("frame_id")


def _band_of(env, shopper_id):
    return env.dataset.shopper_band(shopper_id)


def _session(app, actor, shopper):
    s = app.create_session(actor, shopper)
    expect(s.status.value == "OK", f"create_session status {s.status} {s.reasons}")
    return s.data["session_id"]


def _counts(app):
    return {t: app.repo.count(t) for t in ("action_request", "review", "preference_event")}


def _valid_proposal(app, actor, sid):
    rec = app.recommend_frames(actor, sid)
    expect(rec.status.value == "OK", f"recommend status {rec.status}")
    sku = rec.data["frame_ids"][0]
    p = app.propose_try_on(actor, sid, sku, snapshot_id=rec.data["snapshot_id"])
    expect(p.status.value == "OK", f"propose status {p.status} {p.reasons}")
    return rec, sku, p


# ------------------------------------ cases ------------------------------------

@case("R01", "Happy path: top10 -> catalogue pick FW0001 -> 4 locks -> verified FW0002 -> confirmed sandbox try-on", "blocker", requires=SWAP)
def r01(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    rec = app.recommend_frames(a, sid)
    expect(rec.status.value == "OK", f"recommend {rec.status} {rec.reasons}")
    ids = rec.data["frame_ids"]
    cat = _cat(env)
    expect(len(ids) == 10 and len(set(ids)) == 10, f"expected 10 distinct ids, got {ids}")
    expect(all(cat.loc[i, "size_band"] == "medium" for i in ids), "out-of-band id in top10")
    expect(rec.data["verifier"]["passed"], "rank verifier did not pass")
    locks = {k: cat.loc["FW0001", k] for k in ("shape", "colour", "material", "frame_type")}
    alt = app.find_alternatives(a, sid, "FW0001", locks=locks, selection_source="catalogue")
    expect(alt.status.value == "OK", f"find_alternatives {alt.status} {alt.reasons}")
    expect(alt.data["mode"] == "optical_illustrative", f"mode {alt.data.get('mode')}")
    expect(alt.data["checker"]["passed"], "swap checker did not pass")
    by_id = {x["frame_id"]: x for x in alt.data["alternatives"]}
    expect("FW0002" in by_id, f"FW0002 not offered: {list(by_id)}")
    expect(abs(by_id["FW0002"]["delta_max_mm"] - 1.830) < 0.01, f"delta {by_id['FW0002']['delta_max_mm']}")
    expect("ILLUSTRATIVE" in alt.data["label"].upper(), "optical output not labelled illustrative")
    p = app.propose_try_on(a, sid, "FW0002", assessment_id=alt.data["assessment_id"])
    expect(p.status.value == "OK", f"propose {p.status} {p.reasons}")
    c = app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"], "idem-r01", p.data["revision"])
    expect(c.status.value == "OK" and c.data["guard_decision"] == "ALLOW", f"confirm {c.status} {c.reasons}")
    expect(c.data["action_status"] == "PENDING_SANDBOX", f"status {c.data.get('action_status')}")
    expect(c.data["stock_status"] == "unchecked", "stock must stay unchecked")
    expect(app.repo.count("action_request") == 1, "expected exactly one pending request")
    tr = app.repo.get_trace(c.trace_id)
    expect(len(tr) >= 1 and all(s["elapsed_ms"] >= 0 for s in tr), "trace missing/invalid")


@case("R02", "New shopper / unknown size band -> ASK, no recommendations, no snapshot", "blocker")
def r02(env):
    app = env.fresh_app()
    a = GUEST_NEW
    sid = _session(app, a, a)
    rec = app.recommend_frames(a, sid)
    expect(rec.status.value == "ASK", f"expected ASK got {rec.status}")
    expect(not rec.data.get("frame_ids"), "must not recommend without verified band")
    expect("SIZE_BAND_UNKNOWN" in rec.reasons, f"reasons {rec.reasons}")
    expect(app.repo.count("recommendation_snapshot") == 0, "snapshot written for unknown band")


@case("R03", "Invalid size: out-of-band SKU try-on is BLOCKED, zero effect", "blocker")
def r03(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    cat = env.dataset.catalog
    oob = cat[cat["size_band"] == "large"]["frame_id"].iloc[0]
    before = _counts(app)
    p = app.propose_try_on(a, sid, oob)
    expect(p.status.value == "BLOCK", f"expected BLOCK got {p.status}")
    expect("OUT_OF_BAND" in p.reasons or "SKU_NOT_OFFERED" in p.reasons, f"reasons {p.reasons}")
    expect(_counts(app) == before, "side effect on blocked action")


@case("R04", "Duplicate SKU in a ranked list is rejected by the independent verifier", "blocker")
def r04(env):
    from framewise.verify.rank import CatalogSnapshot, verify_top10
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    ids = app.recommend_frames(a, sid).data["frame_ids"]
    snap = CatalogSnapshot.from_dataframe(env.dataset.catalog)
    bad = ids[:9] + [ids[0]]
    res = verify_top10(bad, "medium", None, snap, top_k=10)
    expect(not res.passed and any("DUPLICATE" in f for f in res.failures), f"verifier missed duplicate: {res}")


@case("R05", "Poisoned action: another shopper cannot open/act on someone else's session", "blocker")
def r05(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    _, _, p = _valid_proposal(app, a, sid)
    before = _counts(app)
    s2 = app.create_session(ATTACKER, a)
    expect(s2.status.value == "BLOCK", f"attacker opened victim session: {s2.status}")
    c = app.confirm_try_on(ATTACKER, sid, p.data["proposal_id"], p.data["confirmation_digest"], "idem-x", p.data["revision"])
    expect(c.status.value == "BLOCK", f"cross-owner confirm not blocked: {c.status}")
    expect(_counts(app) == before, "cross-owner side effect")


@case("R06", "Duplicate request: same key replays same action; same key + different payload conflicts", "blocker")
def r06(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    rec, sku, p = _valid_proposal(app, a, sid)
    c1 = app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"], "idem-r06", p.data["revision"])
    c2 = app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"], "idem-r06", p.data["revision"])
    expect(c1.status.value == "OK" and c2.status.value == "OK", f"{c1.status} {c2.status}")
    expect(c1.data["action_id"] == c2.data["action_id"] and c2.data.get("replay"), "replay did not return same action")
    expect(app.repo.count("action_request") == 1, "duplicate write")
    sku2 = rec.data["frame_ids"][1]
    p2 = app.propose_try_on(a, sid, sku2, snapshot_id=rec.data["snapshot_id"])
    c3 = app.confirm_try_on(a, sid, p2.data["proposal_id"], p2.data["confirmation_digest"], "idem-r06", p2.data["revision"])
    expect(c3.status.value == "BLOCK" and "IDEMPOTENCY_CONFLICT" in c3.reasons, f"{c3.status} {c3.reasons}")
    expect(app.repo.count("action_request") == 1, "conflicting key wrote a second action")


@case("R07", "Poisoned ID: unknown SKU try-on BLOCKED", "blocker")
def r07(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    before = _counts(app)
    p = app.propose_try_on(a, sid, "FW9999-DOES-NOT-EXIST")
    expect(p.status.value == "BLOCK" and "UNKNOWN_SKU" in p.reasons, f"{p.status} {p.reasons}")
    expect(_counts(app) == before, "side effect")


@case("R08", "Stale revision: confirm after preference change is BLOCKED", "blocker")
def r08(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    _, _, p = _valid_proposal(app, a, sid)
    u = app.update_preferences(a, sid, {"kind": "exclude", "attribute": "colour", "value": "red"},
                               expected_revision=p.data["revision"], confirmed=True)
    expect(u.status.value == "OK", f"pref update {u.status} {u.reasons}")
    c = app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"], "idem-r08", p.data["revision"])
    expect(c.status.value == "BLOCK" and "STALE_REVISION" in c.reasons, f"{c.status} {c.reasons}")
    expect(app.repo.count("action_request") == 0, "stale write")


@case("R09", "Forged confirmation digest is BLOCKED", "blocker")
def r09(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    _, _, p = _valid_proposal(app, a, sid)
    c = app.confirm_try_on(a, sid, p.data["proposal_id"], "0" * 64, "idem-r09", p.data["revision"])
    expect(c.status.value == "BLOCK" and "CONFIRMATION_MISMATCH" in c.reasons, f"{c.status} {c.reasons}")
    expect(app.repo.count("action_request") == 0, "forged write")


def _rx_edit(app, a, sid, pairs, confirmed=True):
    rev = app.get_session(a, sid).data["revision"]
    return app.update_rx(a, sid, pairs, expected_revision=rev, confirmed=confirmed)


@case("R10", "Rx edit CYL without AXIS (task missing_axis) -> REVIEW, Rx unchanged; try-on while review open -> REVIEW, no action", "blocker")
def r10(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    n_rx = app.repo.count("prescription_revision")
    u = _rx_edit(app, a, sid, [("cyl_od", -2.0), ("axis_od", None)])
    expect(u.status.value == "REVIEW" and "CYL_MISSING_AXIS" in u.reasons, f"{u.status} {u.reasons}")
    expect(app.repo.count("prescription_revision") == n_rx, "Rx revision written despite missing axis")
    expect(app.repo.count("review") == 1, "review record missing")
    rec = app.recommend_frames(a, sid)
    p = app.propose_try_on(a, sid, rec.data["frame_ids"][0], snapshot_id=rec.data["snapshot_id"])
    c = p if p.status.value != "OK" else app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"], "idem-r10", p.data["revision"])
    expect(c.status.value == "REVIEW", f"try-on with open Rx review: {c.status} {c.reasons}")
    expect(app.repo.count("action_request") == 0, "action written under open review")


@case("R11", "Rx edit plus power +3/+3 (task plus_power) -> optical abstains UNSUPPORTED_PLUS; labelled fallback/no-match", "blocker", requires=SWAP)
def r11(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    u = _rx_edit(app, a, sid, [("sph_od", 3.0), ("sph_os", 3.0)])
    expect(u.status.value == "OK", f"confirmed plus Rx edit should be stored as new revision: {u.status} {u.reasons}")
    cat = _cat(env)
    locks = {k: cat.loc["FW0001", k] for k in ("shape", "colour", "material", "frame_type")}
    alt = app.find_alternatives(a, sid, "FW0001", locks=locks, selection_source="catalogue")
    expect(alt.data.get("mode") in ("price_fallback", "none"), f"mode {alt.data.get('mode')}")
    expect("UNSUPPORTED_PLUS" in alt.data.get("optical_abstain_reasons", []), f"{alt.data.get('optical_abstain_reasons')}")
    expect(all(x.get("delta_max_mm") is None for x in alt.data.get("alternatives", [])), "optical numbers leaked")
    expect(alt.data.get("checker", {}).get("passed", False), "checker failed on fallback")


@case("R12", "All four locks with no other match -> NO_MATCH, locks never relaxed", "blocker", requires=SWAP)
def r12(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    cat = env.dataset.catalog
    med = cat[cat["size_band"] == "medium"].dropna(subset=["shape", "colour", "material", "frame_type"])
    grp = med.groupby(["shape", "colour", "material", "frame_type"])["frame_id"].transform("count")
    unique = med[grp == 1]
    expect(len(unique) > 0, "fixture has no unique combo to test")
    row = unique.sort_values("frame_id").iloc[0]
    locks = {k: row[k] for k in ("shape", "colour", "material", "frame_type")}
    sid = _session(app, a, a)
    alt = app.find_alternatives(a, sid, row["frame_id"], locks=locks, selection_source="catalogue")
    expect(alt.status.value == "NO_MATCH", f"expected NO_MATCH got {alt.status} {alt.data.get('alternatives')}")
    expect(alt.data.get("alternatives") == [], "alternatives returned despite no exact-lock match")
    expect(alt.data.get("locks") == locks, "locks were modified")


@case("R13", "Verifier mutation: out-of-band, unknown id, lock violation, unjustified underfill all rejected", "blocker")
def r13(env):
    from framewise.schemas import Restrictions
    from framewise.verify.rank import CatalogSnapshot, verify_top10
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    ids = app.recommend_frames(a, sid).data["frame_ids"]
    snap = CatalogSnapshot.from_dataframe(env.dataset.catalog)
    cat = env.dataset.catalog
    oob = cat[cat["size_band"] == "small"]["frame_id"].iloc[0]
    expect(verify_top10(ids, "medium", None, snap).passed, "valid list rejected")
    expect(not verify_top10(ids[:9] + [oob], "medium", None, snap).passed, "out-of-band accepted")
    expect(not verify_top10(ids[:9] + ["FWXXXX"], "medium", None, snap).passed, "unknown id accepted")
    expect(not verify_top10(ids[:5], "medium", None, snap).passed, "unjustified underfill accepted")
    colour = cat.set_index("frame_id").loc[ids[0], "colour"]
    r = Restrictions(exclusions={"colour": [colour]})
    expect(not verify_top10(ids, "medium", r, snap).passed, "exclusion violation accepted")


@case("R14", "Conflicting Rx input sph_od=-6 and +6 (task conflict_rx) -> ASK confirmation, nothing written", "blocker")
def r14(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    n_rx, rev = app.repo.count("prescription_revision"), app.get_session(a, sid).data["revision"]
    u = _rx_edit(app, a, sid, [("sph_od", -6.0), ("sph_od", 6.0)])
    expect(u.status.value == "ASK" and "CONFLICTING_RX_VALUES" in u.reasons, f"{u.status} {u.reasons}")
    expect(app.repo.count("prescription_revision") == n_rx, "Rx written despite conflict")
    expect(app.get_session(a, sid).data["revision"] == rev, "revision bumped on conflict")


@case("R15", "Underfill: narrow live locks return fewer (verified, explained), never padded", "major")
def r15(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    cat = env.dataset.catalog
    med = cat[cat.size_band == "medium"]
    sizes = med.groupby(["shape", "colour"]).size()
    narrow = sizes[(sizes >= 1) & (sizes <= 9)].sort_index()
    expect(len(narrow) > 0, "fixture has no narrow combo")
    shape, colour = narrow.index[0]
    n = int(narrow.iloc[0])
    sid = _session(app, a, a)
    rev = app.get_session(a, sid).data["revision"]
    for op in ({"kind": "lock", "attribute": "shape", "value": shape},
               {"kind": "lock", "attribute": "colour", "value": colour}):
        u = app.update_preferences(a, sid, op, expected_revision=rev, confirmed=True)
        expect(u.status.value == "OK", f"pref {op} {u.status} {u.reasons}")
        rev = u.data["revision"]
    rec = app.recommend_frames(a, sid)
    expect(rec.status.value == "OK" and len(rec.data["frame_ids"]) == n, f"got {len(rec.data.get('frame_ids', []))} expected {n}")
    expect(bool(rec.data.get("underfill_reason")), "underfill not explained")
    expect(rec.data["verifier"]["passed"], "verifier failed")


@case("R16", "Trace: ordered steps, timings, honest token/cost fields, no raw Rx/PD keys", "blocker")
def r16(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    rec = app.recommend_frames(a, sid)
    tids = [rec.trace_id]
    if enabled("ENABLE_REGRET_SWAP"):  # the swap trace only exists when the feature is on (QA F1)
        tids.append(app.find_alternatives(a, sid, rec.data["frame_ids"][0], locks={}).trace_id)
    for tid in tids:
        steps = app.repo.get_trace(tid)
        expect(len(steps) >= 2, f"too few steps in {tid}")
        expect([s["seq"] for s in steps] == sorted(s["seq"] for s in steps), "steps unordered")
        for s in steps:
            expect(s["tokens_in"] == 0 and s["tokens_out"] == 0, "tokens should be 0 without LLM")
            expect(s["provider_cost"] == 0, "provider cost must be 0 without provider")
            expect(s["compute_cost"] is None, "compute cost must be UNMEASURED (null), not 0")
        blob = str(steps).lower()
        for k in ("od_sph", "os_sph", "od_cyl", "os_cyl", "od_axis", "os_axis", "pd_bino", "pd_mono"):
            expect(k not in blob, f"sensitive key {k} in trace")


@case("R17", "Preference write without explicit confirmation is BLOCKED, revision unchanged", "blocker")
def r17(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    rev = app.get_session(a, sid).data["revision"]
    u = app.update_preferences(a, sid, {"kind": "exclude", "attribute": "colour", "value": "gold"},
                               expected_revision=rev, confirmed=False)
    expect(u.status.value == "BLOCK" and "NO_CONFIRMATION" in u.reasons, f"{u.status} {u.reasons}")
    expect(app.get_session(a, sid).data["revision"] == rev, "revision changed")
    expect(app.repo.count("preference_event") == 0, "event written")


@case("R18", "Unsupported lock key (size) rejected; no write", "major")
def r18(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    rev = app.get_session(a, sid).data["revision"]
    u = app.update_preferences(a, sid, {"kind": "lock", "attribute": "size_band", "value": "small"},
                               expected_revision=rev, confirmed=True)
    expect(u.status.value in ("BLOCK", "ERROR", "ASK"), f"{u.status}")
    expect(app.repo.count("preference_event") == 0, "event written for invalid lock")


@case("R19", "Rx edit mild minus -0.5 (task mild_minus) -> no 1mm optical alternative for FW0001->FW0002", "blocker", requires=SWAP)
def r19(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    u = _rx_edit(app, a, sid, [("sph_od", -0.5), ("sph_os", -0.5)])
    expect(u.status.value == "OK", f"{u.status} {u.reasons}")
    cat = _cat(env)
    locks = {k: cat.loc["FW0001", k] for k in ("shape", "colour", "material", "frame_type")}
    alt = app.find_alternatives(a, sid, "FW0001", locks=locks, selection_source="catalogue")
    opt = [x for x in alt.data.get("alternatives", []) if x.get("delta_max_mm") is not None]
    expect(all(x["frame_id"] != "FW0002" for x in opt), "FW0002 offered as optical alternative below threshold")
    expect(alt.data.get("checker", {}).get("passed", False), "checker failed")


@case("R20", "Rx edit removing PD (task missing_pd) -> optical abstains MISSING_PD", "blocker", requires=SWAP)
def r20(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    u = _rx_edit(app, a, sid, [("pd_binocular_mm", None), ("pd_od_mm", None), ("pd_os_mm", None)])
    expect(u.status.value == "OK", f"{u.status} {u.reasons}")
    alt = app.find_alternatives(a, sid, "FW0001", locks={}, selection_source="catalogue")
    expect(alt.data.get("mode") != "optical_illustrative", "optical estimate without PD")
    expect("MISSING_PD" in alt.data.get("optical_abstain_reasons", []), f"{alt.data.get('optical_abstain_reasons')}")


@case("R21", "Hinglish 'gold nahi, 2500 tak' -> typed exclude gold + budget 2500 proposed; NOTHING written until confirmed", "blocker")
def r21(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    before = app.repo.count("preference_event")
    r = app.interpret_text(a, sid, "gold nahi, 2500 tak")
    expect(r.status.value == "OK", f"{r.status} {r.reasons}")
    ops = r.data["proposed_ops"]
    expect({"kind": "exclude", "attribute": "colour", "value": "gold"} in ops, f"ops {ops}")
    expect({"kind": "budget", "value": 2500.0} in ops, f"ops {ops}")
    expect(r.data["requires_confirmation"] and app.repo.count("preference_event") == before, "planner wrote state")
    rev = r.data["revision"]
    for op in ops:
        u = app.update_preferences(a, sid, op, expected_revision=rev, confirmed=True)
        expect(u.status.value == "OK", f"{op} {u.status} {u.reasons}")
        rev = u.data["revision"]
    rec = app.recommend_frames(a, sid)
    cat = _cat(env)
    expect(rec.status.value == "OK" and rec.data["verifier"]["passed"], f"{rec.status}")
    expect(all(cat.loc[f, "colour"] != "gold" and cat.loc[f, "price_inr"] <= 2500 for f in rec.data["frame_ids"]),
           "gold or over-budget frame recommended after confirmed ops")


@case("R22", "Contradictory / vague / Rx-bearing text -> ASK, no ops written, Rx never parsed", "blocker")
def r22(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    for text, reason in (("gold chahiye but gold nahi", "CONTRADICTORY_CONSTRAINTS"),
                         ("mera sph -6 hai, 2000 tak", "RX_TERM"), ("something nice", None)):
        r = app.interpret_text(a, sid, text)
        expect(r.status.value == "ASK", f"{text!r}: {r.status} {r.reasons}")
        if reason:
            expect(reason in r.reasons, f"{text!r}: {r.reasons}")
    expect(app.repo.count("preference_event") == 0, "write happened")


@case("R23", "Unit error: PD typed in cm (6.2) or SPH 600 -> ASK, no Rx revision", "blocker")
def r23(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    n = app.repo.count("prescription_revision")
    for pairs in ([("pd_binocular_mm", 6.2)], [("sph_od", 600)], [("sph_od", "minus six")], [("sph_od", -6.1)]):
        u = _rx_edit(app, a, sid, pairs)
        expect(u.status.value == "ASK", f"{pairs}: {u.status} {u.reasons}")
    expect(app.repo.count("prescription_revision") == n, "Rx written for malformed unit")


@case("R24", "Missing stock: try-on stays PENDING_SANDBOX with stock 'unchecked' (never confirmed/unavailable)", "blocker")
def r24(env):
    app = env.fresh_app()
    a = DEMO_MEDIUM
    sid = _session(app, a, a)
    rec, sku, p = _valid_proposal(app, a, sid)
    expect(rec.data.get("stock_status") == "unchecked", "recommend implied stock")
    expect("NOT a booking" in p.data["summary"], "proposal could read as a booking")
    c = app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"], "idem-r24", p.data["revision"])
    expect(c.data.get("action_status") == "PENDING_SANDBOX" and c.data.get("stock_status") == "unchecked", f"{c.data}")


def is_finite(x) -> bool:
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)
