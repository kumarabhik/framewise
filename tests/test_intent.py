"""intent_popularity: prior browsing lifts popularity. Past-only, eligibility first, exact fallback without browsing."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.rank.intent import IntentPopularity
from framewise.rank.popularity import GlobalPopularity
from framewise.schemas import Restrictions

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "synthetic"
pytestmark = pytest.mark.skipif(not (DATA / "catalog.csv").exists(), reason="fixture not extracted")
T0 = pd.Timestamp("2026-06-01", tz="UTC")


@pytest.fixture(scope="module")
def cfg():
    return load_config(ROOT / "config" / "fixture.yaml")


@pytest.fixture(scope="module")
def ds(cfg):
    return load_dataset(DATA, cfg)


def _ev(rows):
    return pd.DataFrame(rows, columns=["shopper_id", "frame_id", "event_type", "ts"])


def _tail_frame(gp, band):
    """A real in-band frame that popularity alone ranks last, so any lift is visible."""
    cand = np.flatnonzero(gp.band == band)
    return str(gp.ids[cand[np.argmin(gp.p0[cand])]])


@pytest.fixture(scope="module")
def setup(ds, cfg):
    hist = ds.history_before("validation")
    gp = GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers)
    return hist, gp


def test_no_browsing_is_exactly_popularity(ds, cfg, setup):
    hist, gp = setup
    ip = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, None)
    for band in ("small", "medium", "large"):
        assert ip.rank_for("S-none", band).frame_ids == gp.rank(band, "x").frame_ids


def test_browsed_frame_is_lifted_and_cart_beats_view(ds, cfg, setup):
    hist, gp = setup
    f1 = _tail_frame(gp, "medium")
    assert f1 not in gp.rank("medium", "x").frame_ids
    ip = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, _ev([("U1", f1, "add_to_cart", T0)]), T0 + pd.Timedelta(days=1))
    top = ip.rank_for("U1", "medium")
    assert top.frame_ids[0] == f1 and top.model == "intent_popularity"
    assert ip.browsed("U1") == {f1} and ip.rank_for("U2", "medium").frame_ids == gp.rank("medium", "x").frame_ids
    cand = np.flatnonzero(gp.band == "medium")
    a, b = (str(gp.ids[i]) for i in cand[np.argsort(gp.p0[cand])[:2]])
    ip2 = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, _ev([("U", a, "view", T0), ("U", b, "add_to_cart", T0)]),
                                               T0 + pd.Timedelta(days=1))
    r = ip2.rank_for("U", "medium").frame_ids
    assert r.index(b) < r.index(a)


def test_only_events_before_cutoff_and_only_intent_types_count(ds, cfg, setup):
    hist, gp = setup
    f = _tail_frame(gp, "medium")
    cut = T0
    ev = _ev([("U", f, "view", cut), ("U", f, "try_on", cut + pd.Timedelta(days=3)),  # at/after cutoff
              ("U", f, "order", cut - pd.Timedelta(days=1)), ("U", f, "return", cut - pd.Timedelta(days=1)),
              ("U", "NOT-A-SKU", "view", cut - pd.Timedelta(days=1))])
    ip = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, ev, cut)
    assert ip.intent == {} and ip.rank_for("U", "medium").frame_ids == gp.rank("medium", "x").frame_ids


def test_older_browsing_decays(ds, cfg, setup):
    hist, _ = setup
    f = str(ds.catalog["frame_id"].iloc[0])
    cut = T0
    ip = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, _ev([("A", f, "view", cut - pd.Timedelta(days=1)),
                                                                     ("B", f, "view", cut - pd.Timedelta(days=121))]), cut)
    wa, wb = ip.intent["A"][1][0], ip.intent["B"][1][0]
    assert wa == pytest.approx(0.5 ** (1 / 60)) and wb == pytest.approx(0.5 ** (121 / 60)) and wa > wb


def test_eligibility_still_comes_first(ds, cfg, setup):
    hist, gp = setup
    out_band = _tail_frame(gp, "large")
    inb = _tail_frame(gp, "medium")
    ev = _ev([("U", out_band, "add_to_cart", T0), ("U", inb, "add_to_cart", T0)])
    ip = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, ev, T0 + pd.Timedelta(days=1))
    top = ip.rank_for("U", "medium").frame_ids
    assert out_band not in top and inb in top
    colour = ds.catalog.set_index("frame_id").loc[inb, "colour"]
    hidden = ip.rank_for("U", "medium", Restrictions(exclusions={"colour": [str(colour)]})).frame_ids
    assert inb not in hidden and len(hidden) == 10


def test_app_falls_back_when_no_browsing_data(ds, cfg, tmp_path):
    from framewise.app import Framewise
    c2 = cfg.model_copy(deep=True)
    c2.scoring.champion = "intent_popularity"
    a = Framewise(ds, c2, str(tmp_path / "i.sqlite3"))
    try:
        assert a.champion == "global_popularity" and a.model_status == "INTENT_DATA_UNAVAILABLE_FALLBACK"
    finally:
        a.close()


def test_app_serves_intent_with_reason_and_verified_list(ds, cfg, tmp_path, setup):
    from framewise.app import Framewise
    _, gp = setup
    c2 = cfg.model_copy(deep=True)
    c2.scoring.champion = "intent_popularity"
    who = str(ds.shoppers["shopper_id"].iloc[0])
    band = ds.shopper_band(who) or "medium"
    f = _tail_frame(gp, band)
    d2 = load_dataset(DATA, cfg)
    d2.interactions = _ev([(who, f, "try_on", T0)])
    a = Framewise(d2, c2, str(tmp_path / "j.sqlite3"))
    try:
        sid = a.create_session(who, who).data["session_id"]
        if a.get_session(who, sid).data["band"] is None:
            rev = a.get_session(who, sid).data["revision"]
            a.update_preferences(who, sid, {"kind": "size_band", "value": band}, rev, True)
        r = a.recommend_frames(who, sid)
        assert r.status.value == "OK" and r.data["model"] == "intent_popularity" and r.data["verifier"]["passed"]
        assert f in r.data["frame_ids"] and "looked at this frame before" in r.data["reasons"][f][0]
    finally:
        a.close()


def test_tournament_reports_gate_and_leaves_non_browsers_unchanged(ds, cfg, tmp_path):
    from framewise.evals.intent_tournament import run_intent_tournament
    d2 = load_dataset(DATA, cfg)
    q = d2.split_purchases("validation").head(300)
    cut = d2.split_start("validation")
    # synthetic browsing for 100 validation buyers: a view of what they later buy, one day before the cutoff
    d2.interactions = _ev([(s, f, "view", cut - pd.Timedelta(days=1)) for s, f in zip(q.shopper_id[:100], q.frame_id[:100])])
    r = run_intent_tournament(d2, cfg, "validation", report_dir=str(tmp_path), reps=100)
    m = r["models"]
    assert m["intent_popularity"]["violations"] == 0 and r["cold_delta"] == 0.0
    assert m["intent_popularity"]["not_browsed"] == m["global_popularity"]["not_browsed"]
    assert m["intent_popularity"]["hit_at_10"] > m["global_popularity"]["hit_at_10"]
    assert set(r["gate"]) == {"ci_lower_gt_0", "delta_ge_1pp", "zero_violations", "no_material_cold_decline",
                              "latency_within_dev_target"}
    with pytest.raises(ValueError):
        run_intent_tournament(d2, cfg, "train", report_dir=str(tmp_path))
