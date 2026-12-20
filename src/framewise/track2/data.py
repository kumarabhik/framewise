"""Load Track 2 public data and build past-only splits.

`split(ds, cutoff)` returns events strictly before `cutoff` (features) and the orders in
[cutoff, cutoff + horizon) (labels, evaluation only). The real test cutoff is 2026-12-04 and its
labels are hidden; local validation uses an earlier cutoff with the same 14-day horizon.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

TEST_CUTOFF = pd.Timestamp("2026-12-04")
HORIZON_DAYS = 14

SHOPPER_COLS = ["shopper_id", "gender", "age_band", "zone", "home_store", "face_shape", "face_proportion",
                "skin_tone", "size_band", "fit_frame_width_min_mm", "fit_frame_width_max_mm", "vision_band",
                "astigmatism_band", "sph_right", "sph_left", "first_seen_date"]
CATALOG_COLS = ["product_id", "brand_name", "classification", "product_gender", "frame_shape", "rim_type",
                "frame_material", "frame_color", "frame_size", "frame_width_mm", "lens_width_mm", "weight_g",
                "price", "launch_date"]


@dataclass
class Dataset:
    catalog: pd.DataFrame      # indexed 0..n_items-1, column product_id
    shoppers: pd.DataFrame     # indexed by shopper_id
    events: pd.DataFrame       # ts, shopper_id, session_id, channel, store_code, event_type, product_id, item
    stock: pd.DataFrame        # store_code, product_id, qty_on_hand (at the public cutoff)
    test_shoppers: pd.DataFrame
    data_dir: Path

    @property
    def n_items(self) -> int:
        return len(self.catalog)


class DataSchemaError(ValueError):
    pass


def _need(df: pd.DataFrame, cols: list[str], name: str) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise DataSchemaError(f"{name}: missing columns {missing}")


def load(data_dir: str | Path) -> Dataset:
    d = Path(data_dir)
    if (d / "public").is_dir():
        d = d / "public"
    if not (d / "catalog.parquet").exists():
        raise DataSchemaError(f"not a Track 2 public folder: {d}")
    cat = pd.read_parquet(d / "catalog.parquet")
    _need(cat, CATALOG_COLS, "catalog")
    cat = cat[CATALOG_COLS].copy()
    cat["product_id"] = cat["product_id"].astype(str)
    if cat["product_id"].duplicated().any():
        raise DataSchemaError("catalog: duplicate product_id")
    cat["launch_date"] = pd.to_datetime(cat["launch_date"])
    cat = cat.reset_index(drop=True)

    sh = pd.read_parquet(d / "shoppers.parquet")
    _need(sh, SHOPPER_COLS, "shoppers")
    sh = sh[SHOPPER_COLS].copy()
    sh["first_seen_date"] = pd.to_datetime(sh["first_seen_date"])
    sh = sh.set_index("shopper_id", drop=False)

    ev = pd.read_parquet(d / "events.parquet",
                         columns=["ts", "shopper_id", "session_id", "channel", "store_code", "event_type", "product_id"])
    ev["product_id"] = ev["product_id"].astype(str)
    idx = pd.Series(np.arange(len(cat)), index=cat["product_id"])
    ev["item"] = ev["product_id"].map(idx)
    unknown = int(ev["item"].isna().sum())
    if unknown:  # events on products outside the catalog cannot be recommended; drop and report
        print(f"[track2.data] dropped {unknown} events on unknown product_ids")
        ev = ev[ev["item"].notna()]
    ev["item"] = ev["item"].astype(np.int32)

    stock = pd.read_parquet(d / "store_stock.parquet")
    stock["product_id"] = stock["product_id"].astype(str)
    test = pd.read_csv(d / "test_shoppers.csv", dtype={"shopper_id": str})
    return Dataset(cat, sh, ev.reset_index(drop=True), stock, test, d)


def split(ds: Dataset, cutoff: pd.Timestamp, horizon_days: int = HORIZON_DAYS):
    """(past events, label orders) for a cutoff. Labels: orders in [cutoff, cutoff+horizon)."""
    past = ds.events[ds.events["ts"] < cutoff]
    end = cutoff + pd.Timedelta(days=horizon_days)
    fut = ds.events[(ds.events["ts"] >= cutoff) & (ds.events["ts"] < end) & (ds.events["event_type"] == "order")]
    truth = fut.groupby("shopper_id")["item"].apply(lambda s: set(s.tolist())).to_dict()
    return past, truth


def fit_bounds(ds: Dataset, shopper_ids) -> tuple[np.ndarray, np.ndarray]:
    sh = ds.shoppers.loc[list(shopper_ids)]
    return sh["fit_frame_width_min_mm"].to_numpy(float), sh["fit_frame_width_max_mm"].to_numpy(float)


class FitIndex:
    """Fit-window lookup: catalog sorted by frame width, so each shopper's fitting items are a slice."""

    def __init__(self, catalog: pd.DataFrame):
        w = catalog["frame_width_mm"].to_numpy(float)
        self.order = np.argsort(w, kind="stable")
        self.sorted_w = w[self.order]
        self.width = w

    def items(self, lo: float, hi: float) -> np.ndarray:
        a = np.searchsorted(self.sorted_w, lo, side="left")
        b = np.searchsorted(self.sorted_w, hi, side="right")
        return self.order[a:b]

    def fits(self, items: np.ndarray, lo: float, hi: float) -> np.ndarray:
        w = self.width[items]
        return (w >= lo) & (w <= hi)
