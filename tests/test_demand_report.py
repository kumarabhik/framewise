"""Unmet-demand report (evals/demand_report.py): one primary gap per unmet request by the design's precedence,
validation split only (test split never read), no ids in the output, small groups suppressed."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.evals import demand_report as dr
from framewise.schemas import Restrictions
from framewise.verify.rank import CatalogSnapshot, FrameFact, passes

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


@pytest.fixture(scope="module")
def rep(ds, cfg):
    return dr.build(ds, cfg, k=5)


# ------------------------------------------------------------------ hand-built catalogue
def F(i, band="m", shape="round", colour="black", price=1000.0):
    return FrameFact(f"F{i:02d}", band, shape, colour, "acetate", "full_rim", price, None, None)


class HonestRanker:
    """Shows the first top_k eligible frames (stands in for the popularity ranker)."""
    def __init__(self, snap, drop=0):
        self.snap, self.drop = snap, drop

    def rank(self, band, rx, r, top_k=10):
        ids = [f for f, x in sorted(self.snap.facts.items()) if not passes(x, band, r)][:top_k]
        class R:  # noqa: D401 - minimal RankResult stand-in
            frame_ids = ids[: max(0, len(ids) - self.drop)]
        return R()


def snap_of(facts):
    return CatalogSnapshot({f.frame_id: f for f in facts})


def test_incomplete_request_without_band():
    s = snap_of([F(i) for i in range(12)])
    d = dr.diagnose(s, HonestRanker(s), None, Restrictions(), 10)
    assert d["unmet"] and d["primary"] == "incomplete_request"


def test_met_request_has_no_gap():
    s = snap_of([F(i) for i in range(12)])
    d = dr.diagnose(s, HonestRanker(s), "m", Restrictions(locks={"shape": "round"}), 10)
    assert not d["unmet"] and d["primary"] is None and d["flags"] == []


def test_retrieval_gap_when_ranker_misses_eligible_frames():
    s = snap_of([F(i) for i in range(5)])
    d = dr.diagnose(s, HonestRanker(s, drop=1), "m", Restrictions(locks={"shape": "round"}), 10)
    assert d["primary"] == "retrieval_gap" and d["eligible"] == 5 and d["shown"] == 4


def test_price_gap_when_a_budget_raise_restores_frames():
    s = snap_of([F(i, price=2000.0) for i in range(4)])
    d = dr.diagnose(s, HonestRanker(s), "m", Restrictions(locks={"shape": "round"}, budget_max=1500), 10)
    assert d["shown"] == 0 and d["primary"] == "price_gap"


def test_potential_design_gap_only_when_nothing_matches_at_any_price():
    s = snap_of([F(i, shape="oval") for i in range(12)] + [F(20, band="l", shape="round")])
    d = dr.diagnose(s, HonestRanker(s), "m", Restrictions(locks={"shape": "round"}, budget_max=500), 10)
    assert d["primary"] == "potential_design_gap" and "price_gap" not in d["flags"]


def test_evidence_gap_beats_design_and_price_when_unknown_facts_could_change_the_answer():
    # nothing known matches, but a frame with UNKNOWN colour (and one with unknown band) might
    s = snap_of([F(i, colour="red") for i in range(12)] + [F(30, colour=None), F(31, band=None)])
    d = dr.diagnose(s, HonestRanker(s), "m", Restrictions(locks={"shape": "round", "colour": "black"}), 10)
    assert d["primary"] == "evidence_gap" and "potential_design_gap" not in d["flags"]


def test_unknown_facts_that_cannot_change_the_answer_are_not_an_evidence_gap():
    # 3 known matches + 1 unknown-band frame: still < 10 either way -> not evidence
    s = snap_of([F(i) for i in range(3)] + [F(40, band=None)])
    d = dr.diagnose(s, HonestRanker(s), "m", Restrictions(locks={"shape": "round"}), 10)
    assert d["primary"] == "thin_assortment" and "evidence_gap" not in d["flags"]


def test_unknown_only_ignores_real_failures():
    r = Restrictions(locks={"shape": "round", "colour": "black"})
    assert dr.unknown_only(F(1, colour=None), "m", r)
    assert not dr.unknown_only(F(2, shape="oval", colour=None), "m", r)  # a known failure too
    assert not dr.unknown_only(F(3, band="l", colour=None), "m", r)  # out of band is a known failure
    assert not dr.unknown_only(F(4), "m", r)  # passes: nothing unknown to resolve


def test_wilson_interval():
    lo, hi = dr.wilson(5, 10)
    assert 0.23 < lo < 0.24 and 0.76 < hi < 0.77
    assert dr.wilson(0, 0) == (None, None)


# ------------------------------------------------------------------ the report on the fixture
def test_every_unmet_request_has_exactly_one_primary_by_precedence(rep):
    for kind, t in rep["totals"].items():
        assert sum(t["primary"].values()) == t["unmet"], kind
        assert t["primary"]["stock_gap"] == 0  # UNCHECKED: stock unknown
        assert t["zero_results"] <= t["unmet"] <= t["requests"]
    for g in rep["groups_reported"]:
        assert sum(g["primary"].values()) == g["unmet"]
        assert set(g["primary"]) <= set(dr.PRECEDENCE)
    assert "not a sales forecast" in rep["label"] and rep["split"] == "validation"


def test_small_groups_are_suppressed(rep, ds, cfg):
    assert all(g["support_shoppers"] >= 5 for g in rep["groups_reported"])
    total = sum(t["requests"] for t in rep["totals"].values())
    shown = sum(g["comparable"] for g in rep["groups_reported"])
    assert shown + rep["suppressed_lt_k"]["requests"] <= total
    huge = dr.build(ds, cfg, k=10_000)
    assert huge["groups_reported"] == [] and huge["suppressed_lt_k"]["requests"] == total


def test_no_shopper_or_frame_ids_in_output(rep, ds):
    text = json.dumps(rep) + dr.to_markdown(rep, max_rows=10_000)
    ids = set(ds.shoppers["shopper_id"].astype(str)) | set(ds.catalog["frame_id"].astype(str))
    leaked = [i for i in ids if i in text]
    assert leaked == []


def test_only_the_validation_split_is_used(ds, cfg, rep):
    with pytest.raises(ValueError):
        dr.requests_for(ds, cfg, split="test")
    scrambled = copy.copy(ds)
    p = ds.purchases.copy()
    test_rows = p["split"] == "test"
    p.loc[test_rows, "frame_id"] = p.loc[test_rows, "frame_id"].sample(frac=1.0, random_state=1).to_numpy()
    p.loc[test_rows, "shopper_id"] = "SCRAMBLED"
    scrambled.purchases = p
    again = dr.build(scrambled, cfg, k=5)
    strip = lambda x: {k: v for k, v in x.items() if k != "wall_s"}
    assert strip(again) == strip(rep)


def test_deterministic(ds, cfg, rep):
    strip = lambda x: {k: v for k, v in x.items() if k != "wall_s"}
    assert strip(dr.build(ds, cfg, k=5)) == strip(rep)
