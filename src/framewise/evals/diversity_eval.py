"""Accuracy / diversity ablation for the optional "More variety" (MMR) view.

python -m framewise.evals.diversity_eval --data-dir data/synthetic --config config/fixture.yaml

Validation split only (history = earlier splits; the test split is never read). Band filter as in the official
evaluation, no session restrictions. For each lambda: Hit@10 (cold/warm), paired shopper-clustered bootstrap delta
vs lambda=1 (which must reproduce the official popularity list exactly), mean intra-list similarity (ILS, lower =
more varied), distinct shapes/colours per list, catalogue coverage, verifier violations. Lists are computed once
per distinct (band, rx group) query because the champion is not personalised.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.evals.stats import clustered_bootstrap
from framewise.rank.diversity import DEFAULT_POOL, diverse_rank, intra_list_similarity
from framewise.rank.popularity import GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10

LAMBDAS = (1.0, 0.9, 0.8, 0.6, 0.4)
ATTRS = ("shape", "colour", "material", "frame_type")


def run(ds, cfg, lambdas=LAMBDAS, pool: int = DEFAULT_POOL, reps: int = 1000) -> dict[str, Any]:
    t0 = time.perf_counter()
    split = "validation"
    hist, q = ds.history_before(split), ds.split_purchases(split)
    gp = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    unb = cfg.size_policy.shopper_band_source == "declared_live"
    k = cfg.scoring.top_k
    warm_set = set(hist["shopper_id"])
    rows = list(q.itertuples(index=False))
    sids = np.array([r.shopper_id for r in rows])
    warm = np.array([r.shopper_id in warm_set for r in rows])
    official: dict[tuple, list[str]] = {}
    out: dict[str, Any] = {"lambdas": {}}
    hits: dict[float, np.ndarray] = {}
    for lam in lambdas:
        cache: dict[tuple, list[str]] = {}
        h, ils, nshape, ncol, viol, seen = [], [], [], [], 0, set()
        for r in rows:
            band = ds.shopper_band(r.shopper_id)
            rxg = "any"  # global popularity ignores rx
            key = (band,)
            if key not in cache:
                res = diverse_rank(gp, band, rxg, None, k, lam, pool, allow_unbanded=unb)
                cache[key] = res.frame_ids
                if band is not None or unb:
                    if not verify_top10(res.frame_ids, band, None, snap, k, allow_unbanded=unb).passed:
                        viol += 1
                if lam == 1.0:
                    official[key] = gp.rank(band, rxg, None, allow_unbanded=unb, top_k=k).frame_ids
                fr = [{a: getattr(snap.get(f), a) for a in ATTRS} for f in res.frame_ids]
                cache[key + ("_m",)] = (intra_list_similarity(fr), len({x["shape"] for x in fr if x["shape"]}),
                                        len({x["colour"] for x in fr if x["colour"]}))
            ids = cache[key]
            seen.update(ids)
            h.append(int(r.frame_id in ids))
            m = cache[key + ("_m",)]
            if m[0] is not None:
                ils.append(m[0]); nshape.append(m[1]); ncol.append(m[2])
        ha = np.array(h)
        hits[lam] = ha
        out["lambdas"][str(lam)] = {
            "hit_at_10": round(float(ha.mean()), 4), "cold": round(float(ha[~warm].mean()), 4) if (~warm).any() else None,
            "warm": round(float(ha[warm].mean()), 4) if warm.any() else None,
            "ils_mean": round(float(np.mean(ils)), 4) if ils else None,
            "distinct_shapes": round(float(np.mean(nshape)), 2) if nshape else None,
            "distinct_colours": round(float(np.mean(ncol)), 2) if ncol else None,
            "catalogue_coverage": len(seen), "distinct_queries": len([x for x in cache if len(x) == 1]),
            "verifier_violations": viol}
    if 1.0 in hits:
        ref = hits[1.0]
        for lam in lambdas:
            if lam != 1.0:
                out["lambdas"][str(lam)]["delta_vs_lambda1"] = clustered_bootstrap(ref, hits[lam], sids, reps=reps,
                                                                                   seed=cfg.scoring.seed)
        out["lambda1_equals_official"] = all(
            diverse_rank(gp, kk[0], "any", None, k, 1.0, pool, allow_unbanded=unb).frame_ids == v
            for kk, v in official.items())
    out.update(n=len(rows), split=split, pool=pool, dataset_hash=ds.manifest["dataset_sha256"],
               config_hash=cfg.config_hash, seconds=round(time.perf_counter() - t0, 2),
               run_utc=datetime.now(timezone.utc).isoformat(),
               note="Validation only; no session restrictions; similarity = style attributes only (no images).")
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--data-dir", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--out", default="artifacts/eval")
    p.add_argument("--reps", type=int, default=1000)
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    res = run(load_dataset(a.data_dir, cfg), cfg, reps=a.reps)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    f = Path(a.out) / f"diversity_eval_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    f.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "lambdas"}, indent=2))
    for lam, d in res["lambdas"].items():
        dv = d.get("delta_vs_lambda1")
        print(f"lam={lam:>4} hit@10={d['hit_at_10']:.4f} ils={d['ils_mean']} shapes={d['distinct_shapes']} "
              f"colours={d['distinct_colours']} cover={d['catalogue_coverage']} viol={d['verifier_violations']}"
              + (f" delta={dv['delta']:+.4f} ci95={dv['ci95']}" if dv else ""))
    print(f"saved {f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
