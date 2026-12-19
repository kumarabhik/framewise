"""A/B DEMO mode (off by default; never the official path).

A = global popularity (champion). B = personalized_v0 (shopper's own pre-cutoff purchase history; see D32).
* Stable assignment: sha256(experiment_id + shopper_id) -> A/B 50:50; persisted (first assignment wins).
* Both arms use the same hard eligibility, the same independent rank verifier and the same guarded actions.
* Events are deduplicated per (experiment, session, event, frame) and owner-scoped.
* Data produced here is DEMO / SYNTHETIC: it is not evidence of preference, conversion or uplift.
"""
from __future__ import annotations

import hashlib
import math
from datetime import datetime, timezone
from typing import Any, Optional

EXPERIMENT_ID = "ab-personal-history-v0"
EVENTS = {"impression", "click", "like", "preference_confirmed", "shortlist", "swap_requested", "alternative_accepted",
          "original_kept", "proposal_created", "sandbox_confirmed", "session_completed", "session_abandoned"}
DDL = """
CREATE TABLE IF NOT EXISTS experiment_assignment (
  experiment_id TEXT NOT NULL, shopper_id TEXT NOT NULL, variant TEXT NOT NULL CHECK (variant IN ('A','B')),
  model_version TEXT NOT NULL, data_label TEXT NOT NULL, assigned_at TEXT NOT NULL,
  PRIMARY KEY (experiment_id, shopper_id));
CREATE TABLE IF NOT EXISTS experiment_event (
  experiment_id TEXT NOT NULL, owner TEXT NOT NULL, session_id TEXT NOT NULL, variant TEXT NOT NULL,
  event TEXT NOT NULL, frame_id TEXT NOT NULL DEFAULT '', model_version TEXT NOT NULL, at TEXT NOT NULL,
  UNIQUE (experiment_id, session_id, event, frame_id));
"""
MODEL = {"A": "global_popularity", "B": "personalized_v0"}


def bucket(shopper_id: str, experiment_id: str = EXPERIMENT_ID) -> str:
    h = int(hashlib.sha256(f"{experiment_id}:{shopper_id}".encode()).hexdigest()[:8], 16)
    return "A" if h % 2 == 0 else "B"


class Experiment:
    def __init__(self, app, experiment_id: str = EXPERIMENT_ID, data_label: str = "DEMO_SYNTHETIC"):
        self.app, self.eid, self.label = app, experiment_id, data_label
        self.app.repo.conn.executescript(DDL)
        self._chal = None

    def assign(self, shopper_id: str) -> str:
        r = self.app.repo.one("SELECT variant FROM experiment_assignment WHERE experiment_id=? AND shopper_id=?",
                              (self.eid, shopper_id))
        if r:
            return r["variant"]
        v = bucket(shopper_id, self.eid)
        with self.app.repo.tx() as c:
            c.execute("INSERT OR IGNORE INTO experiment_assignment VALUES (?,?,?,?,?,?)",
                      (self.eid, shopper_id, v, MODEL[v], self.label, datetime.now(timezone.utc).isoformat()))
        return self.assign(shopper_id)

    def _challenger(self):
        if self._chal is None:
            from framewise.rank.personalized import PersonalizedRanker
            ds = self.app.ds
            self._chal = PersonalizedRanker(ds.catalog, self.app.cfg).fit(ds.purchases, ds.shoppers)
        return self._chal

    def recommend(self, actor: str, sid: str) -> dict[str, Any]:
        """Arm-specific top-10 with the SAME eligibility + independent verifier. Owner-checked. No domain write."""
        from framewise.schemas import Restrictions
        from framewise.verify.rank import verify_top10
        s = self.app._state(actor, sid)
        if not s:
            return {"status": "BLOCK", "reasons": ["NOT_OWNER"]}
        v = self.assign(s["shopper_id"])
        r = Restrictions(locks=s["locks"], exclusions={k: list(x) for k, x in s["exclusions"].items()},
                         budget_max=s["budget"])
        from framewise.flags import enabled
        evs, fallback = [], None
        if v == "B" and not enabled("ENABLE_PERSONALIZATION"):
            fallback = "FEATURE_DISABLED:ENABLE_PERSONALIZATION"
        if v == "B" and fallback is None:
            try:
                res, ids, why, soft, evs = self._arm_b(actor, s, r)
            except Exception as exc:  # optional feature failed -> champion, recorded in the audit trace
                fallback = f"PERSONALIZATION_FAILED:{type(exc).__name__}"
        if v == "A" or fallback:
            res = self.app.models["global_popularity"].rank(s["band"], "x", r)
            soft, ids, why = None, list(res.frame_ids), {}
        if fallback:
            tr = self.app._tracer()
            with tr.step("ab_recommend_fallback", variant=v, fallback=fallback) as st_:
                st_.status = "FALLBACK"
                st_.out = {"served_model": "global_popularity", "reason": fallback}
            tr.flush()
        chk = verify_top10(ids, s["band"], r, self.app.snap)
        if not chk.passed:
            return {"status": "BLOCK", "reasons": ["VERIFIER_FAILED"] + chk.failures, "variant": v}
        for f in ids:
            self.log(actor, sid, "impression", f)
        return {"status": "OK", "variant": v, "model": MODEL[v], "frame_ids": ids,
                "underfill_reason": res.underfill_reason, "verifier": chk.model_dump(), "data_label": self.label,
                "budget_max_applied": r.budget_max, "soft_spending_range": soft,
                "feedback": why, "engagement_events": len(evs), "fallback": fallback,
                "served_model": "global_popularity" if (v == "A" or fallback) else MODEL[v]}

    def _arm_b(self, actor, s, r):
        """Arm B: personalised pool -> own-engagement rerank -> soft price order. May raise; caller falls back."""
        from datetime import datetime
        res = self._challenger().rank_for(s["shopper_id"], s["band"], r,
                                              preferred_width_mm=s.get("preferred_width_mm"))
        soft, ids, why = None, list(res.frame_ids), {}
        if True:  # in-session engagement feedback (own clicks/likes/shortlists) over a 50-frame ELIGIBLE pool
            from framewise.feedback import affinity, rerank
            pool = self._challenger().rank_for(s["shopper_id"], s["band"], r, top_k=50,
                                               preferred_width_mm=s.get("preferred_width_mm")).frame_ids
            evs = [(e["event"], e["frame_id"]) for e in self.app.repo.all(
                "SELECT event, frame_id FROM experiment_event WHERE experiment_id=? AND owner=? "
                "AND event IN ('click','like','shortlist')", (self.eid, actor))]
            cat = self.app.ds.catalog.set_index("frame_id")
            attrs_of = cat.loc[[f for f in pool if f in cat.index], ["shape", "colour", "material", "frame_type"]].to_dict("index")
            for _, f in evs:
                if f in cat.index and f not in attrs_of:
                    attrs_of[f] = cat.loc[f, ["shape", "colour", "material", "frame_type"]].to_dict()
            aff = affinity(evs, attrs_of)
            if aff:
                ids, why = rerank(list(pool), attrs_of, aff, k=len(res.frame_ids) or 10)
        if True:  # ONLY the personalised arm uses the inferred spending range: a stable reorder, never a filter
            from framewise.budget import past_prices, soft_price_order, suggested_range
            soft = suggested_range(past_prices(self.app.ds.purchases, self.app.ds.catalog, s["shopper_id"],
                                               datetime.fromisoformat(s["created_at"])))
            if soft:
                price_of = self.app.ds.catalog.set_index("frame_id")["price_inr"].to_dict()
                ids = soft_price_order(ids, price_of, soft)
        return res, ids, why, soft, evs

    def log(self, actor: str, sid: str, event: str, frame_id: str = "") -> bool:
        if event not in EVENTS:
            raise ValueError(f"unknown event {event}")
        s = self.app._state(actor, sid)
        if not s:
            return False  # cross-owner: nothing recorded
        v = self.assign(s["shopper_id"])
        with self.app.repo.tx() as c:
            cur = c.execute("INSERT OR IGNORE INTO experiment_event VALUES (?,?,?,?,?,?,?,?)",
                            (self.eid, actor, sid, v, event, frame_id, MODEL[v], datetime.now(timezone.utc).isoformat()))
        return cur.rowcount == 1

    def summary(self) -> dict[str, Any]:
        """User-level funnel per arm. Primary metric: completed journey = sandbox_confirmed per assigned shopper."""
        q = self.app.repo.all
        out: dict[str, Any] = {"experiment_id": self.eid, "data_label": self.label, "arms": {}}
        for v in ("A", "B"):
            n = q("SELECT COUNT(*) n FROM experiment_assignment WHERE experiment_id=? AND variant=?", (self.eid, v))[0]["n"]
            users = lambda ev: q("SELECT COUNT(DISTINCT owner) n FROM experiment_event WHERE experiment_id=? AND variant=? "
                                 "AND event=?", (self.eid, v, ev))[0]["n"]
            imp = q("SELECT COUNT(*) n FROM experiment_event WHERE experiment_id=? AND variant=? AND event='impression'",
                    (self.eid, v))[0]["n"]
            out["arms"][v] = {"model": MODEL[v], "assigned": n, "impressions": imp,
                              "users_clicked": users("click"), "users_shortlisted": users("shortlist"),
                              "users_completed": users("sandbox_confirmed")}
        a, b = out["arms"]["A"], out["arms"]["B"]
        out["primary"] = compare_rates(a["users_completed"], a["assigned"], b["users_completed"], b["assigned"])
        out["srm"] = srm(a["assigned"], b["assigned"])
        return out


def compare_rates(xa: int, na: int, xb: int, nb: int) -> dict[str, Any]:
    if na == 0 or nb == 0:
        return {"status": "NOT ENOUGH DATA"}
    pa, pb = xa / na, xb / nb
    se = math.sqrt(pa * (1 - pa) / na + pb * (1 - pb) / nb)
    d = pb - pa
    return {"rate_A": round(pa, 4), "rate_B": round(pb, 4), "diff_pp": round(100 * d, 2),
            "ci95_pp": [round(100 * (d - 1.96 * se), 2), round(100 * (d + 1.96 * se), 2)],
            "relative_uplift_pct": None if pa == 0 else round(100 * d / pa, 1),
            "valid_inference": min(na, nb) >= 100 and min(xa, xb, na - xa, nb - xb) >= 10,
            "note": "Wald CI; inference only valid with a pre-registered sample size and real traffic"}


def srm(na: int, nb: int) -> dict[str, Any]:
    n = na + nb
    if n == 0:
        return {"status": "NO ASSIGNMENTS"}
    chi = (na - n / 2) ** 2 / (n / 2) + (nb - n / 2) ** 2 / (n / 2)
    return {"chi2": round(chi, 3), "srm_flag_p_lt_0.001": chi > 10.83}
