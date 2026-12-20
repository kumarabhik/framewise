"""M2: ALS / content-retrieval ablation against the champion (validation split only; test split never read).

Candidates, all scored over the SAME exact-band eligible set and checked by the independent verifier:
  (a) global_popularity  champion (cfg.scoring.champion), fitted on the train split
  (b) als                implicit ALS on train-split purchases (counts); cold shoppers -> popularity
  (c) content_knn        cosine between the shopper's past-purchase feature profile (learning/features.py)
                         and each frame; cold shoppers -> popularity
  (d) blend              0.5 * pop percentile + 0.25 * ALS percentile + 0.25 * content percentile (warm only)
Ties always break by popularity, then frame id. Each challenger vs the champion: paired shopper-clustered bootstrap
and the design §5.4 gate (learning/replay.gate). Cold = no train-split purchase; warm = at least one.
If `implicit` is not installed, ALS and the blend are reported as SKIPPED with the reason (never silently replaced).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd

from framewise.config import Config
from framewise.data.adapter import Dataset
from framewise.evals.stats import clustered_bootstrap
from framewise.learning import replay as R
from framewise.learning.features import FrameEncoder
from framewise.rank.popularity import GlobalPopularity
from framewise.verify.rank import CatalogSnapshot, verify_top10

ALS_PARAMS = {"factors": 32, "iterations": 15, "regularization": 0.05}
BLEND = {"pop": 0.5, "als": 0.25, "content": 0.25}


def _pct(s: np.ndarray) -> np.ndarray:
    """Percentile rank in [0,1] within the candidate set (ties share the mean rank)."""
    if len(s) <= 1:
        return np.ones(len(s))
    return (pd.Series(s).rank(method="average").to_numpy() - 1) / (len(s) - 1)


def fit_als(hist: pd.DataFrame, item_idx: dict[str, int], n_items: int, seed: int):
    """Returns (user_index, U, V) or raises ImportError when `implicit` is missing."""
    from implicit.als import AlternatingLeastSquares  # optional dependency
    import scipy.sparse as sp
    h = hist[hist["frame_id"].isin(item_idx)]
    users = sorted(h["shopper_id"].astype(str).unique())
    uidx = {s: i for i, s in enumerate(users)}
    g = h.groupby(["shopper_id", "frame_id"]).size().reset_index(name="n")
    M = sp.csr_matrix((g["n"].to_numpy(float), (g["shopper_id"].astype(str).map(uidx).to_numpy(),
                                                g["frame_id"].map(item_idx).to_numpy())), shape=(len(users), n_items))
    from threadpoolctl import threadpool_limits
    als = AlternatingLeastSquares(**ALS_PARAMS, random_state=seed, num_threads=1)   # deterministic
    with threadpool_limits(1, "blas"):
        als.fit(M, show_progress=False)
    U, V = als.user_factors, als.item_factors
    U = U.to_numpy() if hasattr(U, "to_numpy") else np.asarray(U)
    V = V.to_numpy() if hasattr(V, "to_numpy") else np.asarray(V)
    return uidx, U, V


def repeat_coverage(hist: pd.DataFrame, q: pd.DataFrame, catalog: pd.DataFrame) -> dict[str, Any]:
    owned = hist.groupby("shopper_id")["frame_id"].apply(set).to_dict()
    attrs = catalog.set_index("frame_id")[["shape", "colour", "material", "frame_type"]].to_dict("index")
    warm = q["shopper_id"].isin(owned)
    exact = [f in owned.get(s, ()) for s, f in zip(q["shopper_id"], q["frame_id"])]
    shape_rep = []
    for s, f in zip(q["shopper_id"], q["frame_id"]):
        prev = owned.get(s)
        if prev:
            shape_rep.append(attrs.get(f, {}).get("shape") in {attrs.get(p, {}).get("shape") for p in prev})
    per_user = hist.groupby("shopper_id").size()
    return {"validation_purchases": int(len(q)), "warm_share": round(float(warm.mean()), 4),
            "exact_repeat_share": round(float(np.mean(exact)), 4),
            "warm_same_shape_share": round(float(np.mean(shape_rep)), 4) if shape_rep else None,
            "train_shoppers": int(len(per_user)), "train_shoppers_with_2plus": int((per_user >= 2).sum())}


def evaluate(ds: Dataset, cfg: Config, seed: Optional[int] = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    seed = cfg.scoring.seed if seed is None else seed
    k = cfg.scoring.top_k
    unb = cfg.size_policy.shopper_band_source == "declared_live"
    hist, q = ds.history_before("validation"), ds.split_purchases("validation")
    assert set(hist["split"]) <= {"train"} and set(q["split"]) == {"validation"}
    pop = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    ids = pop.ids
    enc = FrameEncoder.fit(ds.catalog)
    Xn = enc.X / np.maximum(np.linalg.norm(enc.X, axis=1, keepdims=True), 1e-12)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    timings: dict[str, float] = {}

    als, als_reason = None, None
    t1 = time.perf_counter()
    try:
        als = fit_als(hist, pop.idx, pop.M, seed)
    except ImportError as exc:
        als_reason = f"SKIPPED: implicit not installed ({exc.__class__.__name__}); install the `track2` extra"
    timings["als_fit_s"] = round(time.perf_counter() - t1, 2)
    owned = {s: g["frame_id"].map(pop.idx).dropna().astype(int).to_numpy()
             for s, g in hist.groupby("shopper_id")}

    names = ["global_popularity", "content_knn"] + (["als", "blend"] if als else [])
    hits = {n: np.zeros(len(q), dtype=int) for n in names}
    viol = {n: 0 for n in names}
    lat = {n: [] for n in names}
    mask_cache: dict[Any, np.ndarray] = {}
    verified: dict[tuple, bool] = {}
    sids = q["shopper_id"].astype(str).to_numpy()
    warm = np.array([s in owned for s in sids], dtype=bool)
    for i, (sid, fid) in enumerate(zip(sids, q["frame_id"].to_numpy())):
        band = ds.shopper_band(sid)
        if band is None and not unb:
            continue
        if band not in mask_cache:
            mask_cache[band] = np.flatnonzero(pop.eligible_mask(band, None, allow_unbanded=unb))
        cand = mask_cache[band]
        if len(cand) == 0:
            continue
        p = pop.p0[cand]
        tie = (-p, pop.id_rank[cand])
        comp: dict[str, np.ndarray] = {}
        s0 = time.perf_counter()
        prof = enc.X[owned[sid]].mean(axis=0) if sid in owned else None
        if prof is not None and np.linalg.norm(prof) > 0:
            comp["content"] = Xn[cand] @ (prof / np.linalg.norm(prof))
        lat_content = time.perf_counter() - s0
        if als:
            s1 = time.perf_counter()
            uidx, U, V = als
            if sid in uidx:
                comp["als"] = V[cand] @ U[uidx[sid]]
            lat_als = time.perf_counter() - s1
        for n in names:
            s2 = time.perf_counter()
            if n == "global_popularity":
                order = np.lexsort((tie[1], tie[0]))
            elif n == "content_knn":
                order = np.lexsort((tie[1], tie[0], -comp["content"])) if "content" in comp else np.lexsort((tie[1], tie[0]))
            elif n == "als":
                order = np.lexsort((tie[1], tie[0], -comp["als"])) if "als" in comp else np.lexsort((tie[1], tie[0]))
            else:
                if "als" in comp or "content" in comp:
                    sc = BLEND["pop"] * _pct(p)
                    for c in ("als", "content"):
                        sc = sc + BLEND[c] * (_pct(comp[c]) if c in comp else _pct(p))
                    order = np.lexsort((tie[1], tie[0], -sc))
                else:
                    order = np.lexsort((tie[1], tie[0]))
            top = [str(x) for x in ids[cand[order[:k]]]]
            extra = lat_content if n == "content_knn" else (lat_als if n == "als" else (lat_content + lat_als if n == "blend" else 0.0))
            lat[n].append((time.perf_counter() - s2 + extra) * 1000)
            key = (band, tuple(top))
            if key not in verified:
                verified[key] = verify_top10(top, band, None, snap, k, allow_unbanded=unb).passed
            viol[n] += int(not verified[key])
            hits[n][i] = int(fid in top)

    champ = "global_popularity"
    a = hits[champ]
    models: dict[str, Any] = {}
    for n in names:
        h = hits[n]
        models[n] = {"hit_at_10": round(float(h.mean()), 4), "hits": int(h.sum()), "n": int(len(h)),
                     "cold": round(float(h[~warm].mean()), 4) if (~warm).any() else None,
                     "warm": round(float(h[warm].mean()), 4) if warm.any() else None,
                     "violations": viol[n],
                     "latency_ms_p95": round(float(np.percentile(lat[n], 95)), 3) if lat[n] else None}
        if n != champ:
            boot = clustered_bootstrap(a, h, sids, reps=1000, seed=seed)
            cold = float(h[~warm].mean() - a[~warm].mean()) if (~warm).any() else None
            g = R.gate(boot, viol[n], cold)
            models[n].update({"delta": round(boot["delta"], 4), "ci95": [round(x, 4) for x in boot["ci95"]],
                              "warm_delta": round(float(h[warm].mean() - a[warm].mean()), 4) if warm.any() else None,
                              "cold_delta": None if cold is None else round(cold, 4),
                              "gate": g, "gate_passed": all(g.values())})
    if als_reason:
        models["als"] = models["blend"] = {"status": als_reason}
    return {"label": "REAL HISTORICAL PURCHASES, validation split only (test split not read)",
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dataset": {"mode": cfg.dataset_mode, "sha256": ds.manifest["dataset_sha256"],
                        "train_purchases": int(len(hist)), "validation_purchases": int(len(q))},
            "config_hash": cfg.config_hash, "seed": seed, "champion": champ, "als_params": ALS_PARAMS,
            "blend": BLEND, "features": enc.names, "coverage": repeat_coverage(hist, q, ds.catalog),
            "cold_n": int((~warm).sum()), "warm_n": int(warm.sum()), "models": models,
            "passing": [n for n, m in models.items() if m.get("gate_passed")], "timings": timings,
            "runtime_s": round(time.perf_counter() - t0, 2)}


def to_markdown(res: dict[str, Any]) -> str:
    c = res["coverage"]
    L = [f"# ALS / content ablation ({res['label']})", "",
         f"- dataset {res['dataset']['mode']} sha {res['dataset']['sha256'][:16]}; train {res['dataset']['train_purchases']}, "
         f"validation {res['dataset']['validation_purchases']}; seed {res['seed']}; runtime {res['runtime_s']} s "
         f"(ALS fit {res['timings'].get('als_fit_s')} s)",
         f"- coverage: warm share {c['warm_share']}, exact repeat {c['exact_repeat_share']}, warm same-shape "
         f"{c['warm_same_shape_share']}, train shoppers {c['train_shoppers']} ({c['train_shoppers_with_2plus']} with 2+)",
         f"- cold n {res['cold_n']}, warm n {res['warm_n']}", "",
         "| model | Hit@10 | cold | warm | Δ vs champion [95% CI] | warm Δ | cold Δ | viol | p95 ms | gate |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for n, m in res["models"].items():
        if "status" in m:
            L.append(f"| {n} | {m['status']} | | | | | | | | |")
            continue
        d = f"{m['delta']:+.4f} {m['ci95']}" if "delta" in m else "champion"
        g = ("PASS" if m["gate_passed"] else "FAIL: " + ", ".join(k for k, v in m["gate"].items() if not v)) if "gate" in m else "-"
        L.append(f"| {n} | {m['hit_at_10']} | {m['cold']} | {m['warm']} | {d} | {m.get('warm_delta', '-')} | "
                 f"{m.get('cold_delta', '-')} | {m['violations']} | {m['latency_ms_p95']} | {g} |")
    return "\n".join(L) + "\n"
