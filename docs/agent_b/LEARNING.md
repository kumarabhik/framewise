# Self-improving recommender, gated (L1–L4)

LANE B, 20 Dec 2026 (00:40–06:35 IST). Design §5 R2, §8, §11. Roadmap +120–180: "batch/incremental preference learning with immutable chronological holdouts; no autonomous retrain/deploy".

Entry point: `python -m framewise.learning {simulate,replay,propose,approve,rollback,status}`. Code: `src/framewise/learning/`.

**What this does not touch.** The official Engine A list (`recommend_frames`) and the Track 2 submit never import `framewise.learning`; `tests/test_learning_registry.py::test_official_paths_do_not_read_the_registry` checks this.
- **Clicks:** never enter any official rank or the replay.
- **Test split:** never read.
- **Registry:** approving a candidate moves a pointer in `artifacts/models/registry.json`, which nothing served reads yet (see "Open for the owner").

## Results at a glance

| Step | Data | Headline | Evidence |
|---|---|---|---|
| L1 | fixture, SIMULATED | Round 1, identical clicks: pairwise does not beat additive at w=0.15 (−0.001 [−0.004, +0.001]) and loses at w=0.5 (−0.014 [−0.020, −0.007]) | `artifacts/agent_b/learning_simulate_20261220T005809Z.*` |
| L2 | fixture, SIMULATED | By round 5, pairwise beats additive at both weights, but not the simpler winner-minus-loser (WML) baseline | same |
| L3 | fixture + Track 2, real purchases | The configured champion's retrained candidate passes the gate in 1 of 6 non-sanity windows (fixture 1/3, Track 2 0/3); Track 2 improves by +0.33 pp (CI above 0), below the 1 pp bar | `artifacts/agent_b/learning_replay_*` |
| L4 | registry | `propose` is PENDING-only and idempotent; refuses forged, automated, failed-gate, stale and tampered approvals; rollback works; corrupt or missing artifact falls back | `tests/test_learning_registry.py`, CLI transcript below |
| Invariants | | `recommend_frames` unchanged under both learners; Track 2 submit sha256 unchanged | below |

## L1: in-session pairwise learner

`learning/pairwise.py`: pairwise logistic with a diagonal precision and a neutral prior (θ = 0, h = 1):

```text
d = x(winner) − x(loser);  p = σ(θ·d);  h += p(1−p)d²;  θ += η(1−p)d / h;  θ = clip(θ, ±3);  η = 0.5
session score(frame) = σ(θ·x(frame)) ∈ (0, 1); 0.5 = neutral
```

- **Features:** 24 interpretable features (`learning/features.py`).
  - One-hot shape ×7, colour ×7 (6 most frequent + other), material ×4, and frame type ×2.
  - Price tercile ×3 and standardised width ×1.
  - Unknown values encode as zeros, so an unknown value never gets an advantage.
- **Choices:** `prefer` is a vote. `both` is recorded but is not a vote. `neither` dismisses both frames from this session's view only. `undo` drops the last choice and replays the retained log from the neutral prior.
- **Where it applies:** only in arm B's session view, as the session component of `feedback.session_rank`. It reorders inside the same eligible set: hard locks, exclusions, allows and budget apply first.
  - `dismissed` can only remove frames, and every list is re-verified.
  - It is opt-in (`Experiment(app, session_learner="pairwise")`); the default stays `additive`.
- **Pairs from events:** only explicit comparisons among frames shown in the session.
  - A click, like or shortlist beats a dislike, and a like beats a click-only frame.
  - A frame with no reaction is never treated as a loser (unobserved ≠ disliked, design §5.4).

### Same SIMULATED clicks, round 1 (the L1 comparison)

Command: `python -m framewise.learning simulate --n 300`.
- **Data:** fixture sha `842b5bba5543c5b6`, history = train split only, seed 20261220.
- **Scale:** 300 shoppers, 5 rounds; run 24.9 s + load.

Every method sees the identical round-0 list and the identical simulated reactions in round 1. The methods share the same pop:history components and session weight; only the session component differs. In the table, the CI columns are differences in taste-match@10, round 1, 95% bootstrap CI.

| Session weight | Pairwise − additive | Pairwise − WML | Pairwise − taste-blind control |
|---|---|---|---|
| 0.15 (shipped) | −0.0011 [−0.0036, +0.0014] | −0.0033 [−0.0052, −0.0016] | +0.0094 [+0.0067, +0.0123] |
| 0.50 (bound) | −0.0138 [−0.0200, −0.0073] | −0.0119 [−0.0162, −0.0077] | +0.0397 [+0.0314, +0.0482] |

After one round of clicks, the pairwise learner is no better than the existing additive signal. It needs several rounds of comparisons before it overtakes it (L2).

## L2: multi-round learning curve (SIMULATED)

Same run. Taste-match@10 of the session view per round, mean of 300 shoppers. After round 5 each shopper had 14.4 events and 21.0 derived pairs on average.

**Session weight 0.15 (shipped)**

| Method | r0 | r1 | r2 | r3 | r4 | r5 | Δ r5 − r0 [95% CI] | Overlap with official, r5 | Verifier |
|---|---|---|---|---|---|---|---|---|---|
| additive | 0.240 | 0.252 | 0.255 | 0.259 | 0.260 | 0.261 | +0.0214 [0.0178, 0.0251] | 0.855 | 100% |
| WML | 0.240 | 0.254 | 0.260 | 0.263 | 0.267 | 0.268 | +0.0285 [0.0243, 0.0329] | 0.817 | 100% |
| pairwise | 0.240 | 0.250 | 0.258 | 0.263 | 0.268 | 0.270 | +0.0304 [0.0262, 0.0349] | 0.807 | 100% |
| control | 0.240 | 0.241 | 0.243 | 0.241 | 0.243 | 0.243 | +0.0033 [0.0001, 0.0065] | 0.808 | 100% |

Round 5: pairwise − additive +0.0090 [0.0058, 0.0124]; pairwise − WML +0.0019 [−0.0009, +0.0047].

**Session weight 0.50 (bound)**

| Method | r0 | r1 | r2 | r3 | r4 | r5 | Δ r5 − r0 [95% CI] | Overlap with official, r5 | Verifier |
|---|---|---|---|---|---|---|---|---|---|
| additive | 0.240 | 0.293 | 0.324 | 0.340 | 0.346 | 0.351 | +0.1114 [0.0999, 0.1232] | 0.568 | 100% |
| WML | 0.240 | 0.292 | 0.327 | 0.349 | 0.365 | 0.378 | +0.1383 [0.1253, 0.1507] | 0.418 | 100% |
| pairwise | 0.240 | 0.280 | 0.313 | 0.336 | 0.358 | 0.376 | +0.1358 [0.1238, 0.1490] | 0.393 | 100% |
| control | 0.240 | 0.240 | 0.239 | 0.243 | 0.253 | 0.251 | +0.0109 [0.0007, 0.0208] | 0.410 | 100% |

Round 5: pairwise − additive +0.0244 [0.0113, 0.0364]; pairwise − WML −0.0024 [−0.0122, +0.0077].

**Reading:**
- **Pairwise vs additive:** learning from comparisons beats the additive signal after a few rounds, at both weights.
- **Pairwise vs WML:** it is statistically indistinguishable from the much simpler winner-minus-loser count. On this click model, the diagonal precision earns nothing measurable.
- **Control drift:** the taste-blind control drifts a little upward (+0.003 and +0.011, CIs just above 0). About a tenth of the movement is re-scoring noise, not signal.
- **Cost of drift:** at w=0.5, every learner changes about 60% of the official top 10 by round 5.

**Recommendation:** keep `additive` as the default. If the owner wants a learner in the session view, WML is the cheaper choice with the same measured effect.

All of this rests on an authored click model; no real-world uplift is claimed. The click model is unchanged from B5: click p = 0.10 + 0.50·match, like 0.4 if match ≥ 0.75, dislike 0.3 if match ≤ 0.25.

## L3: learning from new purchases over time (real history, no simulation)

`learning/replay.py`. The pre-test purchases (train + validation; the test split is excluded and a test checks that it is never read) are cut into 5 chronological windows of equal count. For each window t+1:
- **Champion:** the configured model, fitted once before cutoff 1 and then frozen.
- **Candidate:** the same model class, retrained on all purchases before cutoff t.
- **Scoring:** both score the window's purchases by exact-band Hit@10. Every distinct list goes through the independent verifier.
- **Gate:** paired, shopper-clustered bootstrap (1,000 replicates) and the design §5.4 gate: CI lower bound > 0, Δ ≥ 1 pp, 0 violations, cold decline ≥ −1 pp.
- **Cold vs warm:** cold buyers have no purchase before the cutoff; warm buyers have one.

Window 2 is the sanity row: candidate = champion, Δ = 0.

### Fixture

Configured champion is `global_popularity`.
- **Command:** `python -m framewise.learning replay --windows 5 [--model …]`.
- **Data:** sha `842b5bba5543c5b6`, 8,900 pre-test purchases.
- **Runtime:** 0.35 s (global), 0.84 s (conditional), plus about 3 s load.

| Model | Window | Train (cand / champ) | n | Champion → candidate Hit@10 | Δ [95% CI] | Cold n: champ → cand | Warm n: champ → cand | Violations | Gate |
|---|---|---|---|---|---|---|---|---|---|
| global | 3 | 3,560 / 1,780 | 1,780 | 0.1500 → 0.1624 | +0.0124 [+0.0017, +0.0215] | 1,312: 0.159 → 0.168 | 468: 0.126 → 0.145 | 0 | PASS |
| global | 4 | 5,340 / 1,780 | 1,780 | 0.1483 → 0.1461 | −0.0022 [−0.0109, +0.0078] | 1,133: 0.157 → 0.151 | 647: 0.133 → 0.138 | 0 | FAIL |
| global | 5 | 7,120 / 1,780 | 1,780 | 0.1629 → 0.1719 | +0.0090 [−0.0017, +0.0190] | 1,013: 0.157 → 0.169 | 767: 0.171 → 0.176 | 0 | FAIL |
| conditional | 3 | 3,560 / 1,780 | 1,780 | 0.1292 → 0.1404 | +0.0112 [−0.0006, +0.0244] | 1,312: 0.142 → 0.153 | 468: 0.094 → 0.105 | 0 | FAIL |
| conditional | 4 | 5,340 / 1,780 | 1,780 | 0.1157 → 0.1326 | +0.0169 [+0.0050, +0.0305] | 1,133: 0.125 → 0.140 | 647: 0.099 → 0.119 | 0 | PASS |
| conditional | 5 | 7,120 / 1,780 | 1,780 | 0.1152 → 0.1567 | +0.0416 [+0.0262, +0.0569] | 1,013: 0.111 → 0.158 | 767: 0.121 → 0.155 | 0 | PASS |

### Track 2 (`config/track2_app.yaml`, adapter `track2_public`)

- **Command:** `python -m framewise.learning replay --data-dir data/track2 --config config/track2_app.yaml --windows 5 [--model …]`.
- **Data:** sha `2ffcae2a6345fcaa`, 144,361 pre-test orders.
- **Runtime:** 2.4 s (global) and 8.2 s (conditional) for the replay; 10.0 s and 15.9 s wall including load.
- **Metric:** this is the app's exact-size-band Hit@10, not the organiser's ±5 mm Track 2 metric, so it is not comparable with the Track 2 ranker's 23.83%.

| Model | Window | Train (cand / champ) | n | Champion → candidate Hit@10 | Δ [95% CI] | Cold n: champ → cand | Warm n: champ → cand | Violations | Gate |
|---|---|---|---|---|---|---|---|---|---|
| global | 3 | 57,744 / 28,872 | 28,872 | 0.0517 → 0.0521 | +0.0004 [−0.0005, +0.0015] | 22,996: 0.052 → 0.052 | 5,876: 0.051 → 0.052 | 0 | FAIL |
| global | 4 | 86,616 / 28,872 | 28,872 | 0.0604 → 0.0609 | +0.0005 [−0.0007, +0.0017] | 20,173: 0.059 → 0.060 | 8,699: 0.063 → 0.063 | 0 | FAIL |
| global | 5 | 115,488 / 28,872 | 28,873 | 0.0564 → 0.0597 | +0.0033 [+0.0022, +0.0045] | 17,925: 0.055 → 0.059 | 10,948: 0.058 → 0.060 | 0 | FAIL (Δ < 1 pp) |
| conditional | 3 | 57,744 / 28,872 | 28,872 | 0.0477 → 0.0531 | +0.0054 [+0.0037, +0.0072] | 22,996: 0.047 → 0.053 | 5,876: 0.049 → 0.054 | 0 | FAIL (Δ < 1 pp) |
| conditional | 4 | 86,616 / 28,872 | 28,872 | 0.0553 → 0.0598 | +0.0045 [+0.0028, +0.0062] | 20,173: 0.055 → 0.059 | 8,699: 0.057 → 0.062 | 0 | FAIL (Δ < 1 pp) |
| conditional | 5 | 115,488 / 28,872 | 28,873 | 0.0525 → 0.0602 | +0.0077 [+0.0058, +0.0093] | 17,925: 0.052 → 0.060 | 10,948: 0.054 → 0.061 | 0 | FAIL (Δ < 1 pp) |

**Reading:**
- **Configured champion:** retraining `global_popularity` on more purchases passes the gate in 1 of 3 fixture windows and 0 of 3 Track 2 windows.
- **Track 2 effect:** the gain is real (CI above 0 in window 5) but about a third of the 1 pp bar.
- **Conditional popularity:** gains more from retraining, but stays below global popularity on the fixture (window 5: 0.157 vs 0.172). Its passes are against its own frozen version and are not a case for changing the app's champion.
- **Cold vs warm:** reported separately above; there is no material cold decline in any row.
- **Violations:** 0 everywhere.

## L4: gated registry

`learning/registry.py`, `artifacts/models/registry.json` (gitignored under `/artifacts/`).
- **Log:** append-only, with a hash chain (`prev_hash → hash`). State is always re-derived by replaying the log, and editing any past entry is detected and refused.
- **`propose`** (automated actor):
  - fits the candidate before the last pre-test cutoff;
  - scores the final pre-test window against the current champion;
  - writes the candidate and its evidence (including paired hits) as content-hashed files;
  - appends a PENDING entry.
  - On an empty registry it first records the frozen baseline champion, the same one as in L3.
  - The same data gives the same candidate id, so a repeat adds no entry. `propose` never moves the pointer.
- **`approve ID --reviewer NAME --reason TEXT`:** moves the pointer only if all of these hold:
  - a non-automated reviewer and a non-empty reason;
  - the candidate is known and PENDING;
  - the artifact and evidence sha256 match;
  - the gate, recomputed from the stored paired hits, passes;
  - the evidence was measured against the current champion (otherwise: re-propose).
  - Re-approving the champion is a no-op.
- **`rollback --reviewer --reason`:** restores the pointer the last approval replaced. With nothing to roll back it is refused.
- **Fallback:** a missing or corrupt champion artifact falls back to the previous champion, then to `SHIPPED_DEFAULT`. A corrupt registry also gives `SHIPPED_DEFAULT`.
- **No log-driven changes:** the registry reads no failure logs and generates no changes from them.

### Real runs

| Run | Command | Result |
|---|---|---|
| fixture | `python -m framewise.learning propose` | baseline `m_186a2c2398208795`; candidate `m_4be1d0dd01dac622` **PENDING, gate FAILED**: Δ +0.0090 [−0.0017, +0.0190]. Not approved |
| Track 2 | `python -m framewise.learning propose --data-dir data/track2 --config config/track2_app.yaml --registry-dir artifacts/models/track2_app` (8.8 s) | baseline `m_c4ea00968f62edfa`; candidate `m_2a14f295490c59fc` **PENDING, gate FAILED**: Δ +0.0033 [+0.0022, +0.0045], below 1 pp. Not approved |

The demo ran the full lifecycle on a scratch registry with `--model conditional_popularity` (fixture), where the gate passes (Δ +0.0416 [0.0262, 0.0569]). The CLI exit codes:

| Step | Result | Exit |
|---|---|---|
| `approve m_forged …` | REFUSED: unknown candidate (forged or never proposed) | 2 |
| `approve <cid> --reviewer bot …` | REFUSED: automated actors cannot approve | 2 |
| `approve <cid> --reviewer "Demo Reviewer" --reason "replay gate passed"` | APPROVED; pointer moves from baseline to cid | 0 |
| same again | ALREADY_CHAMPION, no new entry | 0 |
| `rollback --reviewer "Demo Reviewer" --reason "demo rollback"` | ROLLED_BACK to baseline | 0 |
| `rollback` again | REFUSED: nothing to roll back | 2 |

Resulting log: `0 baseline framewise.learning`, `1 propose framewise.learning`, `2 approve Demo Reviewer`, `3 rollback Demo Reviewer`. Each entry carries its reason.

**Privacy:** Track 2 evidence files contain pseudonymous shopper ids and per-purchase hits. They live only under the gitignored `/artifacts/` and must not be pushed or shared.

## Tests and invariants

- **New tests:**
  - `tests/test_learning.py` (21): update rule, clipping, Both/Neither/undo, bad input, pairs rule, eligible-set integrity with `neither`, neutral prior = identical order, live-feedback flag off, simulation labelled/verified/deterministic, bound enforced.
  - `tests/test_learning_registry.py` (30): test split never read (scrambling it changes nothing), sanity window, leakage, gate boundaries, propose idempotent, failed-gate/forged/automated/empty-reason approvals refused, approve idempotent, replay idempotent, rollback, edited log entry and edited evidence refused, stale evidence refused, missing/corrupt fallback, loaded champion ranks like the fitted one, CLI exit codes, official paths don't import `framewise.learning`.
  - The leakage test deletes all events at or after the cutoff, refits, and asserts identical `p0` and band/Rx counts for both models; it also checks that the cutoff boundary is exclusive.
- **Extended:** `tests/test_feedback_eval.py::test_official_recommend_frames_unchanged_by_feedback` now runs for `additive` and `pairwise`. In both, `recommend_frames` ids are identical before and after 4 likes + 2 dislikes, and the arm B list is verified and distinct. For `pairwise`, the session view did move.
- **Full suite:** `python -m pytest -q`: **482 passed** in 188 s (was 409 + 7 skipped in the B3 clean venv; this dev environment has all extras).
- **Track 2 submit:** `python -m framewise.track2 submit --data-dir data/track2 --out <scratch>/submission_after_learning.csv`: exit 0, sha256 **`68ff7ec4fd2cf1a04fdf84898b06a2d04d096a4c2e9823192a674b604f7a9f98`**, byte-identical to `artifacts/track2/submission.csv`. ALS was active, 19,260 rows, 0 list errors, total 329.7 s (it ran alongside pytest, so the time is not comparable with B3's 239.5 s). No promotion was approved, so nothing was meant to change.

## Open for the owner

1. **Wiring the registry:** nothing served reads it. To make an approved candidate serve, the app (LANE A's `app.py`) would call `Registry.resolve_champion(ds, cfg)`, which falls back to the shipped default. This is an owner decision; on current evidence no candidate of the configured champion passes the gate, so wiring it would change nothing today.
2. **Pairwise "this or that" UI:** Both/Neither exist in the learner, but there is no API or UI event for an explicit pairwise choice. Arm B currently derives pairs from like/dislike/click. Adding one needs a LANE A endpoint; a spec is in LANE_B_LOG.
3. **Which session learner:** additive (current default), pairwise, or WML. The evidence above favours keeping additive, or WML if a learner is wanted.
