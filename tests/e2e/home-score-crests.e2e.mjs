// Run with a saved week containing a featured match with two mirrored club crests.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const home = process.argv[2];
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
});
after(() => browser.close());

for (const width of [390, 1350]) {
  test(`the score and its colours need no second connection for the two marks at ${width}px`, async (t) => {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    t.after(() => page.close());
    const direct = [];
    await page.route("https://**/data/sources/**", (route) => {
      direct.push(new URL(route.request().url()).pathname);
      return route.abort();
    });
    await page.goto(home, { waitUntil: "domcontentloaded" });
    const marks = page.locator(".home-motw .score-marks img");
    await marks.nth(1).waitFor();
    const served = await marks.evaluateAll((images) =>
      images.map((i) => i.src),
    );
    assert.equal(served.length, 2);
    for (const src of served) {
      assert.equal(new URL(src).origin, new URL(home).origin);
      assert.match(new URL(src).pathname, /^\/api\/crest\/data\/sources\//);
    }
    await marks.evaluateAll((images) =>
      Promise.all(images.map((i) => i.decode())),
    );
    await page.waitForFunction(() =>
      document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
    );
    const teamImages = page.locator(".home-score-team img");
    assert.deepEqual(
      await teamImages.evaluateAll((images) => images.map((i) => i.currentSrc)),
      served,
    );
    assert.ok(
      await teamImages.evaluateAll((images) =>
        images.every((i) => i.naturalWidth > 0),
      ),
    );
  });
}

test("an unavailable local copy retries the original source for the team and its large mark", async (t) => {
  const page = await browser.newPage();
  t.after(() => page.close());
  const blocked = new Set();
  await page.route("**/api/crest/**", (route) => {
    blocked.add(
      new URL(route.request().url()).pathname.slice("/api/crest".length),
    );
    return route.fulfill({ status: 404 });
  });
  await page.goto(home, { waitUntil: "networkidle" });
  assert.equal(blocked.size, 2);
  const pictures = page.locator(
    ".home-motw .score-marks img, .home-score-team img",
  );
  await pictures.evaluateAll((images) =>
    Promise.all(images.map((i) => i.decode())),
  );
  const sources = await pictures.evaluateAll((images) =>
    images.map((i) => i.currentSrc),
  );
  assert.equal(sources.length, 4);
  for (const src of sources) {
    assert.notEqual(new URL(src).origin, new URL(home).origin);
    assert.ok(blocked.has(new URL(src).pathname));
  }
  await page.waitForFunction(() =>
    document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
  );
});
