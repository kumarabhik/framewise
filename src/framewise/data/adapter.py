"""Dataset adapter -> canonical normalized tables + immutable manifest.

Canonical tables (column names are OUR development adapter, not an official schema):
  catalog   : frame_id, family_id, frame_name, shape, colour, material, frame_type, frame_width_mm,
              lens_width_mm, bridge_mm, temple_length_mm, size_band, price_inr, price_basis
  shoppers  : shopper_id, face_size, face_width_mm, sph_od, sph_os, cyl_od, cyl_os, axis_od, axis_os,
              pd_binocular_mm, pd_od_mm, pd_os_mm, lens_index, budget_inr
  purchases : purchase_id, shopper_id, frame_id, purchased_at (UTC), split

Adapters:
  framewise_normalized : catalog.csv / shoppers.csv / purchases.csv (local synthetic fixture)
  odin_flat            : single flat CSV (one row per purchase, customer + product columns)
  track2_public        : organiser Track 2 public/ folder (catalog/shoppers parquet + order events)

Never used as query features: target-side purchase columns (purchase price, size match flag), names,
gender, skin tone. Names are dropped at ingest and never stored.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pandas as pd

from framewise.config import Config

CATALOG_COLS = ["frame_id", "family_id", "frame_name", "shape", "colour", "material", "frame_type",
                "frame_width_mm", "lens_width_mm", "bridge_mm", "temple_length_mm", "size_band",
                "price_inr", "price_basis"]
SHOPPER_COLS = ["shopper_id", "face_size", "face_width_mm", "sph_od", "sph_os", "cyl_od", "cyl_os",
                "axis_od", "axis_os", "pd_binocular_mm", "pd_od_mm", "pd_os_mm", "lens_index", "budget_inr"]
PURCHASE_COLS = ["purchase_id", "shopper_id", "frame_id", "purchased_at", "split"]
# optional, frame-relevant shopper style descriptors (no demographics): allowed ranker features (system.md D14)
SHOPPER_OPTIONAL = ["face_shape", "face_proportion"]
SPLITS = ("train", "validation", "test")

# versioned synonym normalisation (attribute values only; IDs untouched)
NORMALISATION_VERSION = "norm-v1"
_COLOUR_SYNONYMS = {"gray": "grey"}
_ODIN_REQUIRED = ["customer_id", "product_id", "purchase_date", "frame_shape", "frame_color", "frame_material",
                  "frame_type", "frame_size", "lenskart_price", "sph_right", "sph_left", "cyl_right", "cyl_left",
                  "axis_right", "axis_left", "pd_mm"]
# columns we refuse to load as features (privacy / fairness policy)
ODIN_FORBIDDEN = ["customer_name", "customer_gender", "skin_tone"]


class DataSchemaError(ValueError):
    """Actionable schema failure: names the file, the missing columns and what to do."""


def _norm_attr(x: Any) -> Any:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return np.nan
    v = str(x).strip().lower().replace("-", "_").replace(" ", "_")
    v = "_".join(p for p in v.split("_") if p)
    return _COLOUR_SYNONYMS.get(v, v) if v else np.nan


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _require(df: pd.DataFrame, cols: list[str], name: str) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise DataSchemaError(
            f"{name}: missing required columns {missing}. Found {list(df.columns)[:20]}... "
            f"Fix the export or add a schema_mapping (official_column: canonical_column) in the config.")


@dataclass
class Dataset:
    catalog: pd.DataFrame
    shoppers: pd.DataFrame
    purchases: pd.DataFrame
    manifest: dict[str, Any]
    quarantine: pd.DataFrame
    cfg: Config
    _band: dict[str, Optional[str]] = field(default_factory=dict, repr=False)
    interactions: Optional[pd.DataFrame] = field(default=None, repr=False)  # browsing events, never purchases
    _rxg: dict[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        bands = set(self.cfg.size_policy.bands)
        src = self.cfg.size_policy.shopper_band_source
        for r in self.shoppers.itertuples(index=False):
            b = r.face_size if isinstance(r.face_size, str) and r.face_size in bands else None
            if b is None and src == "dataset":
                b = band_from_width(r.face_width_mm, self.cfg)
            self._band[r.shopper_id] = b if src == "dataset" else None
            self._rxg[r.shopper_id] = rx_group(r.sph_od, r.sph_os, self.cfg)

    def shopper_band(self, shopper_id: str) -> Optional[str]:
        return self._band.get(shopper_id)

    def shopper_rx_group(self, shopper_id: str) -> str:
        return self._rxg.get(shopper_id, "missing|missing")

    def shopper_row(self, shopper_id: str) -> Optional[dict[str, Any]]:
        m = self.shoppers[self.shoppers["shopper_id"] == shopper_id]
        return None if m.empty else m.iloc[0].to_dict()

    def split_purchases(self, split: str) -> pd.DataFrame:
        return self.purchases[self.purchases["split"] == split]

    def split_start(self, split: str) -> pd.Timestamp:
        """Earliest purchase time in `split` (splits are chronological with ties kept together)."""
        return pd.to_datetime(self.split_purchases(split)["purchased_at"], utc=True).min()

    def history_before(self, split: str) -> pd.DataFrame:
        """Frozen pre-cutoff history: all earlier splits only (no validation/test label updates)."""
        earlier = SPLITS[: SPLITS.index(split)]
        return self.purchases[self.purchases["split"].isin(earlier)]


def band_from_width(width: Any, cfg: Config) -> Optional[str]:
    bands = cfg.size_policy.face_width_bands
    if not bands or width is None or (isinstance(width, float) and math.isnan(width)):
        return None
    for name, (lo, hi) in bands.items():
        if (lo is None or width >= lo) and (hi is None or width <= hi):
            return name
    return None


def _bin(x: Any, cfg: Config) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "missing"
    for b in cfg.scoring.rx_bins:
        ok = True
        if b.min_gt is not None: ok &= x > b.min_gt
        if b.min_ge is not None: ok &= x >= b.min_ge
        if b.max_lt is not None: ok &= x < b.max_lt
        if b.max_le is not None: ok &= x <= b.max_le
        if ok:
            return b.name
    return "other"


def rx_group(sph_od: Any, sph_os: Any, cfg: Config) -> str:
    """Statistical grouping, sign and side preserved. NOT a diagnosis."""
    return f"{_bin(sph_od, cfg)}|{_bin(sph_os, cfg)}"


def _assign_chronological_split(p: pd.DataFrame, cfg: Config) -> pd.Series:
    """70/15/15 by row count, boundaries moved forward so equal timestamps stay together."""
    p = p.sort_values(["purchased_at", "purchase_id"], kind="mergesort")
    n = len(p)
    n_test = round(n * cfg.split.test_fraction)
    n_val = round(n * cfg.split.validation_fraction)
    ts = p["purchased_at"].to_numpy()

    def boundary(i: int) -> int:
        while 0 < i < n and ts[i] == ts[i - 1]:
            i += 1
        return i

    b1 = boundary(n - n_test - n_val)
    b2 = boundary(max(b1, n - n_test))
    lab = np.array(["train"] * n, dtype=object)
    lab[b1:b2] = "validation"
    lab[b2:] = "test"
    return pd.Series(lab, index=p.index).reindex(p.index)


def _finalise(catalog, shoppers, purchases, cfg, files, quarantine_rows, extra) -> Dataset:
    q = list(quarantine_rows)
    # catalogue: duplicate IDs are ambiguous -> quarantine every copy
    dup = catalog["frame_id"].duplicated(keep=False)
    for fid in catalog.loc[dup, "frame_id"]:
        q.append({"table": "catalog", "id": fid, "reason": "DUPLICATE_FRAME_ID"})
    catalog = catalog[~dup].copy()
    for c in ("shape", "colour", "material", "frame_type", "size_band"):
        catalog[c] = catalog[c].map(_norm_attr)
    bad_band = catalog["size_band"].notna() & ~catalog["size_band"].isin(cfg.size_policy.bands)
    for fid in catalog.loc[bad_band, "frame_id"]:
        q.append({"table": "catalog", "id": fid, "reason": "UNKNOWN_SIZE_BAND_VALUE->null"})
    catalog.loc[bad_band, "size_band"] = np.nan
    for c in ("frame_width_mm", "lens_width_mm", "bridge_mm", "temple_length_mm", "price_inr"):
        catalog[c] = pd.to_numeric(catalog[c], errors="coerce")
    catalog = catalog.sort_values("frame_id").reset_index(drop=True)

    dup = shoppers["shopper_id"].duplicated(keep=False)
    for sid in shoppers.loc[dup, "shopper_id"]:
        q.append({"table": "shoppers", "id": sid, "reason": "DUPLICATE_SHOPPER_ID"})
    shoppers = shoppers[~dup].copy()
    shoppers["face_size"] = shoppers["face_size"].map(_norm_attr)
    for c in SHOPPER_OPTIONAL:
        shoppers[c] = shoppers[c].map(_norm_attr) if c in shoppers.columns else np.nan
    for c in SHOPPER_COLS[2:]:
        shoppers[c] = pd.to_numeric(shoppers[c], errors="coerce")
    shoppers = shoppers.reset_index(drop=True)

    purchases = purchases.copy()
    purchases["purchased_at"] = pd.to_datetime(purchases["purchased_at"], utc=True, errors="coerce")
    bad = purchases["purchased_at"].isna()
    bad_fk_f = ~purchases["frame_id"].isin(catalog["frame_id"])
    bad_fk_s = ~purchases["shopper_id"].isin(shoppers["shopper_id"])
    dup_p = purchases["purchase_id"].duplicated(keep=False)
    for mask, reason in ((bad, "BAD_TIMESTAMP"), (bad_fk_f, "UNKNOWN_FRAME_FK"), (bad_fk_s, "UNKNOWN_SHOPPER_FK"),
                         (dup_p, "DUPLICATE_PURCHASE_ID")):
        for pid in purchases.loc[mask, "purchase_id"]:
            q.append({"table": "purchases", "id": pid, "reason": reason})
    n_raw = len(purchases)
    purchases = purchases[~(bad | bad_fk_f | bad_fk_s | dup_p)].copy()
    if cfg.split.method == "provided_column" and "split" in purchases.columns and purchases["split"].isin(SPLITS).all():
        split_source = "provided_column"
    else:
        purchases["split"] = _assign_chronological_split(purchases, cfg)
        split_source = "chronological_assigned"
    purchases = purchases.sort_values(["purchased_at", "purchase_id"], kind="mergesort").reset_index(drop=True)
    # immutability / leakage guard: splits must be strictly time-ordered
    for a, b in (("train", "validation"), ("validation", "test")):
        ta, tb = purchases.loc[purchases.split == a, "purchased_at"], purchases.loc[purchases.split == b, "purchased_at"]
        if len(ta) and len(tb) and not ta.max() < tb.min():
            raise DataSchemaError(f"split {a}/{b} overlap in time (max {a}={ta.max()}, min {b}={tb.min()}); refusing to evaluate")

    combined = hashlib.sha256("".join(sorted(files.values())).encode()).hexdigest()
    manifest = {
        "status": "OK", "dataset_mode": cfg.dataset_mode, "adapter": cfg.adapter,
        "normalisation": NORMALISATION_VERSION, "files_sha256": files, "dataset_sha256": combined[:16],
        "rows": {"catalog": len(catalog), "shoppers": len(shoppers), "purchases": len(purchases), "purchases_raw": n_raw},
        "quarantined": len(q),
        "split_source": split_source,
        "split_counts": purchases["split"].value_counts().reindex(SPLITS).fillna(0).astype(int).to_dict(),
        "split_boundaries": {s: [str(purchases.loc[purchases.split == s, "purchased_at"].min()),
                                 str(purchases.loc[purchases.split == s, "purchased_at"].max())] for s in SPLITS},
        "catalog_band_counts": catalog["size_band"].fillna("UNKNOWN").value_counts().to_dict(),
        "catalog_geometry_known": int((catalog["lens_width_mm"].notna() & catalog["bridge_mm"].notna()).sum()),
        "repeat_shoppers": int((purchases["shopper_id"].value_counts() > 1).sum()),
        "size_policy": {"version": cfg.size_policy.version, "status": cfg.size_policy.status,
                        "shopper_band_source": cfg.size_policy.shopper_band_source},
        **extra,
    }
    qdf = pd.DataFrame(q, columns=["table", "id", "reason"])
    return Dataset(catalog[CATALOG_COLS + [c for c in catalog.columns if c not in CATALOG_COLS]],
                   shoppers[SHOPPER_COLS + SHOPPER_OPTIONAL], purchases[PURCHASE_COLS], manifest, qdf, cfg)


def _load_framewise(d: Path, cfg: Config) -> Dataset:
    files, frames = {}, {}
    for name, cols in (("catalog", CATALOG_COLS), ("shoppers", SHOPPER_COLS), ("purchases", PURCHASE_COLS[:4])):
        path = d / f"{name}.csv"
        if not path.is_file():
            raise DataSchemaError(f"missing file {path}. Expected catalog.csv, shoppers.csv, purchases.csv in --data-dir")
        df = pd.read_csv(path, dtype={"frame_id": str, "shopper_id": str, "purchase_id": str})
        df = df.rename(columns=cfg.schema_mapping)
        _require(df, cols, str(path))
        files[name] = _sha(path)
        frames[name] = df
    p = frames["purchases"]
    keep = PURCHASE_COLS[:4] + (["split"] if "split" in p.columns else [])
    return _finalise(frames["catalog"][CATALOG_COLS].copy(), frames["shoppers"][SHOPPER_COLS].copy(),
                     p[keep].copy(), cfg, files, [], {})


def _load_odin(d: Path, cfg: Config) -> Dataset:
    csvs = sorted(d.glob("*.csv"))
    if len(csvs) != 1:
        raise DataSchemaError(f"odin_flat adapter expects exactly one CSV in {d}, found {[c.name for c in csvs]}")
    path = csvs[0]
    raw = pd.read_csv(path, dtype={"customer_id": str, "product_id": str}, low_memory=False)
    raw = raw.rename(columns=cfg.schema_mapping)
    _require(raw, _ODIN_REQUIRED, str(path))
    raw = raw.drop(columns=[c for c in ODIN_FORBIDDEN if c in raw.columns])  # never stored, never a feature
    q = []
    # entity consistency: product / customer attributes must be constant per ID
    prod_cols = ["frame_shape", "frame_color", "frame_material", "frame_type", "frame_size", "lenskart_price",
                 "catalog_frame_width_mm", "catalog_lens_width_mm", "catalog_bridge_mm", "catalog_temple_length_mm"]
    prod_cols = [c for c in prod_cols if c in raw.columns]
    incons = raw.groupby("product_id")[prod_cols].nunique(dropna=False).max(axis=1) > 1
    for pid in incons[incons].index:
        q.append({"table": "catalog", "id": pid, "reason": "INCONSISTENT_PRODUCT_ATTRIBUTES(first kept)"})
    P = raw.drop_duplicates("product_id", keep="first")
    g = lambda c: P[c] if c in P.columns else np.nan  # noqa: E731
    catalog = pd.DataFrame({
        "frame_id": P["product_id"].astype(str), "family_id": g("model_name"), "frame_name": g("product_name"),
        "shape": P["frame_shape"], "colour": P["frame_color"], "material": P["frame_material"],
        "frame_type": P["frame_type"], "frame_width_mm": g("catalog_frame_width_mm"),
        "lens_width_mm": g("catalog_lens_width_mm"), "bridge_mm": g("catalog_bridge_mm"),
        "temple_length_mm": g("catalog_temple_length_mm"), "size_band": P["frame_size"],
        "price_inr": P["lenskart_price"], "price_basis": "listed_price_basis_unverified",
        "classification": g("classification"), "product_gender": g("product_gender"),
    })
    C = raw.drop_duplicates("customer_id", keep="first")
    pd_b = pd.to_numeric(C["pd_mm"], errors="coerce")
    shoppers = pd.DataFrame({
        "shopper_id": C["customer_id"].astype(str), "face_size": np.nan, "face_width_mm": np.nan,
        "sph_od": C["sph_right"], "sph_os": C["sph_left"], "cyl_od": C["cyl_right"], "cyl_os": C["cyl_left"],
        "axis_od": C["axis_right"], "axis_os": C["axis_left"], "pd_binocular_mm": pd_b,
        "pd_od_mm": np.nan, "pd_os_mm": np.nan, "lens_index": np.nan, "budget_inr": np.nan,
        "face_shape": C["face_shape"] if "face_shape" in C.columns else np.nan,
        "face_proportion": C["face_proportion"] if "face_proportion" in C.columns else np.nan,
    })
    rid = raw["row_id"].astype(str) if "row_id" in raw.columns else pd.Series(range(1, len(raw) + 1)).astype(str)
    purchases = pd.DataFrame({
        "purchase_id": "R" + rid.str.zfill(6), "shopper_id": raw["customer_id"].astype(str),
        "frame_id": raw["product_id"].astype(str), "purchased_at": raw["purchase_date"],
    })
    extra = {"dropped_columns_policy": ODIN_FORBIDDEN,
             "timestamp_granularity": "day (equal-date groups processed together)",
             "owner_filled_gaps": {"shopper_band": "declared live (absent in source)",
                                   "lens_index": f"assumed {cfg.optical.assumed_index} (labelled)",
                                   "pd": "binocular only; PD/2 symmetric assumption (labelled)",
                                   "budget": "absent; live user input only", "split": "chronological 70/15/15"}}
    return _finalise(catalog, shoppers, purchases, cfg, {"flat": _sha(path)}, q, extra)


# ---------------------------------------------------------------------------- Track 2 public folder
# Only these columns are read (memory: events has 4.65M rows; only `order` rows are loaded, via a row filter).
# Anything else in the files is ignored. Demographic / identity columns (name, gender, skin tone, city, state,
# zone, age) are never read.
T2_CATALOG = ["product_id", "model_no", "product_name", "frame_shape", "frame_color", "frame_material", "rim_type",
              "frame_size", "frame_width_mm", "lens_width_mm", "bridge_mm", "temple_length_mm", "price"]
T2_CATALOG_OPTIONAL = ["dims_imputed", "classification", "product_gender", "launch_date"]
T2_SHOPPERS = ["shopper_id", "size_band", "face_width_mm", "sph_right", "sph_left", "cyl_right", "cyl_left",
               "axis_right", "axis_left", "pd_mm"]
T2_SHOPPERS_OPTIONAL = ["pd_right_mm", "pd_left_mm", "face_shape", "face_proportion"]
T2_EVENTS = ["event_id", "ts", "shopper_id", "event_type", "product_id"]
T2_GEOMETRY = ["frame_width_mm", "lens_width_mm", "bridge_mm", "temple_length_mm"]


def _parquet_columns(path: Path, required: list[str], optional: list[str], cfg: Config) -> tuple[list[str], dict]:
    """Return (source columns to read, rename map source->canonical) or raise naming the missing columns."""
    import pyarrow.parquet as pq
    if not path.is_file():
        raise DataSchemaError(f"missing file {path}. Expected the Track 2 public/ folder "
                              f"(catalog.parquet, shoppers.parquet, events.parquet)")
    names = pq.read_schema(path).names
    inv = {src: dst for src, dst in cfg.schema_mapping.items() if src in names}  # official name -> expected name
    have = {inv.get(n, n): n for n in names}
    missing = [c for c in required if c not in have]
    if missing:
        raise DataSchemaError(
            f"{path}: missing required columns {missing}. Found {names[:25]}. "
            f"Fix the export or add a schema_mapping (official_column: expected_column) in the config.")
    want = required + [c for c in optional if c in have]
    return [have[c] for c in want], {have[c]: c for c in want}


def _load_track2(d: Path, cfg: Config) -> Dataset:
    import pyarrow.parquet as pq
    if (d / "public").is_dir():
        d = d / "public"
    files = {}
    cols, ren = _parquet_columns(d / "catalog.parquet", T2_CATALOG, T2_CATALOG_OPTIONAL, cfg)
    cat = pd.read_parquet(d / "catalog.parquet", columns=cols).rename(columns=ren)
    files["catalog"] = _sha(d / "catalog.parquet")
    cols, ren = _parquet_columns(d / "shoppers.parquet", T2_SHOPPERS, T2_SHOPPERS_OPTIONAL, cfg)
    sh = pd.read_parquet(d / "shoppers.parquet", columns=cols).rename(columns=ren)
    files["shoppers"] = _sha(d / "shoppers.parquet")
    cols, ren = _parquet_columns(d / "events.parquet", T2_EVENTS, [], cfg)
    et = ren and next(src for src, dst in ren.items() if dst == "event_type")
    ev = pq.read_table(d / "events.parquet", columns=cols, filters=[(et, "=", "order")]).to_pandas().rename(columns=ren)
    files["events"] = _sha(d / "events.parquet")

    q = []
    geo = {c: pd.to_numeric(cat[c], errors="coerce") for c in T2_GEOMETRY}
    imputed = cat["dims_imputed"].fillna(False).astype(bool) if "dims_imputed" in cat.columns else pd.Series(False, index=cat.index)
    for c in T2_GEOMETRY:  # organiser-imputed or non-positive sizes are guesses: unknown, never used as measured
        bad = imputed | (geo[c] <= 0)
        geo[c] = geo[c].where(~bad)
    for fid in cat.loc[imputed, "product_id"].astype(str):
        q.append({"table": "catalog", "id": fid, "reason": "DIMS_IMPUTED_BY_SOURCE->unknown"})
    g = lambda c: cat[c] if c in cat.columns else np.nan  # noqa: E731
    catalog = pd.DataFrame({
        "frame_id": cat["product_id"].astype(str), "family_id": cat["model_no"], "frame_name": cat["product_name"],
        "shape": cat["frame_shape"], "colour": cat["frame_color"], "material": cat["frame_material"],
        "frame_type": cat["rim_type"], **geo, "size_band": cat["frame_size"],
        "price_inr": cat["price"], "price_basis": "listed_price_basis_unverified",
        "classification": g("classification"), "product_gender": g("product_gender"),
        "launch_date": pd.to_datetime(g("launch_date"), errors="coerce") if "launch_date" in cat.columns else pd.NaT,
    })
    gs = lambda c: sh[c] if c in sh.columns else np.nan  # noqa: E731
    shoppers = pd.DataFrame({
        "shopper_id": sh["shopper_id"].astype(str), "face_size": sh["size_band"],
        "face_width_mm": sh["face_width_mm"], "sph_od": sh["sph_right"], "sph_os": sh["sph_left"],
        "cyl_od": sh["cyl_right"], "cyl_os": sh["cyl_left"], "axis_od": sh["axis_right"], "axis_os": sh["axis_left"],
        "pd_binocular_mm": sh["pd_mm"], "pd_od_mm": gs("pd_right_mm"), "pd_os_mm": gs("pd_left_mm"),
        "lens_index": np.nan, "budget_inr": np.nan,
        "face_shape": gs("face_shape"), "face_proportion": gs("face_proportion"),
    })
    purchases = pd.DataFrame({
        "purchase_id": "O" + ev["event_id"].astype(str), "shopper_id": ev["shopper_id"].astype(str),
        "frame_id": ev["product_id"].astype(str), "purchased_at": ev["ts"],
    })
    extra = {"source": "organiser Track 2 public/ (synthetic shoppers, real catalogue facts): never commit",
             "purchases_from": "events.event_type == 'order' (returns not subtracted)",
             "columns_never_read": ["name", "gender", "skin_tone", "age_years", "age_band", "zone", "city", "state",
                                    "home_store", "brow/eye/nose/philtrum/facial_hair", "add_power"],
             "dims_imputed_set_unknown": int(imputed.sum()),
             "owner_filled_gaps": {"shopper_band": "dataset size_band (organiser: nearest size label to face width)",
                                   "lens_index": f"assumed {cfg.optical.assumed_index} (labelled)",
                                   "budget": "absent; live user input only",
                                   "split": f"{cfg.split.method} {1 - cfg.split.validation_fraction - cfg.split.test_fraction:.0%}"
                                            f"/{cfg.split.validation_fraction:.0%}/{cfg.split.test_fraction:.0%}"}}
    ds = _finalise(catalog, shoppers, purchases, cfg, files, q, extra)
    if cfg.scoring.use_interactions:
        ds.interactions = load_track2_interactions(d, cfg)
        ds.manifest["interactions"] = {"rows": int(len(ds.interactions)), "types": sorted(cfg.scoring.intent_weights),
                                       "use": "prior browsing only; callers cut at the query cutoff"}
    return ds


def load_track2_interactions(d: Path, cfg: Config) -> pd.DataFrame:
    """view / try_on / add_to_cart rows (never orders or returns) for intent_popularity. Only the 4 columns below
    are read. Catalogue-unknown products are dropped. Callers must cut at their own cutoff (past-only)."""
    import pyarrow.parquet as pq
    if (d / "public").is_dir():
        d = d / "public"
    cols, ren = _parquet_columns(d / "events.parquet", ["ts", "shopper_id", "event_type", "product_id"], [], cfg)
    et = next(src for src, dst in ren.items() if dst == "event_type")
    ev = pq.read_table(d / "events.parquet", columns=cols,
                       filters=[(et, "in", sorted(cfg.scoring.intent_weights))]).to_pandas().rename(columns=ren)
    return pd.DataFrame({"shopper_id": ev["shopper_id"].astype(str).astype("category"),
                         "frame_id": ev["product_id"].astype(str).astype("category"),
                         "event_type": ev["event_type"].astype("category"),
                         "ts": pd.to_datetime(ev["ts"], utc=True)})


def load_dataset(data_dir: str | Path, cfg: Config) -> Dataset:
    d = Path(data_dir)
    if not d.is_dir():
        raise DataSchemaError(f"data dir not found: {d}")
    if cfg.adapter == "odin_flat":
        return _load_odin(d, cfg)
    if cfg.adapter == "framewise_normalized":
        return _load_framewise(d, cfg)
    if cfg.adapter == "track2_public":
        return _load_track2(d, cfg)
    raise DataSchemaError(f"unknown adapter {cfg.adapter!r}")
