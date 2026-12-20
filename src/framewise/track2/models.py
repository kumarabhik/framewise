"""Track 2 candidate scorers. Each returns, per shopper, a score over item indices; `finalize`
turns scores into a fit-checked top-10, filling from segment popularity (also fit-checked).

Past-only: every function receives `past` (events strictly before the cutoff) and the cutoff.
Items launched after the cutoff are not eligible.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd
import scipy.sparse as sp

from framewise.track2.data import Dataset, FitIndex

EVENT_W = {"view": 1.0, "try_on": 3.0, "add_to_cart": 5.0, "order": 0.0, "return": 0.0}
SEGMENT = ["size_band", "vision_band", "gender"]


def eligible_items(ds: Dataset, cutoff: pd.Timestamp) -> np.ndarray:
    return (ds.catalog["launch_date"] <= cutoff).to_numpy()


def popularity(past: pd.DataFrame, n_items: int, cutoff, days: int = 60, event: str = "order") -> np.ndarray:
    win = past[(past["ts"] >= cutoff - pd.Timedelta(days=days)) & (past["event_type"] == event)]
    return np.bincount(win["item"].to_numpy(), minlength=n_items).astype(float)


def segment_popularity(ds: Dataset, past: pd.DataFrame, cutoff, days: int = 60, keys=SEGMENT) -> dict:
    """Orders in the last `days` by shoppers of each segment -> count vector per segment."""
    win = past[(past["ts"] >= cutoff - pd.Timedelta(days=days)) & (past["event_type"] == "order")]
    seg = join_keys(ds.shoppers.loc[win["shopper_id"]], keys)
    out: dict[str, np.ndarray] = {}
    for key, items in pd.Series(win["item"].to_numpy()).groupby(seg):
        out[key] = np.bincount(items.to_numpy(), minlength=ds.n_items).astype(float)
    return out


def join_keys(df: pd.DataFrame, keys) -> np.ndarray:
    """Vectorised equivalent of df[keys].astype(str).agg("|".join, axis=1) (same strings, no per-row Series)."""
    out = None
    for k in keys:
        col = np.array([str(x) for x in df[k].astype(str).to_numpy(dtype=object)], dtype=object)
        out = col if out is None else out + "|" + col
    return out


def seg_key(row, keys=SEGMENT) -> str:
    return "|".join(str(row[k]) for k in keys)


class Finalizer:
    """Scores -> top-k of eligible, fitting items; fill from a per-shopper fallback order."""

    def __init__(self, ds: Dataset, cutoff, k: int = 10):
        self.ds, self.k = ds, k
        self.fit = FitIndex(ds.catalog)
        self.elig = eligible_items(ds, cutoff)
        self.width = self.fit.width

    def mask(self, sid: str) -> np.ndarray:
        r = self.ds.shoppers.loc[sid]
        m = (self.width >= r["fit_frame_width_min_mm"]) & (self.width <= r["fit_frame_width_max_mm"])
        return m & self.elig

    def top(self, scores: np.ndarray, sid: str, fallback: np.ndarray | None = None, m=None) -> list[int]:
        m = self.mask(sid) if m is None else m
        s = np.where(m, scores, -np.inf)
        out = [int(i) for i in np.argsort(-s, kind="stable")[: self.k] if s[i] > 0]
        if len(out) < self.k and fallback is not None:
            taken = set(out)
            f = np.where(m, fallback, -np.inf)
            for i in np.argsort(-f, kind="stable"):
                if len(out) >= self.k or not np.isfinite(f[i]):
                    break
                if int(i) not in taken:
                    out.append(int(i))
                    taken.add(int(i))
        return out


def fallback_scores(ds, past, cutoff):
    """Segment popularity (60 d) + tiny global popularity tie-break; works for first-time shoppers."""
    g = popularity(past, ds.n_items, cutoff, 60)
    g = g / (g.max() or 1.0)
    seg = segment_popularity(ds, past, cutoff)
    return g, seg


def rec_popular(ds: Dataset, past, cutoff, shoppers) -> dict[str, list[int]]:
    """Reference 'popular': most popular in the last 60 days for the same size band, vision band, gender."""
    fin = Finalizer(ds, cutoff)
    g, seg = fallback_scores(ds, past, cutoff)
    out = {}
    rows = ds.shoppers.loc[list(shoppers)]
    for sid, row in zip(rows.index, rows.to_dict("records")):
        base = seg.get(seg_key(row), np.zeros(ds.n_items)) + 1e-3 * g
        out[sid] = fin.top(base, sid)
    return out


def history_scores(past: pd.DataFrame, cutoff, half_life_days: float = 14.0) -> dict[str, dict[int, float]]:
    """Own views / try-ons / carts, recency-decayed. Ordered items are excluded later (bought already)."""
    p = past[past["event_type"].isin(["view", "try_on", "add_to_cart"])]
    age = (cutoff - p["ts"]).dt.total_seconds().to_numpy() / 86400.0
    w = p["event_type"].map(EVENT_W).to_numpy() * np.power(0.5, age / half_life_days)
    df = pd.DataFrame({"s": p["shopper_id"].to_numpy(), "i": p["item"].to_numpy(), "w": w})
    agg = df.groupby(["s", "i"], sort=False)["w"].sum()
    out: dict[str, dict[int, float]] = defaultdict(dict)
    for (s, i), v in agg.items():
        out[s][int(i)] = float(v)
    return out


def bought(past: pd.DataFrame) -> dict[str, set[int]]:
    o = past[past["event_type"] == "order"]
    return o.groupby("shopper_id")["item"].apply(lambda s: set(s.tolist())).to_dict()


def rec_history(ds: Dataset, past, cutoff, shoppers, exclude_bought: bool = True) -> dict[str, list[int]]:
    """Reference 'history': own recent views, try-ons and carts, then segment popularity, fit-filtered."""
    fin = Finalizer(ds, cutoff)
    g, seg = fallback_scores(ds, past, cutoff)
    hist = history_scores(past, cutoff)
    owned = bought(past) if exclude_bought else {}
    out = {}
    rows = ds.shoppers.loc[list(shoppers)]
    for sid, row in zip(rows.index, rows.to_dict("records")):
        sc = np.zeros(ds.n_items)
        for i, v in hist.get(sid, {}).items():
            sc[i] = v
        for i in owned.get(sid, ()):
            sc[i] = 0.0
        fb = seg.get(seg_key(row), np.zeros(ds.n_items)) + 1e-3 * g
        for i in owned.get(sid, ()):
            fb[i] = -1.0
        out[sid] = fin.top(sc, sid, fallback=fb)
    return out


# ---------------------------------------------------------------- library-style challengers

def interaction_matrix(ds: Dataset, past, cutoff, shopper_index: dict[str, int], half_life_days=30.0):
    p = past[past["event_type"].isin(["view", "try_on", "add_to_cart", "order"])]
    w_map = {"view": 1.0, "try_on": 3.0, "add_to_cart": 5.0, "order": 8.0}
    age = (cutoff - p["ts"]).dt.total_seconds().to_numpy() / 86400.0
    w = p["event_type"].map(w_map).to_numpy() * np.power(0.5, age / half_life_days)
    rows = p["shopper_id"].map(shopper_index).to_numpy()
    m = sp.csr_matrix((w, (rows, p["item"].to_numpy())), shape=(len(shopper_index), ds.n_items))
    m.sum_duplicates()
    return m


def covisit_matrix(past: pd.DataFrame, n_items: int, days: int = 90, max_session_items: int = 30) -> sp.csr_matrix:
    """Item-item co-occurrence within sessions (views/try-ons/carts/orders), weighted towards
    pairs that end in a try-on/cart/order. Row-normalised: P(j | i) style."""
    p = past[(past["ts"] >= past["ts"].max() - pd.Timedelta(days=days))
             & past["event_type"].isin(["view", "try_on", "add_to_cart", "order"])]
    p = p.drop_duplicates(["session_id", "item"])
    strong = {"try_on": 2.0, "add_to_cart": 3.0, "order": 4.0, "view": 1.0}
    p = p.assign(w=p["event_type"].map(strong))
    sizes = p.groupby("session_id")["item"].transform("size")
    p = p[(sizes >= 2) & (sizes <= max_session_items)]
    # session x item incidence; co-occurrence = X^T X (target weighted)
    sess = pd.factorize(p["session_id"])[0]
    X = sp.csr_matrix((np.ones(len(p)), (sess, p["item"].to_numpy())), shape=(sess.max() + 1, n_items))
    Y = sp.csr_matrix((p["w"].to_numpy(), (sess, p["item"].to_numpy())), shape=(sess.max() + 1, n_items))
    C = (X.T @ Y).tocsr()
    C.setdiag(0)
    C.eliminate_zeros()
    norm = np.asarray(C.sum(axis=1)).ravel()
    norm[norm == 0] = 1.0
    return sp.diags(1.0 / norm) @ C


def rec_scored(ds: Dataset, past, cutoff, shoppers, score_fn, exclude_bought=True) -> dict[str, list[int]]:
    """Generic: score_fn(sid, row) -> dense score vector; filled by segment popularity."""
    fin = Finalizer(ds, cutoff)
    g, seg = fallback_scores(ds, past, cutoff)
    owned = bought(past) if exclude_bought else {}
    out = {}
    rows = ds.shoppers.loc[list(shoppers)]
    for sid, row in zip(rows.index, rows.to_dict("records")):
        sc = score_fn(sid, row)
        fb = seg.get(seg_key(row), np.zeros(ds.n_items)) + 1e-3 * g
        for i in owned.get(sid, ()):
            sc[i] = 0.0
            fb[i] = -1.0
        out[sid] = fin.top(sc, sid, fallback=fb)
    return out
