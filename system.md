# Framewise — System implementation contract

**Frozen v2.1** · [design_doc.md](design_doc.md) is product and math authority; [roadmap.md](roadmap.md) defines time gates; [agents.md](agents.md) constrains implementation agents. Sections 1–8 are the contract; **§9 is the live implementation log** (decisions, mistakes, fixes, evidence) — by owner instruction it replaces `docs/DECISIONS.md` as the decision record. The design file on disk is named `design_doc (1).md`.

## 1. Architecture and minimum stack

Python 3.11+, pandas/NumPy, LightGBM CPU only for challenger, optional implicit ALS, Pydantic typed records, SQLite (stdlib), pytest, Streamlit for fastest single-screen demo, boto3 Bedrock Runtime optional. No GPU, vector database, separate microservices, task queue or auth SaaS required. Synthetic identities for local demo; real identity requires organizer-authorized session integration. Use server-verified ownership even in sandbox. Deterministic local skills are plain Python functions. UI never computes authoritative eligibility or approves action.

```mermaid
flowchart LR
  UI --> Controller
  Controller --> Context[Scoped context repository]
  Controller --> Rank[Engine A]
  Rank --> RankCheck[Independent rank verifier]
  Controller --> Swap[Engine B]
  Swap --> SwapCheck[Independent swap checker]
  Controller -. style text only .-> Bedrock[Optional intent planner]
  Controller --> Guard[Independent write policy]
  Guard --> DB[(Atomic SQLite)]
  Controller --> Trace[Redacted trace]
  Guard --> Trace
  RankCheck --> Trace
  SwapCheck --> Trace
  Eval --> Controller
```

All authoritative reads are versioned; all domain writes pass guard; no alternate write path from UI/LLM. Guard code cannot call LLM or trust model claims. Eval uses these same execution paths, not a parallel simulator pretending to exercise production.

## 2. Proposed repository layout

```text
design_doc.md
roadmap.md
system.md
agents.md
docs/DECISIONS.md
README.md
pyproject.toml
.env.example                 # names only
.gitignore
config/fixture.yaml          # explicit synthetic policy
config/official.example.yaml # required caps / schema mapping placeholders
src/framewise/
  cli.py                     # run, eval, train, inspect, demo
  config.py
  schemas.py
  data/adapter.py
  data/features.py
  rank/popularity.py
  rank/lightgbm_ranker.py
  rank/als.py                # optional
  verify/rank.py
  verify/swap.py
  swap/optics.py
  swap/search.py
  skills.py
  planner.py
  context.py
  guard.py
  repository.py
  trace.py
  trends.py
  ui.py
  evals/runner.py
tests/
  test_rank.py
  test_swap.py
  test_guard.py
  test_privacy.py
  test_tasks.py
  fixtures/                  # invented only
artifacts/                   # local, ignored unless approved redacted artifacts
data/                        # local, ignored (including organizer download)
```

Commands to implement and document, not yet executable:
- `python -m framewise inspect --data-dir PATH --config config/fixture.yaml`
- `python -m framewise eval --data-dir PATH --config config/fixture.yaml --split validation --out artifacts/eval`
- `python -m framewise train --data-dir PATH --config config/fixture.yaml --out artifacts/models`
- `python -m framewise run --data-dir PATH --config config/fixture.yaml` — one-command new-data acceptance: inspect, build/load baseline deterministically, run eval and launch demo; optional explicit evaluate-only switch for automation.
- `pytest -q`; `python -m framewise eval ... --split test --champion frozen` only once after selection.
Install instructions and dependencies pinned; no hardcoded absolute paths. Script validates required columns and produces actionable error. No network required for baseline. Output location and selected mode printed. If official format differs, use mapping adapter, not manually edit hidden rows.

## 3. Data ingestion, configuration and identity

Canonical CSV table names and exact columns determined by inspecting fixture/given dataset. Normalize IDs as strings, timestamps timezone-aware, prices currency/base, length mm, Rx diopters (do not silently convert ambiguous units), axis degrees. Preserve unknowns as nullable; distinguish null vs measured zero. Normalize synonyms only by versioned mappings. Required identifiers unique; FK integrity; malformed rows quarantine with reason; original label denominator recorded. Target product attributes are never query inputs. Verify no cross-split feature leakage.

Configuration is typed and versioned:
- dataset_mode: synthetic / official; dataset manifest SHA256, adapter mappings, evaluation protocol, split and availability.
- size_policy_version; authoritative band mapping, mandatory filters, official candidate and scoring rules. Missing official limits → UNVERIFIED; official run may not claim pass.
- scoring: exact top_k=10, seeds, smoothing, weights and model promotion thresholds in design.
- optical: approved_method/version/scope, index assumption, threshold, tolerances, supported prescriptions, fictional demo flag; default real approval false.
- action: sandbox only unless explicit verified integration, policy version, consent/confirmation expiry, stock status. No real integrations in P0.
- provider: disabled by default if no permission, region/model ID, token limit, timeout, rates, official cost and latency limits (required to assert compliance). Fail closed on spend cap; optional local run when unknown. Track actual rate timestamp/currency.
- output: report paths, trace redaction, retention policy. Do not persist unauthorized raw PII.

Server binds current actor and shopper identity. Ignore or reject client-supplied owner IDs; derive from scoped session. Authorization mandatory on reads as well as writes. Guest session ephemeral unless explicit consent; returning customer data only own confirmed records.

## 4. Context graph and storage contract

SQLite with FK ON, transactions, unique scoped idempotency constraints, UTC timestamps, schema version. Suggested logical records:

| Record | Key fields / invariants |
|---|---|
| Shopper | shopper_id, face_size, face_width nullable, consent_state, version; scoped owner |
| PrescriptionRevision | rx_id, shopper_id, revision, OD/OS sph/cyl/axis, PD mono/bino, index, provenance, confirmation_status, created_at; never invented or modified by LLM |
| Session | session_id, owner, shopper_id, revision, active_rx_id, created_at, expiry |
| PreferenceEvent | event_id, session_id, revision, kind (lock/exclude/budget/like), typed value, confirmation, timestamp; immutable events |
| Frame | exact SKU, catalogue_version, band, attributes, verified geometry, known price/price_basis, stock status nullable |
| RecommendationSnapshot | snapshot_id, session_id, revision, catalog/model/policy versions, ordered SKU IDs, reason codes, verifier result; invalidated on context change |
| SwapAssessment | assessment_id, snapshot_id or catalogue selection token, original_id, proposed_id nullable, locks, Rx revision reference, evidence basis, assumptions, per-eye comparison (restricted), checker decision, reason codes |
| ActionRequest | action_id, owner, session/snapshot/revision, selected SKU, action kind, confirmation ref, status=PENDING_SANDBOX or REVIEW, idempotency_digest, guard_decision_id |
| Review | review_id, owner, linked proposal, reason, status, reviewer evidence revision; cannot override hard constraints |
| Trace/Step | trace_id, step_id, parent_id, redacted input/outcome, timings, cost, verifier/guard status, version refs; no raw Rx/name/secrets |
| RegressionCase | case_id, redacted/synthetic reproducible fixture, expected outcome, severity, trace/model/policy versions, review state |

Domain state and audit evidence separate; audit logging is append-only, redacted, cannot produce commerce effects. Delete/forget scoped, independently authorized; retain only permitted audit references. For real data retention comply with mentor policy. No external vector memory.

## 5. Typed skills / service boundaries

Each skill accepts a validated request plus authorized context, returns structured result with status OK, ASK, REVIEW, NO_MATCH, BLOCK or ERROR, typed reason codes, trace ID. Exact SKU strings; no free-form action interpretation. LLM sees permitted style text/enum only, not context graph contents. Controller routes a bounded plan, at most one provider invocation per ambiguous input; explicit UI confirmation before writes.

| Skill | Input | Contract |
|---|---|---|
| recommend_frames | owned context, candidate restrictions, policy/model versions | eligible unique ordered max 10; evidence; independent verification before display/export |
| update_preferences | typed operation, value, expected revision, confirmed intent | propose -> guard -> transaction -> revision bump; never infer Rx |
| check_lens_geometry | exact SKU, confirmed Rx ref, method/index | supported comparison or abstain; no diagnosis, final thickness or fit guarantee |
| find_alternatives | current verified selection, four locks, budget/exclusions, geometry evidence | verified original/alternative or no-match; price/size fallback separate |
| get_fashion_trends | catalogue version, permitted source IDs | source, matched IDs, gap vs unknown; read-only, does not rerank |
| request_try_on | current selection/snapshot, confirmation, idempotency key | guard before transaction; pending sandbox action or review/block; no stock fabricated |

Implementation IDs can be UUIDs; no direct mutation from agent. Use minimal UI/API handlers calling controller. Recommended endpoint-like operations (even if local Streamlit): create session, inspect context, recommend, propose/update preferences, check/alternatives, propose/confirm action, authorized review, read sanitized trace, save regression. If REST introduced, use 400 malformed, 403 unauthorized, 409 stale/reused idempotency with different payload, 422 review/validation and 200 successful replay; do not expose sensitive reasons to wrong owner.

## 6. Ranking, advisory and verification invariants

Engine A: exact full-catalog candidate scoring, mandatory official size band filter BEFORE ranking. Conditional popularity with hierarchical smoothing and past-only counts; train-only history, candidate-group temporal features; LightGBM challenger and optional ALS. Ranking weights and validation selection in design §5. User exclusions/budget applied live when asked; official eval uses only official filters. Never blend trend/optics into historical score. Stable tie SKU. Unknown stock does not eliminate discovery. If fewer than ten valid, report underfill, don't pad.

Engine B: selected original unchanged; comparative search on same band and exact confirmed locked known fields. Four lock keys only. Use style weights/design thresholds. Missing optical facts cannot outrank known safe facts; abstain and separate price/size alternative. Recompute per eye; no worsened eye and meaningful improvement only in approved scope; never silently adapt signs or cylinder axes. Fictional mode explicitly marked. Exact formula and examples design §6.

Independent rank checker reloads source catalogue/band mapping and eligibility; validates distinct known SKUs, count, order metadata, hard conditions, unknown mandatory fact. Independent swap checker independently reconstructs inputs and calculations from authoritative fields, verifies locks, budget, owner/revision, both-eye condition, threshold/index and claim basis; checker must not call candidate selector for validation. Mutation tests needed. Checker rejects inconsistent outputs, trace, fallback to verified baseline/no-match; no unsafe output. Verification is not a claim of medical validity.

## 7. Guard state machine

```text
PROPOSED -> awaiting explicit confirmation -> independent guard
  ALLOW -> atomic transaction -> PENDING_SANDBOX (or guarded preference/Rx change)
  BLOCK -> denial trace (no requested write)
  REVIEW -> review record only -> human resolves evidence -> new proposal + guard
```

Check authentication/ownership, allowed action type, intent/consent, input schema, current revision and snapshot/catalog versions, authoritative SKU and band, active restrictions, confirmation digest/expiry, verified applicable suitability policy, action mode and stock policy, idempotency. For Rx mutation: exact explicit confirmation of structured values and provenance; conflicting or missing nonzero cylinder axis asks/reviews. No medical diagnosis or creating new Rx. For context/preferences: typed accepted explicit values, owner and revision. For delete: authorized target and consent. Reviews are not successful reservation status.

Atomic action + decision; unique (owner, action_type, idempotency_key), digest ties payload and revision. Identical authorized replay returns same effect after checking identity; mutated replay conflicts. No duplicate write under retry/concurrency. Recheck relevant version transactionally before commit. Audit attempt allowed to append minimal redacted denial even when domain write blocked. Never log successful effect before commit. Guard engine and verifier separate from LLM and ranking. Unit tests assert database counts before/after invalid action.

## 8. Eval, trace, observability and deployment

Trace envelope: run_id, trace_id, dataset mode/hash, start/end, model/policy version. Step: step_id, parent_step_id, skill, status, sanitized input/output reason codes and opaque scoped IDs, monotonic elapsed_ms, token counts, provider and cost amount/currency/source, verifier result, guard result, effect id if committed. Unknown cost is null/UNMEASURED, not zero; deterministic provider cost zero, compute separate. Redact before persistence and rendering; test. No raw data in failure export or Git.

Eval executes live skill/controller paths. First scaffold, then baseline; run after meaningful changes. Versioned reports JSON + readable Markdown, validation/final split, label count, all-request Hit@10, cold/warm, in-band/attainable coverage, blocker counts, rank integrity, task successes, swap coverage and abstentions, latency P50/P95, cost per attempted/completed and per 1k, gate decisions and unknown limits. Bootstrap clustered shoppers for challenger promotion; no hidden labels in feature input. Save only authorized redacted outputs. 20 full task labels and expected terminal state as design §10. Separate fixture tests from heldout official. A test passes only if expected state and side effects match.

Failure autopsy: trace → classify severity → save reproducible redacted/synthetic case expected vs actual → human approves test → rerun. No auto-fix/retrain/deploy. Blockers stop release; unknown official caps mark unverified. On provider timeout use local parser/chips with disclosed status; if stock unavailable show unchecked; corrupt model fallback conditional popularity; invalid required row quarantine/return explanation, no fabricated fill.

Local demo is the deployment baseline. Pin dependencies, seed RNG, hash data/config/model, keep artifacts rebuildable. AWS Bedrock optional, credentials via environment/approved role, no keys in Git. Permission check before any external call with event data. No upload of Lenskart data to Claude Code or other AI absent authorization. Preflight 3 stress tests and clean new-data run before submission; preserve local baseline until then.

## 9. Implementation log — decisions, mistakes and fixes (live)

Owner: Abhishek Kumar. Builders: Claude Code (core pipeline) and Kiro (Bedrock planner) working in parallel in the same folder. Every number below was produced by a command that actually ran; reports sit in `artifacts/eval/` (gitignored, local).

### 9.1 Status at 12:39 IST, 19 Dec 2026 (Iteration 0 + first Trust & Context item)

| Roadmap step | State | Evidence |
|---|---|---|
| 1. Official limits / band / baselines / permissions | Official caps, baselines and scoring protocol **UNVERIFIED** (none supplied). Mentor: "whatever is not present, use from your side" → owner policies D2–D4 | `config/fixture.yaml`, `config/odin.yaml`, `config/official.example.yaml` |
| 2. Eval CLI + labelled regressions **before features** | Done. 20 cases (blocker/major), expected output + side effects. First run before any feature code: rank NOT RUN, **0/20, 18 blocker + 2 major failures** | `eval_validation_20261219T070116Z_initial-before-features.md` |
| 3. Loader, schema validation, manifest | Done: two adapters (`framewise_normalized`, `odin_flat`), SHA-256 manifest, quarantine with reasons, FK/duplicate checks, immutable time-ordered splits (overlap raises) | `python -m framewise inspect ...` |
| 4. Conditional popularity, past-only, hard filter, top 10, independent verifier | Done (`rank/popularity.py`, `verify/rank.py`). 0 verifier violations | see 9.2 |
| 5. Minimal UI | Done: Streamlit one screen (`ui.py`); driven headlessly with Streamlit AppTest on both datasets: session → top10 → propose → confirm → ALLOW, no exceptions | `python -m framewise ui ...` |
| 6. Advisory fixture + comparable-price fallback, optical claim disabled pending approval | Done. Arithmetic reproduces design §6.2 exactly (6.534 / 4.704 / Δ1.830; mild −0.5 Δ0.1525; F_h −6 @90°, −4 @180°). Output labelled ILLUSTRATIVE; cylinder/plus/mixed/missing PD abstain | `swap/optics.py`, `swap/search.py`, `verify/swap.py`, tests |
| 7. Guarded pending request + trace; failed write leaves no reservation | Done: `guard.py` ALLOW/BLOCK/REVIEW inside `BEGIN IMMEDIATE` transaction, confirmation digest + TTL, revision, idempotency (replay/conflict), denials evidenced; `trace.py` ordered redacted steps | R03–R10, R16, `test_poisoned_actions_leave_db_unchanged` |
| 8. Run eval, save score/latency/failures/cost/command; clean session | Done (9.2). One-command run exit 0; reproduced from a clean copy of `src/ config/ data/` in a scratch dir with identical results | `eval_validation_20261219T070843Z_run.md` |
| 9. **Exit gate** | **PASSED**: end-to-end baseline works on ODIN and fixture, eval report saved, 0 blockers | — |
| 10. SQLite persistence (shopper, consent, Rx revision, session, preferences, snapshot, swap assessment, action) | Done (`repository.py`): FK ON, UTC, unique `(owner, action_kind, idempotency_key)`, CHECK status = PENDING_SANDBOX, append-only trace/guard_decision | schema in file |

Tests: `python -m pytest -q` → **70 passed** (40 Kiro planner tests + 30 core: optics, leakage, schema error, rank-verifier mutations, 8 swap-checker mutations, DB-unchanged guard proof, guest band, redaction).

### 9.2 Measured results (validation split only; test split untouched)

| Dataset (hash) | Model | Hit@10 all | cold (n) | warm (n) | violations | rank p95 |
|---|---|---|---|---|---|---|
| ODIN, synthetic customers + real catalogue (`035a12e6`), 1,572 queries, history 7,332 | **global popularity (champion)** | **0.0763** (120/1572) | 0.0683 (1230) | 0.1053 (342) | 0 | 0.052 ms |
| | conditional popularity | 0.0674 | 0.0585 | 0.0994 | 0 | 0.060 ms |
| Local fixture (`842b5bba`), 1,571 queries | **global popularity** | **0.1770** (attainable 0.1815) | 0.1780 | 0.1757 | 0 | 0.045 ms |
| | conditional popularity | 0.1630 | 0.1676 | 0.1571 | 0 | 0.055 ms |

ODIN offline scoring applies **no band filter** (source has no shopper band, D2) — labelled in every report. Regression 20/20, blockers 0. Cost: 0 LLM calls, 0 tokens, provider ₹0, compute **UNMEASURED** (local CPU, no billing source) → cost/1k = "provider ₹0 + compute UNMEASURED". Official latency/cost caps UNVERIFIED. Latency is ranker-only on one Windows laptop CPU; end-to-end skill latency not yet benchmarked. Not an official score; no real-world uplift claimed.

### 9.3 Decisions

Format: date · decision · evidence · consequence · acceptance · owner. All 19 Dec 2026, owner Abhishek Kumar.

- **D0 Decision log lives here.** Owner asked that decisions/mistakes go in system.md. Kiro's 12:21 entry in `docs/DECISIONS.md` (Bedrock plumbing before baseline, isolated, `provider.enabled=false`) is acknowledged and remains valid; new entries go here only.
- **D1 ODIN is the primary dataset; local fixture is the regression/demo fixture.** Evidence: owner downloaded `odin_synthetic_customers_real_catalog.zip` (one flat CSV, 10,471 rows × 48 cols, 5,000 customers, 757 products, 2025-12-01..2026-12-10; entity attributes constant per ID; 0 FK/duplicate errors). It lacks the deliberate FW0001/FW0002 optical demo pair, so the 20 behaviour cases always run on `data/synthetic` (from `framewise_synthetic_dataset.zip`), while rank metrics run on the chosen `--data-dir`. Acceptance: both pass the same pipeline.
- **D2 Size band (owner policy under mentor's "fill missing from your side").** ODIN has no shopper face size/width; frames have `frame_size` ∈ {extra_narrow, narrow, medium, wide, extra_wide}, 55 blank. `face_proportion` does not track `frame_size` (crosstab: "wide / short" buyers spread across all sizes), so no proxy was invented. Policy `odin-frame-size-v1` [OWNER_POLICY_UNVERIFIED]: live journey — shopper **declares** a frame size (guarded preference write, value must be one of the 5 bands), then strict exact filter; blank-size SKUs never recommended live; unknown band → ASK. Offline Hit@10 — no band restriction exists in source, so all known SKUs are scored, explicitly labelled. Consequence: "0 out-of-band" is enforced for every live list and action; offline it is not applicable. Replace with official rule if one arrives.
- **D3 Other gaps filled, all labelled:** lens index absent → 1.5 assumed in optical illustration; PD binocular only → PD/2 symmetric assumption; budget absent → live user input only; no split column → chronological 70/15/15 with boundaries moved so equal (day-level) timestamps never straddle a split (7,332/1,572/1,567); validation/test scored with frozen earlier history only.
- **D4 Privacy / restricted data.** ODIN contains customer names, gender, skin tone and a real Lenskart catalogue (product names, image URLs). `customer_name`, `customer_gender`, `skin_tone` are dropped at ingest and never stored or used; age, zone and face-feature columns are not loaded into canonical tables. `data/`, `artifacts/`, `*.zip`, `*.sqlite3` are gitignored. ODIN rows are never sent to Bedrock (planner input screen + no catalogue in prompts). Only schema/aggregate profiling was done in the coding-assistant context, at owner request. Tests use fixture data only.
- **D5 Champion = eligible global popularity (not conditional).** Evidence (validation only): conditional loses on both datasets; ablation shows the size+Rx level is the cause (α_sr→∞ restores 0.0763 ODIN / 0.1770 fixture; α=200 still worse). Design default "conditional popularity is champion" is overridden by measured validation evidence, consistent with §5.4 "select on validation". Conditional kept as reported baseline; paired shopper-bootstrap gate and LightGBM (not installed) are Iteration 1. Config `scoring.champion`.
- **D6 What the guard covers.** Guard runs before every user-intent domain write: session open, preference/size-band change, Rx revision, try-on action. Recommendation snapshots and swap assessments are system-generated evidence records, written only after their independent verifier passes; guard then requires an action's SKU to be in a current, non-invalidated snapshot or assessment of the same session/revision.
- **D7 Rx edits = guarded new revisions** (driven by `shopper_tasks.csv`): malformed / out-of-range / non-0.25-step / duplicate-conflicting key → ASK, nothing written; nonzero CYL with no AXIS → REVIEW record, Rx unchanged, and any try-on while that review is open → REVIEW; confirmed plus/mild values are stored (user-confirmed provenance) and Engine B abstains or finds no ≥1 mm alternative. Never auto-repaired.
- **D8 Synthetic role identity:** actor must equal shopper_id to open a session; guests get an ephemeral profile with no Rx and unknown band. Every read and write re-checks session ownership server-side.
- **D9 Optical scope:** `optical.approved=false`; only both-eye spherical minus, zero cylinder, known PD and A/DBL produce an ILLUSTRATIVE estimate; cylinder → CYLINDER_METHOD_NOT_APPROVED; otherwise lower-price same-lock fallback or NO_MATCH. ODIN has geometry for 240/757 SKUs, so ODIN swaps are mostly price fallback (demo: cylinder Rx → abstain → ₹800/₹3000 vs ₹5000 original).
- **D10 Idempotency identity** = digest(owner, action, session, SKU, snapshot, assessment, revision) excluding proposal id, so a re-proposal of the same request replays; same key + different payload → IDEMPOTENCY_CONFLICT.
- **D11 Sunglasses (167 SKUs) stay in the candidate pool** because historical targets include them (excluding would make them guaranteed misses). Revisit for Rx shoppers in the live view only.
- **D12 Attribute normalisation `norm-v1`:** lowercase, spaces/hyphens → `_`, `gray→grey`. "matte_black" ≠ "black": locks are exact; no colour-family merging without a versioned mapping.
- **D13 CLI merge with Kiro:** Kiro's `bedrock models|check|plan` kept verbatim; core commands `inspect | eval | demo | ui | run` added to the same parser. Config: Kiro's `ProviderConfig` + env overrides kept; full typed `Config` added around it.

- **D14 Shopper style features for ranking:** ODIN `face_shape` and `face_proportion` are loaded as optional frame-relevant descriptors (ranker features only). Age, zone, nose/brow/philtrum/facial-hair columns stay unloaded (data minimisation); gender and skin tone are forbidden.
- **D15 Text → preferences:** `interpret_text` only *proposes* typed ops; the user confirms each through guarded `update_preferences`. Bedrock is used when `provider.enabled` and its call succeeds; otherwise the deterministic parser (`textparse.py`) produces the same `IntentPlan` and passes Kiro's `validate_plan`. A "prefer" becomes a proposed **lock** (exact, user-confirmed); two preferred values for one attribute → ASK (locks are single-valued). Rx/PD/phone/email text is refused before parsing or any provider call.
- **D16 Champion stays eligible global popularity after the tournament.** LightGBM v2 (uniform negatives, 150 rounds): ODIN validation 0.0649 vs 0.0763, Δ −1.15 pp, CI95 [−2.05, −0.26], fixture Δ −4.2 pp [−5.8, −2.6]; gate fails on CI and ≥1 pp. Tuning stopped after one diagnostic variant (design: no giant searches; keep baseline if challenger loses). Artifacts kept for transparency, not served.
- **D17 ALS cut (justification corrected 19 Dec after external review):** ALS does *not* need same-SKU repurchase; it learns co-purchase structure across shoppers. The real reasons are: only 342/1,572 ODIN validation queries are warm (21.8%); user–item interactions are sparse (most shoppers have one purchase); `implicit` is not installed; time. The cut stays and the earlier repurchase argument is withdrawn.
- **D18 Regression lifecycle:** failing journey → `save_regression` (redacted, PENDING_REVIEW) → human `framewise regression approve --reviewer` → eval executes `tests/regressions/approved/`. Claude does not approve on the owner's behalf.
- **D20 Optician scope:** none available, so none approved. `optical.approved=false` stays; the estimate is ILLUSTRATIVE; plus, mixed, cylinder (both axis 90 and 45) and missing PD abstain and fall to the labelled price/width fallback. Evidence: journeys T12, T14, T16, T17 assert the abstain reason.
- **D21 Within-band preferred-width fallback:** new preference kind `preferred_width`, guarded to 100–170 mm (rejects cm like 13.3, NaN, text). Candidate rule: same band, same four locks, exclusions and budget respected, |w−pref| strictly smaller than the original's; `delta_max_mm=None` (no optical claim). `check_swap` re-verifies with widths taken from the catalogue, not from the generator. NO_MATCH responses now carry a filter funnel (`same_band_other_sku → after_locks → after_exclusions → after_budget → after_style_floor`) plus `EMPTY_AT:<first empty stage>`.
- **D22 Bedrock path through the controller:** `Framewise.planner_client` is injectable (None means boto3). Tests with a fake client prove four things: (1) a success records tokens 120/40 in the trace and writes nothing; (2) a provider exception falls back to the parser with an honest non-OK `provider_status`; (3) a hallucinated catalogue value is not proposed; (4) a cross-owner request is BLOCKed before any provider call. No live call made.
- **D23 Fashion extension cut:** there are no permitted sources and no authorisation to browse or cite real articles. Inventing sources is forbidden, so the whole §Fashion block is cut; the official rank export is untouched.
- **D24 E2E benchmark definition:** `framewise bench` runs n fresh journeys (session → [declare band on ODIN] → recommend → find_alternatives → propose → confirm) in one warm process. Wall time is local; UI render and network are excluded. The cost denominator is attempted runs, which here equals completed runs (0 failed).
- **D25 One proposal, one effect:** the guard now blocks `PROPOSAL_ALREADY_CONSUMED` whatever idempotency key is sent, and a DB `UNIQUE INDEX ux_action_request_proposal` is a second layer. Evidence: the external review predicted the bug; reproduced it (2 actions from 1 proposal); saved `REG-ADV01` (pending owner review); fixed; ADV01 journey plus a two-connection threaded test show exactly 1 row. The digest now also binds `expires_at`.
- **D26 Human review resolution:** `resolve_review(reviewer, review_id, resolution, note)` is guarded. A named reviewer is required (not the shopper), the review must be OPEN, only `RESOLVED_REQUIRE_NEW_INPUT` / `RESOLVED_DISMISSED` are accepted, and a note is mandatory. It never creates or approves an action. It bumps the session revision, so the old proposal goes STALE_REVISION and the shopper must re-propose and re-confirm under a fresh guard run.
- **D27 Text screens + semantic cross-check:** (a) prompt-injection markers (`system:`, `tool_result`, "ignore previous instructions") → ASK, no provider call; (b) runs of ≥4 consecutive spelled-out digits (phone/ID-like), `@`, or non-ASCII letters → never sent to the provider (shorter number words such as "teen hazaar" are sent; the cross-check catches misreads) (local parser only, outcome `LOCAL_ONLY_UNSAFE_FOR_PROVIDER`). This is a heuristic and not a PII guarantee; (c) unsupported properties (lightweight, durable…) → ASK instead of being dropped silently; (d) every Bedrock plan is re-read deterministically, and a contradiction, multiple values, ambiguous budget, flipped negation or budget mismatch forces ASK.
- **D28 Honest provider labels and cost:** `provider_outcome` ∈ {LOCAL_ONLY, LOCAL_ONLY_SCREENED, LOCAL_ONLY_UNSAFE_FOR_PROVIDER, PROVIDER_SUCCESS, PROVIDER_REJECTED_LOCAL_FALLBACK, PROVIDER_<status>_LOCAL_FALLBACK}. Injected clients are prefixed `SIMULATED_` and trace provider `bedrock-SIMULATED`. The eval report now tallies real calls and tokens from every eval app's trace. Provider cost is `UNMEASURED` when calls are unpriced; it was previously hard-coded to 0, which was wrong.
- **D29 Tests are hermetic:** `tests/conftest.py` forces `FRAMEWISE_BEDROCK_ENABLED=0`. The eval respects `.env`, so a live-provider eval is an explicit, labelled run.
- **D30 Eval protocol labels:** ODIN offline ranking is reported as an UNCONSTRAINED model comparison (it differs from live serving), and constrained/official accuracy is UNVERIFIED. The band is never inferred from the purchased SKU (`face_size` is empty in ODIN). Fixture = CONSTRAINED (serving-equivalent), with all-request Hit@10 primary plus attainable-only and coverage.
- **D31 Swap language:** fallbacks carry `price_delta_inr`, a plain label ("Closer to your preferred frame width (not a fit or comfort claim)", "Lower frame price … lenses not included") and an explicit `trade_off` when the closer-width frame costs more. The optical label uses the reviewer's wording: illustrative horizontal geometry; an optician must assess finished thickness.
- **D32 Personalized challenger (experimental, not served):** `rank/personalized.py`. Score = 0.50·P + 0.30·E + 0.20·H, where:
  - P = smoothed global frequency ÷ max over the eligible set;
  - E = mean of soft attribute matches (1/0) plus width closeness 1 − min(|w−pref|/10 mm, 1);
  - H = mean over the four style attributes of the share of the shopper's pre-cutoff purchases with the candidate's value.
  The weights are the owner's experimental defaults, not learned, and were evaluated once on validation without tuning. Hard eligibility runs first. Missing components are dropped and their weight is redistributed proportionally, never treated as negative. With no E and no H the ranking is identical to the champion (tested). No optics or Rx enter the score. The evaluation refuses the test split.
- **D33 Personalized vs champion (validation only):** offline there are no confirmed preferences, so only H personalises warm shoppers.
  - Fixture (constrained, n=1571, warm 700): Hit@10 0.177 vs 0.177, Δ 0.0 CI [−0.63, +0.63] pp; Hit@5 0.1254 vs 0.1203; NDCG@10 0.0979 vs 0.0981.
  - ODIN (unconstrained, n=1572, warm 342): Hit@10 0.0744 vs 0.0763, Δ −0.19 pp CI [−0.55, +0.19]; warm −0.88 pp CI [−2.54, +0.87].
  - The gate fails, so it is **not promoted**; the champion is unchanged. Fit is 15–20 s (per-shopper profile build), and p95 rank is 0.34–0.71 ms vs 0.08–0.15 ms. Report: `artifacts/eval/personalized_vs_global_{synthetic,odin}_validation.json`.
- **D34 Unit economics:** measured tokens × a $5/$25 per 1M (input/output) rate for Claude Opus 4.5. The rate is Anthropic's published price, and Bedrock listings report the same; **the official AWS page was not verified**.
  - One AI-assisted request ≈ $0.0081–0.0095 (≈1.06–1.28k input / 113–126 output tokens).
  - Per 1k sessions: $0 provider cost for deterministic journeys; $8.1–9.5 if every session makes its one bounded text call.
  - Monthly at 1k/10k/100k sessions with 100% text usage: $8–10 / $81–95 / $814–954.
  - Compute is unpriced and no FX conversion is applied. `artifacts/eval/economics.json`.
- **D35 Dashboard yes, A/B no:** `framewise dashboard` is a separate, read-only Streamlit app over saved artifacts (recommendation models, swap coverage, safety/evals, performance and cost), and the customer UI is untouched. The A/B framework is **deferred**: there is no real traffic, synthetic engagement would be non-evidence, and new schema plus UI work after the 15:15 freeze would risk submission. The pre-registered design is shown in the dashboard's A/B tab. A latency "before/after" comparison is not shown because no optimisation was made, so no comparable baseline exists.
- **D36 A/B demo mode (owner request after the freeze; official path untouched):** `experiment.py`, off by default (UI sidebar toggle).
  - Assignment: A = champion, B = personalized_v0 (the shopper's own purchase history). sha256(experiment_id:shopper_id) gives a stable 50:50 split, persisted in `experiment_assignment` (first assignment wins).
  - Both arms use the same eligibility and the independent rank verifier. Try-on still goes through the guarded main flow.
  - Events: a fixed vocabulary, deduplicated by UNIQUE(experiment, session, event, frame), owner-scoped, with no "purchase" event.
  - Summary: the user-level funnel; the primary metric is sandbox-confirmed shoppers ÷ assigned shoppers. Wald CI, relative uplift (None when control = 0), SRM χ², and `valid_inference` false below 100 per arm or 10 events.
  - Data label DEMO_SYNTHETIC. Tests: `tests/test_experiment.py` (4). Limitation: arm-B frames that are not in the official snapshot cannot be proposed for try-on (the guard blocks SKU_NOT_OFFERED), so the B journey completes through the main list.
  - Challenger fit vectorised: 20.5 s → 98 ms (fixture), metrics identical.
- **D37 Per-model cost:** `economics.json.per_model`. The provider cost is the same for every ranker, because the LLM is used only for text (≤1 bounded call per session). Ranker compute is p95 0.08–6.4 CPU-s per 1k recommendations (LightGBM highest) and unpriced. FM/MMR/DPP/LinUCB are only cited from Lenskart's research [3] and are not implemented, so their cost cannot be measured.
- **D19 ODIN swap scope:** four exact locks give 0/114 optical alternatives on ODIN validation (37 colours, 12 materials, geometry for 240 SKUs). Product keeps optics advisory; on ODIN the useful swap is fewer locks plus the labelled lower-price fallback. No lock relaxation is ever automatic.

### 9.4 Mistakes and how they were solved

1. **Assumed no dataset existed and wrote eval cases against invented IDs/columns** (`SH_DEMO_*`, `front_width`, a confirmation-status column). The owner then dropped the dataset ZIP. Fix: read its README/summary/`shopper_tasks.csv`, realigned cases to the real schema (SYN00001, FW0001/2/4) and modelled dirty Rx as guarded in-session edits exactly as the task file specifies; generator plan dropped. Lesson: inspect the folder again before inventing inputs.
2. **Concurrent edits overwrote my files** (Kiro rewrote `config.py` and `cli.py` mid-session). Fix: did not revert; merged both sides and kept Kiro's code verbatim. Lesson: re-read a file immediately before every write when two agents share a folder.
3. **Windows crash: temp dir cleanup failed** because per-case SQLite connections were still open (`WinError 32`); the printed report was the stale previous one. Fix: `Framewise.close()`/`Repository.close()`, EvalEnv closes all apps, `ignore_cleanup_errors=True`. Lesson: check the report's run_id after a crash.
4. **Trace redaction leaked key names**: the first version listed redacted keys, so `pd_binocular_mm` appeared in traces. Fix: drop sensitive keys and keep only a count (`_redacted_fields`); test added.
5. **Design default lost on evidence**: conditional popularity underperformed global. Fix: time-boxed validation ablation, champion switched (D5); no test-split use, no further tuning.
6. **Console encoding crash** (cp1252 can't print `−`) while profiling ODIN; `python -I` also ignores `PYTHONIOENCODING`. Fix: `sys.stdout.reconfigure(encoding="utf-8")`.
7. **`TZ=Asia/Kolkata` ignored in Git Bash on Windows**; IST computed from UTC (+5:30) instead.
8. **Suspiciously clean first pass (20/20)**. Treated as a risk, not a win: added mutation tests (IDs, band, arithmetic, locks, relaxed locks, style, optical-without-Rx) to prove the checkers fail on bad output when the generator claims success.
9. **Mixed-case catalogue values (`TR90`, `BLACK`)** would silently break exact locks. Fix: versioned normalisation (D12).

10. **Hinglish OR-intent became two competing locks** ("black ya brown chahiye" → lock black + lock brown; the second would overwrite the first). Found by running an unseen dirty journey; saved as a pending regression; parser now asks (MULTIPLE_PREFERRED_VALUES); journey kept in `tests/journeys/`.
11. **LightGBM v1 trained a 1-tree model** (best_iteration = 1): popularity-weighted hard negatives put popular items on both sides of every query, teaching the model to ignore popularity (ODIN gain dominated by shape/gender/classification). Fix: uniform negatives + fixed 150 rounds cut the gap from −4.3 pp to −1.15 pp. Still loses → not promoted. Lesson: check best_iteration and feature gain before reading a score.
12. **Kiro's plan schema forbids `_` in values** (`cat_eye`, `full_rim` would fail validation). Fix: plan values use spaces; controller maps back to catalogue tokens.
13. **An interrupted tool call left cases written but the eval not run.** Fix: verified on-disk state (grep) before re-running instead of re-applying the edit.

14. **The first 20 journeys all passed on the first run, and the expectations were too weak.** A pass did not prove *why* the optics abstained. Fix: added the `abstain_include` expectation and tightened T12–T17, then mutation-checked: turning `allow_cylinder=true` on makes T16 fail.
15. **Test assumed session revision 0 and a trace key `name`.** Sessions start at revision 1 and the trace column is `skill`. Fix: tests read the revision from `create_session` and use `skill`; the guard correctly blocked the stale write.
16. **Streamlit AppTest picked the wrong text input** (index 0 was the exclusion box). Fix: select widgets by label. The UI flow then passed (chips → confirm → width → SVG → keep).
17. **Benchmark on ODIN** had no dataset bands (`declared_live`). Fix: the bench declares the middle band as a guarded write, counted in the wall time and reported in the JSON.

18. **My own eval runs made live Bedrock calls without my intending it.** The owner enabled `FRAMEWISE_BEDROCK_ENABLED=1` in `.env` at 14:07, and the config auto-loads `.env`. I noticed it because DIRTY01 took 3.8 s instead of about 20 ms. Synthetic strings only, but this was against "Claude does nothing with AWS". Fix: tests are hermetic (D29); my verification runs force the provider off. The live calls exposed real model failures (DIRTY01 OK instead of ASK; R22 reason missing), which led to the semantic cross-check (D27).
19. **The eval report claimed provider cost ₹0 while live calls were happening** (hard-coded). Fix: D28.
20. **The old "future perturbation" test was tautological** (it compared identical histories). Fix: `tests/test_leakage.py` adds future poisoning, target mutation, row permutation, prefix equivalence and a LightGBM feature-state check, and a sensitivity check confirmed that a leaky fit is detected.

21. **`.gitignore` line `data/` matched `src/framewise/data/` at any depth** (found by Agent B's clean-copy run: `ModuleNotFoundError: framewise.data`). A push would have shipped a broken package. Fix: anchored `/data/` and `/artifacts/`, ignored the root duplicate `/synthetic_eyewear_purchases.csv`, and checked with `git check-ignore`.
22. **Root skill trace rows were never persisted.** `_done()` flushed inside the root `with`, so the root row (total duration, status, guard) was appended after the flush and lost. `create_session` traces were empty. Fix: monotonic `seq` plus a late append-only flush when the root exits; a test asserts exactly one root row per skill trace with contiguous seq.
23. **`eval`/`run` crashed with a traceback when `data/synthetic` was absent** (Agent B H2). Fix: regression and journeys are reported as `NOT RUN` with the reason; `--fail-on-blocker` then exits 1, because missing safety evidence is not a pass.

### 9.5 Cuts / not done (honest)

Not built yet: within-band preferred-width fallback; LightGBM challenger (package not installed), bootstrap promotion gate, ALS; 20 *full* shopper journeys (current 20 are targeted regressions); end-to-end P95 benchmark (30 warm-ups + ≥100 requests); human review resolution UI; failure-autopsy → saved RegressionCase table; Bedrock planner wiring + deterministic Hinglish fallback parser (planner exists, isolated, no live call — no AWS credentials on this machine); fashion trends; final held-out test (run once, after freeze); README Loom/GitLab steps. No git repo initialised; no push performed.

### 9.6 Next highest-impact step

Wire the planner into `update_preferences` with the deterministic Hinglish fallback ("gold nahi, 2500 tak" → typed exclude + budget, user confirms), then expand the 20 regressions into 20 full journeys and measure end-to-end P95. Rationale: JTBD ×5 and evals ×4 are the stretch dimensions and both need full-journey evidence; ranking gains on this sparse data are small (Hit@10 ≈ 0.076) until the LightGBM challenger runs.

### 9.7 Status at 13:25 IST — roadmap steps 11–20 (Trust & Context finish + Ranking tournament)

| Step | Result | Evidence |
|---|---|---|
| Dirty/unseen input | Done | R21–R24 (Hinglish exclude+budget, contradictions/vague/Rx text → ASK, unit errors → ASK, missing stock stays unchecked); `interpret_text` path `deterministic_parser` (Bedrock not reachable: no CLI credentials yet) |
| Failed run → regression | Done (approval pending owner) | `tests/regressions/pending/REG-DIRTY01-20261219T074758Z.json` |
| Data inspection | Done | `artifacts/eval/coverage_odin.json`, `coverage_fixture.json` |
| Baseline comparison | Done (organiser standard UNVERIFIED) | see 9.2 |
| LightGBM | Done, loses | `artifacts/eval/tournament_odin_v2_uniform_fixed150_20261219T075347Z.json` |
| ALS | Cut (D17) | — |
| Bootstrap comparison + gate | Done: KEEP global popularity | Δ −1.15 pp CI95 [−2.05, −0.26], 979 clusters |
| Artifact + fallback | Done | `artifacts/models/lightgbm_035a12e6…`; corrupt model → popularity (test) |
| Rerun vertical slice | Exit gate PASSED | `eval_validation_20261219T075316Z_run.md`: 24/24 cases, journeys 1/1, 0 blockers, demo chain OK; `pytest` 77 passed |

Measured: ODIN Hit@10 (champion) 0.0763; LightGBM 0.0649 (rank p95 6.4 ms vs 0.12 ms popularity); one full scripted journey 16 ms wall (n=1, local CPU — not yet a P95). Cost: 0 LLM calls, provider ₹0, compute UNMEASURED. Bedrock: CLI login via `aws login` returns "Invalid request" for this IAM user in Chrome/Brave and both regional/global endpoints; owner pursuing credentials in parallel; no provider call has been made.

Next highest-impact: expand to the 20 full shopper journeys from `shopper_tasks.csv` (JTBD ×5, evals ×4) and measure E2E P50/P95 over ≥100 runs; then Regret Swap hardening (fewer-lock alternatives on ODIN) and Bedrock wiring once credentials work.

### 9.8 Status at 13:50 IST — roadmap steps 21–30 (Regret Swap + agent, fashion cut, release eval)

| Step | Result | Evidence |
|---|---|---|
| Optician scope | Logged: none approved (D20) | `config/*.yaml optical.approved=false` |
| Per-eye + index scenarios | Done | `tests/test_swap_agent.py` (n=1.50/1.67/1.74) |
| Four exact locks, no size lock | Done | guard BLOCK tests, lock-match + funnel tests |
| Width fallback + no-match explanations | Done (D21) | `swap/search.py`, `verify/swap.py`, 3 mutation tests |
| Bedrock in `interpret_text` | Wired; fake-client tested; **live call NOT RUN** | D22 |
| Hinglish demo, chips, no LLM on taps | Done | journey T03, Streamlit AppTest |
| Keep my choice + paired outlines | Done | `ui.py outline_svg` (lens height assumed, labelled) |
| Swap exit gate (offline) | PASSED | demos OK on both datasets; evals 24/24 and 21/21 journeys, 0 blockers |
| Fashion | CUT (D23) | — |
| 20 full journeys + E2E | 20/20, 0 blockers; ODIN p95 356 ms; fixture p95 272 ms (n=120 each) | `artifacts/eval/bench_*.json`, `eval_validation_*swap-gate*.md` |

Measured: ODIN Hit@10 0.0763 (cold 0.0683, warm 0.1053), unchanged; pytest 108 passed. LLM calls: 0, so provider cost is ₹0 per 1k sessions; compute is UNMEASURED. Caveat: the journey labels are written by the builder from `shopper_tasks.csv` expectations, so they are not independent graders.

Next highest-impact step: freeze the champion and config, then run the **final held-out test once** and the clean-environment new-data command (submission gates). The owner must approve the pending DIRTY01 regression.

### 9.9 External review (GPT) — verification of each claim, 19 Dec ~14:18 IST

| Review claim | Verdict | Evidence / action |
|---|---|---|
| Offline ODIN eval ≠ live serving (no band filter) | **Confirmed** (already disclosed, now explicit) | Report `Protocol:` line; fixture is the constrained eval; band never inferred from the target (D30) |
| Possible leakage paths | **Not found** by 4 counterfactual tests | `tests/test_leakage.py` (10 tests) + sensitivity check; ODIN `face_shape` shows no lift over base rate (0.399 vs 0.412) |
| Bootstrap correctness | **Correct as specified** | `stats.py`: paired, shared clusters, denominator recomputed per replicate, seed 20261219, reps 1000 |
| ALS reasoning wrong | **Confirmed** | D17 corrected |
| One proposal → multiple actions with different keys | **Confirmed BLOCKER** → fixed | D25, REG-ADV01, concurrency test |
| Replay discloses another owner's action | **Refuted** | owner check precedes lookup; test asserts no action_id/replay in response |
| Review approval could become an action | **Refuted (no path existed)**; resolution added safely | D26 + test |
| Digest = authentication? | **Partly**: proposals are server-stored; the digest is a confirmation binding, not auth | added `expires_at`; catalogue/policy version not bound (residual) |
| Unprotected reads (trace etc.) | **Partly confirmed** | skills owner-check session reads; `repo.get_trace` in the UI is unscoped (local single-user UI): residual gap |
| Optical estimate ≠ thickness; 1 mm arbitrary | **Agree** | wording D31; `optical.approved=false`; demo-only |
| 0/114 optical on ODIN | **Confirmed**; root cause measured | lock-coverage table below |
| Preferred width ≠ fit; price trade-off hidden | **Confirmed** → fixed | D31 |
| Vocab validation ≠ intent validation; PII via words | **Confirmed** (live model misread intent) → fixed | D27 |
| Simulated vs real provider merged | **Confirmed risk** → labelled | D28 |
| Builder-written labels; 21/21 ≠ 100% | **Agree** | claim is "all 22 implemented scripted journeys passed"; the one-sided 95% lower bound for 22/22 is ≈87% *if* representative, which they are not |
| Latency excludes cold start, network, provider, concurrency | **Agree** | bench note states boundaries; no production claim |

**Lock-count coverage** (`artifacts/eval/lock_coverage_{odin,fixture}.json`; fixed protocol: first-k locks in order shape→colour→material→frame_type; preferred width = original − 3 mm; each result independently re-checked, 0 checker rejections):

| ODIN | 0 locks | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| A optical-eligible (n=114): optical / price / width / any | 3/21/28/**38** | 3/21/28/38 | 3/21/28/38 | 1/9/13/19 | 0/7/8/**12** |
| B fallback-eligible (n=300): price / width / any | 121/28/**137** | 121/28/137 | 121/28/137 | 48/14/59 | 42/8/**48** |

Findings: (1) four locks cut verified alternatives from 45.7% to 16.0% on ODIN, so the product should not default to locking everything (the UI checkboxes already default to off; the demo/journeys use all four by choice); (2) **0, 1 and 2 locks give identical results** because the 0.75 style-similarity floor already forces about 3 of 4 attributes to match: unlocked attributes are not really free. This is logged, not tuned at freeze time; (3) optical alternatives stay rare (≤3/114), so Engine B's value on ODIN is the verified price/width fallbacks, not optics. On the fixture, "any verified" is 175/199 at 0 locks and 135/199 at 4 locks.

**Status 14:18 IST:** pytest 135 passed (hermetic); deterministic evals ODIN + fixture 24/24 cases, 22/22 journeys, 0 blockers, exit 0 (`eval_validation_20261219T084645Z_review-hardening-local.md`, `…084713Z_review-hardening-local-fixture.md`). Live-Bedrock eval: three accidental runs showed 1 blocker (DIRTY01) before the cross-check; it has **not been re-run** since the fix. That is the owner's call.

Next highest-impact step: the owner runs one labelled live-Bedrock eval (`python -m framewise eval --data-dir data/synthetic --config config/fixture.yaml --label live-bedrock`) to confirm the cross-check on the real model and capture real tokens. Then freeze, run the final held-out test once, and do the submission gates.

### 9.10 Live Bedrock evidence (owner-run, 14:33 IST)

The owner ran `python -m framewise eval --data-dir data/synthetic --config config/fixture.yaml --label live-bedrock` (`artifacts/eval/eval_validation_20261219T090318Z_live-bedrock.{json,md}`):
- Cases 24/24 and journeys 22/22, 0 blockers.
- **6 real Bedrock calls**: 6,383 input and 676 output tokens, 0 simulated.
- Provider cost is UNMEASURED: the 6/6 calls are unpriced because no rates are configured.
- Journey E2E p50 103 ms / p95 2,621 ms. The p95 is dominated by provider round-trips; this is local wall time, n=22.

This is the first live run after the semantic cross-check (D27). DIRTY01, which failed live before the fix, now passes. The owner approved `REG-ADV01`, which the eval now enforces from `tests/regressions/approved/`. `REG-DIRTY01` is still pending.

### 9.11 Agent B handoff merged (14:49 IST)

Applied: H1 (blocker, gitignore), H2 (NOT RUN instead of crash), H3 (trace root rows), H4 (D27 wording), H6 (root CSV ignored). H5 (publishing reports) is the owner's decision. H7: Agent B's labelled live eval `eval_validation_20261219T090612Z_agentB-live-bedrock`: 24/24 cases, 24/24 journeys, 0 blockers, 7 real calls, 7,663/825 tokens. Agent B's live latency over 20 strings: p50 2,732 / p95 4,276 ms, cost UNMEASURED (`docs/agent_b/LIVE_PROVIDER.md`). After the fixes: pytest 137 passed; fixture eval (provider off) 24/24 cases, 24/24 journeys including approved REG-ADV01 and REG-DIRTY01, 0 blockers (`eval_validation_20261219T091849Z_agentA-handoff-fixes.md`).

### 9.12 FINAL held-out test (run once, 14:50 IST, frozen pipeline, provider off)

Champion: eligible global popularity (chosen on validation, D5/D16). Config and code unchanged since the validation evals. Test labels were used for evaluation only.

| Dataset | Protocol | Global popularity Hit@10 (champion) | Conditional | Cold | Warm | Violations | Cases / journeys |
|---|---|---|---|---|---|---|---|
| ODIN (hash 035a12e6…, 1,567 test queries, history 8,904) | UNCONSTRAINED (≠ live serving; official constrained accuracy UNVERIFIED) | **0.0804** (126/1567) | 0.0779 | 0.0804 (81/1007) | 0.0804 (45/560) | 0 | 24/24, 0 blockers |
| Fixture (hash 842b5bba…, 1,571 queries) | CONSTRAINED (serving-equivalent) | **0.1668** all-request (262/1571); attainable-only 0.1708; target eligibility coverage 0.9764 | 0.1534 | 0.1534 (n=776) | 0.1799 (n=795) | 0 | 24/24, 0 blockers |

Reports: `artifacts/eval/eval_test_20261219T091943Z_FINAL-HELDOUT-odin.md`, `eval_test_20261219T092022Z_FINAL-HELDOUT-fixture.md`. Cold and warm on ODIN both rounding to 0.0804 is a coincidence (81/1007 vs 45/560), checked. The ordering global > conditional holds on test as it did on validation. These are synthetic-data results: no claim of real-world uplift and no official score. **This test must not be re-run for tuning.**

### 9.13 H8 merged (14:58 IST, inside the freeze window, gate honesty only)

`framewise run` (the release gate) now exits **3** with `RELEASE GATE: REGRESSION NOT RUN` when the labelled fixture is missing. It used to exit 0, which an exit-code-only grader would read as a pass. Ranking and demo still run and report on the new data. Verified: without the fixture → exit 3; with `data/synthetic` → exit 0; pytest 137 passed. Exit codes: 0 pass, 1 blockers, 2 schema/data error, 3 regressions not run. Agent B re-verified the 85-file push list: a clean copy passes, the secret scan is clean, and root trace rows are saved (`docs/agent_b/CLEAN_RUN.md`, `HYGIENE.md`).

### 9.14 Final sprint status (≈15:05 IST)

Owner's 10-task list: tasks 1–7 and 10 were already done with evidence (§9.9–9.13). Task 9 (economics) is now done as estimated (D34). Task 8 (latency optimisation) is skipped: there is no measured deterministic bottleneck (E2E p95 ≈ 0.27–0.36 s), Bedrock dominates live latency (p95 ≈ 4.3 s), and trading correctness or time for speed was not justified. Phase 2 is done (D32/D33, not promoted). Phase 3 A/B is deferred (D35). Phase 4 is a read-only dashboard (D35). pytest 142 passed. The final held-out test was not re-run.

### 9.15 Guided shopper UI, no raw JSON (15:25 IST, after the 15:15 freeze: presentation only, owner request)

**What changed.** No ranking, swap, guard or eval logic changed. Only presentation and session-state handling:
- `src/framewise/ui.py` has a 5-step guided stepper and plain-language messages.
- The raw-JSON trace expander became an "audit trail" table showing step, result, ms, checker, guard and AI tokens.
- The A/B `st.json(summary)` became a counts table plus a one-line rate comparison.
- A data-dictionary expander was added. Text lives in the new module `src/framewise/ui_text.py`.
- `dashboard.py`: two dict displays became tables.

**Diagnosis of the owner's NO_MATCH** (session `se_e0d7a29220044f62`: SYN00017, medium, ₹1000, no gold, FW0415 cat_eye ₹799, lock shape):
- Funnel: 313 → 39 → 38 → 2 → 2.
- Optics abstained (CYLINDER_METHOD_NOT_APPROVED and UNSUPPORTED_MIXED_SIGN).
- Both survivors cost ₹999, more than ₹799, so the price fallback was empty. No preferred width was set, so the width fallback did not run.
- This is correct behaviour. The UI now explains it in words.

**Mistake 24 (UX, not safety).** Saving a preference bumps the revision, so the guard correctly blocked a later proposal with STALE_SNAPSHOT. That surfaced as a confusing error. Fix: `_save()` clears stale picks, alternatives and proposals and tells the shopper to press Recommend again. The guard is unchanged.

**Verification:**
- AppTest replay on a scratch DB:
  - Your scenario gives NO_MATCH with the explanation.
  - Preferred width 138 gives a closer-width alternative, FW0631 (+₹200).
  - Propose → confirm gives guard ALLOW, pending sandbox.
  - 0 `st.json` elements.
- Dashboard AppTest: 5 tabs, 0 exceptions.
- pytest: 146 passed.
- Final held-out test not re-run.

### 9.16 Pre-submission checklist (15:35 IST)

- **Release-candidate evals, provider off:**
  - fixture: `…100141Z`, Hit@10 0.177
  - ODIN: `…100206Z`, Hit@10 0.0763
  - Both 24/24, 0 blockers, exit 0. Unchanged from earlier runs, which confirms the UI work did not touch the engine.
- **New `scripts/demo_5min.py`:** a readable narrative of all 7 demo segments. Real run on fixture and ODIN: 6/6 poisoning attempts denied, the action count stays at 1, and the regression replay passes (fixture only).
- **Release index:** `artifacts/release/RELEASE_INDEX.md`.
- **Rubric:** RUBRIC_EVIDENCE.md has an Agent A update. Official descriptors are still missing, so the levels are UNVERIFIED.
- **Still open:**
  - New-dataset proof (the dataset path is needed).
  - Git check (owner).
  - Loom recording, push and submission (owner).

### 9.17 Budget context fix (Agent B, 19 Dec ~15:35–15:45 IST; post-freeze, authorised by the owner in the Agent B conversation)

- **D-B1 Owner instruction overrides the 15:15 freeze for this targeted fix.** Evidence: every returning shopper showed "no limit". `shoppers.budget_inr` (fixture, 7,000/7,000) was loaded but never reached the session; ODIN has no declared budget, but all 10,471 rows carry prices. Acceptance: Hit@10 unchanged, 24/24 + 24/24, 0 blockers on both datasets.
- **D-B2 Policy.** Only a shopper-confirmed `budget` preference event is a hard limit. A declared dataset budget is shown with provenance `dataset_record:shoppers.budget_inr` and pre-filled, but is applied only after the shopper presses *Set budget* (no silent enforcement, no silent relaxation). With no declaration, `framewise/budget.py` suggests a p25–p75 range from the shopper's own earlier purchases (train split AND `purchased_at` before the session `created_at`). It uses the purchased frame's **listed catalogue price**, because the actual purchase price is a target-side column dropped at ingest. The suggestion is never a filter and never touches Engine A. UI shows "Not specified" (never "No limit").
- **D-B3 Persistence across sessions** uses the existing guarded events: `guard.session_state` derives the budget from the latest confirmed `budget`/`clear_budget` event across sessions with the same `shopper_id` AND `owner` (`budget_source` = this/previous session). A budget change bumps the revision of the owner's other open sessions for that shopper, so stale proposals in another tab are blocked. Cross-owner writes and reads stay BLOCK (`NOT_OWNER`).
- **D-B4 A/B.** Both arms receive the same `Restrictions.budget_max` (the confirmed budget). Only arm B applies the inferred range, as a stable in-range-first reorder of its own verified top-10 (same set, re-verified). Arm A is byte-identical to global popularity.
- **UI.** The budget box and frame-size dropdown are keyed per session revision and pre-filled from the saved state (size defaults to empty, not the first band, when unknown). Confirm = *Set budget*, modify = edit + *Set budget*, remove = *Remove budget* (`clear_budget`). All of them go through `_save`. The header is re-rendered after step 2, so a save shows immediately. Also folded in Agent A's display fix: the optics disclaimer is shown only for `mode=optical_illustrative`; price/width fallbacks get their own captions.
- **Evidence.** `tests/test_budget.py` (26 tests: missing/invalid prices and budgets, provenance, past-only counterfactual poisoning, returning shopper, modify/remove, other-tab stale, cross-user isolation, A/B parity). Mutation-checked: making persistence session-only and leaking the range into arm A each fail one test. pytest **172 passed**. Evals (provider off, validation): fixture Hit@10 0.177 (cold 0.178 / warm 0.1757) and ODIN 0.0763 (0.0683 / 0.1053), both **unchanged**, 24/24 cases + 24/24 journeys, 0 blockers (`eval_validation_20261219T100908Z_agentB-budget-fix-synthetic.*`, `…100935Z_agentB-budget-fix-odin.*`). UI: `docs/agent_b/ui_budget_smoke.py` PASS; Agent A's `ui_smoke.py` PASS. Final held-out test **not re-run**.
- **Residual.** The suggestion uses listed rather than paid price. Range from n=1 purchase is a single point. Declared budgets are not auto-applied (owner may flip this policy).

### 9.18 Arm B in-session engagement scoring (15:50 IST, owner request, after freeze; demo arm only)

**D38.** The owner asked for arm B scores to react to the shopper's own clicks and likes in a randomly split A/B.

**Built:**
- New `src/framewise/feedback.py` (pure functions).
- `Experiment.recommend`, arm B only:
  - the personalised ranker returns a **50-frame eligible pool** (same hard filters);
  - the owner's own click/like/shortlist events are read, weighted like 3, shortlist 2, click 1;
  - they build attribute affinity over shape, colour, material and frame type;
  - score = 0.65·history order + 0.35·affinity;
  - then Agent B's in-range-first soft price order runs;
  - then the **same independent rank verifier** runs.
- Arm A is unchanged. The official Engine A rank, evals and config are untouched.
- UI: ❤️ Like button. Arm B re-scores immediately. The score table shows "from history", "from your clicks/likes", "because you engaged with" and "in your usual price range", with a caption explaining the order.

**Honesty:**
- The weights are authored demo choices, not learned or validated.
- The data is synthetic or demo, so there is no uplift claim. Assignment is the existing stable sha256 50:50.

**Verified:**
- New tests: `tests/test_feedback.py` (5) and two in `tests/test_experiment.py`:
  - likes move the liked frame up;
  - the output stays in-band, distinct and verified;
  - arm A ignores engagement;
  - another owner's likes never leak in.
- pytest **179 passed**.
- Provider-off validation evals are unchanged: fixture 0.177 and ODIN 0.0763, 24/24, 0 blockers (`*feedback-armB-*`).
- UI AppTest (SYN00005, arm B): liking FW0252 moved it from #10 to #4. `ui_smoke.py` and `demo_5min.py` both exit 0.
- Agent B's budget fix (§9.17) is re-verified by these same runs.

### 9.19 Feature flags, NDCG@10, weighted selection (16:01 IST, owner request, after freeze)

**D39.** The owner asked for three targeted improvements.

**What changed:**
- NDCG@10 was already computed in `personalized_eval._metrics` and shown on the dashboard. It is now behind `ENABLE_NDCG`, with a Hit@10-only fallback (`ndcg_status`).
- New `flags.py` with 6 optional flags and `combined_scores()`: an experimental w·Hit + (1−w)·NDCG score, default 70/30, computed from the **cached** `personalized_vs_global_*_validation.json`. No retraining and no re-evaluation. It falls back to 100% Hit@10 when weighting or NDCG is disabled or missing.
- Dashboard: a slider per dataset, with the NDCG weight = 100 − Hit weight, plus a ranking table. The champion is not replaced.
- `ENABLE_PERSONALIZATION`: when off, or when arm B raises, the shopper is served global popularity. A FALLBACK trace step `ab_recommend_fallback` is written, and the verifier still runs.
- `ENABLE_REGRET_SWAP`: when off, the result is a traced NO_MATCH `FEATURE_DISABLED` and no assessment is written.
- `ENABLE_BEDROCK`: a kill switch only.
- `ENABLE_AB_TESTING`: hides the toggle.
- The guard, verifiers, authorisation and size band are deliberately not flags.

**Not done:** the held-out test was not re-run and no models were retrained.

**Current cached values (validation; weights cannot change the ranking order much here):**

| Dataset | Model | Hit@10 | NDCG@10 |
|---|---|---|---|
| fixture | global | 0.177 | 0.0981 |
| fixture | personalized | 0.177 | 0.0979 |
| ODIN | global | 0.0763 | 0.0346 |
| ODIN | personalized | 0.0744 | 0.0341 |

Global ranks first under every weight.

**Verified:**
- `tests/test_flags.py` has 11 tests covering the NDCG fallback, weight sums, the fallback modes, the Bedrock kill switch, swap disabled, and personalization disabled or failing → champion with 2 FALLBACK trace rows.
- pytest **190 passed**.
- Evals unchanged: fixture 0.177 and ODIN 0.0763, 24/24, 0 blockers (`*flags-*`).
- `ui_smoke.py` passes. The dashboard AppTest passes with the slider moved to 30/70 and no exceptions. `demo_5min.py` exits 0.

### 9.20 MRR@10 and 3-way weighted selection (16:09 IST, owner request)

**D40. What changed:**
- `ENABLE_MRR` guards MRR@10 in `_metrics`, with try/except. When it is disabled or fails, `mrr_status` is recorded and the other metrics continue. The cached validation artifacts already contained `mrr_at_10`, so nothing was re-evaluated or retrained, and the held-out test was not touched.
- `flags.combined_scores(models, weights)`:
  - default weights 60/25/15, normalised to sum to 1;
  - an unavailable metric (flag off, or missing for any model) has its weight redistributed proportionally;
  - with nothing left, or weighting disabled, the score is 100% Hit@10;
  - returns `fallbacks` codes.
- Dashboard: Hit and NDCG sliders, with MRR = the remainder (always 100%). It shows each metric, the combined score, the rank, the mode and the weights used.

**Audit record:** metric failures are recorded as `ndcg_status` / `mrr_status` in the eval JSON. Fallbacks are shown in the dashboard's "Mode" line. The dashboard is read-only, so it writes **no** trace rows. Runtime fallbacks (personalization, swap) remain in `trace_step` (§9.19).

**Measured, validation, cached:**

| Dataset | Model | Hit@10 | NDCG@10 | MRR@10 | Combined (60/25/15) |
|---|---|---|---|---|---|
| fixture | global | 0.177 | 0.0981 | 0.0740 | 0.14182 |
| fixture | personalized | 0.177 | 0.0979 | 0.0738 | 0.14174 |
| ODIN | global | 0.0763 | 0.0346 | 0.0222 | 0.05776 |
| ODIN | personalized | 0.0744 | 0.0341 | 0.0221 | 0.05648 |

Global ranks #1 on both datasets. The champion is unchanged.

**Verified:**
- `tests/test_flags.py`: 19 tests, covering positions 1, 5 and 10, missing, beyond 10, disabled, failure, the 60/25/15 defaults, normalisation, the three redistribution cases and weighting disabled.
- pytest **198 passed**.
- Evals: fixture 0.177 and ODIN 0.0763, 24/24, 0 blockers (`*mrr-*`).
- Dashboard AppTest: no exceptions with the sliders moved to 40/25/35.
