# N4: independent leakage and robustness audit of intent_popularity (Track 2)

LANE B, 20 Dec 2026. Audits LANE A's `rank/intent.py` (unchanged by this work).

**Verdict: no leak found.** All 7 checks were run on Track 2. Every invariant held, and each deliberately broken model in the tests was caught. The validation gain reproduces exactly. It is not concentrated at the cutoff and it is not a knife-edge.

One data property needs to be on record for any future evaluation. In this synthetic generator, 95.7% of orders have a browse of the same frame within 1 hour before the order. Any protocol that sets the cutoff at the order time would therefore inflate Hit@10 heavily. The current fixed split-start cutoff avoids this; see §4.

## How it was run

- Code: `src/framewise/evals/intent_audit.py`. Tests: `tests/test_intent_audit.py` (9 tests on the fixture with synthetic browsing; no restricted data).
- Track 2 command, one process per part to stay within memory: `python -m framewise.evals.intent_audit --parts <scramble|labels|probe|robust> [--test-sample 10000]`. The first single-process run was stopped by the host for low memory; the event logs are now built one at a time.
- Inputs: dataset `2ffcae2a6345fcaa`, config `config/track2_app.yaml` (hash `2ac1512b3a86c8c0`).
  - LANE A's first validation report had config hash `f3b460625e46e9df`, because the champion line was added after that run. LANE A then regenerated the report under the current config (`artifacts/eval/intent_tournament_track2_validation_20261220T094107Z.json`). The result is identical: Hit@10 0.0872, CI [+2.55, +3.04]. No settings were re-selected.
- Raw reports, aggregates only, gitignored: `artifacts/agent_b/intent_audit_track2_{scramble,labels,probe,robust}_20261220T09*.json`.
- **Test-split policy:**
  - The test split gets list checks only. No test Hit@10 was computed and no test label was read.
  - For the label scramble, the test rows are permuted blind.
  - Test-split event injection uses seeded random in-band frames, not the frames those shoppers bought.
  - Test lists cover a seeded sample of 10,000 of the 168,729 shoppers with any browsing. The sample includes shoppers whose browsing is all after the cutoff, so a leak of future events would show.
- Validation lists cover all 25,476 validation purchase rows.

## 1. Event scramble: PASS

Each variant changes the event log only at or after the split start. The lists must not change.

| Variant | Validation (25,476 lists) | Test (10,000 lists) |
|---|---|---|
| Delete every event at or after the cutoff (validation 1,374,426 events; test 676,771) | 0 changed, byte-identical | 0 changed, byte-identical |
| Permute shopper, frame and type among those events and re-stamp them at random times in the next 30 days | 0 changed | 0 changed |
| Inject an add_to_cart at the cutoff and after it (validation: the frame each shopper bought, 1 s before the order; test: a random in-band frame) | 0 changed | 0 changed |

## 2. Label scramble: PASS

Frame ids are scrambled on the purchase rows of the evaluated split and every later split. Earlier splits stay unchanged, because they are legitimate history.

| | Validation (50,952 rows scrambled) | Test (25,476 rows scrambled) |
|---|---|---|
| permute | 0 changed | 0 changed |
| resample (random catalogue frames) | 0 changed | 0 changed |

This audit found a weakness in the plain permutation check. A permutation keeps every frame's purchase count, so it cannot see a leak through popularity counts. The mutation test confirms it: with `history_before` returning all purchases, the permutation check stays unchanged and only the resample check catches the leak. Both variants are now required.

## 3. Same-timestamp edge: PASS, with a positive control

- Track 2 has no event stamped exactly at either cutoff (0 at validation, 0 at test). A synthetic check was therefore needed.
- Setup: for every listed shopper, an add_to_cart was added at **exactly** the cutoff, on their best-scoring in-band frame that is not yet in the list.
  - Result: 0 of 25,476 validation lists changed, and 0 of 10,000 test lists.
- Positive control: the same cart placed **1 s before** the cutoff changed 25,476 of 25,476 validation lists and 10,000 of 10,000 test lists. The check can therefore detect a `<=` bug.
- Mutation test: replacing `<` with `<=` is caught by this check alone, on a log that has no other event at the cutoff.

## 4. Leak probe (validation only)

| | Value |
|---|---|
| Hits: champion → intent | 1,513 → 2,222 |
| Gained / lost hits | 887 / 178 |
| Gained hits whose target was browsed before the cutoff | 887 of 887 (by construction: lifting browsed frames cannot raise an unbrowsed one) |
| Rows whose target was browsed before the cutoff | 2,609 (10.2%); intent hits 43.1% of them |
| Gained hits with the last target browse ≤ 1 h / 6 h / 24 h / 72 h before the cutoff | 4 / 20 / 86 / 224 (of 887) |
| Last target browse → cutoff, gained hits (days) | p5 0.6 · p25 3.0 · p50 28.2 · p75 110 · p95 227 |
| Last target browse → order, gained hits (days) | p5 2.9 · p25 7.2 · p50 47.6 · p75 131 · p95 245 |

Distribution of gained hits by how long before the cutoff the target was last browsed: ≤1 h 4 · 1–6 h 16 · 6–24 h 66 · 1–3 d 138 · 3–7 d 149 · 7–30 d 77 · 30–90 d 168 · >90 d 269.

Embargo ablation: drop all events in the N hours before the cutoff, keeping the cutoff as the reference time.

| Embargo | Hit@10 | Δ vs champion |
|---|---|---|
| 0 h (as shipped) | 0.0872 | +2.78 pp |
| 1 h | 0.0871 | +2.77 pp |
| 24 h | 0.0847 | +2.54 pp |
| 7 d | 0.0749 | +1.55 pp |
| 30 d | 0.0729 | +1.35 pp |

Gain by days from the cutoff to the order:

| Days after cutoff | n | Champion | Intent | Target browsed before cutoff |
|---|---|---|---|---|
| 0–1 | 555 | 0.052 | 0.180 | 36.8% |
| 1–3 | 1,077 | 0.072 | 0.206 | 31.9% |
| 3–7 | 2,118 | 0.063 | 0.133 | 22.2% |
| 7–14 | 4,293 | 0.064 | 0.086 | 8.7% |
| 14–21 | 4,741 | 0.056 | 0.071 | 7.3% |
| 21–28 | 4,815 | 0.060 | 0.074 | 7.3% |
| ≥28 | 7,877 | 0.057 | 0.071 | 6.6% |

**Reading.**
- The gain is not concentrated at the boundary. Only 4 of 887 gained hits depend on a browse in the last hour before the cutoff, and a 1 h embargo costs 0.01 pp.
- Half of the gained hits come from browsing more than 28 days old. Even a 30-day embargo keeps +1.35 pp.
- The gain is largest for orders placed soon after the cutoff, which is what a browse-then-buy pattern predicts. It stays positive at every horizon: about +1.4 pp at ≥28 days.
- Nothing points to events generated from the future order. Such events would sit after the cutoff, and every post-cutoff variant in §1 changed nothing.

**Generator property (diagnostic only; it uses post-cutoff events and never feeds the ranking).**
- 99.8% of validation orders have a browse of the same frame by the same shopper at some time before the order, and 95.7% within 1 hour before it. The median gap is 0 days.
- The synthetic funnel therefore almost always runs view → order in the same session.
- Consequence: any evaluation that uses a per-order cutoff, such as a rolling or "live replay" cutoff at order time, would give intent_popularity a near-certain hit from the in-session view. That number would be an artifact of the generator, not a measure of the recommender.
- The shipped protocol, with one cutoff at the split start, is not affected. Keep it, and never report a per-order-cutoff Hit@10 as a quality claim.
- The live app fits with no cutoff, so it does see the shopper's current-session views. That is legitimate (they are in the past at query time), but on this generator the offline numbers say nothing about how much it helps live.

## 5. Robustness (validation; report only, no re-selection)

| Setting | Hit@10 | Δ vs champion | CI95 (1,000 clustered bootstrap reps) |
|---|---|---|---|
| frozen γ 10, half-life 60 d | 0.0872 | +2.78 pp | [+2.52, +3.05] |
| γ 3 | 0.0806 | +2.12 pp | [+1.91, +2.34] |
| γ 30 | 0.0866 | +2.72 pp | [+2.43, +3.01] |
| half-life 14 d | 0.0782 | +1.88 pp | [+1.70, +2.07] |
| half-life 120 d | 0.0873 | +2.79 pp | [+2.50, +3.09] |
| reference: γ 1000 ("own history first, then popularity") | 0.0856 | +2.62 pp | [+2.32, +2.90] |

- Every neighbour clears the design gate's +1 pp, with its CI lower bound above 0. The result is not a knife-edge.
- Half-life 120 d is 0.01 pp above the frozen point on validation. That is within noise, and by protocol it is **not** a reason to re-select. The frozen settings stand.

## 6. Mutation: the audit catches the bugs it targets (fixture tests)

| Mutant | Caught by |
|---|---|
| Cutoff filter removed (`NoCutoff`) | event scramble: delete_future and inject variants change lists |
| `<` → `<=` (`InclusiveCutoff`) | cart exactly at the cutoff (§3), even with no other event at the cutoff |
| `history_before` returns all purchases | label scramble, resample variant (permute alone misses it, §2) |
| Non-browsers' scores perturbed (`TouchesNonBrowsers`) | fairness: not-browsed lists differ from the champion's |

## 7. Fairness of the comparison: PASS

| Group | n | Champion | Intent |
|---|---|---|---|
| browsed (any event before the cutoff) | 14,915 (58.6%) | 0.0622 | 0.1097 |
| not browsed | 10,561 | 0.0555 | 0.0555 |

- **Not-browsed lists:** 10,561 of 10,561 are byte-identical to the champion's, and 0 differ.
- **Browsed shoppers whose list is unchanged:** 2,096 browsed shoppers still get the champion's exact list, because none of their browsed frames is in their size band.
- **Browsed shoppers start higher:** they already score higher under the champion (0.0622 vs 0.0555). Comparing intent-on-browsed with champion-on-everyone would overstate the gain. The tournament compares like with like (same rows, paired bootstrap), so it is fair.
- **Which champion is compared:** the baseline is global_popularity, which was the Track 2 champion before promotion (`config/fixture.yaml`, inherited).

## Not covered

- **Test-split metrics:** no test hit rates were computed in this audit, by policy. LANE A's single test report was not re-run.
- **Test-list coverage:** test-split list checks used a 10,000-shopper sample, not all 168,729 browsing shoppers. A full run is possible with more memory or time.
- **Real-world benefit:** no claim is made. The data is synthetic, and see the generator property in §4.
