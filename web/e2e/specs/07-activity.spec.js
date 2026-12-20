// 7. Activity drawer lists the calls made so far, each with a status.
import { test, expect, openShop } from "./helpers.js";

test("activity drawer lists calls with statuses", async ({ page }, testInfo) => {
  await openShop(page);
  await page.getByRole("button", { name: /Activity/ }).click();
  await expect(page.getByRole("heading", { name: "Activity", exact: true })).toBeVisible();
  // old markup: name = "OK Top picks 1:21 AM"; new: aria-label "<label>, <status>, <time>. Show steps"
  const rows = page.getByRole("button", { name: /^(OK|ASK|BLOCK|REVIEW|NO_MATCH|ERROR)\s?[A-Z]|, (OK|ASK|BLOCK|REVIEW|NO_MATCH|ERROR), .*Show steps/ });
  await expect(rows.first()).toBeVisible();
  const names = await rows.evaluateAll((els) => els.map((e) => e.getAttribute("aria-label") || e.textContent));
  testInfo.annotations.push({ type: "activity-rows", description: names.join(" | ") });
  expect(names.some((t) => /Open session/.test(t))).toBe(true);
  expect(names.some((t) => /Top picks/.test(t))).toBe(true);
  // expanding a row shows the server-side steps with timings
  await rows.filter({ hasText: "Top picks" }).first().click();
  await expect(page.getByText(/\d+(\.\d+)? ms/).first()).toBeVisible();
});
