// 10. Trends view (advisory, Engine B): header toggle, filter chips, gap vs non-gap cards, coverage table,
// counts agree with GET /api/trends, and visiting Trends does not change the shopper's top picks.
import { test, expect, openShop, productCards } from "./helpers.js";

const FILTER = /^(All|Not in catalogue|Selling faster|Steady|Cooling) \d+$/;

test("trends page: filters, gap and coverage cards, picks unchanged", async ({ page, request }, testInfo) => {
  const api = await (await request.get("/api/trends")).json();
  test.skip(!api.available, "trend report not generated on this server");
  const nThemes = api.themes.length;
  const nGaps = api.themes.filter((t) => t.gap).length;
  testInfo.annotations.push({ type: "api-themes/gaps", description: `${nThemes}/${nGaps}` });

  await openShop(page);
  const before = await productCards(page).evaluateAll((cs) => cs.map((c) => c.innerText.split("\n").slice(0, 3).join(" ")));

  await page.getByRole("button", { name: "Trends", exact: true }).click();
  await expect(page.getByRole("heading", { name: "What people are talking about" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Back to shop" })).toHaveAttribute("aria-current", "page");

  const cards = page.getByRole("article").filter({ has: page.getByRole("heading", { level: 2 }) })
    .filter({ has: page.getByRole("button", { name: /^(Show more posts|Show less)/ }) });
  await expect(cards).toHaveCount(nThemes);

  // filter chips: each label's count equals the cards shown when pressed; "All" restores everything
  const chips = page.getByRole("group", { name: "Filter themes" }).getByRole("button", { name: FILTER });
  const labels = await chips.allInnerTexts();
  testInfo.annotations.push({ type: "filters", description: labels.map((l) => l.replace(/\s+/g, " ")).join(" | ") });
  expect(labels.length).toBeGreaterThanOrEqual(2);
  for (const raw of labels) {
    const l = raw.replace(/\s+/g, " ").trim();
    const n = Number(l.match(/(\d+)$/)[1]);
    const chip = chips.filter({ hasText: l.replace(/ \d+$/, "") }).first();
    await chip.click();
    await expect(chip).toHaveAttribute("aria-pressed", "true");
    if (n === 0) await expect(page.getByText("No themes with this status.")).toBeVisible();
    else await expect(cards).toHaveCount(n);
  }
  await chips.filter({ hasText: /^All/ }).first().click();
  await expect(cards).toHaveCount(nThemes);

  // gap cards: "Show more posts" only, no coverage table
  const gap = cards.filter({ has: page.getByRole("button", { name: "Show more posts", exact: true }) });
  await expect(gap).toHaveCount(nGaps);
  if (nGaps) {
    // pin the card by its heading: once expanded, its button reads "Show less" and the filter above stops matching
    const title = await gap.first().getByRole("heading", { level: 2 }).innerText();
    const g = cards.filter({ has: page.getByRole("heading", { level: 2, name: title, exact: true }) }).first();
    await g.getByRole("button", { name: "Show more posts", exact: true }).click();
    await expect(g.getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
    await expect(g.getByRole("table")).toHaveCount(0);
    await expect(g.getByText(/No product in the catalogue matches this yet/)).toBeVisible();
    await g.getByRole("button", { name: "Show less" }).click();
  }
  // non-gap card: coverage table with caption; zero cells are reported, not asserted
  const fTitle = await cards.filter({ has: page.getByRole("button", { name: /price × size coverage/ }) }).first()
    .getByRole("heading", { level: 2 }).innerText();
  const full = cards.filter({ has: page.getByRole("heading", { level: 2, name: fTitle, exact: true }) }).first();
  await full.getByRole("button", { name: /price × size coverage/ }).click();
  const table = full.getByRole("table", { name: /Products available, by price/ });
  await expect(table).toBeVisible();
  const cells = await table.locator("tbody td").allInnerTexts();
  testInfo.annotations.push({ type: "coverage-cells (total/zero)", description: `${cells.length}/${cells.filter((c) => c.trim() === "0").length}` });
  expect(cells.length).toBeGreaterThan(0);
  expect(cells.every((c) => /^\d+$/.test(c.trim()))).toBe(true);

  // advisory only: back to the shop, the picks are the same frames in the same order
  await page.getByRole("button", { name: "Back to shop" }).click();
  await expect(productCards(page)).toHaveCount(10);
  const after = await productCards(page).evaluateAll((cs) => cs.map((c) => c.innerText.split("\n").slice(0, 3).join(" ")));
  expect(after).toEqual(before);
});
