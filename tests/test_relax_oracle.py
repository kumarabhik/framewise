"""Independent oracle for relaxation offers (evals/relax_oracle.py).

Until LANE A's framewise.relax lands, the oracle is validated against a small brute-force REFERENCE proposer
defined here (test-only). Mutating that reference must be flagged by the oracle. Once framewise.relax exists,
the same checks and mutations run against the real implementation (importorskip otherwise).
"""
from __future__ import annotations

import ast
import copy
from pathlib import Path

import pytest

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.evals import relax_oracle as ro
from framewise.schemas import LOCK_KEYS, Restrictions
from framewise.verify.rank import passes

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
    a = Framewise(ds, cfg, str(tmp_path / "o.sqlite3"))
    yield a
    a.close()


# ------------------------------------------------------------------ test-only reference proposer
def reference_propose(snap, band, r: Restrictions, top_k: int = 10) -> dict:
    """Brute force: minimum budget raise, and per "Only" attribute the value restoring the most frames.
    A lock is converted by: clear attr -> re-add its exclusions -> allow old value -> allow new value."""
    def n(rr):
        return sum(1 for f in snap.facts.values() if not passes(f, band, rr))
    now = n(r)
    out = {"eligible_now": now, "blocked_by": {}, "offers": []}
    if now >= top_k:
        return out
    if r.budget_max is not None:
        out["blocked_by"]["budget"] = n(Restrictions(locks=r.locks, exclusions=r.exclusions, allows=r.allows)) - now
    for attr in LOCK_KEYS:
        if attr in r.locks or attr in r.allows:
            out["blocked_by"][f"only:{attr}"] = n(Restrictions(
                locks={k: x for k, x in r.locks.items() if k != attr}, exclusions=r.exclusions,
                allows={k: x for k, x in r.allows.items() if k != attr}, budget_max=r.budget_max)) - now
    if r.budget_max is not None:
        rest = r.model_copy(update={"budget_max": None})
        ps = [f.price for f in snap.facts.values() if not passes(f, band, rest) and f.price and f.price > r.budget_max]
        if ps:
            p = min(ps)
            rr = r.model_copy(update={"budget_max": p})
            out["offers"].append({"id": "b", "kind": "raise_budget", "attribute": None, "value": p,
                                  "delta": p - r.budget_max, "ops": [{"kind": "budget", "value": p}],
                                  "eligible_after": n(rr), "example_ids": []})
    for attr in LOCK_KEYS:
        if attr not in r.locks and attr not in r.allows:
            continue
        cur = {r.locks[attr]} if attr in r.locks else set(r.allows[attr])
        best = None
        for v in sorted({getattr(f, attr) for f in snap.facts.values()} - cur - set(r.exclusions.get(attr, [])) - {None}):
            allows = {**{k: list(x) for k, x in r.allows.items()}, attr: sorted(cur | {v})}
            rr = Restrictions(locks={k: x for k, x in r.locks.items() if k != attr}, exclusions=r.exclusions,
                              allows=allows, budget_max=r.budget_max)
            m = n(rr)
            if m > now and (best is None or m > best[1]):
                best = (v, m)
        if best:
            if attr in r.locks:
                ops = ([{"kind": "clear", "attribute": attr}]
                       + [{"kind": "exclude", "attribute": attr, "value": e} for e in r.exclusions.get(attr, [])]
                       + [{"kind": "allow", "attribute": attr, "value": r.locks[attr]}])
            else:
                ops = []
            ops.append({"kind": "allow", "attribute": attr, "value": best[0]})
            out["offers"].append({"id": f"a-{attr}", "kind": "also_allow", "attribute": attr, "value": best[0],
                                  "delta": None, "ops": ops, "eligible_after": best[1], "example_ids": []})
    return out


# ------------------------------------------------------------------ mutations
def mut_relax_exclusion(propose):
    """(i) an offer that also drops an exclusion: clear the excluded attribute without re-adding it."""
    def p(snap, band, r, top_k=10):
        out = copy.deepcopy(propose(snap, band, r, top_k=top_k))
        if r.exclusions and out["offers"]:
            a = sorted(r.exclusions)[0]
            out["offers"][0]["ops"] = [{"kind": "clear", "attribute": a}] + out["offers"][0]["ops"]
        return out
    return p


def mut_budget_plus_one(propose):
    """(ii) a raise_budget offer one rupee too high."""
    def p(snap, band, r, top_k=10):
        out = copy.deepcopy(propose(snap, band, r, top_k=top_k))
        for o in out["offers"]:
            if o["kind"] == "raise_budget":
                o["value"] += 1
                o["delta"] = (o["delta"] or 0) + 1
                o["ops"] = [{"kind": "budget", "value": o["value"]}]
        return out
    return p


def mut_two_fields(propose):
    """(iii) an also_allow offer that also raises the budget (two changes in one offer)."""
    def p(snap, band, r, top_k=10):
        out = copy.deepcopy(propose(snap, band, r, top_k=top_k))
        for o in out["offers"]:
            if o["kind"] == "also_allow":
                o["ops"] = o["ops"] + [{"kind": "budget", "value": (r.budget_max or 1000) + 5000}]
        return out
    return p


def mut_no_offers(propose):
    def p(snap, band, r, top_k=10):
        out = copy.deepcopy(propose(snap, band, r, top_k=top_k))
        out["offers"] = []
        return out
    return p


def mut_blocked_by_exclusion(propose):
    """blocked_by that lists an exclusion as relaxable and drops a real key."""
    def p(snap, band, r, top_k=10):
        out = copy.deepcopy(propose(snap, band, r, top_k=top_k))
        out["blocked_by"] = {**{k: v + 1 for k, v in out["blocked_by"].items()}, "exclude:colour": 3}
        return out
    return p


def mut_relax_size(propose):
    def p(snap, band, r, top_k=10):
        out = copy.deepcopy(propose(snap, band, r, top_k=top_k))
        for o in out["offers"]:
            o["ops"] = o["ops"] + [{"kind": "size_band", "value": "large" if band != "large" else "small"}]
        return out
    return p


def _session(snap, cfg, seed, want):
    """A deterministic session matching predicate `want(band, r, eligible)`."""
    import random
    rng = random.Random(seed)
    for _ in range(50_000):
        band, r = ro.random_restrictions(snap, list(cfg.size_policy.bands), rng)
        if want(band, r, ro.count(snap, band, r)):
            return band, r
    raise AssertionError("no session found")


def _codes(res):
    return {v.split(":")[0] for v in res["violations"]}


# ------------------------------------------------------------------ primitives
def test_count_matches_recommend_frames(app, cfg):
    band, r = _session(app.snap, cfg, 1, lambda b, r, n: 0 < n < 10)
    actor, sid = ro.open_session(app, ro._Guests("t"), band, r)
    ids = app.recommend_frames(actor, sid).data["frame_ids"]
    assert len(ids) == ro.count(app.snap, band, r)


def test_min_budget_fix_is_minimal(app, cfg):
    band, r = _session(app.snap, cfg, 2, lambda b, r, n: r.budget_max is not None and n < 10
                       and ro.min_budget_fix(app.snap, b, r) is not None)
    p = ro.min_budget_fix(app.snap, band, r)
    now = ro.count(app.snap, band, r)
    assert ro.count(app.snap, band, r.model_copy(update={"budget_max": p})) > now
    assert ro.count(app.snap, band, r.model_copy(update={"budget_max": p - 1})) == now


def test_with_extra_value_converts_lock_to_allow_set():
    r = Restrictions(locks={"shape": "round"}, exclusions={"colour": ["red"]}, budget_max=1500)
    rr = ro.with_extra_value(r, "shape", "oval")
    assert rr.locks == {} and rr.allows == {"shape": ["oval", "round"]}
    assert rr.exclusions == r.exclusions and rr.budget_max == 1500


def test_sampler_hits_zero_few_and_loose(app, cfg):
    ss = ro.sample_sessions(app.snap, list(cfg.size_policy.bands), 20, 4, seed=7)
    ns = [ro.count(app.snap, b, r) for b, r in ss]
    assert sum(n == 0 for n in ns) == 10 and sum(0 < n < 10 for n in ns) == 10 and sum(n >= 10 for n in ns) == 4
    assert ss == ro.sample_sessions(app.snap, list(cfg.size_policy.bands), 20, 4, seed=7)  # seeded


# ------------------------------------------------------------------ oracle vs the reference proposer
def test_reference_proposer_is_clean(app):
    rep = ro.run(app, reference_propose, n_tight=30, n_loose=6, seed=11, tag="ref")
    assert rep["n_sessions"] == 36 and rep["n_offers"] > 20
    assert rep["violations"] == 0, rep["violation_examples"]
    assert rep["false_no_fix"] == 0


@pytest.mark.parametrize("mutate,code,want", [
    (mut_relax_exclusion, "D_NO_FORBIDDEN", lambda b, r, n: n < 10 and r.exclusions and r.budget_max
     and ro.min_budget_fix(_SNAP[0], b, r) is not None),
    (mut_budget_plus_one, "C_BUDGET_MIN", lambda b, r, n: n < 10 and r.budget_max
     and ro.min_budget_fix(_SNAP[0], b, r) is not None),
    (mut_two_fields, "A_ONE_CHANGE", lambda b, r, n: n < 10 and ro.single_change_fixes(_SNAP[0], b, r)["also_allow"]),
    (mut_no_offers, "E_COMPLETE", lambda b, r, n: n < 10 and ro.single_change_fixes(_SNAP[0], b, r)["any_fix"]),
    (mut_relax_size, "D_NO_FORBIDDEN", lambda b, r, n: n < 10 and ro.single_change_fixes(_SNAP[0], b, r)["any_fix"]),
    (mut_blocked_by_exclusion, "I_BLOCKED_BY", lambda b, r, n: n < 10 and r.budget_max is not None),
], ids=["relax_exclusion", "budget_plus_1", "two_fields", "no_offers", "relax_size", "blocked_by"])
def test_oracle_flags_mutated_reference(app, cfg, mutate, code, want):
    _SNAP[:] = [app.snap]
    band, r = _session(app.snap, cfg, 3, want)
    clean = ro.check_session(app, ro._Guests("c"), app.snap, band, r, reference_propose)
    assert clean["violations"] == []
    bad = ro.check_session(app, ro._Guests("m"), app.snap, band, r, mutate(reference_propose))
    assert code in _codes(bad), bad["violations"]


def test_offers_when_enough_results_are_flagged(app, cfg):
    band, r = _session(app.snap, cfg, 4, lambda b, r, n: n >= 10 and r.budget_max is not None)

    def eager(snap, b, rr, top_k=10):
        return {"eligible_now": ro.count(snap, b, rr), "blocked_by": {},
                "offers": [{"id": "x", "kind": "raise_budget", "attribute": None, "value": rr.budget_max + 100,
                            "delta": 100, "ops": [{"kind": "budget", "value": rr.budget_max + 100}],
                            "eligible_after": 0, "example_ids": []}]}
    res = ro.check_session(app, ro._Guests("f"), app.snap, band, r, eager)
    assert "F_NO_OFFERS" in _codes(res)


_SNAP: list = []


# ------------------------------------------------------------------ the real implementation (LANE A)
def _relax():
    return pytest.importorskip("framewise.relax", reason="framewise.relax not landed yet (LANE A)")


def test_real_relax_passes_oracle(app):
    relax = _relax()
    rep = ro.run(app, relax.propose_relaxations, n_tight=40, n_loose=8, seed=20261220, tag="real")
    assert rep["violations"] == 0, rep["violation_examples"]
    assert rep["false_no_fix"] == 0


def test_app_skill_matches_function_and_writes_nothing(app, cfg):
    relax = _relax()
    band, r = _session(app.snap, cfg, 8, lambda b, r, n: n < 10 and ro.single_change_fixes(app.snap, b, r)["any_fix"])
    actor, sid = ro.open_session(app, ro._Guests("s"), band, r)
    rev = app.get_session(actor, sid).data["revision"]
    res = app.suggest_relaxations(actor, sid)
    assert res.status.value == "OK"
    want = relax.propose_relaxations(app.snap, band, r, top_k=10)
    assert {k: res.data[k] for k in ("eligible_now", "blocked_by", "offers")} == want and want["offers"]
    assert app.get_session(actor, sid).data["revision"] == rev  # read-only
    assert app.suggest_relaxations("SOMEONE-ELSE", sid).status.value == "BLOCK"  # owner-scoped


@pytest.mark.parametrize("mutate,code", [(mut_relax_exclusion, "D_NO_FORBIDDEN"), (mut_budget_plus_one, "C_BUDGET_MIN"),
                                         (mut_two_fields, "A_ONE_CHANGE")],
                         ids=["relax_exclusion", "budget_plus_1", "two_fields"])
def test_oracle_flags_mutated_real_relax(app, cfg, monkeypatch, mutate, code):
    relax = _relax()
    real = relax.propose_relaxations
    monkeypatch.setattr(relax, "propose_relaxations", mutate(real))
    rep = ro.run(app, relax.propose_relaxations, n_tight=30, n_loose=0, seed=5, tag="mreal")
    assert rep["violations_by_check"].get(code, 0) > 0, rep["violations_by_check"]


def test_official_paths_do_not_import_the_oracle():
    for mod in ("app.py", "api.py", "guard.py", "rank/popularity.py", "verify/rank.py"):
        p = ROOT / "src" / "framewise" / mod
        if not p.exists():
            continue
        names = {getattr(n, "module", None) or "" for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
                 if isinstance(n, ast.ImportFrom)}
        names |= {a.name for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))) if isinstance(n, ast.Import)
                  for a in n.names}
        assert not any("relax_oracle" in x for x in names), mod
