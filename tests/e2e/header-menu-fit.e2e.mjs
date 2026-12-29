// The desktop menus are active from 641 px. Keep every page reachable after rotation
// and through keyboard navigation, including the sixth item in the players menu.
// PLAYWRIGHT_CORE=... node tests/e2e/header-menu-fit.e2e.mjs http://127.0.0.1:3306
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
);
const origin = process.argv[2] || "http://127.0.0.1:3306";
const langs = process.argv.slice(3);
const browser = await chromium.launch();
const failures = [];
let measured = 0;
try {
  for (const lang of langs.length
    ? langs
    : ["fr", "en", "de", "es", "it", "nl", "pt", "ru"]) {
    const page = await browser.newPage({
      viewport: { width: 1280, height: 900 },
      reducedMotion: "reduce",
    });
    try {
      await page
        .context()
        .addCookies([{ name: "vega.lang", value: lang, url: origin }]);
      await page.goto(origin + "/retractation", { waitUntil: "load" });
      await page
        .locator("html[lang='" + lang + "']")
        .waitFor({ state: "attached", timeout: 5000 });
      const buttons = page.locator('button[aria-controls="nav-panel"]:visible');
      const panel = page.locator("#nav-panel.is-open");
      await buttons.first().waitFor();
      await page.evaluate(() => document.fonts.ready);
      assert.equal(await buttons.count(), 4);
      const check = async (label) => {
        await panel.waitFor({ timeout: 3000 });
        const items = await panel.locator("a[href]").evaluateAll((links) => {
          const box = document
            .getElementById("nav-panel")
            .getBoundingClientRect();
          return links.map((a) => {
            const b = a.getBoundingClientRect();
            const r = document.createRange();
            r.selectNodeContents(a.querySelector("span:last-child") || a);
            const text = r.getBoundingClientRect();
            return {
              page: a.getAttribute("href"),
              visible:
                Math.min(b.left, text.left) >= Math.max(0, box.left) - 1 &&
                Math.max(b.right, text.right) <=
                  Math.min(innerWidth, box.right) + 1 &&
                b.bottom <= box.bottom + 1 &&
                text.bottom <= box.bottom + 1 &&
                b.width > 0 &&
                b.height > 0,
            };
          });
        });
        measured += items.length;
        assert.ok(items.length >= 2);
        for (const item of items)
          if (!item.visible) failures.push({ lang, label, page: item.page });
      };
      for (let i = 0; i < 4; i++) {
        const button = buttons.nth(i);
        await button.focus();
        await button.press("ArrowDown");
        await panel.locator("a:focus").first().waitFor({ timeout: 3000 });
        for (const width of [1280, 768, 641, 866, 920, 1024, 1440]) {
          await page.setViewportSize({ width, height: 900 });
          await page.evaluate(
            () =>
              new Promise((resolve) =>
                requestAnimationFrame(() => requestAnimationFrame(resolve)),
              ),
          );
          await check("keyboard " + width);
        }
        await page.keyboard.press("Escape");
        await panel.waitFor({ state: "hidden" });
        assert.ok(await button.evaluate((b) => b === document.activeElement));
      }
      for (const width of [641, 768, 864, 1024]) {
        await page.setViewportSize({ width, height: 900 });
        for (let i = 0; i < 4; i++) {
          await buttons.nth(i).hover();
          await check("mouse " + width);
        }
        await page.keyboard.press("Escape");
        await page.mouse.move(1, 1);
      }
    } finally {
      await page.context().close();
    }
  }
} finally {
  await browser.close();
}
console.info({ measured, clipped: failures.length });
assert.deepEqual(failures.slice(0, 12), []);
