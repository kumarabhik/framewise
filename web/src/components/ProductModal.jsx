import { useEffect, useState } from "react";
import { api, inr, pretty } from "../api";
import Glasses3D, { COLOURS, DEFAULT_DIMS, LENS_TINTS } from "./Glasses3D";
import ShapeIcon from "./ShapeIcon";
import Icon from "./Icon";
import { differences, diffLine, parseArmCode } from "../pair";

const PREVIEW_COLOURS = ["black", "tortoise", "gold", "silver", "gunmetal", "rose_gold", "transparent", "blue", "red", "green"];

export default function ProductModal({ frame, sid, snapshotId, sess, inSnapshot, log, onClose }) {
  const [cur, setCur] = useState(frame);
  const [assessmentId, setAssessmentId] = useState(null); // set when cur came from a verified swap
  const [tab, setTab] = useState("3d");
  const [colour, setColour] = useState(frame.colour);
  const [tint, setTint] = useState("clear");
  const [fold, setFold] = useState(false);
  const [dims, setDims] = useState(false);
  const [spin, setSpin] = useState(true);
  const [view, setView] = useState(null);
  const [locks, setLocks] = useState({ shape: true });
  const [alt, setAlt] = useState(null);
  const [prop, setProp] = useState(null);
  const [done, setDone] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { setColour(cur.colour); setProp(null); setDone(null); }, [cur]);
  useEffect(() => {
    const k = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);

  const isOriginal = cur.frame_id === frame.frame_id;
  const canSwap = isOriginal && inSnapshot;
  const missingDims = ["lens_width_mm", "bridge_mm", "temple_length_mm"].filter((k) => cur[k] == null);

  async function findSimilar() {
    setBusy(true);
    const l = Object.fromEntries(Object.entries(locks).filter(([, on]) => on).map(([k]) => [k, frame[k]]).filter(([, v]) => v));
    setAlt(log("Find similar", await api.alternatives(sid, frame.frame_id, l)));
    setBusy(false);
  }

  async function propose() {
    setBusy(true);
    const body = assessmentId && !isOriginal ? { frame_id: cur.frame_id, assessment_id: assessmentId }
      : { frame_id: cur.frame_id, snapshot_id: snapshotId };
    setProp(log("Propose try-on", await api.propose(sid, body)));
    setBusy(false);
  }

  async function confirm() {
    setBusy(true);
    const r = log("Confirm try-on", await api.confirm(sid, {
      proposal_id: prop.data.proposal_id, confirmation_digest: prop.data.confirmation_digest,
      idempotency_key: crypto.randomUUID(), expected_revision: prop.data.revision,
    }));
    setDone(r);
    setProp(null);
    setBusy(false);
  }

  const cap = (v) => (v ? pretty(v).replace(/^./, (c) => c.toUpperCase()) : "—");
  const mm = (v) => (v == null ? "Not listed" : `${v} mm`);
  const name = cur.frame_name || cur.frame_id;

  return (
    <div className="overlay" onClick={onClose}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={name} onClick={(e) => e.stopPropagation()}>
        <button className="close icon-btn" onClick={onClose} aria-label="Close"><Icon name="close" /></button>
        <div className="modal-media">
          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={tab === "3d"} className={tab === "3d" ? "on" : ""} onClick={() => setTab("3d")}>3D view</button>
            <button role="tab" aria-selected={tab === "photo"} className={tab === "photo" ? "on" : ""} onClick={() => setTab("photo")} disabled={!cur.image}>Photos</button>
          </div>
          {tab === "3d" ? (
            <div className="stage">
              <Glasses3D frame={cur} colour={colour} tint={tint} fold={fold} showDims={dims} autoRotate={spin}
                view={view} onViewDone={() => setView(null)} />
              <div className="stage-tools" role="toolbar" aria-label="3D view controls">
                {[["front", "Front"], ["three", "¾"], ["side", "Side"]].map(([v, l]) => (
                  <button key={v} aria-label={v === "three" ? "Three-quarter view" : `${l} view`} onClick={() => { setSpin(false); setView(v); }}>{l}</button>
                ))}
                <span className="sep" />
                <button aria-pressed={spin} className={spin ? "on" : ""} onClick={() => setSpin((s) => !s)}><Icon name="rotate" size={15} /> Spin</button>
                <button aria-pressed={fold} className={fold ? "on" : ""} onClick={() => setFold((f) => !f)}>Fold arms</button>
                <button aria-pressed={dims} className={dims ? "on" : ""} onClick={() => setDims((d) => !d)}>Sizes</button>
              </div>
              <p className="disclaimer">Drawn from the catalogue's shape, rim, material and sizes, not a photo of this frame. Lens height is estimated{missingDims.length ? `; sizes marked * are not listed and drawn at ${DEFAULT_DIMS.lens}/${DEFAULT_DIMS.bridge}/${DEFAULT_DIMS.temple} mm` : ""}.</p>
            </div>
          ) : (
            <div className="photos">
              {cur.image && <img src={cur.image} alt={`${name}, front`} referrerPolicy="no-referrer" />}
              {cur.side_image && <img src={cur.side_image} alt={`${name}, side`} referrerPolicy="no-referrer" />}
            </div>
          )}
        </div>

        <div className="modal-info">
          {!isOriginal && <button className="link back" onClick={() => { setCur(frame); setAssessmentId(null); }}><Icon name="left" size={15} /> Back to {frame.frame_name || frame.frame_id}</button>}
          <h2>{name}</h2>
          <p className="price-line"><b>{inr(cur.price_inr)}</b><span className="muted">Bought {cur.past_purchases} times</span></p>

          <dl className="specs">
            <div><dt>Shape</dt><dd><ShapeIcon shape={cur.shape} /> {cap(cur.shape)}</dd></div>
            <div><dt>Colour</dt><dd><i className="swatch" style={{ background: COLOURS[cur.colour] }} /> {cap(cur.colour)}</dd></div>
            <div><dt>Material</dt><dd>{cap(cur.material)}</dd></div>
            <div><dt>Rim</dt><dd>{cap(cur.frame_type)}</dd></div>
            <div><dt>Size</dt><dd>{cap(cur.size_band)}</dd></div>
            <div><dt>Lens width</dt><dd>{mm(cur.lens_width_mm)}</dd></div>
            <div><dt>Bridge</dt><dd>{mm(cur.bridge_mm)}</dd></div>
            <div><dt>Arm length</dt><dd>{mm(cur.temple_length_mm)}</dd></div>
          </dl>

          <MyPair cur={cur} />

          <section className="panel">
            <h3>Preview a colour</h3>
            <p className="tiny muted">Changes the 3D view only, not the product.</p>
            <div className="swatches">
              {[cur.colour, ...PREVIEW_COLOURS.filter((c) => c !== cur.colour)].map((c) => (
                <button key={c} aria-label={`Preview ${pretty(c)}${c === cur.colour ? " (this frame)" : ""}`} aria-pressed={colour === c}
                  className={`sw ${colour === c ? "on" : ""}`} style={{ background: COLOURS[c] || "#999" }}
                  onClick={() => { setTab("3d"); setColour(c); }} />
              ))}
            </div>
            <h3>Preview a lens tint</h3>
            <div className="swatches">
              {Object.keys(LENS_TINTS).map((t) => (
                <button key={t} aria-label={`${t} lens tint`} aria-pressed={tint === t} className={`sw-text ${tint === t ? "on" : ""}`}
                  onClick={() => { setTab("3d"); setTint(t); }}><i style={{ background: LENS_TINTS[t] }} />{cap(t)}</button>
              ))}
            </div>
          </section>

          <section className="panel">
            <h3>Like this, but different</h3>
            {canSwap ? (
              <>
                <p className="small muted">Keep what you like and we'll look for close frames in your size.</p>
                <div className="locks">
                  {["shape", "colour", "material", "frame_type"].map((k) => (
                    <button key={k} aria-pressed={!!locks[k]} className={`lock ${locks[k] ? "on" : ""}`}
                      onClick={() => setLocks((l) => ({ ...l, [k]: !l[k] }))}>
                      <Icon name={locks[k] ? "lock" : "unlock"} size={15} /> Keep {pretty(k)}: {pretty(frame[k])}
                    </button>
                  ))}
                </div>
                <button className="btn ghost" disabled={busy} onClick={findSimilar}>Find similar</button>
              </>
            ) : <p className="small muted">{isOriginal ? "Available for frames in your current picks or search results." : "You're looking at a suggested alternative."}</p>}
            {alt && isOriginal && (
              <div className="alts">
                {alt.status === "NO_MATCH" && <p className="small">Nothing close keeps all of those in your size. Try keeping fewer — we never loosen them on our own.</p>}
                {alt.status !== "OK" && alt.status !== "NO_MATCH" && <p className="small bad">{alt.status}</p>}
                {alt.status === "OK" && (alt.reasons || []).includes("LOWER_PRICE_SAME_LOCKS_FALLBACK") && <p className="small muted">No close fit found, so these are cheaper frames that keep what you chose.</p>}
                {(alt.data?.alternatives || []).map((a) => {
                  const f = alt.frames[a.frame_id];
                  return f && (
                    <button key={a.frame_id} className="alt" onClick={() => { setCur(f); setAssessmentId(alt.data.assessment_id); }}>
                      <span className="thumb">{f.image ? <img src={f.image} alt="" referrerPolicy="no-referrer" /> : <ShapeIcon shape={f.shape} big />}</span>
                      <span className="alt-text"><b>{inr(f.price_inr)}</b><span className="tiny muted">{cap(f.shape)} · {cap(f.colour)} · {cap(f.material)}</span>
                        {diffLine(frame, f) && <span className="tiny diff">{diffLine(frame, f)}</span>}</span>
                    </button>
                  );
                })}
                {alt.data?.checker && <p className="tiny muted">{alt.data.checker.passed ? "Checked independently for size and your filters." : `Check failed: ${alt.data.checker.failures.join(", ")}`}</p>}
              </div>
            )}
          </section>

          <section className="panel">
            <h3>Try it on in a store</h3>
            {!prop && !done && <button className="btn wide" disabled={busy || !snapshotId || (!isOriginal && !assessmentId) || (isOriginal && !inSnapshot)} onClick={propose}><Icon name="store" /> Request a try-on</button>}
            {prop && prop.status === "OK" && (
              <div className="confirm">
                <p>{prop.data.summary}</p>
                <div className="row"><button className="btn" disabled={busy} onClick={confirm}>Confirm request</button>
                  <button className="btn ghost" onClick={() => setProp(null)}>Cancel</button></div>
              </div>
            )}
            {prop && prop.status !== "OK" && <p className="small bad">{prop.status}: {(prop.reasons || []).map(pretty).join(" · ")}</p>}
            {done && (
              <p className={done.status === "OK" ? "ok" : "bad"}>
                {done.status === "OK" ? <><Icon name="check" size={15} /> Request saved ({pretty(done.data.action_status)}). {done.data.note || ""}</> : `${done.status}: ${(done.reasons || []).map(pretty).join(" · ")}`}
              </p>
            )}
            <p className="tiny muted">Demo only: this saves a pending request. No store booking is made and stock is not checked.</p>
          </section>
        </div>
      </div>
    </div>
  );
}

function MyPair({ cur }) {
  // Kept in this browser only; never sent to the server.
  const [pair, setPair] = useState(() => { try { return JSON.parse(localStorage.getItem("fw_pair") || "null"); } catch { return null; } });
  const [text, setText] = useState("");
  const [err, setErr] = useState(null);
  function save(e) {
    e.preventDefault();
    const p = parseArmCode(text);
    if (p.error) return setErr(p.error);
    setErr(null); setPair(p); localStorage.setItem("fw_pair", JSON.stringify(p));
  }
  function forget() { setPair(null); localStorage.removeItem("fw_pair"); }
  return (
    <section className="panel my-pair">
      <h3>Compare with my current pair</h3>
      {!pair && (
        <form onSubmit={save} className="row">
          <input aria-label="Numbers printed inside your current arm" placeholder="e.g. 52 □ 18 140" value={text}
            onChange={(e) => setText(e.target.value)} inputMode="numeric" />
          <button className="btn small ghost">Compare</button>
        </form>
      )}
      {err && <p className="tiny bad" role="alert">{err}</p>}
      {!pair && <p className="tiny muted">The three numbers printed inside the arm: lens width, bridge, arm length (mm).</p>}
      {pair && (
        <>
          <p className="tiny muted">Your pair: {pair.lens} □ {pair.bridge} {pair.temple} <button className="link tiny" onClick={forget}>Change</button></p>
          <table className="pair-table">
            <tbody>{differences(pair, cur).map((r) => <tr key={r.label}><td className="muted">{r.label}</td><td className={r.known ? "" : "muted"}>{r.text}</td></tr>)}</tbody>
          </table>
          <p className="tiny muted">Differences only, not a fit check. Overall frame width can't be worked out from these numbers, and how a frame feels depends on your face. An optician can check fit in store.</p>
        </>
      )}
    </section>
  );
}
