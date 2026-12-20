"""Smallest single change (combined design §5): one change per offer, exact minimum budget, never touches size or
"Hide", every offer really restores verified frames, applying it goes through the guard."""
from __future__ import annotations

from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.relax import propose_relaxations
from framewise.schemas import Restrictions
from framewise.verify.rank import FrameFact, CatalogSnapshot, passes

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
G = "GUEST-relax01"


def _snap():
    F = lambda i, shape, colour, price, band="m": FrameFact(i, band, shape, colour, "acetate", "full_rim", price, 50.0, 18.0)
    return CatalogSnapshot({f.frame_id: f for f in [
        F("A", "round", "pink", 2199), F("B", "round", "pink", 2399), F("C", "round", "gold", 1999),
        F("D", "square", "pink", 1800), F("E", "square", "pink", 1900), F("G", "round", "pink", 2599),
        F("H", "round", None, 1500), F("L", "round", "pink", 1000, band="l")]})


def test_budget_offer_is_exact_minimum_and_one_change():
    r = Restrictions(locks={"shape": "round", "colour": "pink"}, budget_max=2000)
    res = propose_relaxations(_snap(), "m", r)
    assert res["eligible_now"] == 0
    b = next(o for o in res["offers"] if o["kind"] == "raise_budget")
    assert b["value"] == 2199 and b["delta"] == 199 and b["ops"] == [{"kind": "budget", "value": 2199}]
    one_less = Restrictions(locks=r.locks, budget_max=2198)
    assert all(passes(f, "m", one_less) for f in _snap().facts.values())  # nothing passes at ₹1 less


def test_also_allow_converts_lock_and_keeps_hides():
    r = Restrictions(locks={"shape": "round", "colour": "pink"}, exclusions={"colour": ["gold"]}, budget_max=2000)
    res = propose_relaxations(_snap(), "m", r)
    shape = next(o for o in res["offers"] if o["attribute"] == "shape")
    assert shape["value"] == "square" and shape["eligible_after"] == 2
    assert shape["ops"] == [{"kind": "clear", "attribute": "shape"}, {"kind": "allow", "attribute": "shape", "value": "round"},
                            {"kind": "allow", "attribute": "shape", "value": "square"}]
    # colour: the only pink-free frames under budget are gold (hidden) or unknown -> no colour offer
    assert not any(o["attribute"] == "colour" for o in res["offers"])
    for o in res["offers"]:
        assert all(op["kind"] not in ("size_band", "clear_size_band") for op in o["ops"])
        assert not any(op["kind"] == "clear" and op["attribute"] == "colour" for op in o["ops"])


def test_unknown_value_is_never_offered_and_other_band_never_used():
    r = Restrictions(locks={"colour": "blue"})
    res = propose_relaxations(_snap(), "m", r)
    vals = {o["value"] for o in res["offers"]}
    assert None not in vals
    assert all("L" not in o["example_ids"] for o in res["offers"])  # band l frame never offered


def test_no_offers_when_enough_results():
    assert propose_relaxations(_snap(), "m", Restrictions(), top_k=3)["offers"] == []


def test_blocked_by_counts_single_constraint_blockers():
    r = Restrictions(locks={"shape": "round", "colour": "pink"}, budget_max=2000)
    bb = propose_relaxations(_snap(), "m", r)["blocked_by"]
    assert bb == {"budget": 3, "only:colour": 2, "only:shape": 2}  # budget: A,B,G; colour: C (gold), H (unknown colour); shape: D,E


needs_fixture = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


@pytest.fixture()
def app(ds, cfg, tmp_path):
    from framewise.app import Framewise
    a = Framewise(ds, cfg, str(tmp_path / "s.sqlite3"))
    yield a
    a.close()


def _op(app, sid, op, who=G, confirmed=True):
    rev = app.get_session(who, sid).data["revision"]
    return app.update_preferences(who, sid, op, rev, confirmed)


@needs_fixture
def test_applying_each_offer_through_the_guard_restores_results(app, ds):
    sid = app.create_session(G, G).data["session_id"]
    _op(app, sid, {"kind": "size_band", "value": "medium"})
    cat = ds.catalog[ds.catalog["size_band"] == "medium"]
    shape = cat["shape"].value_counts().index[-1]  # rarest shape
    _op(app, sid, {"kind": "lock", "attribute": "shape", "value": shape})
    _op(app, sid, {"kind": "budget", "value": float(cat["price_inr"].min())})
    before = app.recommend_frames(G, sid)
    sug = app.suggest_relaxations(G, sid)
    assert sug.status.value == "OK" and sug.data["eligible_now"] == len(before.data["frame_ids"]) < 10
    assert sug.data["offers"], sug.data
    for offer in sug.data["offers"]:
        s2 = app.create_session(G, G).data["session_id"]
        for op in [{"kind": "size_band", "value": "medium"}, {"kind": "lock", "attribute": "shape", "value": shape},
                   {"kind": "budget", "value": float(cat["price_inr"].min())}] + offer["ops"]:
            assert _op(app, s2, op).status.value == "OK", (offer["id"], op)
        r = app.recommend_frames(G, s2)
        assert r.status.value == "OK" and r.data["verifier"]["passed"]
        assert len(r.data["frame_ids"]) == min(offer["eligible_after"], 10)


@needs_fixture
def test_suggest_is_read_only_and_owner_scoped(app):
    sid = app.create_session(G, G).data["session_id"]
    _op(app, sid, {"kind": "size_band", "value": "medium"})
    _op(app, sid, {"kind": "budget", "value": 100})
    rev = app.get_session(G, sid).data["revision"]
    assert app.suggest_relaxations("GUEST-other", sid).status.value == "BLOCK"
    assert app.suggest_relaxations(G, sid).status.value == "OK"
    assert app.get_session(G, sid).data["revision"] == rev
