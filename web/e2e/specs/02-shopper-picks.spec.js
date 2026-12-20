// 2. Pick a demo shopper -> (size dialog: medium) -> 10 product cards with images and a verified label.
import { test, expect, openShop, productCards } from "./helpers.js";

test("demo shopper gets 10 verified cards with images", async ({ page }, testInfo) => {
  const { sizeDialog } = await openShop(page);
  testInfo.annotations.push({ type: "size-dialog-shown", description: String(sizeDialog) });
  const cards = productCards(page);
  await expect(cards).toHaveCount(10);
  for (let i = 0; i < 10; i++) {
    await cards.nth(i).scrollIntoViewIfNeeded();
    const img = cards.nth(i).locator("img").first();
    await expect(img, `card ${i + 1} image`).toBeVisible();
    await expect.poll(() => img.evaluate((el) => el.complete && el.naturalWidth > 0), { message: `card ${i + 1} image loaded` }).toBe(true);
  }
  await expect(page.getByText(/✓ verified|size and filters checked/)).toBeVisible();
});
