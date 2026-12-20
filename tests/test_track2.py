"""Track 2 recommender: tiny hand-made fixture (no organiser data). Checks the hard rules:
fit window, launch eligibility, no duplicates, no unfit padding, past-only split, scorer denominator."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from framewise.track2 import data, metrics, models

N_ITEMS = 30


def _write_fixture(d: Path, n_shoppers: int = 12) -> None:
    pub = d / "public"
    pub.mkdir(parents=True)
    rng = np.random.default_rng(0)
    cat = pd.DataFrame({
        "product_id": [str(1000 + i) for i in range(N_ITEMS)],
        "brand_name": rng.choice(["A", "B", "C"], N_ITEMS), "classification": "eyeframe",
        "product_gender": rng.choice(["Men", "Women", "Unisex"], N_ITEMS),
        "frame_shape": rng.choice(["Square", "Round"], N_ITEMS), "rim_type": "Full Rim",
        "frame_material": "Metal", "frame_color": rng.choice(["Black", "Gold"], N_ITEMS), "frame_size": "Medium",
        "frame_width_mm": np.linspace(120, 150, N_ITEMS),      # item i width = 120 + i*30/29
        "lens_width_mm": 50.0, "weight_g": 20.0, "price": np.linspace(1000, 4000, N_ITEMS),
        "launch_date": [pd.Timestamp("2026-01-01").date()] * (N_ITEMS - 2) + [pd.Timestamp("2026-12-10").date()] * 2,
    })
    cat.to_parquet(pub / "catalog.parquet")
    sh = pd.DataFrame({
        "shopper_id": [f"S{i:03d}" for i in range(n_shoppers)], "gender": "male", "age_band": "25-29",
        "zone": "South", "home_store": "ST1", "face_shape": "Square", "face_proportion": "Balanced",
        "skin_tone": "Medium", "size_band": "Medium", "fit_frame_width_min_mm": 130.0,
        "fit_frame_width_max_mm": 140.0, "vision_band": "Zero power", "astigmatism_band": "None",
        "sph_right": 0.0, "sph_left": 0.0, "first_seen_date": pd.Timestamp("2026-01-01").date(),
    })
    sh.to_parquet(pub / "shoppers.parquet")
    rows = []
    t0 = pd.Timestamp("2026-11-01")
    for k in range(400):
        s = f"S{k % (n_shoppers - 2):03d}"      # the last two shoppers never appear: first-time
        it = int(rng.integers(0, N_ITEMS - 2))
        ev = ["view", "try_on", "add_to_cart", "order"][k % 4]
        rows.append((k, t0 + pd.Timedelta(hours=3 * k), s, k // 4, "app", "", ev, str(1000 + it)))
    ev = pd.DataFrame(rows, columns=["event_id", "ts", "shopper_id", "session_id", "channel", "store_code",
                                     "event_type", "product_id"])
    ev.to_parquet(pub / "events.parquet")
    pd.DataFrame({"store_code": ["ST1"], "product_id": ["1010"], "qty_on_hand": [3]}).to_parquet(
        pub / "store_stock.parquet")
    pd.DataFrame({"shopper_id": sh["shopper_id"], "as_of": "2026-12-04"}).to_csv(pub / "test_shoppers.csv", index=False)


@pytest.fixture(scope="module")
def ds(tmp_path_factory):
    d = tmp_path_factory.mktemp("t2")
    _write_fixture(d)
    return data.load(d)


def test_load_rejects_wrong_folder(tmp_path):
    with pytest.raises(data.DataSchemaError):
        data.load(tmp_path)


def test_split_is_past_only(ds):
    cut = pd.Timestamp("2026-11-30")
    past, truth = data.split(ds, cut)
    assert (past["ts"] < cut).all()
    fut = ds.events[(ds.events["ts"] >= cut) & (ds.events["event_type"] == "order")]
    assert set(truth) == set(fut["shopper_id"])


def test_fit_index_slice_matches_mask(ds):
    fi = data.FitIndex(ds.catalog)
    got = set(fi.items(130.0, 140.0).tolist())
    w = ds.catalog["frame_width_mm"].to_numpy()
    assert got == set(np.where((w >= 130) & (w <= 140))[0].tolist())


@pytest.mark.parametrize("fn", [models.rec_popular, models.rec_history])
def test_lists_fit_eligible_distinct_never_padded(ds, fn):
    cut = pd.Timestamp("2026-11-30")
    past, _ = data.split(ds, cut)
    shoppers = list(ds.shoppers.index)
    recs = fn(ds, past, cut, shoppers)
    w = ds.catalog["frame_width_mm"].to_numpy()
    late = set(np.where(ds.catalog["launch_date"] > cut)[0].tolist())
    n_fit_elig = int(((w >= 130) & (w <= 140)).sum() - len([i for i in late if 130 <= w[i] <= 140]))
    assert metrics.check_lists(recs, ds.n_items) == []
    for sid, items in recs.items():
        assert all(130 <= w[i] <= 140 for i in items), sid           # never an unfit frame
        assert not late.intersection(items), sid                     # never a not-yet-launched frame
        assert len(items) <= min(10, n_fit_elig)                      # underfill only when the pool is short


def test_first_time_shopper_gets_a_list(ds):
    cut = pd.Timestamp("2026-11-30")
    past, _ = data.split(ds, cut)
    new = "S011"
    assert new not in set(past["shopper_id"])
    recs = models.rec_history(ds, past, cut, [new])
    assert len(recs[new]) > 0


def test_score_counts_unfit_as_miss_and_keeps_missing_buyers():
    width = np.array([100.0, 135.0, 135.0])
    lo = pd.Series({"a": 130.0, "b": 130.0, "c": 130.0})
    hi = pd.Series({"a": 140.0, "b": 140.0, "c": 140.0})
    truth = {"a": {0}, "b": {1}, "c": {2}}
    recs = {"a": [0, 1], "b": [1]}          # a: bought item 0 but it is unfit -> miss; c: no list -> miss
    s = metrics.score(recs, truth, width, lo, hi, first_time={"c"})
    assert s["hit@10"] == pytest.approx(1 / 3, abs=1e-4)
    assert s["n_buyers"] == 3 and s["buyers_without_list"] == 1
    assert s["hit@10_first_time"] == 0.0
    assert s["fit_miss_rate"] == pytest.approx(1 / 3, abs=1e-4)


def test_check_lists_catches_bad_lists():
    bad = metrics.check_lists({"x": [1, 1], "y": list(range(11)), "z": [99]}, n_items=20)
    assert len(bad) == 3
