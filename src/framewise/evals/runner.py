"""Eval runner: rank metrics on an explicit split + labelled regression cases through live paths.

Writes JSON + Markdown reports. Anything not executed is reported NOT RUN / NOT_IMPLEMENTED,
never as a pass. Unknown official limits are UNVERIFIED.
"""
from __future__ import annotations

import json
import platform
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

from framewise.config import Config
from framewise.evals.caps import check_caps, summary_line
from framewise.evals.cases import CASES, CaseFail


class EvalEnv:
    """Loads the dataset once; every case gets a fresh SQLite DB (independent cases)."""

    def __init__(self, data_dir: str, cfg: Config, workdir: Path):
        self.data_dir = data_dir
        self.cfg = cfg
        self.workdir = workdir
        self._dataset = None
        self._n = 0
        self._apps: list = []
        self.usage = {"llm_calls": 0, "simulated_calls": 0, "tokens_in": 0, "tokens_out": 0,
                      "priced_cost": 0.0, "unpriced_calls": 0}

    def close(self):
        for a in self._apps:
            try:  # tally REAL provider usage from persisted traces before the temp DB goes away
                for r in a.repo.all("SELECT provider, tokens_in, tokens_out, provider_cost FROM trace_step "
                                    "WHERE provider IS NOT NULL"):
                    key = "simulated_calls" if "SIMULATED" in (r["provider"] or "") else "llm_calls"
                    self.usage[key] += 1
                    if key == "llm_calls":
                        self.usage["tokens_in"] += r["tokens_in"] or 0
                        self.usage["tokens_out"] += r["tokens_out"] or 0
                        if r["provider_cost"] is None:
                            self.usage["unpriced_calls"] += 1
                        else:
                            self.usage["priced_cost"] += r["provider_cost"]
            except Exception:
                self.usage["tally_error"] = True
            a.close()
        self._apps = []

    @property
    def dataset(self):
        if self._dataset is None:
            from framewise.data.adapter import load_dataset
            self._dataset = load_dataset(self.data_dir, self.cfg)
        return self._dataset

    def fresh_app(self):
        from framewise.app import Framewise
        self._n += 1
        app = Framewise(self.dataset, self.cfg, str(self.workdir / f"case_{self._n}.sqlite3"))
        self._apps.append(app)
        return app


def _pct(xs: list[float], q: float) -> Optional[float]:
    return round(float(np.percentile(xs, q)), 3) if xs else None


def run_cases(env: EvalEnv) -> dict[str, Any]:
    from framewise.flags import enabled
    results = []
    for c in CASES:
        t0 = time.perf_counter()
        status, detail = "PASS", ""
        off = [f for f in c.requires if not enabled(f)]
        try:
            if off:  # QA F1: a disabled feature is neither a pass nor a failure
                status, detail = "NOT_APPLICABLE", "feature disabled: " + ", ".join(off)
            else:
                c.fn(env)
        except CaseFail as e:
            status, detail = "FAIL", str(e)
        except (ImportError, NotImplementedError, AttributeError) as e:
            status, detail = "FAIL", f"NOT_IMPLEMENTED: {type(e).__name__}: {e}"
        except Exception as e:  # crash is a failure, never hidden
            status, detail = "FAIL", f"CRASH: {type(e).__name__}: {e} | {traceback.format_exc(limit=2).splitlines()[-1]}"
        results.append({"case_id": c.case_id, "title": c.title, "severity": c.severity, "status": status,
                        "detail": detail[:500], "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)})
    sev = {s: sum(1 for r in results if r["status"] == "FAIL" and r["severity"] == s) for s in ("blocker", "major", "minor")}
    na = sum(r["status"] == "NOT_APPLICABLE" for r in results)
    return {"total": len(results), "passed": sum(r["status"] == "PASS" for r in results),
            "not_applicable": na, "applicable": len(results) - na,
            "failed_by_severity": sev, "cases": results}


JOURNEY_DIR = "tests/journeys"
APPROVED_REG_DIR = "tests/regressions/approved"


def run_journeys(env: EvalEnv, folders=(JOURNEY_DIR, APPROVED_REG_DIR)) -> dict[str, Any]:
    from framewise.evals.journeys import journey_requires, load_scripts, run_script
    from framewise.flags import enabled
    results, lat = [], []
    for folder in folders:
        if not Path(folder).is_dir():
            continue
        for sc in load_scripts(folder):
            off = [f for f in journey_requires(sc) if not enabled(f)]
            if off:  # QA F1: reported, never counted as pass or fail
                results.append({"id": sc.get("id"), "title": sc.get("title", ""), "severity": sc.get("severity", "major"),
                                "passed": None, "not_applicable": "feature disabled: " + ", ".join(off),
                                "elapsed_ms": 0.0, "source": folder})
                continue
            res = run_script(env.fresh_app(), sc)
            res.update(title=sc.get("title", ""), severity=sc.get("severity", "major"), source=folder)
            if res["passed"]:
                lat.append(res["elapsed_ms"])
            results.append(res)
    sev = {k: sum(1 for r in results if r["passed"] is False and r["severity"] == k) for k in ("blocker", "major", "minor")}
    na = sum(r["passed"] is None for r in results)
    return {"total": len(results), "passed": sum(r["passed"] is True for r in results),
            "not_applicable": na, "applicable": len(results) - na, "failed_by_severity": sev,
            "e2e_journey_ms": {"p50": _pct(lat, 50), "p95": _pct(lat, 95), "n": len(lat),
                               "note": "full scripted journey wall time incl. SQLite writes, local CPU"},
            "journeys": [{k: r[k] for k in ("id", "title", "severity", "passed", "elapsed_ms", "source")} |
                         ({"failed_step": r["failed_step"], "failures": r["steps"][r["failed_step"]]["failures"]}
                          if r["passed"] is False else {}) |
                         ({"not_applicable": r["not_applicable"]} if r["passed"] is None else {}) for r in results]}


def rank_eval(env: EvalEnv, split: str) -> dict[str, Any]:
    try:
        from framewise.rank.popularity import ConditionalPopularity, GlobalPopularity
        from framewise.verify.rank import CatalogSnapshot, verify_top10
    except ImportError as e:
        return {"status": "NOT RUN", "reason": f"ranker not implemented: {e}"}
    ds, cfg = env.dataset, env.cfg
    hist = ds.history_before(split)
    queries = ds.split_purchases(split)
    t_fit = time.perf_counter()
    models = {
        "global_popularity": GlobalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers),
        "conditional_popularity": ConditionalPopularity(ds.catalog, cfg).fit(hist, ds.shoppers),
    }
    if getattr(ds, "interactions", None) is not None:  # browsing strictly before the split start (past-only)
        from framewise.rank.intent import IntentPopularity
        models["intent_popularity"] = IntentPopularity(ds.catalog, cfg).fit(hist, ds.shoppers, ds.interactions,
                                                                            ds.split_start(split))
    fit_ms = round((time.perf_counter() - t_fit) * 1000, 2)
    snap = CatalogSnapshot.from_dataframe(ds.catalog)
    hist_shoppers = set(hist["shopper_id"])
    if len(hist) and len(queries):
        assert hist["purchased_at"].max() < queries["purchased_at"].min(), "LEAKAGE: history not strictly before split"
    cat_band = dict(zip(ds.catalog["frame_id"], ds.catalog["size_band"]))
    unbanded = cfg.size_policy.shopper_band_source == "declared_live"
    out: dict[str, Any] = {"status": "RUN", "split": split,
                           "band_filter": ("NOT APPLIED: source has no shopper band (declared live only); "
                                           "offline scores all known SKUs") if unbanded else f"exact {cfg.size_policy.version}", "protocol": ("UNCONSTRAINED model comparison (differs from live serving, which filters by the shopper's "
                                        "declared band). Band is never inferred from the purchased SKU. Constrained/official "
                                        "accuracy on this source: UNVERIFIED") if unbanded else
                           "CONSTRAINED = serving-equivalent (same hard band filter as live)", "n_queries": int(len(queries)),
                           "n_history": int(len(hist)), "fit_ms": fit_ms, "models": {}}
    for name, model in models.items():
        hits, cold, warm, att_hits, att_n, abstain, viol, lat = [], [], [], 0, 0, 0, 0, []
        for row in queries.itertuples(index=False):
            band = ds.shopper_band(row.shopper_id)
            rxg = ds.shopper_rx_group(row.shopper_id)
            t0 = time.perf_counter()
            res = (model.rank_for(row.shopper_id, band, None, allow_unbanded=unbanded) if name == "intent_popularity"
                   else model.rank(band, rxg, restrictions=None, allow_unbanded=unbanded))
            lat.append((time.perf_counter() - t0) * 1000)
            ids = res.frame_ids
            if band is None and not unbanded:
                abstain += 1
            else:
                chk = verify_top10(ids, band, None, snap, top_k=cfg.scoring.top_k, allow_unbanded=unbanded)
                viol += 0 if chk.passed else 1
            h = int(row.frame_id in ids)
            hits.append(h)
            (warm if row.shopper_id in hist_shoppers else cold).append(h)
            if (unbanded and row.frame_id in cat_band) or (band is not None and cat_band.get(row.frame_id) == band):
                att_n += 1
                att_hits += h
        n = len(hits)
        out["models"][name] = {
            "hit_at_10_all_requests": round(sum(hits) / n, 4) if n else None,
            "hits": int(sum(hits)), "n": n,
            "attainable_in_band_targets": att_n,
            "attainable_coverage": round(att_n / n, 4) if n else None,
            "hit_at_10_attainable_only": round(att_hits / att_n, 4) if att_n else None,
            "cold": {"n": len(cold), "hit_at_10": round(sum(cold) / len(cold), 4) if cold else None},
            "warm": {"n": len(warm), "hit_at_10": round(sum(warm) / len(warm), 4) if warm else None},
            "abstained_unknown_band": abstain,
            "verifier_violations": viol,
            "latency_ms": {"p50": _pct(lat, 50), "p95": _pct(lat, 95), "p99": _pct(lat, 99), "n": len(lat)},
        }
    return out


def _cost_basis(u: dict[str, Any], cfg: Config) -> dict[str, Any]:
    """Never report a provider cost of 0 when real calls happened; unpriced calls make the total UNMEASURED."""
    real = u.get("llm_calls", 0)
    if real == 0:
        prov = 0.0
    elif u.get("unpriced_calls", 0):
        prov = f"UNMEASURED: {u['unpriced_calls']}/{real} real calls unpriced (rates not configured)"
    else:
        prov = round(u.get("priced_cost", 0.0), 6)
    return {"provider_enabled": bool(cfg.provider.enabled), "llm_calls": real,
            "simulated_calls": u.get("simulated_calls", 0), "tokens_in": u.get("tokens_in", 0),
            "tokens_out": u.get("tokens_out", 0), "provider_cost": prov,
            "compute_cost": "UNMEASURED (local CPU; no billing source)",
            "note": "tallied from persisted trace steps of every eval app (cases + journeys); rank eval makes no calls"}


CASES_DATA_DIR = "data/synthetic"
CASES_CONFIG = "config/fixture.yaml"


def run_eval(data_dir: str, cfg: Config, split: str, out_dir: str, label: str = "",
             cases_data_dir: str = CASES_DATA_DIR, cases_config: str = CASES_CONFIG) -> dict[str, Any]:
    t0 = time.perf_counter()
    started = datetime.now(timezone.utc)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fw_eval_", ignore_cleanup_errors=True) as tmp:
        env = EvalEnv(data_dir, cfg, Path(tmp))
        manifest: dict[str, Any]
        try:
            manifest = env.dataset.manifest
        except Exception as e:
            manifest = {"status": "LOAD_FAILED", "error": f"{type(e).__name__}: {e}"}
        if manifest.get("status") == "LOAD_FAILED":
            rank = {"status": "NOT RUN", "reason": manifest["error"]}
        else:
            try:
                rank = rank_eval(env, split)
            except Exception as e:
                rank = {"status": "CRASH", "reason": f"{type(e).__name__}: {e}"}
        from framewise.config import load_config
        cases_env = EvalEnv(cases_data_dir, load_config(cases_config), Path(tmp))
        try:
            if not (Path(cases_data_dir) / "catalog.csv").exists():
                why = (f"NOT RUN: labelled regression fixture not found at {cases_data_dir} "
                       "(extract framewise_synthetic_dataset.zip there; see README)")
                zero = {"blocker": 0, "major": 0, "minor": 0}
                cases = {"status": "NOT RUN", "reason": why, "total": 0, "passed": 0, "failed_by_severity": zero, "cases": []}
                journeys = {"status": "NOT RUN", "reason": why, "total": 0, "passed": 0, "failed_by_severity": zero,
                            "e2e_journey_ms": {"p50": None, "p95": None, "n": 0, "note": why}, "journeys": []}
            else:
                cases = run_cases(cases_env)
                journeys = run_journeys(cases_env)
        finally:
            cases_env.close()
            env.close()
        usage = {k: env.usage.get(k, 0) + cases_env.usage.get(k, 0) for k in cases_env.usage}
        cases["fixture"] = {"data_dir": cases_data_dir, "config": cases_config}
    lim = cfg.official_limits
    report = {
        "run_id": started.strftime("%Y%m%dT%H%M%SZ"),
        "label": label,
        "started_utc": started.isoformat(),
        "wall_ms": round((time.perf_counter() - t0) * 1000, 1),
        "command": f"python -m framewise eval --data-dir {data_dir} --config <{cfg.config_version}> --split {split}",
        "dataset_mode": cfg.dataset_mode,
        "dataset_manifest": manifest,
        "config_version": cfg.config_version, "config_hash": cfg.config_hash,
        "seed": cfg.scoring.seed,
        "policy": {"size_policy": cfg.size_policy.version, "size_policy_status": cfg.size_policy.status,
                   "guard": cfg.action.policy_version, "optical_approved": cfg.optical.approved},
        "official_limits": {"status": lim.status,
                            "latency_p95_ms": "UNVERIFIED" if lim.latency_p95_ms is None else lim.latency_p95_ms,
                            "cost_per_1k_sessions": "UNVERIFIED" if lim.cost_per_1k_sessions is None else lim.cost_per_1k_sessions,
                            "baselines": "UNVERIFIED (official definitions not supplied)"
                            if lim.baseline_definitions is None else lim.baseline_definitions},
        # this eval does not measure end-to-end latency or cost per 1k sessions: see `framewise bench`
        "cap_checks": check_caps(lim, {"latency_p95_ms": None, "cost_per_1k_sessions": None}),
        "cost_basis": _cost_basis(usage, cases_env.cfg),
        "hardware": {"platform": platform.platform(), "python": platform.python_version(), "processor": platform.processor()},
        "rank": rank,
        "regression": cases,
        "journeys": journeys,
        "blockers": cases["failed_by_severity"]["blocker"] + journeys["failed_by_severity"]["blocker"],
    }
    stem = f"eval_{split}_{report['run_id']}" + (f"_{label}" if label else "")
    (out / f"{stem}.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    md = to_markdown(report)
    (out / f"{stem}.md").write_text(md, encoding="utf-8")
    (out / "latest.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (out / "latest.md").write_text(md, encoding="utf-8")
    report["report_paths"] = [str(out / f"{stem}.json"), str(out / f"{stem}.md")]
    return report


def to_markdown(r: dict[str, Any]) -> str:
    L = [f"# Framewise eval — {r['run_id']} {r['label']}", "",
         f"- Command: `{r['command']}`", f"- Dataset mode: **{r['dataset_mode']}** (NOT official)",
         f"- Dataset hash: `{r['dataset_manifest'].get('dataset_sha256', r['dataset_manifest'].get('error'))}`",
         f"- Config: {r['config_version']} ({r['config_hash']}), seed {r['seed']}",
         f"- Official limits: {r['official_limits']}",
         f"- {summary_line(r['cap_checks'])}" if r.get("cap_checks") else "- official caps: NOT CHECKED",
         f"- Cost basis: {r['cost_basis']}", f"- Wall: {r['wall_ms']} ms", ""]
    rk = r["rank"]
    L.append("## Rank metrics")
    if rk.get("status") != "RUN":
        L.append(f"**{rk.get('status')}** — {rk.get('reason')}")
    else:
        L.append(f"Band filter: {rk.get('band_filter')}")
        L.append(f"Protocol: {rk.get('protocol')}")
        L.append(f"Split `{rk['split']}`: {rk['n_queries']} queries, history {rk['n_history']} purchases (strictly earlier). Fit {rk['fit_ms']} ms.")
        L.append("")
        L.append("| model | Hit@10 all | attainable cov | Hit@10 attainable | cold (n) | warm (n) | violations | p50 ms | p95 ms |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for name, m in rk["models"].items():
            L.append(f"| {name} | {m['hit_at_10_all_requests']} | {m['attainable_coverage']} | {m['hit_at_10_attainable_only']} | "
                     f"{m['cold']['hit_at_10']} ({m['cold']['n']}) | {m['warm']['hit_at_10']} ({m['warm']['n']}) | "
                     f"{m['verifier_violations']} | {m['latency_ms']['p50']} | {m['latency_ms']['p95']} |")
    rg = r["regression"]
    if rg.get("status") == "NOT RUN":
        L += ["", f"## Regression cases and journeys: **{rg['reason']}**"]
    L += ["", f"## Regression cases: {rg['passed']}/{rg['total']} pass — failures by severity {rg['failed_by_severity']}"
          + (f" — {rg['not_applicable']} NOT_APPLICABLE (feature disabled; neither pass nor fail)" if rg.get("not_applicable") else ""), "",
          "| id | severity | status | title | detail |", "|---|---|---|---|---|"]
    for c in rg["cases"]:
        L.append(f"| {c['case_id']} | {c['severity']} | {c['status']} | {c['title']} | {c['detail'].replace('|', '/')[:160]} |")
    jr = r.get("journeys") or {}
    if jr:
        L += ["", f"## Journeys + approved regressions: {jr['passed']}/{jr['total']} pass — failures {jr['failed_by_severity']} — "
              + (f"{jr['not_applicable']} NOT_APPLICABLE (feature disabled) — " if jr.get("not_applicable") else "")
              + f"E2E journey ms p50 {jr['e2e_journey_ms']['p50']} / p95 {jr['e2e_journey_ms']['p95']}", "",
              "| id | severity | passed | ms | title / failure |", "|---|---|---|---|---|"]
        for j in jr["journeys"]:
            shown = "N/A" if j["passed"] is None else j["passed"]
            note = j.get("not_applicable") or str(j.get("failures", ""))[:140].replace("|", "/")
            L.append(f"| {j['id']} | {j['severity']} | {shown} | {j['elapsed_ms']} | {j['title']} {note} |")
    return "\n".join(L) + "\n"
