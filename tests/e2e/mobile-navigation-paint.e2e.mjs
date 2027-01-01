// Run against a production home. Check the first rendered navigation before
// any browser bundles arrive, then the active bar after the tab is known.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const base = process.argv[2] || "http://localhost:3000/";
const browser = await chromium.launch({
  executablePath: process.env.CHROME_PATH,
});
after(() => browser.close());

function navigation() {
  const nav = document.querySelector(".tabbar");
  const button = document.querySelector(".topbar-actions");
  const bar = getComputedStyle(nav);
  const size = nav.getBoundingClientRect();
  return {
    filter: bar.backdropFilter,
    shadows: [bar.boxShadow, getComputedStyle(button, "::before").boxShadow],
    rims: [
      getComputedStyle(nav, "::before").maskImage,
      getComputedStyle(button, "::after").maskImage,
    ],
    button: getComputedStyle(button, "::before").backdropFilter,
    background: bar.backgroundColor,
    width: size.width,
    height: size.height,
    links: [...nav.querySelectorAll("a")].map((a) => a.href),
  };
}

for (const path of ["/", "/matchs"]) {
  test(`phone navigation stays readable without drawing the glass twice on ${path}`, async (t) => {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
      isMobile: true,
      hasTouch: true,
    });
    t.after(() => page.close());
    let release;
    const gate = new Promise((resolve) => {
      release = resolve;
    });
    await page.route(/\/_next\/static\/.*\.js(?:\?|$)/, async (route) => {
      await gate;
      await route.continue();
    });
    try {
      await page.goto(new URL(path, base).href, { waitUntil: "commit" });
      await page.locator(".tabbar").first().waitFor();
      await page.waitForFunction(
        () => performance.getEntriesByName("first-contentful-paint").length,
      );
      const before = await page.evaluate(navigation);
      assert.equal(before.links.length, 5);
      assert.ok(before.width > 0 && before.height > 0);
      assert.equal(
        before.filter,
        "none",
        "a temporary blur was drawn under the navigation",
      );
      assert.equal(
        before.button,
        "none",
        "a temporary blur was drawn under the header",
      );
      assert.match(
        before.background,
        /^rgb\(/,
        "the fallback should be opaque",
      );
      // Chromium serializes the four lengths of each shadow in order:
      // horizontal offset, vertical offset, blur, spread.
      const blur = (shadow) =>
        (shadow.match(/-?[\d.]+px/g) || []).filter((_, i) => i % 4 === 2);
      for (const shadow of before.shadows) {
        assert.match(shadow, /inset/, "the solid surface needs its outline");
        assert.ok(
          blur(shadow).every((radius) => radius === "0px"),
          "a blurred shadow was painted before the glass",
        );
      }
      assert.deepEqual(
        before.rims,
        ["none", "none"],
        "the glass gradients are not needed on a solid surface",
      );
      release();
      await page.waitForFunction(
        () =>
          getComputedStyle(document.querySelector(".tabbar")).backdropFilter !==
            "none" &&
          getComputedStyle(
            document.querySelector(".topbar-actions"),
            "::before",
          ).backdropFilter !== "none",
      );
      const ready = await page.evaluate(navigation);
      assert.equal(ready.width, before.width);
      assert.equal(ready.height, before.height);
      assert.deepEqual(ready.links, before.links);
      assert.match(ready.filter, /blur/);
      assert.match(ready.button, /blur/);
      for (const shadow of ready.shadows)
        assert.ok(blur(shadow).some((radius) => parseFloat(radius) > 0));
      for (const rim of ready.rims) assert.match(rim, /gradient/);
      await page.locator('.tabbar-item[aria-current="page"]').waitFor();
    } finally {
      release();
    }
  });
}
