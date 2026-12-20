"""Self-improving recommender, gated (design §5 R2, §8, §11; roadmap +120-180).

* L1 `pairwise`  : in-session pairwise logistic preference learner; reorders ONLY the separate session view (arm B).
* L2 `simulate`  : seeded multi-round SIMULATED-click evaluation (no real-world uplift is claimed).
* L3 `replay`    : chronological replay on real historical purchases (fit before cutoff, score the next window).
* L4 `registry`  : append-only, gated model registry. Nothing promotes automatically; a human approves.

Entry point: `python -m framewise.learning {simulate,replay,propose,approve,rollback,status,verify}`.
The official Engine A rank (`recommend_frames`, Track 2 submit) never reads anything in this package.
"""
