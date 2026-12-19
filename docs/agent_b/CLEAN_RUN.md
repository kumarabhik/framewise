# Clean-environment new-data proof (Agent B, 19 Dec 2026)

Scratch root (outside the repo): `%TEMP%\claude\...\scratchpad\` (session scratch, not durable). Provider disabled throughout (`FRAMEWISE_BEDROCK_ENABLED=0`, no `.env` in the copy). Python 3.11.9, Windows 11.

## Setup
1. Copied the repo to `scratchpad/clean_repo`, leaving out `data/`, `artifacts/`, `.env*`, `*.sqlite3`, `*.zip`, `*.pem`, `__pycache__`, `.pytest_cache`, `*.egg-info` (77 files).
2. Copied `data/synthetic` to `scratchpad/data_copy/synthetic` (the "new data" input).
3. `python -m venv venv_clean` → `venv_clean/Scripts/python -m pip install -e "./clean_repo[dev]"` → exit 0, 218 s (network install from PyPI). boto3 is **not** installed in this venv (the `[bedrock]` extra was not requested).

## Runs

| # | IST | Command (in `clean_repo`) | Exit | Wall | Result |
|---|---|---|---|---|---|
| 1 | 14:40:21 | `python -m framewise run --data-dir <scratch>/data_copy/synthetic --config config/fixture.yaml --evaluate-only` | **1** | 0.99 s | `ModuleNotFoundError: No module named 'framewise.data'`. My copy left out **every** folder named `data`, which is exactly what `.gitignore`'s `data/` rule does (it matches at any depth). **A Git push today would leave out `src/framewise/data/`.** See HANDOFF H1 (BLOCKER). |
| 2 | 14:40:32 | same, after restoring `src/framewise/data/` in the copy | **1** | 5.1 s | Inspect OK, then a traceback: `DataSchemaError: data dir not found: data\synthetic`. The behaviour cases and journeys are hard-wired to `data/synthetic` relative to the working directory (`src/framewise/evals/runner.py:199`), whatever `--data-dir` says. See HANDOFF H2 (MAJOR). |
| 3 | 14:40:53 | same, after the README setup step (fixture extracted to `clean_repo/data/synthetic`) | **0** | 19.6 s | dataset `synthetic` hash `842b5bba5543c5b6`, split validation; global popularity Hit@10 0.177 (attainable 0.1815, cold 0.178, warm 0.1757, 0 violations); regression 24/24, 0 blocker/major/minor; demo chain `create_session → recommend → find_alternatives → propose → confirm → replay:OK → poisoned_out_of_band:BLOCK`. Report: `clean_repo/artifacts/eval/eval_validation_20261219T091054Z_run.{json,md}` |
| 4 | — | intended renamed-column run | — | — | My rename script errored (no `sku_id` column in purchases), so the data was unchanged and the run passed (exit 0). It does **not** count as a schema test; recorded for honesty. |
| 5 | ~14:41:30 | same command with `--data-dir <scratch>/data_bad` (`purchases.csv`: `frame_id` renamed to `frame_code`) | **2** | 2.3 s | `DATA SCHEMA ERROR: …purchases.csv: missing required columns ['frame_id']. Found [...]. Fix the export or add a schema_mapping…` ✅ |

## Offline proof (step 6)

| IST | Command | Exit | Wall | Result |
|---|---|---|---|---|
| 14:41:54 | `FRAMEWISE_BEDROCK_ENABLED=0 AWS_PROFILE=<nonexistent> python -m framewise demo --data-dir <scratch>/data_copy/synthetic --config config/fixture.yaml --db <scratch>/offline_demo.sqlite3` | **0** | 2.9 s | Full scripted chain OK, poisoned out-of-band try-on `BLOCK [OUT_OF_BAND]`, 1 pending sandbox request. `import boto3` fails in this venv, so no provider path could have run. Network was not physically disconnected; the claim is "no provider dependency", not "air-gapped test". |

## Verdict
- New-data command works in a clean venv **once the fixture is placed at `data/synthetic`** (the README setup step). It needs H1 fixed before a Git-based clone can work at all, and H2 fixed (or clearly documented) so that a judge supplying only their own `--data-dir` gets a clear message instead of a traceback.
- Schema failure → exit 2 with the missing column named: **PASS**.
- Offline demo without a provider: **PASS**.

---

## Re-run after Agent A's fixes (H1–H4, H6 merged 14:49 IST)

Copy method changed to be **faithful to Git**: `scratchpad/clean_repo2` contains exactly the 85 files from the push-list emulation (`HYGIENE.md`), nothing else. The same venv was reused, with `pip install -e "./clean_repo2[dev]"` (exit 0, 37 s; dependencies already present) and confirmed to import from `clean_repo2`. Provider disabled.

| # | IST | Command (in `clean_repo2`) | Exit | Wall | Result |
|---|---|---|---|---|---|
| A (was 1/2) | 14:51:04 | `run --data-dir <scratch>/data_copy/synthetic --config config/fixture.yaml --evaluate-only`, **no** `data/synthetic` in the checkout | **0** | 3.9 s | No ModuleNotFoundError (**H1 fixed**). No traceback (**H2 fixed**): rank Hit@10 0.177, `regression 0/0`, `WARNING NOT RUN: labelled regression fixture not found at data/synthetic (…see README)`, demo chain OK. Note: exit was 0 while cases were NOT RUN (H8); **superseded: now exit 3**, see below. |
| A2 | 14:51:08 | `eval … --label agentB-clean-nofixture --fail-on-blocker`, no fixture | **1** | 2.8 s | Same NOT RUN warning; non-zero exit as Agent A described. |
| B (was 3) | 14:51:11 | `run … --evaluate-only` after placing the fixture at `data/synthetic` (README setup) | **0** | 20.8 s | hash `842b5bba5543c5b6`, validation; Hit@10 0.177 (cold 0.178 / warm 0.1757, 0 violations); **regression 24/24, 0 blocker/major/minor**; demo chain OK incl. `poisoned_out_of_band: BLOCK`. Report `clean_repo2/artifacts/eval/eval_validation_20261219T092114Z_run.{json,md}` |
| C (was 5) | 14:51:33 | `run --data-dir <scratch>/data_bad …` (`frame_id` → `frame_code`) | **2** | 2.1 s | `DATA SCHEMA ERROR: …missing required columns ['frame_id']…` ✅ |
| D (offline) | 14:51:35 | `demo … --db <scratch>/offline_demo2.sqlite3` (no boto3 installed) | **0** | 2.5 s | Chain OK. **H3 fixed**: root trace rows now persisted: `create_session` 1, `recommend_frames` 1, `find_alternatives` 1, `propose_try_on` 2, `confirm_try_on` 2 (rows with `parent_step_id IS NULL`). |

### Updated verdict (14:52 IST)
- **New-data command from a Git-faithful clean checkout: PASS** (exit 0, 24/24, 0 blockers) with the fixture at `data/synthetic`. Without the fixture it degrades cleanly (rank + demo run, cases NOT RUN, clearly stated).
- Schema failure → exit 2 naming the column: **PASS**. Offline demo: **PASS**.
- Proven at 14:51 IST, before the 15:45 deadline.

### H8 re-check (14:54 IST, fresh 85-file push-list copy, same venv, provider off)
| Run | Exit | Output |
|---|---|---|
| `run … --evaluate-only`, no `data/synthetic` | **3** (expected 3; was 0 before H8) | stderr: `RELEASE GATE: REGRESSION NOT RUN (exit 3) - NOT RUN: labelled regression fixture not found at data/synthetic …` |
| same, fixture at `data/synthetic` | **0** | regression 24/24, 0 blocker/major/minor |
| `--data-dir data_bad` (`frame_id` renamed) | **2** | schema error naming `frame_id` |
