"""Shared typed records for skills, checkers and guard."""
from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

LOCK_KEYS = ("shape", "colour", "material", "frame_type")  # the ONLY lockable attributes
BANDS = ("small", "medium", "large")


class Status(str, Enum):
    OK = "OK"
    ASK = "ASK"
    REVIEW = "REVIEW"
    NO_MATCH = "NO_MATCH"
    BLOCK = "BLOCK"
    ERROR = "ERROR"


class GuardDecision(str, Enum):
    ALLOW = "ALLOW"
    BLOCK = "BLOCK"
    REVIEW = "REVIEW"


class Restrictions(BaseModel):
    """Live, user-requested hard restrictions. Unknown attribute values never pass a restriction."""
    model_config = ConfigDict(extra="forbid")
    locks: dict[str, str] = Field(default_factory=dict)
    exclusions: dict[str, list[str]] = Field(default_factory=dict)
    # "Any of" filters (multi-select "Only"): the frame's value must be one of these. Unknown never passes.
    allows: dict[str, list[str]] = Field(default_factory=dict)
    budget_max: Optional[float] = None

    @field_validator("locks")
    @classmethod
    def _locks(cls, v: dict[str, str]) -> dict[str, str]:
        bad = set(v) - set(LOCK_KEYS)
        if bad:
            raise ValueError(f"unsupported lock keys {sorted(bad)}; allowed {LOCK_KEYS}")
        return {k: str(x).strip().lower() for k, x in v.items()}

    @field_validator("exclusions", "allows")
    @classmethod
    def _excl(cls, v: dict[str, list[str]]) -> dict[str, list[str]]:
        bad = set(v) - set(LOCK_KEYS)
        if bad:
            raise ValueError(f"unsupported exclusion keys {sorted(bad)}")
        return {k: sorted({str(x).strip().lower() for x in xs}) for k, xs in v.items()}

    @field_validator("budget_max")
    @classmethod
    def _budget(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and not (v > 0):
            raise ValueError("budget_max must be positive")
        return v


class SkillResult(BaseModel):
    status: Status
    data: dict[str, Any] = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)
    trace_id: Optional[str] = None


class CheckResult(BaseModel):
    passed: bool
    failures: list[str] = Field(default_factory=list)
    checker: str = ""
