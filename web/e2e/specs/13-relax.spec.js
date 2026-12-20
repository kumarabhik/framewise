// 13. "Smallest change to see more" (combined design §5). A guest picks Medium, hides black, ticks "Only clubmaster" and
// drags the budget to the minimum until 0 frames match. The offers shown must be exactly the API's offers, never
// a size change or a hidden value; tapping one brings results back and the active filters show the change.
import { test, expect, openWelcome, productCards, settle } from "./helpers.js";

const MOBILE = 901;
const digits = (s) => String(s).replace(/[^\d]/g, "");
const filtersPanel = (page) => page.getByRole("complementary", { name: "Filters" });
const relaxSection = (page) => page.getByRole("region", { name: "Smallest change to see more" });

async function guarded(page, click) {
  const rec = page.waitForResponse((r) => /\/(recommend|variety)$/.test(new URL(r.url()).pathname) && r.request().method() === "POST");
  await click();
  await rec;
  await settle(page);
}

for (const width of [1440, 400]) {
  const mobile = width < MOBILE;

  test(`zero results -> one-change offers -> apply one @${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    await openWelcome(page);
    await page.getByRole("button", { name: "Continue as guest" }).click();
    await page.getByRole("button", { name: /^medium\b/i }).first().click();
    await expect(productCards(page)).toHaveCount(10, { timeout: 30_000 });

    if (mobile) await page.getByRole("button", { name: /^Filters( \(\d+\))?$/ }).click();
    const f = filtersPanel(page);
    await guarded(page, () => f.getByRole("button", { name: "Hide black", exact: true }).click());
    await guarded(page, () => f.getByRole("button", { name: /^Only clubmaster$/i }).click());
    const slider = f.getByRole("slider", { name: "Maximum price" });
    const min = await slider.getAttribute("min");
    await slider.fill(min);
    const relaxResp = page.waitForResponse((r) => r.url().includes("/relaxations") && r.request().method() === "GET");
    await guarded(page, () => f.getByRole("button", { name: "Apply", exact: true }).click());
    const relax = await (await relaxResp).json();
    if (mobile) await f.getByRole("button", { name: "Close filters" }).click();

    // 0 results now, and the offers section is shown
    const d = relax.data;
    testInfo.annotations.push({ type: "relax", description: JSON.stringify({ budget_min: min, eligible_now: d.eligible_now,
      blocked_by: d.blocked_by, offers: d.offers.map((o) => `${o.kind}:${o.attribute ?? ""}:${o.value}->${o.eligible_after}`) }) });
    expect(relax.status).toBe("OK");
    expect(d.eligible_now).toBe(0);
    await expect(productCards(page)).toHaveCount(0);
    const sec = relaxSection(page);
    await expect(sec).toBeVisible();
    expect(d.offers.length).toBeGreaterThan(0);

    // the UI shows exactly the API's offers, and none touches size or a hidden value
    const buttons = sec.getByRole("button", { name: /^Apply: / });
    await expect(buttons).toHaveCount(d.offers.length);
    const labels = await buttons.evaluateAll((bs) => bs.map((b) => b.getAttribute("aria-label")));
    for (const [i, o] of d.offers.entries()) {
      expect(["raise_budget", "also_allow"]).toContain(o.kind);
      expect(o.ops.map((op) => op.kind)).not.toContain("size_band");
      expect(o.ops.map((op) => op.kind)).not.toContain("clear_size_band");
      expect(o.value).not.toBe("black");
      expect(labels[i]).not.toMatch(/\b(size|narrow|medium|wide|hide|black)\b/i);
      if (o.kind === "raise_budget") expect(digits(labels[i])).toContain(digits(o.value));
      else expect(labels[i].toLowerCase()).toContain(String(o.value).replace(/_/g, " "));
    }
    await expect(sec.getByRole("button", { name: /hide|show .* again/i })).toHaveCount(0);

    // tap the budget offer when there is one, else the first
    const pick = Math.max(0, d.offers.findIndex((o) => o.kind === "raise_budget"));
    const o = d.offers[pick];
    testInfo.annotations.push({ type: "applied", description: labels[pick] });
    await guarded(page, () => buttons.nth(pick).click());
    await expect(productCards(page)).toHaveCount(Math.min(10, o.eligible_after));

    const active = page.getByRole("group", { name: "Active filters" });
    if (o.kind === "raise_budget") {
      const chip = active.getByRole("button", { name: "Remove budget" });
      await expect(chip).toBeVisible();
      expect(digits(await chip.innerText())).toBe(digits(o.value));
    } else {
      await expect(active.getByRole("button", { name: new RegExp(`^Remove only ${String(o.value).replace(/_/g, " ")}$`, "i") })).toBeVisible();
    }
    await expect(active.getByRole("button", { name: /^Show black again$/i })).toBeVisible(); // the hide still applies
    await expect(active.getByRole("button", { name: /^Remove only clubmaster$/i })).toBeVisible(); // the "Only" still applies
    await expect(relaxSection(page)).toHaveCount(o.eligible_after >= 10 ? 0 : 1);
  });
}
