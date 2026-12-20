"""Clearing a chosen size (guarded `clear_size_band`): back to the size on file, or to "choose a size"."""
from __future__ import annotations

from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset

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
    a = Framewise(ds, cfg, str(tmp_path / "s.sqlite3"))
    yield a
    a.close()


def _op(app, who, sid, op, confirmed=True, actor=None):
    rev = app.get_session(who, sid).data["revision"]
    return app.update_preferences(actor or who, sid, op, rev, confirmed)


def test_guest_clears_chosen_size_and_is_asked_again(app):
    g = "GUEST-abc123"
    sid = app.create_session(g, g).data["session_id"]
    assert app.get_session(g, sid).data["band"] is None
    assert _op(app, g, sid, {"kind": "size_band", "value": "medium"}).status.value == "OK"
    s = app.get_session(g, sid).data
    assert s["band"] == "medium" and s["band_source"] == "chosen"
    assert _op(app, g, sid, {"kind": "clear_size_band"}).status.value == "OK"
    s = app.get_session(g, sid).data
    assert s["band"] is None and s["band_source"] is None
    r = app.recommend_frames(g, sid)
    assert r.status.value == "ASK" and "SIZE_BAND_UNKNOWN" in r.reasons and r.data["frame_ids"] == []


def test_known_shopper_falls_back_to_size_on_file(app, ds):
    who = next(s for s in ds.shoppers["shopper_id"] if ds.shopper_band(s))
    on_file = ds.shopper_band(who)
    other = next(b for b in app.cfg.size_policy.bands if b != on_file)
    sid = app.create_session(who, who).data["session_id"]
    assert app.get_session(who, sid).data["band_source"] == "recorded"
    _op(app, who, sid, {"kind": "size_band", "value": other})
    assert app.get_session(who, sid).data["band"] == other
    _op(app, who, sid, {"kind": "clear_size_band"})
    s = app.get_session(who, sid).data
    assert s["band"] == on_file and s["band_source"] == "recorded"
    ids = app.recommend_frames(who, sid).data["frame_ids"]
    assert ids and all(app.snap.get(i).size_band == on_file for i in ids)


def test_clear_size_needs_owner_and_confirmation(app):
    g = "GUEST-def456"
    sid = app.create_session(g, g).data["session_id"]
    _op(app, g, sid, {"kind": "size_band", "value": "large"})
    rev = app.get_session(g, sid).data["revision"]
    assert _op(app, g, sid, {"kind": "clear_size_band"}, confirmed=False).status.value == "BLOCK"
    assert _op(app, g, sid, {"kind": "clear_size_band"}, actor="GUEST-intruder").status.value == "BLOCK"
    s = app.get_session(g, sid).data
    assert s["band"] == "large" and s["revision"] == rev


def test_stale_snapshot_cannot_be_used_after_size_cleared(app):
    g = "GUEST-ghi789"
    sid = app.create_session(g, g).data["session_id"]
    _op(app, g, sid, {"kind": "size_band", "value": "medium"})
    fid = app.recommend_frames(g, sid).data["frame_ids"][0]
    _op(app, g, sid, {"kind": "clear_size_band"})
    r = app.find_alternatives(g, sid, fid, {})
    assert r.status.value in ("BLOCK", "ASK")
