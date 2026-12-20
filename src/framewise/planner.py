"""Bounded Bedrock intent planner for shopper style text.

The model only proposes a typed plan. Deterministic code screens the input before any
provider call and validates the output after it. The planner never writes state and never
chooses SKU IDs, prescriptions, fit or guard outcomes. Budget numbers are accepted only if
they literally appear in the shopper's text.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from framewise.config import ProviderConfig

ATTRIBUTES = ("shape", "colour", "material", "frame_type")
SKILLS = ("update_preferences", "recommend_frames", "find_alternatives")
MAX_TEXT_CHARS = 300
PLAN_TOOL_NAME = "submit_plan"

CallStatus = Literal[
    "OK",
    "DISABLED",
    "NOT_CONFIGURED",
    "BLOCKED_INPUT",
    "DENIED",
    "NOT_FOUND",
    "UNAVAILABLE",
    "TIMEOUT",
    "INVALID_OUTPUT",
    "ERROR",
]


# ----------------------------------------------------------------------------- plan schema


class Constraint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["exclude", "prefer"]
    attribute: Literal["shape", "colour", "material", "frame_type"]
    value: str = Field(min_length=1, max_length=40, pattern=r"^[a-z][a-z \-]*$")

    @field_validator("value", mode="before")
    @classmethod
    def _normalise(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_amount: float = Field(gt=0)
    currency: Literal["INR"] = "INR"
    inclusive: bool = True


class IntentPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["OK", "ASK"]
    constraints: list[Constraint] = Field(default_factory=list, max_length=8)
    budget: Budget | None = None
    skills: list[Literal["update_preferences", "recommend_frames", "find_alternatives"]] = Field(
        default_factory=list, max_length=3
    )
    question: str | None = Field(default=None, max_length=200)


PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "constraints", "skills"],
    "properties": {
        "status": {"type": "string", "enum": ["OK", "ASK"]},
        "constraints": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "attribute", "value"],
                "properties": {
                    "kind": {"type": "string", "enum": ["exclude", "prefer"]},
                    "attribute": {"type": "string", "enum": list(ATTRIBUTES)},
                    "value": {"type": "string", "description": "lowercase English word, e.g. gold"},
                },
            },
        },
        "budget": {
            "type": ["object", "null"],
            "additionalProperties": False,
            "required": ["max_amount"],
            "properties": {
                "max_amount": {"type": "number"},
                "currency": {"type": "string", "enum": ["INR"]},
                "inclusive": {"type": "boolean"},
            },
        },
        "skills": {"type": "array", "maxItems": 3, "items": {"type": "string", "enum": list(SKILLS)}},
        "question": {"type": ["string", "null"], "description": "clarifying question when status is ASK"},
    },
}

SYSTEM_PROMPT = """You convert an eyewear shopper's short style request (English or Hinglish) into a plan.
Always answer by calling the submit_plan tool. Rules:
- Attributes are only: shape, colour, material, frame_type. Use lowercase English values (e.g. "gold", "round", "acetate", "rimless").
- Negation ("nahi", "mat", "no", "not", "avoid", "bina") means kind=exclude. Positive wishes mean kind=prefer.
- Budget only when the shopper states a number; copy that number exactly (2.5k = 2500). "tak", "under", "upto", "max" mean an inclusive maximum. Currency is INR. Never invent or convert numbers. Write it exactly as budget = {"max_amount": <number>, "currency": "INR", "inclusive": true}, or budget = null when no number is stated.
- skills: include update_preferences when there are constraints or a budget, then recommend_frames; use find_alternatives only if they ask for something similar to a chosen frame.
- If the request is contradictory, unclear, or outside frame style and budget, set status=ASK and write one short question.
- Never output product IDs, prescriptions, lens powers, fit or medical claims."""

PREFLIGHT_PROMPT = "Reply with the single word OK."


# ----------------------------------------------------------------------------- deterministic checks


class ScreenResult(BaseModel):
    allowed: bool
    reasons: list[str] = Field(default_factory=list)


_PRIVATE_PATTERNS: dict[str, re.Pattern[str]] = {
    "RX_TERM": re.compile(r"\b(sph|cyl|axis|pd|rx|prescription|diopt\w*)\b", re.IGNORECASE),
    "SIGNED_LENS_POWER": re.compile(r"(?<!\w)[+-]\s?\d{1,2}(?:\.\d{1,2})?(?!\d)"),
    "EMAIL": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    "PHONE": re.compile(r"(?<!\d)(?:\+91[\s-]?)?(?:\d{10}|\d{5}[\s-]\d{5})(?!\d)"),
}


def screen_input(text: str) -> ScreenResult:
    """Refuse to send text that looks like Rx, PD or identity data. Fails closed."""
    if not isinstance(text, str) or not text.strip():
        return ScreenResult(allowed=False, reasons=["EMPTY_INPUT"])
    if len(text) > MAX_TEXT_CHARS:
        return ScreenResult(allowed=False, reasons=["INPUT_TOO_LONG"])
    reasons = [code for code, pattern in _PRIVATE_PATTERNS.items() if pattern.search(text)]
    return ScreenResult(allowed=not reasons, reasons=reasons)


def stated_amounts(text: str) -> list[float]:
    """Numbers written in the text, with 'k' expanded (2.5k -> 2500) and 2,500 -> 2500."""
    cleaned = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text.lower())
    amounts = []
    for match in re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(k\b)?", cleaned):
        value = float(match.group(1)) * (1000 if match.group(2) else 1)
        amounts.append(value)
    return amounts


class PlanCheck(BaseModel):
    decision: Literal["ACCEPT", "ASK", "REJECT"]
    reasons: list[str] = Field(default_factory=list)


_FOREIGN_CURRENCY = re.compile(r"\$|€|£|\b(usd|dollars?|eur|euros?|gbp|pounds?)\b", re.IGNORECASE)


def validate_plan(
    plan: IntentPlan, text: str, vocab: dict[str, set[str]] | None = None
) -> PlanCheck:
    """Independent deterministic check of a model-proposed plan against the original text."""
    reject: list[str] = []
    ask: list[str] = []

    if plan.budget is not None:
        amounts = stated_amounts(text)
        if not any(abs(plan.budget.max_amount - a) < 1e-6 for a in amounts):
            reject.append("BUDGET_NOT_STATED_IN_TEXT")
        elif len(set(amounts)) > 1:
            ask.append("AMBIGUOUS_BUDGET")
        if _FOREIGN_CURRENCY.search(text):
            ask.append("UNSUPPORTED_CURRENCY")

    kinds: dict[tuple[str, str], set[str]] = {}
    for c in plan.constraints:
        kinds.setdefault((c.attribute, c.value), set()).add(c.kind)
        if vocab is not None and c.value not in vocab.get(c.attribute, set()):
            ask.append(f"UNKNOWN_VALUE:{c.attribute}")
    if any(len(k) > 1 for k in kinds.values()):
        ask.append("CONTRADICTORY_CONSTRAINTS")

    if plan.status == "ASK":
        ask.append("MODEL_ASKED")
    elif not plan.constraints and plan.budget is None:
        ask.append("EMPTY_PLAN")

    if reject:
        return PlanCheck(decision="REJECT", reasons=reject + ask)
    if ask:
        return PlanCheck(decision="ASK", reasons=ask)
    return PlanCheck(decision="ACCEPT")


# ----------------------------------------------------------------------------- provider calls


class ProviderCall(BaseModel):
    """One provider step for the trace. Unknown values stay null, never zero."""

    status: CallStatus
    provider: str = "bedrock"
    region: str | None = None
    model_id: str | None = None
    elapsed_ms: float | None = None
    provider_latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost: float | None = None
    cost_currency: str | None = None
    cost_basis: str = "UNMEASURED: no provider call"
    request_id: str | None = None
    error_code: str | None = None
    reasons: list[str] = Field(default_factory=list)


class PlanOutcome(BaseModel):
    call: ProviderCall
    plan: IntentPlan | None = None
    check: PlanCheck | None = None


_DENIED = {"AccessDeniedException", "UnrecognizedClientException", "ExpiredTokenException",
           "InvalidSignatureException"}
_UNAVAILABLE = {"ThrottlingException", "ServiceQuotaExceededException",
                "ServiceUnavailableException", "ModelNotReadyException", "InternalServerException"}
_NOT_CONFIGURED = {"NoCredentialsError", "PartialCredentialsError", "NoRegionError",
                   "ProfileNotFound"}
_TIMEOUT = {"ReadTimeoutError", "ConnectTimeoutError"}
_ACCOUNT_ID = re.compile(r"\b\d{12}\b")


def classify_error(exc: Exception) -> tuple[CallStatus, str, str]:
    """Map SDK exceptions to (status, code, redacted message) without importing botocore."""
    name = type(exc).__name__
    response = getattr(exc, "response", None)
    if isinstance(response, dict) and "Error" in response:
        code = str(response["Error"].get("Code", name))
        message = str(response["Error"].get("Message", ""))
    else:
        code, message = name, str(exc)
    message = _ACCOUNT_ID.sub("<account>", message)[:240]
    if code in _DENIED:
        return "DENIED", code, message
    if code == "ResourceNotFoundException":
        return "NOT_FOUND", code, message
    if code in _UNAVAILABLE or name == "EndpointConnectionError":
        return "UNAVAILABLE", code, message
    if name in _NOT_CONFIGURED:
        return "NOT_CONFIGURED", code, message
    if name in _TIMEOUT:
        return "TIMEOUT", code, message
    return "ERROR", code, message


def make_runtime_client(cfg: ProviderConfig) -> Any:
    import boto3
    from botocore.config import Config

    return boto3.client(
        "bedrock-runtime",
        region_name=cfg.region,
        config=Config(
            connect_timeout=min(cfg.timeout_s, 4.0),
            read_timeout=cfg.timeout_s,
            retries={"total_max_attempts": 1, "mode": "standard"},  # no retries
        ),
    )


class BedrockPlanner:
    def __init__(self, cfg: ProviderConfig, client: Any | None = None):
        self.cfg = cfg
        self._client = client

    def _base(self, status: CallStatus, **kw: Any) -> ProviderCall:
        return ProviderCall(status=status, region=self.cfg.region, model_id=self.cfg.model_id, **kw)

    def _precheck(self) -> ProviderCall | None:
        if not self.cfg.enabled:
            return self._base("DISABLED", reasons=["provider.enabled is false; set FRAMEWISE_BEDROCK_ENABLED=1"])
        missing = [n for n, v in (("AWS_REGION", self.cfg.region),
                                   ("FRAMEWISE_BEDROCK_MODEL_ID", self.cfg.model_id)) if not v]
        if missing:
            return self._base("NOT_CONFIGURED", reasons=[f"missing {m}" for m in missing])
        return None

    def _cost(self, tokens_in: int | None, tokens_out: int | None) -> tuple[float | None, str | None, str]:
        rate_in, rate_out = self.cfg.input_rate_per_1k, self.cfg.output_rate_per_1k
        if rate_in is None or rate_out is None or tokens_in is None or tokens_out is None:
            return None, None, "UNMEASURED: no token rate configured"
        cost = tokens_in / 1000 * rate_in + tokens_out / 1000 * rate_out
        return cost, self.cfg.rate_currency, self.cfg.rate_source or "configured rate, source not recorded"

    def _converse(self, **request: Any) -> tuple[dict[str, Any] | None, ProviderCall]:
        start = time.perf_counter()
        try:
            client = self._client or make_runtime_client(self.cfg)
            self._client = client
            response = client.converse(modelId=self.cfg.model_id, **request)
        except Exception as exc:  # noqa: BLE001 - every failure becomes a typed status
            status, code, message = classify_error(exc)
            elapsed = round((time.perf_counter() - start) * 1000, 1)
            return None, self._base(status, elapsed_ms=elapsed, error_code=code,
                                    cost_basis="UNMEASURED: call failed; billing unknown",
                                    reasons=[message] if message else [])
        elapsed = round((time.perf_counter() - start) * 1000, 1)
        usage = response.get("usage") or {}
        tokens_in, tokens_out = usage.get("inputTokens"), usage.get("outputTokens")
        cost, currency, basis = self._cost(tokens_in, tokens_out)
        call = self._base(
            "OK",
            elapsed_ms=elapsed,
            provider_latency_ms=(response.get("metrics") or {}).get("latencyMs"),
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            cost=cost,
            cost_currency=currency,
            cost_basis=basis,
            request_id=(response.get("ResponseMetadata") or {}).get("RequestId"),
        )
        return response, call

    def preflight(self) -> ProviderCall:
        """One tiny fixed synthetic request to prove credentials, region and model access."""
        blocked = self._precheck()
        if blocked:
            return blocked
        _, call = self._converse(
            messages=[{"role": "user", "content": [{"text": PREFLIGHT_PROMPT}]}],
            inferenceConfig={"maxTokens": 8, "temperature": 0},
        )
        return call

    def plan(self, text: str, vocab: dict[str, set[str]] | None = None) -> PlanOutcome:
        """At most one provider call. Output is validated; nothing is written."""
        blocked = self._precheck()
        if blocked:
            return PlanOutcome(call=blocked)
        screen = screen_input(text)
        if not screen.allowed:
            return PlanOutcome(call=self._base("BLOCKED_INPUT", reasons=screen.reasons))

        prompt = text
        if vocab:
            listed = "; ".join(f"{a}: {', '.join(sorted(v))}" for a, v in sorted(vocab.items()))
            prompt = f"Known catalogue values -> {listed}\nShopper: {text}"
        response, call = self._converse(
            system=[{"text": SYSTEM_PROMPT}],
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": self.cfg.max_output_tokens, "temperature": 0},
            toolConfig={
                "tools": [{"toolSpec": {
                    "name": PLAN_TOOL_NAME,
                    "description": "Submit the typed shopper intent plan.",
                    "inputSchema": {"json": PLAN_JSON_SCHEMA},
                }}],
                "toolChoice": {"tool": {"name": PLAN_TOOL_NAME}},
            },
        )
        if response is None:
            return PlanOutcome(call=call)

        raw = _extract_plan_payload(response)
        try:
            plan = IntentPlan.model_validate(raw)
        except ValidationError as exc:
            call = call.model_copy(update={
                "status": "INVALID_OUTPUT",
                "reasons": [f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in exc.errors()][:5],
            })
            return PlanOutcome(call=call)
        return PlanOutcome(call=call, plan=plan, check=validate_plan(plan, text, vocab))


def _extract_plan_payload(response: dict[str, Any]) -> Any:
    content = ((response.get("output") or {}).get("message") or {}).get("content") or []
    for block in content:
        tool_use = block.get("toolUse")
        if tool_use and tool_use.get("name") == PLAN_TOOL_NAME:
            return tool_use.get("input")
    for block in content:  # validated JSON fallback if the model answered in text
        text = block.get("text")
        if text:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match:
                try:
                    return json.loads(match.group(0))
                except json.JSONDecodeError:
                    return None
    return None


def list_claude_models(region: str, client: Any | None = None) -> list[dict[str, str]]:
    """Anthropic text models and inference profiles visible to these credentials in `region`."""
    if client is None:
        import boto3

        client = boto3.client("bedrock", region_name=region)
    rows: list[dict[str, str]] = []
    for m in client.list_foundation_models(byProvider="Anthropic", byOutputModality="TEXT")["modelSummaries"]:
        rows.append({"id": m["modelId"], "kind": "foundation_model",
                     "invocation": ",".join(m.get("inferenceTypesSupported", []))})
    token: str | None = None
    while True:
        kwargs = {"maxResults": 100, **({"nextToken": token} if token else {})}
        page = client.list_inference_profiles(**kwargs)
        for p in page.get("inferenceProfileSummaries", []):
            if "anthropic" in p.get("inferenceProfileId", ""):
                rows.append({"id": p["inferenceProfileId"], "kind": "inference_profile",
                             "invocation": p.get("status", "")})
        token = page.get("nextToken")
        if not token:
            break
    return rows


# ----------------------------------------------------------------------------- Groq (OpenAI-compatible) planner

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


_GROQ_CLIENT: Any = None
GROQ_CONNECT_TIMEOUT_S = 8.0  # first TLS handshake measured at ~5 s on the dev network; reply limit stays cfg.timeout_s


def _shared_groq_client() -> Any:
    """One keep-alive client per process, so only the first call pays the connection handshake."""
    global _GROQ_CLIENT
    if _GROQ_CLIENT is None:
        import httpx
        _GROQ_CLIENT = httpx.Client()
    return _GROQ_CLIENT


def warm_groq(cfg: ProviderConfig, env: dict[str, str] | None = None) -> str:
    """Open the connection ahead of the first search (GET /models: sends no shopper text). Returns a status word."""
    import os
    env = os.environ if env is None else env
    key = (env.get(cfg.api_key_env or "GROQ_API_KEY") or "").strip()
    if cfg.name != "groq" or not cfg.enabled or not key:
        return "SKIPPED"
    try:
        import httpx
        r = _shared_groq_client().get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"},
                                      timeout=httpx.Timeout(cfg.timeout_s, connect=GROQ_CONNECT_TIMEOUT_S))
        return "OK" if r.status_code == 200 else f"HTTP_{r.status_code}"
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__


def _redact_key(message: str, key: str | None) -> str:
    message = re.sub(r"gsk_[A-Za-z0-9]{8,}", "<key>", message)
    return message.replace(key, "<key>") if key else message


class GroqPlanner:
    """Same contract as BedrockPlanner: at most one bounded call, input screened first, output validated, no writes.

    `client` is injectable for tests: any object with .post(url, headers=..., json=..., timeout=...) returning an
    object with .status_code, .headers and .json(). None -> httpx."""

    def __init__(self, cfg: ProviderConfig, client: Any | None = None, env: dict[str, str] | None = None):
        import os
        self.cfg = cfg
        self._client = client
        self._env = os.environ if env is None else env

    def _base(self, status: CallStatus, **kw: Any) -> ProviderCall:
        return ProviderCall(status=status, provider="groq", model_id=self.cfg.model_id, **kw)

    def _key(self) -> str | None:
        return (self._env.get(self.cfg.api_key_env or "GROQ_API_KEY") or "").strip() or None

    def _precheck(self) -> ProviderCall | None:
        if not self.cfg.enabled:
            return self._base("DISABLED", reasons=["provider disabled; set FRAMEWISE_PROVIDER=groq and GROQ_API_KEY"])
        if not self._key():
            return self._base("NOT_CONFIGURED", reasons=["missing GROQ_API_KEY"])
        if not self.cfg.model_id:
            return self._base("NOT_CONFIGURED", reasons=["missing FRAMEWISE_GROQ_MODEL"])
        return None

    def _cost(self, tokens_in: int | None, tokens_out: int | None) -> tuple[float | None, str | None, str]:
        return BedrockPlanner._cost(self, tokens_in, tokens_out)  # same rule: no configured rate -> UNMEASURED

    def _chat(self, body: dict[str, Any]) -> tuple[dict[str, Any] | None, ProviderCall]:
        key = self._key()
        start = time.perf_counter()
        try:
            if self._client is None:
                import httpx
                self._client = _shared_groq_client()
                timeout: Any = httpx.Timeout(self.cfg.timeout_s, connect=GROQ_CONNECT_TIMEOUT_S)
            else:
                timeout = self.cfg.timeout_s
            resp = self._client.post(GROQ_URL, json={"model": self.cfg.model_id, **body}, timeout=timeout,
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        except Exception as exc:  # noqa: BLE001 - every failure becomes a typed status
            name = type(exc).__name__
            status: CallStatus = "TIMEOUT" if "Timeout" in name else (
                "UNAVAILABLE" if "Connect" in name or "Network" in name else "ERROR")
            return None, self._base(status, elapsed_ms=round((time.perf_counter() - start) * 1000, 1), error_code=name,
                                    cost_basis="UNMEASURED: call failed; billing unknown",
                                    reasons=[_redact_key(str(exc), key)[:240]])
        elapsed = round((time.perf_counter() - start) * 1000, 1)
        request_id = (getattr(resp, "headers", None) or {}).get("x-request-id")
        code = int(resp.status_code)
        if code != 200:
            try:
                err = (resp.json() or {}).get("error") or {}
                msg = str(err.get("message", ""))
            except Exception:  # noqa: BLE001
                msg = ""
            status = ("DENIED" if code in (401, 403) else "NOT_FOUND" if code == 404 else
                      "UNAVAILABLE" if code == 429 or code >= 500 else "ERROR")
            return None, self._base(status, elapsed_ms=elapsed, error_code=f"HTTP_{code}", request_id=request_id,
                                    cost_basis="UNMEASURED: call failed; billing unknown",
                                    reasons=[_redact_key(msg, key)[:240]] if msg else [])
        data = resp.json()
        usage = data.get("usage") or {}
        tin, tout = usage.get("prompt_tokens"), usage.get("completion_tokens")
        cost, currency, basis = self._cost(tin, tout)
        return data, self._base("OK", elapsed_ms=elapsed, input_tokens=tin, output_tokens=tout, cost=cost,
                                cost_currency=currency, cost_basis=basis, request_id=request_id,
                                provider_latency_ms=round(float(usage.get("total_time", 0)) * 1000) or None)

    def preflight(self) -> ProviderCall:
        blocked = self._precheck()
        if blocked:
            return blocked
        _, call = self._chat({"messages": [{"role": "user", "content": PREFLIGHT_PROMPT}],
                              "max_tokens": 8, "temperature": 0})
        return call

    def plan(self, text: str, vocab: dict[str, set[str]] | None = None) -> PlanOutcome:
        """At most one provider call. Output is validated; nothing is written."""
        blocked = self._precheck()
        if blocked:
            return PlanOutcome(call=blocked)
        screen = screen_input(text)
        if not screen.allowed:
            return PlanOutcome(call=self._base("BLOCKED_INPUT", reasons=screen.reasons))
        prompt = text
        if vocab:
            listed = "; ".join(f"{a}: {', '.join(sorted(v))}" for a, v in sorted(vocab.items()))
            prompt = f"Known catalogue values -> {listed}\nShopper: {text}"
        data, call = self._chat({
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": self.cfg.max_output_tokens,
            "tools": [{"type": "function", "function": {"name": PLAN_TOOL_NAME,
                                                        "description": "Submit the typed shopper intent plan.",
                                                        "parameters": PLAN_JSON_SCHEMA}}],
            "tool_choice": {"type": "function", "function": {"name": PLAN_TOOL_NAME}},
        })
        if data is None:
            return PlanOutcome(call=call)
        raw = _extract_openai_plan(data)
        try:
            plan = IntentPlan.model_validate(raw)
        except ValidationError as exc:
            call = call.model_copy(update={
                "status": "INVALID_OUTPUT",
                "reasons": [f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in exc.errors()][:5],
            })
            return PlanOutcome(call=call)
        return PlanOutcome(call=call, plan=plan, check=validate_plan(plan, text, vocab))


def _extract_openai_plan(data: dict[str, Any]) -> Any:
    choices = data.get("choices") or []
    msg = (choices[0].get("message") if choices else None) or {}
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        if fn.get("name") == PLAN_TOOL_NAME:
            try:
                return json.loads(fn.get("arguments") or "null")
            except json.JSONDecodeError:
                return None
    text = msg.get("content")
    if isinstance(text, str):
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                return None
    return None


def make_planner(cfg: ProviderConfig, client: Any | None = None) -> "BedrockPlanner | GroqPlanner":
    return GroqPlanner(cfg, client=client) if cfg.name == "groq" else BedrockPlanner(cfg, client=client)
