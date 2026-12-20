// 8. No horizontal page scroll at 400 / 720 / 1440 px on welcome, shop and product dialog. Screenshots saved.
import { test, expect, openWelcome, openShop, productCards, productDialog, openCard } from "./helpers.js";
import path from "node:path";
import { fileURLToPath } from "node:url";

const screens = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "screens");
const overflow = (page) => page.evaluate(() => ({
  scrollWidth: document.scrollingElement.scrollWidth, innerWidth: window.innerWidth,
}));

for (const width of [400, 720, 1440]) {
  test(`layout at ${width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const results = {};

    await openWelcome(page);
    await page.waitForTimeout(800);
    results.welcome = await overflow(page);
    await page.screenshot({ path: path.join(screens, `${width}-welcome.png`), fullPage: true });

    await openShop(page);
    await page.waitForTimeout(800);
    results.shop = await overflow(page);
    await page.screenshot({ path: path.join(screens, `${width}-shop.png`), fullPage: true });

    await openCard(page);
    await expect(productDialog(page).locator("canvas")).toHaveCount(1, { timeout: 30_000 });
    await page.waitForTimeout(800);
    results.product = await overflow(page);
    await page.screenshot({ path: path.join(screens, `${width}-product.png`) });

    testInfo.annotations.push({ type: `overflow@${width}`, description: JSON.stringify(results) });
    for (const [name, r] of Object.entries(results)) {
      expect.soft(r.scrollWidth, `${name} at ${width}px: scrollWidth ${r.scrollWidth} > innerWidth ${r.innerWidth}`).toBeLessThanOrEqual(r.innerWidth);
    }
  });
}
