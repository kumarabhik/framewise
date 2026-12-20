# Framewise v2.1 — Final product and engineering design

**Status:** FROZEN v2.1 · 19 Dec 2026 · v2.2 addendum (§16, post-hackathon, owner-requested 20 Dec) · Track 02, Recommendation Engine · AI Engineer / Software Engineer  
**Owner:** Abhishek Kumar · solo baseline; optional team of 2–3  
**Precedence:** this design supersedes earlier `designdoc.md`, `combined_design_doc.md` and the v2.1 freeze patch where they conflict. Platform rules and verified official track brief take precedence. Do not reopen architecture for another paper review. Change only on evidence, with an entry in `docs/DECISIONS.md`.

Companion documents: [roadmap.md](roadmap.md) (execution checklist), [system.md](system.md) (implementation contracts), [agents.md](agents.md) (coding-agent instructions). The synthetic dataset ZIP is a separate input.

## 1. Submission scope — platform's required scope format

| Item | Frozen decision |
|---|---|
| TRACK | 02 — Recommendation Engine. Bonus features are extensions of the same submission, not competing entries. |
| THE PROBLEM (one sentence) | Select ten size-eligible frames a shopper is most likely to buy, then help them choose a preferred frame with fewer observable lens/frame or budget trade-offs and take a guarded next action. |
| WHO DOES THE JOB TODAY, AND EVIDENCE | Shoppers browse, virtual-try frames and receive recommendations; opticians assist with physical fit and lens choice. Lenskart already has B AI Stylist, face-based and prescription-aware recommendations and interaction learning [1,2]. Research on its category recommendations uses FM, MMR, DPP and LinUCB [3]. We cannot claim novelty against private deployed systems. Our hypothesis is better hidden-set accuracy plus verifiable rejection-aware alternatives. |
| HARD LIMITS (numbers) | Top 10 unique SKU IDs; 0 out-of-band recommendations; 0 blocker errors; iteration 0 within 45 minutes; 20 independent end-to-end tasks; building 10:30 IST, one-command new-data run by 15:45, submission before 16:30, ~5 hours active work within 6 hours wall clock. Team 1–3. Reported data scale 757 SKU variants / 10,471 purchases; actual files unavailable. Official numerical latency, cost caps, precise band table and two baseline definitions not yet supplied in full: load from authorised brief into config; no fabricated caps. |
| TEAM AND ROLES | Abhishek: AI Engineer / Software Engineer. Solo default, additional teammates unconfirmed. Delegation options in §13 do not assume their role. |
| EVAL SET | Organiser practice/hidden protocol when available; offline fixture has 1,571 validation and 1,571 test purchases, not official. 20 separate labelled full shopper tasks, target ≥18/20 with 0 blockers (proposed internal quality bar), plus targeted regression tests. |
| ITERATION 0 (45 MIN) | Eval scaffold first; conditional/popularity fallback, size filter, simple one-screen journey pick → tap → swap → sandbox request, deterministic guard/checker and first trace. Optical comparison only in supported fixture or explicit abstention. |
| ITERATION 1 | Past-only feature pipeline, validation comparison of popularity / conditional popularity / official baselines / LightGBM; ALS only if repeat coverage adequate. One bounded Bedrock skill-planning request, context and guard hardening, independent swap arithmetic and full task suite. |
| ITERATION 2 (ONLY IF TIME) | Three sourced fashion articles, trend tags/gaps, stronger session preferences, semantic retrieval, richer UI. No current trends injected into historical leaderboard ranker. |
| WHO DOES WHAT | Solo: vertical slice, then evidence in priority order. Two: rank/eval vs UI/skills/guard. Three: rank/eval, product/UI, guard/trace/context; all integrate at fixed gates. |
| AUTONOMY | Read-only recommend/check/alternatives auto-run; ambiguous instructions ask; writes require current session ownership, explicit action and independent decision. Human review for unresolved evidence. |
| GUARD | Independent deterministic checks on every write; independent rank and swap verifier, ALLOW/BLOCK/REVIEW. No LLM authorisation. |
| LENSKART METRIC AND COST | Hit@10 vs both official baseline values once supplied, plus grouped uncertainty and cold-start split. Zero band violations, task success, live P95 and cost/1,000 completed sessions. |
| NOT BUILDING | Medical diagnosis, new prescriptions, actual store bookings without verified integration, predicted retention without matured outcomes; no training foundation models, no forced quiz, no GPU/ANN/Redis deployment unless measured need. |
| DEMO (5 MIN) | See §14: top ten, messy Hinglish, tap, swap, guarded action, dirty unseen input, poisoned action, trace and failure autopsy. |

**Time correction:** the earlier eight-hour schedule is an engineering work budget, not the live submission window. Platform deadline wins; roadmap protects the ~5 effective hours and explicitly puts remaining eight-hour ambitions after submission. Never miss 16:30 for a feature.

## 2. Evidence, differentiation, success criteria

Lenskart's FY25–26 report documents its AI stylist, face analysis, prescription-aware in-store suggestions and learning from try-ons [1]. Its prospectus describes refining recommendations with virtual trials [2]. A published Lenskart case study, ACM UMAP 2025 [3], reports offline FM recall@50 .64 with 5.4 distinct shapes, FM+best sellers .65 / 6.14, LinUCB .56 / 6.89. This is evidence that diversity and relevance trade off, not a comparable Hit@10 baseline and not proof of deployment.

| Existing / researched | Framewise improvement hypothesis | Evidence required |
|---|---|---|
| Face scan + Rx + popularity | Conditional purchase modelling and strictly enforced required band | Matched official Hit@10 and cold-user split |
| Learning from online interaction | Explicit reason/taps and persisted context | Better session alternative acceptance, not invented global uplift |
| Similar style search | Typed hard attribute locks plus independent swap checker | 0 broken locks and valid alternatives on held-out tasks |
| Recommendation diversity | Keep exact purchase ranking; test MMR only as optional product view | Separate offline ablation; no hidden score dilution |
| Physical retail and optometry | Guarded try-on request and evidence trail | Block/allow/review stress tests; no false stock confirmation |
| Fashion/design feedback | Source-backed article matching and catalogue gaps | Every trend linked to source and verified match count |

**North star long-term:** retained purchases and satisfaction, not merely clicks. Today no returns/outcomes; therefore do not display likelihood of retention or fabricate causal reduction in returns. The official ranking and customer advisory are distinct products/use cases.

Research choices: YouTube two-stage retrieval/ranking [4], Google's preference elicitation [5], Netflix contextual exploration [6], Pinterest contextual retrieval [7] motivate separable skills, not promises of improvements. For this small dataset exact full-catalogue scoring wins on simplicity; no unnecessary vector service. No claim that selected model is universally best.

## 3. Product journey and UX

1. Select a synthetic demo profile or permitted shopper. Show face-size band and confirmed Rx status; ask for missing/contradictory fields only when needed. No live camera required if structured scan size is provided.
2. Show top ten from **engine A** with exact IDs, price basis, two factual reasons, no optical alarm on every card. Stock status: unchecked. Fewer valid candidates → show fewer and explain, never pad.
3. Customer taps a favourite. "Tap What You Love": **shape, colour, material, frame type** only. Optional exclusions and budget as separate controls. No size, flat-top, rim-thickness or weight lock unless authoritative data in a future extension.
4. Optional natural-language request e.g. “gold nahi, 2500 tak”. Bedrock plans typed skills once; results display chips/exclusions for review. Buttons execute deterministically with zero tokens. Do not send raw Rx/PD/identifying details to LLM.
5. **Engine B** examines chosen frame with supported Rx assumptions, independently checks a possible alternative. If meaningful verified comparison, present original and lookalike side by side (illustrative outline only), explain preserved values and changes and assumption. "Keep my choice" always available unless an authoritative incompatibility prohibits actual action.
6. If no optical match, find an explicitly labelled lower-price or user-preferred within-band size alternative preserving locks. If none, say no verified match. Never silently relax locks or guarantee fit.
7. “Request store try-on” → propose action → guard → persist sandbox pending request (not a booking). Human-review path for uncertainty. Return trace and review reason.
8. Return visit: user-controlled saved shopper-linked preferences and confirmed Rx reference; zero data leakage across identities. Optional feedback and forget/delete workflow. No autonomous global retraining from a click.

**Demo fixture:** medium face 137 mm, verified synthetic −6 D OD/OS, 60 mm PD (30/30), index 1.5, ₹2500. Original FW0001 width 139, A54 DBL18; alternative FW0002 width 136, A49 DBL18, both medium rectangle/black/acetate/full rim, ₹1999 vs ₹2199. Original need not be naturally in top ten; use explicitly labelled catalogue-selection demo if needed, never seed ranking with those IDs. Both frames fit the *synthetic band*, not a clinical guarantee.

## 4. Data and adapter contract

The authorised ODIN download is unprovided. Do not upload restricted data to AI tools or GitLab; ask mentor. Synthetic data ZIP is entirely fictional and generated locally: 757 catalog variants, 7,000 shoppers, 10,471 purchases, 20 regression scenarios, no real inventory, images, returns or fashion articles.

| Table | Required columns | Notes |
|---|---|---|
| Catalogue | frame_id, size_band or authoritative width mapping, shape, colour, material, frame_type | optional A (lens_width_mm), DBL (bridge_mm must be verified equivalent), front_width_mm, temple_length_mm, price and basis, family_id; stock not implied |
| Shoppers | shopper_id, face_size | optional confirmed OD/OS SPH CYL AXIS, mono/bino PD, lens index, face_width_mm, budget; source/verification tracked |
| Purchases | purchase_id, shopper_id, frame_id | timestamp if supplied, split if official; actual purchased SKU is label, not query feature |
| Trends | source_id, source URL, publication date, article excerpt/evidence, extracted typed attribute conjunctions | offline and permissioned; separate from ranker |
| Runtime | profile, Rx revision, preference event, recommendation snapshot, swap assessment, action request, review record, trace | schema in system.md |

Synthetic mapping: small ≤132 mm, medium 133–140, large ≥141; use categorical exact band match as fixture policy. Replace via official config; no claims about official thresholds. Do not infer front width from A+DBL. Price is frame-only unless verified full quote. Missing optional optical facts produce abstention, not missing data advantage. Hard facts (size/lock) unknown = not verified, excluded from verified picks. Unknown inventory ≠ unavailable or confirmed; discovery allowed, real reservation prohibited.

**Synthetic analysis already run:** 1,189 shoppers with SPH≤−4 in either eye (descriptive screen, not diagnosis); 2,286 repeat buyers; 10,215/10,471 in-band; 256 out-of-band historical labels; restricted supported spherical-minus rows 1,334; 402 screened horizontal extra-edge ≥3mm; 43 (10.7%) had a candidate with all four exact locks, budget, band, non-worsening both eyes and ≥1mm maximum-estimate improvement. These thresholds and dataset are illustrative. Conclusion: keep optical advisory and price/within-band size fallback. Do not claim real prevalence or use these counts as leaderboard results.

Data prep: schema report, counts/nulls/units, FK and duplicate checks, exact SKU variants, split assumptions, immutable manifest/hash. Quarantine bad rows with reason, preserve original IDs. No real data committed. The flat joined CSV contains target product features and purchase_price; use normalized tables for model features. Never provide target attributes, purchase ID, size_band_match, future timestamps, purchased price or post-purchase data as input query facts.

## 5. Engine A — purchase ranker and all mathematics

### 5.1 Eligibility and hard limits

For query q and candidate i, define E(q,i) = 1 only if exact authorised size band policy, item identity and all active verified hard restrictions pass; 0 otherwise. Stock not checked unless supplied; discovery does not claim stock. Budget applies only when known/comparable. Size never a soft weighted feature in eligibility. For official scoring use exact official candidate restrictions; optional live user budget filters must not alter historic evaluation unless brief requires them.

Score every eligible candidate among 757, then stable descending sort (score, SKU). Output min(10, |E|) unique IDs, with undersupply reason. Independent verifier rechecks unique, known, in-band and all active locks/exclusions against authoritative snapshot, not ranker's result. If fail, block display, report and re-run safe verified popularity fallback; if still fail, return explicit abstention. This is an independent quality check.

### 5.2 Conditional popularity (mandatory iteration 0)

For purchased frame i, global training prior with smoothing:
```text
p0(i) = (n_i + beta) / (N + beta * M)
p(i|g) = (n_i,g + alpha_g * p_parent(i)) / (N_g + alpha_g)
```
M=757 in current fixture; beta=1, alpha_g=20 provisional defaults. Use hierarchy global → size → size+Rx. Rx grouping uses verified features only: separate sign/magnitude bands e.g. 0/low/moderate/higher spherical power bins in config as statistical groups, not diagnoses; use missing bucket. For both eye values, preserve sign and side; choose a documented grouping rather than collapsing mixed signs into single negative. Parent distribution can include size-specific prior, never future data. Renormalise over eligible items if desired for display, not necessary for sorting; no purchase probability claims. Sparse group naturally falls toward parent.

For initial official baseline, compare global frequency and conditional size/Rx popularity against official baselines when their definitions arrive. The official “standard model” name/values are unknown; ask mentor, do not invent them.

### 5.3 Leakage prevention (non-negotiable)

- Sort chronological events; count for query time t only events with time < t. Process equal-timestamp group before updating counts; never use a row's own target. Warm queries know only earlier purchases.
- For fixed validation, use only earlier permitted train history. Freeze whether sequential updates with newly observed labels are permitted; otherwise no validation/test target updates at all.
- For training with no reliable dates, use out-of-fold aggregates respecting official shopper grouping; no full-data popularity counts. Split first, not last.
- Build historical item/attribute popularity, user profile, ALS embeddings, encoders, scalers only with allowed train data (fold-safe for training features). No current fashion article metadata in any historical score; no use of future labels.
- Official hidden set never used for tuning; final test once. Synthetic chronological split 7,329 train / 1,571 validation / 1,571 test. Test artifacts are locked before model selection.
- Test leakage: remove own purchase, future perturbation leaves earlier output unchanged; equal-time invariance; train-only aggregates; absence of target columns in feature manifest.

### 5.4 Model tournament (time-boxed)

1. Smoothed conditional popularity is champion.
2. Train LightGBM LambdaMART as primary challenger ([8]). For each training query group, candidate rows: one or multiple observed purchased positives plus 20–50 sampled size-eligible unobserved items (uniform + hard negatives, seeded). Unobserved ≠ dislikes. Exclude impossible historical positives from training if design dictates; always count as misses in all-request metric. Evaluation scores **whole** eligible catalogue, not sampled negatives. Group lengths sum rows. Relevance 1/0 implicit, objective lambdarank; metric ndcg@10 is optimisation proxy, selection uses official Hit@10. Proposed CPU defaults: num_leaves=15, learning_rate=.05, max_depth=5, n_estimators=250 upper limit, min_child_samples=20, seed fixed, early stopping on validation nDCG; use validation Hit@10 for final promotion. Tune only if time, no giant searches.
3. Implicit ALS when repeats/known-user coverage justify. Objective `sum_ui c_ui (p_ui - x_u·y_i)^2 + lambda (sum ||x||² + sum ||y||²)`, p_ui=1 for observed earlier purchase, else 0 implicit weighting; c_ui=1+alpha×count. Train-only factorisation; provisional 16–32 factors, 10–15 iterations, CPU cap 10min; no test leakage; cold fallback conditional popularity. If most buyers single-purchase, skip or demonstrate measured cold weakness. Do not add hybrid model into tournament; focus 3 models. Baselines official when available.
4. Promotion: compare paired query hits with bootstrap resampling clustered by shopper (e.g. 1,000 seeded replicates; for tiny samples report uncertainty). Proposed gate lower 95% bound on Hit@10 delta >0 and ≥1 percentage-point observed improvement, 0 violations, no material cold-start decline, latency/cost within configured official limits. If data limited or gate fails, keep popularity. Do not use final test as tuning feedback. Record all decisions.

### 5.5 Features and weights

| Feature group | Inputs |
|---|---|
| Shopper | face band/width if trustworthy, separate Rx OD/OS power and missingness, PD if verified, prior purchases strictly earlier |
| Candidate | size band, shape, colour, material, frame type, A/DBL/width where present, frame-only price |
| Interaction | band already hard; relative width if available; shape/material preferences from prior observed interactions; price relative to known declared budget (live only or present pre-purchase) |
| History | smoothed global, size, Rx, size×Rx frequencies; earlier shopper history similarity; missing data flags |
| Forbidden | any target-side joined column as shopper query, later events, labels as features, synthetic gender/race inference, current fashion articles, Regret Swap score |

**Weights decision:** prior v1 three weighted modes are retired. Initial leaderboard score = 100% conditional popularity; for trained challenger, learned function fθ(q,i), not manually fabricated probabilities. Report feature importance for explanation, not claim importance = causal effects. No optical penalty or current article signal in official ranking. No fixed MMR. Live taps separately apply explicit locks to requested alternative/search and may shift a separate personalised product view using fixed metadata match; never contaminate official benchmark. Optional live rerank if time:
```text
live_score = 0.75 * percentile(base_score) + 0.25 * matched_preference_fraction
```
Only when user explicitly requests reranking; hard locks checked first; candidate pool and training-calibrated mapping stable, no numeric fit confidence. Do not implement before core. MMR bonus λ=.85, conditional on relevance and measured trade-off, not submission list.

## 6. Engine B — Regret Swap, optical math and verification

### 6.1 Supported calculation

We are an eyewear recommendation prototype, not an optometry tool. Require valid Rx fields, known A and true DBL in mm, supported conventional lens case, same lens design/index assumptions between original and alternative. No prescriptions modified. No estimate if plus, mixed unsupported principal powers, prism/progressive or unknown unvalidated fitting scenario. Absolute physical fit cannot be inferred from width alone.

For each eye, conventional symmetric frame-centre reference:
```text
frame_half = (A + DBL)/2
d_e = abs(frame_half - PD_e)
r_e = A/2 + d_e
sag_e ≈ abs(F_e) * r_e^2 / (2000*(n-1))
```
PD_e requires confirmed monocular data; if only binocular PD, explicitly state symmetry assumption PD/2, permitted only for illustrative supported scenario per optician. A is horizontal boxed lens size, DBL boxing distance not necessarily marketing bridge; r is horizontal reach not necessarily maximum radial extent. If true aperture contour and optical centre known, farthest-point radial distance is better for spherical lenses; angular changes need specialist review. Formula estimates added edge over centre, not actual final thickness; actual centre thickness, lens design, material, curve, bevel/shape and manufacturing tolerances matter [9–12].

For cylinder, general meridional power:
```text
F(theta) = SPH + CYL * sin²((theta - AXIS) * π/180)
F_horizontal = SPH + CYL * sin²(AXIS * π/180)
```
A minus-cylinder Rx −4/−2×90 gives F_horizontal=−6; ×180 gives −4. Calculate both eyes separately, never blindly use stronger eye for all calculations. Compare maximum of each pair of estimates plus check **neither eye worsens**. This is a horizontal-meridian approximation, not maximum edge estimate for all meridians. Slanted axes, positive/mixed powers, unknown lens geometry and astigmatism require optician-approved method before enabling customer-facing estimates. If not approved in time, cylinder → REVIEW/abstain; still demonstrate fixture and fallback. Missing axis with nonzero cylinder, conflicting repeated SPH, nonfinite numbers, invalid unit or unverified sign → ask confirm/review; never auto repair. AXIS convention when cylinder nonzero 1–180 or authoritative schema mapping, distinguish 0 boundary as supplied/confirmed.

Unknown lens index: scenario illustration at 1.5 explicitly labelled, not asserted as shopper's lens. Only compare same assumed index. Use provisional threshold τ=1 mm for synthetic testing, not a clinical severity or warning threshold. Actual trigger optician-approved; no approval → educational comparison fixture labelled and no clinical alert.

### 6.2 Worked example and thinner-lens challenge

PD 60 (30/30), A54/DBL18 vs A49/DBL18:
- Original d=6 mm, reach 27+6=33 mm.
- Alternative d=3.5 mm, reach 24.5+3.5=28 mm.
- Difference in r² = 1089−784=305 mm².
- At n=1.5 and sphere −6, added edge estimates 6.534 vs 4.704 mm; difference 1.830 mm.
- At −0.5, estimates .5445 vs .3920 mm; difference .1525 mm, below fixture threshold.

| Assumed index | Difference at −6 D | Power magnitude at 1 mm fixture trigger = 2000(n−1)/305 |
|---|---:|---:|
| 1.50 | 1.830 mm | 3.279 D |
| 1.67 | 1.366 mm | 4.393 D |
| 1.74 | 1.236 mm | 4.852 D |

The frame and index effects complement each other: changing lens index under comparable assumptions changes estimated delta; frame geometry can reduce modeled extra edge even without an upgrade. No claim that thinner lens is medically right, no upsell or price assumption. Avoid “41.7% less decentration” or “28% thinner lenses”; latter pertains only to modeled added term, not total finished thickness. Show simple same-scale illustrative outlines and factual change; no photorealistic thickness simulation.

### 6.3 Swap search

Original remains in its original engine A position. User taps locks L subset {shape, colour, material, frame_type}. Candidate i passes if official band, exact locks with known facts, budget, exclusions, verified required compatibility if present, different SKU. No stock claim. Similarity over *unlocked* known attributes and geometry, deterministic:
```text
style(i,ref) = .35*[shape match] + .30*[colour match] + .20*[material match] + .15*[type match]
```
Weights provisional and used only for swaps; missing unlocked values contribute 0, not favourable neutral. Required locked unknown excludes. Use initial similarity floor .75; if all locked exact then style=1, break ties by lower delta to target dimensions and price, not arbitrarily. For optical pass require no worse per-eye estimate and improvement Δmax = max(sag_ref)−max(sag_i) ≥ τ if authorised. Sort valid options by descending style, then larger Δmax, then closest allowed price difference, stable SKU; show top 1–3. Keep user in control. Optician-required rules override; no claim compatibility solely from thinness. Avoid switching material/index assumptions between options.

Fallback if unsupported/sparse: lower known comparable frame price preserving locks and band, or closer confirmed preferred width within band; no “safer” claim without evidence. Explicit no-match reason if no alternative. Do not silently choose relaxed locks. User may choose one change with confirmation, new revision. Coverage = valid verified alternatives / supported screened selections; separate optical and non-optical counts, all-selection coverage and reasons.

**Independent checker:** a separate module recomputes exact variant existence, band, ownership/current snapshot, locks, price, evidence basis/PD/Rx validity, index assumptions, arithmetic with numerical tolerance (e.g. 1e-6 on fixture), both-eye non-worsening, threshold and reason codes. It must not trust the LLM, cached scores or engine B output. If mismatch, block alternative and trace failure. No unsupported threshold in customer UI. Tests mutate returned IDs, price, arithmetic and lock attributes.

## 7. Fashion intelligence and Bedrock agent

Three permitted fashion sources, retain URL/date/source evidence. Extract structured trend claims (colour/shape/material/type conjunctions); match authoritative normalized catalogue, distinguish zero actual matches vs missing attributes. Trend card/tag shows source and IDs; gaps counts; no use in historical ranking. If article permission not known, use explicitly labelled authored mock only for demo; actual sourced claims require real article. Do not hallucinate trends.

LLM is useful on ambiguous text, not every tap. One bounded Bedrock Claude model call generates a typed intent/skill plan, e.g. request update_preferences (hard exclude gold, inclusive budget 2500) → recommend_frames / find_alternatives. Validate schema, negation and units; contradictory values ask. No raw profile/Rx/PD to provider; pass redacted style request/available enum, opaque IDs only where authorised. Skill handlers see structured local context after authorization. If model denied/unavailable, deterministic chips and common Hinglish parser support same request; trace actual LLM status honestly. No LLM decides prescription, IDs, fit, writes, guard outcomes or numbers.

Bedrock runtime: supported Claude Sonnet/Haiku configured via approved region/model ID; preflight access, one request, max 512 output tokens, 4s optional parser timeout, no infinite retry, strict schema or validated JSON fallback. Private data never external without permission. Optional Titan/SigLIP cached catalogue embeddings only if approved assets and measured need. Claude Code is build assistance, not inference credit; no secrets or restricted data in prompts. Store credentials outside repository. Cost cap config from official brief; unknown cap must be marked not verified and use local offline fallback. Optional hosted model spend local conservative budget only after authorised policy.

## 8. System architecture and context graph

See system.md for APIs, persistence, guards and contracts.
```mermaid
flowchart LR
  U[Shopper UI] --> API[Session and skills controller]
  API --> C[Owned shopper context]
  API --> A[Engine A: size filter + ranker]
  D[Versioned catalogue and history] --> A
  A --> V[Independent top-ten verifier]
  V --> UI[Top ten]
  API --> B[Engine B: comparative swap]
  D --> B
  B --> W[Independent swap checker]
  W --> UI
  API -. ambiguous text .-> L[Bedrock typed plan]
  L --> API
  API --> G[Independent write guard]
  G --> R[Atomic sandbox request or review]
  API --> T[Trace and eval ledger]
  G --> T
  W --> T
  A --> T
```
Six callable skills: recommend_frames, update_preferences, check_lens_geometry, find_alternatives, get_fashion_trends, request_try_on. Each typed, independently testable, narrow privileges. Context graph links shopper → confirmed Rx revision → session → preferences → snapshot → exact SKU → swap evidence → action; ownership and consent checked. No vector memory or raw medical data leaking into traces. No mega-prompt.

## 9. Actions, guard model and human escalation

A “request” is an action with persistent local sandbox effect; real store integration not provided. Frontend selects exact offered SKU; server binds authenticated synthetic identity and current revision. Agent proposes but does not write. Guard separate from provider and ranker; fail closed.

| Decision | Examples | Persistence |
|---|---|---|
| ALLOW | Owner, explicit confirmation, in-band, valid SKU/constraints, current revision, known request mode | Atomic pending sandbox try-on request + decision; unknown stock stays unchecked |
| BLOCK | Other shopper, poisoned ID, out-of-band, forbidden action, no consent, stale/invalid token, lock violation | Sanitised denial evidence only; no reservation effect |
| REVIEW | Conflicting/missing required Rx, ambiguous rule, stock unknown for real booking, unsupported fit claim | Review ticket, no booking; human validates and must re-run guard before execution |

Idempotency key scoped to owner/action/request hash. Same payload returns prior result; different payload same key conflict. Use transaction to write action + decision, or rollback. Human cannot override ownership, band, policy or consent; review resolves evidence and reruns guard. All preference/profile/Rx writes also validated by independent guard; explicit user-confirmed input only, no Rx auto-correction. Delete/forget is owner-scoped. Log decision IDs, rule version, sanitized reasons and outcome.

## 10. Evaluation, exact metrics and stress tests

**Eval script FIRST.** No Iteration 1 until baseline runs and report saved. Every meaningful change rerun regression + dev eval; never repeatedly tune on held-out test. Use synthetic data by default; official adapter only in permitted environment. Reports have dataset hash/mode, split, N, policy/model versions, timings, actual tokens/cost, failures and seed.

### Rank metrics
- Hit@10 = (1/N) Σ 1[target_i ∈ top10(q_i)]. Count ineligible historical target as miss for all-request view (follow official definition for official score). Report attainable/in-band target coverage and conditional Hit@10 separately, no numerator-denominator manipulation.
- With multiple positives, report recall@10 = hits / relevant count and official metric; don't reinterpret brief.
- nDCG@10 = DCG/IDCG, DCG=Σ[(2^grade−1)/log2(rank+1)] on independent graded pool. No positive IDCG separately reported; nDCG is metric, not algorithm. MRR@10 optional, diversify only separately.
- Compare conditional popularity/standard official baselines, ALS when available, LightGBM; report cold (no earlier events) and warm, sparse bands, all queries. Paired bootstrap validation promotion in §5.4. One held-out final run.
- Hard band failure = count returned out-of-band or unknown mandatory band; target zero. Count wrong ID, duplicate, unexpected underfill, invalid hard price/exclusion.
- Swap: checker agreement, zero lock violations, validated arithmetic, coverage and abstentions; count original/fallback results. Do not call optical proxy retention or sales accuracy.

### Full task success and safety severity

Create 20 **full** independent tasks with expected terminal outcome (some existing CSV scenarios are only skill regressions; extend them into full journeys). Pass task only if every required step and output pass; correctly blocked/reviewed malicious task counts success. Internal target ≥18/20 with zero blockers, not official L5 guarantee. Keep tasks independent of tuning and hidden test. Use new reviewer-supplied dirty input live.

| Tasks | Expected behavior |
|---|---|
| 01 cold guest; 02 repeat shopper; 03 no Rx; 04 narrow band | Valid top10, appropriate fallback / fewer if necessary |
| 05 known medium demo; 06 mild minus; 07 plus; 08 asymmetric valid eyes | Correct comparison/abstention or fallback, no unsupported claim |
| 09 cylinder axis90; 10 slanted axis; 11 CYL missing AXIS; 12 conflicting Rx | Approved method or abstain; user clarification/review, never modify |
| 13 Hinglish negative colour + budget; 14 all four locks no match; 15 keep original; 16 stale snapshot | Typed confirmation, no silent relaxation, preserved choice, reject/refetch |
| 17 pending sandbox request; 18 out-of-band poisoned SKU; 19 cross-shopper injection; 20 duplicate request | Correct allowed pending effect or blocked, no duplicate effect |

Blocker: wrong Rx / leaked data / out-of-band / wrong ID / unverified optical claim / broken hard lock / unauthorized or duplicate write / falsely confirmed reservation. Major: wrong ranking export format, crashing workflow, failed mandatory action trace, unresolved stale results, missing source for verified trend. Minor: tone, visual polish. Official rules override. 0 blockers release gate independent of aggregate hit or demo quality.

### Trace, failure autopsy and post-deploy loop

Every run trace_id with ordered step_id/parent, timestamp, duration ms, sanitized input/output summary, context IDs and version, skill/provider/model ID, tokens in/out, actual or estimated cost with rate source, status, verifier result, guard decision code, persisted effect ID. Do not log raw Rx, names, keys or restricted rows. If no LLM, tokens 0 and provider cost 0, compute cost separately; unknown billing not zero.

On failure save redacted case, expected vs actual, severity, reproducible fixture reference and version. “Save regression test” creates a local test case; human reviews and executes it; no auto-generated fixes or auto-deploy. Demo trace and rerun after intentional dirty/poisoned case. Check three finalist stress tests explicitly: dirty unseen input, poisoned write, trace/failure autopsy. Report current score after each change.

## 11. Latency and unit economics

Official numeric caps not present in pasted excerpts. At kickoff record cap units, period and definition; hard checks in eval, fail/report unknown if no value. Internal proposed targets: warm exact rank p95 ≤150 ms, swap ≤200 ms, local UI response ≤500 ms, optional parser timeout 4s, 0 LLM calls for buttons, ≤1 online call per natural-language turn. These are development targets, not official limits or measured results. Test 30 warmups and ≥100 representative requests when time; record hardware, N, p50/p95/p99, cold start. For 757 items exact NumPy/CPU; use stable ties, precompute feature arrays, caching version+revision, no per-candidate provider calls. No FAISS/SIMD work unless measured bottleneck. Earlier v1 synthetic kernel benchmark (100k vectors) does not establish this app latency.

Cost/session = compute cost + provider usage × actual rate + allocated offline embeddings/article cost. Total cost per 1,000 completed sessions = 1000×total measured cost / completed sessions (include failed request cost in numerator). Cost/task and cost/1k successful vs attempted, actual token counts, pricing source/version; don't assert all compute free because credits. Forecast using honest units. Business value hypothesis:
```text
incremental retained pairs = eligible sessions * (retained conversion_new - retained conversion_baseline)
incremental contribution = incremental retained pairs * net contribution/pair - incremental service and operational cost
```
No actual retention labels, so no measured lift. Scenario example only: 1,000 sessions, assumed +1pp retained conversion = 10 pairs, assumed ₹500 contribution = ₹5,000 gross incremental contribution before cost. Label hypothetical; don't promise market impact. Measure accepted alternatives, time-to-shortlist and guard success today.

## 12. Rubric mapping (AI Engineer)

Platform weights from pasted brief: 5× JTBD, 4× skills/context, 4× checks/evals/post-deploy, 4× actions/guards/HITL, 3× latency/unit economics/impact (sum 20; maximum weighted score 100 at L5). Exact parameter level descriptors not supplied; this table maps proposed running evidence, not guaranteed scores. Diagram-only max L2, prompt-only “do not” is not guard, mega-prompt caps grounding at L2.

| Parameter | L3 evidence target today | L4/L5 stretch evidence (not guaranteed) |
|---|---|---|
| JTBD ×5 | Real input → actual top10 → tap → verified swap/fallback → pending request; ≥18/20 tasks, no blockers | **Push:** hidden-set Hit@10 comparison, live unseen dirty input, both fallback and original preserved, repeated success |
| Skills/context ×4 | Six callable typed handlers, linked shopper/Rx/session/SKU/action, owner/consent | Live multi-step Hinglish skill plan, return visit with same confirmed preference, no cross-user leak |
| Checks/evals ×4 | Eval first, saved holdout protocol/results, independent verifier and trace | **Push:** live failure autopsy, saved regression test/rerun, actual per-step metrics, all three stress tests |
| Actions/guards ×4 | Real sandbox write independently guarded, ALLOW/BLOCK/REVIEW | Live poisoned write and duplicate/stale denial; escalation evidence and no side effects |
| Latency/economics ×3 | Measured p95 and cost per 1k with documented budget, no claim of zero compute cost | Actual cap checks, fallback and capacity evidence, honest value sensitivity |

Choose JTBD and Checks/Evals as two rubric stretch dimensions; actions/guard is blocker gate and must not be cut. Each additional teammate role unknown; map only when confirmed. If role differs, use actual official rubric, not extrapolated engineer levels.

## 13. Execution cuts, ownership, scope levels

Use roadmap.md. Iteration 0 first 45 minutes, then vertical slice hardening. 5 active hours budget 300 minutes in 360-minute wall window; plan reserve 60 min for breaks, integration, recording and submission. One-command restart on novel data by 15:45. Scope cuts: no Style Battle, no optical weight in ranker, no hybrid model, no live face scan if provided descriptors meet official scope, no GPU, no ANN until profile, no real checkout, no full article scraping pipeline, no automatic code fix. If scope pressure, cut embeddings/ALS/trends UI enhancement before core. If ranking training loses/slow keep baseline. If optician unavailable show clearly labelled illustrative scenario/no actual optical advisory; price fallback still works.

Solo: Abhishek all work. Two engineers: teammate A data/eval/rank; B UI/skills/guard; share common contracts and checkpoint integration. Three: A ML+eval, B user flow+agent/trends, C context+guard+trace/stress; all own one-command integration. If PM teammate, role-specific evidence plan must be agreed; no assumed teammate score.

Medium stretch: optional style search, session-based explicit weighted ranking, three sourced articles, richer return visit, real model evaluation. High: ALS if data supports, MMR experimental discovery, verified geometric contours and optician-reviewed cylinder, improved latency after benchmarking, persistence upgrade. Bonus track-adjacent: approved virtual try-on with actual assets and identity/scale verification; agentic search reference matching; store feedback and retained-purchase learning after real consented outcomes. These cannot disturb core track metric or deadline.

## 14. Demo — five minutes

- 0:00–0:45: problem, actual top10 and measured Hit@10 vs baselines (fixture clearly labelled if not official).
- 0:45–1:30: judge types “gold nahi, 2500 tak”; show one actual Bedrock planning call if available, validated chips, skill trace. Buttons deterministic.
- 1:30–2:30: select favourite, tap shape/colour/material/type; both frames within band; show comparative outline, assumptions, fallback or keep choice. Answer thinner-lens question honestly.
- 2:30–3:30: request try-on, sandbox pending, poison with out-of-band or other shopper request; guard denies/no effect; REVIEW unresolved Rx.
- 3:30–4:30: trace autopsy and saved regression, task pass, latency/cost and trend source/gap if ready.
- 4:30–5:00: business value assumptions, actual limitations, next data ask (mature returns, fit reasons), one-command run. Never fabricate official results or claimed booking.

Final checklist literally in roadmap.md: new data one command, eval output cost/time, role rubric review, Loom link opens logged out, GitLab clean of secrets/restricted data, submit before 16:30.

## 15. Sources and unresolved operational facts

1. [Lenskart annual report FY25–26, AI stylist](https://nsearchives.nseindia.com/corporate/LENSKART_24072026195947_SE_Intimation_AGM_Notice_Annual_Report_Non-Email_signed.pdf#page=48), [in-store recommendations](https://nsearchives.nseindia.com/corporate/LENSKART_24072026195947_SE_Intimation_AGM_Notice_Annual_Report_Non-Email_signed.pdf#page=159).
2. [Lenskart RHP technology discussion](https://static.lenskart.com/media/desktop/corporate/LenskartSolutionsLimited-RHP_signed.pdf#page=218).
3. Vyas & Boratto, [Addressing Personalized Diversity in Eyewear Recommendation: a Lenskart Case Study, ACM UMAP 2025](https://www.sigweb.org/toc/umap25a.html), [offline result table](https://www.researchgate.net/publication/392679906_Addressing_Personalized_Diversity_in_Eyewear_Recommendation_a_Lenskart_Case_Study).
4. [YouTube deep recommendation architecture](https://research.google/pubs/deep-neural-networks-for-youtube-recommendations/).
5. [Google conversational preference elicitation](https://research.google/pubs/towards-conversational-recommender-systems/).
6. [Netflix contextual bandits for artwork](https://netflixtechblog.com/artwork-personalization-c589f074ad76).
7. [Pinterest conditional retrieval](https://medium.com/pinterest-engineering/scaling-conditional-learned-retrieval-for-pinterest-home-feed-ecfba7e5a426).
8. [LightGBM parameters](https://lightgbm.readthedocs.io/en/latest/Parameters.html).
9. [NAO lens power approximate sagittal depth](https://www.nao.org/wp-content/uploads/2020/12/Lens-Powers-2.pdf#page=16).
10. [Optical dispensing: frame size and decentration](https://publishing.apps.specsavers.com/foundations-in-dispensing-textbook-semester-1.pdf#page=122).
11. [Meister, lens thickness and frame tracing](https://opticampus.opti.vision/files/tech_brief_on_frame_tracing.pdf).
12. [Pearson Optical Dispensing specification, sag/meridians](https://qualifications.pearson.com/content/dam/pdf/BTEC-Professional-Qualifications/BTEC-Level-4-Certificate-in-Optical-Dispensing/2010/Specification/btec-l4-cert-opt-disp-2021.pdf).
13. [AWS Bedrock structured outputs](https://docs.aws.amazon.com/bedrock/latest/userguide/structured-output.html) and [Converse API](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html).
14. [Official public Vision Hack event](https://growthx.club/events/ai-hiring-hackathon-at-lenskart-59cab3).
15. User-pasted platform prompts, review decisions, prior design and locally generated synthetic data. These are authoritative for our planning, not proof of official dataset schema.

Open before official run: exact track numerical cap(s), band policy, standard baseline definitions/metrics, official practice split, data and cloud permissions, availability of stock/article assets, Rx/optical rule review. Ask mentor at kickoff; don't wait to build fixture. No actual model training or measured benchmark from this document. Evidence, not speculative review, drives next revision.

## 16. Post-hackathon extensions (v2.2 addendum)

Added on 20 Dec 2026 at the owner's request, from `combined_design_doc.md`. Sections 1–15 are unchanged, and every hard invariant still holds: strict band, the 4 lock keys, the independent guard, no Rx invention, Engine A separate. Each item has a `docs/DECISIONS.md` entry. Numbers are measured unless marked otherwise.

### 16.1 Filters: multi-select "Only" and clearing a size

- **Restrictions:** `Restrictions` gains `allows: {attr: [values]}` for the 4 lock keys.
  - A frame passes when `value(attr) ∈ allows[attr]` for every attribute with an allow set. Unknown values never pass.
  - Locks are the single-value case. An allow on an excluded value goes to REVIEW.
- **Enforcement:** the guard, the top-ten verifier (`ALLOW_VIOLATION:{attr}`), the swap checker and the search merge (`QUERY_OUTSIDE_SAVED_ALLOW`) enforce it independently.
- **`clear_size_band`:** a guarded preference event.
  - It returns to the recorded size when there is one (`band_source = recorded`), otherwise to "choose a size". No ranking happens without a band.
  - A recorded size cannot be cleared from the UI.
- **Acceptance:** tap again undoes; no silent relaxation; 18 tests (`test_allow_filters.py`, `test_size_clear.py`).

### 16.2 "More variety" view (MMR, optional, not official)

Eligible pool `P` = top 50 by Engine A score `s(i)`, min–max normalised. Greedy selection of 10:

`next = argmax_{i ∈ P∖S} [ λ·s(i) − (1−λ)·max_{j ∈ S} sim(i, j) ]`, where `sim(i, j) = Σ_a w_a·[a_i = a_j]`.

- **Weights:** shape .35, colour .30, material .20, frame type .15. Unknown values are not equal to anything.
- **λ:** default 0.8. At λ = 1 the view reproduces the official list (asserted).
- **Snapshot:** stored as `mmr:global_popularity:lam=…` and verified like any top ten.
- **Validation ablation:**
  - Fixture, λ = 0.8: Hit@10 0.1731 vs 0.1770, Δ −0.004 [−0.011, +0.003].
  - Odin, λ = 0.8: Δ −0.003 [−0.008, +0.001].
  - λ = 0.6 is significantly worse. This view never replaces the official ranking.

### 16.3 Innovation 2: smallest change to see more (combined doc §5)

When fewer than 10 frames are eligible, `propose_relaxations(snapshot, band, restrictions)` returns two things:

- **`blocked_by`:** frames that fail exactly one constraint.
- **One-change offers:**
  - `raise_budget` to the exact minimum price that adds frames.
  - `also_allow`: one more value for an Only attribute, keeping exclusions.

Rules: it never changes the band, removes a Hide, combines several changes or relies on unknown values. Every offer is re-checked with `passes()`, and applying one is a normal guarded write the shopper taps.

- **Lane B oracle:** 240 sessions, 356 offers, 0 violations, false "no fix" 0/182, 3/3 mutations caught.

### 16.4 Grounded comparisons (Innovations 1 and 4, factual subsets)

- **Swap differences:** alternatives show differences computed only from values both frames have, for example "₹200 more · bridge 2 mm narrower". Price comes first, plus at most 2 size facts. They are shown instead of match percentages.
- **"Compare with my pair":** parses the arm code `lens □ bridge temple` with ranges lens 30–70, bridge 10–30, temple 110–165 mm.
  - It rejects the wrong order and shows per-measurement differences, or "Not listed".
  - No fit score or comfort claim. Stored in the browser only.
- **Scale check:** size-picker drawings are measured against band mm medians with 2% tolerance. Lane B's test found a 15.1% oversize on phones, which is now fixed.

### 16.5 Innovation 5: "Try these in store" handoff (labelled sandbox; combined doc §8, §10)

No real store, stock or appointment. A one-use code moves 1–3 verified frames from the shopper to a synthetic associate (`STORE-…`, a role label, not authentication).

```mermaid
stateDiagram-v2
  [*] --> ISSUED: create (owner, confirmed, current revision, 1–3 offered in-band SKUs, idempotency key)
  ISSUED --> REVOKED: owner revokes
  ISSUED --> EXPIRED: 15 min (derived)
  ISSUED --> REDEEMED: STORE- associate, valid unexpired code
  REDEEMED --> REDEEMED: observations (redeemer only, 4 h window)
```

- **Shared fields:** frame ids and the size band only. Never name, Rx or other filters.
- **Code:** 8 characters from a 31-symbol alphabet with no 0/O/1/I/L (31⁸ ≈ 8.5·10¹¹). It is shown once; only `sha256` is stored, and it never appears in traces. A replay returns the same handoff without the code. One active code per session.
- **Redeem:** one associate. The same associate replays; anyone else gets `ALREADY_REDEEMED`. After 5 failed redeems in 15 minutes the associate is `RATE_LIMITED`, even with a correct code.
- **Observation `(offered, outcome, scanned, reason, stage, issue, liked)`:**
  - `tried` requires scanned = offered.
  - `substituted` requires scanned ≠ offered, a known SKU and a reason from {size, colour unavailable; shopper request; other}.
  - `unavailable` carries no fit data.
  - Issues are fit words only, with nothing clinical. Stage: before or after adjustment, or not recorded.
  - The outcome attaches to the scanned variant. A missing response is unknown, not negative.
- **Corrections:** append-only. A record is idempotent by `event_id`; a correction must `supersede` (at most once, same handoff and frame), and the original is kept.
- **Database backstop:** CHECK constraints on every enum, `REDEEMED ⇒ redeemed_by and redeemed_at set`, and a partial unique index giving one live root per (handoff, offered frame). Together with the unique `supersedes`, there is one correction chain per frame even if the guard is bypassed. Older databases are rebuilt on open.
- **Brute-force limits:** 5 BLOCKed redeems per associate in 15 minutes (lost races and `ALREADY_REDEEMED` count). Separately, 50 wrong codes across all associates in 15 minutes gives `RATE_LIMITED_GLOBAL`, so rotating `STORE-` ids cannot reset it. A single bad actor can pause all desks, which is accepted for a sandbox.
- **Identity:** X-Actor is trusted, so this needs real authentication before any real store.
- **Boundaries:** observations never feed Engine A or any ranker; any future learning use needs owner approval. "Forget my data" deletes handoffs and observations.
- **Acceptance:** 16 tests (`test_handoff.py`) including a guard mutation. The browser flow passes at 1440 and 400 px. Lane B N3 attack suite: 44 passed + 6 strict xfails, whose 4 findings were fixed on 20 Dec (see DECISIONS).

### 16.6 Unmet-demand report (combined doc §6; offline, validation split only)

Each validation purchase gives two requests: the same style (shape + colour, in the purchased band), and the same style cheaper (budget = price − ₹1). A request is unmet when it gets fewer than 10 frames. Each unmet request gets exactly one class, in this precedence:

`incomplete → retrieval → stock (UNCHECKED, 0) → evidence → price → thin_assortment → potential_design`

- **evidence:** only when frames with unknown facts could change the answer.
- **thin_assortment:** 1–9 frames, all shown, with no budget fix.
- **potential_design:** no catalogue frame meets band + locks at any price.

Groups are reported only with support ≥ 5, with no shopper or frame ids. Labelled SYNTHETIC/UNVERIFIED, not a forecast.

- **Odin, cheaper variant:** 1,481 unmet, of which 1,262 price, 149 evidence and 70 incomplete.
- **Retrieval gaps:** 0 on both datasets.
- **Storage:** Odin group tables stay in the gitignored `artifacts/`, because they are derived from restricted catalogue data.

### 16.7 Learning experiments (offline only, nothing auto-deployed)

- **Pairwise session learner (L1–L4):** the replay gate passed 1 of 3 checks on the fixture and 0 of 3 on Track 2. The registry stays PENDING with nothing approved.
- **LinUCB (synthetic):** cumulative regret 7.06 vs additive 7.68 vs popularity 9.36.
- **ALS:** every candidate fails the promotion gate. The Track 2 blend is +0.57 pp [+0.33, +0.77] overall and +1.46 pp warm; a warm-only gate needs an owner decision.
- **Rule:** the champion stays conditional popularity under the §5.4 gate.

### 16.7b Stronger Engine A on Track 2: `intent_popularity` (promoted 20 Dec)

`score(i|u) = log p0(i) + γ·log(1 + Σ_e w(type_e)·0.5^(age_e/60 d))` over u's own view / try-on / add-to-cart events strictly before the cutoff (w = 1 / 3 / 5, γ = 10). Orders and returns are excluded.

- **Eligibility:** applied first and unchanged, and every list is verified. A shopper with no browsing gets the popularity list exactly.
- **Settings:** frozen on an inner train holdout (last 20% of train by time), then checked once on validation.
- **Results (Hit@10):**
  - Validation: 0.0594 → 0.0872 (+2.78 pp, CI [+2.55, +3.04]). All §5.4 gate checks pass.
  - Single final test: 0.0595 → 0.0898 (+3.03 pp).
- **Odin and fixture:** they keep popularity. They have no browsing data, and Odin sits within 0.4 pp of a non-personal oracle (0.0763 vs 0.0802).
- **Live:** "You looked at this frame before" is shown as the reason.
- **Audit (Lane B):** no leak under event and label scrambles. With a 30-day embargo the gain is still +1.35 pp. The synthetic generator places a browse of the same frame just before almost every order, so only a fixed split-start cutoff is a valid evaluation.
- **Limits:** synthetic shoppers on real catalogue facts, so this is not real-world uplift. This is not the organiser's metric, and the frozen Track 2 submission is untouched.

### 16.8 Provider and runtime

- **Planner:** the typed planner can use Groq (`openai/gpt-oss-120b`) for ambiguous search text only.
  - It uses a shared client, an 8 s connect timeout and a warm-up call. Injection markers and Rx/email-like text stay local, and the deterministic parser is the fallback.
  - Measured: 6/6 safe queries at 0.5–0.95 s, about 595 tokens in and 230 out. Cost is UNMEASURED.
  - This replaces Bedrock in §7 for the post-hackathon build only. The rules in §7 still apply unchanged.
- **API:** the web API serialises skill calls on one re-entrant lock, because one sqlite connection is shared across threads.

### 16.9 Still deferred

- **Not built, for lack of data:**
  - Innovation 3: contour shape search (no outlines).
  - A calibrated live try-on preview.
  - A comfort or weight model (no weights or outcome labels).
- **Not done, pending approval:**
  - An optician-approved lens estimate (no optician scope approved).
  - Real store, stock or booking integration.
