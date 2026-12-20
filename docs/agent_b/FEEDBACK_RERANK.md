# B5: Explicit-feedback re-ranking, offline impact (SIMULATED clicks)

**All numbers on this page come from simulated clicks.** No real shopper clicked anything. The click model below is an authored assumption, not fitted to any traffic, so **this page makes no real-world uplift claim.** It only shows whether the separate session view (A/B arm B) moves in the intended direction, how far it moves away from the official list for each bounded weight, and whether it stays eligible and verified.

- Evaluation code: `src/framewise/evals/feedback_eval.py`
- Tests: `tests/test_feedback_eval.py`, 19 passing
- Run (20 Dec 2026, 01:54 IST): `python -m framewise.evals.feedback_eval --data-dir data/synthetic --config config/fixture.yaml --n 300`, 7.1 s
- Artefacts: `artifacts/agent_b/feedback_eval_20261219T202417Z.{json,md}`

## What is being evaluated

`feedback.session_rank` is the code arm B serves. It scores the **same eligible set** as the official list (band and restrictions applied first) as:

`score = w_pop · popularity + w_hist · past-purchase attributes + w_session · live likes/dislikes`

The shipped weights are 0.60 / 0.25 / 0.15. The official Engine A list (`GlobalPopularity`, served by `recommend_frames`) never reads feedback.

## Simulation, seeded and labelled

1. **Data.** Fixture `data/synthetic`, dataset sha `842b5bba5543c5b6`. History is the train split only, and validation labels are never read. The simulated shoppers are the first 300 validation shoppers with a known band, sorted by id.
2. **Hidden taste.** For each shopper, one value per attribute (shape, colour, material, frame type), drawn uniformly from the values present in their eligible pool. Seeded by sha256(seed, shopper, "taste").
3. **Shown list.** The session view with no feedback (w_session = 0).
4. **Reactions to the 10 shown frames,** with m = share of the 4 attributes that match the taste:
   - click with probability 0.10 + 0.50·m
   - like with probability 0.40 if m ≥ 0.75
   - dislike with probability 0.30 if m ≤ 0.25
   - Mean: 4.6 events per shopper.
5. **Taste-blind control.** The same event types and count, placed on random shown frames. This separates the effect of the signal from the effect of re-scoring alone.
6. **Weight grid.** w_session ∈ {0, 0.05, 0.15, 0.30, 0.50}. Popularity and history keep their shipped 60:25 ratio. **Bounds** are enforced by `check_weights`: each weight must be in [0, 1], w_session ≤ 0.5, and the weights must sum to more than 0. A bool, NaN or string weight is rejected before any work runs.

## Results (n = 300, seed 20261220)

The official list's taste-match@10 is **0.239**. Taste-match@10 is the mean share of attributes matching the hidden taste, and it measures agreement with the simulated taste only.

| w_session | taste-match@10 | Δ vs no feedback [95% bootstrap CI] | share of top 10 with ≥ 3/4 match | overlap with official list | verifier pass | taste-blind control Δ [95% CI] |
|---|---|---|---|---|---|---|
| 0 | 0.240 | +0.000 | 3.0% | 0.92 | 100% | +0.000 |
| 0.05 | 0.244 | +0.004 [0.002, 0.005] | 3.3% | 0.89 | 100% | −0.001 [−0.002, 0.001] |
| **0.15 (shipped)** | **0.251** | **+0.011 [0.008, 0.014]** | 3.6% | **0.85** | 100% | −0.001 [−0.003, 0.002] |
| 0.30 | 0.268 | +0.028 [0.023, 0.033] | 4.9% | 0.75 | 100% | −0.001 [−0.006, 0.003] |
| 0.50 (bound) | 0.293 | +0.053 [0.044, 0.062] | 6.9% | 0.57 | 100% | +0.003 [−0.006, 0.012] |

## Reading

- **Direction.** Under this click model, the session view moves towards the simulated taste as the weight grows. The taste-blind control stays within ±0.003 at every weight, with every CI including 0. So the movement comes from the feedback signal, not from re-scoring alone.
- **Cost in drift.**
  - At the shipped 0.15, the session view keeps 8.5 of the official 10 frames on average. Even at w = 0, without feedback, it shares 9.2 of 10, because the history component already reorders.
  - At the 0.5 bound it keeps only 5.7 of 10. This is why the bound exists: feedback can never outweigh popularity and history together.
- **Safety.** Every session list in every cell was eligible (a subset of the official eligible pool), had distinct ids, and passed the independent `verify_top10` (100% across 3,000 lists, both simulated and control).
- **Official list unchanged.** `test_official_recommend_frames_unchanged_by_feedback`:
  - Takes an arm-B shopper, calls `recommend_frames`, then logs 4 likes and 2 dislikes on frames actually shown.
  - Confirms that arm B received 6 engagement events, then calls `recommend_frames` again.
  - The frame ids are identical. The official rank does not read feedback.
- **Size of the effect.** At the shipped weight, +0.011 taste-match over 40 attribute slots per list (10 frames × 4 attributes) is about 0.43 extra matching attributes per list, roughly one every 2.3 lists. Under this model it is modest by design.

## Limits

- The click model is authored. Real shoppers' click/like/dislike behaviour, position bias and fatigue are unknown, so the size of the effect is not transferable.
- There is only one round of feedback, with no multi-round dynamics.
- The shown list is the session view at w = 0. The live arm B also applies a soft price order when a past price range exists, which is not simulated here.
- Synthetic fixture only. On the ODIN data the A/B experiment is demo mode.

## Found while building this (reported to LANE A, not fixed here)

`Experiment._challenger()` (`src/framewise/experiment.py:62`) fits `PersonalizedRanker` on `ds.purchases`, which is **all** splits, including test. In the live demo this only affects arm B's history component, which is not the official rank or any reported metric. But it means arm B's demo history can include purchases after the evaluation cutoff. The offline eval on this page fits on the train split only. A suggested fix is to fit on `ds.history_before("test")` or on purchases strictly before the session time.
