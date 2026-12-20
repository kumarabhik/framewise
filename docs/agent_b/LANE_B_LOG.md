# LANE B decision log (for LANE A to merge into docs/DECISIONS.md / roadmap.md)

Each entry: date (IST), change, evidence, consequence, acceptance, owner. Owner for all entries: Abhishek Kumar (review pending).

## Before the lane split (19 Dec 2026, ~21:30–22:20 IST): Track 2 recommender
- This was made before the file-ownership split. I edited two files that LANE A now owns. `.gitignore` got one line, `/data/track2/`. `docs/DECISIONS.md` got the entry "2026-12-19 22:00 IST — Track 2 dataset: two-stage recommender". No further edits to either file from LANE B.
- Code: `src/framewise/track2/{__init__,data,metrics,models,ranker,__main__}.py` and `tests/test_track2.py`. Evidence: `artifacts/track2/track2_validation_20261219T163605Z.json`, `artifacts/track2/submission.summary.json`.

## B0 — web/e2e browser suite (20 Dec 2026, 01:15–01:27 IST)
- **Change:** new `web/e2e/` Playwright suite: 9 specs, 14 tests, using the local chromium-1223 with swiftshader. Elements are selected by role, name and text only. Any page error or console error fails a test.
- **Evidence:** `npx playwright test` against :8000. The baseline during the restyle had 3 failures, all caused by my own helper (both headings visible at once), and I fixed it. After the restyle: 14/14 pass, twice. After LANE A's fixes: 14/14. Carousel auto intervals 2005/2004/2005 ms; first auto change 2011 ms after a Next click. No overflow at 400/720/1440. Screenshots in `web/e2e/screens/`.
- **Consequence:** LANE A applied fixes A, B, C, D, G and H from the report.
- **Acceptance:** 14/14 pass with zero page or console errors.

## B1 — official hard caps checked in code (20 Dec 2026, 01:28–01:35 IST)
- **Change:** new `src/framewise/evals/caps.py`, one rule for every report. A null cap, or a cap that isn't VERIFIED with a `source_reference`, gives UNVERIFIED. A verified cap with an unknown measurement gives NOT MEASURED. Only a verified, measured cap gives PASS or FAIL. A cap of 0 is a real cap. Wired into:
  - `evals/runner.py`: `cap_checks` in the JSON plus an "official caps:" line in the markdown. I also fixed the `x or "UNVERIFIED"` fallbacks, which turned a real 0 cap into UNVERIFIED.
  - `evals/bench.py`: `cap_checks` using the measured e2e p95. Cost per 1k is NOT MEASURED because compute is unpriced.
  - `evals/tournament.py`: `cap_checks`. The 150 ms gate is still labelled an internal dev target, not an official cap.
  - `track2/__main__.py`: `cap_checks` all UNVERIFIED. Track 2 caps are "measured on the day", and ms_per_10_picks is a batch mean, not a p95.
- **Evidence:** `tests/test_caps.py` has 31 parametrized tests, covering unverified and boundary values, cap = 0, NaN and bool measurements, a status without a source, and the shipped configs never passing. Full suite: 358 passed (131.7 s). `python -m framewise eval --data-dir data/synthetic --config config/fixture.yaml --label laneB-caps` gave 24/24 + 24/24, 0 blockers, and printed "official caps: UNVERIFIED (latency_p95_ms=UNVERIFIED, cost_per_1k_sessions=UNVERIFIED)" (`artifacts/eval/eval_validation_20261219T200015Z_laneB-caps.md`). `bench --n 20` measured e2e p95 173.8 ms and still reported cap_checks UNVERIFIED: no official cap.
- **Not changed (LANE A or read-only files):** `cli.py` prints the eval summary without the caps line. Suggested: print `summary_line(report["cap_checks"])`. `dashboard.py:132` hardcodes "142 passed at 14:58 IST", which is stale (the suite now has 358), and the dashboard shows no cap verdicts.
- **Consequence:** the roadmap item "Check official hard caps in code" can be ticked as "checked in code; all caps UNVERIFIED (no official values)". No official pass is claimed.
- **Acceptance:** no code path prints PASS for an unknown or unverified cap (`test_reports_wire_cap_checks`, `test_shipped_configs_never_report_a_pass`).

## B2 — Track 2 schema adapter for the app (20 Dec 2026, 01:40–02:00 IST)
- **Change:** new adapter `track2_public` in `src/framewise/data/adapter.py` (`_load_track2`) and new `config/track2_app.yaml`. It loads `data/track2` or `data/track2/public` into the existing `Dataset`:
  - **Catalogue:** `product_id`→`frame_id`, `rim_type`→`frame_type`, `frame_size`→`size_band`.
  - **Shoppers:** Rx, PD and face width. Shape and proportion are optional.
  - **Purchases:** `events.event_type == "order"`, read through a pyarrow row filter.
  - **Columns read:** only the listed ones. Extra columns are ignored. Name, gender, skin tone, age, zone, city, state and home store are never read.
- **Decisions:**
  1. **Shopper band = the dataset's `size_band`** (`shopper_band_source: dataset`). The organiser derived it as the nearest Lenskart size label to the scanned face width, so it is real per-shopper data, not inferred from purchases. Caveat: the organiser's hit@10 uses a ±5 mm frame-width window, while the app matches size labels exactly. The two can disagree near band edges, so app metrics on this data are not the organiser's metric.
  2. **Organiser-imputed sizes are set to unknown.** `dims_imputed == True` (45 frames) and non-positive values make all four mm columns unknown, quarantined as `DIMS_IMPUTED_BY_SOURCE->unknown`. Missing values stay NaN. Nothing is filled in.
  3. **Returns are not subtracted from orders.** Timestamps are naive in the source and parsed as UTC by `_finalise`, which only matters for ordering.
  4. **Split:** chronological 70/15/15 (no split column). Boundaries: train to 24 Sep, validation 24 Sep–1 Nov, test 1 Nov–3 Dec 2026.
- **Evidence:**
  - `tests/test_adapter_track2.py`: 21 pass. Covers unknown extra columns ignored; 10 renamed required columns across the 3 files each raising `DataSchemaError` that names the column, the file and `schema_mapping`; `schema_mapping` fixing a rename; missing, zero and imputed sizes unknown; only order events loaded; identity columns never loaded; unknown product in orders quarantined; time-ordered splits.
  - Full suite: 379 passed (203.5 s).
  - Real data, `python -m framewise inspect --data-dir data/track2 --config config/track2_app.yaml`: exit 0, 12.5 s warm. 10,000 frames, 200,000 shoppers, 169,837 orders (118,885 / 25,476 / 25,476), 45 quarantined (imputed sizes), 9,955 frames with known lens and bridge.
  - Python peak 135 MB (tracemalloc) for a 46 s cold load.
- **Not changed:** `config/track2_app.yaml` holds no data or secrets, so it needs no `.gitignore` line.
- **NOT RUN here:** `run --evaluate-only` on Track 2. That is B3, in a fresh venv.
- **Acceptance:** unknown columns ignored, renamed columns named in the error, missing geometry unknown. All tested.

## B5 — Explicit-feedback re-rank, offline evaluation with SIMULATED clicks (20 Dec 2026, 01:45–02:00 IST)
- **Change:** new `src/framewise/evals/feedback_eval.py` and `tests/test_feedback_eval.py`. Report: `docs/agent_b/FEEDBACK_RERANK.md`. No change to `feedback.py`, the ranker or the app.
- **Decision:** bounded weights. Each weight must be in [0, 1], the session weight ≤ 0.5, and pop:history stays at the shipped 60:25. Out-of-range, NaN, bool or string weights raise. The click model is authored, seeded and labelled SIMULATED. A taste-blind control separates the effect of the signal from the effect of re-scoring.
- **Evidence:** 19 tests pass, including `test_official_recommend_frames_unchanged_by_feedback` (4 likes and 2 dislikes reach arm B; `recommend_frames` ids are identical). Run on n=300 (fixture sha 842b5bba5543c5b6), 7.1 s:
  - At the shipped w=0.15: taste-match +0.011 [0.008, 0.014], overlap with the official list 0.85, verifier 100%.
  - At the w=0.5 bound: +0.053 [0.044, 0.062], overlap 0.57.
  - The control stays within ±0.003 with every CI including 0.
- **Consequence:** the session view responds in the intended direction, and the official rank is provably untouched. No real-world uplift is claimed.
- **Finding for LANE A:** `experiment.py:62` fits arm B's challenger on all purchase splits, including test (demo only; not the official rank or any reported metric).
- **Acceptance:** met. The report is labelled, weights are bounded, and the official output is unchanged under test.

## B4 — Profiling (20 Dec 2026, 01:30–02:40 IST)
- **Change:** `models.join_keys` (vectorised key join) replaces the row-wise `astype(str).agg("|".join, axis=1)` in `track2/models.segment_popularity` and the lift tables in `track2/ranker.build_features`. Same strings; no logic or feature change. New `scripts/profile_track2.py` (`--save-ref`, `--check-ref`, `--legacy-join`, leakage check) and `scripts/profile_rank.py`. Report: `docs/agent_b/PROFILE.md`.
- **Evidence:** 2,000 validation buyers, cutoff 2026-11-20, fresh processes, 2 runs each.
  - build_features: 233/221 s → 4.8/4.1 s.
  - build_context: 65/84 s → 30/29 s.
  - Candidates, features (rtol 1e-9) and top-10 lists asserted IDENTICAL to the saved pre-change reference in all 4 timed runs.
  - The leakage check passed: all 315,843 events at or after the cutoff were deleted, and the features were unchanged.
  - App `rank/*`: p95 ≤ 1.1 ms on 10k frames, so not optimised.
  - test_track2 + test_caps: 39 pass.
- **Decision:** `rank/*` is left unchanged (already sub-millisecond).
- **Policy finding for the owner:** the Track 2 lift features include `skin_tone`→frame colour, plus gender, age band and zone. The app never reads gender or skin tone. Changing this needs a validation rerun and an owner decision. Not changed.
- **Whole-pipeline identity:** pre-change `submission.csv` sha256 is 68ff7ec4…7a9f98. B3 compares against it.

## e2e after the LANE A UI changes (20 Dec 2026, ~02:45 IST)
- **Specs updated:**
  - `helpers.js`: size buttons now match `/^medium\b/i`.
  - `09-a11y`: the carousel is tabbed on the welcome page, and the shop page is asserted to have no popular carousel.
  - `03-filters`: clears through the "Active filters" chips ("Remove only Round", "Show <colour> again") and asserts that no chip remains.
  - New `10-trends.spec.js`: header toggle and aria-current; card count = API themes (42); each filter chip's count = cards shown; gap cards (9) have no table; a coverage table with its caption has numeric cells (20 cells, 3 zero); returning to the shop leaves the 10 picks identical.
- **Result:** `npx playwright test` 15/15 passed (1.8 min). The first Trends run failed because of a bug in my spec: an expanded card no longer matched the filter. Fixed by pinning the card by its heading.

## B3 — New-data proof on Track 2, fresh venv and push-list copy (20 Dec 2026, 02:05–02:55 IST)
- **Blocker found and fixed via LANE A:** pyproject did not declare pyarrow, scipy, lightgbm or implicit. A venv without implicit silently disables ALS and changes submit output. LANE A added the `track2` extra (applied, confirmed by message). Also added: `als_candidate_source` in the submit summary (`track2/__main__.py`).
- **Evidence** (`docs/agent_b/CLEAN_RUN_TRACK2.md`): 177-file push-list copy, fresh venv `pip install -e ".[dev,api,track2]"` (exit 0, 301 s, pandas 3.1.2 / numpy 2.4.6).
  - `run --evaluate-only` on data/track2 via the adapter: exit 0, 24/24 + 24/24, 0 blockers, caps UNVERIFIED.
  - Renamed `frame_size`: exit 2 for both `run` and `track2 submit`.
  - pytest: 409 passed, 7 skipped (ui/sentence-transformers extras, gitignored odin config).
  - submit → trends → submit: sha256 identical (68ff7ec4…7a9f98), also identical to the pre-optimisation 19 Dec file. ALS active in both. Submit total 239.5 s (was 657.5 s).
- **Consequence:** trends provably never alter the official export. The B4 optimisation is proven byte-identical end to end. The README install line must include `track2` (LANE A done).
- **Acceptance:** all B3 checks PASS.

## L1–L4 — Self-improving recommender, gated (20 Dec 2026, 00:40–06:35 IST)
- **Change:** new package `src/framewise/learning/`.
  - Modules: `features` (24 named features), `pairwise` (L1 learner, WML baseline, pair rule), `simulate` (L2), `replay` (L3), `registry` (L4), `__main__` (CLI).
  - `feedback.session_rank` gains `session_fn` and `dismissed`; defaults unchanged.
  - `experiment.Experiment(session_learner="additive"|"pairwise")`; default `additive`, so the API is unchanged. `Restrictions.allows` is still passed through.
  - Tests: `tests/test_learning.py` (21), `tests/test_learning_registry.py` (30); the recommend_frames invariant test is parametrized over both learners.
  - Report: `docs/agent_b/LEARNING.md`.
- **Evidence:**
  - Full suite 482 passed (188 s).
  - Track 2 submit sha256 68ff7ec4…7a9f98, byte-identical, ALS active.
  - L1/L2: fixture, n=300, SIMULATED, 24.9 s.
    - Round 1: pairwise ≤ additive.
    - Round 5: pairwise > additive (+0.009 at w=0.15, +0.024 at w=0.5), but ≈ WML (CIs include 0).
    - Control drift is small but non-zero. Verifier 100%.
  - L3 (real purchases, test split never read):
    - Retrained global popularity passes the gate in fixture windows 1/3 and Track 2 windows 0/3. Track 2's best is +0.33 pp, CI above 0 but below 1 pp.
    - 0 violations. Cold and warm reported.
  - L4: fixture and Track 2 candidates are PENDING with gate FAILED; neither was approved. The full lifecycle was demonstrated on a scratch registry (forged, bot, approve, idempotent, rollback, refused).
- **Decisions (LANE B scope):**
  - Pairs come only from explicit reactions among shown frames; no reaction is never a loss (design §5.4, unobserved ≠ disliked).
  - Arm B keeps `additive` as the default.
  - Registry state is a pure replay of a hash-chained append-only log.
  - `approve` recomputes the gate from the stored paired hits rather than trusting the recorded flag.
  - One registry per catalogue (Track 2 under `artifacts/models/track2_app`).
  - The registry is not read by any served path.
- **Proposed spec for LANE A (not requested yet; owner decides):** an explicit pairwise "this or that" choice.
  - Event: `pair_choice {session_id, a, b, choice: prefer_a|prefer_b|both|neither}`.
  - Rules: owner-scoped; accepted only when both frames have an impression in this session; dedup on (session, a, b); `undo` deletes the latest of the session's pair choices. No guard op is needed: these are session-view signals, not domain writes.
- **Acceptance:** L1–L4 done-criteria met. Approval, registry wiring and the choice of learner are open owner decisions.

## M1 + M2 — Bandit simulation and ALS/content ablation; e2e 11-variety (20 Dec 2026, ~07:00–09:40 IST)
- **Change:**
  - New `src/framewise/learning/bandit.py` (M1) and `src/framewise/learning/als_ablation.py` (M2).
  - CLI `python -m framewise.learning {bandit,ablation}`.
  - Tests: `tests/test_bandit.py` (12), `tests/test_als_ablation.py` (6).
  - New e2e spec `web/e2e/specs/11-variety.spec.js` (LANE A's MMR view).
  - Reports: `docs/agent_b/BANDIT.md`, `docs/agent_b/ALS_ABLATION.md`.
- **Evidence:**
  - M1 (SYNTHETIC; fixture, n=300; 22.7 s):
    - LinUCB α 0.1/0.5 has the lowest cumulative regret: −0.6 [−0.8, −0.4] vs additive.
    - It keeps only about 10% of the official list; the taste-blind control ≈ popularity.
    - OPE on our own logging policy: clipped IPS misses the truth for a far-from-logging target (`profile_top1`); SNIPS is close.
    - No real logs exist, so there is no off-policy or real-traffic claim.
  - M2 (real purchases, validation only):
    - Fixture: every challenger is worse than popularity (exact repeat 0.89%).
    - Track 2: the blend is +0.57 pp [+0.33, +0.77] overall and +1.46 pp for warm buyers, but fails Δ ≥ 1 pp. ALS is neutral; content is negative.
    - No candidate passes, so nothing was registered.
  - Full suite 560 passed; e2e 16/16; Track 2 submit sha256 68ff7ec4…7a9f98, byte-identical.
- **Decisions (LANE B scope):**
  - The bandit is session-scoped with a popularity prior.
  - Reactions use common random numbers so policies are compared on identical luck.
  - The bandit reward is click + like − dislike.
  - ALS runs single-threaded for determinism.
  - In M2, cold buyers get the champion list (cold Δ = 0 by construction).
  - The gate is not changed. A warm-only gate for the blend would be an owner policy decision; not applied.
- **Acceptance:** M1/M2 done-criteria met. Serving a bandit and pursuing the blend are open owner decisions.

## 2026-12-20: e2e rerun after the Saved / size-clear / ocean UI change, plus new spec 12-saved-size

- Rerun of the 16 existing specs against :8000 (odin): 16/16 passed (1.6 min). No spec edits needed.
- New spec `web/e2e/specs/12-saved-size.spec.js` (LANE A request). Three tests, each at 1440 px and 400 px:
  - Guest: pick a size, tap "<Size>, selected. Tap to clear size". Asserts the POST body op is exactly `{kind: "clear_size_band"}`, the size picker returns, and on mobile the filter drawer is out of the viewport. Then pick Medium and get 10 cards. Uses Narrow when the config has it, otherwise another band (the fixture has small/medium/large).
  - Known shopper: finds a listed demo shopper with band_source "recorded" through the API, then checks the "<Band>, size on file" button is disabled and pressed, with no "Tap to clear size" button. Skips with a reason when no such shopper exists.
  - Saved: save 2 → "Saved frames, 2"; the dialog lists 2; remove 1 → 1 left and the header shows 1; open it (the Saved dialog closes and the product dialog shows the name); Escape closes it, and the frame stays saved.
- Results:
  - Full suite against :8000 (odin): 20 passed, 2 skipped (1.6 min). The two skips are the known-shopper test. odin.yaml sets `shopper_band_source: declared_live`, so no shopper has a size on file there; this is correct, not a bug.
  - New spec against my own :8001 server (fixture config, scratch DB, since stopped): 6/6 passed (16.1 s). This exercises the known-shopper test for real.

## 2026-12-20: N1 relaxation oracle, N3 size-picker scale check (N2 NOT RUN, waiting for the UI)

- N1: `src/framewise/evals/relax_oracle.py` and `tests/test_relax_oracle.py` (18 pass).
  - Ran against LANE A's relax.py (sha256 prefix 14203d442356fd1c): 240 fixture sessions, 356 offers, 0 violations, false "no fix" 0/182, blocked_by matches 240/240, propose p50 4.4 ms / p95 8.7 ms.
  - Mutations (exclusion relaxed, budget +₹1, two-field offer) are flagged on the real module.
  - Details are in docs/agent_b/RELAX_EVAL.md.
- N3: `web/e2e/specs/14-scale.spec.js`.
  - 1440 px passes (within 0.1%).
  - 400 px FAILS: extra_wide is drawn 15.1% over scale, because the odd 5th card spans both grid columns and the SVG is width:100%/max 160px. The fix belongs to LANE A (web/src/styles.css), which was told.
  - The broken-comparison checks fail as required.

## 2026-12-20: N2 done, N3 rerun passes, full e2e

- N3 rerun after LANE A's fixed-width SVG fix: 14-scale 2/2 pass (1440, 400).
- N2: 13-relax.spec.js 2/2 pass. Odin flow: offer "Raise budget to ₹800 (+₹700)" → 1 card, chip "Up to ₹800"; "No black" and "Only clubmaster" are kept; no size or hidden-value offers.
- Full e2e against :8000: 24 passed, 2 skipped (2.4 min). The skips are the known-shopper test, because odin has no recorded sizes.
- Details: docs/agent_b/RELAX_EVAL.md.

## 2026-12-20: 15-my-pair spec (my current pair + alternatives difference line)

- New `web/e2e/specs/15-my-pair.spec.js`: 2 tests × (1440, 400 px), 4/4 pass. Expected texts are computed in the test from /api/frames, not from web/src/pair.js.
  - My pair:
    - "18 52 140" gives an alert containing "30–70" and no table.
    - "52 □ 18 140" gives 3 rows that exactly match the frame's lens/bridge/arm deltas, and fw_pair = {52, 18, 140}.
    - Entering the pair makes 0 API calls. "Change" clears the table and localStorage.
    - After a reload the pair is kept; a frame with no dimensions shows 3× "Not listed".
    - 42–46 requests were checked; none carries the pair numbers.
  - Diff line: Find similar on a pick with full dimensions gave 2 alternatives and 6 facts. All match both frames' API values, and only fields both frames have are mentioned.
  - Observation for LANE A: these are LOWER_PRICE fallbacks, but the price fact is cut by the 3-fact limit, so "₹N less" is not shown and the price-sign branch was not exercised by live data.
- Full e2e against :8000: 28 passed, 2 skipped (odin has no recorded sizes), 2.4 min.
- Rerun after LANE A's price-first diff fix: the 15-my-pair parser now asserts the price is first when prices differ, ≤2 size facts follow, the line starts with a capital or ₹, and facts are matched case-insensitively. 4/4 pass.
  - Live data: 6 facts (2 price, 4 size), e.g. "₹4,200 less · lens width 2 mm narrower · bridge 3 mm wider". The price-sign branch is now exercised.

## 2026-12-20: N2 unmet-demand report (handoff attack tests N3 pending LANE A's interface)

- `src/framewise/evals/demand_report.py` and `tests/test_demand_report.py` (14 pass).
- Fixed protocol: same_style (shape + colour locks from each validation purchase) and same_style_cheaper (price − ₹1).
- Gaps follow the §6 precedence; stock is UNCHECKED; groups need ≥5 shoppers; no ids in the output.
- Added a 7th class, thin_assortment, so that every request gets exactly one class (flagged to LANE A).
- Fixture report in docs/agent_b/demand_fixture.*. The Odin report is in artifacts/ (gitignored) because the catalogue is real.
- Summary: docs/agent_b/DEMAND_REPORT.md.

## 2026-12-20: N3 handoff attack suite and e2e

- `tests/test_handoff_attacks.py`: 44 passed, 6 strict xfails (guard-only invariants).
- `web/e2e/specs/16-store-handoff.spec.js`: 2/2.
- Full pytest: 664 passed, 6 xfailed. Full e2e: 30 passed, 2 skipped.
- Findings sent to LANE A: no DB CHECK on stage/issue/liked/reason; no DB "one live observation per frame"; REDEEMED without a redeemer is allowed; the rate limit is per associate id only; lost races count toward the lockout.
- Details: docs/agent_b/HANDOFF_ATTACKS.md.
- Rerun after LANE A's handoff hardening: the xfails were flipped to plain tests, and global-cap tests were added (trips at 50 across rotating ids, lifts at 16 min, 49 doesn't trip). Attack suite 54 passed; full pytest 677 passed.

## N4: intent_popularity leakage and robustness audit (20 Dec 2026)

- New files: `src/framewise/evals/intent_audit.py`, `tests/test_intent_audit.py` (9 pass), `docs/agent_b/INTENT_AUDIT.md`. No LANE A file was edited.
- Track 2 run, one part per process (the first single-process run was stopped by the host for low memory; scrambled logs are now built one at a time). Reports, aggregates only and gitignored: `artifacts/agent_b/intent_audit_track2_*_20261220T09*.json`.
- Event scramble (delete / permute / inject at and after the cutoff): 0 of 25,476 validation lists changed and 0 of 10,000 sampled test lists. Label scramble (permute and resample): 0 changed.
- Cart exactly at the cutoff: 0 changed. The same cart 1 s earlier changed every list (positive control).
- Leak probe: 887 gained hits, all with the target browsed before the cutoff; 4 depend on a browse ≤ 1 h before the cutoff. Embargo 1 h / 24 h / 7 d / 30 d leaves +2.77 / +2.54 / +1.55 / +1.35 pp.
- Generator funnel: 95.7% of orders have a browse of the same frame ≤ 1 h before the order. Never evaluate with a per-order cutoff.
- Robustness, report only: γ 3 / 30 gave +2.12 / +2.72 pp; half-life 14 / 120 d gave +1.88 / +2.79 pp. All clear the gate; no re-selection.
- Fairness: not-browsed lists match the champion's in 10,561 of 10,561 rows.
- Mutants caught: no cutoff, `<=`, history reading future labels (resample only), non-browsers touched.
- Audit bugs I found and fixed: (1) the test-split label scramble wrongly included validation purchases, which are legitimate history; (2) a permutation keeps purchase counts, so a resample variant was added.
- No test Hit@10 computed; no test label read. Full pytest: 694 passed (277 s).
