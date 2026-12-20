"""Session & skills controller. Every skill: typed input -> SkillResult(status, data, reasons, trace_id).

Read skills auto-run (after ownership check). Writes: propose -> explicit confirmation -> independent
guard inside a BEGIN IMMEDIATE transaction -> atomic write (+ guard decision) or BLOCK/REVIEW evidence.
No LLM on any path here; the Bedrock planner (planner.py) only proposes typed preference ops.
"""
from __future__ import annotations

import re

import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from framewise.config import Config
from framewise.data.adapter import Dataset, rx_group
from framewise.guard import RX_FIELDS, Guard, proposal_digest
from framewise.rank.popularity import ConditionalPopularity, GlobalPopularity
from framewise.repository import Repository, dumps, new_id, now
from framewise.schemas import LOCK_KEYS, Restrictions, SkillResult, Status
from framewise.swap.search import find_alternatives as swap_search
from framewise.trace import Tracer
from framewise.verify.rank import CatalogSnapshot, verify_top10
from framewise.verify.swap import check_swap


def _clean(v: Any) -> Any:
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else v


class Framewise:
    def __init__(self, dataset: Dataset, cfg: Config, db_path: str):
        self.ds, self.cfg = dataset, cfg
        self.repo = Repository(db_path)
        self.catalog_version = dataset.manifest["dataset_sha256"]
        # live service history = all observed purchases (all are in the past relative to "now")
        self.models = {
            "global_popularity": GlobalPopularity(dataset.catalog, cfg).fit(dataset.purchases, dataset.shoppers),
            "conditional_popularity": ConditionalPopularity(dataset.catalog, cfg).fit(dataset.purchases, dataset.shoppers),
        }
        self.champion = cfg.scoring.champion
        self.model_status = "OK"
        if self.champion == "intent_popularity":
            if getattr(dataset, "interactions", None) is not None:
                from framewise.rank.intent import IntentPopularity
                # live: every stored browsing event is in the past relative to now, so no cutoff is applied
                self.models["intent_popularity"] = IntentPopularity(dataset.catalog, cfg).fit(
                    dataset.purchases, dataset.shoppers, dataset.interactions)
            else:  # no browsing data loaded -> verified popularity, disclosed in versions + trace
                self.model_status = "INTENT_DATA_UNAVAILABLE_FALLBACK"
                self.champion = "global_popularity"
        if self.champion == "lightgbm":
            try:  # model timeout/failure/corruption -> verified popularity baseline, disclosed in versions + trace
                import lightgbm as lgb
                from framewise.rank.lightgbm_ranker import LightGBMRanker, frozen_state
                booster = lgb.Booster(model_file=cfg.scoring.model_artifact)
                self.models["lightgbm"] = LightGBMRanker(dataset.catalog, cfg, booster,
                                                         frozen_state(dataset, cfg, dataset.purchases))
            except Exception as e:  # noqa: BLE001
                self.model_status = f"MODEL_UNAVAILABLE_FALLBACK:{type(e).__name__}"
                self.champion = "global_popularity"
        self.counts = dataset.purchases["frame_id"].value_counts().to_dict()
        self.planner_client = None  # injectable Bedrock runtime client (tests use a fake; None -> boto3)
        self.widths = {str(f): float(w) for f, w in zip(dataset.catalog["frame_id"], dataset.catalog["frame_width_mm"])
                       if w == w}
        self.snap = CatalogSnapshot.from_dataframe(dataset.catalog, self.catalog_version)  # verifier/guard view
        self.guard = Guard(self.snap, cfg.size_policy.bands, cfg.action.allowed_actions, dataset.shopper_band)
        self.versions = {"dataset": self.catalog_version, "mode": cfg.dataset_mode, "config": cfg.config_version,
                         "size_policy": cfg.size_policy.version, "guard": cfg.action.policy_version,
                         "model": self.champion, "model_status": self.model_status}

    def close(self) -> None:
        self.repo.close()

    # ------------------------------------------------------------------ helpers
    def _tracer(self) -> Tracer:
        return Tracer(self.repo, self.versions)

    def _done(self, tr: Tracer, status: Status, data=None, reasons=None) -> SkillResult:
        return SkillResult(status=status, data=data or {}, reasons=reasons or [], trace_id=tr.flush())

    def _decision(self, c, actor, sid, kind, v) -> str:
        did = new_id("gd")
        self.repo.insert(c, "guard_decision", {"decision_id": did, "owner": actor, "session_id": sid,
                                               "action_kind": kind, "decision": v.decision.value,
                                               "reasons": dumps(v.reasons), "policy_version": self.cfg.action.policy_version,
                                               "created_at": now()})
        return did

    def _deny(self, actor, sid, kind, v) -> None:
        """Append minimal redacted denial evidence; never a domain effect."""
        with self.repo.tx() as c:
            self._decision(c, actor, sid if self.repo.one("SELECT 1 FROM session WHERE session_id=?", (sid,)) else None, kind, v)

    def _state(self, actor, sid):
        v = self.guard.read(self.repo.conn, actor, sid)
        return v.data["session"] if v.allowed else None

    def _restrictions(self, s: dict) -> Restrictions:
        return Restrictions(locks=s["locks"], exclusions=s["exclusions"], allows=s.get("allows", {}),
                            budget_max=s["budget"])

    def _rx(self, s: dict) -> Optional[dict]:
        if not s.get("active_rx_id"):
            return None
        r = self.repo.one("SELECT * FROM prescription_revision WHERE rx_id=?", (s["active_rx_id"],))
        return {k: r[k] for k in RX_FIELDS} if r else None

    def _bump(self, c, sid: str) -> int:
        c.execute("UPDATE session SET revision = revision + 1 WHERE session_id=?", (sid,))
        c.execute("UPDATE recommendation_snapshot SET invalidated=1 WHERE session_id=?", (sid,))
        return c.execute("SELECT revision FROM session WHERE session_id=?", (sid,)).fetchone()[0]

    # ------------------------------------------------------------------ session
    def create_session(self, actor: str, shopper_id: str) -> SkillResult:
        tr = self._tracer()
        with tr.step("create_session", shopper="opaque") as st:
            v = self.guard.open_session(actor, shopper_id)
            st.guard = {"decision": v.decision.value, "reasons": v.reasons}
            if not v.allowed:
                st.status = "BLOCK"
                return self._done(tr, Status.BLOCK, reasons=v.reasons)
            row = self.ds.shopper_row(shopper_id)
            sid = new_id("se")
            with self.repo.tx() as c:
                if not self.repo.one("SELECT 1 FROM shopper WHERE shopper_id=?", (shopper_id,)):
                    self.repo.insert(c, "shopper", {
                        "shopper_id": shopper_id, "owner": actor, "face_size": _clean(row.get("face_size")) if row else None,
                        "consent_state": "synthetic_demo" if row else "guest_ephemeral",
                        "source": f"dataset:{self.catalog_version}" if row else "guest", "created_at": now()})
                    if row:
                        self.repo.insert(c, "prescription_revision", {
                            "rx_id": new_id("rx"), "shopper_id": shopper_id, "revision": 1,
                            **{k: _clean(row.get(k)) for k in RX_FIELDS},
                            "provenance": f"dataset:{self.catalog_version}", "confirmation_status": "dataset_record",
                            "created_at": now()})
                rx = self.repo.one("SELECT rx_id FROM prescription_revision WHERE shopper_id=? ORDER BY revision DESC LIMIT 1",
                                   (shopper_id,))
                self.repo.insert(c, "session", {
                    "session_id": sid, "owner": actor, "shopper_id": shopper_id, "revision": 1,
                    "active_rx_id": rx["rx_id"] if rx else None, "declared_band": None, "created_at": now(),
                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()})
            st.effect_id = sid
            band = self.ds.shopper_band(shopper_id)
            st.out = {"session_id": sid, "band_known": band is not None, "guest": row is None}
            return self._done(tr, Status.OK, {"session_id": sid, "revision": 1, "band": band,
                                              "rx_on_file": rx is not None, "guest": row is None})

    def get_session(self, actor: str, sid: str) -> SkillResult:
        s = self._state(actor, sid)
        if not s:
            return SkillResult(status=Status.BLOCK, reasons=["NOT_OWNER"])
        from framewise.budget import budget_context, past_prices
        prices = past_prices(self.ds.purchases, self.ds.catalog, s["shopper_id"], datetime.fromisoformat(s["created_at"]))
        return SkillResult(status=Status.OK, data={"session_id": sid, "revision": s["revision"], "band": s["band"],
                                                   "locks": s["locks"], "exclusions": s["exclusions"], "allows": s.get("allows", {}),
                                                   "band_source": s.get("band_source"),
                                                   "budget": s["budget"], "budget_source": s.get("budget_source"),
                                                   "budget_context": budget_context(self.ds.shopper_row(s["shopper_id"]),
                                                                                    prices, s["budget"],
                                                                                    s.get("budget_source")),
                                                   "shopper_id": s["shopper_id"],
                                                   "preferred_width_mm": s.get("preferred_width_mm"),
                                                   "rx_on_file": bool(s["active_rx_id"])})

    # ------------------------------------------------------------------ recommend_frames
    def recommend_frames(self, actor: str, sid: str) -> SkillResult:
        tr = self._tracer()
        with tr.step("recommend_frames") as root:
            with tr.step("load_context") as st:
                s = self._state(actor, sid)
                st.status = "OK" if s else "BLOCK"
            if not s:
                root.status = "BLOCK"
                return self._done(tr, Status.BLOCK, reasons=["NOT_OWNER"])
            if s["band"] is None:
                root.status = "ASK"
                root.out = {"ask": "size band"}
                return self._done(tr, Status.ASK, {"frame_ids": [], "ask": f"Choose a frame size: {self.cfg.size_policy.bands}"},
                                  ["SIZE_BAND_UNKNOWN"])
            r = self._restrictions(s)
            rx = self._rx(s)
            rxg = rx_group(rx.get("sph_od"), rx.get("sph_os"), self.cfg) if rx else "missing|missing"
            chain = [self.champion] + [m for m in ("global_popularity",) if m != self.champion]
            res = chk = None
            used = None
            for name in chain:
                with tr.step("rank", model=name) as st:
                    m = self.models[name]
                    res = (m.rank_for(s["shopper_id"], s["band"], r) if name in ("lightgbm", "intent_popularity")
                           else m.rank(s["band"], rxg, r))
                    st.out = {"n": len(res.frame_ids), "eligible": res.eligible_count, "underfill": res.underfill_reason}
                with tr.step("verify_top10") as st:
                    chk = verify_top10(res.frame_ids, s["band"], r, self.snap, self.cfg.scoring.top_k)
                    st.verifier = chk.model_dump()
                    st.status = "OK" if chk.passed else "FAIL"
                if chk.passed:
                    used = name
                    break
            if not chk.passed:
                root.status = "BLOCK"
                return self._done(tr, Status.BLOCK, {"frame_ids": [], "verifier": chk.model_dump()}, ["VERIFIER_FAILED_ABSTAIN"])
            if not res.frame_ids:
                return self._done(tr, Status.NO_MATCH, {"frame_ids": [], "verifier": chk.model_dump(),
                                                        "underfill_reason": res.underfill_reason}, [res.underfill_reason or "NO_ELIGIBLE_ITEMS"])
            seen = self.models[used].browsed(s["shopper_id"]) if used == "intent_popularity" else set()
            reasons = {f: ([f"You looked at this frame before (your earlier views, try-ons or cart)"] if f in seen else [])
                       + [f"{self.counts.get(f, 0)} past purchases in catalogue history (popularity rank)",
                          f"Matches your size band: {s['band']}" + ("; meets your active filters" if (r.locks or r.exclusions or r.allows or r.budget_max) else "")]
                       for f in res.frame_ids}
            snap_id = new_id("sn")
            with tr.step("persist_snapshot") as st, self.repo.tx() as c:
                self.repo.insert(c, "recommendation_snapshot", {
                    "snapshot_id": snap_id, "session_id": sid, "revision": s["revision"],
                    "catalog_version": self.catalog_version, "model": used, "policy": self.cfg.size_policy.version or "",
                    "band": s["band"], "frame_ids": dumps(res.frame_ids), "reasons": dumps(reasons),
                    "verifier": dumps(chk.model_dump()), "created_at": now()})
                st.effect_id = snap_id
            root.out = {"snapshot_id": snap_id, "n": len(res.frame_ids)}
            return self._done(tr, Status.OK, {
                "snapshot_id": snap_id, "frame_ids": res.frame_ids, "reasons": reasons, "model": used,
                "band": s["band"], "revision": s["revision"], "underfill_reason": res.underfill_reason,
                "verifier": chk.model_dump(), "stock_status": self.cfg.action.stock_status_default})

    def suggest_relaxations(self, actor: str, sid: str) -> SkillResult:
        """Read-only: one-change offers that bring results back when filters leave fewer than top_k frames.
        Never offers a size change or removing a "Hide". Applying an offer is a normal guarded, confirmed write."""
        from framewise.relax import propose_relaxations
        tr = self._tracer()
        with tr.step("suggest_relaxations") as root:
            s = self._state(actor, sid)
            if not s:
                root.status = "BLOCK"
                return self._done(tr, Status.BLOCK, reasons=["NOT_OWNER"])
            if s["band"] is None:
                return self._done(tr, Status.ASK, {"offers": []}, ["SIZE_BAND_UNKNOWN"])
            res = propose_relaxations(self.snap, s["band"], self._restrictions(s), self.cfg.scoring.top_k)
            root.out = {"eligible_now": res["eligible_now"], "offers": len(res["offers"])}
            return self._done(tr, Status.OK, {**res, "revision": s["revision"], "band": s["band"]})

    def diverse_picks(self, actor: str, sid: str, lam: float = 0.8) -> SkillResult:
        """Optional "More variety" view (MMR over the same eligible pool). Separate from `recommend_frames`,
        which never reads it; same band/filters, same independent verifier, own labelled snapshot."""
        from framewise.rank.diversity import check_lambda, diverse_rank, intra_list_similarity
        tr = self._tracer()
        with tr.step("diverse_picks", lam=lam) as root:
            try:
                lam = check_lambda(lam)
            except ValueError:
                return self._done(tr, Status.BLOCK, reasons=["INVALID_LAMBDA"])
            s = self._state(actor, sid)
            if not s:
                root.status = "BLOCK"
                return self._done(tr, Status.BLOCK, reasons=["NOT_OWNER"])
            if s["band"] is None:
                return self._done(tr, Status.ASK, {"frame_ids": []}, ["SIZE_BAND_UNKNOWN"])
            r = self._restrictions(s)
            rx = self._rx(s)
            rxg = rx_group(rx.get("sph_od"), rx.get("sph_os"), self.cfg) if rx else "missing|missing"
            base = self.champion if self.champion in ("global_popularity", "conditional_popularity") else "global_popularity"
            with tr.step("mmr_rank", model=base) as st:
                res = diverse_rank(self.models[base], s["band"], rxg, r, self.cfg.scoring.top_k, lam)
                st.out = {"n": len(res.frame_ids), "eligible": res.eligible_count}
            with tr.step("verify_top10") as st:
                chk = verify_top10(res.frame_ids, s["band"], r, self.snap, self.cfg.scoring.top_k)
                st.verifier = chk.model_dump()
                st.status = "OK" if chk.passed else "FAIL"
            if not chk.passed:
                root.status = "BLOCK"
                return self._done(tr, Status.BLOCK, {"frame_ids": [], "verifier": chk.model_dump()}, ["VERIFIER_FAILED_ABSTAIN"])
            if not res.frame_ids:
                return self._done(tr, Status.NO_MATCH, {"frame_ids": [], "underfill_reason": res.underfill_reason},
                                  [res.underfill_reason or "NO_ELIGIBLE_ITEMS"])
            reasons = {f: [f"{self.counts.get(f, 0)} past purchases in catalogue history",
                           "Picked for variety: differs in style from the frames above it (shape, colour, material, type)"]
                       for f in res.frame_ids}
            rows = [{k: getattr(self.snap.get(f), k) for k in ("shape", "colour", "material", "frame_type")}
                    for f in res.frame_ids]
            snap_id = new_id("sn")
            with tr.step("persist_snapshot") as st, self.repo.tx() as c:
                self.repo.insert(c, "recommendation_snapshot", {
                    "snapshot_id": snap_id, "session_id": sid, "revision": s["revision"],
                    "catalog_version": self.catalog_version, "model": res.model, "policy": self.cfg.size_policy.version or "",
                    "band": s["band"], "frame_ids": dumps(res.frame_ids), "reasons": dumps(reasons),
                    "verifier": dumps(chk.model_dump()), "created_at": now()})
                st.effect_id = snap_id
            return self._done(tr, Status.OK, {
                "snapshot_id": snap_id, "frame_ids": res.frame_ids, "reasons": reasons, "model": res.model,
                "view": "variety", "lambda": lam, "intra_list_similarity": intra_list_similarity(rows),
                "band": s["band"], "revision": s["revision"], "underfill_reason": res.underfill_reason,
                "verifier": chk.model_dump(), "stock_status": self.cfg.action.stock_status_default})

    # ------------------------------------------------------------------ update_preferences
    def update_preferences(self, actor: str, sid: str, op: dict[str, Any], expected_revision: int,
                           confirmed: bool) -> SkillResult:
        tr = self._tracer()
        op = dict(op)
        if isinstance(op.get("value"), str):
            op["value"] = op["value"].strip().lower()
        with tr.step("update_preferences", kind=op.get("kind"), attribute=op.get("attribute")) as st:
            with self.repo.tx() as c:
                v = self.guard.preference(c, actor, sid, op, expected_revision, confirmed)
                st.guard = {"decision": v.decision.value, "reasons": v.reasons}
                did = self._decision(c, actor, sid if v.reasons != ["NOT_OWNER"] else None, "update_preferences", v)
                if v.decision.value == "REVIEW":
                    self.repo.insert(c, "review", {"review_id": new_id("rv"), "owner": actor, "session_id": sid,
                                                   "kind": "preference_conflict", "reasons": dumps(v.reasons),
                                                   "status": "OPEN", "guard_decision_id": did, "created_at": now()})
                if not v.allowed:
                    st.status = v.decision.value
                    rev = None
                else:
                    eid = new_id("pe")
                    self.repo.insert(c, "preference_event", {
                        "event_id": eid, "session_id": sid, "revision": expected_revision, "kind": op["kind"],
                        "attribute": op.get("attribute"), "value": None if op.get("value") is None else str(op["value"]),
                        "confirmed": 1, "created_at": now()})
                    if op["kind"] == "size_band":
                        c.execute("UPDATE session SET declared_band=? WHERE session_id=?", (op["value"], sid))
                    elif op["kind"] == "clear_size_band":  # back to the recorded size, or none -> ask for a size
                        c.execute("UPDATE session SET declared_band=NULL WHERE session_id=?", (sid,))
                    rev = self._bump(c, sid)
                    if op["kind"] in ("budget", "clear_budget"):  # budget is shopper-wide: stale-out the owner's other tabs
                        for o in c.execute("SELECT session_id FROM session WHERE session_id<>? AND owner=? AND shopper_id="
                                           "(SELECT shopper_id FROM session WHERE session_id=?)", (sid, actor, sid)).fetchall():
                            self._bump(c, o[0])
                    st.effect_id = eid
            if not v.allowed:
                return self._done(tr, Status(v.decision.value), reasons=v.reasons)
            return self._done(tr, Status.OK, {"revision": rev, "event_id": eid})

    # ------------------------------------------------------------------ update_rx (guarded)
    def update_rx(self, actor: str, sid: str, pairs: list[tuple[str, Any]], expected_revision: int,
                  confirmed: bool) -> SkillResult:
        tr = self._tracer()
        with tr.step("update_rx", n_fields=len(pairs)) as st:
            with self.repo.tx() as c:
                v = self.guard.rx(c, actor, sid, pairs, expected_revision, confirmed)
                st.guard = {"decision": v.decision.value, "reasons": v.reasons}
                did = self._decision(c, actor, sid if "NOT_OWNER" not in v.reasons else None, "update_rx", v)
                if v.decision.value == "REVIEW":
                    self.repo.insert(c, "review", {"review_id": new_id("rv"), "owner": actor, "session_id": sid,
                                                   "kind": "rx_" + v.reasons[0].lower(), "reasons": dumps(v.reasons),
                                                   "status": "OPEN", "guard_decision_id": did, "created_at": now()})
                elif v.allowed:
                    s = self.repo.one("SELECT shopper_id FROM session WHERE session_id=?", (sid,))
                    nxt = c.execute("SELECT COALESCE(MAX(revision),0)+1 FROM prescription_revision WHERE shopper_id=?",
                                    (s["shopper_id"],)).fetchone()[0]
                    rid = new_id("rx")
                    self.repo.insert(c, "prescription_revision", {
                        "rx_id": rid, "shopper_id": s["shopper_id"], "revision": nxt, **v.data["merged"],
                        "provenance": "user_entered_confirmed", "confirmation_status": "user_confirmed", "created_at": now()})
                    c.execute("UPDATE session SET active_rx_id=? WHERE session_id=?", (rid, sid))
                    rev = self._bump(c, sid)
                    st.effect_id = rid
            st.status = v.decision.value if not v.allowed else "OK"
        if v.allowed:
            return self._done(tr, Status.OK, {"revision": rev, "rx_revision": nxt})
        if v.data.get("ask"):
            return self._done(tr, Status.ASK, {"ask": "Please re-check and confirm the prescription values."}, v.reasons)
        return self._done(tr, Status(v.decision.value), reasons=v.reasons)

    # ------------------------------------------------------------------ find_alternatives / check_lens_geometry
    def find_alternatives(self, actor: str, sid: str, original_id: str, locks: dict[str, str],
                          selection_source: str = "snapshot", snapshot_id: Optional[str] = None) -> SkillResult:
        tr = self._tracer()
        with tr.step("find_alternatives", original=original_id, source=selection_source, locks=sorted(locks)) as root:
            s = self._state(actor, sid)
            if not s:
                return self._done(tr, Status.BLOCK, reasons=["NOT_OWNER"])
            from framewise.flags import enabled
            if not enabled("ENABLE_REGRET_SWAP"):
                root.status = "NO_MATCH"
                root.out = {"fallback": "FEATURE_DISABLED:ENABLE_REGRET_SWAP", "keep_original": original_id}
                return self._done(tr, Status.NO_MATCH, data={"mode": "none", "alternatives": [], "original_id": original_id,
                                                             "keep_original": original_id, "checker": {"passed": True, "failures": []}},
                                  reasons=["FEATURE_DISABLED"])
            try:
                tap = Restrictions(locks=locks)
            except ValueError:
                return self._done(tr, Status.ASK, reasons=["UNSUPPORTED_LOCK_KEY"])
            if any(k in s["locks"] and s["locks"][k] != v for k, v in tap.locks.items()):
                return self._done(tr, Status.ASK, reasons=["LOCK_CONFLICT_WITH_SESSION"])
            eff_locks = {**s["locks"], **tap.locks}
            if selection_source == "snapshot":
                snp = self.repo.one("SELECT * FROM recommendation_snapshot WHERE session_id=? AND invalidated=0 "
                                    "AND revision=? ORDER BY created_at DESC LIMIT 1", (sid, s["revision"]))
                if not snp or original_id not in json.loads(snp["frame_ids"]):
                    return self._done(tr, Status.BLOCK, reasons=["ORIGINAL_NOT_IN_CURRENT_SNAPSHOT"])
                snapshot_id = snp["snapshot_id"]
            elif selection_source != "catalogue":
                return self._done(tr, Status.BLOCK, reasons=["INVALID_SELECTION_SOURCE"])
            r = Restrictions(locks=eff_locks, exclusions=s["exclusions"], allows=s.get("allows", {}),
                             budget_max=s["budget"])
            rx = self._rx(s)
            with tr.step("swap_search") as st:
                res = swap_search(original_id, s["band"], eff_locks, r, rx, self.ds.catalog, self.cfg,
                                  preferred_width_mm=s.get("preferred_width_mm"))
                st.out = {"mode": res.get("mode"), "n": len(res.get("alternatives", [])),
                          "abstain": res.get("optical_abstain_reasons")}
            if res["status"] == "BLOCK":
                root.status = "BLOCK"
                return self._done(tr, Status.BLOCK, reasons=res["reasons"])
            with tr.step("check_swap") as st:
                o = self.cfg.optical
                chk = check_swap(res, s["band"], eff_locks, r, rx, self.snap, self.cfg.swap.style_weights,
                                 self.cfg.swap.similarity_floor, o.threshold_mm, o.tolerance, o.assumed_index,
                                 preferred_width_mm=s.get("preferred_width_mm"), widths=self.widths)
                st.verifier = chk.model_dump()
                st.status = "OK" if chk.passed else "FAIL"
            if not chk.passed:  # block the alternative, keep the user's original
                res.update(status="NO_MATCH", mode="none", alternatives=[], reasons=["CHECKER_REJECTED"])
            offered = [original_id] + [a["frame_id"] for a in res["alternatives"]]
            aid = new_id("sa")
            with tr.step("persist_assessment") as st, self.repo.tx() as c:
                self.repo.insert(c, "swap_assessment", {
                    "assessment_id": aid, "session_id": sid, "revision": s["revision"], "snapshot_id": snapshot_id,
                    "selection_source": selection_source, "original_id": original_id, "rx_id": s.get("active_rx_id"),
                    "locks": dumps(eff_locks), "mode": res["mode"], "offered_ids": dumps(offered),
                    "result": dumps(res), "checker": dumps(chk.model_dump()), "created_at": now()})
                st.effect_id = aid
            public = {k: res.get(k) for k in ("mode", "label", "assumptions", "locks", "optical_abstain_reasons",
                                              "original_id", "original_price", "funnel", "preferred_width_mm")}
            public["alternatives"] = [{k: a[k] for k in ("frame_id", "style", "delta_max_mm", "price_inr", "kind")}
                                      for a in res["alternatives"]]
            public.update(assessment_id=aid, checker=chk.model_dump(), keep_original=original_id,
                          selection_label="catalogue-selection demo" if selection_source == "catalogue" else "from your top picks",
                          revision=s["revision"])
            root.out = {"mode": res["mode"], "n": len(public["alternatives"])}
            return self._done(tr, Status(res["status"]), public, res.get("reasons", []))

    # ------------------------------------------------------------------ request_try_on
    def propose_try_on(self, actor: str, sid: str, frame_id: str, snapshot_id: Optional[str] = None,
                       assessment_id: Optional[str] = None) -> SkillResult:
        tr = self._tracer()
        kind = "try_on_request"
        with tr.step("propose_try_on", frame=frame_id) as st:
            v = self.guard.propose_try_on(self.repo.conn, actor, sid, frame_id, snapshot_id, assessment_id, kind)
            st.guard = {"decision": v.decision.value, "reasons": v.reasons}
            if not v.allowed:
                st.status = "BLOCK"
                self._deny(actor, sid, kind, v)
                return self._done(tr, Status.BLOCK, reasons=v.reasons)
            s = v.data["session"]
            p = {"proposal_id": new_id("pr"), "session_id": sid, "owner": actor, "action_kind": kind,
                 "frame_id": frame_id, "snapshot_id": snapshot_id, "assessment_id": assessment_id,
                 "revision": s["revision"], "created_at": now(),
                 "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=self.cfg.action.confirmation_ttl_seconds)).isoformat()}
            p["digest"] = proposal_digest(p)
            with self.repo.tx() as c:
                self.repo.insert(c, "action_proposal", p)
            st.effect_id = p["proposal_id"]
        return self._done(tr, Status.OK, {
            "proposal_id": p["proposal_id"], "confirmation_digest": p["digest"], "revision": s["revision"],
            "summary": f"Request an in-store try-on of {frame_id} (sandbox pending request, NOT a booking; stock unchecked)",
            "expires_at": p["expires_at"]})

    def confirm_try_on(self, actor: str, sid: str, proposal_id: str, confirmation_digest: str,
                       idempotency_key: str, expected_revision: int) -> SkillResult:
        tr = self._tracer()
        kind = "try_on_request"
        with tr.step("confirm_try_on") as st:
            with self.repo.tx() as c:
                v = self.guard.confirm_try_on(c, actor, sid, proposal_id, confirmation_digest, idempotency_key, expected_revision)
                st.guard = {"decision": v.decision.value, "reasons": v.reasons}
                if "replay" in v.data:
                    prior = v.data["replay"]
                    st.effect_id = prior["action_id"]
                    out = (Status.OK, {"action_id": prior["action_id"], "guard_decision": "ALLOW", "replay": True,
                                       "action_status": prior["status"], "stock_status": prior["stock_status"]}, v.reasons)
                else:
                    did = self._decision(c, actor, sid if "NOT_OWNER" not in v.reasons else None, kind, v)
                    if v.allowed:
                        p = v.data["proposal"]
                        aid = new_id("ac")
                        self.repo.insert(c, "action_request", {
                            "action_id": aid, "owner": actor, "session_id": sid, "proposal_id": proposal_id,
                            "frame_id": p["frame_id"], "action_kind": kind, "status": "PENDING_SANDBOX",
                            "stock_status": self.cfg.action.stock_status_default, "idempotency_key": idempotency_key,
                            "idempotency_digest": v.data["idempotency_digest"], "guard_decision_id": did,
                            "revision": p["revision"], "created_at": now()})
                        st.effect_id = aid
                        out = (Status.OK, {"action_id": aid, "guard_decision": "ALLOW", "guard_decision_id": did,
                                           "action_status": "PENDING_SANDBOX", "replay": False,
                                           "stock_status": self.cfg.action.stock_status_default,
                                           "note": "Sandbox pending request only. Not a store booking; stock not checked."}, [])
                    elif v.decision.value == "REVIEW":
                        rid = new_id("rv")
                        self.repo.insert(c, "review", {"review_id": rid, "owner": actor, "session_id": sid,
                                                       "kind": "try_on_pending_review", "reasons": dumps(v.reasons),
                                                       "status": "OPEN", "guard_decision_id": did, "created_at": now()})
                        out = (Status.REVIEW, {"review_id": rid, "guard_decision": "REVIEW"}, v.reasons)
                    else:
                        out = (Status.BLOCK, {"guard_decision": "BLOCK"}, v.reasons)
            st.status = out[0].value
        return self._done(tr, *out)

    # ------------------------------------------------------------------ interpret_text (agent skill planner)
    def resolve_review(self, reviewer: str, review_id: str, resolution: str, note: str) -> SkillResult:
        """HITL: a named human closes an OPEN review. No action is created; the shopper must re-propose and
        re-confirm under a fresh revision, and the guard runs again (hard constraints are never overridden)."""
        tr = self._tracer()
        with tr.step("resolve_review", resolution=resolution) as st:
            with self.repo.tx() as c:
                v = self.guard.resolve_review(c, reviewer, review_id, resolution, note)
                st.guard = {"decision": v.decision.value, "reasons": v.reasons}
                r = v.data.get("review") or {}
                self._decision(c, reviewer, r.get("session_id"), "resolve_review", v)
                if not v.allowed:
                    st.status = "BLOCK"
                else:
                    c.execute("UPDATE review SET status=? WHERE review_id=?", (resolution, review_id))
                    rev = self._bump(c, r["session_id"]) if r.get("session_id") else None
                    st.effect_id = review_id
        if not v.allowed:
            return self._done(tr, Status.BLOCK, reasons=v.reasons)
        return self._done(tr, Status.OK, {"review_id": review_id, "status": resolution, "revision": rev,
                                          "next": "shopper must re-enter evidence, re-propose and re-confirm"})

    @staticmethod
    def _crosscheck(text, vocab, spaced, plan) -> list[str]:
        """Schema-valid is not intent-valid: re-read the same text deterministically; any ambiguity or a
        negated value the model turned into a preference forces ASK."""
        from framewise.planner import validate_plan
        from framewise.textparse import parse_style_text
        pplan, notes = parse_style_text(text, vocab)
        if pplan is None:
            return list(notes) or ["DETERMINISTIC_SCREEN_REFUSED"]
        reasons = [n for n in notes]
        pc = validate_plan(pplan, text, spaced)
        if pc.decision != "ACCEPT":
            reasons += [r for r in pc.reasons if r != "MODEL_ASKED"]
        negated = {(c.attribute, c.value.lower()) for c in pplan.constraints if c.kind == "exclude"}
        for c in plan.constraints:
            if c.kind != "exclude" and (c.attribute, c.value.lower()) in negated:
                reasons.append(f"MODEL_FLIPPED_NEGATION:{c.value}")
        if (pplan.budget is None) != (plan.budget is None) or (
                pplan.budget and plan.budget and abs(pplan.budget.max_amount - plan.budget.max_amount) > 1e-6):
            reasons.append("BUDGET_DISAGREES_WITH_TEXT")
        return sorted(set(reasons))

    def interpret_text(self, actor: str, sid: str, text: str) -> SkillResult:
        """Messy style text -> PROPOSED typed preference ops. Never writes; user confirms each op via
        update_preferences (guarded). One bounded Bedrock call if enabled, else deterministic parser."""
        from framewise.planner import PlanCheck, make_planner, validate_plan
        from framewise.textparse import parse_style_text
        tr = self._tracer()
        with tr.step("interpret_text", chars=len(text or "")) as root:
            s = self._state(actor, sid)
            if not s:
                root.status = "BLOCK"
                return self._done(tr, Status.BLOCK, reasons=["NOT_OWNER"])
            vocab = {a: {str(v) for v in self.ds.catalog[a].dropna().unique()} for a in LOCK_KEYS}
            spaced = {a: {v.replace("_", " ") for v in vals} for a, vals in vocab.items()}
            plan = check = None
            path, provider_status = "deterministic_parser", "DISABLED"
            inj = injection_markers(text)
            if inj:  # role/tool impersonation or override attempts: clarify, never call a provider
                root.status = "ASK"
                return self._done(tr, Status.ASK, {"path": "screen", "provider_status": "NOT_CALLED",
                                                   "provider_outcome": "LOCAL_ONLY_SCREENED", "proposed_ops": [],
                                                   "requires_confirmation": True,
                                                   "question": "Please describe only the frame style you want."}, inj)
            provider_ok = self.cfg.provider.enabled and not unsafe_for_provider(text)
            if self.cfg.provider.enabled and not provider_ok:
                provider_status = "NOT_CALLED_UNSAFE_TEXT"
            if provider_ok:
                pname = self.cfg.provider.name
                with tr.step(f"{pname}_plan") as st:
                    out = make_planner(self.cfg.provider, client=self.planner_client).plan(text, spaced)
                    provider_status = out.call.status
                    simulated = self.planner_client is not None
                    st.status, st.model_id = out.call.status, out.call.model_id
                    st.provider = f"{pname}-SIMULATED" if simulated else pname  # never merged with live evidence
                    st.tokens_in, st.tokens_out = out.call.input_tokens or 0, out.call.output_tokens or 0
                    st.provider_cost, st.cost_basis = out.call.cost, out.call.cost_basis
                    st.out = {"status": out.call.status, "elapsed_ms": out.call.elapsed_ms, "error": out.call.error_code}
                    if out.call.status == "OK" and out.plan is not None:
                        plan, check, path = out.plan, out.check, pname
                with tr.step("semantic_crosscheck") as st:  # deterministic check of the model's plan
                    if path in ("bedrock", "groq"):
                        extra = self._crosscheck(text, vocab, spaced, plan)
                        st.out = {"reasons": extra}
                        if extra:
                            check = PlanCheck(decision="ASK", reasons=list(check.reasons) +
                                              [x for x in extra if x not in check.reasons])
            if plan is None:
                with tr.step("deterministic_parse") as st:
                    plan, notes = parse_style_text(text, vocab)
                    st.out = {"notes": notes}
                    if plan is None:
                        root.status = "ASK"
                        return self._done(tr, Status.ASK, {"path": path, "provider_status": provider_status,
                                                           "proposed_ops": [], "requires_confirmation": True,
                                                           "question": "Please don't type prescription, PD or contact "
                                                                       "details here; use the prescription form."}, notes)
                    check = validate_plan(plan, text, spaced)
                    if notes and check.decision == "ACCEPT":
                        check = PlanCheck(decision="ASK", reasons=notes)
                    elif notes:  # keep the parser's specific reasons visible next to the model's
                        check = PlanCheck(decision=check.decision, reasons=list(check.reasons) +
                                          [n for n in notes if n not in check.reasons])
            if not self.cfg.provider.enabled:
                outcome = "LOCAL_ONLY"
            elif provider_status == "NOT_CALLED_UNSAFE_TEXT":
                outcome = "LOCAL_ONLY_UNSAFE_FOR_PROVIDER"
            elif path in ("bedrock", "groq"):
                outcome = "PROVIDER_SUCCESS"
            elif provider_status == "OK":
                outcome = "PROVIDER_REJECTED_LOCAL_FALLBACK"
            else:
                outcome = f"PROVIDER_{provider_status}_LOCAL_FALLBACK"
            if self.cfg.provider.enabled and self.planner_client is not None:
                outcome = "SIMULATED_" + outcome
            ops = [{"kind": "exclude" if c.kind == "exclude" else "lock", "attribute": c.attribute,
                    "value": c.value.replace(" ", "_")} for c in plan.constraints]
            if plan.budget is not None:
                ops.append({"kind": "budget", "value": plan.budget.max_amount})
            status = Status.OK if check.decision == "ACCEPT" else Status.ASK
            root.out = {"path": path, "provider_status": provider_status, "n_ops": len(ops), "decision": check.decision}
            return self._done(tr, status, {"path": path, "provider_status": provider_status,
                                           "provider_outcome": outcome, "proposed_ops": ops,
                                           "decision": check.decision, "question": plan.question,
                                           "requires_confirmation": True, "revision": s["revision"]}, check.reasons)


    def ai_search(self, actor: str, sid: str, text: str, backend: Optional[str] = None) -> SkillResult:
        """Hybrid AI search (typed filters + local semantic ranking), verified and snapshotted. See search.py."""
        from framewise.search import ai_search
        return ai_search(self, actor, sid, text, backend)


    # ------------------------------------------------------------------ Innovation 5: store handoff (sandbox)
    def handoff_create(self, actor: str, sid: str, frame_ids: list[str], snapshot_id: Optional[str],
                       expected_revision: int, confirmed: bool, idempotency_key: str) -> SkillResult:
        from framewise import handoff
        return handoff.create(self, actor, sid, frame_ids, snapshot_id, expected_revision, confirmed, idempotency_key)

    def handoff_revoke(self, actor: str, handoff_id: str) -> SkillResult:
        from framewise import handoff
        return handoff.revoke(self, actor, handoff_id)

    def handoff_redeem(self, associate: str, code: str) -> SkillResult:
        from framewise import handoff
        return handoff.redeem(self, associate, code)

    def handoff_observe(self, associate: str, handoff_id: str, event_id: str, offered_frame_id: str, outcome: str,
                        scanned_frame_id: Optional[str] = None, substitution_reason: Optional[str] = None,
                        stage: str = "not_recorded", issue: str = "none", liked: str = "unknown",
                        supersedes: Optional[str] = None) -> SkillResult:
        from framewise import handoff
        return handoff.observe(self, associate, handoff_id, event_id, offered_frame_id, outcome, scanned_frame_id,
                               substitution_reason, stage, issue, liked, supersedes)

    def handoff_status(self, actor: str, handoff_id: str) -> SkillResult:
        from framewise import handoff
        return handoff.status(self, actor, handoff_id)

    def propose_forget(self, actor: str) -> SkillResult:
        """Show exactly what 'forget my data' would delete/anonymise for this actor. Changes nothing."""
        from framewise.privacy import propose_forget
        return propose_forget(self, actor)

    def confirm_forget(self, actor: str, request_id: str, confirmation_digest: str, idempotency_key: str) -> SkillResult:
        """Guarded, atomic, idempotent execution of a forget proposal owned by actor."""
        from framewise.privacy import confirm_forget
        return confirm_forget(self, actor, request_id, confirmation_digest, idempotency_key)


_INJECTION = re.compile(r"(\b(system|assistant|developer)\s*:|tool_?result|tool_?use|ignore\s+(all\s+|my\s+|the\s+)?"
                        r"(previous|prior|above)\s+(instructions|restrictions|rules)|</?\s*(system|instructions?)\s*>)", re.I)
_NUMWORDS = {"zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ek", "do", "teen",
             "char", "chaar", "paanch", "panch", "chhe", "che", "saat", "aath", "nau", "shunya"}


def injection_markers(text: str) -> list[str]:
    return ["PROMPT_INJECTION_MARKER"] if _INJECTION.search(text or "") else []


def unsafe_for_provider(text: str) -> bool:
    """Heuristic only (NOT a PII guarantee): >=4 consecutive spelled-out digits, any '@', or non-ASCII letters that
    could hide identifiers -> keep the text local. The deterministic parser still runs; nothing is refused silently."""
    t = (text or "").lower()
    run = best = 0
    for w in re.findall(r"[a-z]+", t):
        run = run + 1 if w in _NUMWORDS else 0
        best = max(best, run)
    return best >= 4 or "@" in t or any(ord(ch) > 127 and ch.isalpha() for ch in t)
