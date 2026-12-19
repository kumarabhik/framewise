"""Streamlit one-screen journey. UI never computes eligibility or approves actions: it only calls skills.

Run: python -m framewise ui --data-dir data/odin --config config/odin.yaml
"""
from __future__ import annotations

import argparse
import sys
import uuid

import pandas as pd
import streamlit as st

from framewise.config import load_config
from framewise.data.adapter import load_dataset
from framewise.schemas import LOCK_KEYS
from framewise.ui_text import DATA_DICTIONARY, explain_no_match, plain


def _args():
    p = argparse.ArgumentParser()
    p.add_argument("--data-dir", default="data/synthetic")
    p.add_argument("--config", default="config/fixture.yaml")
    p.add_argument("--db", default="artifacts/ui.sqlite3")
    return p.parse_known_args(sys.argv[1:])[0]


@st.cache_resource
def _app(data_dir: str, config: str, db: str):
    from framewise.app import Framewise
    cfg = load_config(config)
    return Framewise(load_dataset(data_dir, cfg), cfg, db)


def outline_svg(frames: list[dict], scale: float = 2.2) -> str:
    """Paired same-scale ILLUSTRATIVE outlines from A (lens width), DBL (bridge) and total width only.
    Lens height is not in the data: a fixed 0.8·A height is drawn and labelled as an assumption."""
    W = int(max(f["width"] for f in frames) * scale) + 20
    H = int(max(f["A"] for f in frames) * 0.8 * scale) + 40
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * len(frames)}" height="{H}" '
             f'font-family="sans-serif" font-size="11">']
    for i, f in enumerate(frames):
        ox, A, D, w = i * W + 10, f["A"] * scale, f["DBL"] * scale, f["width"] * scale
        lh, cx = A * 0.8, ox + w / 2
        for x in (cx - D / 2 - A, cx + D / 2):
            parts.append(f'<rect x="{x:.1f}" y="20" width="{A:.1f}" height="{lh:.1f}" rx="{A * .25:.1f}" '
                         f'fill="none" stroke="#333" stroke-width="2"/>')
        parts.append(f'<line x1="{ox:.1f}" y1="14" x2="{ox + w:.1f}" y2="14" stroke="#999"/>')
        parts.append(f'<text x="{ox:.1f}" y="{H - 4}">{f["id"]}: A {f["A"]:g} · DBL {f["DBL"]:g} · width {f["width"]:g} mm</text>')
    parts.append("</svg>")
    return "".join(parts)


STEPS = ["Start", "Your size & style", "Top picks", "Tap & compare", "Try-on request"]


def _stepper(current: int) -> None:
    """Guided progress bar: current is 1-based."""
    cols = st.columns(len(STEPS))
    for i, (c, name) in enumerate(zip(cols, STEPS), start=1):
        mark = "✅" if i < current else ("👉" if i == current else "⚪")
        c.markdown(f"{mark} **{i}. {name}**" if i == current else f"{mark} {i}. {name}")
    st.progress((current - 1) / (len(STEPS) - 1))


def _trace_table(trace_id):
    rows = []
    for t in app.repo.get_trace(trace_id) if trace_id else []:
        g, v = t.get("guard") or {}, t.get("verifier") or {}
        rows.append({"step": t["skill"], "result": t["status"], "time (ms)": round(t["elapsed_ms"], 1),
                     "checker": ("PASS" if v.get("passed") else "FAIL") if isinstance(v, dict) and "passed" in v else "",
                     "guard": g.get("decision", "") if isinstance(g, dict) else "",
                     "AI tokens": (t["tokens_in"] or 0) + (t["tokens_out"] or 0)})
    return pd.DataFrame(rows)


def _show(r, ok_msg=None):
    msg = "\n".join(f"- {plain(x)}" for x in r.reasons) if r.reasons else ""
    if r.status.value == "OK":
        if ok_msg:
            st.success(ok_msg)
    elif r.status.value in ("ASK", "REVIEW", "NO_MATCH"):
        title = {"ASK": "We need a bit more information", "REVIEW": "Sent for human review",
                 "NO_MATCH": "No alternative found"}[r.status.value]
        st.warning(f"**{title}**\n{msg}")
    else:
        st.error(f"**Couldn't do that**\n{msg}")
    if r.trace_id:
        with st.expander("How we got this (audit trail)"):
            df = _trace_table(r.trace_id)
            st.dataframe(df, hide_index=True, width="stretch") if len(df) else st.caption("No steps recorded.")
            st.caption("Each row is one checked step. Checker = independent verifier; guard = safety gate before any save.")


def _save(r, ok_msg):
    """Saving a preference bumps the session revision, so older picks/alternatives/proposals become stale.
    Clear them and guide the shopper back to step 3 instead of letting the guard reject them later."""
    _show(r, ok_msg)
    if r.status.value == "OK" and any(S.get(k) for k in ("rec", "alt", "prop")):
        S["rec"] = S["alt"] = S["prop"] = None
        st.info("Your preferences changed, so your earlier picks were cleared. Press **Recommend** in step 3 to refresh them.")


a = _args()
app = _app(a.data_dir, a.config, a.db)
ds, cfg = app.ds, app.cfg
S = st.session_state
st.set_page_config(page_title="Framewise", layout="wide")
st.title("Framewise — size-eligible picks, verified swaps, guarded try-on")
st.caption(f"Data: **{cfg.dataset_mode}** (synthetic test data, not real customers) · ranking model: {app.champion} · "
           "taps and buttons never call an AI model.")
with st.expander("📖 What does each column in the dataset mean?"):
    for title, cols in DATA_DICTIONARY.items():
        st.markdown(f"**{title}**")
        st.dataframe(pd.DataFrame([{"column": k, "meaning": v} for k, v in cols.items()]), hide_index=True, width="stretch")

with st.sidebar:
    st.header("Step 1 · Who is shopping?")
    st.caption("Pick a synthetic shopper (has purchase history and a prescription on file) or a brand-new guest, then press Start.")
    ids = sorted(ds.shoppers.shopper_id)
    default = ["SYN00001"] if "SYN00001" in ids else []
    choice = st.selectbox("Synthetic shopper (or guest)", default + ["GUEST (new shopper)"] + ids[:200])
    if st.button("Start session"):
        actor = f"GUEST_{uuid.uuid4().hex[:6]}" if choice.startswith("GUEST") else choice
        r = app.create_session(actor, actor)
        S.update(actor=actor, sid=r.data.get("session_id"), rec=None, alt=None, prop=None)
        _show(r, f"Session started for {actor}")

if S.get("forgot_msg"):
    st.success(S.pop("forgot_msg"))
if not S.get("sid"):
    _stepper(1)
    st.info("👈 **Step 1:** choose a shopper in the left sidebar and press **Start session**.")
    st.stop()

actor, sid = S["actor"], S["sid"]
with st.sidebar:
    with st.expander("🔒 Privacy · forget my data"):
        st.caption("Two steps, like a try-on: first see exactly what would be deleted, then confirm. "
                   "Only your own data can be selected.")
        if st.button("Show what would be deleted"):
            S["forget"] = app.propose_forget(actor)
        fp = S.get("forget")
        if fp is not None:
            _show(fp)
            if fp.status.value == "OK":
                st.markdown("\n".join(f"- {x}" for x in fp.data["summary"]))
                if st.button("I confirm: permanently forget my data", type="primary"):
                    key = S.setdefault("idem", {}).setdefault(fp.data["request_id"], uuid.uuid4().hex)
                    fc = app.confirm_forget(actor, fp.data["request_id"], fp.data["confirmation_digest"], key)
                    if fc.status.value == "OK":
                        for k in ("sid", "rec", "alt", "prop", "forget", "ab_rec", "ab_prop"):
                            S[k] = None
                        n_del = sum(v for k, v in fc.data["counts"].items() if k not in ("guard_decision", "trace_step_fields"))
                        S["forgot_msg"] = f"Done. Deleted your stored data ({n_del} rows); audit records were anonymised."
                        st.rerun()
                    _show(fc)
if not S.get("sid"):
    st.stop()
sess = app.get_session(actor, sid).data
_stepper(5 if S.get("prop") else 4 if S.get("alt") else 3 if S.get("rec") else 2)
_header = st.empty()  # re-rendered after step 2 so a save made in this run shows immediately


def _render_header(se):
    excl = ", ".join(f"{k}: {', '.join(v)}" for k, v in (se["exclusions"] or {}).items()) if isinstance(se["exclusions"], dict) else (se["exclusions"] or "none")
    bc = se.get("budget_context") or {}
    with _header.container():
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Shopper", actor)
        m2.metric("Frame size", se["band"] or "not set")
        m3.metric("Budget", bc.get("display") or (f"₹{float(se['budget']):,.0f}" if se["budget"] else "Not specified"))
        m4.metric("Prescription on file", "yes" if se["rx_on_file"] else "no")
        st.caption(f"Excluding: {excl or 'nothing'} · locked features: {se['locks'] or 'none'}")


_render_header(sess)
_bc = sess.get("budget_context") or {}

st.header("Step 2 · Tell us your size and style")
st.caption("Everything here is optional except frame size. Each button saves one preference; you can come back any time.")

c1, c2, c3 = st.columns(3)
with c1:
    _bands = list(cfg.size_policy.bands)
    band = st.selectbox("Frame size (declared)", _bands,
                        index=_bands.index(sess["band"]) if sess["band"] in _bands else None,
                        placeholder="Choose your frame size", key=f"band_{sid}_{sess['revision']}")
    if st.button("Set my frame size") and band:
        _save(app.update_preferences(actor, sid, {"kind": "size_band", "value": band}, sess["revision"], True), "Size saved")
with c2:
    excl_attr = st.selectbox("Exclude attribute", LOCK_KEYS)
    excl_val = st.text_input("value to exclude (e.g. gold)")
    if st.button("Add exclusion") and excl_val:
        _save(app.update_preferences(actor, sid, {"kind": "exclude", "attribute": excl_attr, "value": excl_val},
                                     sess["revision"], True), "Exclusion saved")
with c3:
    _dec, _sug = _bc.get("declared"), _bc.get("suggested")
    _prefill = sess["budget"] or (_dec or {}).get("value") or (_sug or {}).get("suggested_cap") or 0
    if sess["budget"]:
        st.caption(f"Applied: ₹{float(sess['budget']):,.0f} ({plain('BUDGET_' + (sess.get('budget_source') or 'confirmed_this_session').upper())})")
    elif _dec:
        st.caption(f"On file: ₹{_dec['value']:,.0f}. {plain('BUDGET_DECLARED_UNCONFIRMED')}")
    elif _sug:
        st.caption(f"Suggestion: you usually bought frames around ₹{_sug['low']:,.0f}–₹{_sug['high']:,.0f} "
                   f"({_sug['n']} earlier purchase(s)). {plain('BUDGET_SUGGESTED_SOFT')}")
    else:
        st.caption("Budget: Not specified. No price filter is applied until you set one.")
    budget = st.number_input("Budget ₹ (max)", min_value=0, value=int(_prefill), step=100,
                             key=f"budget_{sid}_{sess['revision']}")
    if st.button("Set budget") and budget > 0:
        _save(app.update_preferences(actor, sid, {"kind": "budget", "value": budget}, sess["revision"], True), "Budget saved")
    if sess["budget"] and st.button("Remove budget"):
        _save(app.update_preferences(actor, sid, {"kind": "clear_budget"}, sess["revision"], True), "Budget removed")

with st.expander("💬 Or describe what you want in words: we suggest, you confirm each one"):
    txt = st.text_input("e.g. 'kaala ya brown nahi, under 2500' or 'no gold, round metal'")
    if st.button("Interpret") and txt:
        S["interp"] = app.interpret_text(actor, sid, txt)
    it = S.get("interp")
    if it is not None:
        _show(it)
        if it.data.get("question"):
            st.info(f"Question for you: {it.data['question']}")
        if it.data.get("proposed_ops"):
            st.caption("We understood the following. Tap each one you want to save:")
        for j, op in enumerate(it.data.get("proposed_ops", [])):
            label = f"{op['kind']} {op.get('attribute') or ''} {op['value']}".replace("  ", " ")
            if st.button(f"Confirm: {label}", key=f"chip_{it.trace_id}_{j}"):  # deterministic; no LLM on taps
                _save(app.update_preferences(actor, sid, op, app.get_session(actor, sid).data["revision"], True),
                      f"Saved: {label}")
    st.caption("A preferred width lets us suggest a frame closer to that width when nothing cheaper exists.")
    pw = st.number_input("Preferred frame width (mm, optional, within your band)", min_value=0, max_value=170, value=0)
    if st.button("Save preferred width") and pw:
        _save(app.update_preferences(actor, sid, {"kind": "preferred_width", "value": str(pw)}, sess["revision"], True),
              "Preferred width saved")

with st.sidebar:
    from framewise.flags import enabled as _flag
    S["ab"] = _flag("ENABLE_AB_TESTING") and st.toggle("A/B demo mode (DEMO data, off by default)", value=S.get("ab", False))
if S.get("ab"):
    from framewise.experiment import Experiment
    exp = S.setdefault("exp", Experiment(app))
    with st.expander("A/B demo: your experiment arm (DEMO/SYNTHETIC — not evidence of preference or uplift)", expanded=True):
        if st.button("Show my arm's recommendations"):
            S["ab_rec"] = exp.recommend(actor, sid)
        ar = S.get("ab_rec")
        if ar:
            if ar["status"] != "OK":
                st.error(f"{ar['status']}: {ar.get('reasons')}")
            else:
                arm_txt = {"A": "A: what most shoppers buy (global popularity, the current champion)",
                           "B": "B: personalised (your purchase history + what you click / like / shortlist now)"}
                st.markdown(f"You were randomly assigned to **arm {arm_txt[ar['variant']]}**. "
                            f"Independent checker: {'passed ✅' if ar['verifier']['passed'] else 'failed ❌'}. "
                            "Both arms use the same size, budget and exclusion filters and the same safety checks.")
                if ar.get("fallback"):
                    st.info(f"Personalisation unavailable ({ar['fallback']}), so you are seeing global popularity. "
                            "This fallback is recorded in the audit trail.")
                cat_ = ds.catalog.set_index("frame_id")
                fb = ar.get("feedback") or {}
                rows = [{"rank": i + 1, "frame": f, **{k: cat_.loc[f, k] for k in ("shape", "colour", "material", "frame_type")},
                         "price ₹": cat_.loc[f, "price_inr"],
                         **({"in your usual price range": "✓" if soft["low"] <= float(cat_.loc[f, "price_inr"]) <= soft["high"] else ""}
                            if (soft := ar.get("soft_spending_range")) else {}),
                         **({"score": fb[f]["score"], "popularity": fb[f].get("pop"), "your history": fb[f].get("history", "—"),
                             "this session": fb[f].get("session", "—")} if f in fb else {}),
                         "why recommended": " · ".join((ar.get("reasons") or {}).get(f, []))}
                        for i, f in enumerate(ar["frame_ids"])]
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
                if ar["variant"] == "B":
                    if ar.get("soft_spending_range"):
                        r_ = ar["soft_spending_range"]
                        st.caption(f"Order: frames in your usual price range (₹{r_['low']:,.0f}–₹{r_['high']:,.0f}, from "
                                   f"{r_['n']} earlier purchases) come first, then by score. This only reorders; nothing is filtered out.")
                    st.caption(f"{ar.get('engagement_events', 0)} like/dislike/click/shortlist event(s) this session. Score = 60% popularity "
                               "+ 25% your past purchases + 15% this session's likes (+) and dislikes (−); missing parts are "
                               "re-weighted. Demo weights, not learned from real traffic.")
                pick = st.selectbox("Frame", ar["frame_ids"], key="ab_pick")
                c1, c2, c3, c4 = st.columns(4)
                for col, label, ev in ((c1, "👀 Click / view", "click"), (c2, "❤️ Like", "like"), (c3, "👎 Dislike", "dislike"),
                                       (c4, "📌 Add to shortlist", "shortlist")):
                    if col.button(label):
                        exp.log(actor, sid, ev, pick)
                        S["ab_rec"] = exp.recommend(actor, sid)  # arm B re-scores immediately; arm A is unchanged
                        st.rerun()
                if ar.get("snapshot_id"):
                    if st.button("Propose try-on for this frame (same guard as the main list)"):
                        S["ab_prop"] = app.propose_try_on(actor, sid, pick, snapshot_id=ar["snapshot_id"])
                    abp = S.get("ab_prop")
                    if abp is not None:
                        _show(abp)
                        if abp.status.value == "OK":
                            st.info(abp.data["summary"])
                            if st.button("I confirm this A/B try-on request"):
                                key = S.setdefault("idem", {}).setdefault(abp.data["proposal_id"], uuid.uuid4().hex)
                                c = app.confirm_try_on(actor, sid, abp.data["proposal_id"], abp.data["confirmation_digest"],
                                                       key, abp.data["revision"])
                                _show(c, f"Done. Safety check: {c.data.get('guard_decision')}. Status: "
                                         f"{str(c.data.get('action_status')).replace('_', ' ').lower()}")
                                if c.status.value == "OK":
                                    exp.log(actor, sid, "sandbox_confirmed", pick)
        if st.checkbox("Preview A vs B side by side (read-only explanation, NOT an A/B observation)"):
            g = app.models["global_popularity"].rank(sess["band"], "x").frame_ids
            b = exp._challenger().rank_for(sess.get("shopper_id") or actor, sess["band"]).frame_ids
            st.dataframe(pd.DataFrame({"A: global popularity": g + [""] * (10 - len(g)),
                                       "B: personal history": b + [""] * (10 - len(b))}), hide_index=True)
        sm = exp.summary()
        st.markdown("**Experiment counts so far (demo data)**")
        st.dataframe(pd.DataFrame([{"arm": v, "model": a["model"], "shoppers assigned": a["assigned"],
                                    "impressions": a["impressions"], "shoppers who clicked": a["users_clicked"],
                                    "shoppers who shortlisted": a["users_shortlisted"],
                                    "shoppers who confirmed try-on": a["users_completed"]}
                                   for v, a in sm["arms"].items()]), hide_index=True, width="stretch")
        pr = sm["primary"]
        if "rate_A" in pr:
            st.caption(f"Try-on rate A {pr['rate_A']:.1%} vs B {pr['rate_B']:.1%} (difference {pr['diff_pp']:+.2f} pp, "
                       f"95% CI {pr['ci95_pp'][0]:+.2f} to {pr['ci95_pp'][1]:+.2f}). "
                       + ("Sample is big enough to read." if pr["valid_inference"] else
                          "Too few shoppers to draw any conclusion."))
        else:
            st.caption("Not enough data to compare the arms yet.")

_render_header(app.get_session(actor, sid).data)  # reflect any preference saved above in this run

st.header("Step 3 · Your top picks")
st.caption("Up to 10 frames in your size, ranked by how popular they have been, after applying your budget and exclusions. "
           "We never pad the list with frames that don't fit.")
if st.button("Recommend", type="primary"):
    S["rec"] = app.recommend_frames(actor, sid)
    S["alt"] = S["prop"] = None
    S["rec_is_search"] = False
from framewise.flags import enabled as _flag_on
if _flag_on("ENABLE_AI_SEARCH"):
    with st.expander("🔎 AI search — or describe what you want in your own words", expanded=bool(S.get("rec_is_search"))):
        st.caption("Examples: *gold nahi, 2500 tak* · *round metal under 2k* · *something sleek for office* · "
                   "*retro vintage look*. Words we understand exactly become filters **for this search only**; vague "
                   "style words only reorder frames by meaning (a small model running on this computer). Your size, "
                   "saved budget and exclusions are always kept. Unclear or contradictory text gets a question back, "
                   "not a guess.")
        q = st.text_input("Describe the frames you want", key="ai_q", max_chars=200)
        if st.button("AI search"):
            with st.spinner("Searching (the first search loads the local model, a few seconds)…"):
                S["rec"] = app.ai_search(actor, sid, q)
            S["rec_is_search"] = True
            S["alt"] = S["prop"] = None
rec = S.get("rec")
if rec is not None:
    _show(rec)
    if rec.data.get("interpret") is not None:  # AI search result: show what was understood and how
        it_ = rec.data["interpret"]
        if rec.status.value == "ASK" and rec.data.get("question"):
            st.info("❓ " + rec.data["question"])
        if rec.data.get("filters_applied"):
            st.markdown("**Filters understood (this search only):** " + ", ".join(
                f"{o['kind']} {o.get('attribute') or ''} {o['value']}".replace("  ", " ") for o in rec.data["filters_applied"]))
        if rec.data.get("note"):
            st.caption(rec.data["note"])
        if rec.data.get("ignored_words"):
            st.caption("Not used (we have no data for it): " + ", ".join(rec.data["ignored_words"]))
        st.caption(f"Understood by: {it_.get('path')} ({it_.get('provider_outcome')}) · ranking: "
                   f"{rec.data.get('backend', '—')} on this computer · catalogue rows are never sent to an AI provider.")
    if rec.status.value == "OK":
        st.success(f"{len(rec.data['frame_ids'])} frame(s) found.")
        cat = ds.catalog.set_index("frame_id")
        rows = [{"rank": i + 1, "frame_id": f, **{k: cat.loc[f, k] for k in ("shape", "colour", "material", "frame_type", "size_band")},
                 "price ₹ (frame only)": cat.loc[f, "price_inr"], "why": " · ".join(rec.data["reasons"][f]), "stock": "not checked"}
                for i, f in enumerate(rec.data["frame_ids"])]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if rec.data.get("underfill_reason"):
            st.warning(rec.data["underfill_reason"] + " — not padded.")

        st.header("Step 4 · Tap what you love, then compare")
        st.caption("Pick your favourite and tick the features you won't give up. We look for an alternative that keeps "
                   "every locked feature, then check it independently. Your favourite always stays available.")
        fav = st.selectbox("Your favourite", rec.data["frame_ids"])
        demo_cat = "FW0001" in cat.index and st.checkbox("Use labelled catalogue-selection demo (FW0001)")
        orig = "FW0001" if demo_cat else fav
        locks = {k: cat.loc[orig, k] for k in LOCK_KEYS if st.checkbox(f"lock {k} = {cat.loc[orig, k]}", key=f"l_{k}")
                 and isinstance(cat.loc[orig, k], str)}
        if st.button("Find a verified alternative", type="primary"):
            S["alt"] = app.find_alternatives(actor, sid, orig, locks, selection_source="catalogue" if demo_cat else "snapshot")
        alt = S.get("alt")
        if alt is not None:
            _show(alt)
            d = alt.data
            if d.get("mode"):
                if d.get("alternatives"):
                    st.caption({"optical_illustrative": d.get("label", ""),
                                "price_fallback": "Cheaper frame with the same locked features "
                                                  "(frame price only; lenses not included).",
                                "width_fallback": "Closer to your preferred width, same size band "
                                                  "(not a fit or comfort claim)."}.get(d.get("mode"), ""))
                if d.get("assumptions"):
                    st.caption("Assumptions: " + "; ".join(plain(x) for x in d["assumptions"]))
                st.write(f"Original **{d['original_id']}** (₹{d.get('original_price')}) stays in its place — *Keep my choice* is always available.")
                if d.get("alternatives"):
                    alt_df = pd.DataFrame(d["alternatives"]).rename(columns={
                        "frame_id": "frame", "price_inr": "price ₹", "style": "style similarity (0–1)",
                        "delta_max_mm": "illustrative lens edge difference (mm)", "kind": "why suggested"})
                    alt_df["why suggested"] = alt_df["why suggested"].map({
                        "lower_price_fallback": "cheaper, same locked features",
                        "closer_width_fallback": "closer to your preferred width",
                        "optical_illustrative": "similar style, illustrative lens comparison"}).fillna(alt_df["why suggested"])
                    if d.get("original_price") is not None:
                        alt_df.insert(4, "vs your pick ₹", alt_df["price ₹"] - float(d["original_price"]))
                    st.dataframe(alt_df, hide_index=True, width="stretch")
                    shown = [d["original_id"]] + [x["frame_id"] for x in d["alternatives"][:1]]
                    geo = [{"id": f, "A": float(cat.loc[f, "lens_width_mm"]), "DBL": float(cat.loc[f, "bridge_mm"]),
                            "width": float(cat.loc[f, "frame_width_mm"])} for f in shown
                           if pd.notna(cat.loc[f, "lens_width_mm"]) and pd.notna(cat.loc[f, "bridge_mm"])]
                    if len(geo) == 2:
                        st.markdown(outline_svg(geo), unsafe_allow_html=True)
                        st.caption("ILLUSTRATIVE same-scale outlines from catalogue A/DBL/width; lens height assumed "
                                   "0.8·A (not in data). Not a fit or thickness guarantee.")
                elif d.get("funnel"):
                    st.markdown("**Why we found nothing:** frames remaining after each filter")
                    st.markdown("\n".join(f"{ln}  " for ln in explain_no_match(d, sess["budget"], d.get("preferred_width_mm"))))
                st.caption("Independent checker: " + ("passed ✅" if d["checker"]["passed"] else
                           "rejected ❌ " + "; ".join(plain(x) for x in d["checker"]["failures"])))
                if st.button("Keep my choice"):
                    S["alt"] = None
                    S["kept"] = d["original_id"]
                    st.success(f"Kept {d['original_id']}. Nothing was changed.")

        st.header("Step 5 · Request a store try-on (demo sandbox)")
        st.caption("Two steps: **Propose** shows you exactly what will be saved; **I confirm** saves it after a safety check. "
                   "This is a demo request only: no real store booking, and stock is not checked.")
        offered = [orig] + [x["frame_id"] for x in (S["alt"].data.get("alternatives", []) if S.get("alt") else [])]
        target = st.selectbox("Frame to try on", list(dict.fromkeys(offered + rec.data["frame_ids"])))
        if st.button("Propose request"):
            S["prop"] = app.propose_try_on(actor, sid, target, snapshot_id=rec.data["snapshot_id"],
                                           assessment_id=S["alt"].data.get("assessment_id") if S.get("alt") else None)
        prop = S.get("prop")
        if prop is not None:
            _show(prop)
            if prop.status.value == "OK":
                st.info(prop.data["summary"])
                if st.button("I confirm this request"):
                    key = S.setdefault("idem", {}).setdefault(prop.data["proposal_id"], uuid.uuid4().hex)
                    c = app.confirm_try_on(actor, sid, prop.data["proposal_id"], prop.data["confirmation_digest"], key,
                                           prop.data["revision"])
                    _show(c, f"Done. Safety check: {c.data.get('guard_decision')}. Request status: "
                             f"{str(c.data.get('action_status')).replace('_', ' ').lower()} · stock {str(c.data.get('stock_status')).lower()}")
                    if S.get("ab") and c.status.value == "OK":
                        S["exp"].log(actor, sid, "sandbox_confirmed", target)
