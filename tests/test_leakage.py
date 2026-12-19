"""Counterfactual leakage tests (fixture only). Each mutates data the model must NOT see and asserts that
query-time features / rankings are unchanged. Stronger than a 'past-only' code comment."""
from __future__ import annotations

import copy
from pathlib import Path

import numpy as np
import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.rank.popularity import ConditionalPopularity, GlobalPopularity

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")
MODELS = (GlobalPopularity, ConditionalPopularity)


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


def _ranks(model_cls, ds, cfg, hist, queries):
    m = model_cls(ds.catalog, cfg).fit(hist, ds.shoppers)
    return [tuple(m.rank(ds.shopper_band(s), ds.shopper_rx_group(s)).frame_ids) for s in queries]


def _with_purchases(ds, purchases):
    d = copy.copy(ds)
    d.purchases = purchases
    return d


def _poison_future(ds, split="validation"):
    """Replace every label at/after the split with one SKU: a maximal, obvious future signal."""
    p = ds.purchases.copy()
    fut = p["split"].isin(["validation", "test"] if split == "validation" else ["test"])
    p.loc[fut, "frame_id"] = ds.catalog["frame_id"].iloc[-1]
    return _with_purchases(ds, p)


def _sample_queries(ds, n=60):
    return list(ds.split_purchases("validation")["shopper_id"].drop_duplicates().iloc[:n])


# Test 1 — future perturbation (popularity models)
@pytest.mark.parametrize("model_cls", MODELS)
def test_future_perturbation_rankings_identical(ds, cfg, model_cls):
    q = _sample_queries(ds)
    bad = _poison_future(ds)
    assert bad.history_before("validation").equals(ds.history_before("validation"))
    assert _ranks(model_cls, ds, cfg, ds.history_before("validation"), q) == \
        _ranks(model_cls, bad, cfg, bad.history_before("validation"), q)


# Test 2 — target mutation: changing the label changes only the evaluation, never the ranking
@pytest.mark.parametrize("model_cls", MODELS)
def test_target_mutation_rankings_identical(ds, cfg, model_cls):
    q = _sample_queries(ds)
    mutated = ds.purchases.copy()
    val = mutated["split"] == "validation"
    mutated.loc[val, "frame_id"] = np.roll(mutated.loc[val, "frame_id"].to_numpy(), 7)
    bad = _with_purchases(ds, mutated)
    assert _ranks(model_cls, ds, cfg, ds.history_before("validation"), q) == \
        _ranks(model_cls, bad, cfg, bad.history_before("validation"), q)


# Test 3 — same-day / row-order permutation: CSV order must not matter
@pytest.mark.parametrize("model_cls", MODELS)
def test_row_permutation_rankings_identical(ds, cfg, model_cls):
    q = _sample_queries(ds)
    h = ds.history_before("validation")
    shuffled = h.sample(frac=1.0, random_state=7)
    assert _ranks(model_cls, ds, cfg, h, q) == _ranks(model_cls, ds, cfg, shuffled, q)


# Test 4 — prefix equivalence: full data + cutoff == physically truncated prefix
@pytest.mark.parametrize("model_cls", MODELS)
def test_prefix_equivalence(ds, cfg, model_cls):
    q = _sample_queries(ds)
    cutoff = ds.split_purchases("validation")["purchased_at"].min()
    prefix = ds.purchases[ds.purchases["purchased_at"] < cutoff]
    assert set(prefix.index) == set(ds.history_before("validation").index)
    assert _ranks(model_cls, ds, cfg, ds.history_before("validation"), q) == _ranks(model_cls, ds, cfg, prefix, q)


# LightGBM query-time feature state: future poison and row order must not change the feature matrix
def test_lightgbm_feature_state_ignores_future_and_order(ds, cfg):
    lgb = pytest.importorskip("framewise.rank.lightgbm_ranker")
    q = _sample_queries(ds, 25)
    h = ds.history_before("validation")
    base = lgb.frozen_state(ds, cfg, h)
    bad = _poison_future(ds)
    poisoned = lgb.frozen_state(bad, cfg, bad.history_before("validation"))
    shuffled = lgb.frozen_state(ds, cfg, h.sample(frac=1.0, random_state=3))
    for s in q:
        m = base.matrix(s)
        assert np.allclose(m, poisoned.matrix(s), equal_nan=True)
        assert np.allclose(m, shuffled.matrix(s), equal_nan=True)


def test_shopper_profile_has_no_purchase_derived_columns(ds):
    """The served shopper profile must not carry target/purchase fields."""
    banned = {"frame_id", "purchased_at", "price_inr", "split", "family_id"}
    assert not banned & set(ds.shoppers.columns)
