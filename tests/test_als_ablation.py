"""M2: ALS / content kNN / blend ablation on the validation split (test split never read)."""
from __future__ import annotations

import builtins
from dataclasses import replace
from pathlib import Path

import pytest

from framewise.learning import als_ablation as A

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def fx():
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    return load_dataset(DATA, cfg), cfg


@pytest.fixture(scope="module")
def res(fx):
    ds, cfg = fx
    return A.evaluate(ds, cfg)


def _strip(r):
    return {n: {k: v for k, v in m.items() if k != "latency_ms_p95"} for n, m in r["models"].items()}


def test_all_candidates_reported_verified_and_gated(res):
    pytest.importorskip("implicit")
    assert set(res["models"]) == {"global_popularity", "content_knn", "als", "blend"}
    for n, m in res["models"].items():
        assert m["violations"] == 0 and m["n"] == res["dataset"]["validation_purchases"]
        if n != "global_popularity":
            assert set(m["gate"]) == {"ci_lower_gt_0", "delta_ge_1pp", "zero_violations", "no_material_cold_decline"}
            assert m["gate_passed"] == all(m["gate"].values())
    assert res["passing"] == [n for n, m in res["models"].items() if m.get("gate_passed")]


def test_cold_shoppers_fall_back_to_popularity(res):
    """Cold buyers have no history, so every challenger serves exactly the champion list to them."""
    champ = res["models"]["global_popularity"]["cold"]
    for n, m in res["models"].items():
        if "cold" in m:
            assert m["cold"] == champ and m.get("cold_delta", 0.0) == 0.0
    assert res["cold_n"] + res["warm_n"] == res["dataset"]["validation_purchases"]


def test_coverage_stats_present(res):
    c = res["coverage"]
    assert 0 <= c["exact_repeat_share"] <= c["warm_share"] <= 1 and c["train_shoppers"] > 0


def test_never_reads_test_split(fx, res):
    """Scrambling every test-split purchase leaves the ablation unchanged."""
    ds, cfg = fx
    p = ds.purchases.copy()
    t = p["split"] == "test"
    p.loc[t, "frame_id"] = p.loc[t, "frame_id"].sample(frac=1, random_state=3).to_numpy()
    p.loc[t, "shopper_id"] = p.loc[t, "shopper_id"].sample(frac=1, random_state=4).to_numpy()
    again = A.evaluate(replace(ds, purchases=p), cfg)
    assert _strip(again) == _strip(res) and again["coverage"] == res["coverage"]


def test_deterministic(fx, res):
    ds, cfg = fx
    assert _strip(A.evaluate(ds, cfg)) == _strip(res)


def test_missing_implicit_is_an_explicit_skip(fx, monkeypatch, res):
    real = builtins.__import__

    def no_implicit(name, *a, **kw):
        if name == "implicit" or name.startswith("implicit."):
            raise ImportError("No module named 'implicit'")
        return real(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", no_implicit)
    ds, cfg = fx
    r = A.evaluate(ds, cfg)
    assert r["models"]["als"]["status"].startswith("SKIPPED: implicit not installed")
    assert r["models"]["blend"]["status"].startswith("SKIPPED")
    assert "als" not in r["passing"] and "blend" not in r["passing"]
    for n in ("global_popularity", "content_knn"):                 # the others are unaffected
        assert {k: v for k, v in r["models"][n].items() if k != "latency_ms_p95"} == _strip(res)[n]
