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
    await page.route("https://**/data/sources/**", (route) => {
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

for (const width of [390, 1350]) {
  test(`repeated crests in the week and charts use the score download at ${width}px`, async (t) => {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    t.after(() => page.close());
    const images = new Set();
    page.on("request", (request) => {
      if (request.resourceType() === "image") images.add(request.url());
    });
    await page.goto(home, { waitUntil: "networkidle" });
    const sources = await page
      .locator(".home-motw .score-marks img")
      .evaluateAll((marks) => marks.map((mark) => mark.currentSrc));
    assert.equal(sources.length, 2);
    const files = sources.map((url) => new URL(url).pathname.split("/").pop());
    const repeats = await page
      .locator("img")
      .evaluateAll(
        (tags, files) =>
          tags
            .filter((tag) => files.includes(tag.src.split("/").pop()))
            .map((tag) => tag.src),
        files,
      );
    assert.ok(
      repeats.length > 4,
      "choose a week with the same team outside the score",
    );
    for (const url of [...repeats, ...images]) {
      if (files.includes(new URL(url).pathname.split("/").pop()))
        assert.ok(sources.includes(url), "duplicated crest at " + url);
    }
  });
}

test("ready score marks supply their own pixels without constructing another image", async (t) => {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
  t.after(() => page.close());
  await page.addInitScript(() => {
    window.samples = [];
    const canvas = OffscreenCanvasRenderingContext2D.prototype;
    const draw = canvas.drawImage;
    canvas.drawImage = function (source, ...args) {
      if (
        source instanceof HTMLImageElement &&
        source.src.includes("/api/crest/")
      )
        window.samples.push({ url: source.src, attached: source.isConnected });
      return draw.call(this, source, ...args);
    };
  });
  const scripts = Promise.withResolvers();
  await page.route("**/_next/static/chunks/*.js*", async (route) => {
    await scripts.promise;
    await route.continue();
  });
  await page.goto(home, { waitUntil: "commit" });
  const marks = page.locator(".home-motw .score-marks img");
  await marks.nth(1).waitFor({ state: "attached" });
  const urls = await marks.evaluateAll(async (images) => {
    await Promise.all(images.map((i) => i.decode()));
    return images.map((i) => i.currentSrc);
  });
  scripts.resolve();
  await page.waitForFunction(() =>
    document.querySelector(".home-motw")?.style.getPropertyValue("--home"),
  );
  const samples = await page.evaluate(() => window.samples);
  for (const url of urls)
    assert.ok(
      samples.some((s) => s.url === url && s.attached),
      "sample the visible mark",
    );
});
