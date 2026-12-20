import { useCallback, useEffect, useMemo, useState } from "react";
import { api, inr, pretty, setActor } from "./api";
import ProductModal from "./components/ProductModal";
import ShapeIcon from "./components/ShapeIcon";
import { COLOURS } from "./components/Glasses3D";
import TracePanel from "./components/TracePanel";
import PopularCarousel from "./components/PopularCarousel";
import Trends from "./components/Trends";
import GlassesFront, { FACE_MM } from "./components/GlassesFront";
import Icon from "./components/Icon";
import Ocean from "./components/Ocean";
import { StoreDesk, StoreDrawer } from "./components/StoreHandoff";

const STATUS_TEXT = {
  ASK: "One more detail needed",
  NO_MATCH: "Nothing fits every filter",
  BLOCK: "Stopped by a safety check",
  REVIEW: "Sent for review",
  ERROR: "Something went wrong",
};
const cap = (s) => (s ? pretty(s).replace(/^./, (c) => c.toUpperCase()) : "—");

export default function App() {
  const [meta, setMeta] = useState(null);
  const [who, setWho] = useState(null);
  const [sid, setSid] = useState(null);
  const [sess, setSess] = useState(null);
  const [result, setResult] = useState(null); // last recommend / search response
  const [mode, setMode] = useState({ kind: "picks" });
  const [pickView, setPickView] = useState("popular"); // "popular" = official list; "variety" = optional MMR view
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(null);
  const [open, setOpen] = useState(null);
  const [showSaved, setShowSaved] = useState(false);
  const [showStore, setShowStore] = useState(false);
  const [home, setHome] = useState(false); // logo -> homepage; the shopping session is kept
  const [desk, setDesk] = useState(() => location.hash === "#store");
  useEffect(() => { const h = () => setDesk(location.hash === "#store"); addEventListener("hashchange", h); return () => removeEventListener("hashchange", h); }, []);
  const [traces, setTraces] = useState([]);
  const [showTrace, setShowTrace] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  // The size picker must sit on top: close the mobile filter drawer when the size is cleared.
  useEffect(() => { if (sess && !sess.band) setShowFilters(false); }, [sess]);
  const [wish, setWish] = useState(() => new Set(JSON.parse(localStorage.getItem("fw_wish") || "[]")));
  const [compare, setCompare] = useState([]);
  const [view, setView] = useState("shop"); // shop | trends

  useEffect(() => { api.meta().then(setMeta); }, []);
  useEffect(() => { localStorage.setItem("fw_wish", JSON.stringify([...wish])); }, [wish]);

  const log = useCallback((label, r) => {
    if (r?.trace_id) setTraces((t) => [{ label, status: r.status, reasons: r.reasons, trace_id: r.trace_id, at: new Date() }, ...t].slice(0, 30));
    return r;
  }, []);

  const refresh = useCallback(async (s = sid) => {
    const r = await api.session(s);
    if (r.status === "OK") setSess(r.data);
    return r.data;
  }, [sid]);

  const loadPicks = useCallback(async (s = sid, view = pickView) => {
    setBusy(true);
    const r = view === "variety" ? log("More variety", await api.variety(s)) : log("Top picks", await api.recommend(s));
    setResult(r);
    setMode({ kind: "picks" });
    setBusy(false);
  }, [sid, log, pickView]);

  async function start(shopperId) {
    setActor(shopperId);
    const r = log("Open session", await api.createSession(shopperId));
    if (r.status !== "OK") { setNotice(r); return; }
    setWho(shopperId);
    setSid(r.data.session_id);
    const s = await api.session(r.data.session_id);
    setSess(s.data);
    if (s.data.band) loadPicks(r.data.session_id);
  }

  // Every preference change is one guarded write; the click is the shopper's explicit confirmation.
  async function write(ops, label) {
    setBusy(true);
    let last;
    for (const op of ops) {
      const cur = await refresh();
      last = log(label, await api.pref(sid, op, cur.revision));
      if (last.status !== "OK") { setNotice(last); break; }
    }
    await refresh();
    setBusy(false);
    if (last?.status === "OK") { setNotice(null); loadPicks(); }
    return last;
  }

  function clearAttr(attr) {
    return write([{ kind: "clear", attribute: attr }], `Clear ${pretty(attr)}`);
  }

  function clearAll() {
    const allows = sess.allows || {};
    const ops = Object.keys(sess.locks)
      .concat(Object.keys(sess.exclusions).filter((a) => (sess.exclusions[a] || []).length))
      .concat(Object.keys(allows).filter((a) => (allows[a] || []).length))
      .filter((a, i, arr) => arr.indexOf(a) === i).map((a) => ({ kind: "clear", attribute: a }));
    if (sess.budget) ops.push({ kind: "clear_budget" });
    return ops.length ? write(ops, "Clear all filters") : null;
  }

  // "Only" is multi-select: any of the ticked values (guarded `allow` ops). A single-value lock saved from
  // typed text is folded into the ticked set when the shopper starts ticking. Adding one value sends one op;
  // anything that removes a value clears the attribute and re-saves the rest, so every tap can be undone.
  function toggleValue(attr, value, how) {
    const lock = sess.locks[attr];
    const allowed = new Set([...(sess.allows?.[attr] || []), ...(lock ? [lock] : [])]);
    const excl = new Set(sess.exclusions[attr] || []);
    const before = { allowed: new Set(allowed), excl: new Set(excl) };
    let label;
    if (how === "lock") {
      if (allowed.has(value)) { allowed.delete(value); label = `Remove ${pretty(value)}`; }
      else { allowed.add(value); excl.delete(value); label = `Only ${pretty(value)}`; }
    } else if (excl.has(value)) { excl.delete(value); label = `Allow ${pretty(value)}`; }
    else { excl.add(value); allowed.delete(value); label = `Hide ${pretty(value)}`; }
    const removed = [...before.allowed].some((v) => !allowed.has(v)) || [...before.excl].some((v) => !excl.has(v));
    if (!removed && !lock) {
      const add = how === "lock" ? { kind: "allow", attribute: attr, value } : { kind: "exclude", attribute: attr, value };
      return write([add], label);
    }
    const ops = [{ kind: "clear", attribute: attr }];
    for (const v of excl) ops.push({ kind: "exclude", attribute: attr, value: v });
    for (const v of allowed) ops.push({ kind: "allow", attribute: attr, value: v });
    return write(ops, label);
  }

  async function runSearch(text) {
    if (!text.trim()) return loadPicks();
    setBusy(true);
    const r = log(`Search "${text}"`, await api.search(sid, text));
    setResult(r);
    setMode({ kind: "search", text });
    setBusy(false);
  }

  const frames = useMemo(() => {
    if (!result) return [];
    return (result.data?.frame_ids || []).map((id) => result.frames[id]).filter(Boolean);
  }, [result]);

  if (desk) return <StoreDesk onExit={() => { history.replaceState(null, "", location.pathname); setDesk(false); setActor(who); }} />;
  if (!who || home) return <Welcome meta={meta} notice={notice} current={who}
    onPick={(id) => { setHome(false); if (id !== who) start(id); }}
    onResume={() => { setHome(false); window.scrollTo(0, 0); }} />;

  const nActive = sess ? Object.keys(sess.locks).length + Object.values(sess.exclusions).flat().length
    + Object.values(sess.allows || {}).flat().length + (sess.budget ? 1 : 0) : 0;

  return (
    <div className="shell">
      <Ocean variant="page" />
      <TopBar who={who} onSearch={(q) => { setView("shop"); runSearch(q); }} busy={busy} traces={traces.length}
        onTrace={() => setShowTrace(true)} wish={wish.size} onSaved={() => setShowSaved(true)} onHome={() => { setView("shop"); setHome(true); window.scrollTo(0, 0); }}
        view={view} onView={setView}
        onLogout={() => { setView("shop"); setWho(null); setSid(null); setSess(null); setResult(null); setTraces([]); }} />
      {view === "trends" ? <div className="page"><Trends /></div> : <>
      {sess && !sess.band && <SizePicker bands={meta.bands} sizes={meta.band_sizes} onPick={(b) => write([{ kind: "size_band", value: b }], `Size ${b}`)} />}
      <div className="page">
        <div className="layout">
          {sess && (
            <Filters meta={meta} sess={sess} busy={busy} onToggle={toggleValue} write={write} sid={sid} log={log}
              onClearAttr={clearAttr} onClearAll={clearAll} nActive={nActive}
              open={showFilters} onClose={() => setShowFilters(false)} />
          )}
          <main className="results">
            <ResultHeader mode={mode} result={result} sess={sess} busy={busy} onClear={() => loadPicks()}
              pickView={pickView} onPickView={(v) => { setPickView(v); loadPicks(sid, v); }}
              nActive={nActive} onFilters={() => setShowFilters(true)}
              onStore={sess?.band && frames.length ? () => setShowStore(true) : null} />
            {sess && nActive > 0 && <ActiveFilters sess={sess} busy={busy} onToggle={toggleValue}
              onBudget={() => write([{ kind: "clear_budget" }], "Clear budget")} onClearAll={clearAll} />}
            {notice && notice.status !== "OK" && (
              <div className={`banner ${notice.status}`} role="status">
                <b>{STATUS_TEXT[notice.status] || notice.status}</b>
                <span>{(notice.reasons || []).map(pretty).join(" · ")}</span>
                <button className="icon-btn" aria-label="Dismiss" onClick={() => setNotice(null)}><Icon name="close" size={16} /></button>
              </div>
            )}
            {result && result.status !== "OK" && (
              <div className={`banner ${result.status}`} role="status">
                <b>{STATUS_TEXT[result.status] || result.status}</b>
                <span>{result.data?.question || result.data?.ask || (result.reasons || []).map(pretty).join(" · ")}</span>
              </div>
            )}
            {busy && !frames.length && <div className="grid">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="card skeleton" />)}</div>}
            <div className={`grid ${busy ? "dim" : ""}`}>
              {frames.map((f, i) => (
                <ProductCard key={f.frame_id} f={f} rank={i + 1} why={result.data.reasons?.[f.frame_id]}
                  wished={wish.has(f.frame_id)} compared={compare.some((c) => c.frame_id === f.frame_id)}
                  onWish={() => setWish((w) => { const n = new Set(w); n.has(f.frame_id) ? n.delete(f.frame_id) : n.add(f.frame_id); return n; })}
                  onCompare={() => setCompare((c) => c.some((x) => x.frame_id === f.frame_id) ? c.filter((x) => x.frame_id !== f.frame_id) : [...c, f].slice(-3))}
                  onOpen={() => setOpen(f)} />
              ))}
            </div>
            {result?.data?.underfill_reason && frames.length > 0 && (
              <p className="note">Only {frames.length} frames meet everything you asked for. We don't fill the list with frames that don't fit.</p>
            )}
            {mode.kind === "picks" && sess?.band && (result?.status === "NO_MATCH" || result?.data?.underfill_reason) && (
              <Relaxations sid={sid} revision={sess.revision} busy={busy} log={log} onApply={(o) => write(o.ops, o.label)} />
            )}
          </main>
        </div>
      </div>
      </>}
      <Footer meta={meta} />
      {compare.length > 0 && <CompareTray fs={compare} onClose={() => setCompare([])}
        onRemove={(id) => setCompare((c) => c.filter((x) => x.frame_id !== id))} onOpen={setOpen} />}
      {open && <ProductModal frame={open} sid={sid} snapshotId={result?.data?.snapshot_id} sess={sess} log={log}
        inSnapshot={(result?.data?.frame_ids || []).includes(open.frame_id)}
        onClose={() => setOpen(null)} onOpenOther={setOpen} />}
      {showStore && <StoreDrawer sid={sid} sess={sess} result={result} saved={wish} log={log} onClose={() => setShowStore(false)} />}
      {showTrace && <TracePanel traces={traces} onClose={() => setShowTrace(false)} />}
      {showSaved && <SavedDrawer ids={[...wish]} onClose={() => setShowSaved(false)} onOpen={(f) => { setShowSaved(false); setOpen(f); }}
        onRemove={(id) => setWish((w) => { const n = new Set(w); n.delete(id); return n; })} onClearAll={() => setWish(new Set())} />}
    </div>
  );
}

function Logo({ onClick }) {
  return (
    <button className="logo" onClick={onClick} aria-label="Framewise home">
      <svg width="30" height="16" viewBox="0 0 30 16" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden>
        <circle cx="7" cy="8" r="5.5" /><circle cx="23" cy="8" r="5.5" /><path d="M12.5 7.5c1.5-1.4 3.5-1.4 5 0" />
      </svg>
      framewise
    </button>
  );
}

function HeroFrames() {
  // Three of the most-bought frames, laid on the blue like frames on a table. Display only.
  const [imgs, setImgs] = useState([]);
  useEffect(() => {
    api.popular(null).then((r) => setImgs((r.frames || r.items || []).map((f) => f.image).filter(Boolean).slice(0, 3)));
  }, []);
  return (
    <div className="hero-frames" aria-hidden="true">
      {imgs.map((src, i) => <img key={src} src={src} alt="" className={`hf hf-${i}`} referrerPolicy="no-referrer" />)}
    </div>
  );
}

function Welcome({ meta, onPick, notice, current, onResume }) {
  const [list, setList] = useState([]);
  const [peek, setPeek] = useState(null);
  useEffect(() => { api.shoppers().then((r) => Array.isArray(r) && setList(r)); }, []);
  const guest = () => onPick(`GUEST-${Math.random().toString(36).slice(2, 8)}`);
  return (
    <div className="shell">
      <header className="topbar">
        <Logo onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })} />
      </header>
      <section className="hero">
        <Ocean variant="hero" />
        <div className="hero-in">
          <div className="hero-copy">
            <p className="eyebrow">Frames in your size</p>
            <h1>Glasses that fit, ranked by what people actually buy.</h1>
            <p>Every list is limited to your frame size. Tap to filter, describe a style in your own words, and turn any frame around in 3D before you ask to try it on.</p>
            <div className="row">
              {current && <button className="btn on-blue" onClick={onResume}>Continue as {current}</button>}
              <a className={`btn ${current ? "ghost " : ""}on-blue`} href="#shoppers">{current ? "Switch shopper" : "Choose a demo shopper"}</a>
              {!current && <button className="btn ghost on-blue" onClick={guest}>Continue as guest</button>}
            </div>
          </div>
          <HeroFrames />
        </div>
      </section>
      <div className="page">
        {notice && <div className={`banner ${notice.status}`}><b>{notice.status}</b> {(notice.reasons || []).join(", ")}</div>}
        {meta && <PopularCarousel band={null} onOpen={setPeek} />}
        <section id="shoppers" className="shoppers-sec">
          <div className="sec-head">
            <h2>Demo shoppers</h2>
            <p className="muted">Synthetic profiles with past orders. Pick one to see their picks.</p>
          </div>
          <div className="shoppers">
            {list.map((s) => (
              <button key={s.shopper_id} className="shopper" onClick={() => onPick(s.shopper_id)}>
                <span className="initials">{s.shopper_id.slice(-2)}</span>
                <span className="s-text">
                  <b>{s.shopper_id}</b>
                  <span className="muted">{s.past_orders} orders{s.face_shape ? ` · ${pretty(s.face_shape)} face` : ""}</span>
                </span>
                <Icon name="right" size={16} />
              </button>
            ))}
          </div>
        </section>
      </div>
      <Footer meta={meta} />
      {peek && <ProductModal frame={peek} sid={null} snapshotId={null} sess={null} inSnapshot={false} log={(_, r) => r} onClose={() => setPeek(null)} />}
    </div>
  );
}

function Footer({ meta }) {
  return (
    <footer className="footer">
      <span><b>framewise</b> · demo shop</span>
      <span className="muted">{meta ? `${meta.n_frames} frames · ${meta.versions.mode} data with synthetic shoppers · ranking: ${pretty(meta.versions.model)}` : ""}</span>
      <span className="muted">Try-on requests are sandbox only: no store booking, stock not checked. <a href="#store">Store desk (demo)</a></span>
    </footer>
  );
}

const EXAMPLES = ["black round frames", "cat eye, no gold", "rimless under 3000", "blue acetate"];

function TopBar({ who, onSearch, busy, traces, onTrace, wish, onSaved, onHome, onLogout, view, onView }) {
  const [q, setQ] = useState("");
  const [ph, setPh] = useState(0);
  useEffect(() => { const t = setInterval(() => setPh((p) => (p + 1) % EXAMPLES.length), 3500); return () => clearInterval(t); }, []);
  return (
    <header className="topbar">
      <Logo onClick={onHome} />
      <form className="search" role="search" onSubmit={(e) => { e.preventDefault(); onSearch(q); }}>
        <Icon name="search" />
        <input id="search" aria-label="Search frames" value={q} onChange={(e) => setQ(e.target.value)} placeholder={`Try “${EXAMPLES[ph]}”`} />
        {q && <button type="button" className="icon-btn" aria-label="Clear search" onClick={() => { setQ(""); onSearch(""); }}><Icon name="close" size={16} /></button>}
        <button className="btn small" disabled={busy}>Search</button>
      </form>
      <nav className="top-actions">
        <button className={`top-link ${view === "trends" ? "current" : ""}`} aria-current={view === "trends" ? "page" : undefined}
          aria-label={view === "trends" ? "Back to shop" : "Trends"}
          onClick={() => onView(view === "trends" ? "shop" : "trends")}>
          <Icon name={view === "trends" ? "store" : "trend"} /><span>{view === "trends" ? "Shop" : "Trends"}</span>
        </button>
        <button className="top-link" onClick={onTrace} aria-label={`Activity, ${traces} calls`}><Icon name="list" /><span>Activity</span><span className="count">{traces}</span></button>
        <button className="top-link" onClick={onSaved} aria-label={`Saved frames, ${wish}`}><Icon name="heart" /><span>Saved</span><span className="count">{wish}</span></button>
        <button className="top-link who" onClick={onLogout} aria-label={`Signed in as ${who}. Switch shopper`} title="Switch shopper (synthetic identity, not a login)">
          <span className="initials sm">{who.slice(-2)}</span><span>Switch</span>
        </button>
      </nav>
    </header>
  );
}

function offerLabel(o) {
  if (o.kind === "raise_budget") return `Raise budget to ${inr(o.value)} (+${inr(o.delta)})`;
  return `Also show ${pretty(o.value)} ${pretty(o.attribute)}`;
}

const BLOCK_TEXT = { budget: "your budget", "only:shape": "your shape choice", "only:colour": "your colour choice",
  "only:material": "your material choice", "only:frame_type": "your rim choice" };

function Relaxations({ sid, revision, busy, log, onApply }) {
  // Combined design §5: one-change offers that bring results back. Nothing changes until the shopper taps one;
  // the tap is a normal guarded write. Size and "Hide" choices are never offered.
  const [res, setRes] = useState(null);
  useEffect(() => {
    let live = true;
    api.relaxations(sid).then((r) => live && setRes(log("Smallest change", r)));
    return () => { live = false; };
  }, [sid, revision]);
  const offers = res?.data?.offers || [];
  const blocked = Object.entries(res?.data?.blocked_by || {}).filter(([, n]) => n > 0);
  if (!res || (!offers.length && !blocked.length)) return null;
  return (
    <section className="relax" aria-labelledby="relax-title">
      <h2 id="relax-title">Smallest change to see more</h2>
      {blocked.length > 0 && (
        <p className="small muted">{blocked.map(([k, n]) => `${n} frame${n === 1 ? " is" : "s are"} held back only by ${BLOCK_TEXT[k] || pretty(k)}`).join(" · ")}.</p>
      )}
      <ul>
        {offers.map((o) => (
          <li key={o.id}>
            <div className="relax-thumbs" aria-hidden="true">
              {o.example_ids.map((id) => res.frames?.[id]?.image && <img key={id} src={res.frames[id].image} alt="" referrerPolicy="no-referrer" />)}
            </div>
            <div className="relax-text"><b>{offerLabel(o)}</b><span className="tiny muted">{o.eligible_after} frame{o.eligible_after === 1 ? "" : "s"} would match. Everything else stays the same.</span></div>
            <button className="btn small" disabled={busy} aria-label={`Apply: ${offerLabel(o)}`} onClick={() => onApply({ ...o, label: offerLabel(o) })}>Apply</button>
          </li>
        ))}
      </ul>
      <p className="tiny muted">We never suggest dropping something you hid, or changing your size.</p>
    </section>
  );
}

function SavedDrawer({ ids, onClose, onOpen, onRemove, onClearAll }) {
  // Saved frames live in this browser only (localStorage). They are a shortlist, not a ranking signal.
  const [frames, setFrames] = useState(null);
  useEffect(() => {
    let live = true;
    Promise.all(ids.map((id) => api.frame(id).catch(() => null))).then((fs) => live && setFrames(fs.filter((f) => f && f.frame_id)));
    return () => { live = false; };
  }, [ids.join("|")]);
  useEffect(() => { const k = (e) => e.key === "Escape" && onClose(); addEventListener("keydown", k); return () => removeEventListener("keydown", k); }, [onClose]);
  return (
    <div className="overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer saved-drawer" role="dialog" aria-modal="true" aria-labelledby="saved-title">
        <div className="row between">
          <h2 id="saved-title">Saved frames</h2>
          <button className="icon-btn" aria-label="Close saved frames" onClick={onClose}><Icon name="close" /></button>
        </div>
        <p className="tiny muted">Kept in this browser only. Saving does not change how your picks are ranked.</p>
        {frames === null && <p className="muted">Loading…</p>}
        {frames && !frames.length && <p className="muted">Nothing saved yet. Tap the heart on any frame to keep it here.</p>}
        <ul className="saved-list">
          {(frames || []).map((f) => (
            <li key={f.frame_id}>
              <button className="saved-img" onClick={() => onOpen(f)} aria-label={`Open ${f.frame_name || f.frame_id}`}>
                {f.image ? <img src={f.image} alt="" referrerPolicy="no-referrer" /> : <ShapeIcon shape={f.shape} big />}
              </button>
              <div className="saved-info">
                <button className="link saved-name" onClick={() => onOpen(f)}>{f.frame_name || f.frame_id}</button>
                <span className="tiny muted">{[f.shape, f.colour, f.material].filter(Boolean).map(cap).join(" · ")}{f.size_band ? ` · ${cap(f.size_band)}` : ""}</span>
                <b>{inr(f.price_inr)}</b>
              </div>
              <button className="icon-btn" aria-label={`Remove ${f.frame_name || f.frame_id} from saved`} onClick={() => onRemove(f.frame_id)}><Icon name="close" size={16} /></button>
            </li>
          ))}
        </ul>
        {frames && frames.length > 0 && <button className="link small" onClick={onClearAll}>Remove all</button>}
      </aside>
    </div>
  );
}

function SizePicker({ bands, sizes = {}, onPick }) {
  return (
    <div className="overlay">
      <div className="sheet size-sheet" role="dialog" aria-modal="true" aria-labelledby="size-title">
        <h2 id="size-title">Which frame size fits you?</h2>
        <p className="muted">We only show frames in your size. Glasses you already own often have numbers printed inside
          the arm, like <b className="mono">52 □ 18 140</b>: lens width, bridge and arm length in mm. Pick the size whose lens and bridge are closest.</p>
        <div className="bands">
          {bands.map((b, i) => {
            const z = sizes[b] || {};
            const known = z.frame_width != null;
            return (
              <button key={b} className="band" onClick={() => onPick(b)}
                aria-label={`${cap(b)}${known ? `, about ${z.frame_width} millimetres wide, lens ${z.lens_width}, bridge ${z.bridge}` : ""}`}>
                <GlassesFront total={z.frame_width ?? 124 + i * 6} lens={z.lens_width ?? 48 + i * 2} bridge={z.bridge ?? 18} />
                <span className="band-name">{cap(b)}</span>
                {known ? (
                  <span className="band-mm">
                    <span>{z.frame_width} mm wide</span>
                    <span className="muted">lens {z.lens_width} · bridge {z.bridge}</span>
                  </span>
                ) : <span className="band-mm muted">width not listed</span>}
              </button>
            );
          })}
        </div>
        <p className="tiny muted size-note">Every size is drawn to scale on the same illustrative face (about {FACE_MM} mm across at the temples), so you can compare widths. Frame sizes are the typical (median) sizes in our catalogue; lens height is illustrative. How a frame fits you depends on your own face.</p>
      </div>
    </div>
  );
}

function Filters({ meta, sess, busy, onToggle, write, sid, log, open, onClose, onClearAttr, onClearAll, nActive }) {
  const [budget, setBudget] = useState(sess.budget || "");
  const [text, setText] = useState("");
  const [interp, setInterp] = useState(null);
  const [openSec, setOpenSec] = useState({ shape: true, colour: true, material: false, frame_type: true });

  async function interpret() {
    if (!text.trim()) return;
    setInterp(log("Interpret style text", await api.interpret(sid, text)));
  }

  function Chip({ attr, v }) {
    const on = sess.locks[attr] === v || (sess.allows?.[attr] || []).includes(v), off = (sess.exclusions[attr] || []).includes(v);
    return (
      <span className={`chip ${on ? "on" : ""} ${off ? "off" : ""}`}>
        <button disabled={busy} onClick={() => onToggle(attr, v, "lock")} aria-pressed={on} aria-label={on ? `Remove ${pretty(v)}` : `Only ${pretty(v)}`}>
          {attr === "shape" && <ShapeIcon shape={v} />}
          {attr === "colour" && <i className="swatch" style={{ background: COLOURS[v] || "#999" }} />}
          {cap(v)}
        </button>
        <button className="hide" disabled={busy} onClick={() => onToggle(attr, v, "exclude")} aria-label={off ? `Allow ${pretty(v)}` : `Hide ${pretty(v)}`}
          title={off ? "Show again" : "Never show"}>
          <Icon name={off ? "show" : "hide"} size={15} />
        </button>
      </span>
    );
  }

  return (
    <aside className={`filters ${open ? "open" : ""}`} aria-label="Filters">
      <div className="filters-head">
        <h2>Filters</h2>
        {nActive > 0 && <button className="link" disabled={busy} onClick={onClearAll}>Clear all</button>}
        <button className="icon-btn only-mobile" aria-label="Close filters" onClick={onClose}><Icon name="close" /></button>
      </div>
      <p className="hint">Tick as many values as you like: you see frames matching any of them. Tap again to untick. Use the eye to hide a value; tap the eye again to bring it back.</p>
      <section>
        <h3>Frame size</h3>
        <p className="hint">{sess.band_source === "recorded"
          ? "Your size on file is used until you pick another. Picks always need a size, so we only show frames that fit."
          : "Tap your size again to clear it. Picks need a size, so you'll be asked to choose one."}</p>
        <div className="seg-row">
          {meta.bands.map((b) => {
            const on = sess.band === b;
            const clearable = on && sess.band_source === "chosen";
            return (
              <button key={b} className={`seg ${on ? "on" : ""}`} disabled={busy || (on && !clearable)} aria-pressed={on}
                aria-label={clearable ? `${cap(b)}, selected. Tap to clear size` : on ? `${cap(b)}, size on file` : cap(b)}
                onClick={() => (clearable ? write([{ kind: "clear_size_band" }], "Clear size") : !on && write([{ kind: "size_band", value: b }], `Size ${b}`))}>
                {cap(b)}{on && sess.band_source === "recorded" ? " · on file" : ""}
              </button>
            );
          })}
        </div>
      </section>
      <section>
        <div className="sec-title"><h3>Budget</h3>{sess.budget && <button className="link" disabled={busy} onClick={() => { setBudget(""); write([{ kind: "clear_budget" }], "Clear budget"); }}>Clear</button>}</div>
        {meta.price && (
          <>
            <input id="budget" type="range" aria-label="Maximum price" min={Math.max(100, Math.floor(meta.price.min / 100) * 100)} max={Math.ceil(meta.price.max / 100) * 100} step="100"
              value={budget || meta.price.max} onChange={(e) => setBudget(Number(e.target.value))} />
            <div className="row between">
              <span>Up to <b>{inr(budget || meta.price.max)}</b></span>
              <button className="btn small ghost" disabled={busy || !budget || budget === sess.budget} onClick={() => write([{ kind: "budget", value: budget }], `Budget ${budget}`)}>Apply</button>
            </div>
          </>
        )}
      </section>
      {meta.lock_keys.map((attr) => {
        const n = (sess.locks[attr] ? 1 : 0) + (sess.exclusions[attr] || []).length + (sess.allows?.[attr] || []).length;
        return (
          <section key={attr}>
            <div className="sec-row">
              <button className="sec-toggle" aria-expanded={!!openSec[attr]} onClick={() => setOpenSec((o) => ({ ...o, [attr]: !o[attr] }))}>
                <h3>{cap(attr)}</h3>{n > 0 && <span className="count">{n}</span>}
                <Icon name={openSec[attr] ? "minus" : "plus"} size={16} />
              </button>
              {n > 0 && <button className="link small" disabled={busy} onClick={() => onClearAttr(attr)} aria-label={`Clear ${pretty(attr)} filters`}>Clear</button>}
            </div>
            {openSec[attr] && <div className="chips">{meta.facets[attr].map((v) => <Chip key={v} attr={attr} v={v} />)}</div>}
          </section>
        );
      })}
      <section>
        <h3>Describe what you want</h3>
        <textarea id="style-text" aria-label="Describe what you want" rows="2" value={text} onChange={(e) => setText(e.target.value)} placeholder="Round, not red, under ₹2,500" />
        <button className="btn small ghost" disabled={busy || !text.trim()} onClick={interpret}>Turn into filters</button>
        {interp && (
          <div className="interp">
            {interp.status !== "OK" && <p className="small">{interp.data?.question || (interp.reasons || []).map(pretty).join(" · ")}</p>}
            {(interp.data?.proposed_ops || []).length > 0 && (
              <ul>
                {interp.data.proposed_ops.map((op, i) => (
                  <li key={i}>{op.kind === "budget" ? `Up to ${inr(op.value)}` : `${op.kind === "exclude" ? "Never" : "Only"} ${pretty(op.value)} (${pretty(op.attribute)})`}</li>
                ))}
              </ul>
            )}
            {(interp.data?.proposed_ops || []).length > 0 && (
              <button className="btn small" disabled={busy} onClick={async () => { const r = await write(interp.data.proposed_ops, "Save style filters"); if (r?.status === "OK") { setInterp(null); setText(""); } }}>
                Save {interp.data.proposed_ops.length} filter{interp.data.proposed_ops.length > 1 ? "s" : ""}
              </button>
            )}
            <p className="tiny muted">Nothing is saved until you press Save.</p>
          </div>
        )}
      </section>
    </aside>
  );
}

function ActiveFilters({ sess, busy, onToggle, onBudget, onClearAll }) {
  const items = [];
  for (const [a, v] of Object.entries(sess.locks)) items.push({ key: `l-${a}`, text: `Only ${pretty(v)}`, label: `Remove only ${pretty(v)}`, act: () => onToggle(a, v, "lock") });
  for (const [a, vs] of Object.entries(sess.allows || {})) for (const v of vs || [])
    if (sess.locks[a] !== v) items.push({ key: `a-${a}-${v}`, text: (vs.length > 1 ? "" : "Only ") + pretty(v), label: `Remove only ${pretty(v)}`, act: () => onToggle(a, v, "lock") });
  for (const [a, vs] of Object.entries(sess.exclusions)) for (const v of vs || [])
    items.push({ key: `x-${a}-${v}`, text: `No ${pretty(v)}`, label: `Show ${pretty(v)} again`, act: () => onToggle(a, v, "exclude") });
  if (sess.budget) items.push({ key: "b", text: `Up to ${inr(sess.budget)}`, label: "Remove budget", act: onBudget });
  return (
    <div className="active-filters" role="group" aria-label="Active filters">
      {items.map((it) => (
        <button key={it.key} className="af-chip" disabled={busy} onClick={it.act} aria-label={it.label}>
          {it.text}<Icon name="close" size={14} />
        </button>
      ))}
      <button className="link small" disabled={busy} onClick={onClearAll}>Clear all</button>
    </div>
  );
}

function ResultHeader({ mode, result, sess, busy, onClear, nActive, onFilters, pickView, onPickView, onStore }) {
  const n = result?.data?.frame_ids?.length || 0;
  return (
    <div className="result-head">
      <div>
        <h1>{mode.kind === "search" ? <>“{mode.text}”</> : "Your top picks"}</h1>
        <p className="muted">
          {sess?.band ? `Size ${pretty(sess.band)}` : "Choose a size"} · {n} frame{n === 1 ? "" : "s"}
          {result?.data?.verifier && (result.data.verifier.passed
            ? <span className="ok"> · <Icon name="check" size={14} /> size and filters checked</span>
            : <span className="bad"> · check failed</span>)}
          {busy && " · updating…"}
        </p>
        {mode.kind === "search" && result?.data?.note && <p className="tiny muted">{result.data.note}</p>}
        {mode.kind === "picks" && pickView === "variety" && (
          <p className="tiny muted">Same size and filters, re-ordered so styles repeat less. Not the popularity ranking; similarity uses shape, colour, material and type only.</p>
        )}
      </div>
      <div className="row">
        {onStore && <button className="btn ghost small" onClick={onStore}><Icon name="store" size={16} /> Try in store</button>}
        <button className="btn ghost small only-mobile" onClick={onFilters}>Filters{nActive > 0 ? ` (${nActive})` : ""}</button>
        {mode.kind === "search" && <button className="btn ghost small" onClick={onClear}>Back to top picks</button>}
        {mode.kind === "picks" && (
          <div className="view-toggle" role="group" aria-label="Order picks by">
            {[["popular", "Most popular"], ["variety", "More variety"]].map(([v, t]) => (
              <button key={v} className={pickView === v ? "on" : ""} aria-pressed={pickView === v} disabled={busy}
                onClick={() => pickView !== v && onPickView(v)}>{t}</button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function ProductCard({ f, rank, why, wished, compared, onWish, onCompare, onOpen }) {
  const [hover, setHover] = useState(false);
  const img = hover && f.side_image ? f.side_image : f.image;
  const name = f.frame_name || f.frame_id;
  return (
    <article className="card" onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}>
      <button className="card-media" onClick={onOpen} aria-label={`Open ${name}`}>
        <span className="rank">{rank}</span>
        {img ? <img src={img} alt="" loading="lazy" referrerPolicy="no-referrer" /> : <ShapeIcon shape={f.shape} big />}
        <span className="view3d"><Icon name="rotate" size={14} /> 3D</span>
      </button>
      <button className={`heart ${wished ? "on" : ""}`} onClick={onWish} aria-pressed={wished} aria-label={wished ? "Remove from saved" : "Save"}>
        <Icon name="heart" />
      </button>
      <div className="card-body">
        <button className="name" onClick={onOpen} title={name}>{name}</button>
        <div className="attrs">
          <i className="swatch" style={{ background: COLOURS[f.colour] || "#999" }} />
          {cap(f.shape)} · {cap(f.colour)} · {cap(f.material)}
        </div>
        <div className="row between price-row">
          <b className="price">{inr(f.price_inr)}</b>
          <button className={`compare ${compared ? "on" : ""}`} onClick={onCompare} aria-pressed={compared}>
            <Icon name={compared ? "check" : "plus"} size={14} /> Compare
          </button>
        </div>
        {why && <div className="why" title={why.join("\n")}>Bought {f.past_purchases} times</div>}
      </div>
    </article>
  );
}

function CompareTray({ fs, onClose, onRemove, onOpen }) {
  const rows = [["Price", (f) => inr(f.price_inr)], ["Shape", (f) => cap(f.shape)], ["Colour", (f) => cap(f.colour)],
    ["Material", (f) => cap(f.material)], ["Rim", (f) => cap(f.frame_type)], ["Lens width", (f) => f.lens_width_mm ? `${f.lens_width_mm} mm` : "Not listed"],
    ["Bridge", (f) => f.bridge_mm ? `${f.bridge_mm} mm` : "Not listed"], ["Frame width", (f) => f.frame_width_mm ? `${f.frame_width_mm} mm` : "Not listed"]];
  return (
    <div className="compare-tray" role="region" aria-label="Compare frames">
      <div className="row between"><b>Compare {fs.length} of 3</b><button className="icon-btn" aria-label="Close compare" onClick={onClose}><Icon name="close" /></button></div>
      <div className="scroll">
        <table>
          <thead><tr><th />{fs.map((f) => <th key={f.frame_id}>
            <button className="cmp-img" onClick={() => onOpen(f)} aria-label={`Open ${f.frame_name || f.frame_id}`}>
              {f.image ? <img src={f.image} alt="" referrerPolicy="no-referrer" /> : <ShapeIcon shape={f.shape} big />}
            </button>
            <button className="link tiny" onClick={() => onRemove(f.frame_id)}>Remove</button></th>)}</tr></thead>
          <tbody>{rows.map(([k, fn]) => <tr key={k}><td className="muted">{k}</td>{fs.map((f) => <td key={f.frame_id}>{fn(f)}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </div>
  );
}
