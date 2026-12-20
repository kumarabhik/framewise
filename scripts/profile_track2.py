"""Profile the Track 2 two-stage recommender (candidates -> features -> rank) on a fixed shopper subset.

  python scripts/profile_track2.py --data-dir data/track2 --n 2000 [--save-ref ref.pkl | --check-ref ref.pkl] [--cprofile]

--save-ref writes the produced candidates, features and lists; --check-ref asserts the current code produces
exactly the same (used to prove an optimisation changed speed only). Also runs a leakage check: features built
from `past` must be identical when every event at/after the cutoff is removed from the dataset.
"""
from __future__ import annotations

import argparse
import cProfile
import io
import os
import pickle
import platform
import pstats
import sys
import time
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from framewise.track2 import data, ranker  # noqa: E402

CUTOFF = pd.Timestamp("2026-11-20")


def timed(label, fn, *a, **k):
    t = time.perf_counter()
    out = fn(*a, **k)
    dt = time.perf_counter() - t
    print(f"  {label:<22s} {dt:8.2f} s", flush=True)
    return out, dt


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/track2")
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--save-ref")
    ap.add_argument("--check-ref")
    ap.add_argument("--cprofile", action="store_true")
    ap.add_argument("--skip-leakage", action="store_true")
    ap.add_argument("--legacy-join", action="store_true",
                    help="time the pre-optimisation row-wise key join (df.astype(str).agg('|'.join, axis=1))")
    a = ap.parse_args()
    if a.legacy_join:
        from framewise.track2 import models
        models.join_keys = lambda df, keys: df[list(keys)].astype(str).agg("|".join, axis=1).to_numpy()
        print("legacy row-wise join (before optimisation)")
    print(f"machine: {platform.platform()} | {platform.processor()} | cpus={os.cpu_count()} | python {platform.python_version()}")
    ds, t_load = timed("load", data.load, a.data_dir)
    past, truth = data.split(ds, CUTOFF)
    shoppers = sorted(truth)[: a.n]                      # fixed, deterministic subset of validation buyers
    print(f"n shoppers = {len(shoppers)}, cutoff = {CUTOFF.date()}, past events = {len(past):,}")
    prof = cProfile.Profile() if a.cprofile else None
    if prof:
        prof.enable()
    ctx, t_ctx = timed("build_context", ranker.build_context, ds, past, CUTOFF, verbose=False)
    cand, t_c = timed("candidates", ranker.candidates, ctx, shoppers)
    feats, t_f = timed("build_features", ranker.build_features, ctx, cand)
    if prof:
        prof.disable()
    # a fixed model so rank() is comparable across code versions: train on these features with their labels
    lab = ranker.label(feats, truth)
    model, cols = ranker.train(lab, seed=7, n_estimators=100)
    recs, t_r = timed("rank", ranker.rank, model, cols, feats, ctx, shoppers)
    print(f"  per shopper: candidates {1000 * t_c / len(shoppers):.2f} ms, features {1000 * t_f / len(shoppers):.2f} ms, "
          f"rank {1000 * t_r / len(shoppers):.2f} ms")
    if prof:
        s = io.StringIO()
        pstats.Stats(prof, stream=s).sort_stats("cumulative").print_stats(25)
        print(s.getvalue()[:6000])

    key = ["shopper_id", "item"]
    snap = {"cand": cand.sort_values(key).reset_index(drop=True),
            "feats": feats.sort_values(key).reset_index(drop=True), "recs": recs}
    if a.save_ref:
        with open(a.save_ref, "wb") as f:
            pickle.dump(snap, f)
        print("reference saved:", a.save_ref)
    if a.check_ref:
        with open(a.check_ref, "rb") as f:
            ref = pickle.load(f)
        pd.testing.assert_frame_equal(snap["cand"], ref["cand"], check_exact=False, rtol=1e-12, atol=1e-12)
        pd.testing.assert_frame_equal(snap["feats"][ref["feats"].columns], ref["feats"], check_exact=False,
                                      rtol=1e-9, atol=1e-12)
        assert snap["recs"] == ref["recs"], "top-10 lists differ"
        print("IDENTICAL to reference: candidates, features (rtol 1e-9) and top-10 lists")

    if not a.skip_leakage:
        # leakage: remove every event at/after the cutoff from the dataset itself; features must not move
        ds2 = data.Dataset(ds.catalog, ds.shoppers, ds.events[ds.events["ts"] < CUTOFF].reset_index(drop=True),
                           ds.stock, ds.test_shoppers, ds.data_dir)
        past2, _ = data.split(ds2, CUTOFF)
        assert past2["ts"].max() < CUTOFF and len(past2) == len(past)
        ctx2 = ranker.build_context(ds2, past2, CUTOFF, verbose=False)
        sub = shoppers[:300]
        f1 = ranker.build_features(ctx, ranker.candidates(ctx, sub)).sort_values(key).reset_index(drop=True)
        f2 = ranker.build_features(ctx2, ranker.candidates(ctx2, sub)).sort_values(key).reset_index(drop=True)
        pd.testing.assert_frame_equal(f1, f2, check_exact=False, rtol=1e-6, atol=1e-9)  # ALS is seeded; float noise only
        print(f"LEAKAGE CHECK passed: features for {len(sub)} shoppers identical with all events >= cutoff removed "
              f"({len(ds.events) - len(ds2.events):,} events removed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
