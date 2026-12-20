"""Framewise command line: bedrock provider commands + inspect/eval/demo/run/ui."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from framewise.config import load_dotenv, load_raw_config, provider_config
from framewise.planner import BedrockPlanner, classify_error, list_claude_models

DEFAULT_CONFIG = "config/fixture.yaml"


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def _cmd_models(args: argparse.Namespace) -> int:
    cfg = provider_config(load_raw_config(args.config))
    if not cfg.region:
        _print({"status": "NOT_CONFIGURED", "reasons": ["missing AWS_REGION"]})
        return 2
    try:
        rows = list_claude_models(cfg.region)
    except Exception as exc:  # noqa: BLE001
        status, code, message = classify_error(exc)
        _print({"status": status, "error_code": code, "reasons": [message]})
        return 1
    _print({"status": "OK", "region": cfg.region, "models": rows})
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    cfg = provider_config(load_raw_config(args.config))
    call = BedrockPlanner(cfg).preflight()
    _print(call.model_dump())
    return 0 if call.status == "OK" else (2 if call.status in {"DISABLED", "NOT_CONFIGURED"} else 1)


def _cmd_plan(args: argparse.Namespace) -> int:
    cfg = provider_config(load_raw_config(args.config))
    outcome = BedrockPlanner(cfg).plan(args.text)
    _print(outcome.model_dump())
    if outcome.call.status in {"DISABLED", "NOT_CONFIGURED"}:
        return 2
    return 0 if outcome.check is not None else 1


# ---------------- core pipeline commands (Iteration 0) ----------------
DEFAULT_DATA = "data/synthetic"


def _summary(r: dict[str, Any]) -> None:
    rk = r["rank"]
    print(f"run_id={r['run_id']} mode={r['dataset_mode']} hash={r['dataset_manifest'].get('dataset_sha256')}")
    if rk.get("status") == "RUN":
        for n, m in rk["models"].items():
            print(f"  {n:24s} Hit@10={m['hit_at_10_all_requests']} attainable={m['hit_at_10_attainable_only']} "
                  f"cold={m['cold']['hit_at_10']} warm={m['warm']['hit_at_10']} viol={m['verifier_violations']} "
                  f"p95={m['latency_ms']['p95']}ms")
    else:
        print(f"  rank: {rk.get('status')} {rk.get('reason')}")
    rg = r["regression"]
    print(f"  regression {rg['passed']}/{rg['total']} failed_by_severity={rg['failed_by_severity']}"
          + (f" not_applicable={rg['not_applicable']} (feature disabled)" if rg.get("not_applicable") else ""))
    jr = r.get("journeys") or {}
    if jr.get("total"):
        print(f"  journeys {jr['passed']}/{jr['total']} failed_by_severity={jr['failed_by_severity']}"
              + (f" not_applicable={jr['not_applicable']} (feature disabled)" if jr.get("not_applicable") else ""))
    if rg.get("status") == "NOT RUN":
        print(f"  WARNING {rg['reason']}")
    if r.get("cap_checks"):
        from framewise.evals.caps import summary_line
        print(f"  {summary_line(r['cap_checks'])}")
    print(f"  reports: {r.get('report_paths')}")


def _load_ds(args: argparse.Namespace):
    from framewise.config import load_config
    from framewise.data.adapter import DataSchemaError, load_dataset
    cfg = load_config(args.config)
    try:
        return cfg, load_dataset(args.data_dir, cfg)
    except DataSchemaError as exc:
        print(f"DATA SCHEMA ERROR: {exc}", file=sys.stderr)
        return cfg, None


def _cmd_inspect(args: argparse.Namespace) -> int:
    _, ds = _load_ds(args)
    if ds is None:
        return 2
    _print(ds.manifest)
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    from framewise.config import load_config
    from framewise.evals.runner import run_eval
    r = run_eval(args.data_dir, load_config(args.config), args.split, args.out, label=args.label)
    _summary(r)
    if args.fail_on_blocker and r["regression"].get("status") == "NOT RUN":
        return 1  # missing safety evidence is not a pass
    return 1 if (args.fail_on_blocker and r["blockers"]) else 0


def _cmd_demo(args: argparse.Namespace) -> int:
    from framewise.config import load_config
    from framewise.demo import run_demo
    _print(run_demo(args.data_dir, load_config(args.config), args.db))
    return 0


def _cmd_ui(args: argparse.Namespace) -> int:
    import subprocess
    from pathlib import Path
    ui = Path(__file__).with_name("ui.py")
    cmd = [sys.executable, "-m", "streamlit", "run", str(ui)]
    if getattr(args, "headless", False):
        cmd += ["--server.headless", "true"]
    cmd += ["--", "--data-dir", args.data_dir, "--config", args.config]
    return subprocess.call(cmd)


def _cmd_api(args: argparse.Namespace) -> int:
    """JSON API + interactive web shop (web/dist, build with `npm run build` in web/)."""
    from framewise.api import serve
    return serve(args.data_dir, args.config, args.db, args.host, args.port, args.trends_dir)


def _cmd_dashboard(args: argparse.Namespace) -> int:
    """Read-only engineering dashboard over saved artifacts (separate from the customer UI)."""
    import subprocess
    from pathlib import Path
    cmd = [sys.executable, "-m", "streamlit", "run", str(Path(__file__).with_name("dashboard.py"))]
    if getattr(args, "headless", False):
        cmd += ["--server.headless", "true"]
    return subprocess.call(cmd)


def _cmd_run(args: argparse.Namespace) -> int:
    """One-command new-data acceptance: inspect -> eval -> scripted demo -> UI (unless --evaluate-only)."""
    from pathlib import Path
    from framewise.demo import run_demo
    from framewise.evals.runner import run_eval
    cfg, ds = _load_ds(args)
    if ds is None:
        return 2
    print(f"[inspect] mode={cfg.dataset_mode} rows={ds.manifest['rows']} quarantined={ds.manifest['quarantined']}")
    r = run_eval(args.data_dir, cfg, args.split, args.out, label="run")
    _summary(r)
    d = run_demo(args.data_dir, cfg, str(Path(args.out) / "demo.sqlite3"))
    print("[demo] " + " -> ".join(f"{s['step']}:{s['status']}" for s in d["steps"]))
    if r["blockers"]:
        print("RELEASE GATE: BLOCKERS PRESENT", file=sys.stderr)
        return 1
    if r["regression"].get("status") == "NOT RUN":
        # ranking/demo ran on the new data, but safety regressions did not: not a release pass
        print("RELEASE GATE: REGRESSION NOT RUN (exit 3) - " + r["regression"]["reason"], file=sys.stderr)
        return 3
    return 0 if args.evaluate_only else _cmd_ui(args)


def _cmd_journey(args: argparse.Namespace) -> int:
    """Run journey script(s) on a fresh DB; optionally save failures as PENDING_REVIEW regressions."""
    import tempfile
    from pathlib import Path
    from framewise.app import Framewise
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    from framewise.evals.journeys import load_scripts, run_script, save_regression
    cfg = load_config(args.config)
    ds = load_dataset(args.data_dir, cfg)
    p = Path(args.path)
    scripts = load_scripts(str(p)) if p.is_dir() else [json.loads(p.read_text(encoding="utf-8"))]
    rc = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for i, sc in enumerate(scripts):
            app = Framewise(ds, cfg, str(Path(tmp) / f"j{i}.sqlite3"))
            res = run_script(app, sc)
            app.close()
            line = f"{sc['id']:10s} {'PASS' if res['passed'] else 'FAIL'} {res['elapsed_ms']}ms"
            if not res["passed"]:
                rc = 1
                line += f" step {res['failed_step']}: {res['steps'][res['failed_step']]['failures']}"
                if args.save_regression:
                    line += f"\n           saved for human review -> {save_regression(sc, res, args.severity, note=args.note)}"
            print(line)
    return rc


def _cmd_regression(args: argparse.Namespace) -> int:
    from pathlib import Path
    from framewise.evals.journeys import approve_regression
    if args.action == "list":
        for state in ("pending", "approved"):
            for f in sorted(Path("tests/regressions", state).glob("*.json")):
                print(f"{state:9s} {f}")
        return 0
    if not args.path or not args.reviewer:
        print("approve needs PATH and --reviewer", file=sys.stderr)
        return 2
    print(f"approved -> {approve_regression(args.path, args.reviewer)}")
    return 0


def _cmd_train(args: argparse.Namespace) -> int:
    """Validation-only model tournament + promotion gate; saves artifact and report. Test split untouched."""
    import warnings
    warnings.filterwarnings("ignore")
    from framewise.evals.tournament import run_tournament
    cfg, ds = _load_ds(args)
    if ds is None:
        return 2
    r = run_tournament(ds, cfg, out_dir=args.out, variant=args.variant)
    for n, m in r["models"].items():
        print(f"  {n:24s} Hit@10={m['hit_at_10']} cold={m['cold']} warm={m['warm']} viol={m['violations']} p95={m['latency_ms']['p95']}ms")
    b = r["bootstrap_vs_champion"]
    print(f"  delta vs champion {b['delta']:+.4f} CI95 [{b['ci95'][0]:+.4f}, {b['ci95'][1]:+.4f}] gate={r['gate']}")
    print(f"  DECISION: {r['decision']} | artifact {r['artifact']} | report {r['report_path']}")
    return 0


def _cmd_intent(args: argparse.Namespace) -> int:
    """intent_popularity vs champion under the design gate. Validation by default; --final-test is the single
    held-out report after promotion (never a tuning step)."""
    from framewise.evals.intent_tournament import run_intent_tournament
    cfg, ds = _load_ds(args)
    if ds is None:
        return 2
    r = run_intent_tournament(ds, cfg, split="test" if args.final_test else "validation")
    for n, m in r["models"].items():
        print(f"  {n:20s} Hit@10={m['hit_at_10']} browsed={m['browsed']} not_browsed={m['not_browsed']} "
              f"viol={m['violations']} p95={m['latency_ms']['p95']}ms")
    b = r["bootstrap_vs_champion"]
    print(f"  split={r['split']} browsed_share={r['browsed_share']} delta {b['delta']:+.4f} "
          f"CI95 [{b['ci95'][0]:+.4f}, {b['ci95'][1]:+.4f}] gate={r['gate']}")
    print(f"  DECISION: {r['decision']} | report {r['report_path']}")
    return 0


def _cmd_bench(args: argparse.Namespace) -> int:
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    from framewise.evals.bench import run_bench
    cfg = load_config(args.config)
    print(json.dumps(run_bench(load_dataset(args.data_dir, cfg), cfg, n=args.n), indent=2))
    return 0


def _cmd_search_eval(args: argparse.Namespace) -> int:
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    from framewise.evals.search_eval import run_search_eval, save, to_markdown
    cfg = load_config(args.config)
    r = run_search_eval(load_dataset(args.data_dir, cfg), cfg, backend=args.backend)
    print(to_markdown(r))
    print("reports:", save(r, args.out))
    return 0


def _cmd_perturb(args: argparse.Namespace) -> int:
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    from framewise.evals.perturb import run_perturbation_suite, save
    cfg = load_config(args.config)
    r = run_perturbation_suite(load_dataset(args.data_dir, cfg), cfg, args.data_dir, seed=args.seed)
    print(f"perturbation suite seed={r['seed']}: {r['passed']}/{r['total']} pass, failed_by_severity={r['failed_by_severity']}")
    for f, v in r["by_family"].items():
        print(f"  {f:14s} {v['pass']}/{v['n']}")
    for x in r["results"]:
        if x["status"] == "FAIL":
            print(f"  FAIL {x['id']} {x['family']} [{x['severity']}] {x.get('detail', '')[:160]}")
    print("reports (redacted):", save(r, args.out))
    return 1 if r["failed_by_severity"]["blocker"] else 0


def _add_core(sub: Any) -> None:
    pt = sub.add_parser("perturb", help="unseen perturbation suite (input noise + catalogue perturbations), redacted export")
    pt.add_argument("--data-dir", default=DEFAULT_DATA)
    pt.add_argument("--config", default=DEFAULT_CONFIG)
    pt.add_argument("--seed", type=int, default=20261219)
    pt.add_argument("--out", default="artifacts/perturb")
    pt.set_defaults(func=_cmd_perturb)
    se = sub.add_parser("search-eval", help="AI search: exact-filter vs semantic vs hybrid on labelled queries")
    se.add_argument("--data-dir", default=DEFAULT_DATA)
    se.add_argument("--config", default=DEFAULT_CONFIG)
    se.add_argument("--backend", default="auto", choices=["auto", "minilm", "tfidf"])
    se.add_argument("--out", default="artifacts/search")
    se.set_defaults(func=_cmd_search_eval)
    dsh = sub.add_parser("dashboard", help="read-only engineering dashboard over saved eval artifacts")
    dsh.add_argument("--headless", action="store_true")
    dsh.set_defaults(func=_cmd_dashboard)
    b = sub.add_parser("bench", help="end-to-end journey latency over N runs (+ token/cost basis)")
    b.add_argument("--data-dir", default=DEFAULT_DATA)
    b.add_argument("--config", default=DEFAULT_CONFIG)
    b.add_argument("--n", type=int, default=120)
    b.set_defaults(func=_cmd_bench)
    t = sub.add_parser("train", help="LightGBM challenger vs champion on validation (promotion gate)")
    t.add_argument("--data-dir", default=DEFAULT_DATA)
    t.add_argument("--config", default=DEFAULT_CONFIG)
    t.add_argument("--out", default="artifacts/models")
    t.add_argument("--variant", default="v2_uniform_fixed150", choices=["v1", "v2_uniform_fixed150"])
    t.set_defaults(func=_cmd_train)
    it = sub.add_parser("intent", help="intent_popularity (prior browsing) vs champion under the promotion gate")
    it.add_argument("--data-dir", default=DEFAULT_DATA)
    it.add_argument("--config", default=DEFAULT_CONFIG)
    it.add_argument("--final-test", action="store_true", help="single final held-out run after promotion")
    it.set_defaults(func=_cmd_intent)
    j = sub.add_parser("journey", help="run journey script file/dir; --save-regression stores failures for review")
    j.add_argument("path")
    j.add_argument("--data-dir", default=DEFAULT_DATA)
    j.add_argument("--config", default=DEFAULT_CONFIG)
    j.add_argument("--save-regression", action="store_true")
    j.add_argument("--severity", default="major", choices=["blocker", "major", "minor"])
    j.add_argument("--note", default="")
    j.set_defaults(func=_cmd_journey)
    g = sub.add_parser("regression", help="list saved regressions or approve one (human review step)")
    g.add_argument("action", choices=["list", "approve"])
    g.add_argument("path", nargs="?")
    g.add_argument("--reviewer", default="")
    g.set_defaults(func=_cmd_regression)
    ap = sub.add_parser("api", help="JSON API + interactive React/Three.js web shop (web/dist)")
    ap.add_argument("--data-dir", default=DEFAULT_DATA)
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--db", default="artifacts/web.sqlite3")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--trends-dir", default="artifacts/track2/trends", help="output of python -m framewise.track2.trends")
    ap.set_defaults(func=_cmd_api)
    for name, func, help_text in (
        ("inspect", _cmd_inspect, "validate schema, print dataset manifest"),
        ("eval", _cmd_eval, "rank metrics + labelled regression cases; saves JSON/MD report"),
        ("demo", _cmd_demo, "scripted end-to-end shopper journey (no network)"),
        ("ui", _cmd_ui, "launch Streamlit one-screen journey"),
        ("run", _cmd_run, "one-command new-data run: inspect, eval, demo, UI"),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--data-dir", default=DEFAULT_DATA)
        p.add_argument("--config", default=DEFAULT_CONFIG)
        if name in ("eval", "run"):
            p.add_argument("--split", default="validation", choices=["validation", "test"])
            p.add_argument("--out", default="artifacts/eval")
        if name == "eval":
            p.add_argument("--label", default="")
            p.add_argument("--fail-on-blocker", action="store_true")
        if name == "demo":
            p.add_argument("--db", default="artifacts/demo.sqlite3")
        if name in ("ui", "run"):
            p.add_argument("--headless", action="store_true")
        if name == "run":
            p.add_argument("--evaluate-only", action="store_true")
        p.set_defaults(func=func)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="framewise")
    sub = parser.add_subparsers(dest="command", required=True)

    bedrock = sub.add_parser("bedrock", help="AWS Bedrock provider commands")
    bsub = bedrock.add_subparsers(dest="bedrock_command", required=True)

    def add(name: str, help_text: str, func: Any) -> argparse.ArgumentParser:
        p = bsub.add_parser(name, help=help_text)
        p.add_argument("--config", default=DEFAULT_CONFIG)
        p.set_defaults(func=func)
        return p

    add("models", "list Claude models/inference profiles your credentials can see", _cmd_models)
    add("check", "one tiny synthetic preflight call; reports latency and tokens", _cmd_check)
    plan = add("plan", "turn style text into a validated typed plan (no writes)", _cmd_plan)
    plan.add_argument("text", help='style request, e.g. "gold nahi, 2500 tak"')
    _add_core(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_dotenv()
    try:
        return args.func(args)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
