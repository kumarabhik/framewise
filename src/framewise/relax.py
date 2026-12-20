"""Smallest single change that brings results back (combined design §5 "When no verified alternative survives").

Read-only. Given the shopper's band and active restrictions, when fewer than `top_k` frames are eligible:

- `blocked_by[c]` = frames that pass every constraint except exactly `c` (the "why not" counts).
- Offers, each ONE change the shopper can approve:
  * raise_budget: the exact minimum price among frames that pass every other constraint (no rounding, so one
    rupee less restores nothing).
  * also_allow:   add one value to an "Only" attribute (a single lock becomes a two-value allow set). The value is
    the one that restores the most frames (ties: alphabetical). The attribute's "Hide" values still apply.
- Never offered: changing the size band, removing or weakening any exclusion ("Hide"), multi-field changes. An
  unknown value never satisfies anything (it cannot be "allowed"). Applying an offer is a normal guarded write
  that the shopper confirms; this module writes nothing.
- Every offer is re-checked with the independent `passes()` before it is returned.
"""
from __future__ import annotations

from typing import Any, Optional

from framewise.schemas import LOCK_KEYS, Restrictions
from framewise.verify.rank import CatalogSnapshot, passes


def _positive(r: Restrictions, attr: str) -> Optional[set[str]]:
    vals: Optional[set[str]] = None
    if attr in r.locks:
        vals = {r.locks[attr]}
    if attr in r.allows:
        vals = set(r.allows[attr]) if vals is None else vals & set(r.allows[attr])
    return vals


def _without(r: Restrictions, key: str) -> Restrictions:
    """Restrictions minus one constraint key: 'budget' or 'only:<attr>' (exclusions are never removed)."""
    if key == "budget":
        return Restrictions(locks=r.locks, exclusions=r.exclusions, allows=r.allows, budget_max=None)
    attr = key.split(":", 1)[1]
    return Restrictions(locks={k: v for k, v in r.locks.items() if k != attr}, exclusions=r.exclusions,
                        allows={k: v for k, v in r.allows.items() if k != attr}, budget_max=r.budget_max)


def _eligible(snap: CatalogSnapshot, band: str, r: Restrictions) -> list[str]:
    return sorted(fid for fid, f in snap.facts.items() if not passes(f, band, r))


def _also_allow_ops(r: Restrictions, attr: str, value: str) -> list[dict[str, Any]]:
    if attr in r.locks:  # convert the single lock into an allow set {lock, value}; keep the attribute's exclusions
        ops: list[dict[str, Any]] = [{"kind": "clear", "attribute": attr}]
        ops += [{"kind": "exclude", "attribute": attr, "value": v} for v in r.exclusions.get(attr, [])]
        keep = sorted(_positive(r, attr) or set())
        ops += [{"kind": "allow", "attribute": attr, "value": v} for v in keep]
        ops.append({"kind": "allow", "attribute": attr, "value": value})
        return ops
    return [{"kind": "allow", "attribute": attr, "value": value}]


def _apply(r: Restrictions, offer_kind: str, attr: Optional[str], value: Any) -> Restrictions:
    if offer_kind == "raise_budget":
        return Restrictions(locks=r.locks, exclusions=r.exclusions, allows=r.allows, budget_max=float(value))
    pos = sorted((_positive(r, attr) or set()) | {value})
    return Restrictions(locks={k: v for k, v in r.locks.items() if k != attr}, exclusions=r.exclusions,
                        allows={**{k: v for k, v in r.allows.items() if k != attr}, attr: pos},
                        budget_max=r.budget_max)


def propose_relaxations(snap: CatalogSnapshot, band: Optional[str], r: Restrictions, top_k: int = 10) -> dict[str, Any]:
    now = _eligible(snap, band, r) if band else []
    out: dict[str, Any] = {"eligible_now": len(now), "blocked_by": {}, "offers": []}
    if band is None or len(now) >= top_k:
        return out
    keys = (["budget"] if r.budget_max is not None else []) + \
           [f"only:{a}" for a in LOCK_KEYS if _positive(r, a) is not None]
    now_set = set(now)
    for key in keys:
        pool = [fid for fid in _eligible(snap, band, _without(r, key)) if fid not in now_set]
        out["blocked_by"][key] = len(pool)
        if not pool:
            continue
        if key == "budget":
            price = min(snap.get(f).price for f in pool)
            kind, attr, value, delta = "raise_budget", None, price, round(price - r.budget_max, 2)
            ops = [{"kind": "budget", "value": price}]
        else:
            attr = key.split(":", 1)[1]
            counts: dict[str, int] = {}
            for f in pool:
                v = getattr(snap.get(f), attr)
                if isinstance(v, str):
                    counts[v] = counts.get(v, 0) + 1
            if not counts:
                continue
            value = sorted(counts, key=lambda v: (-counts[v], v))[0]
            kind, delta = "also_allow", None
            ops = _also_allow_ops(r, attr, value)
        after = _eligible(snap, band, _apply(r, kind, attr, value))
        if len(after) <= len(now):  # independent re-check: must actually add verified frames
            continue
        out["offers"].append({"id": f"{kind}:{attr or 'budget'}:{value}", "kind": kind, "attribute": attr,
                              "value": value, "delta": delta, "ops": ops, "eligible_after": len(after),
                              "example_ids": [f for f in after if f not in now_set][:3]})
    out["offers"].sort(key=lambda o: (-o["eligible_after"], o["id"]))
    return out
