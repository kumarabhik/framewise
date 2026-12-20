# Framewise — Roadmap and submission checklist

**Track 02 | AI Engineer | Frozen v2.1 | Owner: Abhishek Kumar**

Read [design_doc.md](design_doc.md), [system.md](system.md) and [agents.md](agents.md). The official 10:30–16:30 IST deadline overrides an eight-hour build budget. Plan ~300 minutes of actual building, plus 60 minutes for interruptions, integration and submission. The additional 180 minutes of the eight-hour engineering scope are optional extensions, never reasons to submit late.

## Priorities and release gates

- P0: complete live task, correct size restriction, separate swap, independent checker/guard, persisted action/context, eval, trace, new-data command, submission.
- P1 (medium/high scope): evidence-gated model tournament, Bedrock intent routing, article-to-catalogue mapping, fuller tests and experience.
- P2 (bonus): only after P0/P1 evidence and the submission is safe; skip anything that risks the deadline.
- No task is marked complete without running evidence. No trained-model promotion without validation. No blockers tolerated. A fallback working baseline is better than an unfinished challenger.
- If two or three builders are available, split rank/eval, UI/skills, and guard/context/trace. Solo default: sequential vertical slices. Agree API/schema before parallel work; integration gates apply to all teammates.

## 10:30–11:15 | Iteration 0 (45 min) — runnable vertical slice [P0]

- [x] 10:30–10:40: obtain official track limits, size-band mapping, baseline definitions, scoring protocol, privacy/cloud permission. If unavailable, mark UNVERIFIED and use local synthetic data. Record in decision log. — ✅ 19 Dec, evidence: official caps/baselines UNVERIFIED in `config/*.yaml`; mentor: fill gaps ourselves → owner policies system.md §9 D2–D4.
- [x] **Before feature code**, create eval CLI and initial labelled regressions, including missing data, invalid size, duplicate SKU, poisoned action and a successful task. Run it, record initial failures, define severity. — ✅ 19 Dec, evidence: `eval_validation_20261219T070116Z_initial-before-features.md` (0/20, 18 blocker + 2 major).
- [x] Load normalized catalogue/shoppers/purchases with schema validation and dataset manifest; default synthetic path. Use the actual authorized mapping when received, not guessed columns. — ✅ 19 Dec, evidence: `data/adapter.py` (fixture + `odin_flat`), SHA-256 manifest, quarantine; `framewise inspect`.
- [x] Implement conditional popularity with past-only counts (initial global eligible fallback), hard filter and deterministic top 10; independently verify output. — ✅ 19 Dec, evidence: `rank/popularity.py`, `verify/rank.py`; 0 violations. Champion = global popularity on validation evidence (§9 D5).
- [x] Minimal Streamlit or similarly fast UI: select shopper → top picks → select favourite → lock attributes → swap or transparent no-match → keep original or sandbox try-on request. — ✅ 19 Dec, evidence: `ui.py`, driven via Streamlit AppTest on both datasets, no exceptions.
- [x] Implement small deterministic advisory fixture and comparable-price fallback; customer-facing optical claim disabled pending approval. — ✅ 19 Dec, evidence: design §6.2 numbers reproduced exactly; output labelled ILLUSTRATIVE; `optical.approved=false`.
- [x] Implement guarded local pending request and trace; no live booking. A failed write leaves no reservation. — ✅ 19 Dec, evidence: `guard.py`, `trace.py`; `test_poisoned_actions_leave_db_unchanged`.
- [x] Run eval; save first score, latency, failure counts, cost basis and command. Check actual flow in a clean session. — ✅ 19 Dec, evidence: `eval_validation_20261219T070843Z_run.md` (ODIN Hit@10 0.0763, 20/20, 0 blockers); clean-copy rerun identical, exit 0.
- [x] **Exit gate:** end-to-end baseline actually works and has an eval report. If not, stop expansion and repair. No Iteration 1 yet. — ✅ 19 Dec, evidence: PASSED ~12:39 IST (≈1h25m behind the 11:15 plan).

## 11:15–12:00 | Trust and context [P0]

- [x] Persist shopper, consent, Rx revision, session, preferences, exact SKU/snapshot, swap assessment and action in SQLite. — ✅ 19 Dec, evidence: `repository.py` (FK ON, unique idempotency scope, CHECK status).
- [x] Define typed skill inputs/output; enforce ownership and context revision on reads/writes. — ✅ 19 Dec, evidence: `app.py` SkillResult; R05/R08/R17; guard re-checks owner on every read.
- [x] Implement independent rank & swap checkers; mutate SKU, band, price, locks and calculation in tests. — ✅ 19 Dec, evidence: `tests/test_core.py` (rank + 8 swap mutations caught).
- [x] Complete ALLOW/BLOCK/REVIEW guard for every domain write, with explicit confirmation, idempotency and atomicity. — ✅ 19 Dec, evidence: session/preference/Rx/try-on guarded in BEGIN IMMEDIATE tx; R06 replay/conflict, R09 forged digest, R10 REVIEW.
- [x] Handle dirty/unseen input: conflicting Rx, CYL without AXIS, units, blank/unknown data; ask a human instead of guessing. — ✅ 19 Dec, evidence: conflicting Rx/CYL w/o AXIS/units/unknown band + deterministic Hinglish parser (negation, budget, OR-intent→ASK, Rx text refused): R02, R10, R14, R21–R24, `textparse.py`, `interpret_text`.
- [x] Log ordered step events with ms, tokens, cost, evidence, verifier result, guard result and effect reference; redact sensitive data. — ✅ 19 Dec, evidence: R16 + redaction test; compute cost recorded as UNMEASURED (null), not 0.
- [x] Execute poisoned action and prove database unchanged. Test duplicate request and cross-shopper access. — ✅ 19 Dec, evidence: R03/R05/R06/R07, `test_poisoned_actions_leave_db_unchanged`.
- [x] Add failed-run → saved regression case, review then rerun. No automated repair/deploy. — ❌ not started. — ✅ 19 Dec, evidence: `framewise journey --save-regression` found a real bug (DIRTY01 'black ya brown' → two locks), saved redacted to `tests/regressions/pending/`, parser fixed, rerun PASS; approval left to owner (`framewise regression approve ... --reviewer`). No auto-fix.
- [x] Run baseline regression and record score. Hourly status: current score, time left, blocker, next high-impact step. — ✅ 19 Dec, evidence: system.md §9.1–9.2, §9.6.

## 12:00–13:00 | Ranking tournament [P0/P1]

- [x] Immutable chronological/official splits, past-only popularity and user history, no target leakage; cold/warm cohorts. — ✅ 19 Dec, evidence: adapter refuses overlapping splits; leakage tests; cold/warm in every report.
- [x] Inspect in-band targets, repeat users, supported optical cases, valid match coverage; keep fallback if coverage low. — ✅ 19 Dec, evidence: `artifacts/eval/coverage_{odin,fixture}.json`: ODIN warm share 0.22, same-SKU repurchase 1/1572, optical 4-lock coverage 0/114 supported (8 price fallbacks); fixture 6/199 optical. Keep fallback.
- [x] Compare global eligible popularity, conditional size/Rx popularity; implement organiser standard if documented. — ✅ 19 Dec, evidence: global 0.0763 vs conditional 0.0674 (ODIN val); organiser standard not supplied → UNVERIFIED.
- [x] Train CPU LightGBM LambdaMART on candidate groups, with bounded iterations, early stopping, feature audit and fixed seeds. — ✅ 19 Dec, evidence: `rank/lightgbm_ranker.py`, rolling past-only features, early stop on last 10% of train, seeded; v1 best_iter=1 (pop-weighted negatives bug), v2 uniform/150 rounds.
- [x] If repeat coverage/time adequate, train ALS only on permitted training interactions; use popularity for cold shoppers. Otherwise log cut. — ✅ 19 Dec, evidence: CUT logged: library absent, same-SKU repurchase ≈0 (system.md §9 D17).
- [x] Compare validation Hit@10, hard violations, cold split, latency, paired shopper-bootstrap delta and promotion gate from design. — ✅ 19 Dec, evidence: `framewise train`: LGBM 0.0649 vs 0.0763, Δ −1.15pp CI95 [−2.05, −0.26] (979 shopper clusters, 1000 reps), 0 violations, p95 6.4 ms.
- [x] Promote only if the gate passes; otherwise retain conditional popularity. Record selected model version and reason. — ✅ 19 Dec, evidence: gate FAILED (ci_lower>0, Δ≥1pp) → KEEP global_popularity (ODIN and fixture).
- [x] Save report and runnable artifact; model timeout/failure uses baseline. Do not run final holdout during tuning. — ✅ 19 Dec, evidence: `artifacts/models/lightgbm_035a12e6_*.txt/json`, `artifacts/eval/tournament_*.json`; corrupt/missing model → popularity fallback (test). Test split untouched.
- [x] Rerun vertical slice. **Exit gate:** champion is loadable, deterministic fallback works and no blocker. — ✅ 19 Dec, evidence: `run --evaluate-only` exit 0, 24/24 + journeys 1/1, 0 blockers; 77 pytest pass.

## 13:00–13:45 | Regret Swap + agent [P0/P1]

- [x] Confirm geometry/units and optical assumptions with optician; log scope approved, if any. Leave unsupported cases abstaining. — *13:49: no optician available → **no scope approved** (`optical.approved: false`); estimate stays ILLUSTRATIVE; plus/mixed/cylinder/missing-PD abstain (T12, T14, T16, T17). D20.*
- [x] Per-eye arithmetic, refractive-index scenarios, plus/mixed/cylinder rules; verify worked example numerically. Unknown index explicitly assumed for fixture only. — *`tests/test_swap_agent.py`: Δ at −6 D = 1.830/1.366/1.236 mm for n 1.50/1.67/1.74; 1 mm trigger 3.279/4.393/4.852 D; per-eye decentration; index assumed (fixture-only, labelled).*
- [x] Four locks exactly: shape, colour, material, frame type. Budget/exclusions separate; no size lock. — *LOCK_KEYS test; guard BLOCKs locks on size_band/price/width/brand; every alternative matches all 4 locks + band; budget/exclusion filters never relax locks (funnel test).*
- [x] Search verified alternatives, both eyes non-worsening for optical comparisons, no-match explanations and lower-price/within-band preferred width fallback. — *new `width_fallback` (guarded `preferred_width` 100–170 mm, strictly closer width, same band+locks, no optical claim) checked by `check_swap` (3 mutation tests); NO_MATCH now returns a filter funnel + `EMPTY_AT:<stage>`. D21.*
- [x] Implement one bounded Bedrock call for messy style text; typed plan selecting skills, schema validation, no medical facts/IDs to model. Preflight model/region/privacy; deterministic parser/chips if denied or unavailable. — *partial: Kiro's planner wired into `interpret_text` via injectable client; success/timeout/hallucinated-value/cross-owner tested with a fake client; preflight + live call NOT RUN (owner handling AWS). D22.* *Update 14:18: owner enabled Bedrock in `.env`; live calls occurred during evals (system.md mistake 18); semantic cross-check + honest labels added; a labelled live eval after the fix is still NOT RUN.* *Live verified 14:33 by owner run: 6 real calls, 6,383/676 tokens, 24/24 + 22/22, 0 blockers; cost UNMEASURED (no rates).*
- [x] Demonstrate "gold nahi, 2500 tak", user confirms typed intent, no silent change; no LLM on clicks. — *journey T03 (interpret → proposed ops, 0 writes → confirm → recommend) + Streamlit AppTest chips; clicks call guarded `update_preferences` only.*
- [x] Keep my choice and paired outlines; optional clean image assets only if authorized. — *UI: Keep button (no write), same-scale SVG outlines from A/DBL/width; lens height assumed 0.8·A and labelled. No image assets.*
- [x] Test verifier/guard, save eval. **Exit gate:** complete demo without network and optional actual agent evidence with permission. — *offline demos OK (fixture+ODIN); evals `eval_validation_20261219T081618Z_swap-gate` (ODIN) and `…081641Z_swap-gate-fixture`: 24/24, journeys 21/21, 0 blockers; pytest 108. Agent evidence: FakeClient only, **real Bedrock call NOT RUN**.*

## 13:45–14:15 | Fashion extension [P1; cut first]

- [ ] Three permitted fashion articles: URL, date, evidence excerpt/claim; no current trend used to predict historical purchases. — *CUT with fashion extension (D23).*
- [x] Normalize shape/colour/material/type conjunctions. Match exact catalogue attributes, attach verified IDs or show zero catalogue matches / unknown data. — *CUT with fashion extension (D23).* *Post-hackathon 20 Dec: done from organiser Track 2 trend posts (`track2/trends.py`): 42 themes, 9 with zero catalogue matches, unknown momentum labelled; DECISIONS 2026-12-20 trends entry.*
- [x] Display source-backed tags and catalogue gaps in separate view. — *CUT with fashion extension (D23).* *Post-hackathon 20 Dec: web Trends page (`/api/trends`), dated post excerpts as evidence, gaps + price × size grid; separate from picks.*
- [x] If time/permissions unavailable, show clearly labelled authored mock only or cut feature; never invent real sources. — *Fashion extension **CUT** (no permitted sources; no invented articles). D23.*
- [x] Run regression and ensure trend toggle never alters official rank export. — *CUT with fashion extension (D23).* *Post-hackathon 20 Dec: AST no-import test + `recommend_frames` unchanged after trends run; full suite 358 pass; eval 24/24 + 24/24, 0 blockers.*

## 14:15–15:15 | Release-quality evaluation [P0]

- [x] Execute 20 independently labelled full shopper tasks. Save expected/actual output, severity and success (target >=18/20, zero blockers). Correct denial/review counts as successful expected outcome. — *`tests/journeys/T01–T20` from `shopper_tasks.csv`: **20/20 pass, 0 blockers** (+DIRTY01). Expectations assert abstain reasons; mutation (allow_cylinder=true) is caught by T16. Labels written by the builder, not independent: disclosed.*
- [x] Separately test dirty input, poisoned action, stale snapshot, conflicting Rx, unsupported lenses, missing stock, one-eye worsening, all locks no match, duplicate action. — *mostly covered: `tests/test_adversarial.py` (concurrent/duplicate confirm, stale proposal, cross-owner replay/reads, stale review, injection/PII/unsupported text), Rx unit traps → ASK, all-locks no-match (T18), missing stock (T09). Gap closed: `tests/test_core.py::test_swap_checker_catches_one_eye_worsening` (generator claims a valid alternative that worsens one eye → EYE_WORSENS), rerun 20 Dec, passes.*
- [x] Save independent failure autopsy and regression. Show trace and replay fixture, not raw private data. — *14:00: external review predicted double consumption; reproduced (2 actions/1 proposal), saved `tests/regressions/pending/REG-ADV01-20261219T082521Z.json` (redacted, PENDING owner review), fixed (D25), ADV01 + concurrency test pass. Live-model failures on DIRTY01/R22 → semantic cross-check (D27).*
- [x] Measure latency P50/P95 and cost per 1,000 attempted/completed sessions; disclose denominators, unknown pricing, cold/warm and network/provider. — *`python -m framewise bench`, n=120 attempted=completed: fixture p50 177 / p95 272 ms; ODIN p50 192 / p95 356 ms (warm, local, no network). Provider tokens 0 → ₹0 per 1k; compute UNMEASURED.*
- [x] Check official hard caps in code if confirmed; otherwise mark UNVERIFIED, don't claim official pass. Only approved/synthetic inputs in external tools. — *Post-hackathon 20 Dec (Lane B, B1): `evals/caps.py`; all caps UNVERIFIED (no official values); no pass claimed.*
- [x] Freeze champion and policy/config. Run final held-out test once with unchanged pipeline; report all-request and attainable-only separately, cold/warm, no fabricated official score. — *14:50 IST, once: ODIN 0.0804 (unconstrained), fixture 0.1668 all-request / 0.1708 attainable (constrained), cold/warm reported, 0 violations, 0 blockers. system.md §9.12.*
- [x] Save report, traces, tests, benchmark and decision log; check Git cleanliness. — *15:35 IST: `artifacts/release/RELEASE_INDEX.md` indexes the release-candidate evals (fixture and ODIN: 24/24, 0 blockers, exit 0), held-out, bench, economics, demo output, traces and tests (146). Read-only scan: 92-file push list, no secrets or restricted data. The owner checks Git cleanliness in the real repo.*

## 15:15–15:45 | New-data proof and rehearsal [P0]

- [ ] Run one documented command in clean environment with a new schema-compatible dataset path (not hidden data unless organizer controls). — *partial: proven on a clean copy with a copied fixture path (Agent B). A genuinely NEW schema-compatible dataset (owner has one from the hackathon) is the remaining proof.*
- [x] Verify missing/renamed required columns produce clear failure; no hardcoded shopper/SKU answer. — *Agent B 14:54 on an 85-file push-list copy: renamed `frame_id` → exit 2 naming the column (`docs/agent_b/CLEAN_RUN.md`); no hardcoded IDs serve rankings (fixtures only in tests/demo).*
- [x] Reproduce baseline without network with all permissions disabled. — *Agent B: offline demo exit 0 in a fresh venv without boto3; eval with provider off 24/24 (`CLEAN_RUN.md`).*
- [x] Run a 5-minute demo: recommendation, Hinglish request, swap, action, poisoning denial, trace and failure test; show real results and caveats. — *15:33 IST `python scripts/demo_5min.py` (fixture and ODIN, provider off, ~7 s): all 7 segments, 6/6 poisoning attempts denied, 0 extra rows, regression replay PASS (fixture). Output: `artifacts/release/demo_5min_*.txt`. Hinglish shown on the deterministic path.*
- [x] Check every AI Engineer rubric parameter (JTBD 5x, skills/context 4x, eval/verification 4x, guard/HITL 4x, economics 3x), L1–L5 against actual platform descriptors. — *15:35 IST: all 5 parameters evidenced in `docs/agent_b/RUBRIC_EVIDENCE.md` (Agent A update). **Official descriptors not supplied → levels UNVERIFIED (self-assessment only).***
- [x] **One-command demo/eval proven before 15:45.** Freeze features; repair only blockers. — *Proven 14:51/14:54 IST from a clean push-list copy: `run --evaluate-only` exit 0 with fixture (24/24, 0 blockers), exit 3 without the fixture, exit 2 on schema error. Features frozen except blocker repairs.*

## 15:45–16:30 | Submit, not expand [P0]

- [ ] Capture Loom (no restricted data or secrets); verify logged-out link.
- [x] Verify README with commands, report location, known limitations, synthetic/official distinction. — *Agent B Submission section + exit-code table + limitations; Agent A added `dashboard`.*
- [x] Scan tracked files, history and environment for keys, raw Lenskart data and private traces; remove before authorized push. — *Agent B HYGIENE.md: 85-file push list; no keys, .env, account IDs, ODIN rows, zips or DBs; Agent A re-checked `chat.py` and `scripts/aws_mfa_login.ps1` (no 12-digit IDs; ARN is a template). No Git history exists yet.*
- [ ] Push code and allowed artifacts to required GitLab with user/team authorization.
- [ ] Submit early enough for upload failure; capture submission receipt before 16:30 IST.

### Before you hit submit (platform checklist)

- [ ] Build runs on new data with one command.
- [ ] Eval output saved, with cost and time.
- [ ] Checked build against role rubric, level by level.
- [ ] Loom recorded, link opens logged out.
- [ ] All code pushed to GitLab, keys and Lenskart data excluded.
- [ ] Submitted before 16:30 (4:30 PM IST).

## Remaining eight-hour scope (up to 180 active minutes AFTER safe submission)

Do not count these as judged unless available before deadline and legitimately submitted. Time boxes, not guarantees.

### +0–60 min | Medium scope robustness

- [x] Full schema adapter for official data if permitted; unknown-column and missing geometry stress tests. — *Post-hackathon 20 Dec (Lane B B0/B3): Track 2 adapter (`data/adapter.py`, `tests/test_adapter_track2.py`); renamed `frame_size` → exit 2 naming the column (`docs/agent_b/CLEAN_RUN_TRACK2.md`).*
- [x] Expand eval to 50+ unseen task fixtures with subgroup coverage and data perturbations. — *Post-hackathon 19 Dec (3c92c0e): `framewise perturb`, 67 seeded tasks in 9 families incl. 4 perturbed datasets, 67/67, 0 blockers. Self-written, not independent (DECISIONS 19 Dec 20:05).*
- [x] Calibrate/session preference update using explicit positive and negative clicks, bounded weights; report impact on a separate session-ranking view. — *`feedback.session_rank` (arm B only) + Lane B B5: weights bounded (w_session ≤ 0.5), SIMULATED clicks, +0.011 [0.008, 0.014] taste-match at 0.15, control ≈ 0; official list unchanged under test (`docs/agent_b/FEEDBACK_RERANK.md`).*
- [x] Profile vectorized scoring and cached local features; verify no leakage, measure speed. — *Lane B B4: Track 2 build_features 233 s → 4.8 s, outputs identical, leakage check passed; app rank p95 ≤ 1.1 ms (`docs/agent_b/PROFILE.md`).*
- [x] Add opt-in preferences persistence and owner-scoped forget workflow. — *Post-hackathon 19 Dec (e52a554): guarded propose/confirm forget, atomic, idempotent (`privacy.py`, 14 tests); only explicitly confirmed budget persists across the same owner's sessions.*

### +60–120 min | High scope / bonus

- [x] Permissioned semantic article/catalogue retrieval with cached Titan or local embeddings; compare against exact tags; retain only measurable improvement. — *Post-hackathon 19 Dec (69b72bb): hybrid `ai_search`, local MiniLM/TF-IDF; held-out: explicit hybrid = exact (0.56), vague 0.34 → 0.72; semantic used only for ordering, never filtering. Synthetic, n small.*
- [x] Optional content retrieval or ALS exploration, ablation against champion; cold fallback required. — *Post-hackathon 20 Dec (Lane B M2, `docs/agent_b/ALS_ABLATION.md`): validation only, cold → champion. Fixture: content −4.4 pp, ALS −3.1 pp, blend −1.6 pp; Track 2: content −0.30, ALS −0.02, blend +0.57 pp [+0.33, +0.77] (< 1 pp bar). All FAIL the gate → champion kept, nothing registered.*
- [x] Saved trend gap export by attribute combination and price/size segment, sourced and without hallucinated matches. — *Post-hackathon 20 Dec: `track2/trends.py` writes themes.json (42 themes, 9 gaps, price × size segments, dated post evidence); Trends page shows it.*
- [ ] Visual swap comparison with actual licensed frame assets if available, no fake inventory or clinical result.
- [x] Compare explicit-feedback-only session reranking; don't alter official rank unexpectedly. — *Lane B B5 weight grid with taste-blind control; `test_official_recommend_frames_unchanged_by_feedback`.*

### +120–180 min | Bonus experiments

- [x] Batch/incremental preference learning simulation with immutable chronological holdouts; no autonomous retrain/deploy. — *Post-hackathon 20 Dec (Lane B L1–L4, `docs/agent_b/LEARNING.md`): pairwise session learner + 5-round SIMULATED study; chronological replay on real purchases (gate passed 1/3 fixture, 0/3 Track 2); gated registry, human approve/rollback, nothing auto-promoted; 482 pass.*
- [x] Context-aware bandit / LinUCB simulation only if logged propensities or explicitly synthetic, report offline limitations. — *Lane B M1 (`docs/agent_b/BANDIT.md`), SYNTHETIC: cumulative regret LinUCB α=0.1 7.06 vs additive 7.68 vs popularity 9.36, but overlap with official ≈ 0.1; IPS/SNIPS only on our own synthetic logger; no real-traffic claim; serves nothing.*
- [x] Diversity/MMR optional product view with separate accuracy/diversity ablation (not official list by default). — *Post-hackathon 20 Dec (Lane A): `rank/diversity.py`, skill `diverse_picks`, web toggle "More variety"; λ=1 reproduces the official list exactly. Validation ablation (`evals/diversity_eval.py`): λ=0.8 Hit@10 −0.004 [−0.011, +0.003] fixture / −0.003 [−0.008, +0.001] ODIN with lower intra-list similarity; λ≤0.6 costs significant Hit@10. Official list unchanged (test).*
- [x] Richer audit UI, suggested regression review, export redacted failure case. — *Dashboard tab "Failures & redacted export" (3c92c0e); `framewise regression approve --reviewer` for human review; no auto-fix.*
- [ ] Optician-approved aperture-aware lens estimate or actual lens/inventory quote integration only with verified geometry, permissions and review; otherwise leave deferred.

### Post-hackathon design expansion (combined design doc, owner-requested 20 Dec)

- [x] Innovation 5 "Try these in store" as a labelled sandbox: one-use 15-min code (hash only), STORE- associate redeem with rate limit, guarded observations attached to the scanned variant, supersede-only corrections, forget-covered. — *Lane A: `handoff.py`, `guard.py` `handoff_*_check`, `tests/test_handoff.py` 16 pass; Lane B attack suite pending (N3). No real store, stock or booking.*
- [x] Unmet-demand report (design §6): gap classes with support threshold k=5, no ids, SYNTHETIC/UNVERIFIED. — *Lane B N2: `evals/demand_report.py`, 14 tests, `docs/agent_b/DEMAND_REPORT.md`; Odin group tables kept in gitignored artifacts/.*
- [x] Multi-select "Only" filters (`allow` kind): any number of colours, materials, shapes or rim types per attribute; tap again to undo; checked by guard, verifier, swap checker and search merge. — *Lane A: `tests/test_allow_filters.py` 14 pass; Chromium checked at 1440/400.*
- [x] Clear a chosen size (`clear_size_band`): back to the size on file or to the size picker; a recorded size can't be cleared from the UI. — *`tests/test_size_clear.py` 4 pass.*
- [x] Innovation 2 "smallest change" (combined doc §5): exact minimum budget raise or one extra Only value, re-checked with `passes()`; never size or Hide changes. — *`relax.py`, `tests/test_relax.py` 7 pass; Lane B N1 oracle 240 sessions, 356 offers, 0 violations, false no-fix 0/182, 3/3 mutations flagged.*
- [x] Grounded differences on swap alternatives ("₹200 more · bridge 2 mm narrower") in place of match percentages. — *web `pair.js`; price always shown first (Lane B finding fixed).*
- [x] Innovation 1 factual baseline: compare with my current pair from the arm code, range-checked, "Not listed" when missing, no fit score. — *ProductModal "My pair"; Lane B `15-my-pair.spec.js`.*
- [x] Innovation 4 relative scale check: size-picker drawings measured against mm medians (2% tolerance). — *Lane B `14-scale.spec.js` found the 15.1% mobile oversize; fixed; equal widths at 1440/400/320.*
- [x] Groq planner live for typed agentic search (openai/gpt-oss-120b, shared client, 8 s connect, warm-up), deterministic fallback; injection and Rx/email kept local. — *6/6 safe queries through Groq at 0.5–0.95 s, about 595 tokens in / 230 out; cost UNMEASURED.*
- [x] API serialisation fix: one re-entrant lock around the shared sqlite connection. — *`test_concurrent_reads_during_writes_do_not_collide` fails without the lock.*
- [x] Lane B N3: wider attack suite for the store handoff (API spoofing, DB constraint proofs, parallel redeem, rate-limit window, no code in traces, mutations). — *44 passed + 6 strict xfails; e2e 16-store-handoff 2/2. Findings fixed by Lane A: DB CHECKs, one-chain index, redeemer CHECK, global wrong-code cap. After the flip: 54 attack tests pass (re-run by Lane A: 73 handoff tests pass); full suite 677 passed per Lane B.*
- [x] Stronger recommendations: `intent_popularity` (prior views/try-ons/carts, past-only) promoted as the Track 2 champion on the design gate. — *Validation Hit@10 0.0594 → 0.0872 (+2.78 pp, CI [+2.55, +3.04]); single final test 0.0595 → 0.0898 (+3.03 pp); 0 violations; release eval 24/24 + 24/24, 0 blockers. Odin is at its ceiling (oracle 0.0802 vs 0.0763): unchanged.*
- [x] Lane B independent leakage audit of `intent_popularity` (event scramble after cutoff, label scramble). — *N4: no leak; 0 of 25,476 lists changed under post-cutoff event or label scrambles; with a 30-day embargo the gain is still +1.35 pp; 4 mutants caught; `docs/agent_b/INTENT_AUDIT.md`.*
- [ ] Owner decisions pending: saves as likes in the personalised view; typed "black ya brown" → allow ops; wire the learning registry into the app; pair-choice UI; Track 2 warm-only blend gate; Groq data sharing policy; "metal" material family.

## Cut policy

Cut style battle, facial scan, custom weight search, multi-model agents, GPU/ANN, automated repair, real booking, retention prediction, elaborate frontend and extra fashion articles in that order as appropriate. Preserve accuracy, guard, trace and end-to-end task. If baseline threatens 11:15, reduce UI to one page and use deterministic flow. If training threatens 13:00, cancel and retain measured baseline. If Bedrock fails, record failure and show parser, not fabricated agent trace.

Hourly entry: time IST | current actual scores and split | violations | cost/P95 | elapsed/time left | next one task | scope cut and reason | report path.
