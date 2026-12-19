# AI Engineer rubric — evidence matrix (Agent B, 19 Dec 2026 ~14:50 IST)

**Provisional levels are NOT official.** Official rubric descriptors were not supplied to Agent B. Levels are a self-assessment against AGENTS.md §5 only. "Measured" means a command was run and its output saved. Everything else is marked NOT RUN or UNMEASURED.

| Parameter (weight) | Evidence (paths) | What is measured | Missing / weak | Provisional (not official) |
|---|---|---|---|---|
| **JTBD ×5** | `artifacts/eval/eval_validation_20261219T090612Z_agentB-live-bedrock.{md,json}`; `tests/journeys/*.json` (T01–T20, DIRTY01, ADV01); `artifacts/eval/bench_{odin,synthetic}_*.json`; `docs/agent_b/CLEAN_RUN.md` (demo chain in clean venv) | Full shopper journey (session → recommend → swap → propose → confirm) runs end-to-end. 24/24 journeys + 24/24 cases, 0 blockers, both deterministic and **live Bedrock**. Dirty inputs (Hinglish OR, missing AXIS, conflicting Rx, plus power, missing PD, unknown stock, unknown SKU) → ASK, abstain or BLOCK as expected. Champion vs baseline compared on validation (global 0.0763 vs conditional 0.0674 on ODIN). | Labels are builder-written (not independent graders). Journeys are scripted, not unseen at grading time. The final held-out test is NOT RUN by Agent B (Agent A owns it). Clean checkout needs H1/H2 fixed. | L3 evidenced; partial L4 (dirty/sparse tasks with 0 blockers; ≥18/20 met on own tasks). Independence is missing. |
| **Skills / context ×4** | `src/framewise/app.py` (typed skills: create_session, recommend_frames, update_preferences, update_rx, interpret_text, find_alternatives, propose/confirm_try_on, resolve_review); `src/framewise/schemas.py`; `system.md` D6, D8, D15; `docs/agent_b/LIVE_PROVIDER.md` §3 | Typed, separately guarded skills over scoped SQLite records. Durable session/revision context. Owner isolation enforced server-side (T07, R05). On messy text, the agent proposes typed ops via one bounded Bedrock call with a deterministic fallback (19/20 real calls, 18 PROVIDER_SUCCESS, 1 INVALID_OUTPUT → local fallback). | No returning-session (cross-session memory) demo recorded. The LLM does not *select skills*: it only maps text to preference ops (by design). | L3; partial L4 (owner isolation, messy-text grounding). |
| **Verification / evals ×4** | `src/framewise/verify/{rank,swap}.py` (independent checkers); `tests/test_core.py`, `test_adversarial.py`, `test_leakage.py`, `test_swap_agent.py`; `tests/regressions/approved/REG-ADV01-*.json`, `REG-DIRTY01-*.json`; `system.md` 9.4 #8, #14, #20; `artifacts/eval/*.md` | Evals before features (system.md §9.1). Mutation tests prove the checkers fail on bad output even when the generator claims success. 4 counterfactual leakage tests. Failure → saved regression → human approval → re-run (ADV01, DIRTY01). Live eval confirms the D27 cross-check on the real model (0 blockers). pytest 135 passed (14:35 IST). | Held-out test result NOT RUN (pending Agent A, once). Trace root rows not persisted (H3) weakens the autopsy evidence. No independent label set. | L3 solid; L4 likely-evidenced (autopsy → regression, mutation, leakage). |
| **Actions / guard / HITL ×4** | `src/framewise/guard.py`; `system.md` D6, D10, D25, D26; journeys T05–T08, T19, T20, ADV01; regression cases R03, R05–R08; offline demo output (`CLEAN_RUN.md`: `poisoned_out_of_band: BLOCK`) | Independent ALLOW/BLOCK/REVIEW guard before every domain write; fail-closed. Real sandbox write (pending request row). Poisoned tests: other owner, out-of-band, unknown SKU, stale revision, duplicate/conflicting idempotency key, double consume → 1 row (threaded two-connection test + DB unique index). REVIEW lifecycle with named reviewer (`resolve_review`), which never creates an action. | Review resolution has no UI; the confirmation digest does not bind the catalogue/policy version; `repo.get_trace` is unscoped in the local UI (residual, §9.9). | L3 solid; L4 likely-evidenced (poisoned/replay/cross-owner, REVIEW lifecycle, atomic proof). |
| **Latency / economics ×3** | `artifacts/eval/bench_odin_20261219T134840.json`, `bench_synthetic_20261219T134800.json`; `artifacts/agent_b/live_latency.json`; `docs/agent_b/LIVE_PROVIDER.md`; eval `cost_basis` | No-LLM E2E (n=120, warm, local): ODIN p50 192 / p95 356 ms; fixture p50 177 / p95 272 ms. Live Bedrock `interpret_text` (n=20): p50 2,732 / p95 4,276 ms. Tokens measured: ≈1,276 in / 126 out per call; live eval 7 calls, 7,663 / 825 tokens. Offline fallback proven (demo runs without boto3). | **Cost per task / per 1k: UNMEASURED.** No official Bedrock rate cited; the AWS Price List query found none in the time box. Compute cost UNMEASURED. Official caps UNVERIFIED, so none are enforced. No value-sensitivity analysis. No concurrency or cold-start numbers. | L3 partial (P95 measured; cost not). The single biggest gap. |

## Highest-value remaining items (in order)
1. **H1 fix** (`.gitignore` → `/data/`): without it the GitLab submission is not runnable. This affects every parameter.
2. Cite an official on-demand rate for the Opus 4.5 US inference profile (owner: Bedrock console/pricing page, URL + date). Then cost/1k = (1,276 × in-rate + 126 × out-rate) × 1,000 per Bedrock call, plus ₹0 provider cost on no-LLM paths. Lifts economics from "UNMEASURED".
3. H3 (persist root trace rows): strengthens the verification and trace evidence.
4. The final held-out test, run once (Agent A).

---

## Agent A update (15:35 IST): gaps closed since 14:50

**Official L1–L5 descriptors: still not supplied.** Every level below is a self-assessment against AGENTS.md §5 and is UNVERIFIED against the platform.

| Parameter | Gap at 14:50 | Status now (evidence) | Provisional |
|---|---|---|---|
| JTBD ×5 | Held-out test not run | **Run once** at 14:50 IST: ODIN 0.0804, fixture 0.1668 / 0.1708 (`FINAL-HELDOUT-*`). Release-candidate evals: 24/24, 0 blockers on both datasets. 5-minute demo covers all 7 segments (`artifacts/release/demo_5min_*.txt`). Guided shopper UI explains NO_MATCH in words (§9.15). | L3 solid, partial L4. Labels are still builder-written. |
| Skills / context ×4 | No returning-session demo | Unchanged. Durable session revision plus stale-state clearing in the UI (§9.15). | L3, partial L4 |
| Verification / evals ×4 | H3 trace roots; held-out | H3 fixed. Held-out run once. Regression replay in the demo: REG-ADV01 and REG-DIRTY01 PASS. pytest 146. | L3 solid, L4 likely |
| Actions / guard / HITL ×4 | Review digest/policy residuals | Demo shows 6/6 poisoning attempts denied (replay is idempotent, double consume, cross-owner, forged digest, out-of-band, unknown SKU), and the action count stays at 1. The digest now binds `expires_at`. | L3 solid, L4 likely |
| Latency / economics ×3 | Cost UNMEASURED | **Estimated:** measured tokens × a $5/$25 per 1M rate that was not verified on the official AWS page. $0.0081–0.0095 per AI request; $8.1–9.5 per 1k one-call sessions; deterministic $0; compute unpriced (`economics.json`). | L3 (rate estimated, not official) |

**Still missing:**
- Official descriptors.
- An independent label set.
- A cross-session memory demo.
- An official Bedrock rate citation.
- Proof on a genuinely new dataset.

---

## Agent B independent QA update (16:38 IST): all five parameters, evidence re-checked

Official descriptors are still not supplied, so the levels remain **self-assessed and UNVERIFIED**. "Re-verified" = Agent B re-ran or recomputed it in an isolated copy (`FINAL_REVIEW.md`, `CLEAN_RUN.md`, `METRICS_VERIFICATION.md`).

| Parameter (weight) | New or re-verified evidence | Weakness found | Provisional (not official) |
|---|---|---|---|
| **JTBD ×5** | Re-verified: clean push-list copy → gate exit 0, 24/24 cases + 24/24 journeys, 0 blockers; pytest 203 (16:35 tree). Returning-shopper budget (declared → confirm → persists across sessions) closes the earlier "cross-session" gap (`tests/test_budget.py`, `ui_budget_smoke.py`). | Labels builder-written; no genuinely new dataset; gate red if swap disabled (F1) | L3 solid, partial L4 |
| **Skills / context ×4** | Typed skills unchanged. Durable cross-session context now evidenced (budget events, owner-scoped, other tabs go stale). Messy text → typed plan, live 18/19 provider successes. | The LLM maps text to ops but does not select skills (by design) | L3, L4 likely |
| **Verification / evals ×4** | Hit@10, NDCG@10, MRR@10 independently recomputed: 12/12 exact. Weighted score re-derived. Held-out fractions re-checked. Leakage assertions re-run. One-eye-worsening mutation test now exists (`test_core.py:239`). Mutation checks on the budget fix caught both mutations. | Guard tests coupled to the swap path (F3); tests not hermetic to flags (F5); empty-cohort crash (F7) | L3 solid, L4 likely |
| **Actions / guard / HITL ×4** | Re-verified with swap **off** (independent probe): cross-owner, forged digest, double consume, out-of-band all denied; exactly 1 action row; the flags-off demo fails closed. With swap on, the demo shows 6/6 denied. | A/B events misattribute the served model on fallback (F2); feedback accepts never-shown frames (F6, own-session only) | L3 solid, L4 likely |
| **Latency / economics ×3** | Re-verified arithmetic: $0.00814–0.00953 per LLM call (measured tokens × estimated rate). E2E p95 272/356 ms measured; live Bedrock p95 4.3 s (n=20). | Rate not verified on the AWS page; no warm-up runs; no concurrency; caps unverified | L3 (estimate-based cost) |

**Highest-value remaining items for grade (post-submission):** (1) F1 (feature-disabled cases → N/A) and F3 (guard tests independent of swap): they protect the "optional features" and "guard" claims. (2) F2 (A/B attribution). (3) An official Bedrock rate citation. (4) A run on genuinely new organiser data.
