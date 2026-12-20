# M1: context-aware bandit (LinUCB), offline and SYNTHETIC

LANE B, 20 Dec 2026. Roadmap line 129. Code: `src/framewise/learning/bandit.py`. Tests: `tests/test_bandit.py` (12).

**Every number on this page is SYNTHETIC.** No logged propensities exist for Framewise. Rewards come from the authored, seeded click model already used in L2, so no claim here holds for real traffic: neither real-world nor off-policy.

**Serves nothing.**
- No served path imports `learning.bandit`; `test_official_paths_do_not_import_bandit_or_ablation` checks this.
- `recommend_frames` is identical before and after a full bandit run (`test_recommend_frames_unchanged_by_bandit_run`).
- The Track 2 submit is byte-identical (below).

## Setup

Command: `python -m framewise.learning bandit --n 300`.
- **Data:** fixture sha `842b5bba5543c5b6`, history = train split only, seed 20261220.
- **Scale:** 300 validation buyers with a band; 5 rounds of 10 frames.
- **Runtime:** 22.7 s + 2.6 s load.

| Item | Definition |
|---|---|
| Arms | Eligible frames in the shopper's band. Every served slate is re-checked with `verify_top10`, and must hold 10 distinct frames |
| Context (49 dims) | `[x(f), x(f) ⊙ profile, pop_pct(f)]`: `x` is the 24 interpretable features (`learning/features.py`); `profile` is the mean `x` over the shopper's train-split purchases (zeros when cold); `pop_pct` is the popularity percentile |
| Simulated reaction (SYNTHETIC) | Click p = 0.10 + 0.50·match; like p = 0.4 if match ≥ 0.75; dislike p = 0.3 if match ≤ 0.25. Match is the share of 4 attributes equal to a hidden seeded taste, the same taste as L2 |
| Common random numbers | One uniform draw per (shopper, round, frame, kind). Every policy that shows a frame in a round sees the same reaction to it |
| Bandit reward | click + like − dislike per shown frame |
| Session learners | Receive the same events (session weight 0.5, the bound) |
| Regret | Expected clicks of the best possible slate (top 10 by click p) minus expected clicks of the shown slate, accumulated over rounds |
| LinUCB | Shared ridge model (λ = 1), Sherman–Morrison updates, state reset per shopper, prior θ₀ = popularity weight 1 |
| ε-greedy | Same model with α = 0; each slot is swapped for a random unshown eligible frame with probability ε = 0.1 |
| Taste-blind control | LinUCB with α = 0.5, given the same reward values shuffled across the shown frames |

## Results (SYNTHETIC)

| Policy (SYNTHETIC) | Cumulative regret r1…r5 | Final cumulative regret [95% CI] | Taste-match r1…r5 | Final taste-match [95% CI] | Overlap with official | Verifier |
|---|---|---|---|---|---|---|
| popularity (official) | 1.87 / 3.75 / 5.62 / 7.49 / 9.36 | 9.363 [9.173, 9.565] | 0.239 flat | 0.239 [0.224, 0.254] | 1.00 | 100% |
| LinUCB α=0.1 | 1.87 / 3.49 / 4.86 / 6.02 / 7.06 | **7.062** [6.821, 7.294] | 0.240 / 0.289 / 0.340 / 0.381 / 0.406 | 0.406 [0.385, 0.430] | 0.12 | 100% |
| LinUCB α=0.5 | 1.88 / 3.50 / 4.89 / 6.07 / 7.08 | 7.079 [6.859, 7.286] | 0.237 / 0.290 / 0.337 / 0.378 / 0.411 | **0.411** [0.388, 0.435] | 0.10 | 100% |
| LinUCB α=1.0 | 1.88 / 3.56 / 5.05 / 6.35 / 7.51 | 7.511 [7.319, 7.714] | 0.237 / 0.279 / 0.315 / 0.354 / 0.382 | 0.382 [0.359, 0.406] | 0.09 | 100% |
| ε-greedy ε=0.1 | 1.86 / 3.49 / 4.89 / 6.14 / 7.29 | 7.290 [7.057, 7.522] | 0.241 / 0.289 / 0.335 / 0.364 / 0.383 | 0.383 [0.362, 0.406] | 0.09 | 100% |
| additive (session) | 1.87 / 3.46 / 4.93 / 6.33 / 7.68 | 7.678 [7.443, 7.906] | 0.240 / 0.295 / 0.321 / 0.334 / 0.343 | 0.343 [0.322, 0.366] | 0.57 | 100% |
| pairwise (session) | 1.87 / 3.55 / 5.01 / 6.37 / 7.63 | 7.629 [7.374, 7.882] | 0.240 / 0.278 / 0.322 / 0.342 / 0.361 | 0.361 [0.338, 0.385] | 0.43 | 100% |
| taste-blind control | 1.88 / 3.77 / 5.60 / 7.40 / 9.14 | 9.143 [8.938, 9.350] | 0.237 / 0.236 / 0.248 / 0.254 / 0.266 | 0.266 [0.247, 0.284] | 0.11 | 100% |

Paired difference in final cumulative regret vs additive (SYNTHETIC; negative = less regret):

| Policy | Δ cumulative regret [95% CI] |
|---|---|
| LinUCB α=0.1 | −0.616 [−0.842, −0.387] |
| LinUCB α=0.5 | −0.599 [−0.810, −0.379] |
| LinUCB α=1.0 | −0.167 [−0.367, +0.034] |
| ε-greedy ε=0.1 | −0.388 [−0.602, −0.163] |
| pairwise | −0.049 [−0.198, +0.113] |
| popularity | +1.685 [+1.497, +1.880] |
| taste-blind control | +1.465 [+1.229, +1.713] |

**Reading** (SYNTHETIC):
- **LinUCB vs session learners:** LinUCB with α 0.1–0.5 accumulates about 0.6 fewer missed expected clicks over 5 rounds than the additive learner. That is roughly 8% of additive's cumulative regret.
- **Exploration:** α = 1.0 explores too much over only 50 impressions.
- **Signal check:** the taste-blind control is close to popularity, so the gain comes from the reaction signal, not from re-scoring.
- **Cost:** LinUCB keeps only about 10% of the official top 10 by round 5; the session learners keep 43–57%.
- **Simulator bias:** the simulated taste is drawn independently of what real shoppers bought, so this simulator structurally rewards leaving the popularity list. Real purchase data (L3, M2) shows popularity is hard to beat. The regret gap is therefore an upper bound on what exploration could buy, under an assumption that favours it.

## Off-policy check on our own synthetic logs (SYNTHETIC)

- **Logging policy:** 0.5 uniform over the official top 10 + 0.5 uniform over the eligible pool. Propensities are known because we set them.
- **Data:** single-item impressions, 20 per shopper, 6,000 in total. Clicks come from the same click model, and truth is computed from the known click probabilities.
- **Clipping:** weights clipped at 50.

| Target (SYNTHETIC) | Truth | Clipped IPS [95% CI, by shopper] | SNIPS | Effective n | Matched impressions | Clipped share of matched |
|---|---|---|---|---|---|---|
| pop_top1 | 0.2183 | 0.2176 [0.1666, 0.2716] | 0.2030 | 334.0 | 334 | 0.0 |
| profile_top1 | 0.2192 | **0.1567 [0.1117, 0.2049]** | 0.2121 | 214.9 | 224 | 0.018 |
| uniform_official_top10 | 0.2197 | 0.2149 [0.1989, 0.2316] | 0.2096 | 3196.7 | 3197 | 0.0 |

**Reading:**
- **Matched targets:** the estimators recover the truth for targets inside the logging policy's high-propensity region, with effective n in the hundreds to thousands out of 6,000.
- **`profile_top1`:** this target often picks frames outside the official top 10, where a weight is 1 / (0.5 / pool size), i.e. several hundred. With 1.8% of matched weights clipped at 50, clipped IPS is biased low and its CI misses the truth. SNIPS (0.212) lands close.
- **Takeaway:** off-policy estimates for policies far from the logging policy are fragile even with perfectly known propensities.
- **Validity:** no real logs exist. These estimators say nothing about real traffic, and any future real logging would need recorded propensities.

## Verification
- `tests/test_bandit.py` (12 tests): Sherman–Morrison matches a direct inverse; the prior equals the popularity order; rewards override the prior; the exploration bonus shrinks with data; bad hyperparameters are rejected; on a toy log with known propensities, IPS/SNIPS recover the truth and clipping is counted.
- Fixture tests: labelled SYNTHETIC; every slate verified; regret ≥ 0; signal beats the control; deterministic; bad ε rejected; `recommend_frames` unchanged; official paths don't import the module.
- Full suite **560 passed** (203.7 s). Track 2 submit sha256 `68ff7ec4fd2cf1a04fdf84898b06a2d04d096a4c2e9823192a674b604f7a9f98`, byte-identical (details in `ALS_ABLATION.md` § Invariants).

## Open for the owner
Serving a bandit is not proposed. It would need real logged propensities, an exploration budget the owner accepts, and the guard/verifier path. The evidence here is synthetic only.
