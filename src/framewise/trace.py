"""Redacted execution trace (system.md §8). Ordered steps, monotonic ms, honest token/cost fields.

Deterministic steps: tokens 0, provider cost 0, compute cost None (= UNMEASURED, never 0).
Sensitive keys (Rx, PD, names, secrets) are redacted BEFORE persistence.
"""
from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from framewise.repository import Repository, dumps, new_id, now

SENSITIVE = {"sph_od", "sph_os", "cyl_od", "cyl_os", "axis_od", "axis_os", "pd_binocular_mm", "pd_od_mm",
             "pd_os_mm", "pd_mono", "pd_bino", "per_eye", "original_per_eye", "rx", "customer_name", "name",
             "email", "phone", "api_key", "secret", "aws_secret_access_key", "token"}


def redact(x: Any) -> Any:
    """Drop sensitive keys entirely (only a count remains, so key names never leak either)."""
    if isinstance(x, dict):
        kept = {k: redact(v) for k, v in x.items() if str(k).lower() not in SENSITIVE}
        n = len(x) - len(kept)
        if n:
            kept["_redacted_fields"] = n
        return kept
    if isinstance(x, (list, tuple)):
        return [redact(v) for v in x]
    return x


class Step:
    def __init__(self, skill: str, parent: Optional[str]):
        self.step_id = new_id("st")
        self.parent = parent
        self.skill = skill
        self.status = "OK"
        self.inp: dict[str, Any] = {}
        self.out: dict[str, Any] = {}
        self.verifier: Optional[dict] = None
        self.guard: Optional[dict] = None
        self.effect_id: Optional[str] = None
        self.tokens_in = 0
        self.tokens_out = 0
        self.provider: Optional[str] = None
        self.model_id: Optional[str] = None
        self.provider_cost: Optional[float] = 0.0
        self.cost_basis = "deterministic: no provider call; compute UNMEASURED"


class Tracer:
    def __init__(self, repo: Repository, versions: dict[str, Any]):
        self.repo = repo
        self.trace_id = new_id("tr")
        self.versions = versions
        self.rows: list[dict[str, Any]] = []
        self._stack: list[str] = []
        self._seq = 0          # monotonic across flushes (PK is trace_id+seq)
        self._flushed = False  # skills flush inside the root `with`; the root row must still be persisted

    @contextmanager
    def step(self, skill: str, **inp: Any) -> Iterator[Step]:
        st = Step(skill, self._stack[-1] if self._stack else None)
        st.inp = inp
        started, t0 = now(), time.perf_counter()
        self._stack.append(st.step_id)
        try:
            yield st
        except Exception as e:
            st.status = "ERROR"
            st.out = {"error": type(e).__name__}
            raise
        finally:
            self._stack.pop()
            self._seq += 1
            self.rows.append({
                "trace_id": self.trace_id, "seq": self._seq, "step_id": st.step_id,
                "parent_step_id": st.parent, "skill": skill, "status": st.status, "started_at": started,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3),
                "input_summary": dumps(redact(st.inp)), "output_summary": dumps(redact(st.out)),
                "tokens_in": st.tokens_in, "tokens_out": st.tokens_out, "provider": st.provider,
                "model_id": st.model_id, "provider_cost": st.provider_cost, "compute_cost": None,
                "cost_basis": st.cost_basis, "verifier": dumps(st.verifier) if st.verifier else None,
                "guard": dumps(st.guard) if st.guard else None, "effect_id": st.effect_id,
                "versions": dumps(self.versions)})
            if not self._stack and self._flushed:  # root exited after an early flush: append it now
                self.flush()

    def flush(self) -> str:
        """Append-only persistence (own transaction; audit never creates commerce effects)."""
        with self.repo.tx() as c:
            for r in self.rows:
                self.repo.insert(c, "trace_step", r)
        self.rows = []
        self._flushed = True
        return self.trace_id
