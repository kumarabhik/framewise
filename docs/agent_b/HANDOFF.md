# Agent B → Agent A / owner handoff (19 Dec 2026)

Agent B edited only `docs/agent_b/**`, `README.md` (submission section), and `artifacts/agent_b/**`. Eval reports were written under the `agentB-` label. I did not edit `src/`, `tests/`, `config/`, `pyproject.toml`, `system.md`, `roadmap.md` or `docs/DECISIONS.md`. I never ran `--split test`. I saved no regression, because the live eval had no failures.

## Proposed changes for Agent A (most severe first)

### H1 — BLOCKER: `.gitignore` drops the `src/framewise/data/` package from any Git push
- **File:** `.gitignore`, line `data/` (under "# data and local artifacts").
- **Evidence:** gitignore `data/` matches a directory named `data` at **any** depth. In the push-list emulation (`docs/agent_b/HYGIENE.md`), `src/framewise/data/__init__.py` and `adapter.py` are absent. A clean copy with that package missing fails: `ModuleNotFoundError: No module named 'framewise.data'` (`docs/agent_b/CLEAN_RUN.md` run 1, exit 1).
- **Suggested change:** anchor the root-only patterns: `/data/` and `/artifacts/` (keep `*.sqlite3`, `*.zip`). Then re-run the HYGIENE reproduce command and confirm `src/framewise/data/adapter.py` is listed.

### H2 — MAJOR: `run`/`eval` crash with a traceback when `data/synthetic` is absent from the working directory
- **File:** `src/framewise/evals/runner.py:199` (`CASES_DATA_DIR = "data/synthetic"`), used at `:224`.
- **Evidence:** CLEAN_RUN run 2. `python -m framewise run --data-dir <other dir> --config config/fixture.yaml --evaluate-only` from a fresh checkout without `data/synthetic` prints inspect OK, then `DataSchemaError: data dir not found: data\synthetic` as an uncaught traceback, exit 1. A judge who supplies only their new data dir hits this. With the fixture extracted per README, run 3 is exit 0.
- **Suggested change (pick one, smallest first):** (a) catch the load failure and report regression/journeys as `NOT RUN (fixture data/synthetic not found)` with a non-zero but clean exit and a one-line message; or (b) add `--cases-data-dir` (default `data/synthetic`) to `eval`/`run`. At minimum, README already states the fixture must be extracted to `data/synthetic` (I added this to the submission section).

### H3 — MAJOR (trace completeness): root skill steps are never persisted
- **Files:** `src/framewise/trace.py:60-85` (`Tracer.step` appends the row in `finally`) and `src/framewise/app.py:71-72` (`_done` calls `tr.flush()`). Skills call `return self._done(...)` **inside** `with tr.step("<skill>") as root:`.
- **Evidence:** flush runs before the root context exits, so the root row is appended to `tr.rows` after flushing and is lost. In `artifacts/agent_b/live_latency.sqlite3` the 20 `interpret_text` traces contain only `bedrock_plan` / `semantic_crosscheck` / `deterministic_parse`, with no `interpret_text` row. In the clean offline demo DB, `create_session`, `recommend_frames`, `find_alternatives` and `interpret_text` have no rows. Only child steps such as `rank`, `verify_top10` and `persist_snapshot` remain. Lost: per-skill total duration, root status, and any `guard`/`verifier`/`effect_id` set on the root step. AGENTS §3 requires ordered step duration and guard evidence in every trace.
- **Suggested change:** in `Tracer.step`'s `finally`, if `self._stack` is empty after pop (root exit) and the tracer has already flushed, persist the root row immediately (append-only insert). Or have `_done` defer the flush until after the `with` block. Add a test: every trace from each skill contains exactly one row whose `skill` equals the skill name, with `parent_step_id IS NULL`.

### H4 — MINOR (claim accuracy): D27(b) overstates the spelled-digit screen
- **File:** `system.md` §9.3 D27(b) ("spelled-out digits … never sent to the provider"); code `src/framewise/app.py:534-541` keeps text local only for **≥4 consecutive** number words, `@` or non-ASCII letters.
- **Evidence:** live probe (`artifacts/agent_b/live_latency.json`, key `spelled_digits_screened`). `budget teen hazaar` was sent to Bedrock. The model returned budget 13,000. The cross-check caught it → ASK (safe), so this is a wording issue, not a safety failure.
- **Suggested change:** reword D27(b) to "runs of ≥4 spelled-out digits (phone/ID-like), `@` or non-ASCII letters are never sent". No code change needed.

### H5 — MINOR (evidence visibility): eval reports are not in the push
- `artifacts/` is fully gitignored, so reviewers see no reports in GitLab. Owner decision: optionally copy redacted fixture-only `.md` reports into a tracked folder (e.g. `docs/evidence/`). Never include ODIN rows or traces with session IDs.

### H6 — MINOR (event data): root `synthetic_eyewear_purchases.csv` would be pushed
- Byte-identical to `data/synthetic/synthetic_eyewear_purchases.csv`; synthetic, not ODIN, but organiser-provided. Suggest adding `/synthetic_eyewear_purchases.csv` (or `/*.csv`) to `.gitignore`, or deleting the root duplicate (owner/Agent A).

### H7 — NOTE: system.md 9.9 status line is now outdated
- The live eval after the D27 fix **has now run**: 24/24 cases, 24/24 journeys, 0 blockers, 7 real calls, 7,663/825 tokens (`artifacts/eval/eval_validation_20261219T090612Z_agentB-live-bedrock.*`). Suggest Agent A cite it in system.md / roadmap.

### H8 — MINOR: `run --evaluate-only` exits 0 when the cases and journeys are NOT RUN
- **Evidence:** CLEAN_RUN re-run A. Without `data/synthetic`, `run` prints `regression 0/0` plus a WARNING and exits **0**. `eval --fail-on-blocker` exits 1 (A2), but `run` has no such flag. A scripted grader that only checks the exit code would read this as success.
- **Suggested change (after freeze only if allowed; otherwise document it):** have `run` return a distinct non-zero code (e.g. 3) when the cases are NOT RUN, or add `--fail-on-blocker` to `run`. The README already says the fixture is required.

## Resolution log (Agent A message, 14:49 IST; re-verified by Agent B 14:51–14:52 IST)
| Item | Agent A says | Agent B re-check |
|---|---|---|
| H1 | `/data/`, `/artifacts/` anchored | **Verified**: push list (85 files) now includes `src/framewise/data/*`; a clean copy built from the push list runs (CLEAN_RUN re-run A/B) |
| H2 | NOT RUN message instead of traceback | **Verified** (A: exit 0 + WARNING; A2: `--fail-on-blocker` exit 1). Follow-up H8 |
| H3 | root rows persisted | **Verified** in the offline demo DB (`create_session`, `recommend_frames`, `find_alternatives`, `propose_try_on`, `confirm_try_on` root rows present) |
| H4 | D27(b) wording fixed | Not re-read by Agent B (system.md is Agent A's) |
| H6 | root CSV ignored | **Verified**: absent from the push list |
| H5 | owner decision | open |
| H7 | cited in system.md §9.11 | not re-read |
| H8 | `run` exits 3 when regressions are NOT RUN | **Verified** 14:54 IST (no fixture → 3, fixture → 0, bad column → 2); README exit-code table added |

## Status of Agent B steps (as of ~14:55 IST)
| # | Step | Status | Evidence |
|---|---|---|---|
| 1 | Baseline pytest | **135 passed** (32.5 s), 14:35 IST | — |
| 2 | Bedrock preflight | OK, us-east-1, `us.anthropic.claude-opus-4-5-20251101-v1:0` | `LIVE_PROVIDER.md` §1 |
| 3 | Labelled live eval | 24/24 cases, 24/24 journeys, 0 blockers; 7 calls, 7,663/825 tokens; cost UNMEASURED | `LIVE_PROVIDER.md` §2 |
| 4 | Live latency × 20 | 19 real calls; wall p50 2,732 / p95 4,276 ms; 24,237/2,400 tokens; cost/1k UNMEASURED (rate not sourced) | `LIVE_PROVIDER.md` §3, `artifacts/agent_b/live_latency.json` |
| 5 | Clean-env new-data | re-run from a Git-faithful copy at 14:51 IST: exit 0, 24/24, 0 blockers; renamed column → exit 2 | `CLEAN_RUN.md` |
| 6 | Offline demo | exit 0, boto3 not installed | `CLEAN_RUN.md` |
| 7 | Hygiene | first scan FAIL (H1) / WARN (H6); **re-scan 14:50 IST: all PASS** | `HYGIENE.md` |
| 8 | README submission section | see README "Submission" | `README.md` |
| 9 | Loom script | written | `LOOM_SCRIPT.md` |
| 10 | Rubric matrix | written | `RUBRIC_EVIDENCE.md` |

## Open owner actions
1. ~~Apply H1 before freeze~~: done by Agent A and re-verified by Agent B (14:52 IST). H8 also fixed and verified (14:54 IST).
2. Regressions: `tests/regressions/approved/` already contains REG-ADV01 and REG-DIRTY01 (approved by the owner earlier, not by Agent B). Nothing new is pending from Agent B.
3. Decide H5 (publish evidence reports?) and H6 (drop the root CSV?).
4. Agent A: run the final held-out test once (Agent B never touches `--split test`).
5. Record the Loom (`docs/agent_b/LOOM_SCRIPT.md`) and check it plays when logged out.
6. Authorise the GitLab push explicitly, after H1 is fixed and the hygiene scan is re-run.
7. Submit before 16:30 IST and keep the receipt. Agent B has not pushed, recorded or submitted anything.

## Budget fix (owner-authorised, 15:35–15:45 IST) and freeze
- Implemented by Agent B per the owner's instruction; details and evidence in `system.md` §9.17. Re-verified by Agent A: pytest 179, fixture 0.177 / ODIN 0.0763, 24/24, 0 blockers, ui_smoke + demo_5min OK.
- Agent A then added engagement scoring to arm B (§9.18 / D38). At 15:48 IST Agent B re-ran `tests/test_budget.py`, `test_experiment.py` and `test_feedback.py`: 37 passed. Arm-B budget parity and arm-A identity still hold.
- **Freeze for submission at 15:50 IST.** Agent B makes no further code edits. Open owner decision: auto-apply declared dataset budgets? (Currently they apply only after confirmation.)

## Independent QA findings for Agent A (16:38 IST): full detail in `FINAL_REVIEW.md`
Agent A's session was not reachable after the owner's laptop restarted, so these are handed off here. All were reproduced on the 16:35 IST tree in an isolated copy; no code was touched.
- **F1 MAJOR:** `ENABLE_REGRET_SWAP=0` → release gate exit 1 (cases 19/24, journeys 10/24). Swap-dependent cases should be N/A when the flag is off. Repro in `CLEAN_RUN.md`.
- **F2 MAJOR:** arm-B fallback events are logged as `personalized_v0`. `Experiment.log()` should record the served model. Repro `docs/agent_b/ab_probe.py`.
- **F3 MAJOR:** `tests/test_adversarial.py` builds proposals via swap → `KeyError: assessment_id` when swap is off. Build them from the recommendation snapshot (`docs/agent_b/swap_off_probe.py` shows how).
- **F5–F7, F9 minor:** flags not pinned in `conftest.py`; `log()` accepts never-shown frames and like+dislike coexist; `_metrics` empty-cohort ZeroDivisionError; arm-B docstring "pre-cutoff".
- **Owner decisions:** F4 `data/synthetic` is in Git history; F8 credential in the `.git/config` remote URL.
