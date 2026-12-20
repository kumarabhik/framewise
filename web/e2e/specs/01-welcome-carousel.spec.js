// 1. Welcome page "Most popular" carousel: 10 slides, auto-advance ~2 s, manual Next restarts the timer.
// Timings are measured in the page with performance.now() on the "n/10" counter (MutationObserver).
import { test, expect, openWelcome } from "./helpers.js";

test("welcome carousel: 10 slides, auto interval, Next restarts the 2 s timer", async ({ page }, testInfo) => {
  await openWelcome(page);
  const carousel = page.getByRole("region", { name: /Most popular frames/ });
  await expect(carousel).toBeVisible();
  await expect(carousel.getByRole("button", { name: /^(Slide|Show number) \d+$/ })).toHaveCount(10);
  const counter = carousel.getByText(/(^|· )\d+\/10$/);
  await expect(counter).toBeVisible();

  // Record every counter change with an in-page timestamp.
  await counter.evaluate((el) => {
    window.__fwTicks = [];
    const read = () => (el.textContent.match(/(\d+)\/(\d+)/) || [])[1];
    let last = read();
    new MutationObserver(() => {
      const v = read();
      if (v !== last) { window.__fwTicks.push({ v: Number(v), t: performance.now() }); last = v; }
    }).observe(el, { childList: true, characterData: true, subtree: true });
  });

  await page.waitForTimeout(9_000); // ~4 auto changes
  const auto = await page.evaluate(() => window.__fwTicks.slice());
  expect(auto.length, "carousel should advance by itself").toBeGreaterThanOrEqual(3);
  const intervals = auto.slice(1).map((x, i) => x.t - auto[i].t);
  testInfo.annotations.push({ type: "auto-intervals-ms", description: intervals.map((x) => x.toFixed(0)).join(", ") });
  for (const iv of intervals) {
    expect(iv, `auto interval ${iv.toFixed(0)} ms`).toBeGreaterThanOrEqual(1900);
    expect(iv, `auto interval ${iv.toFixed(0)} ms`).toBeLessThanOrEqual(2600);
  }

  // Manual Next: click from inside the page so the click time and the ticks share one clock.
  const next = carousel.getByRole("button", { name: "Next", exact: true });
  await expect(next).toBeVisible();
  // Click ~1.2 s into a slide, so a timer that is NOT restarted would fire ~0.8 s after the click.
  await page.evaluate(() => new Promise((res) => {
    const last = window.__fwTicks.at(-1).t;
    const wait = Math.max(0, last + 1200 - performance.now());
    setTimeout(res, wait);
  }));
  const before = await page.evaluate(() => window.__fwTicks.length);
  const clickAt = await next.evaluate((b) => { const t = performance.now(); b.click(); return t; });
  await page.waitForTimeout(4_000);
  const after = await page.evaluate((n) => window.__fwTicks.slice(n), before);
  // first change after the click is the manual one; the next is the first auto change
  expect(after.length, "manual change + at least one auto change").toBeGreaterThanOrEqual(2);
  const manualLag = after[0].t - clickAt;
  const autoAfterClick = after[1].t - clickAt;
  testInfo.annotations.push({ type: "manual-change-lag-ms", description: manualLag.toFixed(0) });
  testInfo.annotations.push({ type: "first-auto-change-after-click-ms", description: autoAfterClick.toFixed(0) });
  expect(manualLag, "Next should change the slide immediately").toBeLessThan(500);
  expect(autoAfterClick, "timer must restart on a manual click").toBeGreaterThanOrEqual(1800);
});
