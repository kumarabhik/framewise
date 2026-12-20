# "Try these in store" handoff: attack suite (LANE B, N3)

Date: 2026-12-20. Targets: LANE A's `src/framewise/handoff.py`, `guard.handoff_*_check` and `api.py` routes
(sandbox; synthetic STORE- associates). LANE B edited none of those files.

## Commands and results (measured)

| what | command | result |
|---|---|---|
| attack suite | `pytest tests/test_handoff_attacks.py` | **44 passed, 6 xfailed (strict)**, 21 s |
| concurrency subset, repeated | `pytest tests/test_handoff_attacks.py -k parallel` ×3 | 4/4 passed each run |
| full Python suite | `pytest` | **664 passed, 6 xfailed**, 261 s |
| browser flow | `npx playwright test specs/16-store-handoff.spec.js` (Odin, :8000) | **2/2** (1440 and 400 px) |
| full e2e | `npx playwright test` | **30 passed, 2 skipped** (known-shopper test; Odin has no recorded sizes), 2.8 min |

## What the suite covers (beyond LANE A's tests/test_handoff.py)

- **API X-Actor**:
  - all 5 handoff routes return 401 without the header;
  - spoofed, blank, case-changed or space-padded actors get 401 or BLOCK on status, revoke and create, with no new rows;
  - a shopper cannot redeem or observe; `STORE-` with nothing after it is not an associate; an associate cannot read status;
  - the redeem response carries no owner, session id, Rx, budget or locks;
  - body poisoning (non-list, 4 frames, short key, extra `owner` field, SQL-like SKU) gives 422 or BLOCK, with no row written.
- **DB constraint proofs**, inserting while bypassing the guard:
  - the database rejects: a bad handoff status, null code_hash or owner, a session or guard_decision FK miss, a duplicate
    code_hash, a duplicate (owner, idempotency_key), a bad outcome, an observation FK miss, a supersedes FK miss, and a
    double correction (supersedes UNIQUE);
  - `PRAGMA foreign_key_check` is clean after forget.
- **Concurrency**: a second Framewise on the same database file stands in for a second server process.
  - Two associates redeeming one code in parallel: exactly one wins and the other gets ALREADY_REDEEMED (10/10 races).
  - Parallel creates in one session give exactly one handoff (ACTIVE_HANDOFF_EXISTS).
  - Parallel creates with the same key give one row, and only one response carries the code.
  - Parallel observations on one frame leave one live record.
  - BEGIN IMMEDIATE plus the guard re-check inside the transaction hold.
- **Rate-limit window**:
  - the 5th wrong code still gets a normal answer, then even the correct code is RATE_LIMITED;
  - failures aged to 14 minutes still lock, and aged to 16 minutes they unlock;
  - attempts while locked keep the lock;
  - non-STORE failures do not lock an associate.
- **Code**:
  - 3,000 generated codes match `XXXX-XXXX` over the 31-character alphabet (no 0/1/O/I/L), all unique, roughly uniform
    per character: about 39.6 bits;
  - case, spaces and missing dash are normalised; a 9-character code is refused;
  - the code and its normalised form appear in no table (trace_step, guard_decision, handoff and all others) after
    create, a wrong redeem, redeem, status and replay. Only the salted sha256 is stored.
- **Lifecycle**:
  - replaying a create after revoke returns REVOKED with code=None and does not bring the handoff back;
  - an expired code is CODE_EXPIRED, status shows EXPIRED, and the session can issue a new code;
  - revoking after redeem gives ALREADY_REDEEMED; a stranger or associate trying to revoke gets NOT_OWNER.
- **Observations**:
  - supersedes into another handoff, or onto another frame, gives SUPERSEDES_INVALID;
  - an event_id reused on another handoff gives IDEMPOTENCY_CONFLICT, not a replay;
  - a second associate cannot observe, correct or replay;
  - 8 poisoning cases: tried without a scan or with a reason, a substitute equal to the offered frame, unavailable with
    liked, upper-case outcome, a stage with a trailing space, SQL text in issue, liked = null.
- **Forget**:
  - a 3-link correction chain and its handoff are deleted, while another shopper's handoff survives;
  - FK check is clean; status gives NOT_OWNER, redeem gives CODE_INVALID, observe gives NOT_REDEEMER.
- **Mutations** (does the checker matter?):
  - with the owner check bypassed, a stranger issues a code for another shopper's session;
  - with the revoke check bypassed, a stranger revokes;
  - with the observe check bypassed, a non-redeemer stores `stage="DROP TABLE"` for an unoffered frame. The DB CHECK
    still stops an invalid outcome (defence in depth for that one column only).
- **Browser** (16-store-handoff, Odin :8000, two browser contexts):
  - the shopper shares 2 frames; the code is shown once and is in neither localStorage nor sessionStorage;
  - the associate desk rejects a wrong code, opens the frames from a lower-case code, and shows no shopper id;
  - the associate saves "Too wide", corrects it to "No fit issue", and marks frame 2 "Not in store";
  - a second associate gets "already redeemed";
  - the shopper's Refresh lists 2 notes, the first marked corrected with "Too wide" gone, and the code is no longer
    shown. No console errors on either page.

## Findings for LANE A (no blockers)

1. **Guard-only invariants: no database constraint** (6 strict xfails; they will XPASS once fixed):
   - stage, issue, liked and substitution_reason have no CHECK;
   - nothing stops two root observations for one offered frame. A partial unique index on
     `(handoff_id, offered_frame_id) WHERE supersedes IS NULL` would enforce "one live record per frame" together with
     the existing supersedes UNIQUE;
   - REDEEMED rows can have redeemed_by NULL.

   The guard enforces all of these today, and the mutation test shows only the guard stands in the way.
2. **The rate limit counts per associate id only.** Rotating STORE- ids resets the budget: a third id redeemed after 9
   failures on the same code. With 39.6 bits and a 15-minute TTL, brute force is impractical. The design may still
   want a per-code or global failure cap, for example locking a code after N total failures.
3. **A lost race or ALREADY_REDEEMED counts as a failure** toward the associate's lockout (found while testing).
   That is probably fine for brute-force resistance, but an associate who keeps hitting colleagues' codes gets paused.
4. **Synthetic identity (known sandbox limit, not a bug):** X-Actor is trusted as identity, so anyone who knows a
   shopper id can act as them, and any `STORE-` string is an associate. Disclosed as sandbox; it needs real auth
   before any real store.

## Update after LANE A's hardening (same day)

LANE A added the DB CHECKs, the REDEEMED-needs-redeemer CHECK, the one-chain partial unique index and a global
wrong-code cap (REDEEM_GLOBAL_INVALID_LIMIT = 50 per 15 min, RATE_LIMITED_GLOBAL).
- The 6 strict xfails became plain tests, and pass.
- New tests:
  - a correction chain is still allowed by the partial index;
  - REDEEMED rows are refused without a redeemer or without a time;
  - the global cap trips at exactly 50 wrong codes spread over 13 rotating ids (4 each, so none hits its own limit),
    and a fresh associate with the RIGHT code then gets RATE_LIMITED_GLOBAL;
  - those refusals do not extend the cap; it lifts once the wrong codes are 16 minutes old; 49 does not trip it.
- The observe mutation now shows the DB refusing poisoned stage/issue/liked/outcome. The remaining guard-only
  invariant is an unoffered frame from a non-redeemer.

Results: `pytest tests/test_handoff_attacks.py` **54 passed** (25 s); full suite **677 passed** (291 s).

Trade-off to note (not a bug): the global cap means anyone can pause every store desk for 15 minutes with 50
wrong codes (sandbox identities are free). That is availability for brute-force resistance; acceptable in a demo,
but worth revisiting with real associate auth.
