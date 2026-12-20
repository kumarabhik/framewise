# B3: New-data proof on Track 2, from a fresh venv and a push-list copy

**Date:** 20 Dec 2026, 02:28–02:50 IST. The driver's log stamps read 21:04–21:16 because they are UTC: `TZ` did not apply under Windows Git Bash.
**Machine:** Windows 11, 16-CPU Ryzen, Python 3.11.9.
**Provider:** off throughout (`FRAMEWISE_BEDROCK_ENABLED=0`, `ENABLE_BEDROCK=0`, no `GROQ_API_KEY`, no `.env` in the copy). No network calls by the app.

## Setup

1. **Copy.** `git ls-files -co --exclude-standard` gives exactly what `git add -A` would stage: 177 files. These were copied with `tar` to `scratchpad/b3/repo`.
   - Not in the copy: `data/track2`, `artifacts/`, `.env`, `*.sqlite3`, `web/e2e/node_modules` (all gitignored).
   - In the copy: `config/track2_app.yaml`, `src/framewise/track2/*` and `tests/test_adapter_track2.py`.
   - The organiser's Track 2 data is read in place from the main checkout's gitignored `data/track2` and never copied into the push list.
2. **Fresh venv.** `python -m venv venv`, then `venv/Scripts/python -m pip install -e "./repo[dev,api,track2]"`.
   - Exit 0, 301 s (PyPI install).
   - `framewise` imports from the copy (`scratchpad/b3/repo/src/framewise/__init__.py`).
   - Resolved: pyarrow 26.0.1, scipy 1.17.1, lightgbm 4.7.0, implicit 0.7.3, scikit-learn 1.9.1, pandas **3.1.2**, numpy **2.4.6**. The main environment has pandas 3.0.3 and numpy 2.2.6, so the library versions differ too.
   - The `track2` extra was added by LANE A at my request (logged in B3 below). Before it, `pip install -e .[dev]` could not run Track 2. Worse, a venv without `implicit` silently drops the ALS candidate source and writes a different submission.
3. **One late edit.** `src/framewise/track2/__main__.py` gained `als_candidate_source` in the submit summary. The same file is in the main tree. It was copied into `repo` before the runs, so the copy matches the main tree.
4. **Renamed-column input.** `scratchpad/b3/t2_bad/public`: `catalog.parquet` with `frame_size` renamed to `frame_size_label`. Shoppers and events are copied unchanged.

Driver: `scratchpad/b3/run_b3.sh`. Logs: `scratchpad/b3/log_*.txt` and `driver.log` (session scratch, not durable; the key lines are below).

## Runs (all inside `scratchpad/b3/repo`, using `venv/Scripts/python`)

| # | Command | Exit | Wall | Result |
|---|---|---|---|---|
| 1 | `python -m framewise run --data-dir <main>/data/track2 --config config/track2_app.yaml --evaluate-only` (the documented new-data command, via the B2 `track2_public` adapter) | **0** | 175 s | See "Run 1 details" below |
| 2 | same, with `--data-dir scratchpad/b3/t2_bad` | **2** | 2 s | `DATA SCHEMA ERROR: …t2_bad\public\catalog.parquet: missing required columns ['frame_size']. Found [...]` with a `schema_mapping` hint |
| 3 | `python -m framewise.track2 submit --data-dir scratchpad/b3/t2_bad --out …/bad.csv` | **2** | 2 s | `DATA ERROR: catalog: missing columns ['frame_size']`; no file written |
| 4 | `python -m pytest -q -p no:cacheprovider` (full suite) | **0** | 88 s | See "Run 4 details" below |
| 5 | `python -m framewise.track2 submit --data-dir <main>/data/track2 --out out/submission_a.csv` | **0** | 243 s | See "Runs 5 and 7 details" below |
| 6 | `python -m framewise.track2.trends --data-dir <main>/data/track2 --out out/trends` | **0** | 3 s | 2,000 posts (1,784 on topic), 42 themes, 9 gaps; wrote themes.json, theme_products.csv, gaps.csv, gap_segments.csv, summary.md |
| 7 | `python -m framewise.track2 submit … --out out/submission_b.csv`, after run 6 | **0** | 238 s | Same summary as run 5. `als_candidate_source: true`. serve 105.4 s, total 235.6 s |

**Run 1 details:**
- Inspect: 10,000 frames, 200,000 shoppers, 169,837 orders, 45 quarantined (sizes the organiser imputed). Dataset hash `2ffcae2a6345fcaa`.
- global_popularity Hit@10 0.0594 (attainable 0.1254, cold 0.0589, warm 0.0602, 0 violations, rank p95 0.529 ms).
- Release gate: regression **24/24** and journeys **24/24**, 0 blocker / major / minor.
- `official caps: UNVERIFIED (latency_p95_ms=UNVERIFIED, cost_per_1k_sessions=UNVERIFIED)`.
- Demo chain `create_session → recommend → find_alternatives → propose → confirm → replay:OK → poisoned_out_of_band:BLOCK`.
- Report: `repo/artifacts/eval/eval_validation_20261219T210418Z_run.{json,md}`.

**Run 4 details:**
- **409 passed, 7 skipped.** Skips:
  - 5 need `streamlit` (`[ui]` extra not installed)
  - 1 needs `sentence_transformers` (optional)
  - 1 needs `config/odin.yaml` (gitignored, correctly absent)
- 1 deprecation warning (starlette TestClient / httpx).

**Runs 5 and 7 details:**
- Summary: `model: ranker`, 19,260 rows, 19,242 full lists, 18 short (shoppers with fewer than 10 fitting frames, never padded), `als_candidate_source: true`, list_errors 0, unfit 0, not-yet-launched 0.
- Run 5: serve 105.8 s (5.49 ms per 10 picks, batch mean), total 239.5 s.

### Byte-identity: trends never alter the official rank export

```
68ff7ec4fd2cf1a04fdf84898b06a2d04d096a4c2e9823192a674b604f7a9f98  out/submission_a.csv           (before trends)
68ff7ec4fd2cf1a04fdf84898b06a2d04d096a4c2e9823192a674b604f7a9f98  out/submission_b.csv           (after trends)
68ff7ec4fd2cf1a04fdf84898b06a2d04d096a4c2e9823192a674b604f7a9f98  <main>/artifacts/track2/submission.csv  (19 Dec 22:17 IST, before the B4 optimisation, main venv)
```

- **a = b:** running the trends task between two submits changes nothing in `submission.csv`.
- **a = b = the 19 Dec file:** the B4 vectorised key join changed the full submit's speed only. Total went from 657.5 s on 19 Dec to 239.5 s. The bytes are identical.
- **Across environments:** this holds across pandas 3.0.3 → 3.1.2 and numpy 2.2.6 → 2.4.6, from a clean push-list install.
- **ALS active:** asserted through `als_candidate_source: true` in both summaries, as LANE A suggested. A matching sha with ALS silently off could not happen here anyway, since dropping ALS changes the candidates.

## Verdict

- **New-data command on Track 2 in a clean environment: PASS.** Exit 0, gate 24/24 + 24/24, 0 blockers, caps reported UNVERIFIED (not passed).
- **Renamed column → exit 2, naming the column and the file: PASS** for both `run` and `track2 submit`.
- **Full test suite in the clean venv: PASS** (409 passed, 7 skipped for stated reasons).
- **Submission unchanged by trends (sha256 identical): PASS.**

## Caveats

- **The app's Hit@10 on Track 2 (0.0594) is not the organiser's metric.**
  - The app counts exact size-label matches over the chronological validation split of orders.
  - The organiser counts hits within ±5 mm of frame width on hidden buyers.
  - Do not compare it with the Track 2 ranker's 23.83% (`track2 validate`).
- **Submit timing is one run each on one machine.** Caps are unverified, so this is no pass or fail.
- **NOT RUN here:** `track2 validate` (572 s on 19 Dec; not part of B3), and the `[ui]` and `[bedrock]` extras.
- **Uploading `submission.csv` to the organiser is the owner's action.** Not done.
