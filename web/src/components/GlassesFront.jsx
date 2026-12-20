// A pair of glasses drawn to scale (mm) on one fixed reference face, used by the size picker.
// Every size uses the same face, so the frame-to-face width shows the difference between sizes.
// Frame widths come from catalogue medians; the face and lens height are illustrative.

export const FACE_MM = 136; // reference face width at the temples (illustrative, not the shopper's face)
const HALF = FACE_MM / 2;
const PD = 63; // reference distance between pupils, mm

function lensPath(x0, lens, lh) {
  // flatter top, fuller rounded bottom: a classic optical lens
  const x1 = x0 + lens, y0 = -lh * 0.42, y1 = lh * 0.58, rt = lens * 0.14, rb = lens * 0.36;
  return `M${x0 + rt},${y0} H${x1 - rt} Q${x1},${y0} ${x1},${y0 + rt} V${y1 - rb} Q${x1},${y1} ${x1 - rb},${y1}
    H${x0 + rb} Q${x0},${y1} ${x0},${y1 - rb} V${y0 + rt} Q${x0},${y0} ${x0 + rt},${y0} Z`;
}

function Face() {
  const side = (s) => `M${s * 58},-52 C${s * 67},-30 ${s * (HALF + 1)},-12 ${s * HALF},10 C${s * (HALF - 1)},30 ${s * 63},44 ${s * 58},56`;
  const ear = (s) => `M${s * (HALF - 1)},-2 C${s * (HALF + 9)},-6 ${s * (HALF + 11)},20 ${s * (HALF - 1)},27`;
  return (
    <g className="face" fill="none" strokeLinecap="round">
      <path className="face-fill" stroke="none"
        d={`M-58,-52 C-67,-30 ${-(HALF + 1)},-12 ${-HALF},10 C${-(HALF - 1)},30 -63,44 -58,56 L58,56
            C63,44 ${HALF - 1},30 ${HALF},10 C${HALF + 1},-12 67,-30 58,-52 Q0,-66 -58,-52 Z`} />
      <path d={side(-1)} strokeWidth="1.6" />
      <path d={side(1)} strokeWidth="1.6" />
      <path d={ear(-1)} strokeWidth="1.6" />
      <path d={ear(1)} strokeWidth="1.6" />
      <path d={`M${-PD / 2 - 13},-15 Q${-PD / 2},-20 ${-PD / 2 + 11},-15 M${PD / 2 - 11},-15 Q${PD / 2},-20 ${PD / 2 + 13},-15`} strokeWidth="1.8" />
      <ellipse cx={-PD / 2} cy="0" rx="5.5" ry="2.6" className="eye" />
      <ellipse cx={PD / 2} cy="0" rx="5.5" ry="2.6" className="eye" />
      <path d="M-1,6 Q-3,22 -7,29 Q0,33 7,29" strokeWidth="1.5" />
    </g>
  );
}

export default function GlassesFront({ total = 136, lens = 52, bridge = 18, width = 160 }) {
  const lh = lens * 0.7;
  const inner = bridge / 2;
  const outer = Math.max(inner + lens + 2, total / 2);
  const top = -lh * 0.42;
  const hinge = top + 4;
  return (
    <svg viewBox="-84 -30 168 62" width={width} aria-hidden="true" className="glasses-front">
      <Face />
      <g fill="none" stroke="currentColor" strokeLinejoin="round" strokeLinecap="round">
        {/* temples run from the hinges back to the ears: outward on a narrow frame, inward on a wide one */}
        <path d={`M${-outer},${hinge} L${-HALF - 2},2 M${outer},${hinge} L${HALF + 2},2`} strokeWidth="1.8" className="temple" />
        <path d={lensPath(-inner - lens, lens, lh)} strokeWidth="2.8" className="lens" />
        <path d={lensPath(inner, lens, lh)} strokeWidth="2.8" className="lens" />
        <path d={`M${-inner},${top + 4} Q0,${top - 1} ${inner},${top + 4}`} strokeWidth="2.5" />
        <path d={`M${-inner - lens},${hinge} H${-outer} M${inner + lens},${hinge} H${outer}`} strokeWidth="2.8" />
      </g>
    </svg>
  );
}
