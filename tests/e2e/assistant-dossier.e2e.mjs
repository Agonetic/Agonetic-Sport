// Supply the local URL of a generated dossier on an assistant-enabled build.
// Check the public actions on a narrow phone, a standard phone and a desktop.
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const url = new URL(process.argv[2]);
assert(["127.0.0.1", "localhost", "[::1]"].includes(url.hostname));
assert.match(url.pathname, /\/dossiers\/[a-f0-9-]{36}$/);
const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH,
});
const small = [];
try {
  for (const width of [320, 390, 1280]) {
    const page = await browser.newPage({ viewport: { width, height: 844 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const response = await page.goto(url.href, {
      waitUntil: "domcontentloaded",
    });
    assert.equal(response.status(), 200);
    const article = page
      .getByRole("article")
      .filter({ has: page.locator("h1") });
    await article.locator("h1").waitFor();
    await page.evaluate(() => document.fonts.ready);
    const links = article.locator("footer nav a");
    assert.equal(await links.count(), 2);
    assert.match(await links.first().getAttribute("href"), /\/matchs\b/);
    assert.match(await links.last().getAttribute("href"), /\/agon\b/);
    for (const action of [
      article.locator("header button").first(),
      links.first(),
      links.last(),
    ]) {
      await action.scrollIntoViewIfNeeded();
      const box = await action.boundingBox();
      assert(box && box.x >= 0 && box.x + box.width <= width + 1);
      if (box.height < 40 || box.width < 40) {
        small.push([width, await action.innerText(), box.width, box.height]);
      }
    }
    assert.deepEqual(errors, []);
    await page.close();
  }
  assert.deepEqual(
    small,
    [],
    "Some public dossier actions are too small to tap",
  );
} finally {
  await browser.close();
}
