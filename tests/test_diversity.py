"""Optional "More variety" (MMR) view: correctness oracle, eligibility, official list untouched, guarded input."""
from __future__ import annotations

import ast
import math
import random
from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.rank.diversity import check_lambda, diverse_rank, intra_list_similarity, mmr_reference, mmr_select
from framewise.rank.popularity import GlobalPopularity
from framewise.verify.rank import verify_top10

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
U = "SYN00001"
needs_fixture = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")


def _pool(seed, n=40):
    rnd = random.Random(seed)
    vals = {"shape": ["round", "square", "oval", None], "colour": ["black", "gold", "red", None],
            "material": ["metal", "acetate"], "frame_type": ["full_rim", "rimless"]}
    ids = [f"F{i:03d}" for i in range(n)]
    attrs = {k: [rnd.choice(v) for _ in ids] for k, v in vals.items()}
    rel = [round(rnd.random(), 2) for _ in ids]  # rounded -> many exact ties exercise the id tie-break
    return ids, rel, attrs


@pytest.mark.parametrize("seed", range(8))
@pytest.mark.parametrize("lam", [1.0, 0.9, 0.8, 0.5, 0.0])
def test_incremental_matches_reference(seed, lam):
    ids, rel, attrs = _pool(seed)
    assert mmr_select(ids, rel, attrs, 10, lam) == mmr_reference(ids, rel, attrs, 10, lam)


def test_first_pick_is_most_relevant_and_ties_break_on_id():
    ids, rel, attrs = ["B", "A", "C"], [0.9, 0.9, 0.1], {k: ["x", "x", "y"] for k in ("shape", "colour", "material", "frame_type")}
    assert mmr_select(ids, rel, attrs, 1, 0.5) == [1]  # A before B on equal relevance


def test_variety_prefers_a_different_style_over_a_near_duplicate():
    # design worked example: B rel .94 near-duplicate of A, C rel .90 different -> C second at lam=.8
    attrs = {"shape": ["round", "round", "square"], "colour": ["pink", "pink", "black"],
             "material": ["acetate", "acetate", "metal"], "frame_type": ["full_rim", "full_rim", "rimless"]}
    assert mmr_select(["A", "B", "C"], [1.0, 0.94, 0.90], attrs, 3, 0.8)[:2] == [0, 2]
    assert mmr_select(["A", "B", "C"], [1.0, 0.94, 0.90], attrs, 3, 1.0)[:2] == [0, 1]


def test_unknown_values_never_count_as_similar():
    a = {"shape": None, "colour": None, "material": None, "frame_type": None}
    assert intra_list_similarity([a, dict(a)]) == 0.0


@pytest.mark.parametrize("bad", [True, float("nan"), -0.1, 1.5, "0.8", None])
def test_invalid_lambda_rejected(bad):
    with pytest.raises(ValueError):
        check_lambda(bad)


def test_official_paths_do_not_import_diversity():
    for f in ("src/framewise/rank/popularity.py", "src/framewise/track2/__main__.py"):
        p = ROOT / f
        if not p.exists():
            continue
        mods = {n.module for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))) if isinstance(n, ast.ImportFrom)}
        assert "framewise.rank.diversity" not in mods, f


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


@pytest.fixture()
def app(ds, cfg, tmp_path):
    from framewise.app import Framewise
    a = Framewise(ds, cfg, str(tmp_path / "s.sqlite3"))
    yield a
    a.close()


def _sid(app):
    sid = app.create_session(U, U).data["session_id"]
    if not app.get_session(U, sid).data["band"]:
        rev = app.get_session(U, sid).data["revision"]
        app.update_preferences(U, sid, {"kind": "size_band", "value": "medium"}, rev, True)
    return sid


def _op(app, sid, op):
    rev = app.get_session(U, sid).data["revision"]
    return app.update_preferences(U, sid, op, rev, True)


@needs_fixture
def test_lambda_one_equals_popularity_rank(ds, cfg):
    gp = GlobalPopularity(ds.catalog, cfg).fit(ds.history_before("validation"), ds.shoppers)
    for band in cfg.size_policy.bands:
        assert diverse_rank(gp, band, "x", None, 10, 1.0).frame_ids == gp.rank(band, "x", None).frame_ids


@needs_fixture
def test_variety_is_eligible_verified_and_more_varied(app, ds):
    sid = _sid(app)
    off = app.recommend_frames(U, sid)
    var = app.diverse_picks(U, sid, 0.6)
    assert var.status.value == "OK" and var.data["view"] == "variety"
    assert var.data["frame_ids"][0] == off.data["frame_ids"][0]
    assert var.data["verifier"]["passed"]
    rows = lambda ids: [{k: getattr(app.snap.get(f), k) for k in ("shape", "colour", "material", "frame_type")} for f in ids]
    assert intra_list_similarity(rows(var.data["frame_ids"])) <= intra_list_similarity(rows(off.data["frame_ids"]))


@needs_fixture
def test_variety_obeys_all_filters(app, ds):
    sid = _sid(app)
    band = app.get_session(U, sid).data["band"]
    cat = ds.catalog[ds.catalog["size_band"] == band]
    cols = list(cat["colour"].dropna().value_counts().index[:3])
    for c in cols:
        _op(app, sid, {"kind": "allow", "attribute": "colour", "value": c})
    _op(app, sid, {"kind": "exclude", "attribute": "material", "value": "metal"})
    _op(app, sid, {"kind": "budget", "value": 2500})
    r = app.diverse_picks(U, sid, 0.4)
    assert r.status.value in ("OK", "NO_MATCH")
    s = app._state(U, sid)
    assert verify_top10(r.data["frame_ids"], band, app._restrictions(s), app.snap).passed
    for f in r.data["frame_ids"]:
        fr = app.snap.get(f)
        assert fr.colour in cols and fr.material != "metal" and fr.price is not None and fr.price <= 2500


@needs_fixture
def test_official_list_unchanged_by_variety(app):
    sid = _sid(app)
    before = app.recommend_frames(U, sid).data["frame_ids"]
    app.diverse_picks(U, sid, 0.4)
    app.diverse_picks(U, sid, 0.8)
    assert app.recommend_frames(U, sid).data["frame_ids"] == before


@needs_fixture
@pytest.mark.parametrize("bad", [True, math.nan, 2.0, -1])
def test_variety_bad_lambda_and_other_owner_blocked_without_snapshot(app, bad):
    sid = _sid(app)
    n0 = app.repo.one("SELECT COUNT(*) n FROM recommendation_snapshot")["n"]
    assert app.diverse_picks(U, sid, bad).status.value == "BLOCK"
    assert app.diverse_picks("SYN00002", sid, 0.8).status.value == "BLOCK"
    assert app.repo.one("SELECT COUNT(*) n FROM recommendation_snapshot")["n"] == n0


@needs_fixture
def test_swap_works_from_a_variety_pick(app):
    sid = _sid(app)
    ids = app.diverse_picks(U, sid, 0.6).data["frame_ids"]
    f = app.snap.get(ids[-1])
    r = app.find_alternatives(U, sid, f.frame_id, {"shape": f.shape})
    assert r.status.value in ("OK", "NO_MATCH"), r.reasons
    assert "ORIGINAL_NOT_IN_CURRENT_SNAPSHOT" not in r.reasons


@needs_fixture
def test_ablation_runs_and_lambda1_is_official(ds, cfg):
    from framewise.evals.diversity_eval import run
    res = run(ds, cfg, lambdas=(1.0, 0.6), reps=50)
    assert res["lambda1_equals_official"] is True
    lam = res["lambdas"]
    assert lam["1.0"]["verifier_violations"] == 0 and lam["0.6"]["verifier_violations"] == 0
    assert lam["0.6"]["ils_mean"] <= lam["1.0"]["ils_mean"]
