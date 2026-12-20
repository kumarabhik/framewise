"""B5: offline feedback re-rank evaluation (SIMULATED clicks). The official recommend_frames output never moves."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.evals import feedback_eval as fe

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
def res(ds, cfg):
    return fe.evaluate(ds, cfg, n=40, seed=7)


@pytest.mark.parametrize("w", [{"pop": 0.6, "history": 0.25, "session": 0.6}, {"pop": -0.1, "session": 0.1},
                               {"pop": 1.5}, {"pop": 0.0, "history": 0.0, "session": 0.0}, {"pop": float("nan")},
                               {"pop": True}, {"pop": "0.5"}])
def test_weights_are_bounded(w):
    with pytest.raises(ValueError):
        fe.check_weights(w)


@pytest.mark.parametrize("s", fe.WEIGHT_GRID)
def test_grid_weights_sum_to_one_and_keep_ratio(s):
    w = fe.weights_for(s)
    assert abs(sum(w.values()) - 1) < 1e-12 and w["session"] == s
    assert abs(w["pop"] / w["history"] - 0.60 / 0.25) < 1e-9


def test_session_weight_above_bound_rejected_before_work(ds, cfg):
    with pytest.raises(ValueError):
        fe.evaluate(ds, cfg, n=5, grid=(0.0, 0.9))


def test_report_is_labelled_simulated_and_claims_no_uplift(res):
    assert res["label"] == "SIMULATED" and "no real-world uplift" in res["note"]
    assert res["dataset"]["history"] == "train split only" and res["n_shoppers"] > 0


def test_session_view_stays_eligible_verified_distinct(res):
    for block in ("simulated", "taste_blind_control"):
        for a in res[block].values():
            assert a["verifier_pass_rate"] == 1.0 and a["all_eligible"] and a["all_distinct"]


def test_zero_weight_equals_no_feedback_and_signal_beats_control(res):
    g = res["simulated"]
    assert g["0.0"]["delta_vs_no_feedback"] == 0.0
    assert g["0.5"]["delta_vs_no_feedback"] > res["taste_blind_control"]["0.5"]["delta_vs_no_feedback"]
    assert g["0.5"]["overlap_with_official"] <= g["0.0"]["overlap_with_official"]   # drifts more as weight grows


def test_deterministic(ds, cfg, res):
    again = fe.evaluate(ds, cfg, n=40, seed=7)
    assert again["simulated"] == res["simulated"] and again["taste_blind_control"] == res["taste_blind_control"]


def test_simulators_are_seeded_and_taste_driven():
    attrs = {f"F{i}": {"shape": s, "colour": "black", "material": "acetate", "frame_type": "full_rim"}
             for i, s in enumerate(["round"] * 5 + ["square"] * 5)}
    taste = {"shape": "round", "colour": "black", "material": "acetate", "frame_type": "full_rim"}
    shown = list(attrs)
    a = fe.simulate_events(shown, attrs, taste, np.random.default_rng(1))
    assert a == fe.simulate_events(shown, attrs, taste, np.random.default_rng(1))
    assert all(e != "dislike" for e, _ in a)                     # every frame matches >= 3/4: never disliked
    assert len(fe.taste_blind(a, shown, np.random.default_rng(2))) == len(a)


@pytest.mark.parametrize("learner", ["additive", "pairwise"])
def test_official_recommend_frames_unchanged_by_feedback(ds, cfg, tmp_path, learner):
    """Engine A list served by recommend_frames is identical before and after explicit feedback events,
    for the shipped additive session signal and for the L1 pairwise learner."""
    from framewise.app import Framewise
    from framewise.experiment import Experiment, bucket
    app = Framewise(ds, cfg, str(tmp_path / "f.sqlite3"))
    try:
        e = Experiment(app, session_learner=learner)
        s = next(x for x in (f"SYN{i:05d}" for i in range(1, 300)) if bucket(x) == "B")
        sid = app.create_session(s, s).data["session_id"]
        before = app.recommend_frames(s, sid)
        b_before = e.recommend(s, sid)
        for f in b_before["frame_ids"][-4:]:
            assert e.log(s, sid, "like", f)
        for f in b_before["frame_ids"][:2]:
            assert e.log(s, sid, "dislike", f)
        b_after = e.recommend(s, sid)
        after = app.recommend_frames(s, sid)
        assert b_after["engagement_events"] == 6                  # feedback reached the session view
        assert before.status.value == after.status.value == "OK"
        assert after.data["frame_ids"] == before.data["frame_ids"]
        assert b_after["verifier"]["passed"] and len(set(b_after["frame_ids"])) == len(b_after["frame_ids"])
        if learner == "pairwise":                                  # 4 likes x 2 dislikes = 8 votes moved the view
            assert b_after["frame_ids"] != b_before["frame_ids"]
    finally:
        app.close()
