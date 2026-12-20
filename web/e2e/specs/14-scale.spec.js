// 14. Size picker scale preservation (combined design §7, relative mode).
// For every band with a known width, the rendered frame-front width (lenses + bridge + end pieces, temples and the
// reference face excluded) divided by the band's mm width from /api/meta must be the same across bands, within 2%.
// Then the same checker is shown to FAIL on deliberately broken inputs: equal widths for all bands (the
// "147 mm drawn as 131 mm" defect) and one drawing shrunk in the live DOM.
// SVG geometry has no roles, so the frame-front paths are selected by their component classes (the one exception).
import { test, expect, openWelcome } from "./helpers.js";

const TOL = 0.02;
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1).replace(/_/g, " ");

/** Pure checker: px/mm ratio of each band relative to the median band. Returns failures (empty = scale preserved). */
export function scaleFailures(rows, tol = TOL) {
  const ratios = rows.map((r) => r.px / r.mm);
  const ref = [...ratios].sort((a, b) => a - b)[Math.floor(ratios.length / 2)];
  return rows.flatMap((r, i) => {
    const dev = ratios[i] / ref - 1;
    return Math.abs(dev) > tol ? [`${r.band}: ${r.px.toFixed(1)} px for ${r.mm} mm, ${(dev * 100).toFixed(1)}% off scale`] : [];
  });
}

/** Rendered width (CSS px) of the frame front in each band button of the size picker. */
async function measure(page, bands) {
  const out = [];
  for (const b of bands) {
    const btn = page.getByRole("button", { name: new RegExp(`^${cap(b)}, about \\d+ millimetres wide`) });
    await expect(btn).toBeVisible();
    const px = await btn.evaluate((el) => {
      const paths = el.querySelectorAll("svg.glasses-front > g:not(.face) path:not(.temple)");
      if (!paths.length) return null;
      let lo = Infinity, hi = -Infinity;
      for (const p of paths) { const r = p.getBoundingClientRect(); lo = Math.min(lo, r.left); hi = Math.max(hi, r.right); }
      return hi - lo;
    });
    out.push({ band: b, px });
  }
  return out;
}

async function openPicker(page) {
  await openWelcome(page);
  await page.getByRole("button", { name: "Continue as guest" }).click();
  await expect(page.getByRole("heading", { name: /frame size fits you/ })).toBeVisible();
}

for (const width of [1440, 400]) {
  test(`size picker draws every band to the same scale @${width}px`, async ({ page, request }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const meta = await (await request.get("/api/meta")).json();
    const known = meta.bands.filter((b) => meta.band_sizes?.[b]?.frame_width != null);
    test.skip(known.length < 2, "fewer than two bands have a catalogue frame width");
    await openPicker(page);

    const rows = (await measure(page, known)).map((r) => ({ ...r, mm: meta.band_sizes[r.band].frame_width }));
    testInfo.annotations.push({ type: `widths@${width}`, description: rows.map((r) => `${r.band} ${r.mm}mm=${r.px.toFixed(1)}px`).join(", ") });
    expect(rows.every((r) => r.px > 0), "every band drawing measured").toBe(true);
    // the accessible name states the same mm as /api/meta
    for (const r of rows) {
      await expect(page.getByRole("button", { name: new RegExp(`^${cap(r.band)}, about ${r.mm} millimetres wide`) })).toHaveCount(1);
    }
    expect(scaleFailures(rows), "px/mm equal across bands within 2%").toEqual([]);
    // ordering sanity: wider in mm is never drawn narrower
    const byMm = [...rows].sort((a, b) => a.mm - b.mm);
    for (let i = 1; i < byMm.length; i++) expect(byMm[i].px).toBeGreaterThanOrEqual(byMm[i - 1].px - 0.5);

    // --- broken comparisons must fail ---
    // (1) equal widths for every band: e.g. a 147 mm frame drawn as wide as a 131 mm one
    const equal = rows.map((r) => ({ ...r, px: rows[0].px }));
    expect(scaleFailures(equal).length, "equal drawn widths are flagged").toBeGreaterThan(0);
    // (2) the documented defect in numbers: 147 mm drawn at the 131 mm width
    expect(scaleFailures([{ band: "a", mm: 131, px: 131 }, { band: "b", mm: 147, px: 131 }, { band: "c", mm: 136, px: 136 }]))
      .toHaveLength(1);
    // (3) live DOM: shrink the widest band's drawing by 10% and re-measure: the checker must flag exactly it
    const widest = byMm[byMm.length - 1].band;
    await page.getByRole("button", { name: new RegExp(`^${cap(widest)}, about`) }).evaluate((el) => {
      const svg = el.querySelector("svg.glasses-front");
      svg.style.width = `${svg.getBoundingClientRect().width * 0.9}px`;
      svg.style.maxWidth = "none";
    });
    const broken = (await measure(page, known)).map((r) => ({ ...r, mm: meta.band_sizes[r.band].frame_width }));
    const f = scaleFailures(broken);
    expect(f.length, `shrunk ${widest} drawing is flagged`).toBe(1);
    expect(f[0]).toContain(widest);
  });
}
