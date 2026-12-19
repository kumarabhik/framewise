"""Scripted end-to-end journey through the real controller (no network, no LLM).

Fixture data: SYN00001 -> top10 -> catalogue-selection FW0001 + 4 locks -> verified alternative ->
sandbox try-on -> replay -> poisoned out-of-band attempt.
ODIN data (no shopper band in source): first shopper declares a band -> top10 -> alternatives for pick #1
-> sandbox try-on -> replay -> poisoned out-of-band attempt.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from framewise.config import Config
from framewise.data.adapter import load_dataset


def run_demo(data_dir: str, cfg: Config, db_path: str) -> dict[str, Any]:
    from framewise.app import Framewise
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    if Path(db_path).exists():
        Path(db_path).unlink()
    ds = load_dataset(data_dir, cfg)
    app = Framewise(ds, cfg, db_path)
    steps: list[dict[str, Any]] = []

    def log(step, r, **extra):
        steps.append({"step": step, "status": r.status.value, "reasons": r.reasons, "trace_id": r.trace_id, **extra})
        return r

    try:
        fixture_demo = "SYN00001" in set(ds.shoppers.shopper_id) and "FW0001" in set(ds.catalog.frame_id)
        a = "SYN00001" if fixture_demo else sorted(ds.shoppers.shopper_id)[0]
        sid = log("create_session", app.create_session(a, a)).data["session_id"]
        rev = 1
        if ds.shopper_band(a) is None:
            band = "medium" if "medium" in cfg.size_policy.bands else cfg.size_policy.bands[0]
            r = log("declare_size_band", app.update_preferences(a, sid, {"kind": "size_band", "value": band}, rev, True), band=band)
            rev = r.data.get("revision", rev)
        rec = log("recommend_frames", app.recommend_frames(a, sid))
        if rec.status.value != "OK":
            return {"shopper": a, "steps": steps}
        steps[-1]["top10"] = rec.data["frame_ids"]
        cat = ds.catalog.set_index("frame_id")
        if fixture_demo:
            orig, src = "FW0001", "catalogue"
            locks = {k: cat.loc[orig, k] for k in ("shape", "colour", "material", "frame_type")}
        else:
            orig, src = rec.data["frame_ids"][0], "snapshot"
            locks = {k: cat.loc[orig, k] for k in ("shape", "frame_type") if isinstance(cat.loc[orig, k], str)}
        alt = log("find_alternatives", app.find_alternatives(a, sid, orig, locks, selection_source=src),
                  original=orig, locks=locks)
        steps[-1].update(mode=alt.data.get("mode"), alternatives=alt.data.get("alternatives"),
                         abstain=alt.data.get("optical_abstain_reasons"))
        pick = alt.data["alternatives"][0]["frame_id"] if alt.data.get("alternatives") else orig
        p = log("propose_try_on", app.propose_try_on(a, sid, pick, snapshot_id=rec.data["snapshot_id"],
                                                     assessment_id=alt.data.get("assessment_id")), frame=pick)
        if p.status.value == "OK":
            c = log("confirm_try_on", app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"],
                                                         "demo-key-1", p.data["revision"]))
            steps[-1].update({k: c.data.get(k) for k in ("action_id", "action_status", "stock_status")})
            c2 = log("replay_same_key", app.confirm_try_on(a, sid, p.data["proposal_id"], p.data["confirmation_digest"],
                                                           "demo-key-1", p.data["revision"]))
            steps[-1]["replay"] = c2.data.get("replay")
        band = app.get_session(a, sid).data["band"]
        oob = ds.catalog[ds.catalog.size_band.notna() & (ds.catalog.size_band != band)].frame_id.iloc[0]
        log("poisoned_out_of_band", app.propose_try_on(a, sid, oob), frame=oob)
        return {"shopper": a, "dataset_mode": cfg.dataset_mode, "steps": steps,
                "pending_requests": app.repo.count("action_request"), "db": db_path}
    finally:
        app.close()
