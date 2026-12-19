"""Offline tests for the Bedrock planner. A fake client stands in for bedrock-runtime."""

from __future__ import annotations

import pytest

from framewise.config import ProviderConfig, load_raw_config, provider_config
from framewise.planner import (
    BedrockPlanner,
    IntentPlan,
    screen_input,
    stated_amounts,
    validate_plan,
)

ENABLED = ProviderConfig(enabled=True, region="ap-south-1", model_id="test-model")


class FakeClient:
    def __init__(self, response=None, exc=None):
        self.response, self.exc, self.calls = response, exc, []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.exc:
            raise self.exc
        return self.response


def tool_response(payload, tokens=(120, 40)):
    return {
        "output": {"message": {"content": [{"toolUse": {"name": "submit_plan", "input": payload}}]}},
        "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1]},
        "metrics": {"latencyMs": 800},
        "ResponseMetadata": {"RequestId": "req-1"},
    }


GOLD_2500 = {
    "status": "OK",
    "constraints": [{"kind": "exclude", "attribute": "colour", "value": "Gold"}],
    "budget": {"max_amount": 2500, "inclusive": True},
    "skills": ["update_preferences", "recommend_frames"],
}


class ClientError(Exception):  # mimics botocore.exceptions.ClientError shape
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": "acct 123456789012 denied"}}


class ReadTimeoutError(Exception):
    pass


# --- happy path ------------------------------------------------------------------------------

def test_plan_happy_path_is_validated_and_one_call():
    client = FakeClient(tool_response(GOLD_2500))
    out = BedrockPlanner(ENABLED, client).plan("gold nahi, 2500 tak")
    assert out.call.status == "OK"
    assert len(client.calls) == 1
    assert client.calls[0]["inferenceConfig"]["maxTokens"] == 512
    assert out.plan.constraints[0].value == "gold"
    assert out.check.decision == "ACCEPT"
    assert (out.call.input_tokens, out.call.output_tokens) == (120, 40)


def test_cost_unmeasured_without_rates_and_computed_with_rates():
    out = BedrockPlanner(ENABLED, FakeClient(tool_response(GOLD_2500))).plan("gold nahi, 2500 tak")
    assert out.call.cost is None and out.call.cost_basis.startswith("UNMEASURED")
    priced = ENABLED.model_copy(update={"input_rate_per_1k": 0.001, "output_rate_per_1k": 0.005,
                                        "rate_currency": "USD", "rate_source": "test"})
    out = BedrockPlanner(priced, FakeClient(tool_response(GOLD_2500))).plan("gold nahi, 2500 tak")
    assert out.call.cost == pytest.approx(120 / 1000 * 0.001 + 40 / 1000 * 0.005)


# --- no call when disabled, unconfigured or private input ----------------------------------

@pytest.mark.parametrize("cfg,status", [
    (ProviderConfig(), "DISABLED"),
    (ProviderConfig(enabled=True, region="ap-south-1"), "NOT_CONFIGURED"),
    (ProviderConfig(enabled=True, model_id="m"), "NOT_CONFIGURED"),
])
def test_precheck_makes_no_call(cfg, status):
    client = FakeClient(tool_response(GOLD_2500))
    assert BedrockPlanner(cfg, client).plan("gold nahi").call.status == status
    assert BedrockPlanner(cfg, client).preflight().status == status
    assert client.calls == []


@pytest.mark.parametrize("text,reason", [
    ("my sph is -6.00 both eyes", "RX_TERM"),
    ("-2.75 power, round frames", "SIGNED_LENS_POWER"),
    ("PD 62, black frames", "RX_TERM"),
    ("mail me at a@b.com", "EMAIL"),
    ("call 9876543210", "PHONE"),
    ("", "EMPTY_INPUT"),
    ("x" * 301, "INPUT_TOO_LONG"),
])
def test_private_or_malformed_input_never_reaches_provider(text, reason):
    client = FakeClient(tool_response(GOLD_2500))
    out = BedrockPlanner(ENABLED, client).plan(text)
    assert out.call.status == "BLOCKED_INPUT"
    assert reason in out.call.reasons
    assert client.calls == []


@pytest.mark.parametrize("text", ["gold nahi, 2500 tak", "1500 - 2000 budget", "round, 2-3 options"])
def test_style_text_is_allowed(text):
    assert screen_input(text).allowed


# --- output validation -------------------------------------------------------------------------

@pytest.mark.parametrize("payload", [
    {"status": "OK", "constraints": [], "skills": [], "sku_id": "FW0001"},       # extra field
    {"status": "OK", "constraints": [{"kind": "exclude", "attribute": "size", "value": "l"}],
     "skills": []},                                                               # size is not a lock
    {"status": "OK", "constraints": [{"kind": "exclude", "attribute": "colour", "value": "FW0001"}],
     "skills": []},                                                               # ID smuggled as value
    {"status": "MAYBE", "constraints": [], "skills": []},
    None,
])
def test_malformed_model_output_is_invalid(payload):
    out = BedrockPlanner(ENABLED, FakeClient(tool_response(payload))).plan("gold nahi")
    assert out.call.status == "INVALID_OUTPUT"
    assert out.plan is None and out.check is None


def test_text_json_fallback_is_still_validated():
    resp = tool_response(GOLD_2500)
    resp["output"]["message"]["content"] = [{"text": "Here: " + __import__("json").dumps(GOLD_2500)}]
    out = BedrockPlanner(ENABLED, FakeClient(resp)).plan("gold nahi, 2500 tak")
    assert out.check.decision == "ACCEPT"


def plan(**kw):
    base = {"status": "OK", "constraints": [], "skills": ["update_preferences"]}
    return IntentPlan.model_validate({**base, **kw})


@pytest.mark.parametrize("p,text,decision,reason", [
    (plan(budget={"max_amount": 3000}), "gold nahi, 2500 tak", "REJECT", "BUDGET_NOT_STATED_IN_TEXT"),
    (plan(budget={"max_amount": 2500}), "budget kam rakho", "REJECT", "BUDGET_NOT_STATED_IN_TEXT"),
    (plan(budget={"max_amount": 2500}), "2.5k tak", "ACCEPT", None),
    (plan(budget={"max_amount": 2500}), "under 2,500", "ACCEPT", None),
    (plan(budget={"max_amount": 2500}), "1500 se 2500 tak", "ASK", "AMBIGUOUS_BUDGET"),
    (plan(budget={"max_amount": 30}), "under $30", "ASK", "UNSUPPORTED_CURRENCY"),
    (plan(constraints=[{"kind": "exclude", "attribute": "colour", "value": "gold"},
                       {"kind": "prefer", "attribute": "colour", "value": "gold"}]),
     "gold chahiye, gold nahi", "ASK", "CONTRADICTORY_CONSTRAINTS"),
    (plan(), "kuch accha dikhao", "ASK", "EMPTY_PLAN"),
    (plan(status="ASK", question="Which colour?"), "kuch accha", "ASK", "MODEL_ASKED"),
])
def test_validate_plan(p, text, decision, reason):
    check = validate_plan(p, text)
    assert check.decision == decision
    if reason:
        assert reason in check.reasons


def test_vocab_unknown_value_asks():
    p = plan(constraints=[{"kind": "prefer", "attribute": "colour", "value": "chartreuse"}])
    check = validate_plan(p, "chartreuse", vocab={"colour": {"black", "gold"}})
    assert check.decision == "ASK" and "UNKNOWN_VALUE:colour" in check.reasons


def test_stated_amounts():
    assert stated_amounts("2.5k tak, ya 3,000") == [2500.0, 3000.0]


# --- provider failures are reported, never faked --------------------------------------------

@pytest.mark.parametrize("exc,status", [
    (ClientError("AccessDeniedException"), "DENIED"),
    (ClientError("ResourceNotFoundException"), "NOT_FOUND"),
    (ClientError("ThrottlingException"), "UNAVAILABLE"),
    (ClientError("ValidationException"), "ERROR"),
    (ReadTimeoutError("slow"), "TIMEOUT"),
    (type("NoCredentialsError", (Exception,), {})("none"), "NOT_CONFIGURED"),
])
def test_provider_errors_map_to_status(exc, status):
    out = BedrockPlanner(ENABLED, FakeClient(exc=exc)).plan("gold nahi")
    assert out.call.status == status
    assert out.plan is None
    assert out.call.input_tokens is None and out.call.cost is None
    assert all("123456789012" not in r for r in out.call.reasons)


# --- config ----------------------------------------------------------------------------------

def test_fixture_config_disabled_by_default_and_env_overrides():
    raw = load_raw_config("config/fixture.yaml")
    assert provider_config(raw, env={}).enabled is False
    cfg = provider_config(raw, env={"FRAMEWISE_BEDROCK_ENABLED": "1", "AWS_REGION": "us-east-1",
                                    "FRAMEWISE_BEDROCK_MODEL_ID": "m"})
    assert (cfg.enabled, cfg.region, cfg.model_id, cfg.max_output_tokens) == (True, "us-east-1", "m", 512)


def test_load_dotenv_does_not_override_existing(tmp_path, monkeypatch):
    from framewise.config import load_dotenv

    env_file = tmp_path / ".env"
    env_file.write_text("# c\nAWS_REGION=ap-south-1\nFRAMEWISE_BEDROCK_MODEL_ID=\nAWS_PROFILE='p'\n")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    assert load_dotenv(env_file) == ["AWS_PROFILE"]
    import os
    assert os.environ["AWS_REGION"] == "us-east-1" and os.environ["AWS_PROFILE"] == "p"


def test_official_example_inherits_provider_section():
    raw = load_raw_config("config/official.example.yaml")
    assert raw["dataset_mode"] == "official"
    assert provider_config(raw, env={}).timeout_s == 4
