"""Profile the app's Engine A rankers (src/framewise/rank/*): fit time, cold and warm per-query rank latency.

  python scripts/profile_rank.py --data-dir data/synthetic --config config/fixture.yaml --n 500
  python scripts/profile_rank.py --data-dir data/track2 --config config/track2_app.yaml --n 500

Cold = first query of a (band, rx) key in a fresh fitted model (conditional popularity builds and caches the
score vector); warm = later queries. Lists are compared across two independent fits (determinism).
"""
from __future__ import annotations

import argparse
import os
import platform
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402

from framewise.config import load_config  # noqa: E402
from framewise.data.adapter import load_dataset  # noqa: E402
from framewise.rank.personalized import PersonalizedRanker  # noqa: E402
from framewise.rank.popularity import ConditionalPopularity, GlobalPopularity  # noqa: E402


def pct(x, q):
    return round(float(np.percentile(x, q)), 3)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data/synthetic")
    ap.add_argument("--config", default="config/fixture.yaml")
    ap.add_argument("--n", type=int, default=500)
    a = ap.parse_args()
    print(f"machine: {platform.platform()} | {platform.processor()} | cpus={os.cpu_count()} | python {platform.python_version()}")
    cfg = load_config(a.config)
    t = time.perf_counter()
    ds = load_dataset(a.data_dir, cfg)
    print(f"load {time.perf_counter() - t:.2f} s | {cfg.dataset_mode} sha {ds.manifest['dataset_sha256']} | "
          f"frames {len(ds.catalog)} purchases {len(ds.purchases)}")
    hist = ds.history_before("validation")
    q = ds.split_purchases("validation").drop_duplicates("shopper_id").head(a.n)
    queries = [(s, ds.shopper_band(s), ds.shopper_rx_group(s)) for s in q["shopper_id"]]
    queries = [x for x in queries if x[1]]
    print(f"queries {len(queries)} (validation shoppers with a band), history = train split ({len(hist)} rows)")
    for cls in (GlobalPopularity, ConditionalPopularity, PersonalizedRanker):
        t = time.perf_counter()
        m = cls(ds.catalog, cfg).fit(hist, ds.shoppers)
        fit_s = time.perf_counter() - t
        cold, warm, seen, lists = [], [], set(), []
        for sid, band, rx in queries:
            t = time.perf_counter()
            r = m.rank(band, rx, None)
            dt = 1000 * (time.perf_counter() - t)
            (warm if (band, rx) in seen else cold).append(dt)
            seen.add((band, rx))
            lists.append(r.frame_ids)
        m2 = cls(ds.catalog, cfg).fit(hist, ds.shoppers)
        same = all(m2.rank(b, rx, None).frame_ids == l for (_, b, rx), l in zip(queries, lists))
        print(f"{cls.name:<24s} fit {fit_s:7.2f} s | cold n={len(cold)} p50 {pct(cold, 50)} p95 {pct(cold, 95)} ms | "
              f"warm n={len(warm)} p50 {pct(warm, 50) if warm else '-'} p95 {pct(warm, 95) if warm else '-'} ms | "
              f"deterministic across refits: {same}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
