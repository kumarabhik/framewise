"""Two-stage Track 2 recommender: candidate generation from several scorers, then a LightGBM
lambdarank re-ranker over shopper-taste, face-attribute lift, budget, stock and momentum features.

Past-only: every feature is computed from `past` (events strictly before `cutoff`) and static
shopper/catalog attributes. Labels (orders in the following window) are used only for training
targets and evaluation. All candidates are fit-checked and launch-eligible before ranking.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import scipy.sparse as sp

from framewise.track2 import models
from framewise.track2.data import Dataset

TASTE_ATTRS = ["frame_shape", "rim_type", "frame_color", "frame_material", "price_tier", "brand_name",
               "product_gender", "classification"]
# (shopper attribute group) -> item attribute: purchase lift tables (learned from past orders)
LIFT_PAIRS = [(("gender", "face_shape"), "frame_shape"), (("gender", "age_band"), "frame_shape"),
              (("age_band",), "rim_type"), (("age_band",), "price_tier"), (("zone",), "frame_color"),
              (("skin_tone",), "frame_color"), (("vision_band",), "rim_type"), (("gender",), "product_gender"),
              (("gender", "age_band"), "brand_name"), (("face_proportion",), "frame_shape"),
              (("vision_band",), "lens_width_bin"), (("gender", "zone"), "classification")]
FEATURES = None  # filled by build_features


@dataclass
class Context:
    """Everything derived from `past` for one cutoff (shared by candidates and features)."""
    ds: Dataset
    past: pd.DataFrame
    cutoff: pd.Timestamp
    fin: models.Finalizer
    hist: dict
    owned: dict
    g60: np.ndarray
    seg: dict
    segs: list
    C: sp.csr_matrix
    als_u: dict = field(default_factory=dict)
    als_V: np.ndarray | None = None
    item_codes: dict = field(default_factory=dict)


def _item_table(ds: Dataset) -> pd.DataFrame:
    c = ds.catalog.copy()
    c["price_tier"] = pd.qcut(c["price"].rank(method="first"), 5, labels=False).astype(int).astype(str)
    c["lens_width_bin"] = pd.cut(c["lens_width_mm"], [0, 48, 51, 54, 57, 200], labels=False).astype(str)
    return c


def build_context(ds: Dataset, past: pd.DataFrame, cutoff, als_factors: int = 64, verbose=True) -> Context:
    t = time.time()
    fin = models.Finalizer(ds, cutoff)
    hist = models.history_scores(past, cutoff)
    owned = models.bought(past)
    g60 = models.popularity(past, ds.n_items, cutoff, 60)
    seg = models.segment_popularity(ds, past, cutoff)
    levels = [(["size_band", "gender", "face_shape"], 1.0), (["size_band", "gender", "age_band"], 1.0),
              (["size_band", "gender", "zone"], 0.5), (["gender", "face_shape", "face_proportion"], 0.5)]
    segs = [(models.segment_popularity(ds, past, cutoff, 90, keys=k), k, w) for k, w in levels]
    C = models.covisit_matrix(past, ds.n_items)
    ctx = Context(ds, past, cutoff, fin, hist, owned, g60, seg, segs, C)
    try:
        from implicit.als import AlternatingLeastSquares
        users = sorted(past["shopper_id"].unique())
        uidx = {s: i for i, s in enumerate(users)}
        M = models.interaction_matrix(ds, past, cutoff, uidx)
        als = AlternatingLeastSquares(factors=als_factors, iterations=15, regularization=0.05, random_state=7)
        als.fit(M, show_progress=False)
        U, V = als.user_factors, als.item_factors
        U = U.to_numpy() if hasattr(U, "to_numpy") else np.asarray(U)
        V = V.to_numpy() if hasattr(V, "to_numpy") else np.asarray(V)
        ctx.als_u = {s: U[i] for s, i in uidx.items()}
        ctx.als_V = V
    except ImportError:  # optional dependency: ranker still runs without the ALS source
        if verbose:
            print("[track2.ranker] implicit not installed: ALS source disabled")
    if verbose:
        print(f"[track2.ranker] context for {cutoff.date()} in {time.time() - t:.1f}s")
    return ctx


def _topk(scores: np.ndarray, m: np.ndarray, k: int) -> np.ndarray:
    s = np.where(m, scores, -np.inf)
    idx = np.argpartition(-s, min(k, len(s) - 1))[:k]
    idx = idx[np.isfinite(s[idx]) & (s[idx] > 0)]
    return idx


def candidates(ctx: Context, shoppers, k_each: int = 40) -> pd.DataFrame:
    """Union of per-source top-k (fit-checked, eligible, not already bought) with each source's score."""
    ds = ctx.ds
    rows = ds.shoppers.loc[list(shoppers)]
    g = ctx.g60 / (ctx.g60.max() or 1.0)
    recent = models.popularity(ctx.past, ds.n_items, ctx.cutoff, 14)
    recent = recent / (recent.max() or 1.0)
    out = []
    for sid, row in zip(rows.index, rows.to_dict("records")):
        m = ctx.fin.mask(sid).copy()
        for i in ctx.owned.get(sid, ()):
            m[i] = False
        h = np.zeros(ds.n_items)
        for i, v in ctx.hist.get(sid, {}).items():
            h[i] = v
        hn = h / h.max() if h.any() else h
        if h.any():  # only the rows of items this shopper touched: same result as C.T @ hn, far cheaper
            nz = np.flatnonzero(hn)
            cv = np.asarray(ctx.C[nz].T @ hn[nz]).ravel()
        else:
            cv = np.zeros(ds.n_items)
        if sid in ctx.als_u and ctx.als_V is not None:
            a = ctx.als_V @ ctx.als_u[sid]
        else:
            a = np.zeros(ds.n_items)
        sg = ctx.seg.get(models.seg_key(row), np.zeros(ds.n_items))
        sg = sg / (sg.sum() or 1.0)
        sb = np.zeros(ds.n_items)
        for segd, keys, w in ctx.segs:
            v = segd.get(models.seg_key(row, keys))
            if v is not None and v.sum() > 0:
                sb += w * v / v.sum()
        srcs = {"s_hist": hn, "s_covis": cv, "s_als": a, "s_seg": sg, "s_segblend": sb, "s_recent": recent,
                "s_pop60": g}
        pool = set()
        for name, sc in srcs.items():
            if name == "s_als":
                if not a.any():
                    continue
                sc = sc - sc.min() + 1e-9
            pool.update(_topk(sc, m, k_each).tolist())
        if not pool:
            continue
        items = np.fromiter(pool, dtype=np.int64)
        df = pd.DataFrame({"shopper_id": sid, "item": items})
        for name, sc in srcs.items():
            df[name] = sc[items]
        out.append(df)
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["shopper_id", "item"])


def _codes(series: pd.Series) -> tuple[np.ndarray, dict]:
    cat = pd.Categorical(series.astype(str))
    return cat.codes.astype(np.int64), {v: i for i, v in enumerate(cat.categories)}


def build_features(ctx: Context, cand: pd.DataFrame) -> pd.DataFrame:
    """Shopper-taste affinity, face-attribute lifts, budget, stock and momentum for each candidate row."""
    ds, past, cutoff = ctx.ds, ctx.past, ctx.cutoff
    items = _item_table(ds)
    sids = cand["shopper_id"].unique()
    s_index = {s: i for i, s in enumerate(sids)}
    r = cand["shopper_id"].map(s_index).to_numpy()
    it = cand["item"].to_numpy()
    f = cand.copy()

    # ---- taste: weighted share of the shopper's own interactions on each item attribute value
    p = past[past["shopper_id"].isin(set(sids)) & past["event_type"].isin(["view", "try_on", "add_to_cart", "order"])]
    wmap = {"view": 1.0, "try_on": 3.0, "add_to_cart": 5.0, "order": 8.0}
    pw = p["event_type"].map(wmap).to_numpy()
    pr = p["shopper_id"].map(s_index).to_numpy()
    f["n_events"] = np.bincount(pr, minlength=len(sids))[r]
    tot = np.bincount(pr, weights=pw, minlength=len(sids))
    tot[tot == 0] = 1.0
    for attr in TASTE_ATTRS:
        codes, _ = _codes(items[attr])
        M = sp.csr_matrix((pw, (pr, codes[p["item"].to_numpy()])), shape=(len(sids), codes.max() + 1))
        M = sp.diags(1.0 / tot) @ M
        f[f"aff_{attr}"] = np.asarray(M[r, codes[it]]).ravel()

    # ---- budget: item price vs the shopper's weighted median interacted price
    pp = items["price"].to_numpy()[p["item"].to_numpy()]
    med = pd.Series(pp).groupby(pr).median()
    shopper_med = np.full(len(sids), np.nan)
    shopper_med[med.index.to_numpy()] = med.to_numpy()
    f["price"] = items["price"].to_numpy()[it]
    f["price_ratio"] = f["price"].to_numpy() / shopper_med[r]

    # ---- face-attribute lift tables from past orders (first-time shoppers rely on these)
    o = past[past["event_type"] == "order"]
    osh = ds.shoppers.loc[o["shopper_id"]]
    srows = ds.shoppers.loc[sids]
    for keys, iattr in LIFT_PAIRS:
        a_key = models.join_keys(osh, keys)
        b = items[iattr].astype(str).to_numpy()[o["item"].to_numpy()]
        tab = pd.crosstab(a_key, b).astype(float) + 1.0
        lift = (tab.div(tab.sum(axis=1), axis=0)).div(tab.sum(axis=0) / tab.values.sum(), axis=1)
        s_key = models.join_keys(srows, keys)[r]
        i_val = items[iattr].astype(str).to_numpy()[it]
        stacked = lift.stack()
        lk = pd.MultiIndex.from_arrays([s_key, i_val])
        f["lift_" + "_".join(keys) + "__" + iattr] = stacked.reindex(lk).fillna(1.0).to_numpy()

    # ---- item momentum and age
    o14 = models.popularity(past, ds.n_items, cutoff, 14)
    o60 = models.popularity(past, ds.n_items, cutoff, 60)
    t14 = models.popularity(past, ds.n_items, cutoff, 14, event="try_on")
    v7 = models.popularity(past, ds.n_items, cutoff, 7, event="view")
    v28 = models.popularity(past, ds.n_items, cutoff, 28, event="view")
    f["orders14"] = o14[it]
    f["orders60"] = o60[it]
    f["tryon14"] = t14[it]
    f["momentum"] = (o14[it] + 1.0) / (o60[it] / (60 / 14) + 1.0)
    f["view_momentum"] = (v7[it] + 1.0) / (v28[it] / 4 + 1.0)
    f["days_since_launch"] = (cutoff - items["launch_date"]).dt.days.to_numpy()[it]
    ret = past[past["event_type"] == "return"]
    f["return_rate"] = (np.bincount(ret["item"].to_numpy(), minlength=ds.n_items)[it] + 0.1) / (o60[it] * 6 + 1.0)

    # ---- fit position: where the frame sits in the shopper's window (centre = 0)
    lo = srows["fit_frame_width_min_mm"].to_numpy()[r]
    hi = srows["fit_frame_width_max_mm"].to_numpy()[r]
    wdt = items["frame_width_mm"].to_numpy()[it]
    f["fit_offset"] = (wdt - (lo + hi) / 2) / ((hi - lo) / 2 + 1e-6)

    # ---- home-store stock (snapshot is at the public cutoff; see DECISIONS for the validation caveat)
    st = ds.stock[ds.stock["qty_on_hand"] > 0]
    home = srows["home_store"].astype(str).to_numpy()[r]
    pid = ds.catalog["product_id"].to_numpy()[it]
    key = pd.MultiIndex.from_arrays([home, pid])
    stock_idx = pd.MultiIndex.from_arrays([st["store_code"].astype(str), st["product_id"]])
    f["in_home_stock"] = key.isin(stock_idx).astype(np.int8)

    # ---- shopper-level context
    f["is_first_time"] = (f["n_events"] == 0).astype(np.int8)
    f["vision_high"] = srows["vision_band"].astype(str).str.startswith("High").to_numpy()[r].astype(np.int8)
    f["rimless"] = (items["rim_type"].astype(str).to_numpy()[it] == "Rimless").astype(np.int8)
    f["is_sun"] = (items["classification"].astype(str).to_numpy()[it] != "eyeframe").astype(np.int8)
    return f


def feature_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if c not in ("shopper_id", "item", "label")]


def label(cand: pd.DataFrame, truth: dict) -> pd.DataFrame:
    y = np.fromiter((it in truth.get(s, ()) for s, it in zip(cand["shopper_id"], cand["item"])), dtype=np.int8,
                    count=len(cand))
    return cand.assign(label=y)


def train(train_df: pd.DataFrame, seed: int = 7, n_estimators: int = 400, **params):
    import lightgbm as lgb
    d = train_df[train_df.groupby("shopper_id")["label"].transform("max") > 0].sort_values("shopper_id")
    groups = d.groupby("shopper_id", sort=False).size().to_numpy()
    cols = feature_columns(d)
    model = lgb.LGBMRanker(objective="lambdarank", n_estimators=n_estimators, learning_rate=0.05, num_leaves=63,
                           min_child_samples=50, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
                           random_state=seed, verbose=-1, **params)
    model.fit(d[cols], d["label"], group=groups)
    return model, cols


def rank(model, cols, feats: pd.DataFrame, ctx: Context, shoppers, k: int = 10) -> dict[str, list[int]]:
    """Top-k per shopper from model scores; short lists filled from segment popularity (fit-checked)."""
    s = model.predict(feats[cols])
    df = feats[["shopper_id", "item"]].assign(score=s).sort_values(["shopper_id", "score"], ascending=[True, False])
    top = df.groupby("shopper_id", sort=False)["item"].apply(lambda x: x.head(k).tolist()).to_dict()
    ds = ctx.ds
    g = ctx.g60 / (ctx.g60.max() or 1.0)
    rows = ds.shoppers.loc[list(shoppers)]
    out = {}
    for sid, row in zip(rows.index, rows.to_dict("records")):
        got = [int(i) for i in top.get(sid, [])]
        if len(got) < k:
            fb = ctx.seg.get(models.seg_key(row), np.zeros(ds.n_items)) + 1e-3 * g
            for i in ctx.owned.get(sid, ()):
                fb[i] = -1.0
            sc = np.zeros(ds.n_items)
            sc[got] = np.arange(len(got), 0, -1) + 1.0
            got = ctx.fin.top(sc, sid, fallback=fb)
        out[sid] = got[:k]
    return out
