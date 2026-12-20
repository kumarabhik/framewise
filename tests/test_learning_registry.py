"""L3 + L4: chronological replay on real purchases, leakage, and the gated append-only registry."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from framewise.learning import replay as R
from framewise.learning.registry import SHIPPED_DEFAULT, Refused, Registry, RegistryError

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def fx():
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    cfg = load_config(ROOT / "config" / "fixture.yaml")
    return load_dataset(DATA, cfg), cfg


def _without(ds, mask):
    from dataclasses import replace
    return replace(ds, purchases=ds.purchases[~mask].copy())


# ---------------------------------------------------------------- L3 replay
def test_pretest_history_excludes_test_split(fx):
    ds, _ = fx
    h = R.pretest_history(ds)
    assert set(h["split"]) == {"train", "validation"} and len(h) == (ds.purchases["split"] != "test").sum()
    assert h["purchased_at"].is_monotonic_increasing


def test_replay_never_reads_test_labels(fx):
    """Scrambling every test-split purchase leaves the whole replay unchanged."""
    ds, cfg = fx
    a = R.run(ds, cfg, windows=4)
    p = ds.purchases.copy()
    t = p["split"] == "test"
    p.loc[t, "frame_id"] = p.loc[t, "frame_id"].sample(frac=1, random_state=1).to_numpy()
    p.loc[t, "shopper_id"] = "GHOST"
    from dataclasses import replace
    b = R.run(replace(ds, purchases=p), cfg, windows=4)
    strip = lambda rows: [{k: v for k, v in r.items() if k != "fit_ms"} for r in rows]   # timing only
    assert strip(a["rows"]) == strip(b["rows"]) and a["cutoffs"] == b["cutoffs"]


def test_first_window_candidate_equals_frozen_champion(fx):
    ds, cfg = fx
    r = R.run(ds, cfg, windows=5)
    w2 = r["rows"][0]
    assert w2["delta"] == 0.0 and w2["candidate_train_purchases"] == w2["champion_train_purchases"]
    for row in r["rows"]:
        assert row["candidate"]["violations"] == row["champion"]["violations"] == 0
        assert row["cold_n"] + row["warm_n"] == row["n"]
    assert [row["candidate_train_purchases"] for row in r["rows"]] == sorted(row["candidate_train_purchases"] for row in r["rows"])


@pytest.mark.parametrize("model", ["global_popularity", "conditional_popularity"])
def test_leakage_events_at_or_after_cutoff_do_not_change_features(fx, model):
    ds, cfg = fx
    hist = R.pretest_history(ds)
    cut = R.cutoffs(hist, 5)[3]
    fitted = R.feature_state(R.fit_model(ds, cfg, R.before(hist, cut), model))
    # 1) delete every event at or after the cutoff (including the test split) and refit
    later = pd.to_datetime(ds.purchases["purchased_at"], utc=True) >= cut
    ds2 = _without(ds, later)
    again = R.feature_state(R.fit_model(ds2, cfg, R.before(R.pretest_history(ds2), cut), model))
    assert fitted.keys() == again.keys()
    for k in fitted:
        assert np.array_equal(np.asarray(fitted[k]), np.asarray(again[k])), k
    # 2) the window boundary is exclusive: an event exactly AT the cutoff is not "before"
    assert not (pd.to_datetime(R.before(hist, cut)["purchased_at"], utc=True) >= cut).any()


def test_replay_rejects_bad_arguments(fx):
    ds, cfg = fx
    with pytest.raises(ValueError):
        R.run(ds, cfg, windows=2)
    with pytest.raises(ValueError):
        R.run(ds, cfg, model="lightgbm")


@pytest.mark.parametrize("delta,lo,viol,cold,ok", [
    (0.01, 0.001, 0, 0.0, True), (0.0099, 0.001, 0, 0.0, False), (0.02, 0.0, 0, 0.0, False),
    (0.02, 0.01, 1, 0.0, False), (0.02, 0.01, 0, -0.011, False), (0.02, 0.01, 0, None, True)])
def test_gate_boundaries(delta, lo, viol, cold, ok):
    assert all(R.gate({"delta": delta, "ci95": [lo, 0.05]}, viol, cold).values()) is ok


# ---------------------------------------------------------------- L4 registry
@pytest.fixture()
def reg(tmp_path):
    return Registry(tmp_path / "models")


def test_propose_is_pending_never_promotes_and_is_idempotent(fx, reg):
    ds, cfg = fx
    out = reg.propose(ds, cfg, windows=5)                         # global popularity: gate FAILS on fixture
    st = reg.state()
    assert out["status"] == "PENDING" and st.champion == out["baseline"] and out["against"] == out["baseline"]
    assert st.candidates[out["candidate_id"]]["status"] == "PENDING"
    n = len(reg.load_log())
    again = reg.propose(ds, cfg, windows=5)
    assert again["status"] == "ALREADY_REGISTERED" and again["candidate_id"] == out["candidate_id"]
    assert len(reg.load_log()) == n and reg.state().champion == out["baseline"]


def test_failed_gate_approve_refused(fx, reg):
    ds, cfg = fx
    out = reg.propose(ds, cfg, windows=5)
    assert out["gate_passed"] is False
    with pytest.raises(Refused, match="gate not passed"):
        reg.approve(out["candidate_id"], "Test Reviewer", "looks fine")
    assert reg.state().champion == out["baseline"]


@pytest.mark.parametrize("cid,reviewer,reason,msg", [
    ("m_forged000000000", "Test Reviewer", "ok", "unknown candidate"),
    (None, "system", "ok", "named human"), (None, "  ", "ok", "named human"),
    (None, "framewise.learning", "ok", "named human"), (None, "Test Reviewer", " ", "reason")])
def test_forged_or_automated_approve_refused(fx, reg, cid, reviewer, reason, msg):
    ds, cfg = fx
    out = reg.propose(ds, cfg, windows=5, model="conditional_popularity")
    with pytest.raises(Refused, match=msg):
        reg.approve(cid or out["candidate_id"], reviewer, reason)


@pytest.fixture()
def promoted(fx, reg):
    ds, cfg = fx
    out = reg.propose(ds, cfg, windows=5, model="conditional_popularity")   # gate PASSES on fixture
    assert out["gate_passed"] is True, out
    res = reg.approve(out["candidate_id"], "Test Reviewer", "replay gate passed on final pre-test window")
    return out, res


def test_approve_moves_pointer_and_is_idempotent(promoted, reg):
    out, res = promoted
    assert res["status"] == "APPROVED" and reg.state().champion == out["candidate_id"]
    n = len(reg.load_log())
    again = reg.approve(out["candidate_id"], "Test Reviewer", "again")
    assert again["status"] == "ALREADY_CHAMPION" and len(reg.load_log()) == n
    last = reg.load_log()[-1]
    assert last["op"] == "approve" and last["actor"] == "Test Reviewer" and last["reason"]
    assert all(last["recomputed_gate"].values())


def test_replay_of_log_is_idempotent(promoted, reg):
    log = reg.load_log()
    assert Registry.replay(log) == Registry.replay(log) == reg.state()
    assert reg.status()["chain_ok"] and reg.status()["served_by_app"] is False


def test_rollback_restores_previous_and_is_logged(promoted, reg):
    out, _ = promoted
    r = reg.rollback("Test Reviewer", "demo rollback")
    st = reg.state()
    assert r["status"] == "ROLLED_BACK" and st.champion == out["baseline"]
    assert st.candidates[out["candidate_id"]]["status"] == "ROLLED_BACK"
    assert [e["op"] for e in reg.load_log()] == ["baseline", "propose", "approve", "rollback"]
    with pytest.raises(Refused, match="nothing to roll back"):
        reg.rollback("Test Reviewer", "again")
    with pytest.raises(Refused, match="ROLLED_BACK"):
        reg.approve(out["candidate_id"], "Test Reviewer", "re-approve without re-proposing")


def test_rollback_needs_human_and_reason(promoted, reg):
    with pytest.raises(Refused):
        reg.rollback("bot", "x")
    with pytest.raises(Refused):
        reg.rollback("Test Reviewer", "")


def test_edited_log_entry_is_detected_and_refused(fx, reg):
    ds, cfg = fx
    out = reg.propose(ds, cfg, windows=5)
    doc = json.loads(reg.path.read_text(encoding="utf-8"))
    doc["log"][1]["gate_passed"] = True                           # forge the recorded gate
    reg.path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(RegistryError, match="hash chain"):
        reg.approve(out["candidate_id"], "Test Reviewer", "forged")
    assert reg.resolve_champion()["champion"] == SHIPPED_DEFAULT  # corrupt registry -> shipped default


def test_edited_evidence_is_refused(fx, reg):
    ds, cfg = fx
    out = reg.propose(ds, cfg, windows=5)
    p = reg.root / out["evidence"]
    ev = json.loads(p.read_text())
    ev["_paired"]["candidate"] = [1] * len(ev["_paired"]["candidate"])   # forge hits so the gate would pass
    p.write_text(json.dumps(ev))
    with pytest.raises(Refused, match="sha256"):
        reg.approve(out["candidate_id"], "Test Reviewer", "forged evidence")


def test_stale_evidence_refused_after_champion_changes(fx, reg):
    ds, cfg = fx
    a = reg.propose(ds, cfg, windows=5, model="conditional_popularity")
    b = reg.propose(ds, cfg, windows=4, model="conditional_popularity")
    assert b["status"] == "PENDING" and b["against"] == a["against"]
    reg.approve(a["candidate_id"], "Test Reviewer", "first")
    with pytest.raises(Refused, match="re-propose"):
        reg.approve(b["candidate_id"], "Test Reviewer", "measured against the old champion")


def test_missing_or_corrupt_champion_falls_back(fx, promoted, reg):
    ds, cfg = fx
    out, _ = promoted
    ok = reg.resolve_champion(ds, cfg)
    assert ok["champion"] == out["candidate_id"] and ok["fallback_reason"] is None and ok["model"] is not None
    art = reg.root / reg.state().candidates[out["candidate_id"]]["artifact"]
    art.write_text("{corrupt", encoding="utf-8")
    fb = reg.resolve_champion(ds, cfg)
    assert fb["champion"] == out["baseline"] and "sha256" in fb["fallback_reason"]
    (reg.root / reg.state().candidates[out["baseline"]]["artifact"]).unlink()
    assert reg.resolve_champion(ds, cfg)["champion"] == SHIPPED_DEFAULT


def test_loaded_champion_ranks_like_the_fitted_model(fx, promoted, reg):
    ds, cfg = fx
    m = reg.resolve_champion(ds, cfg)["model"]
    hist = R.pretest_history(ds)
    ref = R.fit_model(ds, cfg, R.before(hist, R.cutoffs(hist, 5)[-2]), "conditional_popularity")
    for band in cfg.size_policy.bands:
        assert m.rank(band, "missing|missing").frame_ids == ref.rank(band, "missing|missing").frame_ids


def test_cli_exit_codes(fx, tmp_path):
    from framewise.learning.__main__ import main
    d = str(tmp_path / "cli")
    assert main(["status", "--registry-dir", d]) == 0
    assert main(["approve", "m_nope", "--reviewer", "Test Reviewer", "--reason", "x", "--registry-dir", d]) == 2
    assert main(["rollback", "--reviewer", "Test Reviewer", "--reason", "x", "--registry-dir", d]) == 2
    Path(d).mkdir(parents=True, exist_ok=True)
    Path(d, "registry.json").write_text("not json", encoding="utf-8")
    assert main(["status", "--registry-dir", d]) == 3


def test_official_paths_do_not_read_the_registry():
    """recommend_frames (app.py) and the Track 2 submit never import framewise.learning."""
    src = ROOT / "src" / "framewise"
    for f in [src / "app.py", src / "api.py", *sorted((src / "track2").glob("*.py")), *sorted((src / "rank").glob("*.py"))]:
        assert "framewise.learning" not in f.read_text(encoding="utf-8"), f
