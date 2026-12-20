"""Read-only engineering dashboard. Reads saved evaluation artifacts only: it never runs models, never touches
the held-out test, never writes. Missing evidence is shown as NOT RUN / NOT MEASURED, never filled in.

Run: python -m framewise dashboard      (separate from the customer UI: python -m framewise ui)
"""
from __future__ import annotations

import glob
import json
from pathlib import Path

import pandas as pd
import streamlit as st

EV = Path("artifacts/eval")
NM = "NOT MEASURED"


def latest(pattern: str):
    files = sorted(glob.glob(str(EV / pattern)))
    if not files:
        return None, None
    try:
        return json.loads(Path(files[-1]).read_text(encoding="utf-8")), files[-1]
    except Exception:
        return None, files[-1]


def src(path):
    st.caption(f"source: `{path}`" if path else "source: NOT RUN (artifact missing)")


st.set_page_config(page_title="Framewise engineering", layout="wide")
st.title("Framewise: engineering evidence (read-only)")
st.caption("All numbers come from saved artifacts on SYNTHETIC data. Not official scores, not customer behaviour.")
tabs = st.tabs(["Recommendation intelligence", "Regret Swap analytics", "Safety & evaluation",
                "Performance & cost", "A/B experiment lab", "Failures & redacted export"])

# ---------------------------------------------------------------- recommendation intelligence
with tabs[0]:
    st.subheader("Champion: eligible global popularity (official path, frozen)")
    for mode, label in (("odin", "ODIN: UNCONSTRAINED comparison (live serving adds a declared size band)"),
                        ("synthetic", "Fixture: CONSTRAINED (same hard band filter as live)")):
        st.markdown(f"**{label}** — validation split")
        tour, tp = latest(f"tournament_{mode}_v2_uniform_fixed150_*.json")
        pers, pp = latest(f"personalized_vs_global_{mode}_validation.json")
        rows = []
        pm = (pers or {}).get("models", {})
        for name, method, status in (
                ("global_popularity", "smoothed past-only frequency", "CHAMPION"),
                ("conditional_popularity", "global -> size -> size+Rx groups", "REJECTED (lower on validation)"),
                ("lightgbm", "LambdaMART, past-only rolling features", "REJECTED (gate failed, CI < 0)"),
                ("personalized_v0", "0.50 pop + 0.30 explicit + 0.20 history (redistributed)", "NOT PROMOTED (no gain)"),
                ("implicit_als", "matrix factorisation", "DEFERRED (sparse, 21.8% warm)")):
            t = (tour or {}).get("models", {}).get(name, {})
            p = pm.get(name, {})
            rows.append({"model": name, "status": status, "method": method,
                         "Hit@5": p.get("hit_at_5", NM), "Hit@10": p.get("hit_at_10", t.get("hit_at_10", NM)),
                         "MRR@10": p.get("mrr_at_10", NM), "NDCG@10": p.get("ndcg_at_10", NM),
                         "cold Hit@10": (p.get("cold") or {}).get("hit_at_10", t.get("cold", NM)),
                         "warm Hit@10": (p.get("warm") or {}).get("hit_at_10", t.get("warm", NM)),
                         "p95 ms": (p.get("latency_ms") or t.get("latency_ms") or {}).get("p95", NM),
                         "violations": p.get("verifier_violations", t.get("violations", NM))})
        st.dataframe(pd.DataFrame(rows).astype(str), hide_index=True, width="stretch")
        if tour:
            b = tour["bootstrap_vs_champion"]
            st.write(f"LightGBM vs champion: Δ {b['delta']:+.4f}, CI95 [{b['ci95'][0]:+.4f}, {b['ci95'][1]:+.4f}], "
                     f"{b['clusters']} shopper clusters; train {tour.get('lightgbm_meta', {}).get('train_ms', NM)} ms")
        if pers:
            b = pers["paired_bootstrap_hit10"]
            st.write(f"Personalized vs champion: Δ {b['delta']:+.4f}, CI95 [{b['ci95'][0]:+.4f}, {b['ci95'][1]:+.4f}]. "
                     f"{pers['gate']['decision']}")
        src(tp); src(pp)
        if pers:
            from framewise.flags import combined_scores, enabled as _flag
            st.markdown("**Experimental weighted model selection** (cached validation metrics; no retraining or re-evaluation; "
                        "the official champion is NOT replaced)")
            if _flag("ENABLE_WEIGHTED_EVALUATION"):
                c1, c2 = st.columns(2)
                w_hit = c1.slider("Hit@10 weight (%)", 0, 100, 60, 5, key=f"wh_{mode}")
                w_ndcg = c2.slider("NDCG@10 weight (%)", 0, 100 - w_hit, min(25, 100 - w_hit), 5, key=f"wn_{mode}")
                st.caption(f"MRR@10 weight = {100 - w_hit - w_ndcg}% (the three always sum to 100%)")
                weights = {"hit_at_10": w_hit, "ndcg_at_10": w_ndcg, "mrr_at_10": 100 - w_hit - w_ndcg}
            else:
                weights = {"hit_at_10": 100}
            rows_w, used, wmode, fb = combined_scores(pers["models"], weights)
            st.dataframe(pd.DataFrame(rows_w).astype(str), hide_index=True, width="stretch")
            st.caption(f"Mode: {wmode} · weights used: " + ", ".join(f"{k} {v:.0%}" for k, v in used.items())
                       + ". Official champion stays global_popularity.")
    st.markdown("**Final held-out test (run once, 14:50 IST, read from artifacts, never re-run)**")
    for mode in ("odin", "fixture"):
        f, fp = latest(f"eval_test_*FINAL-HELDOUT-{mode}.json")
        if f:
            g = f["rank"]["models"]["global_popularity"]
            st.write(f"{mode}: Hit@10 {g['hit_at_10_all_requests']} (attainable {g['hit_at_10_attainable_only']}), "
                     f"cold {g['cold']['hit_at_10']}, warm {g['warm']['hit_at_10']}, violations {g['verifier_violations']}")
        src(fp)

# ---------------------------------------------------------------- regret swap
with tabs[1]:
    st.info("Optical comparison is EDUCATIONAL ONLY (not optician-approved; not lens thickness; no return-reduction claim).")
    for mode in ("odin", "fixture"):
        lc, lp = latest(f"lock_coverage_{mode}.json")
        st.markdown(f"**{mode}: verified alternatives by number of locked attributes**")
        if lc:
            for pop, table in lc["results"].items():
                df = pd.DataFrame([{"locks": k, "n": v["n"], "optical": v["optical"], "price": v["price"], "width": v["width"],
                                    "any verified": v["any_verified"], "none": v["none"], "checker rejected": v["checker_rejected"],
                                    "first empty filter": json.dumps(v["empty_at"])} for k, v in table.items()])
                st.caption(pop)
                st.dataframe(df, hide_index=True, width="stretch")
        src(lp)
    st.caption("Note: 0–2 locks are identical because the 0.75 style-similarity floor already forces ~3 of 4 attributes.")

# ---------------------------------------------------------------- safety
with tabs[2]:
    for mode, pat in (("ODIN", "eval_validation_*review-hardening-local.json"), ("fixture", "eval_validation_*agentA-handoff-fixes.json")):
        e, ep = latest(pat)
        st.markdown(f"**{mode} development eval**")
        if e:
            rg, jr = e["regression"], e["journeys"]
            c = st.columns(4)
            c[0].metric("regression cases", f"{rg['passed']}/{rg['total']}" + (f" ({rg['not_applicable']} N/A)" if rg.get("not_applicable") else ""))
            c[1].metric("journeys", f"{jr['passed']}/{jr['total']}" + (f" ({jr['not_applicable']} N/A)" if jr.get("not_applicable") else ""))
            c[2].metric("blockers", e["blockers"])
            c[3].metric("journey p95 ms", jr["e2e_journey_ms"]["p95"])
            st.dataframe(pd.DataFrame(jr["journeys"]).astype(str), hide_index=True, width="stretch")
        src(ep)
    st.markdown("**Failure → regression lifecycle**")
    reg = [{"state": Path(p).parent.name, "case": Path(p).stem} for p in glob.glob("tests/regressions/*/*.json")]
    st.dataframe(pd.DataFrame(reg) if reg else pd.DataFrame([{"state": "none"}]), hide_index=True)
    st.caption("Unit/mutation/leakage/adversarial tests: run `python -m pytest -q` (a pass count is not shown here: it is only valid for the run that produced it). "
               "Traces are not displayed here (they may hold session identifiers); see the customer UI per session.")

# ---------------------------------------------------------------- performance & cost
with tabs[3]:
    st.markdown("**End-to-end journey benchmark (warm, local, no network, n=120)**")
    rows = []
    for mode in ("odin", "synthetic"):
        b, bp = latest(f"bench_{mode}_*.json")
        if b:
            rows.append({"dataset": mode, **b["e2e_ms"], "failed runs": b["failed_runs"], "provider tokens": b["provider_tokens_total"]})
    st.dataframe(pd.DataFrame(rows) if rows else pd.DataFrame([{"bench": "NOT RUN"}]), hide_index=True)
    st.caption("No before/after optimisation comparison: no optimisation was made (no comparable 'before' run exists).")
    ll = Path("artifacts/agent_b/live_latency.json")
    if ll.exists():
        s = json.loads(ll.read_text(encoding="utf-8"))["summary"]
        st.markdown("**Live Bedrock (network) latency**")
        ms = s.get("bedrock_step_ms") or {}
        st.dataframe(pd.DataFrame([{"live AI calls": s.get("bedrock_calls"), "tokens in": s.get("tokens_in_total"),
                                    "tokens out": s.get("tokens_out_total"),
                                    **({f"AI step {k} (ms)": v for k, v in ms.items()} if isinstance(ms, dict) else {})}]),
                     hide_index=True)
        if s.get("outcomes"):
            st.caption("Outcomes: " + ", ".join(f"{k} × {v}" for k, v in s["outcomes"].items())
                       if isinstance(s["outcomes"], dict) else f"Outcomes: {s['outcomes']}")
        src(str(ll))
    econ, cp = latest("economics.json")
    st.markdown("**Unit economics (MEASURED tokens × ESTIMATED rate)**")
    if econ:
        st.dataframe(pd.DataFrame([{"item": k.replace("_", " "), "value": str(econ[k])} for k in
                                   ("model", "rate_usd_per_1m", "rate_source", "cost_per_ai_assisted_request_usd",
                                    "cost_per_1k_sessions_usd", "monthly_projection_usd", "compute_storage_cost") if k in econ]),
                     hide_index=True, width="stretch")
        for n in econ["notes"]:
            st.caption(n)
    src(cp)

# ---------------------------------------------------------------- A/B
with tabs[4]:
    st.warning("A/B experiment: DEFERRED (not implemented). There is no genuine customer traffic, and synthetic "
               "engagement would not be evidence of preference, conversion or uplift.")
    st.markdown("""**Pre-registered design for a future, authorised experiment**
- Control A: global popularity (champion). Treatment B: personalized_v0. 50:50, stable hash(shopper_id, experiment_id).
- Identical guard, catalogue, pricing, UI; experiment off by default; rollback = disable flag (history kept).
- Primary metric (user level): completed journey rate = assigned shoppers reaching a confirmed *sandbox* try-on request
  within 7 days / assigned shoppers. A pending request is not a sale or store visit.
- Secondary: CTR, shortlist rate, alternative acceptance, time to first selection, cost per completed journey, p50/p95, safety violations.
- Analysis: two-proportion difference with 95% CI, relative uplift (undefined if control = 0), SRM chi-square check;
  fixed sample size from a power calculation before launch; no peeking-based stopping; no auto-promotion.
- Offline evidence so far (not an A/B result): personalized_v0 shows no Hit@10 gain on validation (Recommendation tab).""")


# ---------------------------------------------------------------- failures + redacted export (read-only)
with tabs[5]:
    from framewise.evals.perturb import redact_export
    st.markdown("Failed eval cases, journeys and perturbation tasks from the latest saved artifacts. The export is "
                "**redacted** (shopper IDs → pseudonyms, internal row IDs → kind only, contact details removed, numbers "
                "in prescription-like inputs masked, sensitive trace keys dropped). Failures are for human review; "
                "nothing is auto-fixed from them.")
    ev, evp = latest("latest.json")
    pt_files = sorted(glob.glob("artifacts/perturb/perturb_*Z.json"))
    pt = json.loads(Path(pt_files[-1]).read_text(encoding="utf-8")) if pt_files else None
    rows = []
    if ev:
        rows += [{"source": "eval case", "id": c["case_id"], "severity": c["severity"], "detail": c["detail"]}
                 for c in ev["regression"].get("cases", []) if c["status"] == "FAIL"]
        rows += [{"source": "journey", "id": j["id"], "severity": j["severity"], "detail": str(j.get("failures", ""))}
                 for j in ev.get("journeys", {}).get("journeys", []) if j.get("passed") is False]
    if pt:
        rows += [{"source": "perturbation", "id": r["id"], "severity": r["severity"], "family": r["family"],
                  "input": r["input"], "detail": r.get("detail", "")} for r in pt["results"] if r["status"] == "FAIL"]
    c = st.columns(3)
    c[0].metric("eval cases + journeys", "NOT RUN" if not ev else
                f"{ev['regression']['passed'] + ev.get('journeys', {}).get('passed', 0)}/"
                f"{ev['regression']['total'] + ev.get('journeys', {}).get('total', 0)} pass")
    c[1].metric("perturbation tasks", "NOT RUN" if not pt else f"{pt['passed']}/{pt['total']} pass")
    c[2].metric("failures listed", len(rows))
    if pt:
        st.dataframe(pd.DataFrame([{"family": f, "pass": v["pass"], "n": v["n"]} for f, v in pt["by_family"].items()]),
                     hide_index=True, width="stretch")
    red = [redact_export(r) for r in rows]
    if red:
        st.dataframe(pd.DataFrame(red).astype(str), hide_index=True, width="stretch")
    else:
        st.success("No failures in the latest saved artifacts.")
    st.download_button("Download redacted failures (JSON)", json.dumps(
        {"eval_source": evp, "perturb_source": pt_files[-1] if pt_files else None, "failures": red}, indent=2,
        default=str, ensure_ascii=False), file_name="framewise_failures_redacted.json", mime="application/json")
    src(evp)
    src(pt_files[-1] if pt_files else None)
