# Final independent review — severity-ranked findings (Agent B, 19 Dec 2026, 16:20–16:40 IST)

Scope: read-only review of the whole repo, plus execution only in isolated copies with temporary DBs (`%TEMP%\…\scratchpad\clean_repo4` = tree at 16:21 IST, `clean_repo5` = tree at 16:35 IST). I edited no `src/`, `tests/`, `config/`, `system.md`, `roadmap.md` or shared artifacts. No Git writes. The final held-out test was **not** re-run. Agent A was still editing `experiment.py`, `feedback.py`, `flags.py`, `ui.py`, `tests/test_core.py` and `tests/test_experiment.py` during this review; findings on those files reflect the state at the time stated.

## Verdict
**No submission blocker in the default configuration** (all feature flags on, provider off). Release gate exit 0, 24/24 cases, 24/24 journeys, 0 blockers; metrics independently reproduced; guard holds on every poisoning path I tried; no secrets or restricted data in the push list or Git history. One **major** robustness issue concerns the optional-feature story (F1).

## Findings

### F1 — MAJOR: disabling the "optional" Regret Swap turns the release gate red (5 blocker cases, 14 journeys)
- **Evidence:** `clean_repo4`, `ENABLE_REGRET_SWAP=0 python -m framewise run --data-dir data/synthetic --config config/fixture.yaml --evaluate-only` → exit 1, `RELEASE GATE: BLOCKERS PRESENT`, regression 19/24, journeys 10/24. Failing cases: R01 happy path (`find_alternatives NO_MATCH ['FEATURE_DISABLED']`), R11, R12 ("locks were modified"), R16 ("too few steps"), R20. Failing journeys: ADV01, T02, T05, T07, T08, T09, T12, T14–T19, REG-ADV01. With **all other** flags off and swap **on** → exit 0, 24/24. So the cause is that single flag.
- **Not a safety bug:** with swap off, `docs/agent_b/swap_off_probe.py` shows recommend OK (10) → propose top-10 frame OK → owner confirm OK; other owner `NOT_OWNER`, forged digest `CONFIRMATION_MISMATCH`, same proposal new key `PROPOSAL_ALREADY_CONSUMED`, out-of-band `OUT_OF_BAND`; exactly 1 `action_request` row. The flags-off demo fails closed (`propose_try_on BLOCK`, 0 pending requests).
- **Expected:** switching off an optional feature leaves the gate honest and green for everything else. Swap-dependent cases are reported as `NOT_APPLICABLE (feature disabled)`, not failures and not passes.
- **Fix (Agent A):** in `evals/cases.py` / `journeys.py`, tag swap-dependent cases with `requires=["ENABLE_REGRET_SWAP"]` and report them as N/A when the flag is off (keep the count visible). Or document that `ENABLE_REGRET_SWAP` is not optional for the release gate. Do not lower severities.
- **Repro:** above command in a clean copy; compare with `ENABLE_REGRET_SWAP=1`.

### F2 — MAJOR (experiment validity): A/B events are attributed to `personalized_v0` even when arm B served the champion
- **Evidence:** `docs/agent_b/ab_probe.py` in `clean_repo4` with `ENABLE_PERSONALIZATION=0`: `arm B served global_popularity fallback FEATURE_DISABLED:ENABLE_PERSONALIZATION`, yet `experiment_event.model_version` for impressions = `personalized_v0`. `Experiment.log()` writes `MODEL[v]` (`experiment.py`, `log`), not the served model. The same happens whenever arm B raises and falls back.
- **Expected:** every event records the model actually served (`global_popularity` on fallback), so the arm-B funnel is not credited to a model that didn't run.
- **Fix:** pass `served_model` into `log()` from `recommend()`, or store the snapshot's model, and add a test with `ENABLE_PERSONALIZATION=0`.
- Note: `Experiment.recommend` and `log` were being edited by Agent A during this review; re-check after the edit lands.

### F3 — MAJOR (verification evidence): guard adversarial tests depend on the swap path
- **Evidence:** with `ENABLE_REGRET_SWAP=0`, all 5 tests in `tests/test_adversarial.py` error with `KeyError: 'assessment_id'` in setup (they build proposals from swap assessments). The guard is therefore **not exercised** by those tests in that configuration. My probe shows the guard itself still works (F1).
- **Expected:** guard tests build proposals from a recommendation snapshot and do not depend on an optional feature.
- **Fix:** in `_proposal()` helpers, propose a top-10 SKU with `snapshot_id` (as in `swap_off_probe.py`), and keep one swap-based variant.

### F4 — MAJOR (policy, owner decision): the organiser synthetic dataset is committed to Git history
- **Evidence:** `git ls-files data/` → 9 files, 4.0 MB (commit `db8d939`), pushed to `origin/main`. AGENTS §7: "GitLab code only without secrets/event data".
- **Expected:** a clear owner decision. It is synthetic (no real customers) and makes clones runnable, so keeping it may be acceptable. If the organisers say "no event data", it must be removed **from history** (rewrite + force push), not just deleted.
- **Fix:** owner decides. Record the decision in `docs/DECISIONS.md`.

### F5 — MINOR: tests are not hermetic to `ENABLE_*` environment flags
- **Evidence:** with all optional flags exported as `0`, pytest → **23 failed / 175 passed** (`clean_repo4`): `test_flags` metric tests, `test_budget` A/B parity, `test_experiment` likes, `test_swap_agent` width, plus the F3 errors. `tests/conftest.py` pins only `FRAMEWISE_BEDROCK_ENABLED=0`.
- **Expected:** the default suite passes regardless of the caller's shell; flag-off behaviour is tested explicitly with `monkeypatch.setenv`.
- **Fix:** in `conftest.py`, an autouse fixture that sets every `flags.FLAGS` to `"1"` (tests that need "off" already monkeypatch).

### F6 — MINOR: A/B feedback accepts never-shown frames and contradictory likes
- **Evidence:** `ab_probe.py`: `log(b, sid, "like", "FW0001")` for a frame never offered → `True`. `like` then `dislike` on the same frame → both stored. A repeated `like` is deduplicated (`False`). Cross-owner logging is refused ✅.
- **Impact:** a shopper can skew only their **own** arm-B affinity. The rerank still draws from the eligible pool and passes the verifier, so there is no eligibility or safety breach.
- **Fix:** accept `click/like/dislike/shortlist` only for frames in the session's latest A/B snapshot; latest of like/dislike wins.

### F7 — MINOR: `personalized_eval._metrics` crashes on an empty cohort
- `n = len(ranks)` is used as a divisor before the NDCG/MRR try/except. A dataset with no warm (or no cold) validation shoppers raises `ZeroDivisionError` and aborts the comparison. Fix: return `{"n": 0}` for empty cohorts. (`METRICS_VERIFICATION.md` M1.)

### F8 — MINOR (local security): credential embedded in the Git remote URL
- `.git/config` `remote.origin.url` contains a username and credential (value not printed). Not pushed, but plain text on disk. Fix: credential helper + rotate the token after the event; never zip `.git/`.

### F9 — MINOR (claim wording): arm B "pre-cutoff history"
- The `experiment.py` docstring says arm B uses the shopper's "pre-cutoff purchase history", but `_challenger()` fits on `ds.purchases` (all splits). For **live serving** this is legitimate (every purchase is in the past), but the wording is wrong, and A/B demo data must never be presented as offline evidence. Fix: change the docstring to "all observed purchases (live serving); offline evaluation uses `history_before(split)`".

### F10 — INFO / residual, already disclosed by Agent A
- `repo.get_trace` in the local UI is not owner-scoped (single-user local UI). The confirmation digest does not bind the catalogue/policy version (`system.md §9.9`).
- The bench has no separate warm-up runs (design asked for 30); the first run is included in percentiles. Disclose, or add `--warmup`.
- The cost rate ($5/$25 per 1M) is an estimate, not verified on the AWS Bedrock pricing page (correctly labelled in `economics.json`).

## Design requirements still open (vs frozen v2.1 / roadmap)
| Requirement | Status | Evidence |
|---|---|---|
| New-data command on a **genuinely new** schema-compatible dataset | **PARTIAL**: proven on clean push-list copies, a reshuffled fixture copy (exit 0, 24/24) and a renamed column (exit 2). Not proven on new organiser data. | `CLEAN_RUN.md` |
| Official caps, band rule, baselines | **UNVERIFIED** (never supplied) | `config/*.yaml` |
| Fashion/trend extension | **CUT** (D23, no permitted sources) | `system.md` |
| ALS | **CUT** (D17) | `system.md` |
| One-eye-worsening mutation test | **DONE** (`tests/test_core.py:239`) | — |
| Independent task labels | **NOT MET** (builder-written; disclosed) | `system.md §9.9` |
| Loom recorded, plays logged out | **NOT VERIFIED by Agent B** | owner |
| GitLab push of final state; submission receipt before 16:30 | **NOT VERIFIED by Agent B** (4 commits exist on `origin/main`; later edits uncommitted at 16:30) | owner |

## Checks that passed (independently)
- Hit@10 / NDCG@10 / MRR@10: 12/12 values reproduce the cached artifacts exactly; formulas, denominators and weight normalisation are correct (`METRICS_VERIFICATION.md`).
- Leakage: history `history_before(split)` contains no test rows (asserted). The budget suggestion is train-split and before the session (poisoning test). `tests/test_leakage.py` passes.
- Guard: 6/6 poisoning attempts denied with swap on (demo) and 4/4 with swap off (probe), with exactly one action row.
- Optional features other than swap: all off → gate green (24/24, exit 0); the app and demo run; the guard fails closed.
- Hygiene: no secrets or restricted files in the working tree or Git history (`HYGIENE.md`).

## Current-tree re-run (clean_repo5, 16:35 IST snapshot)
See `CLEAN_RUN.md` "Independent QA re-run".
