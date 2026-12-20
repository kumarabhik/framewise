// 4. AI search: an explicit query and a vague one; header changes; "Back to top picks" returns.
import { test, expect, openShop, productCards, settle, searchBox, searchButton, searchHeading, picksHeading } from "./helpers.js";

for (const q of ["black round metal under 3000", "something light for office"]) {
  test(`AI search: "${q}"`, async ({ page }, testInfo) => {
    await openShop(page);
    const box = searchBox(page);
    await box.fill(q);
    const res = page.waitForResponse((r) => r.url().includes("/search") && r.request().method() === "POST");
    await searchButton(page).click();
    const body = await (await res).json();
    await settle(page);
    testInfo.annotations.push({ type: "search-status", description: `${body.status} ${(body.reasons || []).join(",")}` });
    await expect(searchHeading(page, q)).toBeVisible();
    testInfo.annotations.push({ type: "result-cards", description: String(await productCards(page).count()) });
    await page.getByRole("button", { name: "Back to top picks" }).click();
    await expect(picksHeading(page)).toBeVisible();
    await expect(productCards(page)).toHaveCount(10);
  });
}
