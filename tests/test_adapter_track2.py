"""Track 2 schema adapter (track2_public): stress tests on a tiny hand-made public/ folder (no organiser data).

Unknown extra columns are ignored; a renamed required column raises DataSchemaError naming it (and the file);
schema_mapping fixes it; missing / imputed / non-positive lens, bridge, temple sizes stay unknown (never guessed);
only `order` events become purchases; identity columns are never read."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from framewise.config import load_config
from framewise.data.adapter import DataSchemaError, load_dataset

CFG = load_config("config/track2_app.yaml")


def _tables():
    cat = pd.DataFrame({
        "product_id": ["101", "102", "103", "104", "105"], "model_no": ["M1", "M1", "M2", "M3", "M4"],
        "product_name": [f"Frame {i}" for i in range(5)],
        "frame_shape": ["Round", "Square", "Cat Eye", "Aviator", "Round"],
        "frame_color": ["Black", "Gold", "Blue", "Gray", "Red"],
        "frame_material": ["Acetate", "Metal", "TR90", "Stainless Steel", "Acetate"],
        "rim_type": ["Full Rim", "Half Rim", "Rimless", "Full Rim", "Full Rim"],
        "frame_size": ["Medium", "Wide", "Medium", "Narrow", "Extra Wide"],
        "frame_width_mm": [135.0, 140.0, 134.0, 128.0, 146.0],
        "lens_width_mm": [50.0, np.nan, 52.0, 0.0, 55.0],        # 102 missing, 104 non-positive
        "bridge_mm": [18.0, 19.0, np.nan, 17.0, 20.0],           # 103 missing
        "temple_length_mm": [140.0, 145.0, 140.0, 135.0, 150.0],
        "price": [1000.0, 2500.0, 800.0, 3000.0, 1200.0],
        "dims_imputed": [False, False, False, False, True],      # 105: source imputed its sizes
        "classification": "eyeframe", "product_gender": "Unisex",
        "launch_date": pd.to_datetime(["2026-01-01"] * 5).date,
    })
    sh = pd.DataFrame({
        "shopper_id": ["S1", "S2", "S3"], "name": ["Alice A", "Bob B", "Cy C"], "gender": ["female", "male", "male"],
        "skin_tone": ["Fair", "Brown", "Wheatish"], "city": ["X", "Y", "Z"],
        "size_band": ["Medium", "Wide", "Extra Narrow"], "face_width_mm": [134.0, 139.0, 124.0],
        "sph_right": [-1.0, 0.0, -2.5], "sph_left": [-1.25, 0.0, -2.0], "cyl_right": [0.0, -0.5, 0.0],
        "cyl_left": [0.0, 0.0, 0.0], "axis_right": [0, 90, 0], "axis_left": [0, 0, 0], "pd_mm": [62.0, 64.0, 60.0],
        "pd_right_mm": [31.0, 32.0, 30.0], "pd_left_mm": [31.0, 32.0, 30.0],
        "face_shape": ["Round", "Square", "Oval"], "face_proportion": ["Balanced", "Long", "Balanced"],
    })
    t0 = pd.Timestamp("2026-01-01")
    rows = []
    for k in range(60):
        et = ["view", "try_on", "add_to_cart", "order", "return"][k % 5]
        rows.append((k + 1, t0 + pd.Timedelta(days=k), ["S1", "S2", "S3"][k % 3], k, "app", "", et,
                     ["101", "102", "103", "104", "105"][k % 5], "", np.nan, ""))
    ev = pd.DataFrame(rows, columns=["event_id", "ts", "shopper_id", "session_id", "channel", "store_code",
                                     "event_type", "product_id", "order_id", "price_paid", "return_reason"])
    return cat, sh, ev


def _write(d: Path, cat, sh, ev) -> Path:
    pub = d / "public"
    pub.mkdir(parents=True, exist_ok=True)
    cat.to_parquet(pub / "catalog.parquet")
    sh.to_parquet(pub / "shoppers.parquet")
    ev.to_parquet(pub / "events.parquet")
    return d


@pytest.fixture
def ds(tmp_path):
    return load_dataset(_write(tmp_path, *_tables()), CFG)


def test_happy_path_counts_and_bands(ds):
    assert len(ds.catalog) == 5 and len(ds.shoppers) == 3
    assert len(ds.purchases) == 12                              # only the 12 `order` events (k % 5 == 3)
    assert ds.manifest["adapter"] == "track2_public"
    assert ds.shopper_band("S1") == "medium" and ds.shopper_band("S3") == "extra_narrow"   # from dataset size_band
    assert set(ds.catalog["size_band"]) <= set(CFG.size_policy.bands)
    assert set(ds.catalog["frame_type"]) == {"full_rim", "half_rim", "rimless"}
    assert ds.catalog.set_index("frame_id").loc["104", "colour"] == "grey"                 # synonym normalised


def test_only_order_events_become_purchases(ds):
    _, _, ev = _tables()
    orders = set(("O" + ev.loc[ev.event_type == "order", "event_id"].astype(str)).tolist())
    assert set(ds.purchases["purchase_id"]) == orders


def test_identity_columns_never_loaded(ds):
    cols = set(ds.shoppers.columns) | set(ds.catalog.columns) | set(ds.purchases.columns)
    for c in ("name", "gender", "skin_tone", "city"):
        assert c not in cols
    blob = ds.shoppers.astype(str).to_string()
    assert "Alice" not in blob and "Fair" not in blob


def test_unknown_extra_columns_ignored(tmp_path):
    cat, sh, ev = _tables()
    cat["mystery_score"] = 1.0
    sh["favourite_food"] = "dosa"
    ev["device"] = "android"
    d = load_dataset(_write(tmp_path, cat, sh, ev), CFG)
    assert "mystery_score" not in d.catalog.columns and "favourite_food" not in d.shoppers.columns
    assert "device" not in d.purchases.columns and len(d.purchases) == 12


@pytest.mark.parametrize("table,col", [
    ("catalog", "frame_size"), ("catalog", "product_id"), ("catalog", "rim_type"), ("catalog", "price"),
    ("shoppers", "size_band"), ("shoppers", "sph_right"), ("shoppers", "shopper_id"),
    ("events", "event_type"), ("events", "ts"), ("events", "product_id"),
])
def test_renamed_required_column_names_it(tmp_path, table, col):
    t = dict(zip(("catalog", "shoppers", "events"), _tables()))
    t[table] = t[table].rename(columns={col: col + "_v2"})
    _write(tmp_path, t["catalog"], t["shoppers"], t["events"])
    with pytest.raises(DataSchemaError) as e:
        load_dataset(tmp_path, CFG)
    msg = str(e.value)
    assert f"'{col}'" in msg and f"{table}.parquet" in msg and "schema_mapping" in msg


def test_schema_mapping_fixes_a_renamed_column(tmp_path):
    cat, sh, ev = _tables()
    cat = cat.rename(columns={"frame_size": "size_label"})
    cfg = CFG.model_copy(update={"schema_mapping": {"size_label": "frame_size"}})
    d = load_dataset(_write(tmp_path, cat, sh, ev), cfg)
    assert d.catalog.set_index("frame_id").loc["101", "size_band"] == "medium"


def test_missing_geometry_is_unknown_never_guessed(ds):
    c = ds.catalog.set_index("frame_id")
    assert np.isnan(c.loc["102", "lens_width_mm"])            # missing in source
    assert np.isnan(c.loc["103", "bridge_mm"])                # missing in source
    assert np.isnan(c.loc["104", "lens_width_mm"])            # 0 mm is not a size
    for k in ("frame_width_mm", "lens_width_mm", "bridge_mm", "temple_length_mm"):
        assert np.isnan(c.loc["105", k])                      # source-imputed: unknown
    assert c.loc["101", "lens_width_mm"] == 50.0 and c.loc["101", "bridge_mm"] == 18.0   # real values kept
    assert ds.manifest["dims_imputed_set_unknown"] == 1
    assert "DIMS_IMPUTED_BY_SOURCE->unknown" in set(ds.quarantine["reason"])


def test_optional_columns_may_be_absent(tmp_path):
    cat, sh, ev = _tables()
    cat = cat.drop(columns=["dims_imputed", "launch_date", "classification", "product_gender"])
    sh = sh.drop(columns=["pd_right_mm", "pd_left_mm", "face_shape", "face_proportion"])
    d = load_dataset(_write(tmp_path, cat, sh, ev), CFG)
    assert len(d.catalog) == 5 and d.shoppers["pd_od_mm"].isna().all()


def test_unknown_product_in_orders_is_quarantined(tmp_path):
    cat, sh, ev = _tables()
    ev.loc[ev.event_type == "order", "product_id"] = ev.loc[ev.event_type == "order", "product_id"].where(
        ev.loc[ev.event_type == "order", "event_id"] != 4, "999")
    d = load_dataset(_write(tmp_path, cat, sh, ev), CFG)
    assert "O4" not in set(d.purchases["purchase_id"])
    assert ((d.quarantine["id"] == "O4") & (d.quarantine["reason"] == "UNKNOWN_FRAME_FK")).any()


def test_accepts_public_folder_directly(tmp_path):
    _write(tmp_path, *_tables())
    assert len(load_dataset(tmp_path / "public", CFG).catalog) == 5


def test_missing_file_is_actionable(tmp_path):
    (tmp_path / "public").mkdir()
    with pytest.raises(DataSchemaError, match="catalog.parquet"):
        load_dataset(tmp_path, CFG)


def test_splits_are_time_ordered(ds):
    p = ds.purchases
    for a, b in (("train", "validation"), ("validation", "test")):
        if (p.split == a).any() and (p.split == b).any():
            assert p.loc[p.split == a, "purchased_at"].max() < p.loc[p.split == b, "purchased_at"].min()
