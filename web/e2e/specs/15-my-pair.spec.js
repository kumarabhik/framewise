// 15. "Compare with my current pair" (browser-only arm numbers) and the alternatives' difference line.
// Expected texts are computed here from /api/frames values, independently of web/src/pair.js.
import { test, expect, openShop, openCard, productDialog } from "./helpers.js";

const PAIR = { lens: 52, bridge: 18, temple: 140 };
const PAIR_TEXT = "52 □ 18 140";
const FIELDS = [["Lens width", "lens", "lens_width_mm", "wider", "narrower"],
  ["Bridge", "bridge", "bridge_mm", "wider", "narrower"],
  ["Arm", "temple", "temple_length_mm", "longer", "shorter"]];
const num = (x) => String(Math.abs(Math.round(x * 10) / 10));

/** Expected table text for frame f against the pair. */
function expectedRows(f) {
  return FIELDS.map(([label, k, col, more, less]) => {
    const a = PAIR[k], b = f[col];
    if (a == null || b == null) return [label, "Not listed"];
    const d = b - a;
    return [label, d === 0 ? "Same" : `${num(d)} mm ${d > 0 ? more : less}`];
  });
}

const myPair = (page) => productDialog(page).locator("section").filter({ has: page.getByRole("heading", { name: "Compare with my current pair" }) });
const armInput = (page) => myPair(page).getByRole("textbox", { name: "Numbers printed inside your current arm" });

/** Collect every /recommend response; return the picks (ids + frames) of the last one. */
function watchPicks(page) {
  const seen = [];
  page.on("response", async (r) => {
    if (r.url().endsWith("/recommend") && r.request().method() === "POST") seen.push(r.json().catch(() => null));
  });
  return async () => { const all = (await Promise.all(seen)).filter(Boolean); return all[all.length - 1]; };
}

async function frameApi(request, id) {
  return (await request.get(`/api/frames/${encodeURIComponent(id)}`)).json();
}

const hasAll = (f) => FIELDS.every(([, , col]) => f[col] != null);
const hasNone = (f) => FIELDS.every(([, , col]) => f[col] == null);

for (const width of [1440, 400]) {
  test(`my current pair: validation, differences, Change, kept on reload, never sent @${width}px`, async ({ page, request }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const lastPicks = watchPicks(page);
    await openShop(page);
    const picks = await lastPicks();
    const ids = picks.data.frame_ids;
    const facts = await Promise.all(ids.map((id) => frameApi(request, id)));
    const iFull = facts.findIndex(hasAll);
    expect(iFull, "a pick with lens, bridge and arm listed").toBeGreaterThanOrEqual(0);
    const iNone = facts.findIndex(hasNone);
    testInfo.annotations.push({ type: "frames", description: `full=${ids[iFull]} none=${iNone >= 0 ? ids[iNone] : "n/a"}` });

    // record every request from here on: the pair must never leave the browser
    const reqs = [];
    page.on("request", (r) => reqs.push({ url: r.url(), body: r.postData() || "" }));

    await openCard(page, iFull);
    await expect(myPair(page)).toBeVisible();

    // wrong order: lens 18 is out of range -> alert with the expected lens range
    await armInput(page).fill("18 52 140");
    await myPair(page).getByRole("button", { name: "Compare" }).click();
    await expect(myPair(page).getByRole("alert")).toContainText("30–70");
    await expect(myPair(page).getByRole("table")).toHaveCount(0);

    // correct pair -> 3 rows that match this frame's API values
    const apiBefore = reqs.filter((r) => r.url.includes("/api/")).length;
    await armInput(page).fill(PAIR_TEXT);
    await myPair(page).getByRole("button", { name: "Compare" }).click();
    const rows = myPair(page).getByRole("row");
    await expect(rows).toHaveCount(3);
    const got = await rows.evaluateAll((rs) => rs.map((r) => Array.from(r.cells).map((c) => c.textContent.trim())));
    expect(got).toEqual(expectedRows(facts[iFull]));
    expect(reqs.filter((r) => r.url.includes("/api/")).length, "no API call when the pair is entered").toBe(apiBefore);
    await expect(myPair(page).getByRole("alert")).toHaveCount(0);
    expect(JSON.parse(await page.evaluate(() => localStorage.getItem("fw_pair")))).toEqual(PAIR);

    // Change clears it
    await myPair(page).getByRole("button", { name: "Change" }).click();
    await expect(myPair(page).getByRole("table")).toHaveCount(0);
    await expect(armInput(page)).toBeVisible();
    expect(await page.evaluate(() => localStorage.getItem("fw_pair"))).toBeNull();

    // enter again, reload: the pair is kept (localStorage) and shown for another frame too
    await armInput(page).fill(PAIR_TEXT);
    await myPair(page).getByRole("button", { name: "Compare" }).click();
    await expect(myPair(page).getByRole("row")).toHaveCount(3);
    await page.reload();
    const lastPicks2 = watchPicks(page);
    await openShop(page);
    const picks2 = await lastPicks2();
    const ids2 = picks2.data.frame_ids;
    const facts2 = await Promise.all(ids2.map((id) => frameApi(request, id)));
    const j = iNone >= 0 && facts2.findIndex(hasNone) >= 0 ? facts2.findIndex(hasNone) : 0;
    await openCard(page, j);
    await expect(myPair(page)).toContainText(`Your pair: ${PAIR_TEXT}`);
    const got2 = await myPair(page).getByRole("row").evaluateAll((rs) => rs.map((r) => Array.from(r.cells).map((c) => c.textContent.trim())));
    expect(got2).toEqual(expectedRows(facts2[j])); // "Not listed" rows when the frame has no dimensions

    // no request (URL or body) carried the pair numbers
    const leak = /\b52\b\D{1,8}\b18\b\D{1,8}\b140\b|"lens"\s*:\s*52|"temple"\s*:\s*140|fw_pair/;
    const leaks = reqs.filter((r) => leak.test(decodeURIComponent(r.url)) || leak.test(r.body));
    testInfo.annotations.push({ type: "requests-checked", description: String(reqs.length) });
    expect(leaks, "requests carrying the pair").toEqual([]);
  });

  test(`find similar: every difference fact matches both frames' API values @${width}px`, async ({ page, request }, testInfo) => {
    await page.setViewportSize({ width, height: 900 });
    const lastPicks = watchPicks(page);
    await openShop(page);
    const picks = await lastPicks();
    const facts = await Promise.all(picks.data.frame_ids.map((id) => frameApi(request, id)));
    const i = Math.max(0, facts.findIndex(hasAll));
    const orig = facts[i];
    await openCard(page, i);

    const altResp = page.waitForResponse((r) => r.url().includes("/alternatives") && r.request().method() === "POST");
    await productDialog(page).getByRole("button", { name: "Find similar" }).click();
    const alt = await (await altResp).json();
    const altIds = (alt.data?.alternatives || []).map((a) => a.frame_id);
    testInfo.annotations.push({ type: "alternatives", description: `${alt.status} ${(alt.reasons || []).join(",")} n=${altIds.length}` });
    test.skip(!altIds.length, `no alternatives for this pick (${alt.status})`);

    // one alternative button per returned frame, in order; read each one's difference line
    const buttons = productDialog(page).locator(".alts button.alt");
    await expect(buttons).toHaveCount(altIds.length);
    const lines = await buttons.evaluateAll((bs) => bs.map((b) => b.querySelector(".diff")?.textContent.trim() || ""));

    let checked = 0, dimFacts = 0, priceFacts = 0;
    for (const [k, id] of altIds.entries()) {
      const f = await frameApi(request, id);
      const known = FIELDS.filter(([, , col]) => orig[col] != null && f[col] != null);
      const priceDiff = orig.price_inr != null && f.price_inr != null && orig.price_inr !== f.price_inr;
      if (!lines[k]) { expect(known.length === 0 && !priceDiff, `alt ${id}: facts exist but no line`).toBe(true); continue; }
      const parts = lines[k].split(" · ");
      expect(parts.length).toBeLessThanOrEqual(3);
      // rule: a differing price is always FIRST, then at most 2 size facts; the line starts with a capital (or ₹)
      expect(lines[k][0], `alt ${id}: line starts capitalised`).toMatch(/[A-Z₹]/);
      if (priceDiff) {
        expect(parts[0], `alt ${id}: price first`).toMatch(/^₹[\d,]+ (more|less)$/);
        expect(parts.length - 1, `alt ${id}: at most 2 size facts after the price`).toBeLessThanOrEqual(2);
        priceFacts++;
      } else {
        expect(lines[k], `alt ${id}: no price fact when prices are equal or unknown`).not.toContain("₹");
      }
      for (const raw of parts) {
        checked++;
        const p = raw.charAt(0).toLowerCase() + raw.slice(1); // capitalisation is presentation only
        let m;
        if ((m = p.match(/^same (.+)$/))) {
          for (const name of m[1].split(" and ")) {
            const fld = FIELDS.find(([label]) => label.toLowerCase() === name);
            expect(fld, `alt ${id}: unknown field in "${p}"`).toBeTruthy();
            expect(orig[fld[2]], `alt ${id}: "${p}" needs ${fld[2]} on the original`).not.toBeNull();
            expect(f[fld[2]], `alt ${id}: "${p}" needs ${fld[2]} on the alternative`).toBe(orig[fld[2]]);
            dimFacts++;
          }
        } else if ((m = p.match(/^(lens width|bridge|arm) ([\d.]+) mm (wider|narrower|longer|shorter)$/))) {
          const fld = FIELDS.find(([label]) => label.toLowerCase() === m[1]);
          expect(orig[fld[2]], `alt ${id}: "${p}" needs ${fld[2]} on the original`).not.toBeNull();
          expect(f[fld[2]], `alt ${id}: "${p}" needs ${fld[2]} on the alternative`).not.toBeNull();
          const d = f[fld[2]] - orig[fld[2]];
          expect(m[2], `alt ${id}: "${p}"`).toBe(num(d));
          expect(m[3], `alt ${id}: "${p}" direction`).toBe(d > 0 ? fld[3] : fld[4]);
          dimFacts++;
        } else if ((m = p.match(/^₹([\d,]+) (more|less)$/))) {
          expect(priceDiff, `alt ${id}: price fact without a price difference`).toBe(true);
          const d = f.price_inr - orig.price_inr;
          expect(Number(m[1].replace(/,/g, "")), `alt ${id}: "${p}"`).toBe(Math.abs(d));
          expect(m[2], `alt ${id}: "${p}" sign`).toBe(d > 0 ? "more" : "less");
        } else {
          throw new Error(`alt ${id}: unrecognised fact "${raw}"`);
        }
      }
    }
    testInfo.annotations.push({ type: "facts-checked", description: `${checked} (dimension facts ${dimFacts}, price facts ${priceFacts}); lines: ${lines.join(" | ")}` });
    expect(checked).toBeGreaterThan(0);
  });
}
