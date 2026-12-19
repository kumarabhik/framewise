# Pre-push hygiene scan (Agent B, read-only, 19 Dec 2026 ~14:48 IST)

Method: no repo exists in the project (no `git init` was done there). I used a throwaway bare git dir in the session scratchpad with `--work-tree` = project root and ran `git ls-files -o --exclude-standard`. This applies the project `.gitignore` exactly as a first `git add .` would, and writes nothing into the project. Result: **80 files** would be included. I then grepped those 80 files for key/token patterns, 12-digit IDs and ARNs, `.aws` references, ODIN/customer markers, and checked file types. Nothing was deleted or moved.

| Category | Verdict | Evidence / exact paths |
|---|---|---|
| Push completeness: source code | **FAIL (BLOCKER)** | `src/framewise/data/__init__.py` and `src/framewise/data/adapter.py` are **not** in the push list. `.gitignore` line `data/` matches a `data` directory at any depth. A clone would fail with `ModuleNotFoundError: framewise.data` (reproduced in CLEAN_RUN.md run 1). Fix: HANDOFF H1. |
| API keys / tokens / private keys | PASS | No key values. Only names: `scripts/aws_mfa_login.ps1:30,64,65` (passes `$secret` / `$tok.*` variables to `aws configure set`), `src/framewise/trace.py:16` (redaction key list). |
| `.env` | PASS | `.env` is excluded (`.gitignore: .env`, `.env.*`). Only `.env.example` is included, with empty values for `AWS_REGION`, `AWS_PROFILE`, `FRAMEWISE_BEDROCK_MODEL_ID`, `FRAMEWISE_BEDROCK_ENABLED`. |
| `~/.aws` references | PASS (names only) | `src/framewise/config.py:36` (comment), `chat.py:15` (profile name default `framewise`), `scripts/aws_mfa_login.ps1` (profile names `framewise`, `framewise-base`; MFA serial is read at runtime, not stored). No credential file contents. |
| Account IDs / ARNs | PASS | Only `123456789012` (the documented AWS placeholder) in `tests/test_planner.py:50,189`, used to test that account IDs are scrubbed from errors. No ARNs. |
| Raw ODIN files / rows | PASS | `data/` and `*.zip` excluded (`odin_synthetic_customers_real_catalog.zip`, `data/odin/`). No `customer_name` values, lenskart.com URLs or image URLs in the push list. `system.md` D4 mentions ODIN columns by name only (aggregate). |
| `*.zip` | PASS | Both root zips are excluded. |
| `*.sqlite3` | PASS | All excluded (`artifacts/*.sqlite3`). |
| Private traces / eval artifacts | PASS (excluded) | `artifacts/` is excluded entirely. Consequence: eval/bench reports are **not** pushed, so reviewers only see them if they re-run them. Decide whether to export redacted report `.md` files to a tracked folder (owner decision; HANDOFF H5). |
| Customer names / PII | PASS | Only redaction-list mentions (`trace.py:15`, `tests/test_core.py:188-190`). |
| Event/organiser dataset in Git | **WARN** | `synthetic_eyewear_purchases.csv` (repo root, 10,472 lines, byte-identical to `data/synthetic/synthetic_eyewear_purchases.csv`) **is included**. It is synthetic (shopper IDs SYN…, `source=synthetic`, synthetic Rx), not ODIN, but it is the organiser-provided fixture. AGENTS §7 says "GitLab code only without … event data". Suggest excluding it (HANDOFF H6). |
| Other | NOTE | `design_doc (1).md` has a space and parentheses in its name (works, but awkward on some tools). `chat.py` (root) and `scripts/aws_mfa_login.ps1` are dev helpers; fine to keep or drop. |

Overall: **not push-ready** until H1 is fixed (and H6 decided). After the fix, re-run this scan: the push list should include `src/framewise/data/adapter.py`.

Reproduce (from repo root, Git Bash):
```bash
G=$TEMP/hyg.git; git init -q --bare "$G"; git --git-dir="$G" --work-tree=. ls-files -o --exclude-standard
```

---

## Re-scan after Agent A's fixes (14:49 IST)

`.gitignore` now has `/data/`, `/artifacts/`, `/synthetic_eyewear_purchases.csv`. The push list is now **85 files**. Diff vs. the first scan: **+** `src/framewise/data/__init__.py`, `src/framewise/data/adapter.py` and 4 new `docs/agent_b/*.md`; **−** `synthetic_eyewear_purchases.csv`. Still absent: `data/`, `artifacts/`, `*.sqlite3`, `*.zip`, `.env`. The key/token, private-key and non-placeholder 12-digit scans over all 85 files are clean (only the variable names in `scripts/aws_mfa_login.ps1`, as before). A clean copy built from exactly these 85 files runs end-to-end (`CLEAN_RUN.md` re-run).

| Category | Verdict now |
|---|---|
| Push completeness: source code | **PASS** (H1 fixed) |
| Event/organiser dataset in Git | **PASS** (root CSV now ignored; the file still exists locally, and deleting it is the owner's call) |
| All other categories | PASS (unchanged) |
| Eval reports in the push | Still excluded (H5, owner decision) |

**Overall: push-ready from a hygiene standpoint.** The push itself still needs explicit owner authorisation. This scan emulates `.gitignore` only. Re-check `git status` and the staged file list in the real repo right before pushing.
