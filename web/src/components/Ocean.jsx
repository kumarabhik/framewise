// Decorative moving sea. Pure SVG + CSS transforms (GPU-cheap), aria-hidden, and frozen when the user
// prefers reduced motion (see .ocean rules in styles.css). Each wave path is two identical periods wide, so
// sliding it by -50% loops without a seam.

const PERIOD = 1200;

function wavePath(amp, base, phase, harmonics = 2) {
  const pts = [];
  for (let x = 0; x <= PERIOD * 2; x += 20) {
    const t = (x / PERIOD) * Math.PI * 2;
    let y = Math.sin(2 * t + phase) * amp;
    if (harmonics > 1) y += Math.sin(3 * t + phase * 1.7) * amp * 0.3;
    pts.push(`${x},${(base + y).toFixed(1)}`);
  }
  return `M0,200 L${pts.join(" L")} L${PERIOD * 2},200 Z`;
}

const LAYERS = [
  { amp: 26, base: 70, phase: 0.0, cls: "w1" },
  { amp: 20, base: 105, phase: 1.3, cls: "w2" },
  { amp: 14, base: 140, phase: 2.6, cls: "w3" },
];
const PATHS = LAYERS.map((l) => ({ ...l, d: wavePath(l.amp, l.base, l.phase) }));

export default function Ocean({ variant = "hero" }) {
  return (
    <div className={`ocean ocean-${variant}`} aria-hidden="true">
      {variant === "hero" && <div className="ripples" />}
      <svg className="waves" viewBox={`0 0 ${PERIOD} 200`} preserveAspectRatio="none">
        {PATHS.map((p) => (
          <g key={p.cls} className={`wave ${p.cls}`}>
            <path d={p.d} />
          </g>
        ))}
      </svg>
    </div>
  );
}
