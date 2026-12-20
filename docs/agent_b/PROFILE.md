# B4: Profiling the rankers (measured)

- **Machine:** Windows 11 (10.0.26300), AMD64 Family 23 Model 96 (Ryzen, Zen 2), 16 logical CPUs, Python 3.11.9. Single process, `OPENBLAS_NUM_THREADS=1`.
- **Background load:** the LANE A API server was idle on :8000.
- **Date:** 20 Dec 2026, 01:30–02:40 IST.
- **Scripts:** `scripts/profile_track2.py` and `scripts/profile_rank.py`.
- **Logs:** `artifacts/agent_b/profile_*.log`.

## 1. Track 2 two-stage recommender (candidates → features → rank)

**Setup.** Validation cutoff 2026-11-20, past events before it 4,330,368. The query set is a fixed sample: the first 2,000 validation buyers, sorted by id.

| Stage | Before (cProfile on) | Before, run 1 | Before, run 2 | **After, run 1** | **After, run 2** |
|---|---|---|---|---|---|
| load (parquet, needed columns) | 3.9 s | 2.1 s | 2.6 s | 1.6 s | 1.6 s |
| build_context (popularity, segments, covisit, ALS, history) | 96.7 s | 64.8 s | 83.9 s | **30.3 s** | **29.0 s** |
| candidates (2,000 shoppers) | 17.2 s | 8.8 s | 21.4 s | 10.9 s | 13.4 s |
| build_features (43 features) | 427.2 s | 233.3 s | 221.4 s | **4.8 s** | **4.1 s** |
| rank (LightGBM predict, 100 trees in the profiler) | 1.6 s | 1.1 s | 1.0 s | 1.4 s | 1.1 s |
| **Per shopper: features** | 213.6 ms | 116.6 ms | 110.7 ms | **2.4 ms** | **2.1 ms** |

- **Cold vs warm.** Every run is a fresh process, so model state is cold each time. The OS file cache was warm after the first run.
- **Candidate-time spread.** Candidate time varies between runs (8.8–21.4 s). It depends on ALS and sparse-matrix work and on machine load, and it was untouched by the change.
- **Hot spot.** cProfile, before: 480 of 541 s went to `DataFrame.agg("|".join, axis=1)` / `apply`. That builds a string key per row ("size_band|vision_band|gender", face-attribute lift keys) by creating one pandas Series per row:
  - 29 calls over the 4.3M-row order window and 200k-row shopper frames
  - 2.19M `_ixs` row extractions
  - 3.1M arrow-string constructions
- **Change.** A new `models.join_keys(df, keys)` concatenates columns element-wise (object arrays), with the same `astype(str)` semantics. It is used in `models.segment_popularity` and in the lift tables in `ranker.build_features`. No logic, feature, threshold or model changed.
- **Speed-up.**
  - build_features: ~50× faster
  - build_context: ~2.5× faster
  - full profiled pipeline: from 304–330 s to 38–48 s
  - per key set on 200k shoppers: 0.04–0.30 s vs 13–38 s (13 key sets, each checked identical)

### Outputs kept identical (asserted, not eyeballed)

`--save-ref` stored the candidates, the 43 features and the top-10 lists from the original code (`artifacts/agent_b/t2_ref_before.pkl`, gitignored). Every later run used `--check-ref` and asserted equality: candidates exact, features within rtol 1e-9, top-10 lists equal.

- After run 1: identical
- After run 2: identical
- The two "before" timing runs, which use `--legacy-join` to monkeypatch the original row-wise join back in: identical

The whole-pipeline check is part of B3. The `submit` output before the optimisation has sha256 `68ff7ec4fd2cf1a04fdf84898b06a2d04d096a4c2e9823192a674b604f7a9f98` (19 Dec 22:17 IST), and B3 compares a fresh-venv `submit` against it.

### Leakage check: no event at or after the cutoff reaches features

The script rebuilds the dataset with every event `ts >= cutoff` deleted (315,843 events), rebuilds the context, and builds candidates and features for 300 shoppers.

- **Result:** the features are identical to those built from the full dataset (rtol 1e-6 for seeded-ALS float noise; it passed). **LEAKAGE CHECK passed** (after run 2).
- **Also enforced in code:** `data.split` keeps `past` strictly before the cutoff, and `past2.ts.max() < cutoff` and `len(past2) == len(past)` are asserted.
- **Static snapshot.** The store-stock table is a static snapshot with no timestamps. The earlier month-by-month check (LANE_B_LOG, pre-split) found no leak signature.

## 2. App Engine A rankers (`src/framewise/rank/*`)

**Setup.** 500 validation shoppers with a band. History is the train split only.

| Data | Model | fit | cold p50 / p95 (n) | warm p50 / p95 (n) | Deterministic across refits |
|---|---|---|---|---|---|
| fixture (757 frames, sha 842b5bba5543c5b6) | global_popularity | 0.00 s | 0.043 / 0.055 ms (36) | 0.043 / 0.060 ms (464) | yes |
| | conditional_popularity | 0.12 s | 0.068 / 0.131 ms (36) | 0.049 / 0.079 ms (464) | yes |
| | personalized_v0 | 0.10 s | 0.040 / 0.078 ms (36) | 0.040 / 0.056 ms (464) | yes |
| Track 2 via the B2 adapter (10,000 frames, sha 2ffcae2a6345fcaa) | global_popularity | 0.04 s | 0.36 / 0.92 ms (47) | 0.33 / 0.50 ms (453) | yes |
| | conditional_popularity | 1.60 s | 0.40 / 0.71 ms (47) | 0.36 / 0.52 ms (453) | yes |
| | personalized_v0 | 1.36 s | 0.29 / 0.47 ms (47) | 0.35 / 1.10 ms (453) | yes |

Cold means the first query for a (band, Rx-group) key in a freshly fitted model.

**Decision: no optimisation in `rank/*`.** Ranking is under 1.1 ms p95 even on the 10k-frame catalogue, and fit is under 2 s. The end-to-end journey p95 (173.8 ms, `bench --n 20`, B1) is dominated by other steps, so nothing here changes.

## Not measured / caveats

- **Full `submit` timing after the optimisation:** measured in B3 (fresh venv).
- **No GPU; ALS uses `implicit` on CPU.** Timings are single-machine and include scheduler noise (see the candidate spread above).
- **No official latency cap.** Caps are UNVERIFIED (B1), so nothing here is a pass or fail against one.
- **Policy note for the owner, not a speed issue.** The Track 2 lift features use the shopper columns `gender`, `age_band`, `zone` and `skin_tone`. The organiser's README provides these columns. The app's own policy (`ODIN_FORBIDDEN`, B2 adapter) never reads gender or skin tone. If skin tone should not be a ranking input, dropping that lift pair changes the model and its hit@10, so it needs a validation rerun and an owner decision. Recorded in LANE_B_LOG.
