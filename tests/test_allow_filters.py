"""Multi-select "Only" filters (guarded `allow` ops = any of the ticked values).

Happy path, undo, unknown values, conflicts with exclusions, invalid input, merge with typed search,
swap respects them, and the independent verifiers catch a forged frame outside the ticked set.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.schemas import Restrictions
from framewise.search import merge_filters
from framewise.verify.rank import passes, verify_top10

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")
U = "SYN00001"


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
        _op(app, sid, {"kind": "size_band", "value": "medium"})
    return sid


def _op(app, sid, op):
    rev = app.get_session(U, sid).data["revision"]
    return app.update_preferences(U, sid, op, rev, True)


def _top_colours(ds, band, n=3):
    cat = ds.catalog[ds.catalog["size_band"] == band]
    return list(cat["colour"].dropna().value_counts().index[:n])


def test_three_colours_any_of(app, ds):
    sid = _sid(app)
    band = app.get_session(U, sid).data["band"]
    cols = _top_colours(ds, band, 3)
    for c in cols:
        assert _op(app, sid, {"kind": "allow", "attribute": "colour", "value": c}).status.value == "OK"
    s = app.get_session(U, sid).data
    assert s["allows"] == {"colour": sorted(cols)} and s["locks"] == {}
    r = app.recommend_frames(U, sid)
    assert r.status.value == "OK", r.reasons
    ids = r.data["frame_ids"]
    assert ids and {app.snap.get(i).colour for i in ids} <= set(cols)
    # more than one of the ticked colours actually appears (any-of, not a single lock)
    assert len({app.snap.get(i).colour for i in ids}) >= 2


def test_untick_one_value_keeps_the_rest(app, ds):
    sid = _sid(app)
    band = app.get_session(U, sid).data["band"]
    a, b, c = _top_colours(ds, band, 3)
    for v in (a, b, c):
        _op(app, sid, {"kind": "allow", "attribute": "colour", "value": v})
    # the web's untick: clear the attribute, then re-save the remaining values
    _op(app, sid, {"kind": "clear", "attribute": "colour"})
    for v in (a, c):
        _op(app, sid, {"kind": "allow", "attribute": "colour", "value": v})
    assert app.get_session(U, sid).data["allows"] == {"colour": sorted([a, c])}
    ids = app.recommend_frames(U, sid).data["frame_ids"]
    assert {app.snap.get(i).colour for i in ids} <= {a, c}
    _op(app, sid, {"kind": "clear", "attribute": "colour"})
    assert app.get_session(U, sid).data["allows"] == {}


def test_multi_shape_and_material(app, ds):
    sid = _sid(app)
    band = app.get_session(U, sid).data["band"]
    cat = ds.catalog[ds.catalog["size_band"] == band]
    shapes = list(cat["shape"].dropna().value_counts().index[:3])
    mats = list(cat["material"].dropna().value_counts().index[:2])
    for v in shapes:
        _op(app, sid, {"kind": "allow", "attribute": "shape", "value": v})
    for v in mats:
        _op(app, sid, {"kind": "allow", "attribute": "material", "value": v})
    r = app.recommend_frames(U, sid)
    for i in r.data["frame_ids"]:
        f = app.snap.get(i)
        assert f.shape in shapes and f.material in mats


def test_allow_conflicting_with_exclusion_needs_review(app, ds):
    sid = _sid(app)
    c = _top_colours(ds, app.get_session(U, sid).data["band"], 1)[0]
    _op(app, sid, {"kind": "exclude", "attribute": "colour", "value": c})
    rev = app.get_session(U, sid).data["revision"]
    r = app.update_preferences(U, sid, {"kind": "allow", "attribute": "colour", "value": c}, rev, True)
    assert r.status.value == "REVIEW"
    s = app.get_session(U, sid).data
    assert s["allows"] == {} and s["revision"] == rev


@pytest.mark.parametrize("op", [
    {"kind": "allow", "attribute": "size_band", "value": "medium"},   # not a style attribute
    {"kind": "allow", "attribute": "brand", "value": "x"},
    {"kind": "allow", "attribute": "colour", "value": ""},
    {"kind": "allow", "attribute": "colour", "value": None},
])
def test_invalid_allow_blocked_without_write(app, op):
    sid = _sid(app)
    rev = app.get_session(U, sid).data["revision"]
    assert app.update_preferences(U, sid, op, rev, True).status.value == "BLOCK"
    assert app.get_session(U, sid).data["revision"] == rev


def test_unconfirmed_or_other_owner_allow_blocked(app):
    sid = _sid(app)
    rev = app.get_session(U, sid).data["revision"]
    op = {"kind": "allow", "attribute": "colour", "value": "black"}
    assert app.update_preferences(U, sid, op, rev, False).status.value == "BLOCK"
    assert app.update_preferences("SYN00002", sid, op, rev, True).status.value == "BLOCK"
    assert app.get_session(U, sid).data["allows"] == {}


def test_unknown_value_never_passes_allow(app):
    from framewise.rank.popularity import GlobalPopularity  # noqa: F401  (mask path covered via recommend)
    from framewise.verify.rank import FrameFact
    f = FrameFact("X1", "medium", "round", None, "metal", "full_rim", 1000.0, 50.0, 18.0)
    r = Restrictions(allows={"colour": ["black", "brown", "blue"]})
    assert "ALLOW_VIOLATION:colour" in passes(f, "medium", r)
    ok = FrameFact("X2", "medium", "round", "brown", "metal", "full_rim", 1000.0, 50.0, 18.0)
    assert passes(ok, "medium", r) == []


def test_verifier_catches_forged_frame_outside_allow(app, ds):
    band = "medium"
    cat = ds.catalog[(ds.catalog["size_band"] == band) & ds.catalog["colour"].notna()]
    cols = list(cat["colour"].value_counts().index[:2])
    good = list(cat[cat["colour"].isin(cols)]["frame_id"][:10])
    bad = cat[~cat["colour"].isin(cols)]["frame_id"].iloc[0]
    r = Restrictions(allows={"colour": cols})
    assert len(good) == 10 and verify_top10(good, band, r, app.snap).passed
    chk = verify_top10(good[:9] + [bad], band, r, app.snap)
    assert not chk.passed and any("ALLOW_VIOLATION" in x for x in chk.failures)


def test_typed_search_must_stay_inside_saved_allow():
    saved = Restrictions(allows={"colour": ["black", "brown"]})
    merged, conflicts = merge_filters(saved, [{"kind": "lock", "attribute": "colour", "value": "black"}])
    assert not conflicts and merged.locks == {"colour": "black"} and merged.allows == {"colour": ["black", "brown"]}
    merged, conflicts = merge_filters(saved, [{"kind": "lock", "attribute": "colour", "value": "red"}])
    assert merged is None and conflicts == ["QUERY_OUTSIDE_SAVED_ALLOW:colour"]


def test_swap_alternatives_stay_inside_allow(app, ds):
    sid = _sid(app)
    band = app.get_session(U, sid).data["band"]
    cols = _top_colours(ds, band, 3)
    for c in cols:
        _op(app, sid, {"kind": "allow", "attribute": "colour", "value": c})
    ids = app.recommend_frames(U, sid).data["frame_ids"]
    f = app.snap.get(ids[0])
    r = app.find_alternatives(U, sid, f.frame_id, {"shape": f.shape})
    assert r.status.value in ("OK", "NO_MATCH"), r.reasons
    for alt in r.data.get("alternatives", []):
        assert app.snap.get(alt["frame_id"]).colour in cols


def test_check_swap_rejects_alternative_outside_allow(app, ds, cfg):
    from framewise.verify.swap import check_swap
    band = "medium"
    cat = ds.catalog[(ds.catalog["size_band"] == band) & ds.catalog["colour"].notna() & ds.catalog["shape"].notna()]
    orig = cat.iloc[0]
    shape, col = orig["shape"], orig["colour"]
    outside = cat[(cat["shape"] == shape) & (cat["colour"] != col)]
    if outside.empty:
        pytest.skip("no same-shape frame in another colour")
    locks = {"shape": shape}
    r = Restrictions(locks=locks, allows={"colour": [col]})
    forged = {"original_id": orig["frame_id"], "locks": locks, "mode": "style",
              "alternatives": [{"frame_id": outside["frame_id"].iloc[0]}]}
    o = cfg.optical
    chk = check_swap(forged, band, locks, r, None, app.snap, cfg.swap.style_weights, cfg.swap.similarity_floor,
                     o.threshold_mm, o.tolerance, o.assumed_index)
    assert not chk.passed and any("ALLOW_VIOLATION" in x for x in chk.failures)
