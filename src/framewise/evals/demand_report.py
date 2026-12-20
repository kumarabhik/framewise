"""Unmet-demand report (combined design §6 "Separate a genuine assortment gap from a failed search").

OFFLINE, READ-ONLY, VALIDATION SPLIT ONLY. SYNTHETIC / UNVERIFIED demand signals, NOT a sales forecast.

There is no logged filter-session data, so request signatures are built by a FIXED protocol (no per-case choice),
one or two per validation purchase, from the purchased frame (a stand-in for "the style the shopper wanted"):
  * band: the shopper's recorded band if the config records one, else the purchased frame's band (stands in for
    the band the shopper would declare); None if both are unknown -> incomplete request;
  * same_style: "Only" locks on the purchased frame's shape and colour (the first two LOCK_KEYS in fixed order, as in
    evals/lock_coverage with k = 2; known values only, an unknown value cannot be locked). Locking all four leaves
    fewer than top_k frames for ~96% of requests, which says nothing; STYLE_LOCKS is a parameter;
  * same_style_cheaper: same_style plus budget = purchased price - 1 (strictly cheaper), when the price is known.
A request is UNMET when the ranker (popularity fitted on pre-validation history only) shows fewer than top_k
frames. Each unmet request gets every applicable flag and ONE primary gap by the design's conservative precedence:
  incomplete_request  no band
  retrieval_gap       eligible frames exist that the ranker did not show (shown < min(top_k, eligible))
  stock_gap           a matching frame exists but stock is zero: stock is UNKNOWN in this data -> always 0, UNCHECKED
  evidence_gap        frames failing ONLY because of unknown facts (band/attribute/price) could change the answer:
                      eligible == 0 (some instead of none) or eligible + those frames >= top_k (a full list)
  price_gap           relax.propose_relaxations offers raise_budget
  potential_design_gap  no catalogue frame satisfies band + locks at any price (and no evidence gap)
  thin_assortment     none of the above: 1..top_k-1 frames exist, all shown, no budget fix (reported separately;
                      the design counts only potential_design_gap as a design gap)
Grouping: (band, locked values, request kind). One request per shopper per group (cap). A group is reported
only with support >= k distinct shoppers; smaller groups are pooled as "<k". The unmet rate divides unmet by all
comparable requests in the group, with a Wilson 95% interval. No shopper or frame ids appear in the output.
"""
from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional

from framewise.rank.popularity import GlobalPopularity
from framewise.schemas import LOCK_KEYS, Restrictions
from framewise.verify.rank import CatalogSnapshot, FrameFact, passes

LABEL = "SYNTHETIC/UNVERIFIED demand signal: not a sales forecast, not shopper prevalence"
PRECEDENCE = ("incomplete_request", "retrieval_gap", "stock_gap", "evidence_gap", "price_gap",
              "potential_design_gap", "thin_assortment")
KINDS = ("same_style", "same_style_cheaper")
STYLE_LOCKS = ("shape", "colour")


def _known(x: Any) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))


def unknown_only(f: FrameFact, band: str, r: Restrictions) -> bool:
    """True when the frame fails, and every failure is caused by a missing fact (could pass if the fact were known)."""
    bad = passes(f, band, r)
    if not bad:
        return False
    for b in bad:
        if b == "FRAME_BAND_UNKNOWN":
            continue
        if b == "OUT_OF_BAND":
            return False
        kind, _, attr = b.partition(":")
        if kind in ("LOCK_VIOLATION", "EXCLUSION_VIOLATION", "ALLOW_VIOLATION"):
            if getattr(f, attr) is not None:
                return False
        elif kind == "BUDGET_VIOLATION":
            if f.price is not None:
                return False
        else:
            return False
    return True


def wilson(k: int, n: int, z: float = 1.96) -> tuple[Optional[float], Optional[float]]:
    if n == 0:
        return None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def requests_for(ds, cfg, split: str = "validation", style_locks: tuple = STYLE_LOCKS) -> list[dict[str, Any]]:
    """The fixed protocol above. Rows carry the shopper id only for the per-group cap; it is never output."""
    if split != "validation":
        raise ValueError("demand report uses the validation split only")
    cat = ds.catalog.set_index("frame_id")
    out = []
    for p in ds.split_purchases(split).sort_values("purchase_id").itertuples(index=False):
        if p.frame_id not in cat.index:
            continue
        fr = cat.loc[p.frame_id]
        band = ds.shopper_band(p.shopper_id) or (fr["size_band"] if _known(fr["size_band"]) else None)
        locks = {k: str(fr[k]) for k in style_locks if _known(fr[k])}
        out.append({"shopper": p.shopper_id, "kind": "same_style", "band": band, "r": Restrictions(locks=locks)})
        if _known(fr["price_inr"]) and float(fr["price_inr"]) > 1:
            out.append({"shopper": p.shopper_id, "kind": "same_style_cheaper", "band": band,
                        "r": Restrictions(locks=locks, budget_max=float(fr["price_inr"]) - 1)})
    return out


def diagnose(snap: CatalogSnapshot, ranker, band: Optional[str], r: Restrictions, top_k: int) -> dict[str, Any]:
    from framewise.relax import propose_relaxations
    if band is None:
        return {"shown": 0, "eligible": None, "unmet": True, "flags": ["incomplete_request"],
                "primary": "incomplete_request"}
    res = ranker.rank(band, "", r, top_k=top_k)
    shown = len(res.frame_ids)
    eligible = sum(1 for f in snap.facts.values() if not passes(f, band, r))
    if shown >= top_k:
        return {"shown": shown, "eligible": eligible, "unmet": False, "flags": [], "primary": None}
    flags = []
    if shown < min(top_k, eligible):
        flags.append("retrieval_gap")
    n_unknown = sum(1 for f in snap.facts.values() if unknown_only(f, band, r))
    if n_unknown and (eligible == 0 or eligible + n_unknown >= top_k):
        flags.append("evidence_gap")
    offers = propose_relaxations(snap, band, r, top_k)["offers"]
    if any(o["kind"] == "raise_budget" for o in offers):
        flags.append("price_gap")
    any_price = r.model_copy(update={"budget_max": None})
    if sum(1 for f in snap.facts.values() if not passes(f, band, any_price)) == 0 and "evidence_gap" not in flags:
        flags.append("potential_design_gap")
    if not flags:
        flags.append("thin_assortment")
    primary = next(g for g in PRECEDENCE if g in flags)
    return {"shown": shown, "eligible": eligible, "unmet": True, "flags": flags, "primary": primary}


def group_key(band: Optional[str], r: Restrictions, kind: str) -> str:
    locks = "|".join(f"{k}={r.locks[k]}" for k in LOCK_KEYS if k in r.locks)
    return f"{band or 'NO_BAND'}|{locks}|{kind}"


def build(ds, cfg, k: int = 5, split: str = "validation", style_locks: tuple = STYLE_LOCKS) -> dict[str, Any]:
    t0 = time.perf_counter()
    top_k = cfg.scoring.top_k
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    ranker = GlobalPopularity(ds.catalog, cfg).fit(ds.history_before(split), ds.shoppers)  # past-only history
    reqs = requests_for(ds, cfg, split, style_locks)
    cache: dict[tuple, dict] = {}
    groups: dict[str, dict[str, Any]] = defaultdict(lambda: {"shoppers": set(), "n": 0, "unmet": 0,
                                                             "primary": Counter()})
    totals = {kind: {"requests": 0, "unmet": 0, "zero_results": 0, "primary": Counter(), "flags": Counter()} for kind in KINDS}
    for q in reqs:
        key = group_key(q["band"], q["r"], q["kind"])
        g = groups[key]
        if q["shopper"] in g["shoppers"]:  # cap: one request per shopper per group
            continue
        sig = (q["band"], q["r"].model_dump_json())
        if sig not in cache:
            cache[sig] = diagnose(snap, ranker, q["band"], q["r"], top_k)
        d = cache[sig]
        g["shoppers"].add(q["shopper"])
        g["n"] += 1
        t = totals[q["kind"]]
        t["requests"] += 1
        if d["unmet"]:
            g["unmet"] += 1
            g["primary"][d["primary"]] += 1
            t["unmet"] += 1
            t["zero_results"] += int(d["shown"] == 0)
            t["primary"][d["primary"]] += 1
            t["flags"].update(d["flags"])
    shown, hidden = [], {"groups": 0, "requests": 0, "unmet": 0}
    for key, g in groups.items():
        support = len(g["shoppers"])
        if support < k:
            hidden["groups"] += 1
            hidden["requests"] += g["n"]
            hidden["unmet"] += g["unmet"]
            continue
        if g["unmet"] == 0:
            continue
        band, *rest = key.split("|")
        lo, hi = wilson(g["unmet"], g["n"])
        shown.append({"band": band, "locks": "|".join(rest[:-1]), "kind": rest[-1], "support_shoppers": support,
                      "comparable": g["n"], "unmet": g["unmet"], "unmet_rate": round(g["unmet"] / g["n"], 3),
                      "wilson95": [round(lo, 3), round(hi, 3)],
                      "primary": dict(sorted(g["primary"].items(), key=lambda kv: PRECEDENCE.index(kv[0])))})
    shown.sort(key=lambda x: (-x["unmet"], -x["unmet_rate"], x["band"], x["locks"], x["kind"]))
    for t in totals.values():
        t["primary"] = {g: t["primary"].get(g, 0) for g in PRECEDENCE}
        t["flags"] = {g: t["flags"].get(g, 0) for g in PRECEDENCE}
        t["primary"]["stock_gap"] = 0  # stock unknown in this data
    return {
        "label": LABEL, "split": split, "dataset_mode": cfg.dataset_mode,
        "dataset_sha256": ds.manifest.get("dataset_sha256"), "k_min_support": k, "top_k": top_k,
        "protocol": f"same_style / same_style_cheaper from each validation purchase, locks {list(style_locks)} "
                    "(see module docstring)",
        "ranker": "global_popularity fitted on pre-validation history", "stock": "UNCHECKED (stock unknown): stock_gap = 0",
        "n_requests_raw": len(reqs), "totals": totals, "groups_reported": shown, "suppressed_lt_k": hidden,
        "unique_signatures": len(cache), "wall_s": round(time.perf_counter() - t0, 1),
    }


def to_markdown(rep: dict[str, Any], max_rows: int = 25) -> str:
    L = [f"# Unmet demand: {rep['dataset_mode']} ({rep['label']})", "",
         f"- split {rep['split']} · dataset {str(rep['dataset_sha256'])[:16]} · k = {rep['k_min_support']} distinct shoppers · "
         f"top_k {rep['top_k']} · {rep['ranker']} · stock {rep['stock']}",
         f"- {rep['n_requests_raw']} raw requests, {rep['unique_signatures']} unique signatures, {rep['wall_s']} s", "",
         "| request kind | requests (capped) | unmet (< top_k) | of which 0 results | " + " | ".join(PRECEDENCE) + " |",
         "|---|---|---|---|" + "---|" * len(PRECEDENCE)]
    for kind, t in rep["totals"].items():
        L.append(f"| {kind} | {t['requests']} | {t['unmet']} | {t['zero_results']} | " + " | ".join(
            ("0 (UNCHECKED)" if g == "stock_gap" else str(t["primary"][g])) for g in PRECEDENCE) + " |")
    L += ["", f"Groups with support >= {rep['k_min_support']} and at least one unmet request "
              f"({len(rep['groups_reported'])}; top {max_rows} by unmet count):", "",
          "| band | locks | kind | shoppers | unmet / comparable | rate [Wilson 95%] | primary gap |", "|---|---|---|---|---|---|---|"]
    for g in rep["groups_reported"][:max_rows]:
        L.append(f"| {g['band']} | {g['locks'].replace('|', ', ')} | {g['kind']} | {g['support_shoppers']} | "
                 f"{g['unmet']} / {g['comparable']} | {g['unmet_rate']:.2f} [{g['wilson95'][0]:.2f}, {g['wilson95'][1]:.2f}] | "
                 + ", ".join(f"{k} {v}" for k, v in g["primary"].items()) + " |")
    h = rep["suppressed_lt_k"]
    L += ["", f"Suppressed (<{rep['k_min_support']} shoppers): {h['groups']} groups, {h['requests']} requests, {h['unmet']} unmet."]
    return "\n".join(L) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    ap = argparse.ArgumentParser(description="Unmet-demand report (validation split, read-only)")
    ap.add_argument("--data-dir", default="data/synthetic")
    ap.add_argument("--config", default="config/fixture.yaml")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--out", required=True, help="output stem, e.g. docs/agent_b/demand_fixture")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    rep = build(load_dataset(a.data_dir, cfg), cfg, a.k)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
    out.with_suffix(".md").write_text(to_markdown(rep), encoding="utf-8")
    print(to_markdown(rep, 10))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
