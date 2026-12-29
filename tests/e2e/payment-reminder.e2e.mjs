// Real account pages with account-preview.mjs in past_due (port 3285) and unpaid (3286) modes.
// The site needs accounts and payments enabled against local stand-ins. No Stripe account is used.
// node tests/e2e/payment-reminder.e2e.mjs <evidence directory> [past_due origin] [unpaid origin]
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir } from "node:fs/promises";
import { SUPPORTED_LANGUAGES } from "../../dashboard/frontend/src/i18n/config.js";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright",
);
const [out, due = "http://127.0.0.1:3285", unpaid = "http://127.0.0.1:3286"] =
  process.argv.slice(2);
await mkdir(out, { recursive: true });
const browser = await chromium.launch();
const failures = [];
try {
  for (const [status, origin, width] of [
    ["past_due", due, 390],
    ["unpaid", unpaid, 1280],
  ]) {
    for (const lang of SUPPORTED_LANGUAGES) {
      const context = await browser.newContext({
        locale: lang,
        viewport: { width, height: 900 },
      });
      await context.addCookies([
        { name: "vega.lang", value: lang, url: origin },
      ]);
      await context.addInitScript(() =>
        localStorage.setItem(
          "vega.consent.v1",
          JSON.stringify({ measurement: false, at: new Date().toISOString() }),
        ),
      );
      const page = await context.newPage();
      page.on("pageerror", (e) => failures.push([status, lang, e.message]));
      await page.goto(origin + "/compte#abonnement", {
        waitUntil: "domcontentloaded",
      });
      await page.locator("#account-tab-settings").waitFor({ timeout: 20000 });
      if (new URL(page.url()).hash !== "#abonnement") {
        failures.push([
          status,
          lang,
          "The sign-in return lost the subscription section",
          page.url(),
        ]);
        // Check the actual message too, even if a customer had to find the settings by hand.
        await page.locator("#account-tab-settings").click();
      }
      const plan = page.locator("#abonnement");
      await plan.locator("button").first().waitFor({ timeout: 20000 });
      await plan.scrollIntoViewIfNeeded();
      const text = await plan.innerText();
      const fits = await plan.evaluate(
        (row) =>
          row.scrollWidth <= row.clientWidth + 1 &&
          document.documentElement.scrollWidth <= innerWidth,
      );
      if (
        !fits ||
        !text.includes("Stripe") ||
        (lang === "fr" &&
          (!/banque/.test(text) || !/carte/.test(text) || /refusé/i.test(text)))
      ) {
        failures.push([status, lang, fits, text.slice(0, 170)]);
      }
      if (lang === "fr")
        await page.screenshot({ path: out + "/" + status + ".png" });
      await context.close();
    }
  }
} finally {
  await browser.close();
}
assert.deepEqual(failures, []);
console.log(
  "Both renewal notices show the bank and card instructions in all " +
    SUPPORTED_LANGUAGES.length +
    " languages.",
);
