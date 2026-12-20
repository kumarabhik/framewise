"""python -m framewise.learning {simulate,replay,bandit,ablation,propose,approve,rollback,status}

  simulate  L1+L2 multi-round SIMULATED-click comparison of session learners (report in artifacts/agent_b)
  replay    L3 chronological replay on real purchases (report in artifacts/agent_b)
  bandit    M1 LinUCB / epsilon-greedy vs session learners, SYNTHETIC rewards + IPS/SNIPS (serves nothing)
  ablation  M2 ALS / content kNN / blend vs the champion on the validation split (test split never read)
  propose   L4 fit a candidate + evidence, append PENDING to artifacts/models/registry.json (never promotes)
  approve   L4 human approval: moves the champion pointer only if the recomputed gate passes
  rollback  L4 restore the pointer the last approval replaced
  status    L4 replay the log (hash chain verified) and print the state
Exit codes: 0 ok, 2 refused / data error, 3 corrupt registry.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


def _out(obj) -> None:
    sys.stdout.buffer.write((json.dumps(obj, indent=2, default=str) + "\n").encode("utf-8"))
    sys.stdout.flush()


def _data(a):
    from framewise.config import load_config
    from framewise.data.adapter import load_dataset
    cfg = load_config(a.config)
    t0 = time.perf_counter()
    ds = load_dataset(a.data_dir, cfg)
    return ds, cfg, round(time.perf_counter() - t0, 2)


def _save(out_dir: str, stem: str, res: dict, md: str) -> str:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (out / f"{stem}_{stamp}.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    (out / f"{stem}_{stamp}.md").write_text(md, encoding="utf-8")
    return str(out / f"{stem}_{stamp}.json")


def main(argv: Optional[list[str]] = None) -> int:
    from framewise.data.adapter import DataSchemaError
    from framewise.learning.registry import Refused, Registry, RegistryError
    ap = argparse.ArgumentParser(prog="python -m framewise.learning", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def data_args(p):
        p.add_argument("--data-dir", default="data/synthetic")
        p.add_argument("--config", default="config/fixture.yaml")

    p = sub.add_parser("simulate"); data_args(p)
    p.add_argument("--n", type=int, default=300); p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed", type=int, default=20261220); p.add_argument("--out-dir", default="artifacts/agent_b")
    p = sub.add_parser("replay"); data_args(p)
    p.add_argument("--windows", type=int, default=5); p.add_argument("--model", default=None)
    p.add_argument("--out-dir", default="artifacts/agent_b")
    p = sub.add_parser("bandit"); data_args(p)
    p.add_argument("--n", type=int, default=300); p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed", type=int, default=20261220); p.add_argument("--out-dir", default="artifacts/agent_b")
    p = sub.add_parser("ablation"); data_args(p)
    p.add_argument("--out-dir", default="artifacts/agent_b")
    for name in ("propose", "approve", "rollback", "status"):
        q = sub.add_parser(name)
        q.add_argument("--registry-dir", default="artifacts/models")
        if name == "propose":
            data_args(q); q.add_argument("--windows", type=int, default=5); q.add_argument("--model", default=None)
        if name == "approve":
            q.add_argument("candidate_id")
        if name in ("approve", "rollback"):
            q.add_argument("--reviewer", required=True); q.add_argument("--reason", required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "simulate":
            from framewise.learning import simulate as S
            ds, cfg, load_s = _data(a)
            res = S.evaluate(ds, cfg, n=a.n, seed=a.seed, rounds=a.rounds)
            res["load_s"] = load_s
            md = S.to_markdown(res)
            path = _save(a.out_dir, "learning_simulate", res, md)
            sys.stdout.buffer.write(md.encode("utf-8")); print(f"saved {path}")
        elif a.cmd == "replay":
            from framewise.learning import replay as R
            ds, cfg, load_s = _data(a)
            res = R.run(ds, cfg, windows=a.windows, model=a.model)
            res["load_s"] = load_s
            md = R.to_markdown(res)
            path = _save(a.out_dir, f"learning_replay_{cfg.dataset_mode}", res, md)
            sys.stdout.buffer.write(md.encode("utf-8")); print(f"saved {path}")
        elif a.cmd == "bandit":
            from framewise.learning import bandit as B
            ds, cfg, load_s = _data(a)
            res = B.evaluate(ds, cfg, n=a.n, seed=a.seed, rounds=a.rounds)
            res["load_s"] = load_s
            md = B.to_markdown(res)
            path = _save(a.out_dir, "learning_bandit", res, md)
            sys.stdout.buffer.write(md.encode("utf-8")); print(f"saved {path}")
        elif a.cmd == "ablation":
            from framewise.learning import als_ablation as A
            ds, cfg, load_s = _data(a)
            res = A.evaluate(ds, cfg)
            res["load_s"] = load_s
            md = A.to_markdown(res)
            path = _save(a.out_dir, f"learning_ablation_{cfg.dataset_mode}", res, md)
            sys.stdout.buffer.write(md.encode("utf-8")); print(f"saved {path}")
        else:
            reg = Registry(a.registry_dir)
            if a.cmd == "propose":
                ds, cfg, _ = _data(a)
                _out(reg.propose(ds, cfg, windows=a.windows, model=a.model))
            elif a.cmd == "approve":
                _out(reg.approve(a.candidate_id, a.reviewer, a.reason))
            elif a.cmd == "rollback":
                _out(reg.rollback(a.reviewer, a.reason))
            else:
                _out(reg.status())
    except Refused as exc:
        _out({"status": "REFUSED", "reason": str(exc)}); return 2
    except RegistryError as exc:
        _out({"status": "REGISTRY_ERROR", "reason": str(exc)}); return 3
    except (DataSchemaError, ValueError, FileNotFoundError) as exc:
        _out({"status": "ERROR", "reason": str(exc)}); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
