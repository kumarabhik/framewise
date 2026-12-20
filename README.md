# Framewise (Track 02 · Recommendation Engine)

Size-eligible top-10 eyewear recommendations, verified "Regret Swap" alternatives and an independently guarded **sandbox** try-on request. Not an official score; no real bookings; optical output is illustrative only.

## Setup
```bash
python -m pip install -e ".[dev,ui,bedrock,api,track2]"   # api: web shop + Groq; track2: Track 2 data/ranker
# datasets are local only (gitignored): extract into their own folders
#   framewise_synthetic_dataset.zip          -> data/synthetic/   (regression + demo fixture)
#   odin_synthetic_customers_real_catalog.zip -> data/odin/        (primary; restricted, never commit)
```

## Commands
```bash
python -m framewise inspect --data-dir data/odin --config config/odin.yaml        # schema + manifest
python -m framewise eval    --data-dir data/odin --config config/odin.yaml        # Hit@10 + 20 regressions -> artifacts/eval/
python -m framewise demo    --data-dir data/odin --config config/odin.yaml        # scripted journey, no network
python -m framewise run     --data-dir data/odin --config config/odin.yaml        # one command: inspect, eval, demo, UI
python -m framewise run ... --evaluate-only                                         # same, without launching the UI
python -m framewise bench   --data-dir data/odin --config config/odin.yaml --n 120  # E2E journey P50/P95 + token/cost basis
python -m framewise dashboard                                                 # read-only engineering evidence dashboard (artifacts/)
python -m framewise ui      --data-dir data/odin --config config/odin.yaml        # Streamlit
python -m framewise bedrock check|models|plan "gold nahi, 2500 tak"                 # optional, needs AWS creds
python -m pytest -q
```
A missing/renamed required column exits with code 2 and names the columns. Reports: `artifacts/eval/latest.md`.

### Trend themes (Track 2 posts, advisory only)
```bash
python -m framewise.track2.trends --data-dir data/track2 --out artifacts/track2/trends
python -m framewise api --data-dir data/odin --config config/odin.yaml   # then open the "Trends" page
```
Groups pre-cut-off trend posts into themes, matches each to exact Track 2 catalogue facts, and lists gaps (themes with no product) by price × size. It never feeds any ranking; status labels are unscored estimates.

### Interactive web shop (React + Three.js)
```bash
pip install -e ".[api]"                          # fastapi, uvicorn, httpx (Groq), scikit-learn
cd web && npm install && npm run build && cd ..   # builds web/dist (Node 18+)
python -m framewise api --data-dir data/odin --config config/odin.yaml   # open http://127.0.0.1:8000
# frontend dev with hot reload: run the api command above, then `cd web && npm run dev` (http://localhost:5173)
```
Product photos, tap-to-filter chips (only / never), budget slider, AI search, "describe your style", a parametric 3D
viewer per frame (spin, front/side views, fold arms, sizes, colour and lens-tint preview), find-similar with locks,
guarded try-on request, compare tray and an Activity drawer with per-step timings and guard/verifier results.
The browser only calls the existing skills via `src/framewise/api.py`; it never ranks, filters or approves anything.
The 3D model is illustrative (built from catalogue shape/rim/material/sizes; lens height assumed per shape).
Photos load from the Lenskart CDN URLs in the Odin data; the synthetic fixture has none, so cards show an outline.

## Known limitations
See `system.md §9` (decisions, measured results, cuts). Official latency/cost caps, band rule and baselines are UNVERIFIED; ODIN has no shopper size band, so the shopper declares one live and offline Hit@10 has no band filter.

## Submission guide (maintained by Agent B, 19 Dec 2026)

### Run on new data (one command)
```bash
# prerequisite: the behaviour fixture must sit at data/synthetic (README Setup). The 24 regression cases and
# journeys always run on it, whatever --data-dir says; without it they are NOT RUN and `run` exits 3
FRAMEWISE_BEDROCK_ENABLED=0 python -m framewise run --data-dir <new_data_dir> --config config/fixture.yaml --evaluate-only
python -m framewise eval  --data-dir <dir> --config <cfg> --label <name>   # Hit@10 (cold/warm) + cases + journeys
python -m framewise bench --data-dir <dir> --config <cfg> --n 120         # E2E journey P50/P95
python -m framewise dashboard                                                 # read-only engineering evidence dashboard (artifacts/)
python -m framewise demo  --data-dir <dir> --config <cfg> --db artifacts/<name>.sqlite3   # offline scripted chain
```
Exit codes for `run` / `eval`:

| Code | Meaning | Verified by Agent B (clean push-list copy, 14:54 IST) |
|---|---|---|
| 0 | pass: data loaded, regressions + journeys ran, 0 blockers | yes (fixture present, 24/24) |
| 1 | blocker failure (`eval --fail-on-blocker`; `run` per Agent A) | not triggered (would need a failing build); `eval --fail-on-blocker` without the fixture gave 1 at 14:51 |
| 2 | schema/data error, e.g. a missing or renamed required column (named in the message) | yes (`frame_id` → `frame_code`) |
| 3 | release gate: regression fixture missing, so regressions + journeys NOT RUN (`run`) | yes (stderr `RELEASE GATE: REGRESSION NOT RUN (exit 3)`) |

A required column that is missing or renamed → exit code **2** and the missing column is named (verified in a clean venv: `docs/agent_b/CLEAN_RUN.md`). Map different column names via `schema_mapping` in the config.

### Where reports are
- Eval: `artifacts/eval/eval_validation_<run_id>_<label>.{json,md}`, `artifacts/eval/latest.md`
- Bench: `artifacts/eval/bench_<dataset>_<ts>.json`
- Live provider evidence: `docs/agent_b/LIVE_PROVIDER.md`, `artifacts/agent_b/live_latency.json`
- Clean-environment, offline and hygiene proofs: `docs/agent_b/CLEAN_RUN.md`, `docs/agent_b/HYGIENE.md`
- Rubric evidence map: `docs/agent_b/RUBRIC_EVIDENCE.md`. `artifacts/` is gitignored, so re-run the commands to reproduce the reports.

### Synthetic vs official
- `data/synthetic` = organiser synthetic fixture (constrained, serving-equivalent protocol); `data/odin` = synthetic customers + **restricted real catalogue** (never committed). ODIN offline Hit@10 is an UNCONSTRAINED comparison (no shopper band in the source).
- Nothing here is an official score. Official latency/cost caps, the band rule and baselines are **UNVERIFIED**.

### Measured (validation split; local Windows laptop)
| What | Result | Source |
|---|---|---|
| Hit@10, global popularity (champion) | ODIN 0.0763 (cold 0.0683 / warm 0.1053); fixture 0.177 | `system.md §9.2` |
| Regression cases / scripted journeys, deterministic | 24/24, all journeys passed, 0 blockers | `system.md §9.9` |
| Same, **live Bedrock** | 24/24 cases, 24/24 journeys, 0 blockers; 7 real calls, 7,663 in / 825 out tokens | `artifacts/eval/eval_validation_20261219T090612Z_agentB-live-bedrock.md` |
| E2E journey latency, no LLM (n=120) | ODIN p50 192 / p95 356 ms; fixture p50 177 / p95 272 ms | `artifacts/eval/bench_*.json` |
| `interpret_text` with live Bedrock (n=20) | p50 2,732 / p95 4,276 ms; ≈1,276 in / 126 out tokens per call | `docs/agent_b/LIVE_PROVIDER.md` |
| Cost per 1k sessions | No-LLM path: provider ₹0, compute UNMEASURED. Bedrock path: **UNMEASURED** (official rate not sourced; tokens measured) | — |

### Claims we do / do not make
| We claim | We do **not** claim |
|---|---|
| All 24 implemented scripted journeys and 24 regression cases passed, deterministic and with live Bedrock (labels written by the builder) | That 24/24 means 100% task success in general, or an official L-level |
| Top-10 lists are distinct, verified SKUs in the strict size band; underfill is explained, never padded | That the ODIN offline Hit@10 equals live, band-constrained serving accuracy |
| Optical output is **illustrative horizontal geometry, not lens thickness**; an optician must assess finished thickness; `optical.approved=false` | Real lens thickness, comfort, fit or medical safety; any Rx repair or diagnosis |
| Try-on is a **sandbox pending request** behind an independent ALLOW/BLOCK/REVIEW guard (owner, revision, idempotency, one proposal = one effect) | Real store bookings, real stock or any external write |
| Live Bedrock verified: **yes**, us-east-1, Opus 4.5 inference profile, synthetic style text only (`docs/agent_b/LIVE_PROVIDER.md`) | That the LLM approves writes or picks IDs or numbers: every plan is re-checked deterministically and confirmed by the user |
| Champion chosen on validation only; LightGBM lost the paired bootstrap gate; ALS was cut | Real-world uplift from simulated data |
| Measured local latency (stated boundaries) | Production latency, concurrency, cold start, or a Bedrock cost figure |

### Known limitations (from `system.md §9.5`, §9.9 and Agent B checks)
- ODIN has no shopper band: the shopper declares one live, and offline ODIN ranking is unconstrained. On ODIN, four exact locks cut verified alternatives from 45.7% to 16.0%, and optical alternatives are ≤3/114.
- Journey labels are builder-written, not independent graders. Fashion/trends were cut (no permitted sources).
- `repo.get_trace` in the local UI is not owner-scoped (single-user local UI); the confirmation digest does not bind the catalogue/policy version.
- Text screen is heuristic: only runs of ≥4 spelled-out digits stay local, so e.g. "teen hazaar" reaches the provider. The model's wrong budget (13,000) was then forced to ASK by the cross-check.
- Without `data/synthetic` the behaviour cases and journeys are NOT RUN (rank and demo still run) and `run` exits **3**.

- Budget (§9.17): only a shopper-confirmed budget filters. A declared budget is pre-filled with provenance, and the suggested range (from earlier purchases' listed prices, past-only) is advisory and used only by A/B arm B for ordering. A shopper with nothing confirmed sees "Not specified".

### Submission checklist (owner)
- [x] H1 fixed and hygiene scan re-run (14:50 IST) · [ ] final held-out test run once (Agent A) · [ ] Loom recorded per `docs/agent_b/LOOM_SCRIPT.md`, plays when logged out · [ ] GitLab push authorised (code only, no data/secrets) · [ ] submitted before 16:30 IST, receipt kept

## Optional-feature flags (`src/framewise/flags.py`)

All of these default to enabled. Set one to `0`, `false`, `no` or `off` to disable it.

| Flag | When disabled or failing |
|---|---|
| `ENABLE_NDCG` | NDCG@10 is skipped (`ndcg_status`). Other metrics continue. |
| `ENABLE_MRR` | MRR@10 is skipped (`mrr_status`). Other metrics continue. |
| `ENABLE_WEIGHTED_EVALUATION` | The dashboard combined score uses 100% Hit@10. |
| `ENABLE_PERSONALIZATION` | A/B arm B serves global popularity, and an `ab_recommend_fallback` step is written to the trace. |
| `ENABLE_AB_TESTING` | The A/B demo toggle is hidden. |
| `ENABLE_BEDROCK` | Kill switch only: forces the provider off and never turns it on. The deterministic parser is used. |
| `ENABLE_REGRET_SWAP` | `find_alternatives` returns NO_MATCH `FEATURE_DISABLED`, the original is kept, and the result is traced. |

The guard, the independent verifiers, owner authorisation and the size-band filter are **not** flags and are always on.

The dashboard's weighted selection score is w1·Hit@10 + w2·NDCG@10 + w3·MRR@10. It defaults to 60/25/15, and the weights always sum to 100%. It uses cached validation metrics only and is experimental: it never replaces the champion.

When a metric is unavailable, its weight is redistributed proportionally over the remaining metrics. If neither NDCG nor MRR is available, or weighting is disabled, the score is 100% Hit@10.
