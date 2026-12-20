import { useEffect, useMemo, useState } from "react";
import { api, inr, pretty, setActor } from "../api";
import Icon from "./Icon";
import ShapeIcon from "./ShapeIcon";

// Innovation 5 "Try these in store". A LABELLED SANDBOX: there is no real store, stock or appointment.
// The browser only asks; the guard decides (owner, confirmation, revision, band, offered SKU, one-use code).

const cap = (s) => (s ? pretty(s).replace(/^./, (c) => c.toUpperCase()) : "—");
const OUTCOME_TEXT = { tried: "Tried on", unavailable: "Not in store", substituted: "Tried a different variant" };
const ISSUE_TEXT = { none: "No fit issue", too_wide: "Too wide", too_narrow: "Too narrow", slips_down: "Slips down",
  pinches_nose: "Pinches nose", temples_tight: "Arms tight", style_not_liked: "Didn't like the style", other: "Other" };
const REASONS = { size_unavailable: "Size not in store", colour_unavailable: "Colour not in store",
  shopper_request: "Shopper asked", other: "Other" };
const STAGES = { not_recorded: "Not recorded", before_adjustment: "Before adjustment", after_adjustment: "After adjustment" };

function useCountdown(iso) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);
  const left = Math.max(0, Math.floor((new Date(iso).getTime() - now) / 1000));
  return { left, text: `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` };
}

function Thumb({ f }) {
  return f?.image ? <img src={f.image} alt="" referrerPolicy="no-referrer" /> : <ShapeIcon shape={f?.shape} big />;
}

export function StoreDrawer({ sid, sess, result, saved, log, onClose }) {
  const key = `fw_handoff_${sid}`;
  const frames = useMemo(() => (result?.data?.frame_ids || []).map((id) => result.frames[id]).filter(Boolean), [result]);
  const [pick, setPick] = useState(() => frames.filter((f) => saved.has(f.frame_id)).slice(0, 3).map((f) => f.frame_id));
  const [idem] = useState(() => (crypto.randomUUID ? crypto.randomUUID() : `k-${Date.now()}-${Math.random()}`));
  const [made, setMade] = useState(null);       // create response (holds the code: shown once, never stored)
  const [hid, setHid] = useState(() => sessionStorage.getItem(key));
  const [st, setSt] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const refresh = async (h = hid) => {
    if (!h) return;
    const r = log("Store notes", await api.handoffStatus(h));
    if (r.status === "OK") setSt(r);
    else { sessionStorage.removeItem(key); setHid(null); }
  };
  useEffect(() => { refresh(); }, []);
  useEffect(() => { const k = (e) => e.key === "Escape" && onClose(); addEventListener("keydown", k); return () => removeEventListener("keydown", k); }, [onClose]);

  const toggle = (id) => setPick((p) => p.includes(id) ? p.filter((x) => x !== id) : p.length < 3 ? [...p, id] : p);
  const create = async () => {
    setBusy(true); setErr(null);
    const r = log("Create store code", await api.handoffCreate(sid, {
      frame_ids: pick, snapshot_id: result?.data?.snapshot_id, expected_revision: sess.revision, confirmed: true,
      idempotency_key: idem }));
    setBusy(false);
    if (r.status !== "OK") { setErr(r.reasons); return; }
    setMade(r); setHid(r.data.handoff_id); sessionStorage.setItem(key, r.data.handoff_id);
    refresh(r.data.handoff_id);
  };
  const revoke = async () => {
    setBusy(true);
    const r = log("Cancel store code", await api.handoffRevoke(hid));
    setBusy(false);
    if (r.status === "OK") { sessionStorage.removeItem(key); setHid(null); setSt(null); setMade(null); }
    else setErr(r.reasons);
  };

  const status = st?.data?.status;
  const live = hid && st && status !== "REVOKED" && status !== "EXPIRED";
  const byId = { ...(result?.frames || {}), ...(st?.frames || {}) };
  return (
    <div className="overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer store-drawer" role="dialog" aria-modal="true" aria-labelledby="store-title">
        <div className="row between">
          <h2 id="store-title">Try these in store</h2>
          <button className="icon-btn" aria-label="Close try in store" onClick={onClose}><Icon name="close" /></button>
        </div>
        <p className="sandbox-tag"><Icon name="store" size={14} /> Demo only: no real store, stock check or appointment.</p>

        {!live && <>
          <p className="small">Pick up to 3 frames from your list. A store assistant types the code and sees just these frames and your size.</p>
          <ul className="store-pick">
            {frames.map((f) => {
              const on = pick.includes(f.frame_id);
              return (
                <li key={f.frame_id}>
                  <button className={`store-pick-btn ${on ? "on" : ""}`} aria-pressed={on} onClick={() => toggle(f.frame_id)}
                    disabled={!on && pick.length >= 3} aria-label={`${on ? "Remove" : "Add"} ${f.frame_name || f.frame_id}`}>
                    <span className="store-thumb"><Thumb f={f} /></span>
                    <span className="store-name">{f.frame_name || f.frame_id}<span className="tiny muted">{inr(f.price_inr)}</span></span>
                    <span className="store-check" aria-hidden="true">{on ? <Icon name="check" size={16} /> : null}</span>
                  </button>
                </li>
              );
            })}
          </ul>
          {!frames.length && <p className="muted">Load your picks first.</p>}
          <div className="store-share">
            <b className="small">Shared with the store</b>
            <span className="tiny">Frame IDs and your size ({pretty(sess.band)}). Not your name, prescription or other filters.</span>
          </div>
          {err && <p className="bad small" role="alert">{err.map(pretty).join(" · ")}</p>}
          <button className="btn" disabled={busy || !pick.length || !sess.band} onClick={create}>
            Share {pick.length || ""} frame{pick.length === 1 ? "" : "s"} for 15 minutes
          </button>
        </>}

        {live && <LiveHandoff st={st} code={made?.data?.code} byId={byId} busy={busy} onRevoke={revoke} onRefresh={() => refresh()} err={err} />}
        {hid && st && !live && <p className="muted small">Your last code was {status === "EXPIRED" ? "not used in time" : "cancelled"}. Pick frames to make a new one.</p>}
      </aside>
    </div>
  );
}

function LiveHandoff({ st, code, byId, busy, onRevoke, onRefresh, err }) {
  const { left, text } = useCountdown(st.data.expires_at);
  const redeemed = st.data.status === "REDEEMED";
  const obs = st.data.observations || [];
  return (
    <div className="store-live">
      {!redeemed && <>
        {code ? (
          <div className="store-code" aria-live="polite">
            <span className="tiny muted">Show this at the counter</span>
            <b className="code" aria-label={`Store code ${code.split("").join(" ")}`}>{code}</b>
            <span className="tiny muted">{left > 0 ? `Expires in ${text} · works once` : "Expired"}</span>
          </div>
        ) : (
          <p className="small muted">A code is active ({left > 0 ? `${text} left` : "expired"}). For your safety it is shown only once; cancel it and make a new one if you lost it.</p>
        )}
        <button className="btn ghost small" disabled={busy} onClick={onRevoke}>Cancel this code</button>
      </>}
      {redeemed && <p className="ok small"><Icon name="check" size={14} /> A store assistant has opened your frames.</p>}
      <h3 className="small">Store notes</h3>
      {!obs.length && <p className="tiny muted">Nothing yet. No answer from the store means unknown, not "didn't fit".</p>}
      <ul className="store-notes">
        {obs.map((o, i) => {
          const f = byId[o.outcome_frame_id || o.offered_frame_id];
          return (
            <li key={i}>
              <b>{f?.frame_name || o.offered_frame_id}</b>
              <span className="tiny">{OUTCOME_TEXT[o.outcome]}{o.outcome === "substituted" ? ` (${REASONS[o.substitution_reason] || pretty(o.substitution_reason)}): ${o.outcome_frame_id}` : ""}
                {o.outcome !== "unavailable" && ` · ${ISSUE_TEXT[o.issue]} · liked: ${o.liked}`}{o.corrected ? " · corrected" : ""}</span>
            </li>
          );
        })}
      </ul>
      {err && <p className="bad small" role="alert">{err.map(pretty).join(" · ")}</p>}
      <button className="link small" onClick={onRefresh}>Refresh</button>
    </div>
  );
}

// ---------------- demo associate desk (#store). Synthetic "STORE-..." identity, not a login.
export function StoreDesk({ onExit }) {
  const [who, setWho] = useState("STORE-demo01");
  const [code, setCode] = useState("");
  const [h, setH] = useState(null);
  const [err, setErr] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { setActor(who); }, [who]);

  const redeem = async (e) => {
    e.preventDefault(); setBusy(true); setErr(null);
    setActor(who);
    const r = await api.storeRedeem(code);
    setBusy(false);
    if (r.status === "OK") setH(r); else setErr(r.reasons);
  };
  return (
    <div className="store-desk">
      <header className="topbar">
        <span className="logo-text"><b>framewise</b> store desk</span>
        <button className="btn ghost small" onClick={onExit}>Back to shop</button>
      </header>
      <div className="page">
        <p className="sandbox-tag desk-tag"><Icon name="store" size={14} /> Demo associate screen: sandbox, synthetic identity, no real store</p>
        {!h && (
          <form className="desk-form" onSubmit={redeem}>
            <label className="field"><span className="small">Associate ID</span>
              <input value={who} onChange={(e) => setWho(e.target.value)} aria-label="Associate ID" /></label>
            <label className="field"><span className="small">Shopper's code</span>
              <input value={code} onChange={(e) => setCode(e.target.value)} placeholder="ABCD-EFGH" aria-label="Shopper's code" autoComplete="off" /></label>
            {err && <p className="bad small" role="alert">{err.map(pretty).join(" · ")}</p>}
            <button className="btn" disabled={busy || !code.trim()}>Open frames</button>
            <p className="tiny muted">Codes work once and last 15 minutes. After 5 wrong codes in 15 minutes this desk is paused.</p>
          </form>
        )}
        {h && <>
          <p className="small">Size <b>{pretty(h.data.band)}</b> · {h.data.frame_ids.length} frame{h.data.frame_ids.length === 1 ? "" : "s"} to try. Record what was actually worn.</p>
          <div className="desk-grid">
            {h.data.frame_ids.map((id) => <DeskFrame key={id} hid={h.data.handoff_id} f={h.frames?.[id] || { frame_id: id }} />)}
          </div>
          <button className="link small" onClick={() => { setH(null); setCode(""); }}>Next shopper</button>
        </>}
      </div>
    </div>
  );
}

function DeskFrame({ hid, f }) {
  const blank = { outcome: "tried", scanned_frame_id: "", substitution_reason: "size_unavailable", stage: "not_recorded", issue: "none", liked: "unknown" };
  const [v, setV] = useState(blank);
  const [saved, setSaved] = useState(null);   // last saved event id (a correction supersedes it)
  const [msg, setMsg] = useState(null);
  const set = (k) => (e) => setV({ ...v, [k]: e.target.value });
  const save = async () => {
    const body = { event_id: crypto.randomUUID ? crypto.randomUUID() : `ev-${Date.now()}`, offered_frame_id: f.frame_id,
      outcome: v.outcome, stage: v.stage,
      scanned_frame_id: v.outcome === "tried" ? f.frame_id : v.outcome === "substituted" ? v.scanned_frame_id.trim() : null,
      substitution_reason: v.outcome === "substituted" ? v.substitution_reason : null,
      issue: v.outcome === "unavailable" ? "none" : v.issue, liked: v.outcome === "unavailable" ? "unknown" : v.liked,
      supersedes: saved };
    const r = await api.storeObserve(hid, body);
    if (r.status === "OK") { setSaved(body.event_id); setMsg({ ok: true, t: saved ? "Correction saved" : "Saved" }); }
    else setMsg({ ok: false, t: r.reasons.map(pretty).join(" · ") });
  };
  const name = f.frame_name || f.frame_id;
  return (
    <section className="desk-frame" aria-label={name}>
      <div className="store-thumb big"><Thumb f={f} /></div>
      <b>{name}</b>
      <span className="tiny muted">{[f.shape, f.colour, f.material].filter(Boolean).map(cap).join(" · ")} · {f.frame_id}</span>
      <label className="field"><span className="tiny">What happened</span>
        <select value={v.outcome} onChange={set("outcome")} aria-label={`What happened with ${name}`}>
          {Object.entries(OUTCOME_TEXT).map(([k, t]) => <option key={k} value={k}>{t}</option>)}
        </select></label>
      {v.outcome === "substituted" && <>
        <label className="field"><span className="tiny">Frame ID actually worn</span>
          <input value={v.scanned_frame_id} onChange={set("scanned_frame_id")} aria-label={`Frame worn instead of ${name}`} /></label>
        <label className="field"><span className="tiny">Why</span>
          <select value={v.substitution_reason} onChange={set("substitution_reason")} aria-label="Reason for the change">
            {Object.entries(REASONS).map(([k, t]) => <option key={k} value={k}>{t}</option>)}
          </select></label>
      </>}
      {v.outcome !== "unavailable" && <>
        <label className="field"><span className="tiny">Fit</span>
          <select value={v.issue} onChange={set("issue")} aria-label={`Fit of ${name}`}>
            {Object.entries(ISSUE_TEXT).map(([k, t]) => <option key={k} value={k}>{t}</option>)}
          </select></label>
        <label className="field"><span className="tiny">When</span>
          <select value={v.stage} onChange={set("stage")} aria-label="When the fit was checked">
            {Object.entries(STAGES).map(([k, t]) => <option key={k} value={k}>{t}</option>)}
          </select></label>
        <label className="field"><span className="tiny">Shopper liked it</span>
          <select value={v.liked} onChange={set("liked")} aria-label={`Shopper liked ${name}`}>
            {["unknown", "yes", "no"].map((k) => <option key={k} value={k}>{cap(k)}</option>)}
          </select></label>
      </>}
      <button className="btn small" onClick={save}>{saved ? "Save correction" : "Save"}</button>
      {msg && <span className={`tiny ${msg.ok ? "ok" : "bad"}`} role="status">{msg.t}</span>}
      <span className="tiny muted">Fit notes only. No eye-health judgements.</span>
    </section>
  );
}
