"""Typed configuration loading. Provider section (Bedrock, env overrides) plus full fixture/official policy."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

TRUTHY = {"1", "true", "yes", "on"}


GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"  # llama-3.3-70b-versatile returned 404 for our key on 20 Dec


class ProviderConfig(BaseModel):
    """Planner provider settings (Bedrock or Groq). Disabled unless config/env turns it on.

    Groq: FRAMEWISE_PROVIDER=groq plus a non-empty GROQ_API_KEY. The key itself is never stored here;
    only the NAME of the env variable, read at call time."""

    model_config = ConfigDict(extra="ignore")

    name: str = "bedrock"  # bedrock | groq
    api_key_env: str | None = None
    enabled: bool = False
    region: str | None = None
    model_id: str | None = None
    max_output_tokens: int = Field(default=512, ge=1, le=512)
    timeout_s: float = Field(default=4.0, gt=0)
    cost_cap: float | None = None  # UNVERIFIED until the official brief supplies it
    # Per-1k-token rates. Null means cost is UNMEASURED; never assume zero.
    input_rate_per_1k: float | None = None
    output_rate_per_1k: float | None = None
    rate_currency: str | None = None
    rate_source: str | None = None  # e.g. "aws pricing page, ap-south-1, 2025-06-01"


def load_dotenv(path: str | Path = ".env") -> list[str]:
    """Load KEY=VALUE lines into os.environ without overriding values already set.

    Holds settings (profile, region, model id) and, if the owner adds it, GROQ_API_KEY. .env is git-ignored;
    the key is read from os.environ at call time and never written to config, traces or reports.
    AWS credentials stay in ~/.aws.
    """
    path = Path(path)
    if not path.is_file():
        return []
    loaded = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        value = value.strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_raw_config(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"config not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    parent = data.pop("inherits", None)
    if parent:
        data = _deep_merge(load_raw_config(path.parent / parent), data)
    return data


def provider_config(raw: dict[str, Any], env: dict[str, str] | None = None) -> ProviderConfig:
    """Build provider config; environment variables override YAML (names in .env.example)."""
    env = dict(os.environ) if env is None else env
    section = dict(raw.get("provider") or {})
    if env.get("FRAMEWISE_BEDROCK_ENABLED", "").strip().lower() in TRUTHY:
        section["enabled"] = True
    if env.get("ENABLE_BEDROCK", "1").strip().lower() in {"0", "false", "no", "off"}:
        section["enabled"] = False  # central kill switch (flags.py); can only disable
    region = env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION")
    if region:
        section["region"] = region
    if env.get("FRAMEWISE_BEDROCK_MODEL_ID"):
        section["model_id"] = env["FRAMEWISE_BEDROCK_MODEL_ID"]
    if env.get("FRAMEWISE_PROVIDER", section.get("name", "bedrock")).strip().lower() == "groq":
        section.update(name="groq", api_key_env="GROQ_API_KEY", region=None,
                       model_id=env.get("FRAMEWISE_GROQ_MODEL") or section.get("groq_model") or GROQ_DEFAULT_MODEL,
                       enabled=bool(env.get("GROQ_API_KEY", "").strip()))
    if env.get("ENABLE_BEDROCK", "1").strip().lower() in {"0", "false", "no", "off"}:
        section["enabled"] = False  # kill switch for ANY planner provider; can only disable
    return ProviderConfig.model_validate(section)


# ---------------------------------------------------------------------------
# Full typed policy config (added for Iteration 0). Provider stays ProviderConfig above.
# Unknown official limits stay None and are reported UNVERIFIED, never as a pass.
# ---------------------------------------------------------------------------
import hashlib  # noqa: E402
import json  # noqa: E402
from typing import Optional  # noqa: E402


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OfficialLimits(_M):
    status: str = "UNVERIFIED"
    source_reference: Optional[str] = None
    latency_p95_ms: Optional[float] = None
    cost_per_1k_sessions: Optional[float] = None
    baseline_definitions: Optional[Any] = None
    scoring_protocol: Optional[Any] = None


class SplitCfg(_M):
    method: str = "provided_column"   # use the dataset split column; else chronological fractions
    validation_fraction: float = 0.15
    test_fraction: float = 0.15


class SizePolicy(_M):
    version: Optional[str] = None
    status: str = "UNVERIFIED"
    match: str = "exact_categorical"
    bands: list[str] = Field(default_factory=lambda: ["small", "medium", "large"])
    # dataset: shopper band read from data; declared_live: source has none -> shopper declares it live
    shopper_band_source: str = "dataset"
    face_width_bands: Optional[dict[str, list[Optional[float]]]] = None


class RxBin(_M):
    name: str
    min_gt: Optional[float] = None
    min_ge: Optional[float] = None
    max_lt: Optional[float] = None
    max_le: Optional[float] = None


class ScoringCfg(_M):
    top_k: int = 10
    champion: str = "global_popularity"   # selected on validation evidence (system.md §9)
    model_artifact: Optional[str] = None  # LightGBM booster path; used only if champion == "lightgbm"
    seed: int = 20261219
    beta: float = 1.0
    alpha_size: float = 20.0
    alpha_size_rx: float = 20.0
    rx_bins: list[RxBin] = Field(default_factory=list)
    # intent_popularity (post-hackathon): prior browsing strictly before the cutoff. Settings frozen on the inner
    # train holdout (last 20% of train), then checked once on validation (docs/DECISIONS.md, 20 Dec).
    use_interactions: bool = False        # load view/try_on/add_to_cart rows (Track 2 adapter only)
    intent_weights: dict[str, float] = Field(default_factory=lambda: {"view": 1.0, "try_on": 3.0, "add_to_cart": 5.0})
    intent_half_life_days: float = 60.0
    intent_gamma: float = 10.0


class SwapCfg(_M):
    style_weights: dict[str, float]
    similarity_floor: float = 0.75
    max_alternatives: int = 3


class OpticalCfg(_M):
    approved: bool = False
    approved_method: Optional[str] = None
    mode: str = "illustrative_fixture"
    assumed_index: float = 1.5
    threshold_mm: float = 1.0
    tolerance: float = 1e-6
    allow_cylinder: bool = False


class ActionCfg(_M):
    mode: str = "sandbox"
    policy_version: str = "guard-v1"
    allowed_actions: list[str] = Field(default_factory=lambda: ["try_on_request", "store_handoff"])
    confirmation_ttl_seconds: int = 900
    stock_status_default: str = "unchecked"


class OutputCfg(_M):
    artifacts_dir: str = "artifacts"
    db_path: str = "artifacts/framewise.sqlite3"


class Config(_M):
    config_version: str
    dataset_mode: str = "synthetic"
    adapter: str = "framewise_normalized"     # or odin_flat
    official_limits: OfficialLimits = Field(default_factory=OfficialLimits)
    schema_mapping: dict[str, str] = Field(default_factory=dict)
    split: SplitCfg = Field(default_factory=SplitCfg)
    size_policy: SizePolicy = Field(default_factory=SizePolicy)
    scoring: ScoringCfg = Field(default_factory=ScoringCfg)
    swap: SwapCfg
    optical: OpticalCfg = Field(default_factory=OpticalCfg)
    action: ActionCfg = Field(default_factory=ActionCfg)
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    output: OutputCfg = Field(default_factory=OutputCfg)
    config_hash: str = ""


def load_config(path: str | Path, env: dict[str, str] | None = None) -> Config:
    """Load YAML (with `inherits`), apply provider env overrides, validate every section."""
    raw = load_raw_config(path)
    data = dict(raw)
    data["provider"] = provider_config(raw, env)
    cfg = Config.model_validate(data)
    blob = json.dumps(raw, sort_keys=True, default=str).encode()
    cfg.config_hash = hashlib.sha256(blob).hexdigest()[:16]
    return cfg
