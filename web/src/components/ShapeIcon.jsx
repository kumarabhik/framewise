// Small line icon of a lens pair for each catalogue shape.
const PATHS = {
  round: <><circle cx="9" cy="12" r="6" /><circle cx="27" cy="12" r="6" /></>,
  oval: <><ellipse cx="9" cy="12" rx="7" ry="4.6" /><ellipse cx="27" cy="12" rx="7" ry="4.6" /></>,
  rectangle: <><rect x="2" y="8" width="14" height="8" rx="2.5" /><rect x="20" y="8" width="14" height="8" rx="2.5" /></>,
  square: <><rect x="3" y="6" width="12" height="11" rx="2.5" /><rect x="21" y="6" width="12" height="11" rx="2.5" /></>,
  cat_eye: <><path d="M2 9 Q9 7 16 9 Q15 17 8 16 Q3 15 2 9Z" /><path d="M34 9 Q27 7 20 9 Q21 17 28 16 Q33 15 34 9Z" /></>,
  aviator: <><path d="M2 8 H16 Q16 18 9 18 Q2 18 2 8Z" /><path d="M20 8 H34 Q34 18 27 18 Q20 18 20 8Z" /></>,
  geometric: <><path d="M5 6 H13 L16 12 L13 18 H5 L2 12Z" /><path d="M23 6 H31 L34 12 L31 18 H23 L20 12Z" /></>,
  clubmaster: <><path d="M2 8 H16" strokeWidth="3" /><path d="M20 8 H34" strokeWidth="3" /><path d="M3 9 Q3 17 9 17 Q15 17 15 9" /><path d="M21 9 Q21 17 27 17 Q33 17 33 9" /></>,
};

export default function ShapeIcon({ shape, big = false }) {
  return (
    <svg className={`shape-icon ${big ? "big" : ""}`} viewBox="0 0 36 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden>
      {PATHS[shape] || PATHS.rectangle}
      <path d="M16 11 Q18 9 20 11" />
    </svg>
  );
}
