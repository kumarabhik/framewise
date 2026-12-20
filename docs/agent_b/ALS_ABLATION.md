# M2: ALS / content retrieval ablation against the champion

LANE B, 20 Dec 2026. Roadmap line 121.
- **Code:** `src/framewise/learning/als_ablation.py`.
- **Command:** `python -m framewise.learning ablation [--data-dir … --config …]`.
- **Tests:** `tests/test_als_ablation.py` (6).

All numbers come from real historical purchases. The models fit on the train split and are scored on the **validation split only**; the test split is never read, and a scramble test proves it. The metric is the app's exact-size-band Hit@10. Every list is checked by the independent verifier.

## Candidates

All candidates are scored over the same eligible set. Ties break by popularity, then frame id.

| Candidate | Definition | Cold shoppers |
|---|---|---|
| (a) `global_popularity` | Champion (`cfg.scoring.champion`), smoothed counts | n/a |
| (b) `als` | `implicit` ALS on train-split purchase counts: 32 factors, 15 iterations, regularisation 0.05, seed = config seed, single-threaded (deterministic) | Popularity |
| (c) `content_knn` | Cosine between the shopper's mean past-purchase feature vector (the 24 features of `learning/features.py`) and each frame | Popularity |
| (d) `blend` | 0.5·popularity percentile + 0.25·ALS percentile + 0.25·content percentile; a missing part uses popularity | Popularity |

- **Gate** (each challenger vs the champion): paired, shopper-clustered bootstrap (1,000 replicates) and design §5.4: CI lower bound > 0, Δ ≥ 1 pp, 0 violations, cold decline ≥ −1 pp.
- **Cold vs warm:** cold = no train-split purchase. Cold buyers get the champion list from every candidate, so cold Δ is 0 by construction and the decision rests on warm buyers.
- **Missing `implicit`:** ALS and the blend are reported as `SKIPPED: implicit not installed …` and never silently replaced. A test checks this.

## Fixture

Command: `python -m framewise.learning ablation`.
- **Data:** sha `842b5bba5543c5b6`; 7,329 train / 1,571 validation purchases.
- **Runtime:** 8.2 s (ALS fit 0.8 s) + 2.5 s load.
- **Coverage:**
  - Warm share: 44.6% of validation purchases (700 warm / 871 cold).
  - Exact repeat (bought the same frame before): **0.89%**.
  - Warm buyers with a frame of a previously bought shape: 30.9%.
  - Train shoppers: 5,453, of whom 1,344 have 2 or more purchases.

| Model | Hit@10 | Cold | Warm | Δ vs champion [95% CI] | Warm Δ | Violations | p95 ms | Gate |
|---|---|---|---|---|---|---|---|---|
| global_popularity | 0.1770 | 0.1780 | 0.1757 | champion | – | 0 | 0.03 | – |
| content_knn | 0.1330 | 0.1780 | 0.0771 | −0.0439 [−0.0590, −0.0288] | −0.0986 | 0 | 0.14 | FAIL |
| als | 0.1458 | 0.1780 | 0.1057 | −0.0312 [−0.0446, −0.0179] | −0.0700 | 0 | 0.06 | FAIL |
| blend | 0.1610 | 0.1780 | 0.1400 | −0.0159 [−0.0310, −0.0013] | −0.0357 | 0 | 0.75 | FAIL |

## Track 2 (via the `track2_public` adapter, `config/track2_app.yaml`)

Command: `python -m framewise.learning ablation --data-dir data/track2 --config config/track2_app.yaml`.
- **Data:** sha `2ffcae2a6345fcaa`; 118,885 train / 25,476 validation orders.
- **Runtime:** 552.7 s (ALS fit 4.3 s), measured while the full pytest suite was running alongside.
- **Coverage:**
  - Warm share: 38.6% (9,844 warm / 15,632 cold).
  - Exact repeat: **2.48%**.
  - Warm buyers with a frame of a previously bought shape: 61.0%.
  - Train shoppers: 86,583, of whom 23,848 have 2 or more orders.

| Model | Hit@10 | Cold | Warm | Δ vs champion [95% CI] | Warm Δ | Violations | p95 ms | Gate |
|---|---|---|---|---|---|---|---|---|
| global_popularity | 0.0594 | 0.0589 | 0.0602 | champion | – | 0 | 0.17 | – |
| content_knn | 0.0564 | 0.0589 | 0.0525 | −0.0030 [−0.0052, −0.0007] | −0.0077 | 0 | 0.61 | FAIL |
| als | 0.0592 | 0.0589 | 0.0597 | −0.0002 [−0.0020, +0.0016] | −0.0005 | 0 | 0.50 | FAIL |
| blend | **0.0650** | 0.0589 | **0.0749** | **+0.0057 [+0.0033, +0.0077]** | **+0.0146** | 0 | 1.87 | FAIL (Δ < 1 pp) |

**Reading:**
- **No candidate passes the promotion gate on either dataset, so nothing was registered.** `learning propose` was not run for any M2 candidate, and nothing is PENDING from M2.
- **Fixture:** exact repeats are under 1%, and every personalised candidate hurts warm buyers. ALS and content kNN steer warm shoppers toward what they already bought, but they buy something else.
- **Track 2 blend:** this is the only real positive signal. Warm buyers gain +1.46 pp. The overall gain (+0.57 pp, CI above 0) is diluted by the 61% cold buyers, whose lists are unchanged, so it misses the 1 pp overall bar.
- **Track 2 ALS and content:** ALS alone is neutral and content alone hurts. The blend's value comes from combining them with popularity.
- **Comparability:** this is the app metric (exact band), not the organiser's ±5 mm Track 2 metric. The Track 2 LightGBM ranker (23.83% on that metric) is a separate pipeline and is unchanged.

If the owner wants to pursue the blend:
- A warm-only gate would be a policy change: the design gate is over all queries. It needs an owner decision and a DECISIONS entry. I did not apply it.
- Tuning blend weights on validation and then re-measuring on the same validation split would be tuning on the holdout. It would need a fresh window, for example the L3 replay windows.

## Invariants
- **Test split never read:** `test_never_reads_test_split` scrambles every test-split frame and shopper id; the results are identical.
- **Cold fallback:** `test_cold_shoppers_fall_back_to_popularity` checks that every candidate's cold Hit@10 equals the champion's and cold Δ = 0.
- **Missing `implicit`:** `test_missing_implicit_is_an_explicit_skip` checks the explicit SKIP, and that the other models are unchanged.
- **Determinism:** two runs give identical metrics.
- **Full suite:** `python -m pytest -q` gives **560 passed** (203.7 s).
- **e2e:** `npx playwright test` gives **16/16** (2.1 min), including the new `11-variety.spec.js` for LANE A's MMR view. The variety view changed 2 of 10 cards, kept the top card, stayed selected after Hide black, and restored the official 10 when toggled back.
- **Track 2 submit:** `python -m framewise.track2 submit --data-dir data/track2 --out <scratch>/submission_after_m.csv` gave exit 0 and sha256 `68ff7ec4fd2cf1a04fdf84898b06a2d04d096a4c2e9823192a674b604f7a9f98`, byte-identical to `artifacts/track2/submission.csv`. ALS active, 0 list errors, 264.7 s.
