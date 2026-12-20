// 6. "Find similar" -> alternatives or the no-match message; "Request a try-on" -> Confirm -> pending sandbox request.
import { test, expect, openShop, productCards, productDialog, openCard } from "./helpers.js";

test("find similar, then request + confirm a sandbox try-on", async ({ page }, testInfo) => {
  await openShop(page);
  await openCard(page);
  const dlg = productDialog(page);

  const alt = page.waitForResponse((r) => r.url().includes("/alternatives"));
  await dlg.getByRole("button", { name: "Find similar", exact: true }).click();
  const a = await (await alt).json();
  testInfo.annotations.push({ type: "find-similar-status", description: `${a.status} ${(a.reasons || []).join(",")} alts=${(a.data?.alternatives || []).length}` });
  if (a.status === "NO_MATCH") {
    await expect(dlg.getByText(/No close match keeps all of those locks|Nothing close keeps all of those/)).toBeVisible();
  } else {
    expect(a.status).toBe("OK");
    await expect(dlg.getByText(/Independent checker: ✓ passed|Checked independently/)).toBeVisible();
    expect((a.data?.alternatives || []).length).toBeGreaterThan(0);
  }

  await dlg.getByRole("button", { name: /Request a try-on/ }).click();
  await dlg.getByRole("button", { name: "Confirm request", exact: true }).click();
  const saved = dlg.getByText(/Request saved \(/);
  await expect(saved).toBeVisible();
  const text = await saved.textContent();
  testInfo.annotations.push({ type: "try-on-result", description: text });
  expect(text).toMatch(/pending/i);
  expect(text).not.toMatch(/booked|booking confirmed/i);
  await expect(dlg.getByText(/No store booking is made/)).toBeVisible();
});
