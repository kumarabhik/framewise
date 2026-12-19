# Anticipated judge questions — truthful answers (Agent B, 19 Dec 2026)

Every number below comes from a saved artifact (path in brackets). "Synthetic" means organiser fixture or ODIN synthetic customers. Nothing is an official score.

**1. Your Hit@10 is 0.076 on ODIN. Isn't that weak?**
Yes, in absolute terms. ODIN is sparse: 78% of validation shoppers are cold, and same-SKU repurchase is ≈0. We report it as measured, all-request, against an unconstrained protocol. Every challenger we tried was lower: conditional 0.0674, LightGBM 0.0649, personalised 0.0744. The held-out result was 0.0804, run once. [`system.md §9.2, §9.12`, `artifacts/eval/tournament_*`, `personalized_vs_global_*`]

**2. Why keep plain popularity instead of your LightGBM model?**
The pre-declared gate (paired shopper bootstrap, CI lower bound > 0 and Δ ≥ 1 pp) failed. ODIN Δ −1.15 pp, CI95 [−2.05, −0.26]; fixture Δ −4.2 pp. LightGBM is also ~50× slower (p95 6.4 ms vs 0.12 ms). We stopped after one diagnostic variant rather than tune toward the validation set. [D16]

**3. How do you know there's no leakage?**
History is frozen before each split's cutoff and the splits never overlap. `tests/test_leakage.py` runs counterfactuals (poison the future, mutate targets, permute rows, prefix equivalence), and a deliberately leaky fit is detected. The budget suggestion uses train-split purchases before the session time only, with its own poisoning test. Agent B independently recomputed Hit/NDCG/MRR and they match exactly. [`docs/agent_b/METRICS_VERIFICATION.md`]

**4. Does the offline ODIN number reflect what a shopper sees?**
No, and we say so. ODIN has no shopper size band, so offline scoring is UNCONSTRAINED. Live serving applies a strict declared band. The fixture eval is the constrained, serving-equivalent one: 0.177 validation, 0.1668 held-out. [D2, D30]

**5. What stops the LLM from doing something unsafe?**
The LLM only *proposes* typed preference ops from style text. A deterministic cross-check re-reads every plan (negation flips, contradictions, budget mismatches → ASK). Each op is a separate, user-confirmed, guarded write. It never sees Rx, PD, catalogue rows or names. Taps never call it. Live: 18/19 provider successes, 1 invalid output fell back locally. [`docs/agent_b/LIVE_PROVIDER.md`]

**6. Show me the guard catching something real.**
An external review predicted one proposal could be confirmed twice with different idempotency keys. We reproduced it (2 actions from 1 proposal), saved REG-ADV01, fixed it (guard rule + DB unique index), and a human approved the regression. The demo denies 6/6 poisoning attempts with 0 extra rows: other owner, forged digest, double consume, out-of-band, unknown SKU, stale revision. [D25, `artifacts/release/demo_5min_*.txt`]

**7. What does a try-on actually do?**
It writes a *pending sandbox request* row after explicit confirmation, owner, revision and idempotency checks. No store booking, no stock reservation (stock shows "unchecked"), no external call.

**8. Your optical "swap": are you claiming thinner lenses?**
No. It is illustrative horizontal edge geometry at an assumed index. `optical.approved=false`, and an optician must assess finished thickness. Cylinder, plus, mixed and missing-PD prescriptions abstain. On ODIN the useful swaps are mostly labelled lower-price or closer-width fallbacks: optical alternatives ≤3/114. [D9, D20, D31, lock coverage]

**9. What does it cost?**
Tap-only journeys: provider $0, compute unmeasured. LLM-assisted journeys: ~1,064–1,276 input / 113–126 output tokens per call (measured), so **≈$0.008–0.010 per call, ≈$8–10 per 1k sessions** *at an estimated list rate* ($5/$25 per 1M). That rate is not verified on the AWS Bedrock pricing page for our cross-region profile, so it's an estimate, not a bill. [`artifacts/eval/economics.json`]

**10. How fast is it?**
Measured locally: E2E journey without LLM p95 272 ms (fixture) / 356 ms (ODIN), n=120, warm process. With one live Bedrock call, p95 ≈ 4.3 s (n=20). No concurrency or production network test. Official caps were not supplied, so UNVERIFIED.

**11. 24/24 journeys passing: aren't those your own tests?**
Yes. The labels are builder-written from `shopper_tasks.csv`, so they are not independent graders. We tightened them after a too-clean first pass, and mutation tests prove the checkers fail on bad output (e.g. `allow_cylinder=true` makes T16 fail). We claim "all 24 scripted journeys passed", not "100% task success".

**12. Is the A/B test evidence of uplift?**
No. It is a demo harness on synthetic sessions: stable hash assignment, the same eligibility, verifier and guard in both arms, deduplicated events, SRM check. No real traffic, so no uplift claim. Offline, personalised_v0 shows no gain (fixture Δ 0.0, ODIN Δ −0.19 pp, CI includes 0). Agent B found that when arm B falls back to the champion, its events are still labelled `personalized_v0` (reported as a finding).

**13. What happens if Bedrock is down or disabled?**
The deterministic Hinglish parser produces the same typed plan and the journey continues. Proven: an offline demo in a clean venv with boto3 not even installed (exit 0), and evals with the provider off: 24/24. [`docs/agent_b/CLEAN_RUN.md`]

**14. Can it run on our new data?**
One command: `python -m framewise run --data-dir <dir> --config <cfg> --evaluate-only`. Exit 0 pass, 1 blockers, 2 schema error naming the column, 3 regression fixture missing. Proven on a clean push-list copy and on a reshuffled copy of the fixture. It has **not** been proven on a genuinely new organiser dataset (we don't have one); other column names need `schema_mapping` in the config.

**15. What would you do next with another week?**
Get the official band rule, caps and baselines. Run a real authorised A/B with logged propensities. Re-attempt a learned ranker only with richer repeat behaviour, or ALS once warm coverage is meaningful. Optician-approved optics. Make the eval mark feature-disabled cases as N/A instead of failing. Fix A/B event attribution on fallback.
