# Decisions

## 2026-12-19 12:21 IST — Bedrock provider plumbing added before Iteration 0 baseline

- **Proposed change:** Add `framewise bedrock models|check|plan` CLI commands, `src/framewise/planner.py` (one bounded Converse call, forced `submit_plan` tool schema, max 512 output tokens, timeout from config, zero retries) and typed provider config with env overrides.
- **Evidence:** Owner request ("I have AWS credits for Bedrock, include it in my CLI"). 40 offline pytest cases pass using a fake client. No live call made yet: this machine has no AWS credentials configured (`NoCredentialsError`).
- **Consequence:** Deviates from agents.md §2 order (eval + Iteration 0 baseline first; Bedrock is Iteration 1). Kept isolated: no ranking, guard or write path touches the planner, and the baseline needs neither boto3 nor network. `provider.enabled` stays `false` in fixture.yaml; enable per shell with `FRAMEWISE_BEDROCK_ENABLED=1`.
- **Safety:** Input screen blocks Rx terms, signed lens powers, PD, emails and phone numbers before any call. Output is Pydantic-validated (extra fields forbidden, four lock attributes only). Budget accepted only if the number appears in the shopper text. AWS credits do not make cost zero: cost is `UNMEASURED` until token rates and their source are set in config. Official cost cap still UNVERIFIED.
- **Acceptance:** `python -m framewise bedrock check` returns `status: OK` with real token counts; `bedrock plan "gold nahi, 2500 tak"` returns `check.decision: ACCEPT`. Not yet met (no credentials).
- **Not done:** deterministic Hinglish fallback parser, trace persistence, controller wiring, catalogue vocab injection.
- **Owner:** Abhishek Kumar.
