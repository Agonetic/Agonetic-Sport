// PLAYWRIGHT_CORE=/path/to/playwright-core node tests/e2e/favorites-paint.e2e.mjs ORIGIN [ROWS]
// Set PAINT_TRACE to a file path for a Chromium timeline of the five measured keys.
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const [, , origin = "http://127.0.0.1:3000", rows = "500"] = process.argv;
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
try {
  const page = await browser.newPage({ reducedMotion: "reduce" });
  await page.addInitScript((count) => {
    const entries = Array.from({ length: count }, (_, i) => ({
      id: "p_" + String(i).padStart(6, "0"),
      kind: "players",
      name: "Player " + i,
    }));
    localStorage.setItem(
      "statarena.research.v1",
      JSON.stringify({
        version: 1,
        activeList: "main",
        lists: [{ id: "main", name: "Saved", entries }],
      }),
    );
  }, Number(rows));
  // The saved list comes from the browser even when the data service is down.
  await page.route("**/api/**", (route) => {
    if (!route.request().url().includes("/api/dashboard/manifest"))
      return route.abort();
    const year = new Date().getFullYear();
    const season = year + "/" + (year + 1);
    return route.fulfill({
      json: {
        schemaVersion: 5,
        storage: "aws-relational",
        publicationVersion: "1",
        defaultSeason: season,
        seasons: [{ id: season, chunks: [] }],
        competitions: [],
        capabilities: {},
      },
    });
  });
  await page.goto(origin + "/joueurs?playersView=lists");
  await page.locator(".favorites-new-trigger").click();
  const grid = page.locator(".favorites-rows");
  const input = page.locator(".favorites-new-form input");
  await page.evaluate(() => document.fonts.ready);
  const type = async (letter) => {
    await page.keyboard.press(letter);
    await page.evaluate(
      () =>
        new Promise((done) =>
          requestAnimationFrame(() => requestAnimationFrame(done)),
        ),
    );
  };
  await type("t");
  const before = await grid.boundingBox();
  if (process.env.PAINT_TRACE) {
    await browser.startTracing(page, {
      categories: ["devtools.timeline"],
      path: process.env.PAINT_TRACE,
    });
  }
  for (const letter of "alent") await type(letter);
  if (process.env.PAINT_TRACE) await browser.stopTracing();
  assert.equal(await input.inputValue(), "talent");
  assert.equal(await grid.locator("li").count(), Number(rows));
  assert.deepEqual(await grid.boundingBox(), before);

  const first = grid.locator(".favorites-row-link").first();
  await first.focus();
  await page.keyboard.press("Tab");
  assert.ok(
    await grid
      .locator(".research-bookmark")
      .first()
      .evaluate((button) => button.matches(":focus-visible")),
  );
  // Keep the large grid in a separate stacking context without clipping focus rings.
  const style = await grid.evaluate((el) => {
    const { isolation, overflow } = getComputedStyle(el);
    return { isolation, overflow };
  });
  assert.deepEqual(style, { isolation: "isolate", overflow: "visible" });
} finally {
  await browser.close();
}
