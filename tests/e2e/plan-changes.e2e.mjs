// Real /offres with local subscription responses. No Stripe customer or hosted page is used.
// PLAYWRIGHT_CORE=... node tests/e2e/plan-changes.e2e.mjs <site with accounts and plans enabled> <evidence directory>
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { mkdir, writeFile } from "node:fs/promises";
import { SUPPORTED_LANGUAGES } from "../../dashboard/frontend/src/i18n/config.js";
import { orderCopy } from "../../dashboard/frontend/src/i18n/subscription-server.js";
import { HINT_KEY } from "../../dashboard/frontend/src/services/account-hint.js";
import { accountStandIn } from "./support/account-stand-in.mjs";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright",
);
const [site, out] = process.argv.slice(2);
await mkdir(out, { recursive: true });
const browser = await chromium.launch();
const failures = [],
  observations = [];
async function check(lang, level, status, width) {
  const context = await browser.newContext({
    locale: lang,
    viewport: { width, height: 960 },
    serviceWorkers: "block",
  });
  try {
    await context.addCookies([{ name: "vega.lang", value: lang, url: site }]);
    await context.addInitScript((hint) => {
      localStorage.setItem(hint, "1");
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      );
    }, HINT_KEY);
    const { state, answer } = accountStandIn();
    state.session = true;
    const calls = [];
    await context.route(/\/api\/(auth|account)\//, async (route) => {
      const req = route.request(),
        path = new URL(req.url()).pathname;
      let [code, body] = answer(req.method(), path, req.postDataJSON()) ?? [
        404,
        {},
      ];
      if (path === "/api/account/session") body.level = level;
      if (path === "/api/account/billing")
        body = {
          level,
          hasStripeCustomer: true,
          portalAvailable: true,
          hasActiveSubscription: true,
          subscription: {
            subscriptionId: "sub_preview",
            status,
            level,
            amount: level === 2 ? 6900 : 19900,
            interval: "year",
            currentPeriodEnd: new Date(Date.now() + 86400000).toISOString(),
            cancelAtPeriodEnd: false,
          },
        };
      if (path === "/api/account/checkout")
        failures.push([lang, status, "second purchase"]);
      if (path === "/api/account/portal") {
        calls.push(req.postDataJSON());
        code = 200;
        body = { url: "https://billing.stripe.com/preview" };
      }
      await route.fulfill({ status: code, json: body });
    });
    await context.route("https://billing.stripe.com/**", (route) =>
      route.fulfill({ contentType: "text/html", body: "<h1>Test portal</h1>" }),
    );
    const page = await context.newPage();
    page.setDefaultTimeout(18000);
    page.on("pageerror", (e) => failures.push([lang, status, e.message]));
    await page.goto(site + "/offres", { waitUntil: "domcontentloaded" });
    const own = page.locator("[data-plan][data-own]"),
      pro = page.locator('[data-plan="pro"]'),
      copy = orderCopy(lang);
    await own.locator("button").waitFor();
    await page.locator('[data-interval="year"][aria-pressed="true"]').waitFor();
    await page.locator('[data-interval="month"]').click();
    await own.getByText(copy.atEnd, { exact: true }).waitFor();
    const text = await pro.innerText();
    const note =
      level === 3
        ? copy.atEnd
        : status === "trialing"
          ? copy.endsTrial
          : copy.upgradeNow;
    const fits = await pro.evaluate(
      (el) =>
        el.scrollWidth <= el.clientWidth + 1 &&
        document.documentElement.scrollWidth <= innerWidth,
    );
    const ok =
      !!note &&
      text.includes(note) &&
      text.includes(copy.atEnd) === (level === 3) &&
      fits;
    observations.push({
      lang,
      level,
      status,
      width,
      ok,
      notice: text.split("\n").at(-1),
      fits,
    });
    if (!ok)
      failures.push([lang, level, status, text.split("\n").at(-1), fits]);
    if (lang === "fr" || lang === "en") {
      await pro.evaluate((card) =>
        card.scrollIntoView({ block: "center", behavior: "instant" }),
      );
      await page.screenshot({
        path: out + "/" + lang + "-" + level + "-" + status + ".png",
      });
    }
    await pro.locator("button").click();
    await page.getByText("Test portal", { exact: true }).waitFor();
    assert.deepEqual(calls, [{ plan: "pro", interval: "month" }]);
  } finally {
    await context.close();
  }
}
try {
  for (const lang of SUPPORTED_LANGUAGES) {
    await check(lang, 2, "active", 1280);
    await check(lang, 2, "trialing", 390);
    await check(lang, 3, "active", 320);
  }
} finally {
  await browser.close();
  await writeFile(
    out + "/observations.json",
    JSON.stringify(observations, null, 2),
  );
}
assert.deepEqual(failures, []);
console.log(
  "Paid annual plans and free trials show the correct timing before switching to monthly in every language.",
);
