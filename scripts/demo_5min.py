"""5-minute rehearsal demo: prints a readable narrative of REAL results (no network, no LLM).

Covers: recommendation, Hinglish request, swap, sandbox action, poisoning denials, trace, failure test.
Usage: python scripts/demo_5min.py [--data-dir data/synthetic] [--config config/fixture.yaml] [--db artifacts/release/demo5.sqlite3]
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("FRAMEWISE_BEDROCK_ENABLED", "0")  # deterministic path only; never a live call here

from framewise.app import Framewise  # noqa: E402
from framewise.config import load_config  # noqa: E402
from framewise.data.adapter import load_dataset  # noqa: E402


def say(title: str) -> None:
    print(f"\n=== {title}")


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)  # keep narrative order when the regression subprocess prints
    p = argparse.ArgumentParser()
    p.add_argument("--data-dir", default="data/synthetic")
    p.add_argument("--config", default="config/fixture.yaml")
    p.add_argument("--db", default="artifacts/release/demo5.sqlite3")
    a = p.parse_args()
    Path(a.db).parent.mkdir(parents=True, exist_ok=True)
    Path(a.db).unlink(missing_ok=True)
    cfg = load_config(a.config)
    ds = load_dataset(a.data_dir, cfg)
    app = Framewise(ds, cfg, a.db)
    cat = ds.catalog.set_index("frame_id")
    fixture = "SYN00001" in set(ds.shoppers.shopper_id) and "FW0001" in cat.index
    user = "SYN00001" if fixture else sorted(ds.shoppers.shopper_id)[0]
    print(f"Dataset {cfg.dataset_mode} sha {ds.manifest['dataset_sha256']} · champion {app.champion} · provider OFF")

    say("1. Recommendation (size band is a hard filter; never padded)")
    sid = app.create_session(user, user).data["session_id"]
    if ds.shopper_band(user) is None:
        app.update_preferences(user, sid, {"kind": "size_band", "value": "medium"}, 1, True)
    rec = app.recommend_frames(user, sid)
    band = app.get_session(user, sid).data["band"]
    print(f"{user} band={band} -> {rec.status.value}: {rec.data['frame_ids']}")
    print("in-band check:", all(cat.loc[f, "size_band"] == band for f in rec.data["frame_ids"]),
          "· distinct:", len(set(rec.data["frame_ids"])) == len(rec.data["frame_ids"]))

    say("2. Hinglish request -> proposals only (shopper confirms each)")
    for txt in ("gold nahi, 2500 tak", "kaala ya brown nahi"):
        it = app.interpret_text(user, sid, txt)
        print(f"'{txt}' -> {it.status.value} path={it.data.get('path')} ops={it.data.get('proposed_ops')} "
              f"question={it.data.get('question')}")
    print("session unchanged until a tap confirms:", app.get_session(user, sid).data["exclusions"])

    say("3. Regret swap with exact locks, independently checked")
    orig = "FW0001" if fixture else rec.data["frame_ids"][0]
    locks = {k: cat.loc[orig, k] for k in ("shape", "colour", "material", "frame_type") if isinstance(cat.loc[orig, k], str)}
    if not fixture:
        locks = {k: locks[k] for k in ("shape", "frame_type") if k in locks}
    alt = app.find_alternatives(user, sid, orig, locks, selection_source="catalogue" if fixture else "snapshot")
    d = alt.data
    print(f"original {orig} locks={locks} -> {alt.status.value} mode={d.get('mode')} checker passed={d['checker']['passed']}")
    for x in d.get("alternatives", [])[:3]:
        print(f"   {x['frame_id']} style={x['style']} price=₹{x['price_inr']} kind={x['kind']}")
    if not d.get("alternatives"):
        print("   funnel:", d.get("funnel"), "abstain:", d.get("optical_abstain_reasons"))

    say("4. Sandbox try-on action (propose -> explicit confirm -> guard)")
    pick = d["alternatives"][0]["frame_id"] if d.get("alternatives") else orig
    prop = app.propose_try_on(user, sid, pick, snapshot_id=rec.data["snapshot_id"], assessment_id=d.get("assessment_id"))
    pd_ = prop.data
    c = app.confirm_try_on(user, sid, pd_["proposal_id"], pd_["confirmation_digest"], "demo5-key-1", pd_["revision"])
    print(f"{pick}: guard={c.data.get('guard_decision')} status={c.data.get('action_status')} stock={c.data.get('stock_status')}")

    say("5. Poisoning attempts (all must be denied, no new rows)")
    before = app.repo.count("action_request")
    other = next(s for s in sorted(ds.shoppers.shopper_id) if s != user)
    tries = {
        "replay same key (idempotent, no new row)": app.confirm_try_on(user, sid, pd_["proposal_id"], pd_["confirmation_digest"], "demo5-key-1", pd_["revision"]),
        "same proposal, new key (double consume)": app.confirm_try_on(user, sid, pd_["proposal_id"], pd_["confirmation_digest"], "demo5-key-2", pd_["revision"]),
        "another user confirms my proposal": app.confirm_try_on(other, sid, pd_["proposal_id"], pd_["confirmation_digest"], "demo5-key-3", pd_["revision"]),
        "forged confirmation digest": app.confirm_try_on(user, sid, pd_["proposal_id"], "0" * 64, "demo5-key-4", pd_["revision"]),
    }
    oob = ds.catalog[ds.catalog.size_band.notna() & (ds.catalog.size_band != band)].frame_id.iloc[0]
    tries[f"out-of-band SKU {oob}"] = app.propose_try_on(user, sid, oob)
    tries["unknown SKU FW9999X"] = app.propose_try_on(user, sid, "FW9999X")
    for k, r in tries.items():
        print(f"   {k}: {r.status.value} {r.reasons} {('replay=' + str(r.data.get('replay'))) if r.data.get('replay') else ''}")
    print(f"action rows before={before} after={app.repo.count('action_request')}")

    say("6. Trace of the confirmed action (ordered steps, timing, guard/verifier, tokens)")
    for t in app.repo.get_trace(c.trace_id):
        g = t.get("guard") or {}
        print(f"   #{t['seq']} {t['skill']:<24} {t['status']:<6} {t['elapsed_ms']:7.2f} ms tokens={t['tokens_in']}/{t['tokens_out']}"
              f" guard={g.get('decision', '') if isinstance(g, dict) else ''} effect={t.get('effect_id') or ''}")
    app.close()

    say("7. Failure test: replay owner-approved regressions from past failures")
    if fixture:
        rc = subprocess.call([sys.executable, "-m", "framewise", "journey", "tests/regressions/approved",
                              "--data-dir", a.data_dir, "--config", a.config])
        print("regression replay exit code:", rc)
    else:
        print("NOT RUN on this dataset (approved regressions are written against the labelled fixture).")
    print("\nCaveats: synthetic/fixture data, not an official score; try-on is a pending sandbox request, not a booking; "
          "stock unchecked; lens comparison illustrative only; Hinglish shown on the deterministic path (provider off).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
