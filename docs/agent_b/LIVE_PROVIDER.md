# Live provider evidence (Agent B, 19 Dec 2026)

Everything here comes from **real** Bedrock calls (trace provider `bedrock`, not `bedrock-SIMULATED`). Only synthetic style text was sent. No secrets, account IDs or credentials are recorded; console output was filtered for 12-digit numbers and access-key patterns before display.

## 1. Preflight (step 2)
| Field | Value |
|---|---|
| Time | 14:36:00 IST (09:06 UTC) |
| Command | `python -m framewise bedrock check` (reads `.env`, `FRAMEWISE_BEDROCK_ENABLED=1`) |
| Result | `status: OK`, exit 0 |
| Region | `us-east-1` |
| Model / inference profile | `us.anthropic.claude-opus-4-5-20251101-v1:0` (US cross-region inference profile) |
| Tokens | 14 in / 4 out |
| Latency | 3,410 ms wall (incl. client setup); provider-reported 1,069 ms |
| Cost basis | `UNMEASURED: no token rate configured` |

`bedrock models` was not needed (check passed) → NOT RUN.

## 2. Labelled live eval (step 3)
Command: `python -m framewise eval --data-dir data/synthetic --config config/fixture.yaml --label agentB-live-bedrock` (14:36:11 IST, exit 0, 54 s shell wall / 52.3 s report `wall_ms`).
Report: `artifacts/eval/eval_validation_20261219T090612Z_agentB-live-bedrock.{json,md}`; console log `artifacts/agent_b/live_eval.log`.

| Item | Result |
|---|---|
| Dataset | synthetic fixture, hash `842b5bba5543c5b6`, split **validation** |
| Regression cases | **24/24**, blocker 0 / major 0 / minor 0 |
| Journeys | **24/24**, blocker 0 / major 0 / minor 0 (incl. DIRTY01 "black ya brown chahiye, 3000 tak" → PASS, 4.9 s) |
| Blockers | **0** |
| cost_basis | provider_enabled true; **llm_calls 7** (simulated 0); **tokens_in 7,663 / tokens_out 825**; provider_cost `UNMEASURED: 7/7 real calls unpriced`; compute `UNMEASURED` |
| Journey wall | p50 181 ms, p95 3,701 ms (n=24; the p95 reflects the journeys that call Bedrock) |
| Rank (not provider-related) | global popularity Hit@10 0.177 (cold 0.178 / warm 0.1757), 0 violations |

**Verdict: the semantic cross-check fix (D27) holds on the real model for the 24 cases + 24 journeys: 0 blockers.** This is the first labelled live eval after the fix. No failures, so no regression was saved. Note: another labelled run, `eval_validation_20261219T090318Z_live-bedrock.*`, already existed at 14:33 IST. I did not run it and have not relied on it.

## 3. Live latency and tokens — `interpret_text` × 20 (step 4)
Script: `docs/agent_b/live_latency.py` (imports framewise read-only; DB `artifacts/agent_b/live_latency.sqlite3`; synthetic shopper SYN00001). Run 14:42:50 IST. Output: `artifacts/agent_b/live_latency.json`.

| Metric | Value |
|---|---|
| Texts | 20 fixed synthetic strings (Hinglish, negation, budget, two colours, contradictions, unsupported words, vague, spelled digits, injection) |
| Real Bedrock calls | **19** (provider `bedrock`, model above); 1 screened locally (injection → `LOCAL_ONLY_SCREENED`, 0 tokens, 2 ms) |
| provider_outcome | PROVIDER_SUCCESS 18 · PROVIDER_INVALID_OUTPUT_LOCAL_FALLBACK 1 ("make it look premium like a celebrity") · LOCAL_ONLY_SCREENED 1 |
| Skill status | OK 7 · ASK 13 |
| Tokens | **24,237 in / 2,400 out** total; ≈1,276 in / ≈126 out per call |
| `bedrock_plan` step (persisted trace) | p50 **2,766 ms**, p95 **4,326 ms**, mean 2,988 ms (n=19) |
| `interpret_text` wall (perf_counter) | all 20: p50 **2,732 ms**, p95 **4,276 ms**; Bedrock-called 19: p50 2,776 / p95 4,336 / max 5,419 ms (first call, client warm-up) |
| Cost per 1k | **UNMEASURED (rate not sourced)**. I queried the AWS Price List API (`pricing:GetProducts`, ServiceCode AmazonBedrock, us-east-1, first page of 100) at ~14:45 IST and found no Opus 4.5 entry, then stopped as time-boxed. Tokens per call are measured, so cost per 1k = (1,276 × in-rate + 126 × out-rate) × 1,000 once an official rate is cited. |

Behaviour observations (live model + deterministic cross-check, no code changed):
- Correct accepted plans: `gold nahi, 2500 tak` → exclude colour gold + budget 2500; `metal bilkul nahi chahiye` → exclude material metal; `rimless chahiye, gold nahi` → lock rimless + exclude gold; `cat eye shape, under 3500` → lock cat_eye + budget 3500.
- The cross-check turned risky model output into ASK: `brown not black` (MODEL_FLIPPED_NEGATION), `black ya brown` (MULTIPLE_PREFERRED_VALUES), contradictions, unsupported properties (lightweight/durable/premium).
- **`budget teen hazaar`** ("three thousand"): **sent to Bedrock**, because the screen only keeps text local for ≥4 consecutive number words. The model returned budget **13,000** (wrong). The cross-check caught it (`BUDGET_NOT_STATED_IN_TEXT`, `BUDGET_DISAGREES_WITH_TEXT` → ASK), so nothing wrong was proposed. But `system.md` D27(b) says "spelled-out digits … never sent to the provider", which overstates the code. See HANDOFF H4.
- `budget_under` / `max 1500 rupees tak` → model ASKed although the budget was clear. Safe, but adds friction: an ASK costs a round-trip and a confirmation.
- `no gold, no silver` → ASK `UNKNOWN_VALUE:colour` (silver is not in the fixture colour vocabulary). Correct, no silent drop.

Boundaries: sequential, one process, one Windows laptop on home network, n=20 (p95 at n=20 is roughly the 2nd-highest value). Not a production or concurrency claim. Official latency/cost caps are UNVERIFIED.
