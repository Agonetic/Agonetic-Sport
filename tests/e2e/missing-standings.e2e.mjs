// PLAYWRIGHT_CORE=... node tests/e2e/missing-standings.e2e.mjs [local origin]
// The regional archive has no national table. Simulate the standings request
// in the local browser so a later recovery of the real table keeps this test valid.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const origin = new URL(process.argv[2] || "http://127.0.0.1:39837");
assert.equal(origin.hostname, "127.0.0.1");
const pages = [
  "/matchs?id=m_v0784423&view=standings",
  "/competitions?id=l_v0000314&view=classement&edition=2023%2F2024",
];
const missing = "Aucun classement de cette saison n’est disponible.";

for (const path of pages) {
  test(`Missing historical table and service retry on ${path}`, async (t) => {
    const browser = await chromium.launch();
    t.after(() => browser.close());
    const page = await browser.newPage({ locale: "fr-FR" });
    const now = Date.now();
    await page.clock.setFixedTime(new Date(now));
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: "fr", url: origin.href }]);
    let unavailable = true;
    const replies = [];
    await page.route("**/api/standings?**", async (route) => {
      const query = new URL(route.request().url()).searchParams;
      if (
        query.get("competition") !== "l_v0000314" ||
        !query.get("season")?.startsWith("2023")
      )
        return route.continue();
      const status = unavailable ? 503 : 404;
      replies.push(status);
      await route.fulfill({
        status,
        json: {
          ok: false,
          available: false,
          error: {
            code: unavailable ? "UNAVAILABLE" : "RESOURCE_NOT_FOUND",
            retry: unavailable,
          },
        },
      });
    });
    const retry = page.locator(".standings-unavailable:visible button");
    const noTable = page.getByText(missing, { exact: true });
    await page.goto(new URL(path, origin).href, {
      waitUntil: "domcontentloaded",
    });
    await retry.waitFor({ timeout: 20000 });
    assert.equal(replies.at(-1), 503);
    unavailable = false;
    const answer = page.waitForResponse(
      (r) => r.url().includes("/api/standings?") && r.status() === 404,
    );
    await retry.click();
    await answer;
    await noTable.waitFor({ timeout: 15000 });
    assert.equal(replies.at(-1), 404);
    assert.equal(await retry.count(), 0);
    assert.equal(
      await page.locator(".standings-table:visible, .sb-table:visible").count(),
      0,
    );
    await page.reload({ waitUntil: "domcontentloaded" });
    await noTable.waitFor({ timeout: 15000 });
    assert.equal(await retry.count(), 0);

    // A cached absence must not suppress a later service failure.
    unavailable = true;
    await page.clock.setFixedTime(new Date(now + 360000));
    const refresh = page.waitForResponse(
      (r) => r.url().includes("/api/standings?") && r.status() === 503,
    );
    await page.locator("body").dispatchEvent("focus", { bubbles: true });
    await refresh;
    await retry.waitFor({ timeout: 10000 });
    unavailable = false;
    await retry.click();
    await noTable.waitFor({ timeout: 15000 });
    assert.equal(replies.at(-1), 404);
    assert.equal(await retry.count(), 0);
  });
}

// A new publication can replace fixture pages during a visit. A 404 for a
// multi-phase table cannot be repaired by combining its regions or stages.
for (const [league, id] of [
  ["l_v0000314", "m_v0784219"], // New Zealand, regional stage
  ["l_v0000286", "m_v0765186"], // Cyprus
  ["l_v0000310", "m_v0781392"], // Malta
  ["l_v0000260", "m_v0816783"], // Armenia, head-to-head table
]) {
  test(`Missing archived table despite changing fixture publication (${league})`, async (t) => {
    const browser = await chromium.launch();
    t.after(() => browser.close());
    const page = await browser.newPage({ locale: "fr-FR" });
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: "fr", url: origin.href }]);
    let unavailable = true;
    const replies = [];
    await page.route("**/api/standings?**", async (route) => {
      if (
        new URL(route.request().url()).searchParams.get("competition") !==
        league
      )
        return route.continue();
      const status = unavailable ? 503 : 404;
      replies.push(status);
      await route.fulfill({
        status,
        json: {
          ok: false,
          available: false,
          error: {
            code: unavailable ? "UNAVAILABLE" : "RESOURCE_NOT_FOUND",
            retry: unavailable,
          },
        },
      });
    });
    await page.route(
      /\/api\/(?:fixtures(?:\/season)?|seasons\/partition)\?/,
      async (route) => {
        const url = new URL(route.request().url());
        if (url.searchParams.get("league") !== league) return route.continue();
        if (url.pathname === "/api/fixtures/season")
          return route.fulfill({
            status: 409,
            json: { error: { code: "PUBLICATION_CHANGED" } },
          });
        await route.fulfill({
          status: 200,
          json: {
            data: { matches: [] },
            pagination: { generation: "1", nextCursor: null },
          },
        });
      },
    );
    await page.goto(new URL(`/matchs?id=${id}&view=standings`, origin).href, {
      waitUntil: "domcontentloaded",
    });
    const card = page.locator(".match-standings-card:visible").first();
    const outcome = card
      .locator(".chart-empty,.standings-unavailable,.standings-table,.sb-table")
      .first();
    await outcome.waitFor({ timeout: 18000 });
    assert.equal(replies.at(-1), 503);
    assert.equal(
      await outcome.locator('[role="status"]').textContent({ timeout: 2000 }),
      "Le classement est temporairement indisponible.",
    );
    unavailable = false;
    await outcome.getByRole("button", { name: "Réessayer" }).click();
    await card.getByText(missing, { exact: true }).waitFor({ timeout: 12000 });
    assert.equal(replies.at(-1), 404);
    assert.equal((await outcome.innerText()).trim(), missing);
  });
}
