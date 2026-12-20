"""Track 2 CLI.

  python -m framewise.track2 validate --data-dir data/track2            # local validation, all models
  python -m framewise.track2 submit   --data-dir data/track2 --out artifacts/track2/submission.csv

Exit codes: 0 ok, 2 data/schema error, 1 a produced file failed its own checks.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import pandas as pd  # noqa: E402

from framewise.config import OfficialLimits  # noqa: E402
from framewise.evals.caps import check_caps  # noqa: E402
from framewise.track2 import data, metrics, models, ranker  # noqa: E402

VAL_CUTOFF = data.TEST_CUTOFF - pd.Timedelta(days=data.HORIZON_DAYS)          # 2026-11-20
TRAIN_CUTOFF = VAL_CUTOFF - pd.Timedelta(days=data.HORIZON_DAYS)              # 2026-11-06


def _window(ds, cutoff, shoppers=None, truth_needed=True):
    past, truth = data.split(ds, cutoff)
    ctx = ranker.build_context(ds, past, cutoff)
    req = sorted(truth) if shoppers is None else list(shoppers)
    cand = ranker.candidates(ctx, req)
    feats = ranker.build_features(ctx, cand)
    if truth_needed:
        feats = ranker.label(feats, truth)
    return past, truth, ctx, req, feats


def cmd_validate(a) -> int:
    ds = data.load(a.data_dir)
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    lo, hi = ds.shoppers["fit_frame_width_min_mm"], ds.shoppers["fit_frame_width_max_mm"]
    w = ds.catalog["frame_width_mm"].to_numpy()
    past, truth = data.split(ds, VAL_CUTOFF)
    req = sorted(truth)
    first = set(truth) - set(past["shopper_id"].unique())
    report = {"run_at_utc": datetime.now(timezone.utc).isoformat(), "protocol": {
        "train_cutoff": str(TRAIN_CUTOFF.date()), "val_cutoff": str(VAL_CUTOFF.date()),
        "horizon_days": data.HORIZON_DAYS, "requests": "all buyers in the validation window",
        "fit": "frames outside the shopper's fit window are misses", "test_labels": "never used (hidden)"},
        "models": {}}
    for name, fn in [("popular", models.rec_popular), ("history", models.rec_history)]:
        t = time.time()
        r = fn(ds, past, VAL_CUTOFF, req)
        bad = metrics.check_lists(r, ds.n_items)
        report["models"][name] = dict(metrics.score(r, truth, w, lo, hi, first), seconds=round(time.time() - t, 1),
                                      list_errors=len(bad))
        print(name, json.dumps(report["models"][name]), flush=True)
    t = time.time()
    _, _, _, _, ft = _window(ds, TRAIN_CUTOFF)
    _, tv, ctx_v, reqv, fv = _window(ds, VAL_CUTOFF)
    model, cols = ranker.train(ft, seed=a.seed)
    t_rank = time.time()
    r = ranker.rank(model, cols, fv, ctx_v, reqv)
    bad = metrics.check_lists(r, ds.n_items)
    pool = fv.groupby("shopper_id")["label"].max().reindex(reqv).fillna(0).mean()
    report["models"]["ranker"] = dict(metrics.score(r, tv, w, lo, hi, first), seconds=round(time.time() - t, 1),
                                      rank_seconds=round(time.time() - t_rank, 1), list_errors=len(bad),
                                      candidate_recall=round(float(pool), 4), n_features=len(cols))
    print("ranker", json.dumps(report["models"]["ranker"]), flush=True)
    imp = sorted(zip(model.booster_.feature_importance("gain"), cols), reverse=True)
    report["ranker_top_features"] = [[c, round(float(g), 1)] for g, c in imp[:15]]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out / f"track2_validation_{stamp}.json"
    path.write_text(json.dumps(report, indent=2))
    print("report:", path)
    return 1 if any(m["list_errors"] for m in report["models"].values()) else 0


def cmd_submit(a) -> int:
    t0 = time.time()
    ds = data.load(a.data_dir)
    test_ids = ds.test_shoppers["shopper_id"].astype(str).tolist()
    unknown = [s for s in test_ids if s not in ds.shoppers.index]
    if unknown:
        print(f"ERROR: {len(unknown)} test shoppers missing from shoppers table", file=sys.stderr)
        return 2
    cutoff = data.TEST_CUTOFF
    used = a.model
    als_active = False
    try:
        if a.model != "ranker":
            raise RuntimeError(f"model {a.model} requested")
        _, _, _, _, ft = _window(ds, VAL_CUTOFF)          # train on the latest fully labelled window
        model, cols = ranker.train(ft, seed=a.seed)
        past = ds.events[ds.events["ts"] < cutoff]
        ctx = ranker.build_context(ds, past, cutoff)
        als_active = ctx.als_V is not None      # False if `implicit` is missing: candidates (and output) differ
        t_rank = time.time()
        cand = ranker.candidates(ctx, test_ids)
        feats = ranker.build_features(ctx, cand)
        recs = ranker.rank(model, cols, feats, ctx, test_ids)
        serve_s = time.time() - t_rank
    except Exception as exc:  # keep a working fallback: the history baseline
        if a.model == "ranker":
            print(f"WARNING: ranker failed ({type(exc).__name__}: {exc}); falling back to history", file=sys.stderr)
        used = "popular" if a.model == "popular" else "history"
        past = ds.events[ds.events["ts"] < cutoff]
        t_rank = time.time()
        fn = models.rec_popular if used == "popular" else models.rec_history
        recs = fn(ds, past, cutoff, test_ids)
        serve_s = time.time() - t_rank
    # independent checks on the file we are about to write
    bad = metrics.check_lists(recs, ds.n_items)
    w = ds.catalog["frame_width_mm"].to_numpy()
    sh = ds.shoppers
    unfit = sum(1 for s, it in recs.items() for i in it
                if not (sh.at[s, "fit_frame_width_min_mm"] <= w[i] <= sh.at[s, "fit_frame_width_max_mm"]))
    late = set((ds.catalog.index[ds.catalog["launch_date"] > cutoff]).tolist())
    n_late = sum(1 for it in recs.values() for i in it if i in late)
    pid = ds.catalog["product_id"].to_numpy()
    sub = pd.DataFrame({"shopper_id": test_ids,
                        "product_ids": [";".join(pid[i] for i in recs.get(s, [])) for s in test_ids]})
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sub.to_csv(out, index=False)
    lens = sub["product_ids"].str.count(";").add(1).where(sub["product_ids"] != "", 0)
    summary = {"model": used, "rows": len(sub), "full_lists": int((lens == 10).sum()), "short_lists": int((lens < 10).sum()),
               "als_candidate_source": als_active, "list_errors": len(bad), "unfit_items": unfit, "not_yet_launched_items": n_late,
               "serve_seconds": round(serve_s, 1), "ms_per_10_picks": round(1000 * serve_s / len(sub), 2),
               "total_seconds": round(time.time() - t0, 1), "provider_cost_usd": 0.0,
               "note": "no LLM call in this path; compute cost not measured"}
    # Track 2 caps (time per 10 picks, cost per 1k shoppers) are "measured on the day" per the brief: no
    # official values here, so every cap is UNVERIFIED. ms_per_10_picks is a batch mean, not a per-session p95.
    summary["cap_checks"] = check_caps(OfficialLimits(), {"latency_p95_ms": None, "cost_per_1k_sessions": None})
    out.with_suffix(".summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary))
    return 1 if (bad or unfit or n_late) else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m framewise.track2")
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--data-dir", required=True)
    v.add_argument("--out-dir", default="artifacts/track2")
    v.add_argument("--seed", type=int, default=7)
    s = sub.add_parser("submit")
    s.add_argument("--data-dir", required=True)
    s.add_argument("--out", default="artifacts/track2/submission.csv")
    s.add_argument("--model", choices=["ranker", "history", "popular"], default="ranker")
    s.add_argument("--seed", type=int, default=7)
    a = p.parse_args(argv)
    try:
        return cmd_validate(a) if a.cmd == "validate" else cmd_submit(a)
    except data.DataSchemaError as exc:
        print(f"DATA ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
