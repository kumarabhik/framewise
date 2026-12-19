"""Optional-feature flags: graceful fallback, traced; mandatory controls are not flags."""
from __future__ import annotations

from pathlib import Path

import pytest

from framewise import flags
from framewise.evals.personalized_eval import _metrics

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
MODELS = {"global_popularity": {"hit_at_10": 0.177, "ndcg_at_10": 0.0981, "mrr_at_10": 0.074},
          "personalized_v0": {"hit_at_10": 0.177, "ndcg_at_10": 0.0979, "mrr_at_10": 0.0738}}


def test_defaults_all_enabled_and_no_mandatory_flags():
    assert all(flags.snapshot().values())
    assert not any(k in flags.FLAGS for k in ("ENABLE_GUARD", "ENABLE_VERIFIER", "ENABLE_SIZE_BAND"))


def test_ndcg_flag_and_fallback(monkeypatch):
    assert _metrics([1, 3, None])["ndcg_at_10"] == round((1 + 1 / 2) / 3, 4)
    monkeypatch.setenv("ENABLE_NDCG", "0")
    m = _metrics([1, 3, None])
    assert "ndcg_at_10" not in m and m["ndcg_status"] == "DISABLED" and m["hit_at_10"] == round(2 / 3, 4)


@pytest.mark.parametrize("ranks,mrr", [([1], 1.0), ([5], 0.2), ([10], 0.1), ([None], 0.0), ([11], 0.0),
                                       ([1, 5, 10, None], round((1 + 0.2 + 0.1) / 4, 4))])
def test_mrr_positions(ranks, mrr):
    assert _metrics(ranks)["mrr_at_10"] == mrr


def test_mrr_disabled_keeps_other_metrics(monkeypatch):
    monkeypatch.setenv("ENABLE_MRR", "0")
    m = _metrics([1, 5])
    assert "mrr_at_10" not in m and m["mrr_status"] == "DISABLED" and m["hit_at_10"] == 1.0 and "ndcg_at_10" in m


def test_metric_failure_recorded_not_fatal(monkeypatch):
    import framewise.evals.personalized_eval as pe
    monkeypatch.setattr(pe.math, "log2", lambda x: (_ for _ in ()).throw(ValueError("x")))
    m = _metrics([1, 5])
    assert m["ndcg_status"].startswith("FAILED") and m["hit_at_10"] == 1.0 and m["mrr_at_10"] == 0.6


def test_default_weights_60_25_15_and_ranking():
    rows, used, mode, fb = flags.combined_scores(MODELS)
    assert used == {"hit_at_10": 0.6, "ndcg_at_10": 0.25, "mrr_at_10": 0.15} and mode == "weighted" and fb == []
    g = next(r for r in rows if r["model"] == "global_popularity")
    assert g["combined"] == round(0.6 * 0.177 + 0.25 * 0.0981 + 0.15 * 0.074, 5) and rows[0]["model"] == "global_popularity"


def test_weights_normalised_to_100():
    _, used, _, _ = flags.combined_scores(MODELS, {"hit_at_10": 6, "ndcg_at_10": 2.5, "mrr_at_10": 1.5})
    assert abs(sum(used.values()) - 1) < 1e-9 and used["hit_at_10"] == 0.6


def test_mrr_unavailable_redistributes_to_hit_and_ndcg(monkeypatch):
    monkeypatch.setenv("ENABLE_MRR", "0")
    rows, used, mode, fb = flags.combined_scores(MODELS)
    assert used == {"hit_at_10": round(0.6 / 0.85, 4), "ndcg_at_10": round(0.25 / 0.85, 4)} and "MRR_AT_10_DISABLED" in mode


def test_ndcg_unavailable_redistributes_to_hit_and_mrr():
    m = {k: {kk: vv for kk, vv in v.items() if kk != "ndcg_at_10"} for k, v in MODELS.items()}
    _, used, mode, fb = flags.combined_scores(m)
    assert used == {"hit_at_10": 0.8, "mrr_at_10": 0.2} and fb == ["NDCG_AT_10_UNAVAILABLE:WEIGHT_REDISTRIBUTED"]


def test_both_unavailable_hit_only(monkeypatch):
    monkeypatch.setenv("ENABLE_MRR", "0"); monkeypatch.setenv("ENABLE_NDCG", "0")
    rows, used, mode, fb = flags.combined_scores(MODELS)
    assert used == {"hit_at_10": 1.0} and len(fb) == 2 and all(r["combined"] == r["Hit@10"] for r in rows)


def test_weighting_disabled_hit_only(monkeypatch):
    monkeypatch.setenv("ENABLE_WEIGHTED_EVALUATION", "off")
    _, used, mode, fb = flags.combined_scores(MODELS, {"hit_at_10": 0, "ndcg_at_10": 50, "mrr_at_10": 50})
    assert used == {"hit_at_10": 1.0} and fb == ["WEIGHTED_EVALUATION_DISABLED:HIT10_ONLY"]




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
