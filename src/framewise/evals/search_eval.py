"""Offline AI-search eval: exact-filter-only vs semantic-only vs hybrid on the same labelled queries.

Labels are author-written attribute predicates over the synthetic catalogue (no ODIN data, no provider).
Two subsets, reported separately:
  explicit - the query names attributes, often messily (Hinglish, -ish, plurals, negation, budget). Labels are the
             stated constraints, so they are objective.
  vague    - style words only ("retro", "office"). Labels are the author's style judgement and overlap the
             hand-written glossary in search.py, so these numbers are CIRCULAR-RISK evidence, not proof.
Metric: precision@10 = frames satisfying the label / 10 (fixed denominator; unanswered/ASK counts 0 in `p10_all`);
`purity` = satisfying / returned.
`p10_ceiling` = min(10, frames in band satisfying the label) / 10: the best any system could score on that query.
`hard_violations` counts returned frames that break an explicit query constraint (exclusion, budget, named value).
The query set is small (n shown) and synthetic: differences are directional, not significant.
"""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

from framewise.search import _backend, frame_doc, merge_filters
from framewise.verify.rank import passes

# clause = {attr: [allowed values]} -> satisfied if ANY attr matches (OR); a label is a list of clauses (AND).
# Special keys: price_max / price_min (numbers), <attr>_not (values that must NOT appear).
QUERIES: list[dict[str, Any]] = [
    {"q": "gold nahi, 2500 tak", "set": "explicit", "label": [{"colour_not": ["gold"]}, {"price_max": 2500}]},
    {"q": "roundish golden", "set": "explicit", "label": [{"shape": ["round"]}, {"colour": ["gold"]}]},
    {"q": "round metal under 2k", "set": "explicit", "label": [{"shape": ["round"]}, {"material": ["metal"]}, {"price_max": 2000}]},
    {"q": "no black", "set": "explicit", "label": [{"colour_not": ["black"]}]},
    {"q": "rimless", "set": "explicit", "label": [{"frame_type": ["rimless"]}]},
    {"q": "cat eye pink", "set": "explicit", "label": [{"shape": ["cat_eye"]}, {"colour": ["pink"]}]},
    {"q": "aviator style", "set": "explicit", "label": [{"shape": ["aviator"]}]},
    {"q": "clear transparent", "set": "explicit", "label": [{"colour": ["clear"]}]},
    {"q": "rectangular black frames", "set": "explicit", "label": [{"shape": ["rectangle"]}, {"colour": ["black"]}]},
    {"q": "something in tortoise brown", "set": "explicit", "label": [{"colour": ["brown"]}]},
    {"q": "squarish acetate", "set": "explicit", "label": [{"shape": ["square"]}, {"material": ["acetate"]}]},
    {"q": "half rimmed specs", "set": "explicit", "label": [{"frame_type": ["half_rim"]}]},
    {"q": "oval frames, nothing red", "set": "explicit", "label": [{"shape": ["oval"]}, {"colour_not": ["red"]}]},
    {"q": "blue geometric", "set": "explicit", "label": [{"shape": ["geometric"]}, {"colour": ["blue"]}]},
    {"q": "specs below 1500", "set": "explicit", "label": [{"price_max": 1500}]},
    {"q": "golden aviators", "set": "explicit", "label": [{"shape": ["aviator"]}, {"colour": ["gold"]}]},
    {"q": "metal round glasses no gold", "set": "explicit", "label": [{"shape": ["round"]}, {"material": ["metal"]}, {"colour_not": ["gold"]}]},
    {"q": "transparent cat-eye", "set": "explicit", "label": [{"shape": ["cat_eye"]}, {"colour": ["clear"]}]},
    {"q": "grey metal", "set": "explicit", "label": [{"colour": ["grey"]}, {"material": ["metal"]}]},
    {"q": "green frames under 1800", "set": "explicit", "label": [{"colour": ["green"]}, {"price_max": 1800}]},
    {"q": "something sleek for office", "set": "vague", "label": [{"shape": ["rectangle"], "frame_type": ["half_rim"]}]},
    {"q": "retro vintage look", "set": "vague", "label": [{"shape": ["round", "cat_eye"]}]},
    {"q": "bold statement glasses", "set": "vague", "label": [{"shape": ["square", "geometric"], "colour": ["red"]}]},
    {"q": "minimal barely there", "set": "vague", "label": [{"frame_type": ["rimless"], "colour": ["clear"]}]},
    {"q": "pilot style", "set": "vague", "label": [{"shape": ["aviator"]}]},
    {"q": "glam party look", "set": "vague", "label": [{"shape": ["cat_eye"], "colour": ["gold"]}]},
    {"q": "earthy warm tones", "set": "vague", "label": [{"colour": ["brown", "green"]}]},
    {"q": "professional browline", "set": "vague", "label": [{"frame_type": ["half_rim"], "material": ["mixed"]}]},
    {"q": "playful colourful", "set": "vague", "label": [{"colour": ["pink", "purple", "red", "blue", "green"]}]},
    {"q": "premium luxe", "set": "vague", "label": [{"price_min": 2501}]},
    # held-out: written 2026-12-19 BEFORE the stopword change below and evaluated once after it; the queries above
    # are a DEV set (they drove that change), so only the *_holdout rows are untuned evidence.
    {"q": "kaali aviator", "set": "explicit_holdout", "label": [{"shape": ["aviator"]}, {"colour": ["black"]}]},
    {"q": "brown acetate, 2000 tak", "set": "explicit_holdout", "label": [{"colour": ["brown"]}, {"material": ["acetate"]}, {"price_max": 2000}]},
    {"q": "no metal frames", "set": "explicit_holdout", "label": [{"material_not": ["metal"]}]},
    {"q": "red round specs", "set": "explicit_holdout", "label": [{"shape": ["round"]}, {"colour": ["red"]}]},
    {"q": "purple cat eye glasses", "set": "explicit_holdout", "label": [{"shape": ["cat_eye"]}, {"colour": ["purple"]}]},
    {"q": "nerdy professor look", "set": "vague_holdout", "label": [{"shape": ["round"]}]},
    {"q": "classic timeless pair", "set": "vague_holdout", "label": [{"colour": ["black"]}]},
    {"q": "sporty outdoorsy", "set": "vague_holdout", "label": [{"shape": ["aviator"], "material": ["tr90"]}]},
    {"q": "elegant evening wear", "set": "vague_holdout", "label": [{"shape": ["cat_eye"], "colour": ["gold"]}]},
    {"q": "understated subtle", "set": "vague_holdout", "label": [{"shape": ["oval"], "colour": ["grey", "clear"]}]},
]


def satisfies(row: dict[str, Any], label: list[dict[str, Any]]) -> bool:
    for clause in label:
        ok = False
        for k, v in clause.items():
            if k == "price_max":
                ok |= row.get("price_inr") is not None and row["price_inr"] <= v
            elif k == "price_min":
                ok |= row.get("price_inr") is not None and row["price_inr"] >= v
            elif k.endswith("_not"):
                ok |= str(row.get(k[:-4], "")).lower() not in v
            else:
                ok |= str(row.get(k, "")).lower() in v
        if not ok:
            return False
    return True


def _eligible(app, band, r):
    return [x for x in app.ds.catalog.to_dict("records") if not passes(app.snap.get(str(x["frame_id"])), band, r)]


def _popular(app, rows, k):
    return sorted(rows, key=lambda x: (-app.counts.get(str(x["frame_id"]), 0), str(x["frame_id"])))[:k]


def run_search_eval(dataset, cfg, backend: str = "auto", actor: str = "SYN00001") -> dict[str, Any]:
    from framewise.app import Framewise
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        app = Framewise(dataset, cfg, str(Path(tmp) / "search_eval.sqlite3"))
        try:
            sid = app.create_session(actor, actor).data["session_id"]
            s = app._state(actor, sid)
            band, k, saved = s["band"], cfg.scoring.top_k, app._restrictions(s)
            rows_all = app.ds.catalog.to_dict("records")
            docs = tuple(sorted({frame_doc(x) for x in rows_all}))
            t0 = time.perf_counter()
            be, note = _backend(backend, docs)
            load_ms = round((time.perf_counter() - t0) * 1000, 1)
            by_id = {str(x["frame_id"]): x for x in rows_all}
            per = []
            for item in QUERIES:
                q, label = item["q"], item["label"]
                it = app.interpret_text(actor, sid, q)
                ok = it.status.value == "OK" and it.data.get("decision") == "ACCEPT"
                merged, _ = merge_filters(saved, it.data.get("proposed_ops", []) if ok else [])
                exact = _popular(app, _eligible(app, band, merged or saved), k)
                sims = dict(zip(docs, be.scores(q)))
                base = _eligible(app, band, saved)
                sem = sorted(base, key=lambda x: (-float(sims[frame_doc(x)]), -app.counts.get(str(x["frame_id"]), 0),
                                                  str(x["frame_id"])))[:k]
                t1 = time.perf_counter()
                h = app.ai_search(actor, sid, q, backend=backend)
                h_ms = round((time.perf_counter() - t1) * 1000, 1)
                hyb = [by_id[f] for f in h.data.get("frame_ids", [])]
                attain = sum(satisfies(x, label) for x in base)
                res = {"q": q, "set": item["set"], "hybrid_status": h.status.value, "hybrid_mode": h.data.get("mode"),
                       "hybrid_ms": h_ms, "attainable": attain, "p10_ceiling": round(min(k, attain) / k, 3)}
                for name, out in (("exact_filter", exact), ("semantic_only", sem), ("hybrid", hyb)):
                    good = sum(satisfies(x, label) for x in out)
                    # fixed denominator k (underfill is not rewarded); purity = share of what was returned
                    res[name] = {"n": len(out), "p10": round(good / k, 3) if out else None,
                                 "purity": round(good / len(out), 3) if out else None, "violations": len(out) - good}
                per.append(res)
        finally:
            app.close()
    summary = {}
    for sub in ("explicit", "vague", "explicit_holdout", "vague_holdout"):
        rows = [r for r in per if r["set"] == sub]
        summary[sub] = {"n_queries": len(rows),
                        "p10_ceiling_mean": round(sum(r["p10_ceiling"] for r in rows) / len(rows), 3) if rows else None}
        for name in ("exact_filter", "semantic_only", "hybrid"):
            ans = [r[name]["p10"] for r in rows if r[name]["p10"] is not None]
            summary[sub][name] = {
                "answered": len(ans),
                "p10_answered_mean": round(sum(ans) / len(ans), 3) if ans else None,
                "p10_all_mean": round(sum(ans) / len(rows), 3) if rows else None,
                "frames_violating_label": sum(r[name]["violations"] for r in rows)}
    lat = sorted(r["hybrid_ms"] for r in per)
    return {"backend": be.name, "backend_note": note, "backend_load_ms": load_ms,
            "provider": "enabled" if cfg.provider.enabled else "disabled (deterministic interpreter)",
            "dataset_mode": cfg.dataset_mode, "actor_band": band, "top_k": k,
            "hybrid_latency_ms": {"p50": lat[len(lat) // 2], "max": lat[-1], "n": len(lat),
                                  "note": "warm, local CPU, after backend load; excludes backend_load_ms"},
            "summary": summary, "per_query": per,
            "caveats": ["synthetic catalogue; author-written labels; n is small",
                        "vague-set labels overlap the hand-written glossary (circular risk)",
                        "unanswered (ASK) counts 0 in p10_all_mean"]}


def to_markdown(r: dict[str, Any]) -> str:
    L = [f"# AI search eval — backend `{r['backend']}` {r['backend_note']}", "",
         f"Provider: {r['provider']}. Dataset mode: {r['dataset_mode']}. Band: {r['actor_band']}. "
         f"Backend load {r['backend_load_ms']} ms; hybrid warm p50 {r['hybrid_latency_ms']['p50']} ms, "
         f"max {r['hybrid_latency_ms']['max']} ms (n={r['hybrid_latency_ms']['n']}).", "",
         "| subset | system | answered | P@10 (answered) | P@10 (all) | frames violating label |", "|---|---|---|---|---|---|"]
    for sub, s in r["summary"].items():
        L.append(f"| {sub} (n={s['n_queries']}) | *ceiling* | - | - | {s['p10_ceiling_mean']} | - |")
        for name in ("exact_filter", "semantic_only", "hybrid"):
            m = s[name]
            L.append(f"| {sub} (n={s['n_queries']}) | {name} | {m['answered']} | {m['p10_answered_mean']} | "
                     f"{m['p10_all_mean']} | {m['frames_violating_label']} |")
    L += ["", "Caveats: " + "; ".join(r["caveats"]), "", "| query | set | hybrid | ceiling | exact P@10 | semantic P@10 | hybrid P@10 |",
          "|---|---|---|---|---|---|---|"]
    for p in r["per_query"]:
        L.append(f"| {p['q']} | {p['set']} | {p['hybrid_status']}/{p['hybrid_mode']} | {p['p10_ceiling']} | {p['exact_filter']['p10']} | "
                 f"{p['semantic_only']['p10']} | {p['hybrid']['p10']} |")
    return "\n".join(L) + "\n"


def save(r: dict[str, Any], out: str) -> list[str]:
    o = Path(out)
    o.mkdir(parents=True, exist_ok=True)
    j, m = o / f"search_eval_{r['backend']}.json", o / f"search_eval_{r['backend']}.md"
    j.write_text(json.dumps(r, indent=2, default=str), encoding="utf-8")
    m.write_text(to_markdown(r), encoding="utf-8")
    return [str(j), str(m)]
