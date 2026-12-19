"""LightGBM LambdaMART challenger (design §5.4). CPU, seeded, bounded, past-only features.

Leakage rules enforced here:
  * Training rows: purchases processed in day groups; features for a group use ONLY state built from
    strictly earlier days (rolling counts), then the group is added. Equal-day purchases never see each other.
  * Early stopping on the LAST 10% of TRAIN queries (rolling) — validation stays untouched for selection.
  * Validation/test scoring: frozen state from earlier splits only; the WHOLE eligible catalogue is scored.
  * Never used: target-side columns, purchase price, names, gender, skin tone, age, zone, trends, optics.
"""
from __future__ import annotations

import json
import math
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

from framewise.config import Config
from framewise.data.adapter import rx_group
from framewise.rank.popularity import RankResult, _Base
from framewise.schemas import Restrictions

CAND_CATS = ["shape", "colour", "material", "frame_type", "size_band", "classification", "product_gender"]
CAND_NUMS = ["price_inr", "frame_width_mm", "lens_width_mm", "bridge_mm"]
SHOP_NUMS = ["sph_od", "sph_os", "cyl_od", "cyl_os", "pd_binocular_mm"]
SHOP_CATS = ["face_shape", "face_proportion", "rx_group"]
AFF_ATTRS = ["shape", "colour", "material", "frame_type"]
FEATURES = (["log_n_global", "log_n_recent30", "log_n_rxg", "log_n_face_shape", "log_n_face_prop",
             "lift_rxg", "lift_face_shape", "lift_face_prop"]
            + [f"c_{c}" for c in CAND_CATS] + [f"c_{c}" for c in CAND_NUMS]
            + [f"s_{c}" for c in SHOP_NUMS] + [f"s_{c}" for c in SHOP_CATS]
            + ["h_n_prior"] + [f"h_aff_{a}" for a in AFF_ATTRS] + ["h_same_sku", "h_price_gap"])
CAT_FEATURES = [f"c_{c}" for c in CAND_CATS] + [f"s_{c}" for c in SHOP_CATS]
RECENT_DAYS = 30


def _codes(series: pd.Series) -> tuple[np.ndarray, dict]:
    vals = sorted({str(v) for v in series.dropna().unique()})
    m = {v: i for i, v in enumerate(vals)}
    return np.array([m.get(str(v), -1) if not (isinstance(v, float) and math.isnan(v)) else -1 for v in series]), m


class FeatureState:
    """Mutable past-only state + vectorised (M x F) feature construction for one shopper at one time."""

    def __init__(self, catalog: pd.DataFrame, shoppers: pd.DataFrame, cfg: Config):
        self.cfg = cfg
        self.ids = catalog["frame_id"].astype(str).to_numpy()
        self.idx = {f: i for i, f in enumerate(self.ids)}
        self.M = len(self.ids)
        self.cand_cat = np.stack([(_codes(catalog[c])[0] if c in catalog.columns else np.full(self.M, -1))
                                  for c in CAND_CATS], axis=1).astype(float)
        self.cand_num = np.stack([pd.to_numeric(catalog[c], errors="coerce").to_numpy(float) if c in catalog.columns
                                  else np.full(self.M, np.nan) for c in CAND_NUMS], axis=1)
        self.price = self.cand_num[:, 0]
        self.aff_codes = {a: _codes(catalog[a])[0] for a in AFF_ATTRS}
        sh = shoppers.set_index("shopper_id")
        self.sh_num = {sid: np.array([sh.at[sid, c] if c in sh.columns else np.nan for c in SHOP_NUMS], float)
                       for sid in sh.index}
        fs_codes, _ = _codes(sh["face_shape"]) if "face_shape" in sh.columns else (np.full(len(sh), -1), {})
        fp_codes, _ = _codes(sh["face_proportion"]) if "face_proportion" in sh.columns else (np.full(len(sh), -1), {})
        rxg = [rx_group(a, b, cfg) for a, b in zip(sh["sph_od"], sh["sph_os"])]
        rx_codes, _ = _codes(pd.Series(rxg))
        self.sh_cat = {sid: (int(fs_codes[i]), int(fp_codes[i]), int(rx_codes[i])) for i, sid in enumerate(sh.index)}
        self.N = 0
        self.n = np.zeros(self.M)
        self.by = {"rxg": {}, "fs": {}, "fp": {}}
        self.recent = np.zeros(self.M)
        self.recent_q: deque = deque()
        self.hist: dict[str, list[int]] = {}

    def _grp(self, kind: str, key: int) -> np.ndarray:
        g = self.by[kind].get(key)
        if g is None:
            g = self.by[kind][key] = np.zeros(self.M)
        return g

    def advance_to(self, day: pd.Timestamp) -> None:
        """Drop events older than RECENT_DAYS before `day` from the recency window."""
        lim = day - pd.Timedelta(days=RECENT_DAYS)
        while self.recent_q and self.recent_q[0][0] < lim:
            _, i = self.recent_q.popleft()
            self.recent[i] -= 1

    def add(self, sid: str, frame_id: str, day: pd.Timestamp) -> None:
        i = self.idx.get(frame_id)
        if i is None:
            return
        self.N += 1
        self.n[i] += 1
        fs, fp, rx = self.sh_cat.get(sid, (-1, -1, -1))
        self._grp("rxg", rx)[i] += 1
        if fs >= 0:
            self._grp("fs", fs)[i] += 1
        if fp >= 0:
            self._grp("fp", fp)[i] += 1
        self.recent[i] += 1
        self.recent_q.append((day, i))
        self.hist.setdefault(sid, []).append(i)

    def matrix(self, sid: str) -> np.ndarray:
        M = self.M
        fs, fp, rx = self.sh_cat.get(sid, (-1, -1, -1))
        base = (self.n + 1) / (self.N + M)

        def grp(kind, key):
            if key < 0:
                return np.full(M, np.nan), np.full(M, np.nan)
            g = self.by[kind].get(key, np.zeros(M))
            return np.log1p(g), ((g + 1) / (g.sum() + M)) / base

        l_rx, lift_rx = grp("rxg", rx)
        l_fs, lift_fs = grp("fs", fs)
        l_fp, lift_fp = grp("fp", fp)
        h = self.hist.get(sid, [])
        n_prior = len(h)
        if n_prior:
            hi = np.array(h)
            aff = [np.bincount(self.aff_codes[a][hi][self.aff_codes[a][hi] >= 0],
                               minlength=max(self.aff_codes[a].max() + 1, 1))[np.clip(self.aff_codes[a], 0, None)]
                   / n_prior * (self.aff_codes[a] >= 0) for a in AFF_ATTRS]
            same = np.bincount(hi, minlength=M).astype(float)
            pm = np.nanmean(self.price[hi]) if np.isfinite(self.price[hi]).any() else np.nan
            gap = self.price - pm
        else:
            aff = [np.full(M, np.nan) for _ in AFF_ATTRS]
            same = np.zeros(M)
            gap = np.full(M, np.nan)
        shop_num = np.tile(self.sh_num.get(sid, np.full(len(SHOP_NUMS), np.nan)), (M, 1))
        shop_cat = np.tile(np.array([fs, fp, rx], float), (M, 1))
        cols = [np.log1p(self.n), np.log1p(self.recent), l_rx, l_fs, l_fp, lift_rx, lift_fs, lift_fp]
        X = np.column_stack(cols + [self.cand_cat, self.cand_num, shop_num, shop_cat,
                                    np.full(M, n_prior, float)] + aff + [same, gap])
        return X


def _day_groups(df: pd.DataFrame):
    d = df.assign(_day=df["purchased_at"].dt.floor("D")).sort_values(["purchased_at", "purchase_id"], kind="mergesort")
    for day, g in d.groupby("_day", sort=True):
        yield day, g


def build_training(ds, cfg: Config, hist: pd.DataFrame, n_uniform: int = 20, n_pop: int = 20, seed: int = 0):
    """Rolling past-only training rows. Returns (X, y, groups, query_days) in chronological order."""
    rng = np.random.default_rng(seed)
    st = FeatureState(ds.catalog, ds.shoppers, cfg)
    band_of = dict(zip(ds.catalog["frame_id"], ds.catalog["size_band"]))
    cat_band = ds.catalog["size_band"].to_numpy(object)
    use_band = cfg.size_policy.shopper_band_source == "dataset"
    Xs, ys, groups, qdays = [], [], [], []
    for day, g in _day_groups(hist):
        st.advance_to(day)
        if st.N >= 50:  # need some history before rows are informative
            for r in g.itertuples(index=False):
                pos = st.idx.get(r.frame_id)
                if pos is None:
                    continue
                if use_band:
                    b = ds.shopper_band(r.shopper_id)
                    if b is None or band_of.get(r.frame_id) != b:
                        continue  # impossible historical positive: excluded from training (still a miss in eval)
                    pool = np.flatnonzero(cat_band == b)
                else:
                    pool = np.arange(st.M)
                pool = pool[pool != pos]
                k1 = min(n_uniform, len(pool))
                uni = rng.choice(pool, size=k1, replace=False)
                w = (st.n[pool] + 1.0)
                popn = rng.choice(pool, size=min(n_pop, len(pool)), replace=False, p=w / w.sum())
                neg = np.unique(np.concatenate([uni, popn]))
                rows = np.concatenate([[pos], neg])
                X = st.matrix(r.shopper_id)[rows]
                Xs.append(X)
                ys.append(np.concatenate([[1.0], np.zeros(len(neg))]))
                groups.append(len(rows))
                qdays.append(day)
        for r in g.itertuples(index=False):  # update AFTER the whole equal-day group
            st.add(r.shopper_id, r.frame_id, day)
    return np.vstack(Xs), np.concatenate(ys), np.array(groups), qdays


def frozen_state(ds, cfg: Config, hist: pd.DataFrame) -> FeatureState:
    st = FeatureState(ds.catalog, ds.shoppers, cfg)
    last = None
    for day, g in _day_groups(hist):
        st.advance_to(day)
        for r in g.itertuples(index=False):
            st.add(r.shopper_id, r.frame_id, day)
        last = day
    if last is not None:
        st.advance_to(last + pd.Timedelta(days=1))
    return st


PARAMS = dict(objective="lambdarank", metric="ndcg", eval_at=[10], num_leaves=15, learning_rate=0.05, max_depth=5,
              min_child_samples=20, n_estimators=250, verbose=-1, deterministic=True, force_row_wise=True)


def train(ds, cfg: Config, hist: pd.DataFrame, seed: int, n_uniform: int = 20, n_pop: int = 20,
          early_stopping: bool = True, n_estimators: Optional[int] = None) -> tuple[Any, dict[str, Any]]:
    import lightgbm as lgb
    t0 = time.perf_counter()
    X, y, groups, qdays = build_training(ds, cfg, hist, n_uniform=n_uniform, n_pop=n_pop, seed=seed)
    nq = len(groups)
    cut = int(nq * 0.9)
    rcut = int(groups[:cut].sum())
    params = {**PARAMS, **({"n_estimators": n_estimators} if n_estimators else {})}
    model = lgb.LGBMRanker(random_state=seed, **params)
    cats = [FEATURES.index(c) for c in CAT_FEATURES]
    model.fit(X[:rcut], y[:rcut], group=groups[:cut], eval_set=[(X[rcut:], y[rcut:])], eval_group=[groups[cut:]],
              categorical_feature=cats, callbacks=[lgb.early_stopping(30, verbose=False)] if early_stopping else [])
    meta = {"train_queries": int(cut), "early_stop_queries": int(nq - cut), "rows": int(len(y)),
            "best_iteration": int(model.best_iteration_ or PARAMS["n_estimators"]),
            "early_stop_ndcg10": float(list(model.best_score_["valid_0"].values())[0]) if model.best_score_ else None,
            "train_ms": round((time.perf_counter() - t0) * 1000, 1), "seed": seed, "params": params,
            "negatives": {"uniform": n_uniform, "popularity_weighted": n_pop}, "early_stopping": early_stopping,
            "features": FEATURES, "categorical": CAT_FEATURES,
            "importance_gain": dict(sorted(zip(FEATURES, model.booster_.feature_importance("gain").round(1).tolist()),
                                           key=lambda kv: -kv[1])[:12])}
    return model, meta


class LightGBMRanker(_Base):
    """Same eligibility/tie/underfill contract as popularity; scores come from the learned model."""
    name = "lightgbm"

    def __init__(self, catalog, cfg, booster, state: FeatureState):
        super().__init__(catalog, cfg)
        self.booster = booster
        self.state = state
        self._sid: Optional[str] = None

    def rank_for(self, shopper_id: str, band, restrictions: Optional[Restrictions] = None,
                 allow_unbanded: bool = False) -> RankResult:
        self._sid = shopper_id
        return self.rank(band, "", restrictions, allow_unbanded)

    def scores(self, band, rx):
        X = self.state.matrix(self._sid)
        return self.booster.predict(X, num_threads=1)


def save_artifact(model, meta: dict[str, Any], out_dir: str, dataset_hash: str, config_hash: str) -> Path:
    d = Path(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    stem = f"lightgbm_{dataset_hash}_{config_hash}"
    model.booster_.save_model(str(d / f"{stem}.txt"))
    (d / f"{stem}.json").write_text(json.dumps({**meta, "dataset_hash": dataset_hash, "config_hash": config_hash},
                                               indent=2, default=str), encoding="utf-8")
    return d / f"{stem}.txt"
