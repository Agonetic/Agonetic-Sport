// PLAYWRIGHT_CORE=… node tests/e2e/checkout-consent.e2e.mjs <local site with plans and accounts>
// A second billing check can change trial eligibility. Payment must match the specific
// terms shown at the last click, even after a refusal and a retry.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { HINT_KEY } from "../../dashboard/frontend/src/services/account-hint.js";
import { accountStandIn } from "./support/account-stand-in.mjs";

const { chromium } = createRequire(import.meta.url)(
  process.env.PLAYWRIGHT_CORE || "playwright",
);
const site = new URL(process.argv[2]);
assert.ok(["localhost", "127.0.0.1", "[::1]"].includes(site.hostname));
const target = "https://checkout.example.test/ours";
const browser = await chromium.launch();
async function check(width, plan, interval, initial, replies, reopen = false) {
  const context = await browser.newContext({
    locale: "fr-FR",
    viewport: { width, height: 900 },
  });
  const { state, answer } = accountStandIn();
  state.session = true;
  const calls = [],
    visits = [],
    errors = [];
  try {
    await context.addInitScript((key) => {
      localStorage.setItem(key, "1");
      localStorage.setItem(
        "vega.consent.v1",
        JSON.stringify({ measurement: false, at: new Date().toISOString() }),
      );
    }, HINT_KEY);
    await context.route("**/*", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.href === target) {
        visits.push(target);
        return route.fulfill({
          contentType: "text/html",
          body: "<h1>Test checkout</h1>",
        });
      }
      if (url.origin !== site.origin) return route.abort();
      if (url.pathname === "/api/account/checkout") {
        const hasTrial = replies[calls.length];
        calls.push(request.postDataJSON());
        return route.fulfill({ json: { url: target, hasTrial } });
      }
      if (url.pathname === "/api/account/billing")
        return route.fulfill({
          json: {
            level: 1,
            subscription: initial ? null : { status: "canceled" },
          },
        });
      const result = answer(
        request.method(),
        url.pathname,
        request.postData() ? request.postDataJSON() : null,
      );
      if (result) return route.fulfill({ status: result[0], json: result[1] });
      return route.continue();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(site.origin + "/offres");
    await page.locator('[data-plan="free"][data-own]').waitFor();
    await page.locator('[data-interval="' + interval + '"]').click();
    await page
      .locator('[data-plan="' + plan + '"] button')
      .first()
      .click();
    const dialog = page.locator("dialog[open]");
    const consent = dialog.locator("button").first();
    for (let i = 0; i < replies.length; ++i) {
      await dialog.locator("#plan-order-due:not([aria-busy])").waitFor();
      const trial = (await consent.innerText()).includes("essai");
      assert.equal(
        trial,
        initial && plan === "plus" && !replies.slice(0, i).includes(false),
      );
      const approved = trial === replies[i];
      const response = page.waitForResponse(
        (r) => new URL(r.url()).pathname === "/api/account/checkout",
      );
      await consent.click();
      await response;
      await page
        .locator('dialog[open] [role="status"], h1:text-is("Test checkout")')
        .first()
        .waitFor();
      assert.equal(calls.length, i + 1);
      assert.deepEqual(
        [calls[i].plan, calls[i].interval, calls[i].locale],
        [plan, interval, "fr"],
      );
      if (approved) {
        await page.waitForURL(target);
        assert.deepEqual(visits, [target]);
        assert.equal(i, replies.length - 1);
      } else {
        assert.deepEqual(
          visits,
          [],
          "a changed or absent trial must never open the payment page",
        );
        assert.equal(await dialog.isVisible(), true);
        if (reopen) {
          await dialog.locator("button").last().click();
          await page
            .locator('[data-plan="' + plan + '"] button')
            .first()
            .click();
        }
      }
    }
    assert.deepEqual(errors, []);
    console.log(
      "ok",
      width,
      plan,
      interval,
      "approvals",
      calls.length,
      "redirects",
      visits.length,
    );
  } finally {
    await context.close();
  }
}
try {
  for (const width of [390, 1280]) {
    await check(width, "plus", "year", true, [true]);
    await check(width, "pro", "month", false, [false]);
    await check(width, "plus", "month", true, [undefined]);
    await check(width, "plus", "month", true, [false, false]);
    await check(width, "plus", "month", true, [false, false], true);
    await check(width, "plus", "month", true, [false, undefined, false]);
    await check(width, "plus", "year", false, [true]);
    await check(width, "plus", "year", true, [false, true]);
  }
} finally {
  await browser.close();
}
