// 5. Product dialog: 3D canvas, Front / Side / Fold arms / Sizes buttons, Photos tab shows images.
import { test, expect, openShop, productCards, productDialog, openCard } from "./helpers.js";

test("product dialog 3D controls and photos", async ({ page }) => {
  await openShop(page);
  await openCard(page);
  const dlg = productDialog(page);
  await expect(dlg.locator("canvas")).toHaveCount(1, { timeout: 30_000 });
  for (const name of [/^front( view)?$/i, /^side( view)?$/i, /^fold arms$/i, /^sizes$/i]) {
    const b = dlg.getByRole("button", { name });
    await expect(b, String(name)).toBeVisible();
    await b.click();
    await page.waitForTimeout(400); // let the camera tween / fold animation run a few frames
  }
  await expect(dlg.locator("canvas")).toHaveCount(1);
  await dlg.getByRole("tab", { name: "Photos" }).or(dlg.getByRole("button", { name: "Photos", exact: true })).first().click();
  const imgs = dlg.getByRole("img", { name: /front$|side$/ });
  await expect(imgs.first()).toBeVisible();
  const n = await imgs.count();
  expect(n).toBeGreaterThanOrEqual(1);
  for (let i = 0; i < n; i++) {
    await expect.poll(() => imgs.nth(i).evaluate((el) => el.complete && el.naturalWidth > 0)).toBe(true);
  }
});
