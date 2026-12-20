"""L4: gated, append-only model registry (artifacts/models/registry.json). Nothing promotes automatically.

* `propose`  (automated) fits a candidate on purchases before the last pre-test cutoff, scores the final pre-test
             window against the CURRENT champion (paired shopper bootstrap + design §5.4 gate) and appends a
             PENDING entry with content hashes of the candidate and its evidence. Same data => same candidate id
             => no new entry (idempotent). It never moves the champion pointer.
* `approve`  (a named human) moves the pointer only if: the candidate is PENDING, the reviewer is a person (not
             an automated actor), artifact + evidence hashes match, the gate RECOMPUTED from the stored paired hits
             passes, and the evidence was measured against the current champion. Re-approving the champion is a
             no-op.
* `rollback` (a named human) restores the pointer that the last un-rolled-back approval replaced.
Every entry records actor, reason and a hash chain (prev_hash -> hash); state is always re-derived from the log
(replay), so replay is idempotent and any edit to past entries is detected and refused. A missing or corrupt
candidate/champion artifact falls back to the previous valid champion, then to the shipped default.
The registry reads no failure logs and generates no changes from them. The shipped app and the Track 2 submit do
not read this registry: approving changes no served list until the owner wires it in.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import numpy as np

from framewise.evals.stats import clustered_bootstrap
from framewise.learning import replay as R

SCHEMA = "framewise.registry.v1"
AUTOMATED_ACTORS = {"", "system", "framewise.learning", "auto", "automated", "bot"}
SHIPPED_DEFAULT = "SHIPPED_DEFAULT"


class RegistryError(RuntimeError):
    pass


class Refused(RegistryError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canon(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _entry_hash(e: dict) -> str:
    return _sha(_canon({k: v for k, v in e.items() if k != "hash"}))


@dataclass
class State:
    champion: Optional[str] = None
    stack: list[str] = field(default_factory=list)          # pointers replaced by approvals (for rollback)
    candidates: dict[str, dict] = field(default_factory=dict)


class Registry:
    def __init__(self, root: str | Path = "artifacts/models"):
        self.root = Path(root)
        self.path = self.root / "registry.json"
        self.dir = self.root / "learning"

    # ------------------------------------------------------------------ log + replay
    def load_log(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RegistryError(f"registry unreadable: {exc}") from exc
        if doc.get("schema") != SCHEMA or not isinstance(doc.get("log"), list):
            raise RegistryError("registry schema mismatch")
        prev = "0" * 64
        for i, e in enumerate(doc["log"]):
            if e.get("seq") != i or e.get("prev_hash") != prev or e.get("hash") != _entry_hash(e):
                raise RegistryError(f"registry hash chain broken at entry {i}: past entries were edited")
            prev = e["hash"]
        return doc["log"]

    @staticmethod
    def replay(log: list[dict]) -> State:
        st = State()
        for e in log:
            op, cid = e["op"], e.get("candidate_id")
            if op in ("baseline", "propose"):
                st.candidates[cid] = {"status": "CHAMPION" if op == "baseline" else "PENDING",
                                      "artifact": e["artifact"], "artifact_sha": e["artifact_sha"],
                                      "evidence": e.get("evidence"), "evidence_sha": e.get("evidence_sha"),
                                      "gate_passed": e.get("gate_passed"), "against": e.get("against"),
                                      "proposed_at": e["at"]}
                if op == "baseline":
                    st.champion = cid
            elif op == "approve":
                if st.champion:
                    st.stack.append(st.champion)
                    st.candidates[st.champion]["status"] = "RETIRED"
                st.champion = cid
                st.candidates[cid]["status"] = "CHAMPION"
            elif op == "rollback":
                st.candidates[st.champion]["status"] = "ROLLED_BACK"
                st.champion = st.stack.pop()
                st.candidates[st.champion]["status"] = "CHAMPION"
        return st

    def state(self) -> State:
        return self.replay(self.load_log())

    def _append(self, log: list[dict], op: str, actor: str, reason: str, **kw) -> dict:
        e = {"seq": len(log), "at": _now(), "op": op, "actor": actor, "reason": reason, **kw,
             "prev_hash": log[-1]["hash"] if log else "0" * 64}
        e["hash"] = _entry_hash(e)
        new = log + [e]
        self.replay(new)                                       # must fold cleanly before it is written
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"schema": SCHEMA, "log": new}, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)
        return e

    # ------------------------------------------------------------------ artifacts
    def _write_blob(self, name: str, obj: Any) -> tuple[str, str]:
        self.dir.mkdir(parents=True, exist_ok=True)
        b = _canon(obj)
        p = self.dir / name
        p.write_bytes(b)
        return str(p.relative_to(self.root)).replace("\\", "/"), _sha(b)

    def _read_blob(self, rel: str, sha: str) -> dict:
        p = self.root / rel
        if not p.exists():
            raise RegistryError(f"missing artifact {rel}")
        b = p.read_bytes()
        if _sha(b) != sha:
            raise RegistryError(f"artifact {rel} does not match its recorded sha256 (corrupt or edited)")
        return json.loads(b)

    @staticmethod
    def model_blob(m, model: str, catalog_ids: list[str], fit_before: str, ds_sha: str, cfg_hash: str) -> dict:
        st = R.feature_state(m)
        return {"model": model, "fit_before": fit_before, "dataset_sha256": ds_sha, "config_hash": cfg_hash,
                "catalog_ids_sha256": _sha(_canon(catalog_ids)), "n_hist": int(st["n_hist"]),
                "state": {k: [round(float(x), 15) for x in v] for k, v in st.items() if k != "n_hist"}}

    @staticmethod
    def load_model(blob: dict, ds, cfg):
        if blob["catalog_ids_sha256"] != _sha(_canon(ds.catalog["frame_id"].astype(str).tolist())):
            raise RegistryError("artifact was fitted on a different catalogue")
        m = R.MODELS[blob["model"]](ds.catalog, cfg)
        st = blob["state"]
        m.p0, m.n_hist = np.asarray(st["p0"], float), blob["n_hist"]
        if blob["model"] == "conditional_popularity":
            m._n_s = {k[4:]: np.asarray(v, float) for k, v in st.items() if k.startswith("n_s:")}
            m._n_sr = {tuple(k[5:].split("|", 1)): np.asarray(v, float) for k, v in st.items() if k.startswith("n_sr:")}
            m._cache = {}
        return m

    def resolve_champion(self, ds=None, cfg=None) -> dict[str, Any]:
        """Pointer -> verified artifact; on failure walk back to earlier champions; finally the shipped default."""
        try:
            st = self.state()
        except RegistryError as exc:
            return {"champion": SHIPPED_DEFAULT, "fallback_reason": f"registry: {exc}", "model": None}
        chain = ([st.champion] if st.champion else []) + list(reversed(st.stack))
        reasons = []
        for cid in chain:
            c = st.candidates[cid]
            try:
                blob = self._read_blob(c["artifact"], c["artifact_sha"])
                m = self.load_model(blob, ds, cfg) if ds is not None else None
                return {"champion": cid, "fallback_reason": "; ".join(reasons) or None, "model": m, "blob": blob}
            except (RegistryError, KeyError, ValueError) as exc:
                reasons.append(f"{cid}: {exc}")
        return {"champion": SHIPPED_DEFAULT, "fallback_reason": "; ".join(reasons) or "registry empty", "model": None}

    # ------------------------------------------------------------------ operations
    def propose(self, ds, cfg, windows: int = 5, model: Optional[str] = None) -> dict[str, Any]:
        log = self.load_log()
        st = self.replay(log)
        model = model or cfg.scoring.champion
        hist = R.pretest_history(ds)
        cuts = R.cutoffs(hist, windows)
        ids = ds.catalog["frame_id"].astype(str).tolist()
        ds_sha, cfg_hash = ds.manifest["dataset_sha256"], cfg.config_hash
        out: dict[str, Any] = {}
        if st.champion is None:
            base = R.fit_model(ds, cfg, R.before(hist, cuts[1]), model)
            blob = self.model_blob(base, model, ids, str(cuts[1]), ds_sha, cfg_hash)
            bid = "m_" + _sha(_canon(blob))[:16]
            rel, sha = self._write_blob(f"{bid}.model.json", blob)
            self._append(log, "baseline", "framewise.learning", "initial frozen champion: the replay's champion "
                         f"({model} fitted before cutoff_1 = {cuts[1]})", candidate_id=bid, artifact=rel, artifact_sha=sha)
            log = self.load_log()
            st = self.replay(log)
            out["baseline"] = bid
        champ = self.resolve_champion(ds, cfg)
        if champ["model"] is None:
            raise RegistryError(f"no usable champion to compare against: {champ['fallback_reason']}")
        lo, hi = cuts[-2], cuts[-1]
        train = R.before(hist, lo)
        cand = R.fit_model(ds, cfg, train, model)
        blob = self.model_blob(cand, model, ids, str(lo), ds_sha, cfg_hash)
        cid = "m_" + _sha(_canon(blob))[:16]
        if cid in st.candidates:
            return {**out, "status": "ALREADY_REGISTERED", "candidate_id": cid,
                    "candidate_status": st.candidates[cid]["status"]}
        ts = R.pd.to_datetime(hist["purchased_at"], utc=True)
        q = hist[(ts >= lo) & (ts < hi)]
        from framewise.verify.rank import CatalogSnapshot
        cmp = R.compare(ds, cfg, champ["model"], cand, q, set(train["shopper_id"]),
                        CatalogSnapshot.from_dataframe(ds.catalog), cfg.scoring.seed)
        evidence = {"candidate_id": cid, "against": champ["champion"], "champion_fallback": champ["fallback_reason"],
                    "dataset": {"mode": cfg.dataset_mode, "sha256": ds_sha, "test_split": "not read"},
                    "config_hash": cfg_hash, "model": model, "window": {"fit_before": str(lo), "score_to": str(hi)},
                    "seed": cfg.scoring.seed, "gate_rule": R.GATE, **cmp}
        erel, esha = self._write_blob(f"{cid}.evidence.json", evidence)
        rel, sha = self._write_blob(f"{cid}.model.json", blob)
        passed = bool(cmp["gate_passed"])
        failed = [k for k, v in cmp["gate"].items() if not v]
        reason = (f"automated proposal; gate {'PASSED' if passed else 'FAILED: ' + ', '.join(failed)}; "
                  f"delta {cmp['delta']:+.4f} CI {cmp['ci95']} on {cmp['n']} purchases; awaiting human review")
        self._append(log, "propose", "framewise.learning", reason, candidate_id=cid, artifact=rel, artifact_sha=sha,
                     evidence=erel, evidence_sha=esha, gate_passed=passed, against=champ["champion"])
        return {**out, "status": "PENDING", "candidate_id": cid, "gate_passed": passed, "gate": cmp["gate"],
                "delta": cmp["delta"], "ci95": cmp["ci95"], "against": champ["champion"], "evidence": erel}

    def approve(self, cid: str, reviewer: str, reason: str) -> dict[str, Any]:
        log = self.load_log()
        st = self.replay(log)
        reviewer = (reviewer or "").strip()
        if reviewer.lower() in AUTOMATED_ACTORS:
            raise Refused("approval needs a named human reviewer; automated actors cannot approve")
        if not (reason or "").strip():
            raise Refused("approval needs a reason")
        if cid not in st.candidates:
            raise Refused(f"unknown candidate {cid!r} (forged or never proposed)")
        c = st.candidates[cid]
        if st.champion == cid:
            return {"status": "ALREADY_CHAMPION", "champion": cid}
        if c["status"] != "PENDING":
            raise Refused(f"candidate {cid} is {c['status']}, not PENDING; re-propose to review it again")
        try:
            self._read_blob(c["artifact"], c["artifact_sha"])
            ev = self._read_blob(c["evidence"], c["evidence_sha"])
        except RegistryError as exc:
            raise Refused(f"refused: {exc}") from exc
        if ev.get("candidate_id") != cid or c["against"] != st.champion or ev.get("against") != st.champion:
            raise Refused(f"evidence was measured against {c['against']!r}, current champion is {st.champion!r}: re-propose")
        p = ev["_paired"]
        boot = clustered_bootstrap(np.array(p["champion"]), np.array(p["candidate"]), np.array(p["shoppers"]),
                                   reps=1000, seed=ev["seed"])
        warm = np.array(p["warm"], bool)
        a, b = np.array(p["champion"], float), np.array(p["candidate"], float)
        cold = None if (~warm).sum() == 0 else float(b[~warm].mean() - a[~warm].mean())
        g = R.gate(boot, ev["candidate"]["violations"], cold)
        failed = [k for k, v in g.items() if not v]
        if failed or not c["gate_passed"]:
            raise Refused("promotion gate not passed: " + (", ".join(failed) or "recorded gate_passed is false"))
        e = self._append(log, "approve", reviewer, reason.strip(), candidate_id=cid, from_champion=st.champion,
                         recomputed_gate=g, recomputed_delta=round(boot["delta"], 4))
        return {"status": "APPROVED", "champion": cid, "previous": st.champion, "entry": e["seq"]}

    def rollback(self, reviewer: str, reason: str) -> dict[str, Any]:
        log = self.load_log()
        st = self.replay(log)
        reviewer = (reviewer or "").strip()
        if reviewer.lower() in AUTOMATED_ACTORS:
            raise Refused("rollback needs a named human reviewer")
        if not (reason or "").strip():
            raise Refused("rollback needs a reason")
        if not st.stack:
            raise Refused("nothing to roll back: the champion was never replaced by an approval")
        e = self._append(log, "rollback", reviewer, reason.strip(), candidate_id=st.champion, to_champion=st.stack[-1])
        return {"status": "ROLLED_BACK", "champion": st.stack[-1], "previous": st.champion, "entry": e["seq"]}

    def status(self) -> dict[str, Any]:
        log = self.load_log()
        a, b = self.replay(log), self.replay(log)
        assert a == b                                          # replay is a pure fold
        return {"entries": len(log), "champion": a.champion or SHIPPED_DEFAULT, "rollback_stack": a.stack,
                "candidates": {k: {kk: v[kk] for kk in ("status", "gate_passed", "against", "proposed_at")}
                               for k, v in a.candidates.items()},
                "chain_ok": True, "last": log[-1]["hash"][:16] if log else None,
                "served_by_app": False, "note": "the shipped app and Track 2 submit do not read this registry"}
