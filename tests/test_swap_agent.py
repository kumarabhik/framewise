"""Regret Swap + agent-path tests (fixture data only; no network, no ODIN rows)."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from framewise.config import ProviderConfig, load_config
from framewise.data.adapter import load_dataset
from framewise.schemas import LOCK_KEYS, Restrictions
from framewise.swap.optics import eye_estimate
from framewise.swap.search import find_alternatives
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


# ---------------- step 2: per-eye arithmetic, index scenarios (design §6.1) ----------------
@pytest.mark.parametrize("n,delta", [(1.50, 1.830), (1.67, 1.366), (1.74, 1.236)])
def test_index_scenarios_delta(n, delta):
    d = eye_estimate(-6, 54, 18, 30, n)["sag_mm"] - eye_estimate(-6, 49, 18, 30, n)["sag_mm"]
    assert d == pytest.approx(delta, abs=1e-3)


@pytest.mark.parametrize("n,power", [(1.50, 3.279), (1.67, 4.393), (1.74, 4.852)])
def test_one_mm_trigger_power(n, power):
    """Power at which the 54->49 mm swap first reaches the 1.0 mm illustrative threshold."""
    unit = eye_estimate(-1, 54, 18, 30, n)["sag_mm"] - eye_estimate(-1, 49, 18, 30, n)["sag_mm"]
    assert 1.0 / unit == pytest.approx(power, abs=1e-3)


@pytest.mark.parametrize("pd_e", [26.0, 30.0, 36.0])
def test_per_eye_decentration_is_symmetric_in_distance(pd_e):
    e = eye_estimate(-4, 52, 18, pd_e, 1.5)
    assert e["d_mm"] == pytest.approx(abs(35 - pd_e)) and e["r_mm"] == pytest.approx(26 + abs(35 - pd_e))


# ---------------- step 3: four exact locks, no size lock, budget/exclusions separate ----------------
def _locks(ds, fid):
    cat = ds.catalog.set_index("frame_id")
    return {k: cat.loc[fid, k] for k in LOCK_KEYS}


def test_lock_keys_are_exactly_four_and_exclude_size():
    assert LOCK_KEYS == ("shape", "colour", "material", "frame_type")
    assert "size_band" not in LOCK_KEYS


@pytest.mark.parametrize("attr", ["size_band", "price_inr", "frame_width_mm", "brand"])
def test_guard_rejects_lock_on_non_style_attribute(app, attr):
    d = app.create_session("SYN00001", "SYN00001").data
    r = app.update_preferences("SYN00001", d["session_id"], {"kind": "lock", "attribute": attr, "value": "x"},
                               d["revision"], True)
    assert r.status.value == "BLOCK" and "INVALID_ATTRIBUTE" in r.reasons


def test_every_alternative_matches_all_locks_exactly(ds, cfg):
    locks = _locks(ds, "FW0001")
    res = find_alternatives("FW0001", "medium", locks, Restrictions(locks=locks), None, ds.catalog, cfg)
    cat = ds.catalog.set_index("frame_id")
    for a in res["alternatives"]:
        assert all(cat.loc[a["frame_id"], k] == v for k, v in locks.items())
        assert cat.loc[a["frame_id"], "size_band"] == "medium"
    assert res["locks"] == locks


def test_budget_and_exclusion_applied_without_relaxing_locks(ds, cfg):
    locks = _locks(ds, "FW0001")
    r = Restrictions(locks=locks, budget_max=1000.0)  # below every same-lock candidate
    res = find_alternatives("FW0001", "medium", locks, r, None, ds.catalog, cfg, preferred_width_mm=133)
    assert res["status"] == "NO_MATCH" and "LOCKS_NOT_RELAXED" in res["reasons"]
    assert res["funnel"]["after_budget"] == 0
    assert any(x.startswith("EMPTY_AT:after_budget") for x in res["reasons"])


# ---------------- step 4: within-band preferred-width fallback ----------------
def _chk(app, res, locks, rx, pw):
    o = app.cfg.optical
    return check_swap(res, "medium", locks, Restrictions(locks=locks), rx, app.snap, app.cfg.swap.style_weights,
                      app.cfg.swap.similarity_floor, o.threshold_mm, o.tolerance, o.assumed_index,
                      preferred_width_mm=pw, widths=app.widths)


def test_width_fallback_when_optics_abstain(app, ds, cfg):
    locks = _locks(ds, "FW0001")  # FW0001 is 139 mm; FW0002 is 136 mm, same locks, same band, pricier
    res = find_alternatives("FW0001", "medium", locks, Restrictions(locks=locks), None, ds.catalog, cfg,
                            preferred_width_mm=133)
    assert res["mode"] == "width_fallback"
    a = res["alternatives"][0]
    assert a["kind"] == "closer_width_fallback" and a["delta_max_mm"] is None
    assert "CLOSER_PREFERRED_WIDTH_WITHIN_BAND" in res["reasons"]
    assert _chk(app, res, locks, None, 133).passed


@pytest.mark.parametrize("mutation", ["farther_width", "no_preference", "optical_claim"])
def test_width_checker_catches_mutation(app, ds, cfg, mutation):
    locks = _locks(ds, "FW0001")
    res = find_alternatives("FW0001", "medium", locks, Restrictions(locks=locks), None, ds.catalog, cfg,
                            preferred_width_mm=133)
    bad, pw = copy.deepcopy(res), 133
    if mutation == "farther_width":
        pw = 145  # FW0002 (136) is not closer to 145 than FW0001 (139)
    elif mutation == "no_preference":
        pw = None
    else:
        bad["alternatives"][0]["delta_max_mm"] = 1.5
    assert not _chk(app, bad, locks, None, pw).passed


def test_no_width_preference_no_width_fallback(ds, cfg):
    locks = _locks(ds, "FW0001")
    res = find_alternatives("FW0001", "medium", locks, Restrictions(locks=locks), None, ds.catalog, cfg)
    assert all(a["kind"] != "closer_width_fallback" for a in res["alternatives"])


@pytest.mark.parametrize("val,ok", [("133", True), ("13.3", False), ("nan", False), ("abc", False), ("400", False)])
def test_preferred_width_is_guarded(app, val, ok):
    d = app.create_session("SYN00001", "SYN00001").data
    r = app.update_preferences("SYN00001", d["session_id"], {"kind": "preferred_width", "value": val},
                               d["revision"], True)
    assert (r.status.value == "OK") is ok
    if not ok:
        assert "INVALID_WIDTH" in r.reasons


def test_controller_uses_guarded_width_preference(app):
    a = "SYN00001"
    d = app.create_session(a, a).data
    sid = d["session_id"]
    assert app.update_preferences(a, sid, {"kind": "preferred_width", "value": "133"}, d["revision"],
                                  True).status.value == "OK"
    r = app.find_alternatives(a, sid, "FW0001", {}, selection_source="catalogue")
    assert r.status.value in ("OK", "NO_MATCH")
    assert r.data["preferred_width_mm"] == 133.0 and "funnel" in r.data


# ---------------- step 5: Bedrock path through interpret_text with a fake client ----------------
class FakeClient:
    def __init__(self, response=None, exc=None):
        self.response, self.exc, self.calls = response, exc, []

    def converse(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.response


def _tool(payload, tokens=(120, 40)):
    return {"output": {"message": {"content": [{"toolUse": {"name": "submit_plan", "input": payload}}]}},
            "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1]}, "metrics": {"latencyMs": 5},
            "ResponseMetadata": {"RequestId": "req-1"}}


@pytest.fixture()
def bedrock_app(ds, cfg, tmp_path):
    from framewise.app import Framewise
    c2 = cfg.model_copy(update={"provider": ProviderConfig(enabled=True, region="ap-south-1", model_id="test-model")})
    a = Framewise(ds, c2, str(tmp_path / "b.sqlite3"))
    yield a
    a.close()


GOLD = {"status": "OK", "constraints": [{"kind": "exclude", "attribute": "colour", "value": "gold"}],
        "budget": {"max_amount": 2500, "inclusive": True}, "skills": ["update_preferences", "recommend_frames"]}


def test_interpret_text_bedrock_success_records_tokens_and_never_writes(bedrock_app):
    a = "SYN00001"
    sid = bedrock_app.create_session(a, a).data["session_id"]
    bedrock_app.planner_client = FakeClient(_tool(GOLD))
    before = bedrock_app.repo.count("preference_event")
    r = bedrock_app.interpret_text(a, sid, "no gold please, under 2500")
    assert r.data["path"] == "bedrock" and r.data["provider_status"] == "OK"
    assert {"kind": "exclude", "attribute": "colour", "value": "gold"} in r.data["proposed_ops"]
    assert r.data["requires_confirmation"] is True
    assert bedrock_app.repo.count("preference_event") == before  # proposal only
    assert len(bedrock_app.planner_client.calls) == 1
    steps = bedrock_app.repo.get_trace(r.trace_id)
    bed = [s for s in steps if s["skill"] == "bedrock_plan"][0]
    assert bed["tokens_in"] == 120 and bed["tokens_out"] == 40


def test_interpret_text_provider_failure_falls_back_honestly(bedrock_app):
    a = "SYN00001"
    sid = bedrock_app.create_session(a, a).data["session_id"]
    bedrock_app.planner_client = FakeClient(exc=TimeoutError("read timeout"))
    r = bedrock_app.interpret_text(a, sid, "no gold please")
    assert r.data["path"] == "deterministic_parser"
    assert r.data["provider_status"] != "OK"  # failure reported, not dressed up as success
    assert {"kind": "exclude", "attribute": "colour", "value": "gold"} in r.data["proposed_ops"]


def test_interpret_text_rejects_hallucinated_value_from_provider(bedrock_app):
    a = "SYN00001"
    sid = bedrock_app.create_session(a, a).data["session_id"]
    bad = {**GOLD, "constraints": [{"kind": "lock", "attribute": "colour", "value": "unobtainium"}], "budget": None}
    bedrock_app.planner_client = FakeClient(_tool(bad))
    r = bedrock_app.interpret_text(a, sid, "something shiny")
    assert not any(op.get("value") == "unobtainium" for op in r.data["proposed_ops"]) or r.status.value == "ASK"


def test_interpret_text_other_owner_blocked_before_provider(bedrock_app):
    sid = bedrock_app.create_session("SYN00001", "SYN00001").data["session_id"]
    fc = FakeClient(_tool(GOLD))
    bedrock_app.planner_client = fc
    r = bedrock_app.interpret_text("SYN00002", sid, "no gold")
    assert r.status.value == "BLOCK" and fc.calls == []


# ---- semantic cross-check: schema-valid model output that misreads intent must ASK (live failure, 19 Dec) ----
@pytest.mark.parametrize("text,payload,reason", [
    ("black ya brown chahiye, 3000 tak",
     {"status": "OK", "constraints": [{"kind": "prefer", "attribute": "colour", "value": "black"}],
      "budget": {"max_amount": 3000, "inclusive": True}, "skills": ["update_preferences"]},
     "MULTIPLE_PREFERRED_VALUES:colour"),
    ("gold nahi chahiye",
     {"status": "OK", "constraints": [{"kind": "prefer", "attribute": "colour", "value": "gold"}],
      "budget": None, "skills": ["update_preferences"]},
     "MODEL_FLIPPED_NEGATION:gold"),
    ("no gold, under 2500",
     {"status": "OK", "constraints": [{"kind": "exclude", "attribute": "colour", "value": "gold"}],
      "budget": {"max_amount": 25000, "inclusive": True}, "skills": ["update_preferences"]},
     "BUDGET_DISAGREES_WITH_TEXT"),
])
def test_model_plan_semantic_crosscheck_forces_ask(bedrock_app, text, payload, reason):
    sid = bedrock_app.create_session("SYN00001", "SYN00001").data["session_id"]
    bedrock_app.planner_client = FakeClient(_tool(payload))
    r = bedrock_app.interpret_text("SYN00001", sid, text)
    assert r.status.value == "ASK" and reason in r.reasons, (r.status, r.reasons)
    assert bedrock_app.repo.count("preference_event") == 0
