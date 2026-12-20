"""M1: LinUCB bandit simulation (SYNTHETIC, offline, serves nothing) and IPS/SNIPS on our own logs."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from framewise.learning import bandit as B

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
needs_fixture = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


def test_linucb_sherman_morrison_matches_direct_inverse():
    rng = np.random.default_rng(0)
    b = B.LinUCB(5, alpha=0.5)
    A = np.eye(5)
    for _ in range(30):
        z = rng.normal(size=5)
        b.update(z, 1.0)
        A += np.outer(z, z)
    assert np.allclose(b.Ainv, np.linalg.inv(A), atol=1e-8)


def test_linucb_prior_and_learning_direction():
    prior = np.array([0.0, 0.0, 1.0])
    b = B.LinUCB(3, alpha=0.0, prior=prior)
    assert np.allclose(b.theta, prior)                       # neutral start = popularity order
    Z = np.array([[1.0, 0, 0.2], [0, 1.0, 0.9]])
    assert np.argmax(b.ucb(Z)) == 1
    for _ in range(20):
        b.update(Z[0], 1.0); b.update(Z[1], 0.0)
    assert np.argmax(b.ucb(Z)) == 0                           # rewards override the prior


def test_exploration_bonus_shrinks_with_data():
    b = B.LinUCB(2, alpha=1.0)
    z = np.array([[1.0, 0.0]])
    before = b.ucb(z)[0]
    for _ in range(10):
        b.update(z[0], 0.0)
    assert b.ucb(z)[0] < before


@pytest.mark.parametrize("kw", [{"alpha": -0.1}, {"alpha": 0.5, "lam": 0}])
def test_bad_hyperparameters_rejected(kw):
    with pytest.raises(ValueError):
        B.LinUCB(3, **kw)


def test_ope_unbiased_on_known_policy_and_reports_clipping():
    """On a toy log with known propensities, IPS/SNIPS recover the truth; heavy weights are clipped and counted."""
    rng = np.random.default_rng(1)
    p = np.array([0.8, 0.1, 0.1, 0.1])
    prop = np.array([0.7, 0.1, 0.1, 0.1])
    rows = []
    for i in range(400):
        acts = rng.choice(4, size=20, p=prop)
        rows.append({"sid": str(i), "acts": acts, "clicks": (rng.random(20) < p[acts]).astype(float),
                     "prop": prop[acts], "targets": {"a0": {0: 1.0}, "a1": {1: 1.0}},
                     "truth": {"a0": 0.8, "a1": 0.1}})
    o = B.ope(rows, seed=3)
    assert abs(o["targets"]["a0"]["snips"] - 0.8) < 0.03 and abs(o["targets"]["a1"]["snips"] - 0.1) < 0.03
    assert o["targets"]["a1"]["effective_n"] < o["impressions"]
    clipped = B.ope(rows, seed=3, clip=5.0)
    assert clipped["targets"]["a1"]["clipped_share_of_nonzero"] == 1.0          # weight 10 > clip 5
    assert "no real logs" in o["note"]


@pytest.fixture(scope="module")
def fx():
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    return load_dataset(DATA, cfg), cfg


@pytest.fixture(scope="module")
def res(fx):
    ds, cfg = fx
    return B.evaluate(ds, cfg, n=30, seed=5, rounds=3)


@needs_fixture
def test_labelled_synthetic_and_every_slate_verified(res):
    assert res["label"] == "SYNTHETIC" and "no off-policy or real-world claim" in res["note"]
    assert res["dataset"]["history"] == "train split only" and res["context_dim"] == 49
    for c in res["curves"].values():
        assert c["verifier_pass_rate"] == 1.0 and len(c["cum_regret"]) == 3
        assert all(x >= -1e-9 for x in c["cum_regret"])                    # regret vs the best slate is never negative
    assert res["curves"]["popularity"]["overlap_with_official_final"] == 1.0
    assert res["ope"]["label"] == "SYNTHETIC"


@needs_fixture
def test_signal_beats_taste_blind_control(res):
    c = res["curves"]
    assert c["linucb_a0.5"]["cum_regret"][-1] < c["control"]["cum_regret"][-1]
    assert c["linucb_a0.5"]["taste_match"][-1] > c["control"]["taste_match"][-1]


@needs_fixture
def test_deterministic(fx, res):
    ds, cfg = fx
    again = B.evaluate(ds, cfg, n=30, seed=5, rounds=3)
    assert again["curves"] == res["curves"] and again["ope"] == res["ope"]


@needs_fixture
def test_bad_epsilon_rejected(fx):
    ds, cfg = fx
    with pytest.raises(ValueError):
        B.evaluate(ds, cfg, n=2, epsilon=1.5)


@needs_fixture
def test_recommend_frames_unchanged_by_bandit_run(fx, tmp_path):
    """The bandit serves nothing: the official list is identical before and after a full simulation run."""
    from framewise.app import Framewise
    ds, cfg = fx
    app = Framewise(ds, cfg, str(tmp_path / "b.sqlite3"))
    try:
        sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
        before = app.recommend_frames("SYN00001", sid)
        B.evaluate(ds, cfg, n=10, seed=9, rounds=2)
        after = app.recommend_frames("SYN00001", sid)
        assert before.status.value == after.status.value == "OK"
        assert after.data["frame_ids"] == before.data["frame_ids"]
    finally:
        app.close()


def test_official_paths_do_not_import_bandit_or_ablation():
    src = ROOT / "src" / "framewise"
    for f in [src / "app.py", src / "api.py", *sorted((src / "track2").glob("*.py")), *sorted((src / "rank").glob("*.py"))]:
        t = f.read_text(encoding="utf-8")
        assert "learning.bandit" not in t and "als_ablation" not in t, f
