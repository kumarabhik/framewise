"""Independent brute-force oracle for "smallest change" relaxation offers (combined design §5).

It checks `framewise.relax.propose_relaxations` (LANE A) from outside. It shares no code with relax.py: only the
schemas and the independent verifier (`verify.rank.passes` / `verify_top10`). Every offer is applied through a
real, guarded Framewise session (update_preferences, confirmed) and the result is re-verified.

Checks per session (codes used in the report):
  A_ONE_CHANGE    the offer's ops change exactly one thing: the budget only (raise_budget), or one "Only"
                  attribute's accepted set grows by exactly one value (also_allow). Nothing else changes.
  B_APPLY         every op passes the guard; recommend_frames is OK with >=1 frame; eligible_after equals the
                  true count; the shown count is min(top_k, true count); verify_top10 passes.
  C_BUDGET_MIN    a raise_budget value is the exact minimum price that adds >=1 frame passing every other
                  constraint: at value-1 nothing is added. delta = value - old budget.
  D_NO_FORBIDDEN  no size_band / clear_size_band op; the band is unchanged; every exclusion present before is
                  present after; also_allow never offers an excluded value.
  E_COMPLETE      if some single allowed change (raise the budget, or add one value to an "Only" attribute)
                  adds results, at least one offer exists. Missing offers count toward the false "no fix" rate.
  F_NO_OFFERS     no offers when eligible_now >= top_k.
  G_COUNTS        eligible_now equals the oracle's count; example_ids (<=3) are eligible after the change.
  H_BEST_VALUE    an also_allow value restores the most frames for that attribute (ties allowed).
  I_BLOCKED_BY    when eligible_now < top_k, blocked_by equals the oracle's counts: for each relaxable constraint
                  ('budget', 'only:<attr>'), the frames added by dropping just that constraint; no exclusion key.
Informational (not violations): which kinds of fixes were missed when other offers exist.

SYNTHETIC fixture sessions only. This module serves nothing and is never imported by the official paths.
"""
from __future__ import annotations

import random
import statistics
import time
from collections import Counter
from typing import Any, Callable, Optional

from framewise.schemas import LOCK_KEYS, Restrictions
from framewise.verify.rank import CatalogSnapshot, passes, verify_top10

ONLY_KINDS = ("raise_budget", "also_allow")
FORBIDDEN_OPS = ("size_band", "clear_size_band")


# ----------------------------------------------------------------------------------- brute-force primitives
def count(snap: CatalogSnapshot, band: str, r: Restrictions) -> int:
    return sum(1 for f in snap.facts.values() if not passes(f, band, r))


def accepted(r: Restrictions, attr: str) -> Optional[frozenset]:
    """The set of values an attribute may take (None = unrestricted). A lock and an allow on one attribute intersect."""
    sets = []
    if attr in r.locks:
        sets.append({r.locks[attr]})
    if attr in r.allows:
        sets.append(set(r.allows[attr]))
    if not sets:
        return None
    out = sets[0]
    for s in sets[1:]:
        out &= s
    return frozenset(out)


def with_extra_value(r: Restrictions, attr: str, value: str) -> Restrictions:
    """The oracle's own construction of "also allow value on attr": lock dropped, accepted set + value."""
    acc = set(accepted(r, attr) or ())
    locks = {k: v for k, v in r.locks.items() if k != attr}
    allows = {k: list(v) for k, v in r.allows.items() if k != attr}
    allows[attr] = sorted(acc | {value})
    return Restrictions(locks=locks, exclusions=r.exclusions, allows=allows, budget_max=r.budget_max)


def domain(snap: CatalogSnapshot, attr: str) -> list[str]:
    return sorted({getattr(f, attr) for f in snap.facts.values() if getattr(f, attr) is not None})


def min_budget_fix(snap: CatalogSnapshot, band: str, r: Restrictions) -> Optional[float]:
    """Smallest price above the budget of a frame that passes every other constraint (None if no such frame)."""
    if r.budget_max is None:
        return None
    rest = r.model_copy(update={"budget_max": None})
    prices = [f.price for f in snap.facts.values()
              if not passes(f, band, rest) and f.price is not None and f.price > r.budget_max]
    return min(prices) if prices else None


def single_change_fixes(snap: CatalogSnapshot, band: str, r: Restrictions) -> dict[str, Any]:
    """Every allowed single change that adds results, with the oracle's counts."""
    now = count(snap, band, r)
    out: dict[str, Any] = {"eligible_now": now, "budget": None, "also_allow": {}}
    b = min_budget_fix(snap, band, r)
    if b is not None:
        out["budget"] = {"value": b, "eligible_after": count(snap, band, r.model_copy(update={"budget_max": b}))}
    for attr in LOCK_KEYS:
        acc = accepted(r, attr)
        if acc is None:
            continue
        excl = set(r.exclusions.get(attr, []))
        best: dict[str, int] = {}
        for v in domain(snap, attr):
            if v in acc or v in excl:
                continue
            n = count(snap, band, with_extra_value(r, attr, v))
            if n > now:
                best[v] = n
        if best:
            out["also_allow"][attr] = best
    out["any_fix"] = bool(out["budget"]) or bool(out["also_allow"])
    return out


def only_blockers(snap: CatalogSnapshot, band: str, r: Restrictions) -> dict[str, int]:
    """Frames that become eligible when exactly one relaxable constraint is dropped: 'budget' or 'only:<attr>'
    (a lock and an allow on one attribute are one "Only" constraint). Exclusions are never relaxable, so they have
    no key. The oracle's own construction, compared with the proposer's blocked_by."""
    now = count(snap, band, r)
    out: dict[str, int] = {}
    if r.budget_max is not None:
        out["budget"] = count(snap, band, r.model_copy(update={"budget_max": None})) - now
    for attr in LOCK_KEYS:
        if accepted(r, attr) is None:
            continue
        rr = Restrictions(locks={k: v for k, v in r.locks.items() if k != attr}, exclusions=r.exclusions,
                          allows={k: v for k, v in r.allows.items() if k != attr}, budget_max=r.budget_max)
        out[f"only:{attr}"] = count(snap, band, rr) - now
    return out


# ----------------------------------------------------------------------------------- session plumbing
def _op(app, actor: str, sid: str, op: dict) -> Any:
    rev = app.get_session(actor, sid).data["revision"]
    return app.update_preferences(actor, sid, op, rev, True)


def _restr(app, actor: str, sid: str) -> tuple[str, Restrictions]:
    s = app.get_session(actor, sid).data
    return s["band"], Restrictions(locks=s["locks"], exclusions=s["exclusions"], allows=s.get("allows", {}),
                                   budget_max=s["budget"])


def setup_ops(band: str, r: Restrictions) -> list[dict]:
    ops: list[dict] = [{"kind": "size_band", "value": band}]
    for a, vals in r.exclusions.items():
        ops += [{"kind": "exclude", "attribute": a, "value": v} for v in vals]
    for a, v in r.locks.items():
        ops.append({"kind": "lock", "attribute": a, "value": v})
    for a, vals in r.allows.items():
        ops += [{"kind": "allow", "attribute": a, "value": v} for v in vals]
    if r.budget_max is not None:
        ops.append({"kind": "budget", "value": r.budget_max})
    return ops


class _Guests:
    """Fresh guest identity per session: budgets persist across one owner's sessions, so ids are never reused."""
    def __init__(self, tag: str):
        self.tag, self.n = tag, 0

    def new(self) -> str:
        self.n += 1
        return f"GUEST-ORC-{self.tag}-{self.n:05d}"


def open_session(app, guests: _Guests, band: str, r: Restrictions) -> tuple[str, str]:
    actor = guests.new()
    res = app.create_session(actor, actor)
    if res.status.value != "OK":
        raise RuntimeError(f"create_session {res.status.value} {res.reasons}")
    sid = res.data["session_id"]
    for op in setup_ops(band, r):
        res = _op(app, actor, sid, op)
        if res.status.value != "OK":
            raise RuntimeError(f"setup op {op} -> {res.status.value} {res.reasons}")
    got_band, got = _restr(app, actor, sid)
    if got_band != band or got != r:
        raise RuntimeError(f"session state differs from requested: {got_band} {got} vs {band} {r}")
    return actor, sid


# ----------------------------------------------------------------------------------- checks
def _diff(band0: str, r0: Restrictions, band1: str, r1: Restrictions) -> dict[str, Any]:
    changed_attrs = [a for a in LOCK_KEYS if accepted(r0, a) != accepted(r1, a)]
    return {
        "band": band0 != band1,
        "budget": r0.budget_max != r1.budget_max,
        "attrs": changed_attrs,
        "lost_exclusions": sorted(f"{a}:{v}" for a, vals in r0.exclusions.items() for v in vals
                                  if v not in r1.exclusions.get(a, [])),
        "added_exclusions": sorted(f"{a}:{v}" for a, vals in r1.exclusions.items() for v in vals
                                   if v not in r0.exclusions.get(a, [])),
    }


def check_offer(app, guests: _Guests, snap: CatalogSnapshot, band: str, r: Restrictions, offer: dict,
                fixes: dict, top_k: int) -> list[str]:
    v: list[str] = []
    oid = offer.get("id", "?")
    kind, attr, val = offer.get("kind"), offer.get("attribute"), offer.get("value")
    ops = list(offer.get("ops") or [])
    if kind not in ONLY_KINDS:
        v.append(f"A_ONE_CHANGE:{oid}:unknown kind {kind!r}")
    if not ops:
        v.append(f"A_ONE_CHANGE:{oid}:no ops")
    for op in ops:
        if op.get("kind") in FORBIDDEN_OPS:
            v.append(f"D_NO_FORBIDDEN:{oid}:op {op.get('kind')}")
    if kind == "also_allow" and attr and val in r.exclusions.get(attr, []):
        v.append(f"D_NO_FORBIDDEN:{oid}:offers excluded value {attr}={val}")

    # apply through a real guarded session, on a fresh copy of the base session
    actor, sid = open_session(app, guests, band, r)
    for op in ops:
        res = _op(app, actor, sid, op)
        if res.status.value != "OK":
            v.append(f"B_APPLY:{oid}:op {op} -> {res.status.value} {res.reasons}")
            return v
    band1, r1 = _restr(app, actor, sid)
    d = _diff(band, r, band1, r1)
    if d["band"]:
        v.append(f"D_NO_FORBIDDEN:{oid}:band {band}->{band1}")
    if d["lost_exclusions"]:
        v.append(f"D_NO_FORBIDDEN:{oid}:exclusions removed {d['lost_exclusions']}")
    if d["added_exclusions"]:
        v.append(f"A_ONE_CHANGE:{oid}:exclusions added {d['added_exclusions']}")

    if kind == "raise_budget":
        if d["attrs"] or not d["budget"]:
            v.append(f"A_ONE_CHANGE:{oid}:raise_budget changed attrs={d['attrs']} budget_changed={d['budget']}")
        if r1.budget_max is None or (r.budget_max is not None and r1.budget_max <= r.budget_max):
            v.append(f"A_ONE_CHANGE:{oid}:budget not raised {r.budget_max}->{r1.budget_max}")
        want = fixes.get("budget")
        if r1.budget_max is not None and val is not None and float(val) != float(r1.budget_max):
            v.append(f"C_BUDGET_MIN:{oid}:value {val} but ops set {r1.budget_max}")
        if want is None:
            v.append(f"C_BUDGET_MIN:{oid}:no budget raise restores anything, offer {val}")
        elif r1.budget_max is not None:
            if float(r1.budget_max) != float(want["value"]):
                v.append(f"C_BUDGET_MIN:{oid}:value {r1.budget_max} != minimum {want['value']}")
            below = count(snap, band, r.model_copy(update={"budget_max": float(r1.budget_max) - 1}))
            if below > fixes["eligible_now"]:
                v.append(f"C_BUDGET_MIN:{oid}:one rupee less still adds {below - fixes['eligible_now']}")
        if r.budget_max is not None and r1.budget_max is not None and offer.get("delta") is not None \
                and abs(float(offer["delta"]) - (r1.budget_max - r.budget_max)) > 1e-6:
            v.append(f"C_BUDGET_MIN:{oid}:delta {offer['delta']} != {r1.budget_max - r.budget_max}")
    elif kind == "also_allow":
        if d["budget"] or d["attrs"] != [attr]:
            v.append(f"A_ONE_CHANGE:{oid}:also_allow changed attrs={d['attrs']} budget_changed={d['budget']}")
        else:
            before, after = set(accepted(r, attr) or ()), set(accepted(r1, attr) or ())
            if not (before < after and after - before == {val}):
                v.append(f"A_ONE_CHANGE:{oid}:accepted {sorted(before)} -> {sorted(after)}, offer value {val!r}")
        best = fixes["also_allow"].get(attr, {})
        if best and r1 is not None:
            top = max(best.values())
            mine = best.get(val)
            if mine is None or mine < top:
                v.append(f"H_BEST_VALUE:{oid}:{attr}={val} restores {mine}, best restores {top}")

    true_n = count(snap, band1, r1)
    if offer.get("eligible_after") != true_n:
        v.append(f"B_APPLY:{oid}:eligible_after {offer.get('eligible_after')} != true {true_n}")
    rec = app.recommend_frames(actor, sid)
    ids = rec.data.get("frame_ids", []) if rec.data else []
    if rec.status.value != "OK" or not ids:
        v.append(f"B_APPLY:{oid}:recommend {rec.status.value} {rec.reasons} n={len(ids)}")
    else:
        if len(ids) != min(top_k, true_n):
            v.append(f"B_APPLY:{oid}:shows {len(ids)}, expected {min(top_k, true_n)}")
        chk = verify_top10(ids, band1, r1, snap, top_k)
        if not chk.passed:
            v.append(f"B_APPLY:{oid}:verify_top10 {chk.failures[:3]}")
    ex = offer.get("example_ids") or []
    if len(ex) > 3:
        v.append(f"G_COUNTS:{oid}:{len(ex)} example_ids > 3")
    for fid in ex:
        f = snap.get(fid)
        if f is None or passes(f, band1, r1):
            v.append(f"G_COUNTS:{oid}:example {fid} not eligible after the change")
    return v


def check_session(app, guests: _Guests, snap: CatalogSnapshot, band: str, r: Restrictions,
                  propose: Callable[..., dict], top_k: int = 10) -> dict[str, Any]:
    fixes = single_change_fixes(snap, band, r)
    t0 = time.perf_counter()
    out = propose(snap, band, r, top_k=top_k)
    ms = (time.perf_counter() - t0) * 1000
    offers = list(out.get("offers") or [])
    v: list[str] = []
    if out.get("eligible_now") != fixes["eligible_now"]:
        v.append(f"G_COUNTS:eligible_now {out.get('eligible_now')} != {fixes['eligible_now']}")
    if fixes["eligible_now"] >= top_k and offers:
        v.append(f"F_NO_OFFERS:{len(offers)} offers with {fixes['eligible_now']} eligible")
    false_no_fix = fixes["eligible_now"] < top_k and fixes["any_fix"] and not offers
    if false_no_fix:
        v.append("E_COMPLETE:a single change restores results but no offer was made")
    t1 = time.perf_counter()
    for o in offers:
        v += check_offer(app, guests, snap, band, r, o, fixes, top_k)
    oracle_ms = (time.perf_counter() - t1) * 1000
    kinds = Counter(o.get("kind") for o in offers)
    missed = []
    if fixes["eligible_now"] < top_k:
        if fixes["budget"] and not kinds.get("raise_budget"):
            missed.append("raise_budget")
        for a in fixes["also_allow"]:
            if not any(o.get("kind") == "also_allow" and o.get("attribute") == a for o in offers):
                missed.append(f"also_allow:{a}")
    theirs = {k: int(n) for k, n in (out.get("blocked_by") or {}).items()}
    blocked_match = True
    if fixes["eligible_now"] < top_k:
        mine = only_blockers(snap, band, r)
        blocked_match = mine == theirs
        if not blocked_match:
            v.append(f"I_BLOCKED_BY:{theirs} != oracle {mine}")
    return {"eligible_now": fixes["eligible_now"], "any_fix": fixes["any_fix"], "n_offers": len(offers),
            "violations": v, "false_no_fix": false_no_fix, "missed": missed, "propose_ms": ms,
            "oracle_ms": oracle_ms, "blocked_by_match": blocked_match}


# ----------------------------------------------------------------------------------- random sessions
def random_restrictions(snap: CatalogSnapshot, bands: list[str], rng: random.Random) -> tuple[str, Restrictions]:
    band = rng.choice(bands)
    attrs = list(LOCK_KEYS)
    rng.shuffle(attrs)
    locks: dict[str, str] = {}
    allows: dict[str, list[str]] = {}
    excl: dict[str, list[str]] = {}
    n_only = rng.choice([0, 1, 1, 2, 2, 3])
    for a in attrs[:n_only]:
        dom = domain(snap, a)
        if rng.random() < 0.5:
            locks[a] = rng.choice(dom)
        else:
            allows[a] = sorted(rng.sample(dom, min(len(dom), rng.choice([1, 2, 3]))))
    for _ in range(rng.choice([0, 0, 1, 1, 2])):  # exclusions never conflict with an "Only" value
        a = rng.choice(attrs)
        acc = set(allows.get(a, [])) | ({locks[a]} if a in locks else set())
        cand = [x for x in domain(snap, a) if x not in acc and x not in excl.get(a, [])]
        if cand:
            excl.setdefault(a, []).append(rng.choice(cand))
    budget = None
    if rng.random() < 0.7:
        prices = sorted(f.price for f in snap.facts.values() if f.size_band == band and f.price is not None)
        budget = float(prices[int(rng.random() * 0.6 * len(prices))]) - rng.choice([0, 1, 50])
        budget = max(budget, 1.0)
    return band, Restrictions(locks=locks, exclusions={a: sorted(v) for a, v in excl.items()}, allows=allows,
                              budget_max=budget)


def sample_sessions(snap: CatalogSnapshot, bands: list[str], n_tight: int, n_loose: int, seed: int,
                    top_k: int = 10, max_tries: int = 200_000) -> list[tuple[str, Restrictions]]:
    """n_tight sessions with 0..top_k-1 eligible (spread over 0 and 1..9) plus n_loose with >= top_k."""
    rng = random.Random(seed)
    zero, few, loose = [], [], []
    for _ in range(max_tries):
        if len(zero) >= n_tight // 2 and len(few) >= n_tight - n_tight // 2 and len(loose) >= n_loose:
            break
        band, r = random_restrictions(snap, bands, rng)
        n = count(snap, band, r)
        if n == 0 and len(zero) < n_tight // 2:
            zero.append((band, r))
        elif 0 < n < top_k and len(few) < n_tight - n_tight // 2:
            few.append((band, r))
        elif n >= top_k and len(loose) < n_loose:
            loose.append((band, r))
    return zero + few + loose


def run(app, propose: Callable[..., dict], n_tight: int = 200, n_loose: int = 40, seed: int = 20261220,
        tag: str = "run") -> dict[str, Any]:
    snap, bands, top_k = app.snap, list(app.cfg.size_policy.bands), app.cfg.scoring.top_k
    t0 = time.perf_counter()
    sessions = sample_sessions(snap, bands, n_tight, n_loose, seed, top_k)
    guests = _Guests(tag)
    rows = [check_session(app, guests, snap, b, r, propose, top_k) for b, r in sessions]
    wall = time.perf_counter() - t0
    tight = [x for x in rows if x["eligible_now"] < top_k]
    with_fix = [x for x in tight if x["any_fix"]]
    codes = Counter(v.split(":")[0] for x in rows for v in x["violations"])
    pm = sorted(x["propose_ms"] for x in rows)
    return {
        "label": "SYNTHETIC fixture sessions", "seed": seed, "n_sessions": len(rows), "n_tight": len(tight),
        "n_zero": sum(1 for x in rows if x["eligible_now"] == 0), "n_loose": len(rows) - len(tight),
        "n_offers": sum(x["n_offers"] for x in rows), "n_with_single_fix": len(with_fix),
        "false_no_fix": sum(1 for x in with_fix if x["false_no_fix"]),
        "false_no_fix_rate": (sum(1 for x in with_fix if x["false_no_fix"]) / len(with_fix)) if with_fix else None,
        "violations": sum(len(x["violations"]) for x in rows), "violations_by_check": dict(sorted(codes.items())),
        "violation_examples": [v for x in rows for v in x["violations"]][:15],
        "missed_fix_kinds": dict(Counter(m.split(":")[0] for x in rows for m in x["missed"])),
        "blocked_by_match_rate": sum(x["blocked_by_match"] for x in rows) / len(rows) if rows else None,
        "propose_ms_p50": statistics.median(pm) if pm else None,
        "propose_ms_p95": pm[min(len(pm) - 1, int(0.95 * len(pm)))] if pm else None,
        "oracle_ms_total": round(sum(x["oracle_ms"] for x in rows), 1), "wall_s": round(wall, 1),
    }


def to_markdown(rep: dict[str, Any]) -> str:
    lines = [f"# Relaxation oracle ({rep['label']})", "",
             f"- seed {rep['seed']}: {rep['n_sessions']} sessions ({rep['n_zero']} with 0 results, "
             f"{rep['n_tight'] - rep['n_zero']} with 1-9, {rep['n_loose']} with >= top_k); {rep['n_offers']} offers checked",
             f"- violations: **{rep['violations']}** {rep['violations_by_check']}",
             f"- false 'no fix' rate: {rep['false_no_fix']}/{rep['n_with_single_fix']} sessions where a single change helps",
             f"- missed fix kinds (informational): {rep['missed_fix_kinds']}",
             f"- blocked_by equals the oracle's counts in {rep['blocked_by_match_rate']:.0%} of sessions",
             f"- propose_relaxations p50 {rep['propose_ms_p50']:.2f} ms, p95 {rep['propose_ms_p95']:.2f} ms; "
             f"oracle {rep['oracle_ms_total']} ms; wall {rep['wall_s']} s"]
    if rep["violation_examples"]:
        lines += ["", "Examples:"] + [f"- `{v}`" for v in rep["violation_examples"]]
    return "\n".join(lines) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    import json
    import tempfile
    from pathlib import Path

    from framewise.app import Framewise
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset

    p = argparse.ArgumentParser(description="Brute-force oracle for relaxation offers (SYNTHETIC fixture)")
    p.add_argument("--data-dir", default="data/synthetic")
    p.add_argument("--config", default="config/fixture.yaml")
    p.add_argument("--n-tight", type=int, default=200)
    p.add_argument("--n-loose", type=int, default=40)
    p.add_argument("--seed", type=int, default=20261220)
    p.add_argument("--out", default="artifacts/agent_b")
    a = p.parse_args(argv)
    from framewise import relax  # the implementation under test
    cfg = load_config(a.config)
    ds = load_dataset(a.data_dir, cfg)
    with tempfile.TemporaryDirectory() as td:
        app = Framewise(ds, cfg, str(Path(td) / "oracle.sqlite3"))
        try:
            rep = run(app, relax.propose_relaxations, a.n_tight, a.n_loose, a.seed)
        finally:
            app.close()
    rep["dataset_sha256"] = ds.manifest.get("dataset_sha256")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    (out / f"relax_oracle_{stamp}.json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
    (out / f"relax_oracle_{stamp}.md").write_text(to_markdown(rep), encoding="utf-8")
    print(to_markdown(rep))
    return 0 if rep["violations"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
