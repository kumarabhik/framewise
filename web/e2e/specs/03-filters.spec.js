// 3. Shape filter "round" -> every card is round; tap again clears. Hide a colour -> no card shows it.
import { test, expect, openShop, productCards, cardAttrs, settle, pretty } from "./helpers.js";

test("shape lock round, then clear; hide a colour", async ({ page, request }, testInfo) => {
  await openShop(page);
  const filters = page.getByRole("complementary").filter({ has: page.getByRole("heading", { name: /Filters/ }) }).first();
  const round = filters.getByRole("button", { name: /^(Only |Remove )?round$/i });
  await expect(round).toBeVisible();

  const rec = page.waitForResponse((r) => r.url().includes("/recommend") && r.request().method() === "POST");
  await round.click();
  await rec;
  await settle(page);
  await expect.poll(async () => (await cardAttrs(page)).every((t) => t.includes("round")), { message: "every card round" }).toBe(true);
  const n = await productCards(page).count();
  testInfo.annotations.push({ type: "cards-with-round-lock", description: String(n) });
  expect(n).toBeGreaterThan(0);

  // undo row above the results names the active lock; removing it there clears the lock
  const active = page.getByRole("group", { name: "Active filters" });
  const chip = active.getByRole("button", { name: /^Remove only round$/i });
  await expect(chip).toBeVisible();
  const rec2 = page.waitForResponse((r) => r.url().includes("/recommend") && r.request().method() === "POST");
  await chip.click();
  await rec2;
  await settle(page);
  await expect(productCards(page)).toHaveCount(10);
  await expect.poll(async () => (await cardAttrs(page)).some((t) => !t.includes("round")), { message: "lock cleared: some non-round card" }).toBe(true);

  // Hide a colour that is currently on screen.
  const meta = await (await request.get("/api/meta")).json();
  const texts = await cardAttrs(page);
  const colour = meta.facets.colour.find((c) => texts.some((t) => t.includes(pretty(c))));
  expect(colour, "a facet colour visible on the cards").toBeTruthy();
  testInfo.annotations.push({ type: "hidden-colour", description: colour });
  const hide = filters.getByRole("button", { name: `Hide ${pretty(colour)}`, exact: true }).or(filters.getByTitle(`Hide ${pretty(colour)}`, { exact: true })).first();
  const rec3 = page.waitForResponse((r) => r.url().includes("/recommend") && r.request().method() === "POST");
  await hide.click();
  await rec3;
  await settle(page);
  await expect.poll(async () => (await cardAttrs(page)).every((t) => !t.includes(pretty(colour))), { message: `no card shows ${colour}` }).toBe(true);
  // put it back via the undo chip so the shared demo session is not left filtered
  const again = page.getByRole("group", { name: "Active filters" }).getByRole("button", { name: new RegExp(`^Show ${pretty(colour)} again$`, "i") });
  await expect(again).toBeVisible();
  const rec4 = page.waitForResponse((r) => r.url().includes("/recommend") && r.request().method() === "POST");
  await again.click();
  await rec4;
  await settle(page);
  await expect(page.getByRole("group", { name: "Active filters" }).getByRole("button", { name: /^(Remove only|Show) /i })).toHaveCount(0);
});
