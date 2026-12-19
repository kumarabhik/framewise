"""Personalized challenger contract (fixture only)."""
from __future__ import annotations

from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.rank.personalized import PersonalizedRanker
from framewise.rank.popularity import GlobalPopularity
from framewise.schemas import Restrictions

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def setup():
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    ds = load_dataset(DATA, cfg)
    h = ds.history_before("validation").head(400)  # small history keeps the fit fast
    return cfg, ds, GlobalPopularity(ds.catalog, cfg).fit(h, ds.shoppers), PersonalizedRanker(ds.catalog, cfg).fit(h, ds.shoppers), h


def test_no_signals_equals_champion_exactly(setup):
    cfg, ds, g, p, h = setup
    assert p.rank_for("NEW_GUEST", "medium").frame_ids == g.rank("medium", "x").frame_ids


def test_hard_constraints_enforced_before_scoring(setup):
    cfg, ds, g, p, h = setup
    r = Restrictions(locks={"colour": "black"}, budget_max=2500)
    sid = h["shopper_id"].iloc[0]
    out = p.rank_for(sid, "medium", r, soft_prefs={"shape": "round"}, preferred_width_mm=135)
    cat = ds.catalog.set_index("frame_id")
    assert out.frame_ids and all(cat.loc[f, "colour"] == "black" and cat.loc[f, "price_inr"] <= 2500
                                 and cat.loc[f, "size_band"] == "medium" for f in out.frame_ids)


def test_missing_signals_redistribute_not_penalise(setup):
    cfg, ds, g, p, h = setup
    sid = h["shopper_id"].iloc[0]
    out = p.rank_for(sid, "medium")
    assert out.reasons["_components"] == ["history", "pop"]  # explicit absent -> weight redistributed
    assert all(0 <= s <= 1 + 1e-9 for s in out.scores)


def test_explicit_soft_preference_moves_matching_frames_up(setup):
    cfg, ds, g, p, h = setup
    base = p.rank_for("NEW_GUEST", "medium").frame_ids
    pref = p.rank_for("NEW_GUEST", "medium", soft_prefs={"shape": "round"}).frame_ids
    cat = ds.catalog.set_index("frame_id")
    assert sum(cat.loc[f, "shape"] == "round" for f in pref) >= sum(cat.loc[f, "shape"] == "round" for f in base)


def test_challenger_eval_refuses_final_test(setup):
    cfg, ds, *_ = setup
    from framewise.evals.personalized_eval import compare
    with pytest.raises(ValueError):
        compare(ds, cfg, split="test")
