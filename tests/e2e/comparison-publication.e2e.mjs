// Run on a seeded comparison link with compact reads and a fixed publication.
// ENGINE=webkit PLAYWRIGHT_CORE=... node tests/e2e/comparison-publication.e2e.mjs URL
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { after, test } from "node:test";

const url = new URL(process.argv[2]);
const ids = url.searchParams.get("duel").split(",");
assert.ok([2, 3, 4].includes(ids.length));
const { chromium, webkit } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const browser = await (
  process.env.ENGINE === "webkit" ? webkit : chromium
).launch();
after(() => browser.close());

function profile(request) {
  const { pathname, searchParams } = new URL(request.url());
  return (
    pathname === "/api/read/players" && searchParams.get("detail") === "profile"
  );
}

for (const loading of [true, false]) {
  const stage = loading ? "during loading" : "after first paint";
  test(`the same publication keeps ${ids.length} players ${stage}`, async (t) => {
    const page = await browser.newPage({
      locale: "fr",
      viewport: { width: 390, height: 844 },
      hasTouch: true,
      isMobile: true,
    });
    t.after(() => page.close());
    await page.route("**/*", (route) =>
      new URL(route.request().url()).hostname === url.hostname
        ? route.continue()
        : route.abort(),
    );
    const errors = [],
      starts = [],
      finishes = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (req) => {
      if (profile(req) && !req.redirectedFrom()) starts.push(req.url());
    });
    page.on("response", (response) => {
      if (profile(response.request()) && response.ok()) finishes.push(response);
    });
    // The cached HTML is over four minutes old. Deliver the catalogue
    // while the groups are still loading, or after a visitor picked an axis.
    await page.addInitScript(() => {
      const now = Date.now;
      Date.now = () => now() + 241000;
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      );
    });
    const catalogue = Promise.withResolvers();
    const groups = Promise.withResolvers();
    await page.route(
      "**/api/dashboard/manifest",
      async (route) => {
        await catalogue.promise;
        await route.continue();
      },
      { times: 1 },
    );
    if (loading) {
      await page.route("**/api/read/players?**", async (route) => {
        if (profile(route.request())) await groups.promise;
        await route.continue();
      });
    }
    const selector =
      ids.length === 2 ? "[data-comparison-rank]" : "[data-radar-axis]";
    const axis = page.locator(selector).first();
    const started = page.waitForRequest(profile);
    await page.goto(url.href, { waitUntil: "domcontentloaded" });
    await started;
    let mounted;
    if (!loading) {
      await axis.waitFor();
      if (ids.length > 2) {
        await page.evaluate(() => document.fonts.ready);
        // WebKit can report an SVG label's untransformed position to Playwright.
        const [x, y] = await axis
          .locator("text")
          .first()
          .evaluate((label) => {
            label.scrollIntoView({ block: "center", behavior: "instant" });
            const box = label.getBoundingClientRect();
            return [box.x + box.width / 2, box.y + box.height / 2];
          });
        await page.touchscreen.tap(x, y);
        await page
          .locator("[data-radar-axis][aria-pressed=true]")
          .waitFor({ timeout: 4000 });
      }
      mounted = await axis.elementHandle();
    }
    const loaded = page.waitForResponse(
      (response) =>
        response.status() !== 307 &&
        new URL(response.url()).pathname === "/api/dashboard/manifest",
    );
    catalogue.resolve();
    const response = await loaded;
    assert.ok(response.ok(), "manifest status " + response.status());
    assert.equal(await response.finished(), null);
    await page.evaluate(
      () =>
        new Promise((done) =>
          requestAnimationFrame(() => requestAnimationFrame(() => done())),
        ),
    );
    groups.resolve();
    await axis.waitFor();
    await page.waitForLoadState("networkidle");
    assert.deepEqual(errors, []);
    assert.equal(
      await page.locator("[data-comparison-player]").count(),
      ids.length,
    );
    assert.ok(starts.length > 0);
    assert.equal(
      starts.length,
      new Set(starts).size,
      "the catalogue restarted a group read",
    );
    assert.equal(finishes.length, starts.length);
    for (const result of finishes) assert.equal(await result.finished(), null);
    if (mounted) {
      assert.ok(await mounted.evaluate((node) => node.isConnected));
      if (ids.length > 2)
        assert.equal(await axis.getAttribute("aria-pressed"), "true");
    }
  });
}

// A profile response has its own version. It can be served from cache
// even after the publication in a shared link has changed.
for (const [scenario, title] of Object.entries({
  current: "a current link keeps the lightweight profiles",
  stale: "a link replaces only mismatched profiles at its own publication",
  changed: "a version change between pages can lead to stale profiles on retry",
  conflict: "an inconsistent pinned list cannot appear on the chart",
})) {
  test(title, async (t) => {
    const page = await browser.newPage({ locale: "fr" });
    t.after(() => page.close());
    const manifest = await page.request.get(
      new URL("/api/dashboard/manifest", url).href,
    );
    assert.ok(manifest.ok());
    const { publicationVersion } = await manifest.json();
    assert.ok(publicationVersion);
    const link = new URL(url);
    link.searchParams.set("v", publicationVersion);
    const light = [],
      pinned = [];
    await page.route("**/*", async (route) => {
      const target = new URL(route.request().url());
      if (target.hostname !== url.hostname) return route.abort();
      const q = target.searchParams;
      if (target.pathname === "/api/read/players" && q.has("whole")) {
        if (q.get("detail") !== "profile") {
          pinned.push(q);
          if (scenario === "conflict") {
            const response = await route.fetch();
            const json = await response.json();
            json.meta.generation = "other";
            return route.fulfill({ response, json });
          }
        } else {
          light.push(q);
          const affected = light.filter(
            (r) => r.get("group") === light[0].get("group"),
          );
          if (scenario !== "current" && affected.at(-1) === q) {
            if (scenario === "changed" && affected.length === 2)
              return route.fulfill({
                status: 409,
                json: { error: { code: "PUBLICATION_CHANGED" } },
              });
            const response = await route.fetch();
            const json = await response.json();
            if (scenario === "changed" && affected.length === 1) {
              // Advertise a second page, then refuse it under this selection version.
              const limit = json.data.players.length;
              Object.assign(json.pagination, {
                limit,
                total: limit + 1,
                pages: 2,
              });
            } else {
              json.pagination.generation = json.meta.generation = "other";
              for (const row of json.data.players)
                row.profile.name = "Wrong publication";
            }
            return route.fulfill({ response, json });
          }
        }
      }
      await route.continue();
    });
    await page.goto(link.href, { waitUntil: "domcontentloaded" });
    const rows = page.locator("[data-comparison-row]");
    const warning = page.locator('[role="alert"].notice-warning');
    await rows.or(warning).first().waitFor();
    assert.equal((await rows.count()) > 0, scenario !== "conflict");
    if (scenario === "changed")
      assert.ok(light.some((q) => q.has("v") && q.get("page") === "2"));
    assert.ok(light.length > 0);
    assert.ok(light.every((q) => !q.has("generation")));
    assert.ok(
      !(await page.locator("body").innerText()).includes("Wrong publication"),
    );
    if (scenario === "current") return assert.equal(pinned.length, 0);
    assert.ok(pinned.length > 0);
    for (const q of pinned) {
      assert.equal(q.get("generation"), String(publicationVersion));
      assert.equal(q.get("group"), light[0].get("group"));
      assert.ok(!q.has("detail") && !q.has("v"));
    }
  });
}
