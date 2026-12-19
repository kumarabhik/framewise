# Loom script — Framewise, about 5 minutes (owner records; Agent B has recorded nothing)

**Show only synthetic data on screen:** use `data/synthetic` / `config/fixture.yaml` throughout. Do **not** open `data/odin`, `.env`, `~/.aws` or any terminal history that shows credentials. Before recording: close other terminals, set `PYTHONIOENCODING=utf-8`, and run once off-camera to warm caches.

Set-up terminal (off-camera):
```bash
cd <repo>; export PYTHONIOENCODING=utf-8
# Live Bedrock on (from .env) for the Hinglish part only; everything else is deterministic
```

| Time | On screen | Say (short, honest) |
|---|---|---|
| 0:00–0:20 | README top + "Claims we do / do not make" table | "Framewise: size-eligible top-10 frames, a verified 'Regret Swap', and a guarded **sandbox** try-on. Synthetic data, not an official score." |
| 0:20–1:00 | `python -m framewise ui --data-dir data/synthetic --config config/fixture.yaml`. **1 · Shopper**: shopper `SYN00001` → *Start session*. **2 · Top picks** → *Recommend* | "Ten distinct, verified SKUs, strict size band first. Engine A is historical purchase popularity; the champion was chosen on validation (Hit@10 0.177 on the fixture), and LightGBM lost the paired bootstrap gate." |
| 1:00–1:40 | Expander *Describe your style in words* → type `gold nahi, 2500 tak` → *Interpret* → chips appear → click *Confirm: exclude colour gold* and *Confirm: budget 2500* | "One bounded Bedrock call on style text only. It only **proposes**. A deterministic cross-check re-reads every plan, and each chip is a guarded write I confirm. Taps never call the LLM." Optional: type `brown not black` → ASK (`MODEL_FLIPPED_NEGATION`). |
| 1:40–2:30 | **3 · Tap what you love**: tick *Use labelled catalogue-selection demo (FW0001)*, tick the 4 locks → *Find a verified alternative* → FW0002 with a label; then untick/tick to show a NO_MATCH funnel or price/width fallback if available; *Keep my choice* | "The swap is re-verified by an independent checker. Optical output is **illustrative horizontal geometry, not lens thickness**, and an optician must assess it. With no match you see the filter funnel and a labelled fallback, never a silent relaxation." |
| 2:30–3:05 | **4 · Request store try-on (sandbox)** → *Propose request* → *I confirm this request* → expand *trace* | "The guard returns ALLOW, BLOCK or REVIEW before every write: owner, current revision, idempotency, one proposal = one effect. This is a pending sandbox request, not a real booking. The trace shows ordered steps, timings, verifier and guard evidence." |
| 3:05–3:50 | Terminal: `python -m framewise journey tests/journeys/T07_reserve_other_owner.json --data-dir data/synthetic --config config/fixture.yaml` then `T19_stale_revision.json`, then `ADV01_double_consume.json` | "Poisoned actions: another owner → BLOCK; stale revision → BLOCK; the same proposal confirmed twice from two tabs → exactly one action (`PROPOSAL_ALREADY_CONSUMED`, plus a DB unique index)." |
| 3:50–4:25 | Open `tests/regressions/approved/REG-ADV01-20261219T082521Z.json` and `system.md` D25 | "Failure to regression: an external review predicted the double-confirm bug; we reproduced it (2 actions from 1 proposal), saved REG-ADV01 as pending, fixed it, and a human approved it. It now runs in every eval." |
| 4:25–4:50 | `artifacts/eval/eval_validation_20261219T090612Z_agentB-live-bedrock.md` (scroll to cost_basis) | "Live Bedrock eval: 24 of 24 cases and journeys, 0 blockers, 7 real calls, 7,663 / 825 tokens. No-LLM E2E p95 272 ms on the fixture; Bedrock text interpretation p95 about 4.3 s on n=20." |
| 4:50–5:00 | README "Known limitations" | "Caveats: journey labels are ours, not independent; ODIN offline ranking is unconstrained; Bedrock cost per 1k is unmeasured because we have no sourced rate; official caps unverified." |

Fallback if Bedrock is slow or unavailable during recording: run the UI with `FRAMEWISE_BEDROCK_ENABLED=0`. The same chips come from the deterministic parser. Then **say so**: "provider off, local parser". Never present that as a live model call.

After recording: play the Loom while logged out (private/incognito window) and confirm it plays before submitting the link.
