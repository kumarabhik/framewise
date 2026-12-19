"""Optional-feature flags: graceful fallback, traced; mandatory controls are not flags."""
from __future__ import annotations

from pathlib import Path

import pytest

from framewise import flags
from framewise.evals.personalized_eval import _metrics

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
MODELS = {"global_popularity": {"hit_at_10": 0.177, "ndcg_at_10": 0.0981},
          "personalized_v0": {"hit_at_10": 0.177, "ndcg_at_10": 0.0979}}


def test_defaults_all_enabled_and_no_mandatory_flags():
    assert all(flags.snapshot().values())
    assert not any(k in flags.FLAGS for k in ("ENABLE_GUARD", "ENABLE_VERIFIER", "ENABLE_SIZE_BAND"))


def test_ndcg_flag_and_fallback(monkeypatch):
    assert _metrics([1, 3, None])["ndcg_at_10"] == round((1 + 1 / 2) / 3, 4)
    monkeypatch.setenv("ENABLE_NDCG", "0")
    m = _metrics([1, 3, None])
    assert "ndcg_at_10" not in m and m["ndcg_status"] == "DISABLED" and m["hit_at_10"] == round(2 / 3, 4)


@pytest.mark.parametrize("w,top", [(0.7, "global_popularity"), (1.0, "global_popularity"), (0.0, "global_popularity")])
def test_weighted_scores_sum_and_rank(w, top):
    rows, used, mode = flags.combined_scores(MODELS, w)
    assert mode == "weighted" and used == w and rows[0]["model"] == top and [r["rank"] for r in rows] == [1, 2]
    g = next(r for r in rows if r["model"] == "global_popularity")
    assert g["combined"] == round(w * 0.177 + (1 - w) * 0.0981, 5)


@pytest.mark.parametrize("env", ["ENABLE_WEIGHTED_EVALUATION", "ENABLE_NDCG"])
def test_weighted_falls_back_to_hit10(monkeypatch, env):
    monkeypatch.setenv(env, "off")
    rows, used, mode = flags.combined_scores(MODELS, 0.3)
    assert used == 1.0 and mode.startswith("FALLBACK") and all(r["combined"] == r["Hit@10"] for r in rows)


def test_missing_ndcg_falls_back():
    rows, used, mode = flags.combined_scores({"a": {"hit_at_10": 0.1}, "b": {"hit_at_10": 0.2, "ndcg_at_10": 0.1}}, 0.5)
    assert used == 1.0 and "unavailable" in mode and rows[0]["model"] == "b"


def test_bedrock_kill_switch_only_disables():
    from framewise.config import provider_config
    assert provider_config({}, {"FRAMEWISE_BEDROCK_ENABLED": "1", "ENABLE_BEDROCK": "0"}).enabled is False
    assert provider_config({}, {"ENABLE_BEDROCK": "1"}).enabled is False  # cannot turn it on


@pytest.fixture()
def app(tmp_path):
    if not (DATA / "catalog.csv").exists():
        pytest.skip("fixture not extracted")
    from framewise.app import Framewise
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    a = Framewise(load_dataset(DATA, cfg), cfg, str(tmp_path / "f.sqlite3"))
    yield a
    a.close()


def test_regret_swap_disabled_keeps_original_and_traces(app, monkeypatch):
    monkeypatch.setenv("ENABLE_REGRET_SWAP", "0")
    sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
    r = app.find_alternatives("SYN00001", sid, "FW0001", {"shape": "rectangle"}, selection_source="catalogue")
    assert r.status.value == "NO_MATCH" and r.reasons == ["FEATURE_DISABLED"] and r.data["keep_original"] == "FW0001"
    assert app.repo.count("swap_assessment") == 0
    assert any(t["status"] == "NO_MATCH" for t in app.repo.get_trace(r.trace_id))


def test_personalization_disabled_or_failing_falls_back_to_champion_traced(app, monkeypatch):
    from framewise.experiment import Experiment, bucket
    e = Experiment(app)
    s = next(x for x in (f"SYN{i:05d}" for i in range(1, 200)) if bucket(x) == "B")
    sid = app.create_session(s, s).data["session_id"]
    band = app.get_session(s, sid).data["band"]
    monkeypatch.setenv("ENABLE_PERSONALIZATION", "0")
    r = e.recommend(s, sid)
    assert r["status"] == "OK" and r["fallback"].startswith("FEATURE_DISABLED") and r["served_model"] == "global_popularity"
    assert r["verifier"]["passed"]
    monkeypatch.setenv("ENABLE_PERSONALIZATION", "1")
    monkeypatch.setattr(e, "_arm_b", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    r2 = e.recommend(s, sid)
    assert r2["fallback"] == "PERSONALIZATION_FAILED:RuntimeError" and r2["verifier"]["passed"]
    rows = app.repo.all("SELECT skill, status FROM trace_step WHERE skill='ab_recommend_fallback'")
    assert len(rows) == 2 and all(x["status"] == "FALLBACK" for x in rows)
    assert band is not None
