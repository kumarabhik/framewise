// 9. Basic a11y: every button has an accessible name; Tab reaches the search box and the carousel;
// Escape closes the product dialog.
import { test, expect, openWelcome, openShop, productCards, productDialog, openCard } from "./helpers.js";

// Accessible-name approximation (aria-labelledby > aria-label > text/alt content > title).
const namesOf = (page) => page.evaluate(() => {
  const name = (el) => {
    const lb = el.getAttribute("aria-labelledby");
    if (lb) return lb.split(/\s+/).map((id) => document.getElementById(id)?.textContent || "").join(" ").trim();
    if (el.getAttribute("aria-label")) return el.getAttribute("aria-label").trim();
    const txt = Array.from(el.querySelectorAll("*")).concat([el])
      .map((n) => (n.tagName === "IMG" ? n.getAttribute("alt") || "" : "")).join(" ") + " " + el.textContent;
    if (txt.trim()) return txt.trim();
    return (el.getAttribute("title") || "").trim();
  };
  return Array.from(document.querySelectorAll("button, [role=button]"))
    .filter((b) => b.offsetParent !== null || b.getClientRects().length)
    .map((b) => ({ name: name(b), title: b.getAttribute("title") || "" }));
});
// names made only of symbols (e.g. "⊘", "♥", "✕") are technically names but meaningless when read aloud
const symbolOnly = (s) => s.length > 0 && !/[\p{L}\p{N}]/u.test(s);

test("every visible button has an accessible name (welcome, shop, product dialog)", async ({ page }, testInfo) => {
  const report = {};
  await openWelcome(page);
  report.welcome = await namesOf(page);
  await openShop(page);
  report.shop = await namesOf(page);
  await openCard(page);
  await expect(productDialog(page)).toBeVisible();
  report.product = await namesOf(page);
  for (const [where, list] of Object.entries(report)) {
    const empty = list.filter((b) => !b.name);
    const weak = [...new Set(list.filter((b) => symbolOnly(b.name)).map((b) => `${b.name}${b.title ? ` (title: ${b.title})` : ""}`))];
    testInfo.annotations.push({ type: `${where}: buttons / unnamed / symbol-only`, description: `${list.length} / ${empty.length} / ${weak.join(", ") || "none"}` });
    expect.soft(empty.length, `${where}: buttons without an accessible name`).toBe(0);
  }
});

async function tabWalk(page, want) {
  await page.locator("body").click({ position: { x: 1, y: 1 } });
  const seen = [];
  let search = false, carousel = false;
  for (let i = 0; i < 80 && !want(search, carousel); i++) {
    await page.keyboard.press("Tab");
    const f = await page.evaluate(() => {
      const a = document.activeElement;
      return { tag: a?.tagName, placeholder: a?.getAttribute("aria-label") === "Search frames" ? "Try (search)" : (a?.getAttribute("placeholder") || ""), role: a?.getAttribute("aria-roledescription") || "", label: a?.getAttribute("aria-label") || a?.textContent?.trim().slice(0, 30) || "" };
    });
    seen.push(`${f.tag}:${f.label || f.placeholder}`);
    if (f.tag === "INPUT" && f.placeholder.startsWith("Try ")) search = true;
    if (f.role === "carousel") carousel = true;
  }
  return { seen, search, carousel };
}

// The popular carousel lives on the welcome page only (owner change 20 Dec); the shop has the search box.
test("Tab reaches the carousel (welcome) and the search box (shop)", async ({ page }, testInfo) => {
  await openWelcome(page);
  const w = await tabWalk(page, (s, c) => c);
  testInfo.annotations.push({ type: "welcome tab-order (first 25)", description: w.seen.slice(0, 25).join(" → ") });
  expect.soft(w.carousel, "Tab reaches the welcome carousel").toBe(true);
  await openShop(page);
  const sh = await tabWalk(page, (s) => s);
  testInfo.annotations.push({ type: "shop tab-order (first 25)", description: sh.seen.slice(0, 25).join(" → ") });
  testInfo.annotations.push({ type: "tab-presses (welcome/shop)", description: `${w.seen.length}/${sh.seen.length}` });
  expect.soft(sh.search, "Tab reaches the search box").toBe(true);
  await expect(page.getByRole("region", { name: /popular frames/i }), "no popular carousel on the shop page").toHaveCount(0);
});

test("Escape closes the product dialog", async ({ page }) => {
  await openShop(page);
  await openCard(page);
  await expect(page.getByRole("button", { name: "Close", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "Close", exact: true })).toHaveCount(0);
});
