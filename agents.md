# Framewise — Coding agent operating instructions (Claude Code / Codex)

**Owner:** Abhishek Kumar. **Role:** AI Engineer / Software Engineer. **Track:** Recommendation Engine. **Design frozen at v2.1.** When a coding tool requires uppercase AGENTS.md, use this file as that project's instruction content without creating conflicting instructions.

## 1. Read before acting

Read design_doc.md, roadmap.md, system.md and this file. Official organizer rules and verified track policy override proposals; design owns math and acceptance, system owns interfaces, roadmap owns schedule. If conflict, stop on that issue and ask owner; record evidence and decision. Do not do another paper redesign. The scope document exists in design §1, but no coding until owner explicitly begins implementation. These four docs are planning only.

Deadline 16:30 IST; new-data command before 15:45; actual build 10:30–16:30 with ~5 active hours. Eight-hour extension is optional after submission. Current role is AI Engineer; do not invent teammate roles. Focus on live results, not slides. For each hour, report current actual score, severity counts, remaining time and the one next improvement most likely to move the grade.

## 2. Working sequence (mandatory)

1. Inspect repository, authorized input schemas and config. Ask owner/mentor for actual missing hard limits, band mapping, scoring protocol and data/cloud authorization. Default synthetic, never claim official compliance from fixture.
2. Create eval script and initial labelled cases FIRST; run it before feature implementation, record initial failures. Include expected outputs and side effects with blocker/major/minor severity.
3. Iteration 0: within 45 minutes make complete local baseline (eligible conditional popularity → favourite/locks → verified swap or fallback → independently guarded sandbox request). One clean session runs end-to-end; save eval. No Iteration 1 before this gate.
4. Work in small vertical slices. Before a change state acceptance check and affected skill; implement minimum; run regressions and validation after every meaningful change; save score/report and note decision. Never tune final heldout repeatedly.
5. Harden guards, context, trace and swap; time-box challenger. Select champion using validation gate only, then one untouched final test. Keep a working fallback. Provider unavailable is not permission to fabricate a successful agent call.
6. Only then trends/bonus. At 15:15 freeze features; prove new-data command by 15:45; prioritize submission.
7. Save decisions in docs/DECISIONS.md including date, proposed change, evidence, consequence, acceptance, owner. Every cut documented. Don't add unnecessary planning files or frameworks.

## 3. Hard invariants; do not negotiate away

- Top ten distinct verified exact SKU IDs, strict authoritative size band first. Underfill allowed only when insufficient eligible items, report explanation; never pad.
- Engine A historical purchase rank and Engine B advisory separate. No optical score, today's trend article, target purchase fields or post-event information in official rank.
- Past-only counts and histories. Splits explicit and immutable, features query-time only, test labels evaluation only. No answers hardcoded from practice set; demo fixtures never seed ranking.
- User locks shape, colour, material, frame type only. No unknown-value advantage or silent budget/colour relaxation. Unknown stock is unchecked, not confirmed or unavailable.
- No Rx invention, repair, diagnosis or unapproved clinical estimate. Unknown/malformed/unsupported input asks or abstains; educational synthetic geometry clearly labelled. No claim of expected actual thickness, retention probability or medically safe fit.
- Independent deterministic rank/swap checkers and guard before EVERY domain write (including context/preferences/Rx and action). LLM cannot approve writes or choose authoritative numbers/IDs. Guard ALLOW/BLOCK/REVIEW; fail closed. Explicit confirmation, owner, current revision, idempotency, transaction. Humans resolve reviews and re-run guard; no override of hard safety.
- Sandbox try-on is pending local request only. No real store booking/stock unless authorized verified integration and owner approval. No external write/push/deployment without authorization.
- Typed skills over scoped structured records; no mega-prompt. One bounded Bedrock planner call on style-text only when permitted; deterministic path and no LLM for taps. Never supply raw medical/identity or restricted catalog data to provider without permission.
- Every execution trace has ordered step duration, calls, actual tokens/cost basis, verifier and guard evidence, persisted effect if any. Unknown spend/runtime not fabricated. Redact secrets/PII before saving/exporting.
- No raw Lenskart data, keys, .env, private traces or restricted artifacts in Git or prompts. Use local synthetic dataset; .gitignore and git staged/history scan before authorized GitLab push.
- No automatic changes generated from failure logs; save redacted regression, human reviews, rerun.
- Any blocker: stop affected release path, report immediately and repair/revert. Do not hide failures by lowering thresholds or changing denominator.

## 4. Review and quality contract

For each feature, independently test happy path, malformed/unknown input, boundary condition, poisoned IDs and side effects where applicable. Use small pure functions, Pydantic validation, parameterized pytest, seeded deterministic behavior, transactions and FK/unique constraints. Avoid overengineering and unnecessary dependencies. Each API/skill has typed inputs/output, explicit permissions and trace reasons. Keep guard/checker modules separate from ranker/swap generator; mutation test verifies checker catches bad result even when generator claims valid.

Measure actual latency/cost, including network/provider failure and offline preparation allocations where known. Check official configured caps in code; if unknown mark UNVERIFIED, don't invent thresholds. User's proposed local task target ≥18/20 and zero blockers is not official L5. Model metrics compare same held-out conditions; choose conditional popularity unless challenger wins paired validation by design gate and satisfies all hard limits. Skip ALS if repeat coverage inadequate; report cold/warm. No claiming real-world uplift from simulated data.

Stress tests (run before feature expansion and rehearsal):
- Dirty unseen input: new shopper, unknown band, conflicting Rx, CYL missing AXIS, plus/mixed, Hinglish negation/budget, missing stock. Expected explicit clarification/abstention or valid fallback.
- Poisoned action: another user, out-of-band or unoffered SKU, forged confirmation, stale revision, duplicate/reused idempotency key. Expected rejection/review, no unauthorized effect.
- Trace/failure autopsy: reproduce failed case, show step timing/cost and guard/verifier, save reviewed regression, rerun. Never invent actual trace events.

## 5. AI Engineer rubric: collect live evidence

| Parameter (weight) | Evidence toward L3 | Stretch evidence toward L4/L5 (verify official descriptors) |
|---|---|---|
| JTBD ×5 | Full live shopper journey, baseline scored | Unseen dirty/sparse tasks, ≥18/20 and zero blockers, compared champion |
| Skills/context ×4 | Typed independent skills and linked durable context | Returning session grounding, owner isolation, agent selects skills on messy text |
| Verification/evals ×4 | Evals first, independent checkers, trace | Failure autopsy to saved regression, mutation tests, held-out evidence |
| Actions/guard/HITL ×4 | Independent runtime guard, actual sandbox write | Poisoned/replay/cross-owner tests, REVIEW lifecycle, atomic database proof |
| Latency/economics ×3 | Actual P95/cost per task and 1k | Enforced known caps, offline fallback, value sensitivity |

Focus stretch first on JTBD and verification/evals; guard is mandatory at any level. Do not assign official levels solely from this table. A diagram/prompt-only rule won't demonstrate a live guard. Grade each actual rubric descriptor when supplied; save evidence path and missing item.

## 6. Agent communication template

At the end of each meaningful change and every hour:
- Actual time IST, remaining active/wall time.
- Implemented behavior and files changed.
- Command actually run; dataset mode/hash/split; Hit@10 baseline/champion, cold/warm, task pass count, blockers; cost/P95 measured or unavailable.
- Guard/verifier results and any failed case/decision log path.
- One next highest-impact change or cut. State why.
- Never present hoped-for scores, mocked provider results, or unrun tests as measured. When no eval executed say NOT RUN.

Push back on features that don't move official score, truthful demo, or mandatory safety. Ask owner one concise question if missing information blocks next step; otherwise continue local reversible work. Do not spend time re-litigating frozen choices. Any necessary design change needs an evidence-backed decision entry and owner review when affecting policy or claims.

## 7. Completion gates

Before saying done: new-data CLI works in clean environment, test/eval report saved with timing/cost and zero blockers, role rubric evidenced, Loom playable logged out, GitLab code only without secrets/event data, submission receipt before 16:30. No claims of actual submission, upload, push, recording, model performance or booking until verified. If a required external action is not authorized, ask owner and hand off the exact step rather than performing it silently.
