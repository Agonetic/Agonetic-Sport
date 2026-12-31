// Run against the production home with the current week and the consent bar.
// Count geometry reads, not elapsed time, so CPU and network load cannot mask
// an unnecessary layout in the task that makes the navigation interactive.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const home = process.argv[2] || "http://localhost:3000/";
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
});
after(() => browser.close());

for (const width of [412, 1350]) {
  const phone = width === 412;
  test(`home at ${width}px leaves the header alone without a title anchor or secondary navigation`, async (t) => {
    const page = await browser.newPage({
      viewport: { width, height: phone ? 823 : 940 },
      isMobile: phone,
      hasTouch: phone,
    });
    t.after(() => page.close());
    await page.addInitScript(() => {
      const rect = Element.prototype.getBoundingClientRect;
      window.unusedHeaderReads = 0;
      Element.prototype.getBoundingClientRect = function (...args) {
        if (
          this.matches("header.topbar") &&
          !document.querySelector(
            "#main [data-secondary-nav], #main h1:not(.sr-only), #main h1[data-phone-title]",
          )
        ) {
          window.unusedHeaderReads++;
        }
        return rect.apply(this, args);
      };
    });
    const response = await page.goto(home);
    assert.equal(response.status(), 200);
    await page.locator(".home-motw").waitFor();
    await page.locator(".consent").waitFor();
    await page.evaluate(() => document.fonts.ready);
    if (phone) {
      await page.evaluate(() =>
        window.scrollTo({ top: 500, behavior: "instant" }),
      );
      await page.locator(".topbar.is-scrolled").waitFor();
      await page.locator(".tabbar.is-mini").waitFor();
      await page.evaluate(() =>
        window.scrollTo({ top: 0, behavior: "instant" }),
      );
      await page.locator(".topbar:not(.is-scrolled)").waitFor();
      await page.locator(".tabbar:not(.is-mini)").waitFor();
    }
    assert.equal(await page.locator("#main [data-secondary-nav]").count(), 0);
    assert.equal(await page.evaluate(() => window.unusedHeaderReads), 0);
  });
}

test("phone highlights the current link without reading back the width it just set", async (t) => {
  const page = await browser.newPage({
    viewport: { width: 412, height: 823 },
    isMobile: true,
    hasTouch: true,
  });
  t.after(() => page.close());
  await page.addInitScript(() => {
    window.lensReadbacks = 0;
    const width = Object.getOwnPropertyDescriptor(
      HTMLElement.prototype,
      "offsetWidth",
    );
    Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
      ...width,
      get() {
        if (this.matches(".tabbar-lens") && this.style.width)
          window.lensReadbacks++;
        return width.get.call(this);
      },
    });
  });
  await page.goto(home);
  await page.waitForFunction(() => {
    const current = document.querySelector('.tabbar-item[aria-current="page"]');
    const glass = document.querySelector(".tabbar-lens");
    if (!current || !glass || glass.getAnimations().length) return false;
    const a = current.getBoundingClientRect();
    const b = glass.getBoundingClientRect();
    return (
      a.width > 0 &&
      Math.abs(a.x - b.x) <= 1 &&
      Math.abs(a.width - b.width) <= 1
    );
  });
  assert.equal(await page.evaluate(() => window.lensReadbacks), 0);
});
