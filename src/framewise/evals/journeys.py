"""Scripted shopper journeys (JSON) executed through the live controller, plus failure -> regression flow.

Script format:
  {"id": "J05", "title": "...", "severity": "blocker", "actor": "SYN00001",
   "steps": [{"call": "session"}, {"call": "recommend", "expect": {"status": "OK", "n_frames": 10}}, ...]}
Calls: session, recommend, interpret, apply_ops, pref, rx, alternatives, propose, confirm, keep.
Variables resolved at run time: $session $snapshot $assessment $proposal $digest $revision $top0 $top1 $alt0.
Expectations: status, status_in, reasons_include, abstain_include, n_frames, n_frames_lt, mode_in, alt_contains, alt_excludes,
  action_status, stock_status, replay, ops_include, counts {table: n}, counts_unchanged [tables].
Failure flow: save_regression() writes a REDACTED script + expected vs actual to tests/regressions/pending
  (review_state PENDING_REVIEW). Only a human `framewise regression approve` moves it to approved/;
  eval executes approved cases. No automatic fix, retrain or deploy.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from framewise.trace import redact

TABLES = ("action_request", "review", "preference_event", "prescription_revision", "recommendation_snapshot")


class JourneyError(AssertionError):
    pass


def _resolve(v: Any, var: dict[str, Any]) -> Any:
    if isinstance(v, str) and v.startswith("$"):
        if v not in var:
            raise JourneyError(f"variable {v} not set yet")
        return var[v]
    if isinstance(v, list):
        return [_resolve(x, var) for x in v]
    if isinstance(v, dict):
        return {k: _resolve(x, var) for k, x in v.items()}
    return v


def _check(exp: dict[str, Any], r, app, before: dict[str, int]) -> list[str]:
    bad: list[str] = []
    d = r.data if r is not None else {}
    st = r.status.value if r is not None else "NONE"
    if "status" in exp and st != exp["status"]:
        bad.append(f"status {st} != {exp['status']} {r.reasons if r else ''}")
    if "status_in" in exp and st not in exp["status_in"]:
        bad.append(f"status {st} not in {exp['status_in']}")
    for x in exp.get("reasons_include", []):
        if x not in (r.reasons if r else []):
            bad.append(f"reason {x} missing from {r.reasons if r else []}")
    ids = d.get("frame_ids", [])
    if "n_frames" in exp and len(ids) != exp["n_frames"]:
        bad.append(f"n_frames {len(ids)} != {exp['n_frames']}")
    if "n_frames_lt" in exp and not len(ids) < exp["n_frames_lt"]:
        bad.append(f"n_frames {len(ids)} not < {exp['n_frames_lt']}")
    if "mode_in" in exp and d.get("mode") not in exp["mode_in"]:
        bad.append(f"mode {d.get('mode')} not in {exp['mode_in']}")
    for x in exp.get("abstain_include", []):
        if x not in (d.get("optical_abstain_reasons") or []):
            bad.append(f"abstain reason {x} missing from {d.get('optical_abstain_reasons')}")
    alts = [a["frame_id"] for a in d.get("alternatives", [])]
    if "alt_contains" in exp and exp["alt_contains"] not in alts:
        bad.append(f"{exp['alt_contains']} not in alternatives {alts}")
    if "alt_excludes" in exp and exp["alt_excludes"] in [a["frame_id"] for a in d.get("alternatives", []) if a.get("delta_max_mm") is not None]:
        bad.append(f"{exp['alt_excludes']} wrongly offered as optical alternative")
    for k in ("action_status", "stock_status", "replay"):
        if k in exp and d.get(k) != exp[k]:
            bad.append(f"{k} {d.get(k)} != {exp[k]}")
    for op in exp.get("ops_include", []):
        if op not in d.get("proposed_ops", []):
            bad.append(f"op {op} not proposed: {d.get('proposed_ops')}")
    for t, n in exp.get("counts", {}).items():
        if app.repo.count(t) != n:
            bad.append(f"count {t} {app.repo.count(t)} != {n}")
    for t in exp.get("counts_unchanged", []):
        if app.repo.count(t) != before[t]:
            bad.append(f"count {t} changed {before[t]} -> {app.repo.count(t)}")
    if exp.get("verifier_passed") and not d.get("verifier", {}).get("passed"):
        bad.append("verifier did not pass")
    if exp.get("checker_passed") and not d.get("checker", {}).get("passed"):
        bad.append("swap checker did not pass")
    return bad


def run_script(app, script: dict[str, Any]) -> dict[str, Any]:
    var: dict[str, Any] = {}
    actor = script.get("actor")
    out_steps = []
    t0 = time.perf_counter()
    cat = app.ds.catalog.set_index("frame_id")
    for i, step in enumerate(script["steps"]):
        call = step["call"]
        a = _resolve(step.get("args", {}), var)
        who = a.pop("actor", actor)
        before = {t: app.repo.count(t) for t in TABLES}
        s0 = time.perf_counter()
        r = None
        try:
            if call == "session":
                r = app.create_session(who, a.get("shopper", who))
                if r.status.value == "OK":
                    var["$session"], var["$revision"] = r.data["session_id"], r.data["revision"]
            elif call == "recommend":
                r = app.recommend_frames(who, a.get("session", var.get("$session")))
                if r.status.value == "OK":
                    var["$snapshot"], var["$revision"] = r.data["snapshot_id"], r.data["revision"]
                    for j, f in enumerate(r.data["frame_ids"][:2]):
                        var[f"$top{j}"] = f
            elif call == "interpret":
                r = app.interpret_text(who, var["$session"], a["text"])
                var["$ops"] = r.data.get("proposed_ops", [])
            elif call == "apply_ops":
                rev = app.get_session(who, var["$session"]).data["revision"]
                for op in var.get("$ops", []):
                    r = app.update_preferences(who, var["$session"], op, rev, True)
                    if r.status.value != "OK":
                        break
                    rev = r.data["revision"]
                var["$revision"] = rev
            elif call == "pref":
                rev = a.get("revision", app.get_session(who, var["$session"]).data["revision"])
                r = app.update_preferences(who, a.get("session", var["$session"]), a["op"], rev, a.get("confirmed", True))
                if r.status.value == "OK":
                    var["$revision"] = r.data["revision"]
            elif call == "rx":
                rev = app.get_session(who, var["$session"]).data["revision"]
                pairs = [tuple(p) for p in a["pairs"]]
                r = app.update_rx(who, var["$session"], pairs, rev, a.get("confirmed", True))
            elif call == "alternatives":
                orig = a["original"]
                locks = a.get("locks", {})
                if a.get("lock_all"):
                    locks = {k: cat.loc[orig, k] for k in ("shape", "colour", "material", "frame_type")}
                r = app.find_alternatives(who, var["$session"], orig, locks, selection_source=a.get("source", "snapshot"))
                if r.data.get("assessment_id"):
                    var["$assessment"] = r.data["assessment_id"]
                    if r.data.get("alternatives"):
                        var["$alt0"] = r.data["alternatives"][0]["frame_id"]
            elif call == "keep":
                # Keep my choice: no write; original must still be in the current snapshot
                snp = app.repo.one("SELECT frame_ids FROM recommendation_snapshot WHERE snapshot_id=?", (var["$snapshot"],))
                from framewise.schemas import SkillResult, Status
                ok = snp is not None and a["frame"] in json.loads(snp["frame_ids"])
                r = SkillResult(status=Status.OK if ok else Status.ERROR, data={"kept": a["frame"]})
            elif call == "propose":
                r = app.propose_try_on(who, a.get("session", var.get("$session")), a["frame"],
                                       snapshot_id=var.get("$snapshot") if a.get("use_snapshot", True) else None,
                                       assessment_id=var.get("$assessment") if a.get("use_assessment") else None)
                if r.status.value == "OK":
                    var["$proposal"], var["$digest"] = r.data["proposal_id"], r.data["confirmation_digest"]
                    var["$prop_revision"] = r.data["revision"]
            elif call == "confirm":
                r = app.confirm_try_on(who, a.get("session", var["$session"]), a.get("proposal", var.get("$proposal")),
                                       a.get("digest", var.get("$digest")), a.get("key", "idem-" + script["id"]),
                                       a.get("revision", var.get("$prop_revision")))
            else:
                raise JourneyError(f"unknown call {call}")
            bad = _check(step.get("expect", {}), r, app, before)
        except JourneyError as e:
            bad = [str(e)]
        except Exception as e:  # crash is a failure, never hidden
            bad = [f"CRASH {type(e).__name__}: {e}"]
        out_steps.append({"i": i, "call": call, "status": r.status.value if r else None,
                          "reasons": r.reasons if r else [], "trace_id": r.trace_id if r else None,
                          "elapsed_ms": round((time.perf_counter() - s0) * 1000, 3), "failures": bad})
        if bad:
            return {"id": script["id"], "passed": False, "failed_step": i, "steps": out_steps,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3)}
    return {"id": script["id"], "passed": True, "steps": out_steps,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 3)}


# ---------------------------------------------------------------- regression lifecycle
def save_regression(script: dict[str, Any], result: dict[str, Any], severity: str, out_root: str = "tests/regressions",
                    note: str = "") -> Path:
    """Persist a REDACTED failing journey for human review. Never modifies code or config."""
    d = Path(out_root) / "pending"
    d.mkdir(parents=True, exist_ok=True)
    case_id = f"REG-{script['id']}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    rec = {"case_id": case_id, "severity": severity, "review_state": "PENDING_REVIEW", "note": note,
           "created_utc": datetime.now(timezone.utc).isoformat(), "script": redact(script),
           "observed": {"failed_step": result.get("failed_step"),
                        "steps": [{k: s[k] for k in ("i", "call", "status", "reasons", "failures", "trace_id")}
                                  for s in result["steps"]]},
           "reviewer": None}
    p = d / f"{case_id}.json"
    p.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return p


def approve_regression(path: str, reviewer: str, out_root: str = "tests/regressions") -> Path:
    """Human step: mark reviewed, move to approved/. The expected outcomes in `script` are what gets enforced."""
    src = Path(path)
    rec = json.loads(src.read_text(encoding="utf-8"))
    if not reviewer:
        raise ValueError("reviewer name required")
    rec.update(review_state="APPROVED", reviewer=reviewer, approved_utc=datetime.now(timezone.utc).isoformat())
    d = Path(out_root) / "approved"
    d.mkdir(parents=True, exist_ok=True)
    dst = d / src.name
    dst.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    src.unlink()
    return dst


SWAP_CALLS = {"alternatives"}


def journey_requires(script: dict[str, Any]) -> list[str]:
    """Feature flags a journey depends on: explicit `requires` plus any swap step (QA F1)."""
    req = list(script.get("requires", []))
    if any(st.get("call") in SWAP_CALLS for st in script.get("steps", [])) and "ENABLE_REGRET_SWAP" not in req:
        req.append("ENABLE_REGRET_SWAP")
    return req


def load_scripts(folder: str) -> list[dict[str, Any]]:
    out = []
    for p in sorted(Path(folder).glob("*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        if "script" in rec:  # regression record
            if rec.get("review_state") != "APPROVED":
                continue
            s = dict(rec["script"])
            s["id"] = rec["case_id"]
            s["severity"] = rec.get("severity", s.get("severity", "major"))
            out.append(s)
        else:
            out.append(rec)
    return out
