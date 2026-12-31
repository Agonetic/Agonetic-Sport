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
