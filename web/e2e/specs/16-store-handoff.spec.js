// 16. "Try these in store" (sandbox): the shopper shares 2 frames and gets a one-use code (shown once, never kept in
// browser storage). An associate on another device (#store) opens it, records a fit note, corrects it and marks the
// other frame unavailable. The shopper's Refresh shows the live notes. A wrong code and a second associate are refused.
import { test, expect, openShop } from "./helpers.js";

const stamp = () => `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

for (const width of [1440, 400]) {
  test(`store handoff end to end @${width}px`, async ({ page, browser }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    await openShop(page);
    await page.getByRole("button", { name: "Try in store" }).click();
    const drawer = page.getByRole("dialog", { name: "Try these in store" });
    await expect(drawer).toBeVisible();

    // pick exactly 2 frames (any pre-selected saved frames are removed first)
    const picked = drawer.getByRole("button", { name: /^Remove / });
    while (await picked.count()) await picked.first().click();
    const adds = drawer.getByRole("button", { name: /^Add / });
    const names = [];
    for (const i of [0, 1]) {
      const b = adds.nth(0); // the list re-renders; the next unpicked is always first among "Add"
      names.push((await b.getAttribute("aria-label")).replace(/^Add /, ""));
      await b.click();
    }
    const created = page.waitForResponse((r) => /\/api\/session\/[^/]+\/handoff$/.test(new URL(r.url()).pathname));
    await drawer.getByRole("button", { name: "Share 2 frames for 15 minutes" }).click();
    const cr = await (await created).json();
    expect(cr.status).toBe("OK");
    const code = await drawer.locator(".store-code .code").innerText();
    expect(code).toMatch(/^[A-HJ-KM-NP-Z2-9]{4}-[A-HJ-KM-NP-Z2-9]{4}$/);
    expect(code).toBe(cr.data.code);
    const storage = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }));
    expect(storage.includes(code) || storage.includes(code.replace("-", "")), "code kept in browser storage").toBe(false);
    await drawer.getByRole("button", { name: "Close try in store" }).click();

    // associate on a separate device
    const ctx = await browser.newContext({ viewport: { width, height: 900 } });
    const desk = await ctx.newPage();
    const errors = [];
    desk.on("pageerror", (e) => errors.push(e.message));
    desk.on("console", (m) => m.type() === "error" && errors.push(m.text()));
    await desk.goto("/#store");
    const who = `STORE-e2e${stamp()}`;
    // a wrong code first (a different associate, so the real one is not rate-limited)
    await desk.getByLabel("Associate ID").fill(`STORE-e2ex${stamp()}`);
    await desk.getByLabel("Shopper's code").fill("ZZZZ-ZZZZ");
    await desk.getByRole("button", { name: "Open frames" }).click();
    await expect(desk.getByRole("alert")).toContainText(/code invalid/i);

    await desk.getByLabel("Associate ID").fill(who);
    await desk.getByLabel("Shopper's code").fill(code.toLowerCase());
    await desk.getByRole("button", { name: "Open frames" }).click();
    for (const n of names) await expect(desk.getByRole("region", { name: n })).toBeVisible();
    await expect(desk.locator(".desk-frame")).toHaveCount(2);
    testInfo.annotations.push({ type: "desk", description: `${who} opened ${names.length} frames` });
    const deskText = await desk.locator("body").innerText();
    expect(deskText).not.toMatch(/SYN-C\d+|GUEST-/); // no shopper identity on the associate screen

    // frame 1: tried, too wide, liked -> then a correction to "No fit issue"; frame 2: not in store
    const f1 = desk.getByRole("region", { name: names[0] });
    await f1.getByLabel(`What happened with ${names[0]}`).selectOption({ label: "Tried on" });
    await f1.getByLabel(`Fit of ${names[0]}`).selectOption({ label: "Too wide" });
    await f1.getByLabel(`Shopper liked ${names[0]}`).selectOption({ label: "Yes" });
    await f1.getByRole("button", { name: "Save", exact: true }).click();
    await expect(f1.getByRole("status")).toHaveText("Saved");
    await f1.getByLabel(`Fit of ${names[0]}`).selectOption({ label: "No fit issue" });
    await f1.getByRole("button", { name: "Save correction" }).click();
    await expect(f1.getByRole("status")).toHaveText("Correction saved");
    const f2 = desk.getByRole("region", { name: names[1] });
    await f2.getByLabel(`What happened with ${names[1]}`).selectOption({ label: "Not in store" });
    await f2.getByRole("button", { name: "Save", exact: true }).click();
    await expect(f2.getByRole("status")).toHaveText("Saved");

    // a second associate cannot open the same code
    const ctx2 = await browser.newContext({ viewport: { width, height: 900 } });
    const desk2 = await ctx2.newPage();
    await desk2.goto("/#store");
    await desk2.getByLabel("Associate ID").fill(`STORE-e2ey${stamp()}`);
    await desk2.getByLabel("Shopper's code").fill(code);
    await desk2.getByRole("button", { name: "Open frames" }).click();
    await expect(desk2.getByRole("alert")).toContainText(/already redeemed/i);
    await ctx2.close();

    // shopper sees the live notes: the correction replaced the first note; the code is no longer shown
    await page.getByRole("button", { name: "Try in store" }).click();
    await expect(drawer.getByText("A store assistant has opened your frames.")).toBeVisible();
    await drawer.getByRole("button", { name: "Refresh" }).click();
    const notes = drawer.locator(".store-notes li");
    await expect(notes).toHaveCount(2);
    const texts = await notes.allInnerTexts();
    const n1 = texts.find((t) => t.includes(names[0])), n2 = texts.find((t) => t.includes(names[1]));
    expect(n1).toMatch(/Tried on · No fit issue · liked: yes · corrected/);
    expect(n1).not.toContain("Too wide");
    expect(n2).toContain("Not in store");
    await expect(drawer.locator(".store-code")).toHaveCount(0);
    testInfo.annotations.push({ type: "notes", description: texts.join(" | ") });
    expect(errors, "associate page errors").toEqual([]);
    await ctx.close();
  });
}
