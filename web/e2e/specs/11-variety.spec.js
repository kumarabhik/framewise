// 11. "Order picks by" toggle: More variety (MMR view) keeps the top pick, survives a filter change, and
// toggling back to Most popular restores the official 10 exactly.
import { test, expect, openShop, productCards, cardAttrs, settle } from "./helpers.js";

const cardNames = (page) => productCards(page).evaluateAll((cards) => cards.map((c) => {
  const open = Array.from(c.querySelectorAll("button")).find((b) => /^Open /.test(b.getAttribute("aria-label") || b.textContent || ""));
  return open ? (open.getAttribute("aria-label") || open.textContent).trim() : c.innerText.split("\n")[0].trim();
}));

test("More variety keeps the top pick, survives Hide black, and Most popular restores the official 10", async ({ page }, testInfo) => {
  await openShop(page);
  const group = page.getByRole("group", { name: "Order picks by" });
  const popular = group.getByRole("button", { name: "Most popular", exact: true });
  const variety = group.getByRole("button", { name: "More variety", exact: true });
  await expect(popular).toHaveAttribute("aria-pressed", "true");
  await expect(variety).toHaveAttribute("aria-pressed", "false");
  const official = await cardNames(page);
  expect(official).toHaveLength(10);

  const v1 = page.waitForResponse((r) => r.url().includes("/variety") && r.request().method() === "POST");
  await variety.click();
  expect((await v1).ok()).toBe(true);
  await settle(page);
  await expect(variety).toHaveAttribute("aria-pressed", "true");
  await expect(popular).toHaveAttribute("aria-pressed", "false");
  await expect(productCards(page)).toHaveCount(10);
  const diverse = await cardNames(page);
  expect(diverse[0], "first variety card = first popular card").toBe(official[0]);
  expect(new Set(diverse).size).toBe(10);
  testInfo.annotations.push({ type: "cards-changed-by-variety", description: String(diverse.filter((n) => !official.includes(n)).length) });

  // Hide black: the variety view stays selected and no card shows black.
  const filters = page.getByRole("complementary").filter({ has: page.getByRole("heading", { name: /Filters/ }) }).first();
  const hide = filters.getByRole("button", { name: "Hide black", exact: true }).or(filters.getByTitle("Hide black", { exact: true })).first();
  await hide.click();
  await settle(page);
  await expect(variety).toHaveAttribute("aria-pressed", "true");
  await expect.poll(async () => (await cardAttrs(page)).every((t) => !t.includes("black")), { message: "no black card" }).toBe(true);
  expect(await productCards(page).count()).toBeGreaterThan(0);

  // Undo the filter, still in variety view.
  const again = page.getByRole("group", { name: "Active filters" }).getByRole("button", { name: /^Show black again$/i });
  await again.click();
  await settle(page);
  await expect(variety).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("group", { name: "Active filters" }).getByRole("button", { name: /^(Remove only|Show) /i })).toHaveCount(0);

  // Back to Most popular: the official 10, same order.
  await popular.click();
  await settle(page);
  await expect(popular).toHaveAttribute("aria-pressed", "true");
  await expect(productCards(page)).toHaveCount(10);
  await expect.poll(() => cardNames(page), { message: "official 10 restored" }).toEqual(official);
});
