# Metrics verification (Agent B, independent QA, 19 Dec 2026 ~16:25–16:38 IST)

Scope: validation split only. The final held-out test was **not** re-run. Nothing under `artifacts/eval/` was modified; my checks read cached artifacts and recompute in memory.

## 1. Ranking quality: Hit@10, NDCG@10, MRR@10

**Formulas** (`src/framewise/evals/personalized_eval.py:25-45`). One relevant item per query (the purchased SKU), rank `k` = 1-based position in the top 10, `None` if absent:
- Hit@10 = #(k ≤ 10) / n
- NDCG@10 = Σ 1/log2(k+1) / n. With one relevant item IDCG = 1, so this is correct; no normalisation is missing.
- MRR@10 = Σ 1/k / n
- **Denominator** n = all validation queries, including misses (all-request, not attainable-only): correct and conservative.

**Independent recomputation** (my own loop and formulas over the models' top-10 lists; same frozen pre-validation history `history_before("validation")`; asserted no test rows in history):

| Dataset | Model | n | Hit@10 | NDCG@10 | MRR@10 | Matches cached? | Duplicate-SKU lists |
|---|---|---|---|---|---|---|---|
| fixture `842b5bba` (constrained) | global_popularity (champion) | 1571 | 0.1770 | 0.0981 | 0.0740 | ✅ all 3 | 0 |
| | personalized_v0 | 1571 | 0.1770 | 0.0979 | 0.0738 | ✅ all 3 | 0 |
| ODIN `035a12e6` (unconstrained) | global_popularity (champion) | 1572 | 0.0763 | 0.0346 | 0.0222 | ✅ all 3 | 0 |
| | personalized_v0 | 1572 | 0.0744 | 0.0341 | 0.0221 | ✅ all 3 | 0 |

Cached source: `artifacts/eval/personalized_vs_global_{synthetic,odin}_validation.json`.

**Weighted selection** (`src/framewise/flags.py: normalize, combined_scores`). Weights 60/25/15 are normalised to sum to 1; negatives are clipped to 0; an all-zero sum falls back to 100% Hit@10. A metric that is disabled or missing for any model has its weight redistributed proportionally. If Hit@10 ends up with no weight, the mode forces Hit-only. Recomputed: fixture global 0.6·0.177 + 0.25·0.0981 + 0.15·0.074 = **0.141825** (reported 0.14182 ✅); ODIN global = **0.05776** (reported 0.05776 ✅). The champion is #1 under the defaults on both datasets.

**Findings:**
- M1 (minor): `_metrics` divides by `n` without a guard. An empty cohort (e.g. no warm shoppers on a new dataset) raises `ZeroDivisionError` in `hit_at_5`, before the NDCG/MRR try/except, so the whole comparison crashes rather than falling back. Expected: return `None`/"n=0" for an empty cohort. Fix: `if n == 0: return {"n": 0, ...}`.
- M2 (minor, disclosure): the weighted score is a cached-metric presentation. It never promotes a model (correct, documented). The 60/25/15 weights are authored and unvalidated; say so wherever the combined score appears.
- M3 (info): `latency_ms.p95` in `personalized_eval` uses `lat[int(0.95*(n-1))]` (floor). `bench._pct` uses rounding. Both are nearest-rank variants; the differences are negligible at n ≥ 120 but should be stated if compared.

## 2. Accuracy protocol and held-out
- Fixture = CONSTRAINED (serving-equivalent band filter); ODIN = UNCONSTRAINED (no shopper band in the source). Labelled in every report ✅ (`runner.py` protocol line).
- Held-out (run once, 14:50 IST, `system.md §9.12`): ODIN 0.0804; fixture 0.1668 all-request / 0.1708 attainable. I did not re-run it. I checked only that the reported fractions are consistent: 126/1567 = 0.0804 ✅, 262/1571 = 0.1668 ✅, ODIN cold 81/1007 = 0.0804 and warm 45/560 = 0.0804 ✅ (coincidence disclosed).
- Validation results were unchanged across Agent A's later releases and my budget fix (0.177 / 0.0763 in `*release-candidate*`, `*agentB-budget-fix*`, `*flags-*`, `*mrr-*`).

## 3. Latency

| Measurement | Value | Status | Boundary |
|---|---|---|---|
| E2E journey, no LLM, n=120 (`bench_*`) | ODIN p50 192 / p95 356 ms; fixture p50 177 / p95 272 ms | **MEASURED** | one warm process on a Windows laptop; SQLite writes included; UI render, network and concurrency excluded; no separate warm-up runs (design asked for 30), so the first run is included |
| Live Bedrock `interpret_text`, n=20 | p50 2,732 / p95 4,276 ms (Bedrock step p50 2,766 / p95 4,326) | **MEASURED** | sequential, home network, n=20 (p95 ≈ 2nd-highest value) |
| Ranker only | p95 ≈ 0.05–0.13 ms | MEASURED | in-process |
| Official latency cap | — | **UNVERIFIED** | not supplied |

## 4. Cost (`artifacts/eval/economics.json`)
- Tokens per call are **MEASURED** from persisted traces: 1,064–1,276 in / 113–126 out.
- The rate ($5 / $25 per 1M in/out tokens for Opus 4.5) is an **ESTIMATE**: Anthropic's published price, not verified on the AWS Bedrock pricing page for the `us.` cross-region profile. Regional or cross-region Bedrock pricing may differ. The file itself is labelled "MEASURED tokens × ESTIMATED rate" ✅.
- Arithmetic re-checked: 1,276·5e-6 + 126·25e-6 = $0.00953/call (reported 0.00954 ✅); 1,064·5e-6 + 113·25e-6 = $0.00814 ✅. So $8.1–9.5 per 1k sessions *if* each session makes exactly one text call. Deterministic journeys: provider $0; compute **UNMEASURED**.
- Correct framing: "estimated $8–10 per 1k LLM-assisted sessions at list price; provider $0 for tap-only sessions". Do **not** say "measured cost".

## 5. Verdict
All reported ranking metrics reproduce exactly. The formulas and denominators are correct. The weighted-score maths and normalisation are correct. Latency is measured with stated boundaries. Cost is a clearly labelled estimate. No inflated claim found in the metric artifacts. Two minor robustness/disclosure items (M1, M2).

## 6. Model comparison (validation split; all measured; same frozen history and protocol)

| Model | Fixture Hit@10 (cold / warm) | ODIN Hit@10 (cold / warm) | Paired Δ vs champion, CI95 | Rank p95 | Status |
|---|---|---|---|---|---|
| **Global eligible popularity** | **0.177** (0.178 / 0.1757) | **0.0763** (0.0683 / 0.1053) | — | 0.12 ms | **Champion** (D5, D16) |
| Conditional popularity (size × Rx) | 0.163 (0.1676 / 0.1571) | 0.0674 (0.0585 / 0.0994) | — (lower on both) | 0.08 ms | Baseline; the size+Rx conditioning level causes the loss (ablation, D5) |
| LightGBM LambdaMART v2 (uniform negatives, 150 rounds) | 0.1349 (0.1389 / 0.13) | 0.0649 (0.061 / 0.0789) | fixture −4.20 pp [−5.81, −2.61]; ODIN −1.15 pp [−2.05, −0.26] | 6.4–7.3 ms | Gate failed → not promoted (D16) |
| personalized_v0 (popularity + own history) | 0.177 (0.178 / 0.1757) | 0.0744 (0.0683 / 0.0965) | fixture 0.00 pp [−0.63, +0.63]; ODIN −0.19 pp [−0.55, +0.19] | ≈ ms | No gain → not promoted; A/B demo arm B only |
| ALS | — | — | — | — | Cut (D17): 21.8% warm, sparse, library absent |

NDCG@10 / MRR@10 (validation): fixture global 0.0981 / 0.0740 vs personalised 0.0979 / 0.0738; ODIN global 0.0346 / 0.0222 vs personalised 0.0341 / 0.0221. The champion is ≥ every challenger on every metric. Held-out (once, champion and conditional only): ODIN 0.0804 vs 0.0779; fixture 0.1668 vs 0.1534, so the ordering holds out of sample.

**Why the champion is retained:** it is highest or tied on Hit@10, NDCG@10 and MRR@10 on both datasets. No challenger passes the pre-declared paired gate (CI lower bound > 0 and Δ ≥ 1 pp). It is 50× faster than LightGBM. And it degrades transparently for cold shoppers, who are 78% of ODIN validation. Sources: `artifacts/eval/tournament_*_v2_uniform_fixed150_*.json`, `personalized_vs_global_*_validation.json`, `system.md §9.12`.
