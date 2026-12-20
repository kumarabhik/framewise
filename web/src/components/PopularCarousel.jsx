// "Most popular" auto-playing carousel (IMDB-style): one featured slide + "Up next" list.
// Each slide shows for SLIDE_MS. The timer and the progress-bar animation are both keyed by (index, tick), so ANY
// slide change — auto, arrow, bar, swipe, keyboard, "up next" click — restarts them at zero.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, inr, pretty } from "../api";
import { COLOURS } from "./Glasses3D";
import Icon from "./Icon";
import ShapeIcon from "./ShapeIcon";

const SLIDE_MS = 2000;
const cap = (s) => (s ? pretty(s).replace(/^./, (c) => c.toUpperCase()) : "");

export default function PopularCarousel({ band, onOpen, skip = 0 }) {
  const [data, setData] = useState(null);
  const [idx, setIdx] = useState(0);
  const [tick, setTick] = useState(0); // bumps on manual moves so the timer restarts even on the same index
  const drag = useRef(null);

  useEffect(() => {
    setData(null);
    api.popular(band, skip).then((r) => { setData(r); setIdx(0); setTick((t) => t + 1); });
  }, [band, skip]);

  const n = data?.frames?.length || 0;
  const go = useCallback((i) => { if (n) { setIdx(((i % n) + n) % n); setTick((t) => t + 1); } }, [n]);
  const next = useCallback(() => go(idx + 1), [go, idx]);
  const prev = useCallback(() => go(idx - 1), [go, idx]);

  useEffect(() => {
    if (n < 2) return undefined;
    const t = setTimeout(() => setIdx((i) => (i + 1) % n), SLIDE_MS);
    return () => clearTimeout(t);
  }, [idx, tick, n]);

  const onKey = (e) => {
    if (e.key === "ArrowRight") { e.preventDefault(); next(); }
    if (e.key === "ArrowLeft") { e.preventDefault(); prev(); }
  };
  const onDown = (e) => { drag.current = e.clientX; };
  const onUp = (e) => {
    if (drag.current == null) return;
    const dx = e.clientX - drag.current;
    drag.current = null;
    if (Math.abs(dx) > 50) (dx < 0 ? next : prev)();
  };

  if (!data) return <div className="pop pop-loading" aria-busy="true" />;
  if (!n) return null;
  const upNext = [1, 2, 3].map((k) => data.frames[(idx + k) % n]).filter((f, i, a) => n > 1 && a.indexOf(f) === i);

  return (
    <section className="pop" tabIndex={0} onKeyDown={onKey} aria-roledescription="carousel"
      aria-label={`${skip ? "More popular frames" : "Most popular frames"}, ${data.scope}`} onMouseLeave={() => { drag.current = null; }}>
      <div className="pop-head">
        <h2>{skip ? "More popular frames" : "Most popular"} <span className="muted">{band ? `in size ${pretty(band)}` : "right now"}</span></h2>
        <div className="pop-ctrl">
          <span className="muted counter" aria-live="polite">{idx + 1}/{n}</span>
          <button className="round-btn" onClick={prev} aria-label="Previous"><Icon name="left" /></button>
          <button className="round-btn" onClick={next} aria-label="Next"><Icon name="right" /></button>
        </div>
      </div>
      <div className="pop-bars">
        {data.frames.map((f, i) => (
          <button key={f.frame_id} className={`bar ${i < idx ? "done" : ""}`} onClick={() => go(i)} aria-label={`Show number ${i + 1}`}>
            {i === idx && <i key={`${idx}-${tick}`} className="fill" style={{ animationDuration: `${SLIDE_MS}ms` }} />}
          </button>
        ))}
      </div>
      <div className="pop-body">
        <div className="pop-stage" onPointerDown={onDown} onPointerUp={onUp}>
          <div className="pop-track" style={{ transform: `translateX(-${idx * 100}%)` }}>
            {data.frames.map((f, i) => (
              <article key={f.frame_id} className="pop-slide" aria-hidden={i !== idx}>
                <div className="pop-img">
                  {f.image ? <img src={f.image} alt={f.frame_name || f.frame_id} draggable="false" referrerPolicy="no-referrer" />
                    : <ShapeIcon shape={f.shape} big />}
                </div>
                <div className="pop-info">
                  <span className="pop-rank">No. {skip + i + 1}</span>
                  <h3>{f.frame_name || f.frame_id}</h3>
                  <p className="attrs">
                    <i className="swatch" style={{ background: COLOURS[f.colour] || "#999" }} />
                    {cap(f.shape)} · {cap(f.colour)} · {cap(f.material)} · {cap(f.size_band)}
                  </p>
                  <p className="pop-price"><b>{inr(f.price_inr)}</b><span className="muted">Bought {f.past_purchases} times</span></p>
                  {onOpen && <button className="btn" tabIndex={i === idx ? 0 : -1} onClick={() => onOpen(f)}>View details and 3D</button>}
                </div>
              </article>
            ))}
          </div>
        </div>
        {upNext.length > 0 && (
          <aside className="pop-next" aria-label="Up next">
            <h3>Up next</h3>
            {upNext.map((f) => {
              const i = data.frames.indexOf(f);
              return (
                <button key={f.frame_id} className="pop-next-item" onClick={() => go(i)}>
                  <span className="thumb">{f.image ? <img src={f.image} alt="" referrerPolicy="no-referrer" /> : <ShapeIcon shape={f.shape} big />}</span>
                  <span className="nx-text"><span className="muted tiny">No. {skip + i + 1}</span><span className="nx-name">{f.frame_name || f.frame_id}</span>
                    <b>{inr(f.price_inr)}</b></span>
                </button>
              );
            })}
          </aside>
        )}
      </div>
    </section>
  );
}
