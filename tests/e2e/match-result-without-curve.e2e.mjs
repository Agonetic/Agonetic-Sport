// node tests/e2e/match-result-without-curve.e2e.mjs <origin> [screenshots directory]
// A goal list is optional for the final verdict. None of the Scottish winners
// below has a complete list, so no probability curve can stand in for the result.
import { createRequire } from "node:module";
import assert from "node:assert/strict";
import { join } from "node:path";

const [, , origin, out] = process.argv;
const browser = await createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright-core",
).chromium.launch();
const cases = [
  ["m_v0788018", "3–4", "Après prolongation"],
  ["m_v0788015", "1–3", "Après prolongation"],
  ["m_v0788051", "2–3", "Après prolongation"],
  ["m_v0788006", "1–1", "Tirs au but 4–3"],
  ["m_v0788009", "1–1", "Tirs au but 7–8"],
  ["m_v0788028", "2–2", "Tirs au but 3–0"],
  ["m_v0788041", "0–0", "Tirs au but 4–5"],
  ["m_v0788045", "0–0", "Tirs au but 4–3"],
  ["m_v0762283", "0–0", "Tirs au but 4–2"],
  ["m_v0795260", "0–0", "Tirs au but 0–3"],
  ["m_v0795751", "0–0", "Tirs au but 7–8"],
];
const failures = [];
try {
  for (const width of [320, 390, 1280]) {
    const page = await browser.newPage({
      viewport: { width, height: 900 },
      locale: "fr",
      isMobile: width < 600,
      hasTouch: width < 600,
    });
    await page
      .context()
      .addCookies([{ name: "vega.lang", value: "fr", url: origin }]);
    await page.addInitScript(() => {
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      );
      localStorage.setItem(
        "statarena.theme",
        innerWidth === 390 ? "dark" : "light",
      );
    });
    page.on("pageerror", (error) => failures.push([width, error.name]));
    for (const [id, score, label] of cases) {
      await page.goto(new URL("/matchs/?id=" + id, origin).href);
      const box = page
        .locator(".ms-score:visible, .scoreboard-center:visible")
        .first();
      await box.waitFor({ timeout: 10000 });
      await page.evaluate(() => document.fonts.ready);
      const text = (await box.innerText())
        .replace(/\s+/g, " ")
        .replace(/\s*[-–:]\s*/g, "–")
        .toLowerCase();
      if (!text.includes(score) || !text.includes(label.toLowerCase()))
        failures.push([id, width, text, score, label]);
      if (out && ["m_v0788018", "m_v0788009", "m_v0795260"].includes(id))
        await page.screenshot({ path: join(out, `${id}-${width}.png`) });
      if (["m_v0788018", "m_v0788009", "m_v0795260"].includes(id)) {
        await page.goto(
          new URL("/matchs/?id=" + id + "&view=board", origin).href,
        );
        const clock = page.getByRole("slider", { name: "Minute" });
        await clock.waitFor({ timeout: 10000 });
        await clock.press("End");
        const end = await clock.getAttribute("aria-valuetext");
        const last = id === "m_v0795260" ? 90 : 120;
        if (end !== last + "′, " + score) failures.push([id, width, end, last]);
      }
    }
    await page.close();
  }
} finally {
  await browser.close();
}
assert.deepEqual(failures, []);
