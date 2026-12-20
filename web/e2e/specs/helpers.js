// Shared fixture + helpers. Selectors use roles, accessible names, visible text and titles only (no CSS classes).
// Where the UI was being restyled while this suite was written, selectors accept both the old and the new wording.
import { test as base, expect } from "@playwright/test";

// Every test fails if the page throws or logs a console error. Errors are attached to the report.
export const test = base.extend({
  errors: [async ({ page }, use, testInfo) => {
    const errors = [];
    page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error") errors.push(`console.error: ${m.text()} @ ${m.location()?.url || ""}`); });
    await use(errors);
    if (errors.length) await testInfo.attach("page-errors", { body: errors.join("\n"), contentType: "text/plain" });
    expect(errors, "page errors / console errors").toEqual([]);
  }, { auto: true }],
});
export { expect };

export const pretty = (v) => String(v).replace(/_/g, " ");
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export const shopperButtons = (page) => page.getByRole("button", { name: /\d+ (past )?orders/ });

export async function openWelcome(page) {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Demo shoppers/ })).toBeVisible();
  await expect(shopperButtons(page).first()).toBeVisible(); // loaded from /api/shoppers
}

export const picksHeading = (page) => page.getByRole("heading", { name: "Your top picks" });

/** Welcome -> first demo shopper -> (size dialog: medium) -> top picks with 10 cards. */
export async function openShop(page) {
  await openWelcome(page);
  await shopperButtons(page).first().click();
  const sizeQ = page.getByRole("heading", { name: /frame size fits you/ });
  // The size dialog opens on top of the shop, so both headings can be visible at once.
  await expect(sizeQ.or(picksHeading(page)).first()).toBeVisible();
  await sizeQ.waitFor({ state: "visible", timeout: 2_000 }).catch(() => {});
  let sizeDialog = false;
  if (await sizeQ.isVisible()) {
    sizeDialog = true;
    // name is "Medium" (old) or "Medium, about 136 millimetres wide, lens 53, bridge 17" (to-scale drawings)
    await page.getByRole("button", { name: /^medium\b/i }).first().click();
  }
  await expect(picksHeading(page)).toBeVisible();
  await expect(productCards(page)).toHaveCount(10, { timeout: 30_000 });
  return { sizeDialog };
}

/** Product cards = articles with a Compare control (carousel slides are articles too, without one). */
export const productCards = (page) => page.getByRole("article").filter({
  has: page.getByRole("button", { name: /compare/i }).or(page.getByRole("checkbox", { name: /compare/i })),
});

/** Open a card's product dialog (new markup: "Open <name>" button; old markup: click the image). */
export async function openCard(page, i = 0) {
  const card = productCards(page).nth(i);
  const open = card.getByRole("button", { name: /^Open / });
  if (await open.count()) await open.first().click();
  else await card.locator("img").first().click();
  await expect(productDialog(page)).toBeVisible();
}

/** Per card: lower-cased [shape, colour, material] (new: "Round · Black · Acetate" line; old: separate tag spans). */
export async function cardAttrs(page) {
  return productCards(page).evaluateAll((cards) => cards.map((c) => {
    const line = c.innerText.split("\n").map((s) => s.trim()).find((s) => s.split(" · ").length === 3 && !s.includes("₹"));
    if (line) return line.split(" · ").map((s) => s.toLowerCase());
    return Array.from(c.querySelectorAll("span")).map((s) => s.textContent.trim().toLowerCase()).filter(Boolean);
  }));
}

/** Wait until the UI is no longer updating. */
export async function settle(page) {
  await expect(page.getByText(/updating…/)).toHaveCount(0, { timeout: 30_000 });
}

/** Product dialog: role=dialog containing a "Close" button (falls back to the Close button's parent in old markup). */
export const productDialog = (page) => {
  const close = page.getByRole("button", { name: "Close", exact: true });
  return page.getByRole("dialog").filter({ has: close }).or(close.locator("xpath=..")).first();
};

export const searchBox = (page) =>
  page.getByRole("textbox", { name: "Search frames" }).or(page.getByPlaceholder(/^Try /)).first();
export const searchButton = (page) => page.getByRole("button", { name: /^(AI search|Search)$/ });
export const searchHeading = (page, q) => page.getByRole("heading", { name: new RegExp(`“${esc(q)}”`) });
