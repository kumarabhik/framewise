"""L1 + L2: pairwise in-session learner and the multi-round SIMULATED evaluation."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from framewise.learning.features import MAX_FEATURES, FrameEncoder
from framewise.learning.pairwise import CLIP, PairwiseLearner, WinnerMinusLoser, pairs_from_events

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"

CAT = pd.DataFrame({
    "frame_id": ["F1", "F2", "F3", "F4", "F5"],
    "shape": ["round", "round", "square", "square", None],
    "colour": ["black", "gold", "black", "gold", "black"],
    "material": ["acetate", "metal", "acetate", "metal", "acetate"],
    "frame_type": ["full_rim"] * 5,
    "price_inr": [999, 1999, 2999, 1499, 999],
    "frame_width_mm": [130, 135, 140, 145, np.nan],
})


@pytest.fixture()
def enc():
    return FrameEncoder.fit(CAT)


def test_encoder_is_small_named_and_unknown_is_zero(enc):
    assert len(enc.names) <= MAX_FEATURES and "shape=round" in enc.names and "width_z" in enc.names
    x5 = dict(zip(enc.names, enc.x("F5")))
    assert all(v == 0 for k, v in x5.items() if k.startswith("shape="))       # unknown shape: no advantage
    assert x5["width_z"] == 0 and not enc.x("NOPE").any()


def test_neutral_prior_scores_half_and_does_not_reorder(enc):
    L = PairwiseLearner(enc)
    assert L.scores(["F1", "F2", "F3"]) == [0.5, 0.5, 0.5] and not L.theta.any()


def test_update_follows_the_rule(enc):
    L = PairwiseLearner(enc)
    L.prefer("F1", "F4")
    d = enc.x("F1") - enc.x("F4")
    h = 1.0 + 0.25 * d * d                      # p = 0.5 at theta = 0
    assert np.allclose(L.theta, 0.5 * 0.5 * d / h)
    assert np.allclose(L.h, h)
    s = dict(zip(["F1", "F3", "F4"], L.scores(["F1", "F3", "F4"])))
    assert s["F1"] > 0.5 > s["F4"]


def test_theta_is_clipped(enc):
    L = PairwiseLearner(enc, eta=1.0)
    for _ in range(500):
        L.prefer("F1", "F4")
    assert np.max(np.abs(L.theta)) <= CLIP + 1e-12


def test_both_is_no_vote_and_neither_dismisses_for_session_only(enc):
    L = PairwiseLearner(enc)
    L.both("F1", "F2")
    assert not L.theta.any() and L.votes == 0
    L.neither("F3", "F4")
    assert L.dismissed == {"F3", "F4"} and not L.theta.any()
    assert PairwiseLearner(enc).dismissed == set()                            # nothing carries to a new session


def test_undo_replays_retained_events_exactly(enc):
    a = PairwiseLearner(enc)
    a.prefer("F1", "F4"); a.neither("F2", "F3"); a.prefer("F3", "F2")
    b = PairwiseLearner(enc)
    b.prefer("F1", "F4"); b.neither("F2", "F3")
    assert a.undo() == ("prefer", "F3", "F2")
    assert np.array_equal(a.theta, b.theta) and np.array_equal(a.h, b.h) and a.dismissed == b.dismissed
    a.undo()
    assert a.dismissed == set()                                               # undoing "neither" restores frames
    a.undo(); assert a.undo() is None and not a.theta.any()


@pytest.mark.parametrize("bad", [("vote", "F1", "F2"), ("prefer", "F1", "F1")])
def test_bad_choices_rejected(enc, bad):
    with pytest.raises(ValueError):
        PairwiseLearner(enc).choose(*bad)


@pytest.mark.parametrize("kw", [{"eta": 0}, {"eta": 1.5}, {"clip": 0}, {"prior_precision": 0}])
def test_bad_hyperparameters_rejected(enc, kw):
    with pytest.raises(ValueError):
        PairwiseLearner(enc, **kw)


def test_pairs_only_explicit_and_shown():
    shown = ["A", "B", "C", "D"]
    ev = [("like", "A"), ("click", "B"), ("dislike", "C"), ("click", "C"), ("like", "Z"), ("dislike", "Q")]
    p = pairs_from_events(ev, shown)
    assert set(p) == {("A", "C"), ("B", "C"), ("A", "B")}                   # D (no reaction) is never a loser
    assert pairs_from_events([("click", "A")], shown) == []


def test_wml_neutral_without_votes(enc):
    assert WinnerMinusLoser(enc).scores(["F1", "F2"]) == [0.5, 0.5]


# ---------------------------------------------------------------- session view integration (fixture)
needs_fixture = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def fx():
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    return load_dataset(DATA, cfg), cfg


@needs_fixture
def test_session_view_stays_in_eligible_set_and_neither_removes(fx, monkeypatch):
    from framewise.feedback import ATTRS, session_rank
    from framewise.rank.personalized import PersonalizedRanker
    from framewise.schemas import Restrictions
    from framewise.verify.rank import CatalogSnapshot, verify_top10
    monkeypatch.setenv("ENABLE_LIVE_FEEDBACK", "1")
    ds, cfg = fx
    chal = PersonalizedRanker(ds.catalog, cfg).fit(ds.history_before("validation"), ds.shoppers)
    attrs = ds.catalog.set_index("frame_id")[list(ATTRS)].to_dict("index")
    enc = FrameEncoder.fit(ds.catalog)
    r = Restrictions(exclusions={"colour": ["black"]})
    base, _, _ = session_rank(chal, "SYN00001", "medium", r, [], attrs)
    L = PairwiseLearner(enc)
    L.prefer(base[-1], base[0]); L.prefer(base[-2], base[1]); L.neither(base[2], base[3])
    ids, _, _ = session_rank(chal, "SYN00001", "medium", r, [], attrs, session_fn=L.scores, dismissed=L.dismissed)
    pool = set(chal.ids[chal.eligible_mask("medium", r)])
    assert set(ids) <= pool and len(ids) == len(set(ids)) == 10
    assert not ({base[2], base[3]} & set(ids)) and ids != base
    assert verify_top10(ids, "medium", r, CatalogSnapshot.from_dataframe(ds.catalog)).passed
    neutral, _, _ = session_rank(chal, "SYN00001", "medium", r, [], attrs, session_fn=PairwiseLearner(enc).scores)
    assert neutral == base                                                    # neutral prior: identical order


@needs_fixture
def test_session_learner_ignored_when_live_feedback_flag_off(fx, monkeypatch):
    from framewise.feedback import ATTRS, session_rank
    from framewise.rank.personalized import PersonalizedRanker
    monkeypatch.setenv("ENABLE_LIVE_FEEDBACK", "0")
    ds, cfg = fx
    chal = PersonalizedRanker(ds.catalog, cfg).fit(ds.history_before("validation"), ds.shoppers)
    attrs = ds.catalog.set_index("frame_id")[list(ATTRS)].to_dict("index")
    base, _, comps = session_rank(chal, "SYN00001", "medium", None, [], attrs)
    ids, _, comps2 = session_rank(chal, "SYN00001", "medium", None, [], attrs, session_fn=lambda ids: [1.0] * len(ids))
    assert ids == base and "session" not in comps2


@needs_fixture
def test_experiment_rejects_unknown_learner(fx, tmp_path):
    from framewise.app import Framewise
    from framewise.experiment import Experiment
    ds, cfg = fx
    app = Framewise(ds, cfg, str(tmp_path / "x.sqlite3"))
    try:
        with pytest.raises(ValueError):
            Experiment(app, session_learner="online_rl")
    finally:
        app.close()


@pytest.fixture(scope="module")
def sim(fx):
    from framewise.learning import simulate as S
    ds, cfg = fx
    return S.evaluate(ds, cfg, n=40, seed=11, rounds=3)


@needs_fixture
def test_simulation_is_labelled_and_verified(sim):
    assert sim["label"] == "SIMULATED" and "no real-world uplift" in sim["note"]
    assert sim["dataset"]["history"] == "train split only" and len(sim["features"]) <= 24
    for by_m in sim["curve"].values():
        for rows in by_m.values():
            assert len(rows) == 4
            for c in rows:
                assert c["verifier_pass_rate"] == 1.0 and c["all_eligible"] and c["all_distinct_full"]


@needs_fixture
def test_round0_identical_and_signal_beats_taste_blind_control(sim):
    for by_m in sim["curve"].values():
        r0 = {m: rows[0]["taste_match_at10"] for m, rows in by_m.items()}
        assert len(set(r0.values())) == 1                                     # same starting list for all methods
    big = sim["curve"]["0.5"]
    assert big["pairwise"][-1]["delta_vs_round0"] > big["control"][-1]["delta_vs_round0"]
    assert big["pairwise"][-1]["overlap_with_official"] < 1.0


@needs_fixture
def test_simulation_deterministic(fx, sim):
    from framewise.learning import simulate as S
    ds, cfg = fx
    again = S.evaluate(ds, cfg, n=40, seed=11, rounds=3)
    assert again["curve"] == sim["curve"] and again["paired"] == sim["paired"]


@needs_fixture
def test_simulation_rejects_out_of_bound_weight(fx):
    from framewise.learning import simulate as S
    ds, cfg = fx
    with pytest.raises(ValueError):
        S.evaluate(ds, cfg, n=5, weights=(0.9,))
