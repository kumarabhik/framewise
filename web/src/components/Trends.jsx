import { useEffect, useMemo, useState } from "react";
import { api, inr, pretty } from "../api";
import Icon from "./Icon";

// Trends view: what social posts talk about, matched to exact catalogue facts. Advisory only (Engine B):
// it is a separate page, it never changes the picks, and its status labels are unscored estimates.

const STATUS = {
  gap: { text: "Not in catalogue", cls: "gap" },
  rising: { text: "Selling faster", cls: "rising" },
  fading: { text: "Cooling", cls: "fading" },
  steady: { text: "Steady", cls: "steady" },
};
const statusOf = (t) => STATUS[t.status_estimate] || { text: "Too few orders to tell", cls: "unknown" };
const FILTERS = [["all", "All"], ["gap", "Not in catalogue"], ["rising", "Selling faster"], ["steady", "Steady"], ["fading", "Cooling"]];

export default function Trends() {
  const [data, setData] = useState(null);
  const [filter, setFilter] = useState("all");
  const [sel, setSel] = useState(null);

  useEffect(() => { api.trends().then(setData); }, []);

  const themes = useMemo(() => {
    if (!data?.available) return [];
    return data.themes.filter((t) => filter === "all" || t.status_estimate === filter);
  }, [data, filter]);

  if (!data) return <div className="trends"><div className="grid">{Array.from({ length: 6 }).map((_, i) => <div key={i} className="card skeleton" />)}</div></div>;
  if (data.status === "ERROR") return <div className="trends"><p className="note">Couldn't load trends: {(data.reasons || []).join(" · ")}</p></div>;
  if (!data.available) {
    return (
      <div className="trends">
        <h1 className="trends-title">Trends</h1>
        <p className="note">No trend report yet. Run <code>{data.how}</code>, then restart the server.</p>
      </div>
    );
  }

  const s = data.stats;
  const window = data.source?.posts_window;
  return (
    <div className="trends">
      <div className="trends-head">
        <div>
          <h1 className="trends-title">What people are talking about</h1>
          <p className="muted">
            {s.posts_on_topic.toLocaleString("en-IN")} eyewear posts{window ? ` from ${window[0]} to ${window[1]}` : ""}, grouped into {s.themes_kept} themes
            and matched to the Track 2 catalogue. Orders are counted up to {s.cutoff}.
          </p>
        </div>
        <aside className="trends-notice" role="note">
          <Icon name="info" size={16} />
          <span>This page is separate from your picks and never changes their order. Statuses are estimates and are not scored.
            It uses the Track 2 catalogue, which is not the shop catalogue.</span>
        </aside>
      </div>

      <div className="trends-filters" role="group" aria-label="Filter themes">
        {FILTERS.map(([k, label]) => {
          const n = k === "all" ? data.themes.length : data.themes.filter((t) => t.status_estimate === k).length;
          return (
            <button key={k} className={`tchip ${filter === k ? "on" : ""}`} aria-pressed={filter === k} onClick={() => setFilter(k)}>
              {label} <span className="count">{n}</span>
            </button>
          );
        })}
      </div>

      <div className="trend-grid">
        {themes.map((t) => (
          <ThemeCard key={t.theme} t={t} products={data.products} open={sel === t.theme}
            onToggle={() => setSel(sel === t.theme ? null : t.theme)}
            segments={data.segments.filter((x) => x.theme === t.theme)} />
        ))}
        {!themes.length && <p className="note">No themes with this status.</p>}
      </div>
    </div>
  );
}

function StanceBar({ stance, n }) {
  const parts = [["endorse", "Like it"], ["want", "Want it"], ["dismiss", "Over it"]];
  return (
    <div className="stance" aria-label={parts.map(([k, l]) => `${l} ${stance[k] || 0}`).join(", ")}>
      <div className="stance-bar">
        {parts.map(([k]) => (stance[k] ? <span key={k} className={`st-${k}`} style={{ flexGrow: stance[k] }} /> : null))}
      </div>
      <div className="stance-legend">
        {parts.map(([k, l]) => <span key={k}><i className={`st-${k}`} />{l} {stance[k] || 0}</span>)}
        <span className="muted">of {n}</span>
      </div>
    </div>
  );
}

function ThemeCard({ t, products, segments, open, onToggle }) {
  const st = statusOf(t);
  const tops = (t.top_products || []).map((id) => products[id]).filter(Boolean).slice(0, 4);
  return (
    <article className={`trend-card ${open ? "open" : ""}`}>
      <header className="trend-card-head">
        <h2>{t.label}</h2>
        <span className={`tbadge ${st.cls}`}>{st.text}</span>
      </header>
      <p className="trend-meta">
        {t.n_posts} posts · {t.engagement.toLocaleString("en-IN")} interactions
        {t.momentum_vs_catalogue != null && <> · sales pace {t.momentum_vs_catalogue.toFixed(2)}× the catalogue</>}
      </p>
      <StanceBar stance={t.stance} n={t.n_posts} />

      {t.gap ? (
        <p className="gap-line">
          No product in the catalogue matches this yet.
          {t.stance.want ? ` ${t.stance.want} post${t.stance.want > 1 ? "s" : ""} asked where to buy one.` : ""}
          {t.n_products_launching_after_cutoff ? ` ${t.n_products_launching_after_cutoff} launch after the cut-off.` : ""}
        </p>
      ) : (
        <div className="trend-products">
          {tops.map((p) => (
            <figure key={p.product_id} title={p.name}>
              <div className="tp-img">{p.image ? <img src={p.image} alt="" loading="lazy" referrerPolicy="no-referrer" /> : <span>{pretty(p.shape)}</span>}</div>
              <figcaption>{inr(p.price_inr)}</figcaption>
            </figure>
          ))}
          <span className="muted tp-more">{t.n_products_available} matching</span>
        </div>
      )}

      <ul className="quotes">
        {t.evidence.slice(0, open ? 5 : 2).map((e) => (
          <li key={e.post_id}>
            <q>{e.excerpt}</q>
            <span className="muted">{pretty(e.source_type)} · {e.published_at.slice(0, 10)}</span>
          </li>
        ))}
      </ul>

      <button className="link" aria-expanded={open} onClick={onToggle}>
        {open ? "Show less" : t.gap ? "Show more posts" : "Show more posts and price × size coverage"}
      </button>
      {open && !t.gap && <SegmentGrid segments={segments} />}
    </article>
  );
}

function SegmentGrid({ segments }) {
  if (!segments.length) return <p className="note">No price and size breakdown for this theme.</p>;
  const tiers = [...new Set(segments.map((s) => s.price_tier))];
  const sizes = [...new Set(segments.map((s) => s.frame_size))];
  const get = (p, z) => segments.find((s) => s.price_tier === p && s.frame_size === z)?.n_products ?? 0;
  return (
    <div className="seg-wrap">
      <table className="seg-table">
        <caption>Products available, by price (₹) and frame size. Cells with 0 are gaps.</caption>
        <thead><tr><th scope="col">Price</th>{sizes.map((z) => <th key={z} scope="col">{z}</th>)}</tr></thead>
        <tbody>
          {tiers.map((p) => (
            <tr key={p}>
              <th scope="row">{p}</th>
              {sizes.map((z) => { const n = get(p, z); return <td key={z} className={n ? "" : "zero"}>{n}</td>; })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
