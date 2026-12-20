"""LANE B N4: the intent_popularity audit catches leaks (mutants) and passes the real model.

Runs on the synthetic fixture with synthetic browsing so it is fast and needs no restricted data. The Track 2
numbers come from `python -m framewise.evals.intent_audit` (docs/agent_b/INTENT_AUDIT.md).
"""
from __future__ import annotations

import copy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from framewise.config import load_config
from framewise.data.adapter import Dataset, load_dataset
from framewise.evals import intent_audit as A
from framewise.rank.intent import IntentPopularity

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


def _browsing(ds, seed=7):
    """Synthetic log: half of the validation buyers viewed/carted their target before the cutoff; everyone gets
    a cart of the target at order time (future); plus random pre- and post-cutoff views."""
    rng = np.random.default_rng(seed)
    q = ds.split_purchases("validation").reset_index(drop=True)
    cut = ds.split_start("validation")
    ids = ds.catalog["frame_id"].astype(str).to_numpy()
    rows = []
    for i, r in enumerate(q.itertuples(index=False)):
        if i % 2 == 0:
            rows.append((r.shopper_id, r.frame_id, "view", cut - pd.Timedelta(days=int(rng.integers(1, 90)))))
        if i % 3 == 0:
            rows.append((r.shopper_id, r.frame_id, "add_to_cart", cut - pd.Timedelta(hours=2)))
        rows.append((r.shopper_id, r.frame_id, "add_to_cart", pd.Timestamp(r.purchased_at) - pd.Timedelta(minutes=5)))
        rows.append((r.shopper_id, rng.choice(ids), "view", cut + pd.Timedelta(days=int(rng.integers(0, 20)))))
    for s in ds.shoppers["shopper_id"].astype(str).to_numpy()[:400]:
        rows.append((s, rng.choice(ids), "try_on", cut - pd.Timedelta(days=int(rng.integers(1, 200)))))
    ev = pd.DataFrame(rows, columns=["shopper_id", "frame_id", "event_type", "ts"])
    ev["ts"] = pd.to_datetime(ev["ts"], utc=True)
    return ev


@pytest.fixture(scope="module")
def ds(cfg):
    d = load_dataset(DATA, cfg)
    d.interactions = _browsing(d)
    return d


class NoCutoff(IntentPopularity):
    """Mutant: the past-only filter removed (every event counts)."""
    def fit(self, hist, shoppers, interactions=None, cutoff=None):
        return super().fit(hist, shoppers, interactions, None)


class InclusiveCutoff(IntentPopularity):
    """Mutant: `<` became `<=` (events exactly at the cutoff leak in)."""
    def fit(self, hist, shoppers, interactions=None, cutoff=None):
        return super().fit(hist, shoppers, interactions, None if cutoff is None else cutoff + pd.Timedelta(1, "ns"))


class TouchesNonBrowsers(IntentPopularity):
    """Mutant: shoppers without browsing no longer get exactly the champion's list."""
    def scores_for(self, shopper_id):
        s = super().scores_for(shopper_id)
        if str(shopper_id) not in self.intent:
            s = s + 1e-3 * np.random.default_rng(abs(hash(str(shopper_id))) % 2**32).random(len(s))
        return s


def _val_shoppers(ds):
    return ds.split_purchases("validation")["shopper_id"].astype(str).tolist()


# ---------- the real model passes ----------

def test_real_model_event_scramble_is_byte_identical_on_both_splits(ds, cfg):
    q = ds.split_purchases("validation").reset_index(drop=True)
    v = A.event_scramble(ds, cfg, "validation", _val_shoppers(ds), q)
    assert v["passed"] and v["events_at_or_after_cutoff"] > 0
    assert set(v["variants"]) == {"delete_future", "permute_future", "inject_carts_at_and_after_cutoff",
                                  "cart_exactly_at_cutoff"}
    assert all(c["byte_identical"] and c["rows_changed"] == 0 for c in v["variants"].values())
    assert v["positive_control_cart_1s_before_cutoff"]["has_power"]
    t = A.event_scramble(ds, cfg, "test", A.browsing_shoppers(ds.interactions)[:300], None)
    assert t["passed"]


def test_real_model_label_scramble_leaves_lists_unchanged(ds, cfg):
    for split, shoppers in (("validation", _val_shoppers(ds)), ("test", A.browsing_shoppers(ds.interactions)[:300])):
        r = A.label_scramble(ds, cfg, split, shoppers)
        assert r["passed"] and r["rows_permuted"] > 0


def test_label_scramble_keeps_earlier_splits_as_history(ds, cfg):
    """For the test split, validation purchases are legitimate history: only test rows may be permuted."""
    n_test = int((ds.purchases["split"] == "test").sum())
    n_later = int(ds.purchases["split"].isin(["validation", "test"]).sum())
    assert A.label_scramble(ds, cfg, "test", A.browsing_shoppers(ds.interactions)[:50])["rows_permuted"] == n_test
    assert A.label_scramble(ds, cfg, "validation", _val_shoppers(ds)[:50])["rows_permuted"] == n_later


# ---------- mutants are caught ----------

def test_mutation_no_cutoff_is_caught(ds, cfg):
    q = ds.split_purchases("validation").reset_index(drop=True)
    v = A.event_scramble(ds, cfg, "validation", _val_shoppers(ds), q, cls=NoCutoff)
    assert not v["passed"]
    assert v["variants"]["delete_future"]["rows_changed"] > 0
    assert v["variants"]["inject_carts_at_and_after_cutoff"]["rows_changed"] > 0


def test_mutation_inclusive_cutoff_is_caught_by_the_edge_check(ds, cfg):
    q = ds.split_purchases("validation").reset_index(drop=True)
    v = A.event_scramble(ds, cfg, "validation", _val_shoppers(ds), q, cls=InclusiveCutoff)
    assert not v["passed"]
    assert v["variants"]["cart_exactly_at_cutoff"]["rows_changed"] > 0
    # the edge check alone: on a log with no event exactly at the cutoff, deleting the future changes nothing
    d2 = copy.copy(ds)
    d2.interactions = ds.interactions[ds.interactions["ts"] != ds.split_start("validation")]
    v2 = A.event_scramble(d2, cfg, "validation", _val_shoppers(ds), q, cls=InclusiveCutoff)
    assert v2["variants"]["delete_future"]["rows_changed"] == 0
    assert v2["variants"]["cart_exactly_at_cutoff"]["rows_changed"] > 0 and not v2["passed"]


def test_mutation_history_reading_future_labels_is_caught(ds, cfg, monkeypatch):
    monkeypatch.setattr(Dataset, "history_before", lambda self, split: self.purchases)
    r = A.label_scramble(ds, cfg, "validation", _val_shoppers(ds))
    assert not r["passed"] and r["variants"]["resample"]["rows_changed"] > 0
    # a pure permutation keeps every frame's purchase count, so it cannot see a leak through popularity alone
    assert r["variants"]["permute"]["rows_changed"] == 0


def test_mutation_touching_non_browsers_fails_fairness(ds, cfg):
    r = A.run(ds, cfg, reps=50, cls=TouchesNonBrowsers, parts=("probe",))
    assert r["fairness"]["not_browsed"]["lists_different"] > 0 and not r["all_invariants_passed"]


# ---------- probe, fairness, robustness on the real model ----------

def test_probe_and_fairness_on_real_model(ds, cfg):
    r = A.run(ds, cfg, reps=50, parts=("probe", "robust"))
    f, lp = r["fairness"], r["leak_probe"]
    assert f["not_browsed"]["lists_different"] == 0 and f["not_browsed"]["champion"] == f["not_browsed"]["intent"]
    assert r["all_invariants_passed"]
    # a gain can only come from a browsed target: lifting browsed frames cannot pull an unbrowsed one up
    assert lp["gained"] > 0 and lp["gained_with_target_browsed_before_cutoff"] == lp["gained"]
    assert sum(lp["gained_by_last_browse_to_cutoff"].values()) == lp["gained"]
    # the synthetic carts 2 h before the cutoff show up in the near-cutoff bins
    assert lp["gained_within_N_hours_of_cutoff"]["6h"] > 0
    assert set(r["embargo"]) == {f"{n}h" for n in A.EMBARGO_H}
    assert set(r["robustness"]) == {g[0] for g in A.GRID}
    assert r["robustness"]["frozen"]["hit_at_10"] == r["validation_reproduction"]["intent"]
    # no ids in the report
    blob = repr({k: v for k, v in r.items()})
    assert not any(s in blob for s in _val_shoppers(ds)[:200])


def test_bins_and_quantiles_are_pure():
    v = np.array([0.5, 2, 30, 100, 5000])
    b = A._bins(v, [1, 24, 72], "h")
    assert b == {"<=1h": 1, "<=24h": 1, "<=72h": 1, ">72h": 2}
    assert A._q(np.array([])) is None and A._q(np.arange(101.0))["p50"] == 50.0
