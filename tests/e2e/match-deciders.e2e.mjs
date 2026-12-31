// PLAYWRIGHT_CORE=... node tests/e2e/match-deciders.e2e.mjs ORIGIN [chromium|webkit]
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const [, , origin, engine = "chromium"] = process.argv;
const browser = await createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
)[engine].launch();
const cases = [
  // A non-level second leg, a level direct shoot-out and a scoreless extra period.
  ["m_v0736952", 90, "4–5"],
  ["m_v0002302", 90, "5–6"],
  ["m_v0761466", 120, "3–1"],
];
const errors = [];
try {
  for (const width of [390, 1440]) {
    const page = await browser.newPage({
      locale: "fr",
      viewport: { width, height: 900 },
      isMobile: width < 600,
      hasTouch: width < 600,
    });
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: "fr", url: origin }]);
    await page.addInitScript(() =>
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      ),
    );
    for (const [id, duration, score] of cases) {
      try {
        await page.goto(new URL("/matchs?id=" + id, origin).href);
        const chart = page.locator('[data-chart="win-probability"]').first();
        const choice = page
          .getByRole("button", { name: /probabilité de victoire/i })
          .first();
        await choice.or(chart).first().waitFor({ timeout: 8000 });
        if (!(await chart.isVisible()) && (await choice.isVisible()))
          await choice.click();
        await chart.waitFor({ timeout: 6000 });
        const figure = chart.locator("xpath=ancestor::figure[1]");
        const span = Number(
          await chart.locator("[data-span]").first().getAttribute("data-span"),
        );
        assert.equal(span, duration);
        assert.equal(
          (await chart.locator("[data-extra-time]").count()) > 0,
          duration === 120,
        );
        const text = await figure.innerText();
        assert.ok(
          text.includes(score),
          "shoot-out " + score + " missing from " + text.slice(0, 170),
        );
        console.log(id, width, span, score);
      } catch (error) {
        errors.push([id, width, error.message.slice(0, 230)]);
      }
    }
    await page.close();
  }
} finally {
  await browser.close();
}
assert.deepEqual(errors, []);
