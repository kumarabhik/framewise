"""End-to-end latency benchmark: full shopper journey through the live controller, N fresh runs.

Journey: session -> recommend -> alternatives(catalogue, 4 locks) -> propose -> confirm (sandbox write).
Measures local wall time only (SQLite on local disk, model already fitted). Provider tokens are read from
the persisted trace (0 when the deterministic path runs). Compute cost is NOT priced: UNMEASURED.
"""
from __future__ import annotations

import json
import os
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from framewise.evals.caps import check_caps


def _pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 3) if xs else None


def run_bench(ds, cfg, n: int = 120, out: str = "artifacts/eval") -> dict[str, Any]:
    from framewise.app import Framewise
    cat = ds.catalog.set_index("frame_id")
    tmp = tempfile.mkdtemp(prefix="fw_bench_")
    app = Framewise(ds, cfg, os.path.join(tmp, "bench.sqlite3"))  # fit once; per-run sessions are fresh
    declare = cfg.size_policy.shopper_band_source == "declared_live"
    shoppers = list(ds.shoppers.shopper_id) if declare else [s for s in ds.shoppers.shopper_id if ds.shopper_band(s)]
    shoppers = sorted(shoppers)[: max(n, 1)]
    mid = cfg.size_policy.bands[len(cfg.size_policy.bands) // 2]
    walls, fails, tokens = [], [], 0
    try:
        for i in range(n):
            sh = shoppers[i % len(shoppers)]
            t0 = time.perf_counter()
            s = app.create_session(sh, sh)
            sid = s.data.get("session_id")
            if declare:  # live journey: shopper declares a size first (guarded write, counted in wall time)
                app.update_preferences(sh, sid, {"kind": "size_band", "value": mid}, s.data["revision"], True)
            rec = app.recommend_frames(sh, sid)
            ok = rec.status.value == "OK" and rec.data.get("frame_ids")
            tids = [s.trace_id, rec.trace_id]
            if ok:
                orig = rec.data["frame_ids"][0]
                locks = {k: cat.loc[orig, k] for k in ("shape", "colour", "material", "frame_type")
                         if isinstance(cat.loc[orig, k], str)}
                alt = app.find_alternatives(sh, sid, orig, locks)
                p = app.propose_try_on(sh, sid, orig, snapshot_id=rec.data["snapshot_id"],
                                       assessment_id=alt.data.get("assessment_id"))
                tids += [alt.trace_id, p.trace_id]
                if p.status.value == "OK":
                    c = app.confirm_try_on(sh, sid, p.data["proposal_id"], p.data["confirmation_digest"],
                                           f"bench-{i}", p.data["revision"])
                    tids.append(c.trace_id)
                    ok = c.status.value == "OK"
                else:
                    ok = False
            walls.append((time.perf_counter() - t0) * 1000)
            if not ok:
                fails.append(i)
            for t in tids:
                tokens += sum(r["tokens_in"] + r["tokens_out"] for r in app.repo.get_trace(t)) if t else 0
    finally:
        app.close()
    res = {"n": n, "failed_runs": len(fails), "e2e_ms": {"p50": _pct(walls, 50), "p95": _pct(walls, 95),
           "max": round(max(walls), 3), "mean": round(statistics.mean(walls), 3)},
           "provider_tokens_total": tokens, "provider_cost_per_1k_tasks": 0.0 if tokens == 0 else "UNMEASURED_RATE",
           "compute_cost_per_1k_tasks": "UNMEASURED (local CPU, not priced)",
           "dataset_mode": cfg.dataset_mode, "dataset_hash": ds.manifest["dataset_sha256"],
           "note": "local wall time, one process, warm model; excludes UI render and network",
           "declared_band": mid if declare else None}
    # provider cost per 1k is known only when no tokens were spent (0.0); compute cost is unpriced either way
    res["cap_checks"] = check_caps(cfg.official_limits, {
        "latency_p95_ms": res["e2e_ms"]["p95"],
        "cost_per_1k_sessions": None})
    Path(out).mkdir(parents=True, exist_ok=True)
    p = Path(out) / f"bench_{cfg.dataset_mode}_{time.strftime('%Y%m%dT%H%M%S')}.json"
    p.write_text(json.dumps(res, indent=2), encoding="utf-8")
    res["report"] = str(p)
    return res
