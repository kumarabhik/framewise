"""A/B DEMO mode (off by default; never the official path).

A = global popularity (champion). B = personalized_v0 (live serving: popularity + the shopper's own observed purchases, all of which are in the past;
offline evaluation uses history_before(split) only; see D32).
* Stable assignment: sha256(experiment_id + shopper_id) -> A/B 50:50; persisted (first assignment wins).
* Both arms use the same hard eligibility, the same independent rank verifier and the same guarded actions.
* Events are deduplicated per (experiment, session, event, frame) and owner-scoped. Each event records the model that
  actually SERVED the list (champion on fallback). Feedback (click/like/dislike/shortlist) is accepted only for frames
  shown to this session; like and dislike on the same frame are mutually exclusive (latest wins).
* Data produced here is DEMO / SYNTHETIC: it is not evidence of preference, conversion or uplift.
"""
from __future__ import annotations

import hashlib
import math
from datetime import datetime, timezone
from typing import Any, Optional

EXPERIMENT_ID = "ab-personal-history-v0"
EVENTS = {"impression", "click", "like", "dislike", "preference_confirmed", "shortlist", "swap_requested", "alternative_accepted",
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
FEEDBACK_EVENTS = {"click", "like", "dislike", "shortlist"}
SESSION_LEARNERS = ("additive", "pairwise")       # L1: pairwise logistic learner (framewise.learning.pairwise)


def bucket(shopper_id: str, experiment_id: str = EXPERIMENT_ID) -> str:
    h = int(hashlib.sha256(f"{experiment_id}:{shopper_id}".encode()).hexdigest()[:8], 16)
    return "A" if h % 2 == 0 else "B"


class Experiment:
    def __init__(self, app, experiment_id: str = EXPERIMENT_ID, data_label: str = "DEMO_SYNTHETIC",
                 session_learner: str = "additive"):
        if session_learner not in SESSION_LEARNERS:
            raise ValueError(f"session_learner must be one of {SESSION_LEARNERS}")
        self.app, self.eid, self.label = app, experiment_id, data_label
        self.session_learner = session_learner          # arm B session view only; default unchanged (additive)
        self.app.repo.conn.executescript(DDL)
        self._chal = None
        self._enc = None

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
            # past-only: never let the demo arm see test-split (post-cutoff) purchases
            self._chal = PersonalizedRanker(ds.catalog, self.app.cfg).fit(ds.history_before("test"), ds.shoppers)
        return self._chal

    def recommend(self, actor: str, sid: str) -> dict[str, Any]:
        """Arm-specific top-10 with the SAME eligibility + independent verifier. Owner-checked. No domain write."""
        from framewise.schemas import Restrictions
        from framewise.verify.rank import verify_top10
        s = self.app._state(actor, sid)
        if not s:
            return {"status": "BLOCK", "reasons": ["NOT_OWNER"]}
        v = self.assign(s["shopper_id"])
        s = dict(s, session_id=sid)
        r = Restrictions(locks=s["locks"], exclusions={k: list(x) for k, x in s["exclusions"].items()},
                         allows={k: list(x) for k, x in s.get("allows", {}).items()},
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
        served = "global_popularity" if (v == "A" or fallback) else MODEL[v]
        for f in ids:
            self.log(actor, sid, "impression", f, served_model=served)
        s["session_id"] = sid
        try:
            reasons = self._explain(s, r, ids, v if not fallback else "A", why, soft)
        except Exception:  # noqa: BLE001  explanations are optional; never block a verified list
            reasons = {}
        snapshot_id = self._persist_snapshot(s, ids, served, chk, reasons)
        return {"status": "OK", "variant": v, "model": MODEL[v], "frame_ids": ids, "snapshot_id": snapshot_id,
                "reasons": reasons,
                "underfill_reason": res.underfill_reason, "verifier": chk.model_dump(), "data_label": self.label,
                "budget_max_applied": r.budget_max, "soft_spending_range": soft,
                "feedback": why, "engagement_events": len(evs), "fallback": fallback,
                "served_model": "global_popularity" if (v == "A" or fallback) else MODEL[v]}

    def _arm_b(self, actor, s, r):
        """Arm B: 60% popularity + 25% past-purchase attributes + 15% live likes/dislikes (redistributed when
        missing) over the same eligible set, then the soft price order. May raise; caller falls back."""
        from datetime import datetime
        from framewise.feedback import session_rank
        chal = self._challenger()
        evs = [(e["event"], e["frame_id"]) for e in self.app.repo.all(
            "SELECT event, frame_id FROM experiment_event WHERE experiment_id=? AND owner=? AND session_id=? "
            "AND event IN ('click','like','shortlist','dislike')", (self.eid, actor, s["session_id"]))]
        cat = self.app.ds.catalog.set_index("frame_id")
        attrs_of = cat[["shape", "colour", "material", "frame_type"]].to_dict("index")
        session_fn = None
        if self.session_learner == "pairwise":  # L1: learn from explicit comparisons among frames SHOWN here
            from framewise.learning.features import FrameEncoder
            from framewise.learning.pairwise import PairwiseLearner, pairs_from_events
            if self._enc is None:
                self._enc = FrameEncoder.fit(self.app.ds.catalog)
            shown = [e["frame_id"] for e in self.app.repo.all(
                "SELECT frame_id FROM experiment_event WHERE experiment_id=? AND owner=? AND session_id=? "
                "AND event='impression' ORDER BY rowid", (self.eid, actor, s["session_id"]))]
            session_fn = PairwiseLearner(self._enc).fit_pairs(
                pairs_from_events(evs, list(dict.fromkeys(shown)))).scores
        ids, why, comps = session_rank(chal, s["shopper_id"], s["band"], r, evs, attrs_of,
                                       top_k=self.app.cfg.scoring.top_k, session_fn=session_fn)
        res = chal.rank_for(s["shopper_id"], s["band"], r, top_k=self.app.cfg.scoring.top_k)  # underfill reason
        from framewise.budget import past_prices, soft_price_order, suggested_range
        soft = suggested_range(past_prices(self.app.ds.purchases, self.app.ds.catalog, s["shopper_id"],
                                           datetime.fromisoformat(s["created_at"])))
        if soft:
            price_of = cat["price_inr"].to_dict()
            ids = soft_price_order(ids, price_of, soft)
        for f in why:
            why[f]["components"] = comps
        return res, ids, why, soft, evs

    def _explain(self, s, r, ids, v, why, soft) -> dict[str, list[str]]:
        """Deterministic reasons from real data only (no confidence scores)."""
        from framewise.flags import enabled
        if not enabled("ENABLE_EXPLANATIONS"):
            return {}
        cat = self.app.ds.catalog.set_index("frame_id")
        hist = (self._challenger().hist_attrs.get(str(s["shopper_id"])) or {}) if v == "B" else {}
        out = {}
        for f in ids:
            row = cat.loc[f]
            rs = [f"In your frame size ({s['band']})"]
            if r.budget_max:
                rs.append(f"Rs {row['price_inr']:,.0f} is within your budget of Rs {r.budget_max:,.0f}")
            if r.exclusions:
                rs.append("Avoids what you excluded: " + "; ".join(f"{k} {', '.join(x)}" for k, x in r.exclusions.items()))
            n = self.app.counts.get(f, 0)
            rs.append(f"Bought {n} time(s) before by other shoppers" if n else "No past purchases (ranked after bought frames)")
            if hist:
                m = [f"{k}={row[k]}" for k in ("shape", "colour", "material", "frame_type") if hist.get(k, {}).get(row[k], 0) > 0]
                if m:
                    rs.append("Like frames you bought before: " + ", ".join(m))
            w = why.get(f) or {}
            if w.get("liked"):
                rs.append("Shares what you liked this session: " + ", ".join(w["liked"]))
            if w.get("disliked"):
                rs.append("Note: shares what you disliked: " + ", ".join(w["disliked"]))
            if soft and soft["low"] <= float(row["price_inr"]) <= soft["high"]:
                rs.append(f"In your usual price range (Rs {soft['low']:,.0f}-{soft['high']:,.0f})")
            out[f] = rs
        return out

    def _persist_snapshot(self, s, ids, model, chk, reasons) -> Optional[str]:
        """Owner/session-scoped snapshot in the SAME table the guard already checks, so both arms reach try-on
        through the unchanged guard (band, revision, offered-SKU and frame checks all still apply)."""
        from framewise.flags import enabled
        if not enabled("ENABLE_AB_ACTIONS") or not ids:
            return None
        from framewise.repository import dumps, new_id, now
        snap_id = new_id("sn")
        with self.app.repo.tx() as c:
            self.app.repo.insert(c, "recommendation_snapshot", {
                "snapshot_id": snap_id, "session_id": s["session_id"], "revision": s["revision"],
                "catalog_version": self.app.catalog_version, "model": f"ab:{self.eid}:{model}",
                "policy": self.app.cfg.size_policy.version or "", "band": s["band"], "frame_ids": dumps(ids),
                "reasons": dumps(reasons), "verifier": dumps(chk.model_dump()), "created_at": now()})
        return snap_id

    def log(self, actor: str, sid: str, event: str, frame_id: str = "", served_model: Optional[str] = None) -> bool:
        if event not in EVENTS:
            raise ValueError(f"unknown event {event}")
        s = self.app._state(actor, sid)
        if not s:
            return False  # cross-owner: nothing recorded
        v = self.assign(s["shopper_id"])
        with self.app.repo.tx() as c:
            if event in FEEDBACK_EVENTS and not c.execute(
                    "SELECT 1 FROM experiment_event WHERE experiment_id=? AND session_id=? AND event='impression' "
                    "AND frame_id=?", (self.eid, sid, frame_id)).fetchone():
                return False  # feedback only for frames this session was actually shown (QA F6)
            if served_model is None:  # attribute to the model that served this frame's latest impression (QA F2)
                row = c.execute("SELECT model_version FROM experiment_event WHERE experiment_id=? AND session_id=? "
                                "AND event='impression' AND frame_id=? ORDER BY rowid DESC LIMIT 1",
                                (self.eid, sid, frame_id)).fetchone()
                served_model = row[0] if row else MODEL[v]
            if event in ("like", "dislike"):  # mutually exclusive opinions: latest wins
                c.execute("DELETE FROM experiment_event WHERE experiment_id=? AND session_id=? AND frame_id=? AND event=?",
                          (self.eid, sid, frame_id, "dislike" if event == "like" else "like"))
            cur = c.execute("INSERT OR IGNORE INTO experiment_event VALUES (?,?,?,?,?,?,?,?)",
                            (self.eid, actor, sid, v, event, frame_id, served_model,
                             datetime.now(timezone.utc).isoformat()))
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
