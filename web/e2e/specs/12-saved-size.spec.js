// 12. Size clear (guest), size on file (known shopper) and the Saved frames dialog, at desktop and mobile widths.
// Selectors use roles and accessible names only. Saved frames live in this browser's localStorage (fresh per test).
import { test, expect, openWelcome, openShop, productCards, productDialog, picksHeading, settle, shopperButtons } from "./helpers.js";

const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1).replace(/_/g, " ");
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const sizeHeading = (page) => page.getByRole("heading", { name: /frame size fits you/ });
const filtersPanel = (page) => page.getByRole("complementary", { name: "Filters" });
const filtersButton = (page) => page.getByRole("button", { name: /^Filters( \(\d+\))?$/ });
const savedButton = (page) => page.getByRole("button", { name: /^Saved frames, \d+$/ });
const savedDialog = (page) => page.getByRole("dialog", { name: "Saved frames" });
const MOBILE = 901; // styles.css: the filter drawer is used below 901 px

for (const width of [1440, 400]) {
  const mobile = width < MOBILE;

  test(`guest: clear the chosen size, picker returns, pick again @${width}px`, async ({ page, request }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    // Narrow then Medium (odin bands); a config without "narrow" (fixture: small/medium/large) uses another band.
    const { bands } = await (await request.get("/api/meta")).json();
    const first = bands.includes("narrow") ? "narrow" : bands.find((b) => b !== "medium");
    testInfo.annotations.push({ type: "bands", description: `${first} -> medium` });
    await openWelcome(page);
    await page.getByRole("button", { name: "Continue as guest" }).click();
    await expect(sizeHeading(page)).toBeVisible();
    await page.getByRole("button", { name: new RegExp(`^${esc(cap(first))}\\b`, "i") }).first().click();
    await expect(picksHeading(page)).toBeVisible();
    await settle(page);

    if (mobile) {
      await filtersButton(page).click();
      await expect(filtersPanel(page)).toBeInViewport();
    }
    const clear = page.getByRole("button", { name: `${cap(first)}, selected. Tap to clear size`, exact: true });
    await expect(clear).toBeEnabled();
    const req = page.waitForRequest((r) => r.url().includes("/preferences") && r.method() === "POST");
    await clear.click();
    expect((await req).postDataJSON().op).toEqual({ kind: "clear_size_band" }); // the guarded op, nothing else
    await expect(sizeHeading(page)).toBeVisible();
    if (mobile) await expect(filtersPanel(page)).not.toBeInViewport(); // drawer closed so the picker sits on top

    await page.getByRole("button", { name: /^medium\b/i }).first().click();
    await expect(sizeHeading(page)).toHaveCount(0);
    await expect(productCards(page)).toHaveCount(10, { timeout: 30_000 });
  });

  test(`known shopper: size on file is disabled and labelled @${width}px`, async ({ page, request }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    // Find a listed demo shopper whose size comes from the dataset ("recorded"), not chosen in an earlier session.
    const shoppers = await (await request.get("/api/shoppers?limit=24")).json();
    let found = null;
    for (const s of shoppers) {
      const headers = { "X-Actor": s.shopper_id };
      const c = await (await request.post("/api/session", { data: { shopper_id: s.shopper_id }, headers })).json();
      if (c.status !== "OK") continue;
      const sess = (await (await request.get(`/api/session/${c.data.session_id}`, { headers })).json()).data;
      if (sess?.band && sess.band_source === "recorded") { found = { id: s.shopper_id, band: sess.band }; break; }
    }
    test.skip(!found, "no listed demo shopper has a recorded size that was not overridden in an earlier session");
    testInfo.annotations.push({ type: "shopper-band", description: `${found.id}: ${found.band}` });

    await openWelcome(page);
    await shopperButtons(page).filter({ hasText: found.id }).first().click();
    await expect(picksHeading(page)).toBeVisible();
    await expect(sizeHeading(page)).toHaveCount(0); // a size on file means no picker
    await expect(productCards(page).first()).toBeVisible({ timeout: 30_000 });
    if (mobile) await filtersButton(page).click();

    const onFile = filtersPanel(page).getByRole("button", { name: new RegExp(`^${esc(cap(found.band))}, size on file$`) });
    await expect(onFile).toBeVisible();
    await expect(onFile).toBeDisabled();
    await expect(onFile).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("button", { name: /Tap to clear size$/ })).toHaveCount(0);
  });

  test(`saved frames: save 2, remove 1, open the other, Escape closes @${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await openShop(page);
    await expect(savedButton(page)).toHaveAccessibleName("Saved frames, 0");

    for (const i of [0, 1]) {
      const heart = productCards(page).nth(i).getByRole("button", { name: "Save", exact: true });
      await heart.click();
      await expect(productCards(page).nth(i).getByRole("button", { name: "Remove from saved" })).toHaveAttribute("aria-pressed", "true");
    }
    await expect(savedButton(page)).toHaveAccessibleName("Saved frames, 2");

    await savedButton(page).click();
    const dlg = savedDialog(page);
    await expect(dlg).toBeVisible();
    const removes = dlg.getByRole("button", { name: /^Remove .+ from saved$/ });
    await expect(removes).toHaveCount(2);
    await removes.first().click();
    await expect(removes).toHaveCount(1);
    await expect(savedButton(page)).toHaveAccessibleName("Saved frames, 1");

    const open = dlg.getByRole("button", { name: /^Open / });
    await expect(open).toHaveCount(1);
    const name = (await open.getAttribute("aria-label")).replace(/^Open /, "");
    await open.click();
    await expect(dlg).toHaveCount(0); // the saved dialog closes when a frame opens
    await expect(productDialog(page)).toBeVisible();
    await expect(productDialog(page)).toContainText(name);
    await page.keyboard.press("Escape");
    await expect(productDialog(page)).toHaveCount(0);
    await expect(savedButton(page)).toHaveAccessibleName("Saved frames, 1"); // still saved
  });
}
