"""Budget context (§9.17): declared budget with provenance, soft past-only suggestion, guarded confirm/modify/remove,
owner-scoped persistence across sessions, 'Not specified' display, identical hard budget in both A/B arms."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

from framewise.budget import budget_context, declared_budget, past_prices, soft_price_order, suggested_range
from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.experiment import Experiment, bucket

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


@pytest.fixture()
def app(ds, cfg, tmp_path):
    from framewise.app import Framewise
    a = Framewise(ds, cfg, str(tmp_path / "b.sqlite3"))
    yield a
    a.close()


def _price(ds):
    return ds.catalog.set_index("frame_id")["price_inr"].to_dict()


def _set(app, actor, sid, op):
    rev = app.get_session(actor, sid).data["revision"]
    return app.update_preferences(actor, sid, op, rev, True)


# ---------------- pure helpers ----------------
@pytest.mark.parametrize("v", [None, float("nan"), 0, -5, "abc", float("inf")])
def test_declared_budget_rejects_missing_or_invalid(v):
    assert declared_budget({"budget_inr": v}) is None


def test_declared_budget_keeps_provenance():
    d = declared_budget({"budget_inr": 2500})
    assert d == {"value": 2500.0, "provenance": "dataset_record:shoppers.budget_inr", "status": "DECLARED_UNCONFIRMED"}


@pytest.mark.parametrize("prices", [[], None, [float("nan")], [0, -100]])
def test_suggested_range_missing_prices_gives_none(prices):
    assert suggested_range(prices) is None


def test_suggested_range_is_soft_and_bounded():
    r = suggested_range([1000, 2000, 3000, float("nan"), -1])
    assert (r["low"], r["high"], r["median"], r["n"], r["status"]) == (1500.0, 2500.0, 2000.0, 3, "SUGGESTED_SOFT")
    assert r["suggested_cap"] == 2500.0


def test_context_display_never_says_no_limit():
    assert budget_context(None, [], None, None)["display"] == "Not specified"
    c = budget_context({"budget_inr": None}, [1200.0], None, None)
    assert c["display"] == "Not specified" and c["enforced"] is False and c["suggested"]["n"] == 1


def test_soft_order_keeps_same_set():
    ids, price = ["a", "b", "c", "d"], {"a": 5000, "b": 1500, "c": None, "d": 1800}
    out = soft_price_order(ids, price, {"low": 1000, "high": 2000})
    assert out == ["b", "d", "a", "c"] and sorted(out) == sorted(ids)
    assert soft_price_order(ids, price, None) == ids


def test_past_prices_are_train_split_and_before_session_only(ds):
    """Counterfactual leakage check: poisoning validation/test/future rows must not change the suggestion."""
    sid = ds.purchases[ds.purchases.split == "train"].shopper_id.value_counts().index[0]
    as_of = datetime(2026, 12, 19, tzinfo=timezone.utc)
    base = past_prices(ds.purchases, ds.catalog, sid, as_of)
    assert base
    poisoned = ds.purchases.copy()
    later = poisoned.split != "train"
    poisoned.loc[later, "frame_id"] = ds.catalog.sort_values("price_inr").frame_id.iloc[-1]
    poisoned.loc[later, "shopper_id"] = sid
    assert past_prices(poisoned, ds.catalog, sid, as_of) == base
    first_ts = ds.purchases[(ds.purchases.shopper_id == sid)].purchased_at.min()
    assert past_prices(ds.purchases, ds.catalog, sid, first_ts.to_pydatetime()) == []  # strictly before


# ---------------- skills ----------------
def test_returning_shopper_sees_declared_budget_unenforced(app):
    sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
    d = app.get_session("SYN00001", sid).data
    bc = d["budget_context"]
    assert d["budget"] is None and bc["display"] == "Not specified" and bc["enforced"] is False
    assert bc["declared"]["value"] == 2500.0 and bc["declared"]["status"] == "DECLARED_UNCONFIRMED"


def test_new_shopper_not_specified(app):
    sid = app.create_session("GUEST_x1", "GUEST_x1").data["session_id"]
    bc = app.get_session("GUEST_x1", sid).data["budget_context"]
    assert bc["display"] == "Not specified" and bc["declared"] is None and bc["suggested"] is None


@pytest.mark.parametrize("bad", [-1, 0, "abc", float("nan"), float("inf"), None])
def test_invalid_budget_blocked_nothing_written(app, bad):
    sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
    before = app.repo.one("SELECT COUNT(*) n FROM preference_event")["n"]
    r = _set(app, "SYN00001", sid, {"kind": "budget", "value": bad})
    assert r.status.value == "BLOCK" and "INVALID_BUDGET" in r.reasons
    assert app.repo.one("SELECT COUNT(*) n FROM preference_event")["n"] == before
    assert app.get_session("SYN00001", sid).data["budget"] is None


def test_confirmed_budget_persists_updates_and_removes_across_sessions(app, ds):
    s1 = app.create_session("SYN00001", "SYN00001").data["session_id"]
    assert _set(app, "SYN00001", s1, {"kind": "budget", "value": 3000}).status.value == "OK"
    s2 = app.create_session("SYN00001", "SYN00001").data["session_id"]
    d2 = app.get_session("SYN00001", s2).data
    assert d2["budget"] == 3000.0 and d2["budget_source"] == "confirmed_previous_session"
    assert d2["budget_context"]["display"] == "₹3,000"
    rec = app.recommend_frames("SYN00001", s2)
    price = _price(ds)
    assert rec.status.value in ("OK", "NO_MATCH") and all(price[f] <= 3000 for f in rec.data["frame_ids"])
    rev1 = app.get_session("SYN00001", s1).data["revision"]
    assert _set(app, "SYN00001", s2, {"kind": "budget", "value": 2000}).status.value == "OK"
    assert app.get_session("SYN00001", s1).data["revision"] == rev1 + 1  # other tab goes stale
    assert app.get_session("SYN00001", s1).data["budget"] == 2000.0
    assert _set(app, "SYN00001", s2, {"kind": "clear_budget"}).status.value == "OK"
    s3 = app.create_session("SYN00001", "SYN00001").data["session_id"]
    d3 = app.get_session("SYN00001", s3).data
    assert d3["budget"] is None and d3["budget_context"]["display"] == "Not specified"


def test_budget_cross_user_isolation(app):
    s1 = app.create_session("SYN00001", "SYN00001").data["session_id"]
    assert _set(app, "SYN00001", s1, {"kind": "budget", "value": 1500}).status.value == "OK"
    rev = app.get_session("SYN00001", s1).data["revision"]
    r = app.update_preferences("SYN00002", s1, {"kind": "budget", "value": 99999}, rev, True)
    assert r.status.value == "BLOCK" and r.reasons == ["NOT_OWNER"]
    assert app.get_session("SYN00002", s1).status.value == "BLOCK"
    s2 = app.create_session("SYN00002", "SYN00002").data["session_id"]
    assert app.get_session("SYN00002", s2).data["budget"] is None  # another shopper's budget never leaks
    assert app.get_session("SYN00001", s1).data["budget"] == 1500.0


def test_both_arms_enforce_same_confirmed_budget_only_b_uses_inferred(app, ds):
    e = Experiment(app)
    price = _price(ds)
    tr = ds.purchases[ds.purchases.split == "train"].shopper_id.value_counts()
    pick = {}
    for s, n in tr.items():
        if n >= 3 and bucket(s) not in pick and ds.shopper_band(s):
            pick[bucket(s)] = s
        if len(pick) == 2:
            break
    for arm, s in pick.items():
        sid = app.create_session(s, s).data["session_id"]
        assert _set(app, s, sid, {"kind": "budget", "value": 2500}).status.value == "OK"
        r = e.recommend(s, sid)
        assert r["status"] == "OK" and r["variant"] == arm and r["budget_max_applied"] == 2500.0
        assert all(price[f] <= 2500 for f in r["frame_ids"])
        if arm == "A":
            assert r["soft_spending_range"] is None
            assert r["frame_ids"] == app.models["global_popularity"].rank(
                app.get_session(s, sid).data["band"], "x", app._restrictions(app._state(s, sid))).frame_ids
        else:
            assert r["soft_spending_range"] is not None and r["soft_spending_range"]["status"] == "SUGGESTED_SOFT"
