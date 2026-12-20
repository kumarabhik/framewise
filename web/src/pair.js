// Combined design §4 (Innovation 1, factual baseline only): compare printed arm numbers with a frame.
// Differences only, from values both sides actually have. No fit score, no comfort claim, and no overall frame
// width: it cannot be derived from lens + bridge (end pieces are not printed on the arm).

export const PAIR_LIMITS = { lens: [30, 70], bridge: [10, 30], temple: [110, 165] };

// "52 □ 18 140", "52-18-140", "52 18 145" -> {lens, bridge, temple} | {error}
export function parseArmCode(text) {
  const nums = String(text || "").match(/\d+(?:\.\d+)?/g) || [];
  if (nums.length !== 3) return { error: "Type the three numbers printed inside the arm, like 52 □ 18 140." };
  const [lens, bridge, temple] = nums.map(Number);
  const pair = { lens, bridge, temple };
  for (const [k, [lo, hi]] of Object.entries(PAIR_LIMITS))
    if (!(pair[k] >= lo && pair[k] <= hi)) return { error: `${k === "temple" ? "Arm length" : k[0].toUpperCase() + k.slice(1)} ${pair[k]} mm looks unusual (expected ${lo}–${hi}). Check the order: lens, bridge, arm.` };
  return pair;
}

function word(d, unit, more, less) {
  const a = Math.abs(Math.round(d * 10) / 10);
  return d === 0 ? null : `${a} ${unit} ${d > 0 ? more : less}`;
}

// Differences of frame `f` relative to the reference (old pair or original frame).
export function differences(ref, f) {
  const rows = [
    ["Lens width", ref.lens, f.lens_width_mm, "wider", "narrower"],
    ["Bridge", ref.bridge, f.bridge_mm, "wider", "narrower"],
    ["Arm", ref.temple, f.temple_length_mm, "longer", "shorter"],
  ];
  return rows.map(([label, a, b, more, less]) => {
    if (a == null || b == null) return { label, text: "Not listed", known: false };
    const d = b - a;
    return { label, text: d === 0 ? "Same" : word(d, "mm", more, less), known: true, delta: d };
  });
}

// One short line for an alternative vs the original frame: only known, non-trivial facts.
// The price difference always shows (it is often why the alternative was offered); up to 2 size facts follow.
export function diffLine(orig, f) {
  const out = [];
  if (orig.price_inr != null && f.price_inr != null && orig.price_inr !== f.price_inr) {
    const d = f.price_inr - orig.price_inr;
    out.push(`₹${Math.abs(d).toLocaleString("en-IN")} ${d > 0 ? "more" : "less"}`);
  }
  const ref = { lens: orig.lens_width_mm, bridge: orig.bridge_mm, temple: orig.temple_length_mm };
  const ds = differences(ref, f).filter((r) => r.known);
  const sizes = [];
  const same = ds.filter((r) => r.delta === 0).map((r) => r.label.toLowerCase());
  if (same.length) sizes.push(`same ${same.join(" and ")}`);
  for (const r of ds.filter((r) => r.delta !== 0)) sizes.push(`${r.label.toLowerCase()} ${r.text}`);
  const line = [...out, ...sizes.slice(0, 2)].join(" · ");
  return line ? line[0].toUpperCase() + line.slice(1) : "";
}
