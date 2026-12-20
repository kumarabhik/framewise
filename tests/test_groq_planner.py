"""Groq planner: same contract as Bedrock (screen first, one bounded call, validated output, no writes).
Every test uses a fake HTTP client; no network call is made and no real key is used."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from framewise.config import GROQ_DEFAULT_MODEL, ProviderConfig, load_config, provider_config
from framewise.data.adapter import load_dataset
from framewise.planner import GroqPlanner, make_planner

ROOT = Path(__file__).resolve().parents[1]
FAKE_KEY = "gsk_" + "x" * 40

GOLD = {"status": "OK", "constraints": [{"kind": "exclude", "attribute": "colour", "value": "gold"}],
        "budget": {"max_amount": 2500, "inclusive": True}, "skills": ["update_preferences", "recommend_frames"]}


class Resp:
    def __init__(self, code, body, headers=None):
        self.status_code, self._body, self.headers = code, body, headers or {"x-request-id": "req_1"}

    def json(self):
        return self._body


class FakeHttp:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    def post(self, url, headers=None, json=None, timeout=None):  # noqa: A002 - mirrors httpx
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        if self.exc:
            raise self.exc
        return self.resp


def _tool(payload, tokens=(150, 30)):
    return Resp(200, {"choices": [{"message": {"tool_calls": [
        {"type": "function", "function": {"name": "submit_plan", "arguments": json.dumps(payload)}}]}}],
        "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1], "total_time": 0.05}})


def _cfg(**kw):
    base = dict(name="groq", api_key_env="GROQ_API_KEY", enabled=True, model_id=GROQ_DEFAULT_MODEL)
    return ProviderConfig(**(base | kw))


def test_provider_config_selects_groq_only_with_a_key():
    on = provider_config({}, {"FRAMEWISE_PROVIDER": "groq", "GROQ_API_KEY": FAKE_KEY})
    assert on.name == "groq" and on.enabled and on.model_id == GROQ_DEFAULT_MODEL and on.region is None
    assert FAKE_KEY not in on.model_dump_json()  # the key is never stored in config
    off = provider_config({}, {"FRAMEWISE_PROVIDER": "groq", "GROQ_API_KEY": "  "})
    assert off.name == "groq" and not off.enabled
    killed = provider_config({}, {"FRAMEWISE_PROVIDER": "groq", "GROQ_API_KEY": FAKE_KEY, "ENABLE_BEDROCK": "0"})
    assert not killed.enabled  # the kill switch disables any planner provider
    model = provider_config({}, {"FRAMEWISE_PROVIDER": "groq", "GROQ_API_KEY": FAKE_KEY, "FRAMEWISE_GROQ_MODEL": "m2"})
    assert model.model_id == "m2"
    assert provider_config({}, {}).name == "bedrock"


def test_plan_ok_is_validated_and_records_tokens():
    http = FakeHttp(_tool(GOLD))
    out = GroqPlanner(_cfg(), client=http, env={"GROQ_API_KEY": FAKE_KEY}).plan("no gold please, under 2500")
    assert out.call.status == "OK" and out.check.decision == "ACCEPT"
    assert (out.call.input_tokens, out.call.output_tokens) == (150, 30)
    assert out.call.cost is None and out.call.cost_basis.startswith("UNMEASURED")  # no configured rate
    assert len(http.calls) == 1
    body = http.calls[0]["json"]
    assert body["tool_choice"]["function"]["name"] == "submit_plan" and body["temperature"] == 0
    assert http.calls[0]["headers"]["Authorization"] == f"Bearer {FAKE_KEY}"


def test_invented_budget_is_rejected_by_the_deterministic_check():
    bad = GOLD | {"budget": {"max_amount": 9999}}
    out = GroqPlanner(_cfg(), client=FakeHttp(_tool(bad)), env={"GROQ_API_KEY": FAKE_KEY}).plan("no gold, under 2500")
    assert out.check.decision == "REJECT" and "BUDGET_NOT_STATED_IN_TEXT" in out.check.reasons


@pytest.mark.parametrize("text", ["my sph is -2.5", "mail me at a@b.com", "call 9876543210"])
def test_private_text_is_never_sent(text):
    http = FakeHttp(_tool(GOLD))
    out = GroqPlanner(_cfg(), client=http, env={"GROQ_API_KEY": FAKE_KEY}).plan(text)
    assert out.call.status == "BLOCKED_INPUT" and http.calls == []


@pytest.mark.parametrize("resp,exc,status", [
    (Resp(401, {"error": {"message": f"Invalid API Key {FAKE_KEY}"}}), None, "DENIED"),
    (Resp(404, {"error": {"message": "model not found"}}), None, "NOT_FOUND"),
    (Resp(429, {"error": {"message": "rate limited"}}), None, "UNAVAILABLE"),
    (Resp(503, {}), None, "UNAVAILABLE"),
    (None, TimeoutError("ReadTimeout"), "TIMEOUT"),
    (None, RuntimeError(f"boom {FAKE_KEY}"), "ERROR"),
    (Resp(200, {"choices": [{"message": {"content": "sure! no gold"}}]}), None, "INVALID_OUTPUT"),
    (_tool({"status": "OK", "constraints": [], "skills": [], "product_id": "X1"}), None, "INVALID_OUTPUT"),
])
def test_failures_become_typed_statuses_and_never_leak_the_key(resp, exc, status):
    out = GroqPlanner(_cfg(), client=FakeHttp(resp, exc), env={"GROQ_API_KEY": FAKE_KEY}).plan("no gold")
    assert out.call.status == status and out.plan is None
    assert FAKE_KEY not in out.call.model_dump_json()


def test_missing_key_or_disabled_makes_no_call():
    http = FakeHttp(_tool(GOLD))
    assert GroqPlanner(_cfg(), client=http, env={}).plan("no gold").call.status == "NOT_CONFIGURED"
    assert GroqPlanner(_cfg(enabled=False), client=http, env={"GROQ_API_KEY": FAKE_KEY}).plan("no gold").call.status == "DISABLED"
    assert http.calls == []
    assert isinstance(make_planner(_cfg()), GroqPlanner)


@pytest.fixture()
def groq_app(tmp_path, monkeypatch):
    from framewise.app import Framewise
    monkeypatch.setenv("GROQ_API_KEY", FAKE_KEY)
    cfg = load_config(ROOT / "config" / "fixture.yaml", env={})
    ds = load_dataset(ROOT / "data" / "synthetic", cfg)
    a = Framewise(ds, cfg.model_copy(update={"provider": _cfg()}), str(tmp_path / "g.sqlite3"))
    yield a
    a.close()


def test_interpret_and_search_use_groq_without_writing(groq_app):
    a = "SYN00001"
    sid = groq_app.create_session(a, a).data["session_id"]
    groq_app.planner_client = FakeHttp(_tool(GOLD))
    before = groq_app.repo.count("preference_event")
    r = groq_app.interpret_text(a, sid, "no gold please, under 2500")
    assert r.data["path"] == "groq" and r.data["provider_status"] == "OK"
    assert r.data["provider_outcome"] == "SIMULATED_PROVIDER_SUCCESS"  # fake client is never reported as live
    assert {"kind": "exclude", "attribute": "colour", "value": "gold"} in r.data["proposed_ops"]
    steps = groq_app.repo.get_trace(r.trace_id)
    g = [s for s in steps if s["skill"] == "groq_plan"][0]
    assert g["provider"] == "groq-SIMULATED" and g["tokens_in"] == 150
    assert FAKE_KEY not in json.dumps(steps, default=str)
    s = groq_app.ai_search(a, sid, "no gold please, under 2500")
    assert s.status.value in ("OK", "NO_MATCH")
    assert groq_app.repo.count("preference_event") == before  # proposals and search never write preferences
