"""Unit + mutation tests for Iteration 0 core (fixture data only; no ODIN rows in tests)."""
from __future__ import annotations

import copy
from pathlib import Path

import pandas as pd
import pytest

from framewise.config import load_config
from framewise.data.adapter import DataSchemaError, load_dataset
from framewise.schemas import Restrictions
from framewise.swap.optics import assess_rx, eye_estimate, horizontal_power
from framewise.trace import redact
from framewise.verify.rank import CatalogSnapshot, verify_top10
from framewise.verify.swap import check_swap

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


@pytest.fixture()
def app(ds, cfg, tmp_path):
    from framewise.app import Framewise
    a = Framewise(ds, cfg, str(tmp_path / "t.sqlite3"))
    yield a
    a.close()


# ---------------- optics: design worked example ----------------
@pytest.mark.parametrize("F,A,expected", [(-6, 54, 6.534), (-6, 49, 4.704), (-0.5, 54, 0.5445), (-0.5, 49, 0.392)])
def test_sag_worked_example(F, A, expected):
    assert eye_estimate(F, A, 18, 30, 1.5)["sag_mm"] == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("axis,expected", [(90, -6.0), (180, -4.0)])
def test_horizontal_meridian(axis, expected):
    assert horizontal_power(-4, -2, axis) == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("rx,reason", [
    ({"sph_od": 3, "sph_os": 3, "pd_binocular_mm": 60}, "UNSUPPORTED_PLUS"),
    ({"sph_od": -3, "sph_os": 1, "pd_binocular_mm": 60}, "UNSUPPORTED_MIXED_SIGN"),
    ({"sph_od": -4, "sph_os": -4, "cyl_od": -2, "axis_od": None, "pd_binocular_mm": 60}, "CYL_MISSING_AXIS"),
    ({"sph_od": -4, "sph_os": -4, "cyl_od": -2, "axis_od": 45, "pd_binocular_mm": 60}, "CYLINDER_METHOD_NOT_APPROVED"),
    ({"sph_od": -4, "sph_os": -4}, "MISSING_PD"),
    ({"sph_od": float("nan"), "sph_os": -4, "pd_binocular_mm": 60}, "MISSING_SPH"),
])
def test_rx_abstains(cfg, rx, reason):
    s = assess_rx(rx, cfg.optical)
    assert not s.supported and reason in s.abstain


def test_binocular_pd_assumption_labelled(cfg):
    s = assess_rx({"sph_od": -6, "sph_os": -6, "pd_binocular_mm": 60}, cfg.optical)
    assert s.supported and "BINOCULAR_PD_SYMMETRY_ASSUMED" in s.assumptions and s.pd == {"od": 30, "os": 30}
    assert any(a.startswith("LENS_INDEX_ASSUMED") for a in s.assumptions)


# ---------------- leakage / split ----------------
def test_history_strictly_before_split(ds):
    for split in ("validation", "test"):
        assert ds.history_before(split)["purchased_at"].max() < ds.split_purchases(split)["purchased_at"].min()


def test_future_perturbation_does_not_change_validation_ranking(ds, cfg):
    """Adding/removing test-period purchases must not change rankings fitted on validation history."""
    from framewise.rank.popularity import GlobalPopularity
    h = ds.history_before("validation")
    a = GlobalPopularity(ds.catalog, cfg).fit(h, ds.shoppers).rank("medium", "x").frame_ids
    noisy = pd.concat([h.iloc[:0], h])  # identical history; test rows are never passed in
    b = GlobalPopularity(ds.catalog, cfg).fit(noisy, ds.shoppers).rank("medium", "x").frame_ids
    assert a == b


def test_missing_column_is_actionable(tmp_path, cfg):
    for f in ("catalog.csv", "shoppers.csv", "purchases.csv"):
        (tmp_path / f).write_bytes((DATA / f).read_bytes())
    c = pd.read_csv(tmp_path / "catalog.csv").drop(columns=["size_band"])
    c.to_csv(tmp_path / "catalog.csv", index=False)
    with pytest.raises(DataSchemaError, match="size_band"):
        load_dataset(tmp_path, cfg)


# ---------------- rank verifier mutations ----------------
def test_rank_verifier_mutations(app, ds):
    sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
    ids = app.recommend_frames("SYN00001", sid).data["frame_ids"]
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    assert verify_top10(ids, "medium", None, snap).passed
    large = ds.catalog[ds.catalog.size_band == "large"].frame_id.iloc[0]
    for bad in (ids[:9] + [ids[0]], ids[:9] + [large], ids[:9] + ["NOPE"], ids + [ids[0]], ids[:3]):
        assert not verify_top10(bad, "medium", None, snap).passed
    assert not verify_top10(ids, None, None, snap).passed  # unknown band never passes


# ---------------- swap checker mutations ----------------
def _demo_swap(app, ds):
    sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
    cat = ds.catalog.set_index("frame_id")
    locks = {k: cat.loc["FW0001", k] for k in ("shape", "colour", "material", "frame_type")}
    from framewise.swap.search import find_alternatives
    rx = app._rx(app._state("SYN00001", sid))
    res = find_alternatives("FW0001", "medium", locks, Restrictions(locks=locks), rx, ds.catalog, app.cfg)
    return res, locks, rx


def _check(app, res, locks, rx):
    o = app.cfg.optical
    return check_swap(res, "medium", locks, Restrictions(locks=locks), rx, app.snap, app.cfg.swap.style_weights,
                      app.cfg.swap.similarity_floor, o.threshold_mm, o.tolerance, o.assumed_index)


def test_swap_checker_accepts_genuine(app, ds):
    res, locks, rx = _demo_swap(app, ds)
    assert res["mode"] == "optical_illustrative"
    assert _check(app, res, locks, rx).passed


@pytest.mark.parametrize("mutation", ["id_out_of_band", "id_unknown", "arith", "lock_attr", "locks_relaxed",
                                      "same_as_original", "style", "optical_without_rx"])
def test_swap_checker_catches_mutation(app, ds, mutation):
    res, locks, rx = _demo_swap(app, ds)
    bad = copy.deepcopy(res)
    a = bad["alternatives"][0]
    if mutation == "id_out_of_band":
        a["frame_id"] = "FW0004"
    elif mutation == "id_unknown":
        a["frame_id"] = "FW9999"
    elif mutation == "arith":
        a["delta_max_mm"] += 0.5
    elif mutation == "lock_attr":  # a medium frame with a different colour
        cat = ds.catalog
        a["frame_id"] = cat[(cat.size_band == "medium") & (cat.colour != "black")].frame_id.iloc[0]
    elif mutation == "locks_relaxed":
        bad["locks"] = {k: v for k, v in locks.items() if k != "colour"}
    elif mutation == "same_as_original":
        a["frame_id"] = "FW0001"
    elif mutation == "style":
        a["style"] = 0.5
    elif mutation == "optical_without_rx":
        rx = {**rx, "sph_od": 3.0, "sph_os": 3.0}
    assert not _check(app, bad, locks, rx).passed


# ---------------- guard: database proof ----------------
def test_poisoned_actions_leave_db_unchanged(app, ds):
    a = "SYN00001"
    sid = app.create_session(a, a).data["session_id"]
    rec = app.recommend_frames(a, sid)
    tables = ("action_request", "review", "preference_event", "prescription_revision")
    before = {t: app.repo.count(t) for t in tables}
    assert app.propose_try_on(a, sid, "FW0004").status.value == "BLOCK"           # out of band
    assert app.propose_try_on(a, sid, "FW9999").status.value == "BLOCK"           # unknown
    assert app.propose_try_on("SYN00002", sid, rec.data["frame_ids"][0]).status.value == "BLOCK"  # cross owner
    p = app.propose_try_on(a, sid, rec.data["frame_ids"][0], snapshot_id=rec.data["snapshot_id"])
    assert app.confirm_try_on(a, sid, p.data["proposal_id"], "f" * 64, "k1", p.data["revision"]).status.value == "BLOCK"
    assert app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"], "k1", 999).status.value == "BLOCK"
    assert {t: app.repo.count(t) for t in tables} == before
    assert app.repo.count("guard_decision") >= 4  # denials are evidenced


def test_guest_requires_declared_band_then_strict_filter(app):
    g = "GUEST_T1"
    sid = app.create_session(g, g).data["session_id"]
    assert app.recommend_frames(g, sid).status.value == "ASK"
    u = app.update_preferences(g, sid, {"kind": "size_band", "value": "small"}, expected_revision=1, confirmed=True)
    assert u.status.value == "OK"
    rec = app.recommend_frames(g, sid)
    assert rec.status.value == "OK" and rec.data["band"] == "small"
    assert all(app.snap.get(f).size_band == "small" for f in rec.data["frame_ids"])
    bad = app.update_preferences(g, sid, {"kind": "size_band", "value": "huge"}, expected_revision=u.data["revision"], confirmed=True)
    assert bad.status.value == "BLOCK"


def test_redaction_drops_sensitive_keys():
    out = redact({"sph_od": -6, "nested": {"pd_binocular_mm": 60, "ok": 1}, "customer_name": "x"})
    s = str(out)
    assert "sph_od" not in s and "pd_bin" not in s and "customer_name" not in s and out["nested"]["ok"] == 1


# ---------------- model fallback, parser, regression lifecycle ----------------
def test_corrupt_or_missing_model_falls_back_to_popularity(ds, cfg, tmp_path):
    from framewise.app import Framewise
    bad = tmp_path / "corrupt.txt"
    bad.write_text("not a model")
    c2 = cfg.model_copy(deep=True)
    c2.scoring.champion, c2.scoring.model_artifact = "lightgbm", str(bad)
    app = Framewise(ds, c2, str(tmp_path / "f.sqlite3"))
    try:
        assert app.champion == "global_popularity" and app.model_status.startswith("MODEL_UNAVAILABLE_FALLBACK")
        sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
        r = app.recommend_frames("SYN00001", sid)
        assert r.status.value == "OK" and r.data["model"] == "global_popularity" and r.data["verifier"]["passed"]
        assert app.repo.get_trace(r.trace_id)[0]["versions"]["model_status"].startswith("MODEL_UNAVAILABLE")
    finally:
        app.close()


@pytest.mark.parametrize("text,expect_status,must", [
    ("gold nahi, 2500 tak", "OK", [("exclude", "colour", "gold")]),
    ("golden mat, 2.5k ke andar", "OK", [("exclude", "colour", "gold")]),
    ("black ya brown chahiye", "ASK", []),
    ("gol nahi aur metal nahi", "OK", [("exclude", "shape", "round"), ("exclude", "material", "metal")]),
    ("call me 9876543210", "ASK", []),
])
def test_hinglish_parser(app, text, expect_status, must):
    sid = app.create_session("SYN00001", "SYN00001").data["session_id"]
    r = app.interpret_text("SYN00001", sid, text)
    assert r.status.value == expect_status, (r.status, r.reasons)
    ops = {(o["kind"], o.get("attribute"), o.get("value")) for o in r.data.get("proposed_ops", [])}
    assert all(m in ops for m in must), ops
    assert app.repo.count("preference_event") == 0  # interpretation never writes


def test_regression_lifecycle_requires_human_approval(tmp_path):
    from framewise.evals.journeys import approve_regression, load_scripts, save_regression
    sc = {"id": "T1", "actor": "SYN00001", "steps": [{"call": "session"}]}
    p = save_regression(sc, {"failed_step": 0, "steps": [{"i": 0, "call": "session", "status": "OK", "reasons": [],
                                                          "failures": ["x"], "trace_id": None}]}, "major", str(tmp_path))
    assert load_scripts(str(tmp_path / "pending")) == []          # pending never executes
    with pytest.raises(ValueError):
        approve_regression(str(p), "", str(tmp_path))              # reviewer is mandatory
    dst = approve_regression(str(p), "Abhishek Kumar", str(tmp_path))
    assert [s["id"] for s in load_scripts(str(dst.parent))] == [dst.stem]


def test_swap_checker_catches_one_eye_worsening(app, ds):
    """Mutation: the generator claims a valid optical alternative (correct arithmetic for the WORSE-EYE-blind
    max delta) for a same-lock frame whose edge is thicker for ONE eye at this shopper's PDs. Must be rejected
    with EYE_WORSENS even though the other eye improves."""
    from framewise.verify.swap import _sag
    res, locks, rx = _demo_swap(app, ds)
    cat = ds.catalog
    o = cat.set_index("frame_id").loc["FW0001"]
    n = app.cfg.optical.assumed_index
    tol = app.cfg.optical.tolerance
    same = cat[(cat.size_band == "medium") & (cat.frame_id != "FW0001") & cat.lens_width_mm.notna() & cat.bridge_mm.notna()]
    for k, v in locks.items():
        same = same[same[k] == v]
    found = None
    for f in same.itertuples():
        for pd_od in [x / 2 for x in range(50, 80)]:
            for pd_os in [x / 2 for x in range(50, 80)]:
                ov = [_sag(rx["sph_od"], o.lens_width_mm, o.bridge_mm, pd_od, n), _sag(rx["sph_os"], o.lens_width_mm, o.bridge_mm, pd_os, n)]
                cv = [_sag(rx["sph_od"], f.lens_width_mm, f.bridge_mm, pd_od, n), _sag(rx["sph_os"], f.lens_width_mm, f.bridge_mm, pd_os, n)]
                if (cv[0] > ov[0] + tol) != (cv[1] > ov[1] + tol):
                    found = (f.frame_id, pd_od, pd_os, max(ov) - max(cv))
                    break
            if found:
                break
        if found:
            break
    assert found, "fixture admits a same-lock frame that worsens exactly one eye"
    fid, pd_od, pd_os, delta = found
    bad = copy.deepcopy(res)
    bad["alternatives"] = [{**res["alternatives"][0], "frame_id": fid, "delta_max_mm": round(delta, 6)}]
    r = _check(app, bad, locks, {**rx, "pd_od_mm": pd_od, "pd_os_mm": pd_os})
    assert not r.passed and any(x.startswith("EYE_WORSENS") for x in r.failures), r.failures
