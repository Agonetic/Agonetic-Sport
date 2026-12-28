// The subscription code against the real Stripe, in its test mode, through time: a person buys on Stripe's own payment
// page, changes and stops the plan in Stripe's own portal, and a test clock moves the months. What a month, a refused
// card or an end of trial does is Stripe's word, not the stand-in's (backend/account/test/stripe-stand-in.mjs).
//
// Real: Stripe, its two pages (Chromium), the account front and store on a local PostgreSQL, the terms read on the site
// in production. The e-mails are written in the folder. Production is only read, no card is real.
//
//   VEGA_V2_ACCOUNT_TEST_DSN=postgresql://postgres@127.0.0.1:5432/vega_v2_account_test PLAYWRIGHT=<playwright>
//     node tests/e2e/accounts/stripe-time-travel.mjs <folder> [story...]
//
// The key is read from ~/.vega/stripe-test-key (STRIPE_KEY_FILE), never printed; a live one is refused.
import { createHmac, randomBytes } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { homedir } from "node:os";
import path from "node:path";
import { createFrontFromEnv } from "../../../backend/account/src/front.mjs";
import { createPool, createStore } from "../../../backend/account/src/store.mjs";
import { BILLING_EVENTS, encodeForm, STRIPE_VERSION } from "../../../backend/account/src/stripe.mjs";
import { localInvoker } from "../../../backend/account/src/store-client.mjs";
import { AUTH_URL, DSN, event, freshBase, jwksServer, makeKey, SITE, token } from "../../../backend/account/test/support.mjs";
import { setUpStripe } from "../../../backend/account/scripts/stripe-setup.mjs";

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT || "playwright");
const [OUT, ...ONLY] = process.argv.slice(2);
if (!OUT) throw new Error("usage: stripe-time-travel.mjs <folder> [story...]");
mkdirSync(OUT, { recursive: true });
const KEY = readFileSync(process.env.STRIPE_KEY_FILE || path.join(homedir(), ".vega", "stripe-test-key"), "utf8").trim();
if (!/^(sk|rk)_test_\w+$/.test(KEY)) throw new Error("a secret test key is expected");
// The code gives a plan bought with a test card one day. Under a live key's name it behaves as in production; every
// request leaves with the test key all the same (`stripeFetch`).
const AS_LIVE = "sk_live_timetravel", SECRET = `whsec_${randomBytes(24).toString("hex")}`;
const PUBLIC = "https://app.agonetic.com", HOUR = 3600, DAY = 24 * HOUR;
const RUN = Date.now().toString(36);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const iso = (at) => new Date(at * 1000).toISOString().slice(0, 16);
const euros = (cents) => (cents / 100).toFixed(2);

async function api(method, route, params = {}) {
  const form = encodeForm(params).toString(), isRead = method === "GET";
  for (let tries = 0; ; tries++) {
    const response = await fetch(`https://api.stripe.com/v1/${route}${isRead && form ? `?${form}` : ""}`, {
      method,
      headers: { authorization: `Bearer ${KEY}`, "stripe-version": STRIPE_VERSION, ...(!isRead && { "content-type": "application/x-www-form-urlencoded" }) },
      ...(!isRead && { body: form }),
    }).catch((error) => ({ ok: false, status: 0, json: async () => ({ error: { message: error.message } }) }));
    const body = await response.json();
    if (response.ok) return body;
    if (![0, 429].includes(response.status) || tries > 5) throw new Error(`${method} ${route.replace(/_\w{8,}/g, "_…")}: ${response.status} ${body.error?.code ?? ""} ${body.error?.message ?? ""}`);
    await sleep(1000 * (tries + 1));
  }
}

await setUpStripe({ secretKey: KEY, say: (line) => console.log(`setup: ${line}`) });
const db = await freshBase(), pool = createPool(DSN, { role: "vega_account" }), store = localInvoker(createStore({ pool }).handle);
const browser = await chromium.launch({ headless: process.env.HEADED !== "1" });
const results = [];

/** One person, on a clock of their own at Stripe. */
async function person(story, { lang = "en" } = {}) {
  const frozen = await api("POST", "test_helpers/test_clocks", { frozen_time: Math.floor(Date.now() / 1000), name: `${story} ${RUN}` });
  const id = `acc-${story}-${RUN}`, email = `${story}-${RUN}@example.com`, signer = makeKey("k1"), mails = [], logs = [], refusals = [], told = [];
  const s = { story, id, email, now: frozen.frozen_time, start: frozen.frozen_time, mails, logs, refusals, told, customer: null, step: 0 };
  const stripeFetch = async (url, options = {}) => {
    if (url.startsWith("https://api.resend.com/")) {
      const mail = JSON.parse(options.body);
      mails.push(mail.subject);
      writeFileSync(path.join(OUT, `${story}-mail-${mails.length}.html`), mail.html);
      return new Response('{"id":"m"}', { status: 200 });
    }
    if (!url.startsWith("https://api.stripe.com/")) return fetch(url, options);
    const at = new URL(url), body = new URLSearchParams(options.body);
    // A customer of this clock; the lists by address and by day leave the clocks' own out unless asked.
    if (options.method === "POST" && at.pathname === "/v1/customers") body.set("test_clock", frozen.id);
    if (options.method === "GET" && ["/v1/customers", "/v1/subscriptions"].includes(at.pathname) && !at.searchParams.has("customer")) at.searchParams.set("test_clock", frozen.id);
    const response = await fetch(at, { ...options, ...(options.method === "POST" && { body: body.toString() }), headers: { ...options.headers, authorization: `Bearer ${KEY}` } });
    if (!response.ok) refusals.push(`${options.method} ${at.pathname.replace(/_\w{8,}/g, "_…")} ${response.status} ${(await response.clone().json().catch(() => ({}))).error?.message ?? ""}`);
    return response;
  };
  const handler = createFrontFromEnv(
    {
      VEGA_NEON_AUTH_URL: AUTH_URL, VEGA_SITE_ORIGINS: SITE, VEGA_PASS_KEYS: `k1:${Buffer.alloc(32, 7).toString("base64url")}`, VEGA_PASS_KEY_CURRENT: "k1",
      VEGA_ACCOUNT_STORE_FUNCTION: "store", VEGA_STRIPE_SECRET_KEY: AS_LIVE, VEGA_STRIPE_WEBHOOK_SECRET: SECRET, VEGA_RESEND_API_KEY: "re_x", VEGA_MAIL_FROM: "Agonetic Sport <support@agonetic.com>", VEGA_SITE_URL: PUBLIC,
    },
    { invoke: store, fetchJwks: jwksServer(() => [signer]).fetch, clock: () => s.now, stripeFetch, neon: { deleteUser: async () => ({ ok: true }) }, log: (line) => logs.push(line) },
  );
  s.ask = async (method, route, body, who = { id, email }) => {
    const headers = { "X-Vega-Session": token(signer, { sub: who.id, email: who.email, iat: s.now - 10, exp: s.now + 890 }), "Content-Type": "application/json" };
    const out = await handler(event(method, route, { headers, ...(body !== undefined && { body: JSON.stringify(body) }) }));
    const answer = JSON.parse(out.body);
    return { status: out.statusCode, body: answer, code: answer.error?.code };
  };
  s.level = async (who = id) => (await db.query("SELECT account.level_of($1, to_timestamp($2)) AS level", [who, s.now])).rows[0].level;
  s.daily = () => handler({ version: "0", source: "aws.events", "detail-type": "Scheduled Event" });
  s.check = (name, wanted, found) => {
    const ok = JSON.stringify(wanted) === JSON.stringify(found);
    results.push({ story, name, ok, wanted, found });
    console.log(`${ok ? "ok    " : "NOT OK"} ${story}: ${name}${ok ? "" : `\n         expected ${JSON.stringify(wanted)}\n         got      ${JSON.stringify(found)}`}`);
  };
  s.note = (text) => {
    results.push({ story, note: text });
    console.log(`       ${story}: ${text}`);
  };
  const seen = new Set();
  /** Stripe's events for this person, handed to the webhook as Stripe signs them, until none comes for a while. */
  s.settle = async (quiet = 3) => {
    s.customer ??= (await db.query("SELECT customer_id FROM account.stripe_customers WHERE account_id = $1", [id])).rows[0]?.customer_id;
    for (let still = 0; still < quiet; ) {
      const fresh = [];
      for (let after; ; ) {
        const page = await api("GET", "events", { types: BILLING_EVENTS, limit: 100, created: { gte: Math.floor(BEGUN / 1000) - 60 }, starting_after: after });
        fresh.push(...page.data.filter(({ id: one, data }) => !seen.has(one) && [data.object.customer?.id ?? data.object.customer].includes(s.customer)));
        if (!page.has_more) break;
        after = page.data.at(-1).id;
      }
      for (const one of fresh.reverse()) {
        const body = JSON.stringify(one), signature = `t=${s.now},v1=${createHmac("sha256", SECRET).update(`${s.now}.${body}`).digest("hex")}`;
        const { statusCode } = await handler(event("POST", "/account/stripe", { headers: { "Stripe-Signature": signature }, body }));
        told.push(`${one.type}${one.data.object.status ? ` (${one.data.object.status})` : ""} -> ${statusCode}`);
        if (statusCode !== 200) s.check(`event ${one.type}`, 200, statusCode);
        seen.add(one.id);
      }
      still = fresh.length ? 0 : still + 1;
      await sleep(1500);
    }
  };
  /** The clock at Stripe moved to `to`, then what Stripe says of it. */
  s.until = async (to) => {
    await api("POST", `test_helpers/test_clocks/${frozen.id}/advance`, { frozen_time: to });
    for (let status = "advancing"; status !== "ready"; await sleep(1500)) {
      ({ status } = await api("GET", `test_helpers/test_clocks/${frozen.id}`));
      if (status === "internal_failure") throw new Error("Stripe's clock failed");
    }
    s.now = to;
    await s.settle();
  };
  s.sub = async () => (await api("GET", "subscriptions", { customer: s.customer, status: "all", expand: ["data.schedule"] })).data.sort((a, b) => b.created - a.created || b.start_date - a.start_date)[0];
  s.end = (sub) => sub.items.data[0].current_period_end;
  s.paid = async () => (await api("GET", "invoices", { customer: s.customer, limit: 100 })).data.filter(({ status }) => status === "paid").map(({ amount_paid }) => amount_paid).reverse();
  s.returned = async () => (await api("GET", "charges", { customer: s.customer, limit: 100 })).data.reduce((sum, { amount_refunded }) => sum + amount_refunded, 0);
  /** The state in one line, to compare. */
  s.stands = async () => {
    const sub = await s.sub();
    return { stripe: sub.status, price: sub.items.data[0].price.lookup_key, ends: sub.cancel_at_period_end || sub.cancel_at != null, level: await s.level() };
  };
  s.close = () => api("DELETE", `test_helpers/test_clocks/${frozen.id}`).catch(() => {});

  const context = await browser.newContext({ locale: lang === "fr" ? "fr-FR" : "en-GB", viewport: { width: 1280, height: 1000 } });
  // Back from Stripe's pages, the site in production has nothing to add.
  await context.route(`${PUBLIC}/**`, (route) => (route.request().isNavigationRequest() ? route.fulfill({ contentType: "text/html", body: "<h1>back</h1>" }) : route.abort()));
  const page = await context.newPage();
  page.setDefaultTimeout(30_000);
  const shot = (name) => page.screenshot({ path: path.join(OUT, `${story}-${++s.step}-${name}.png`), fullPage: true }).catch(() => {});
  const isBack = () => page.waitForURL((url) => url.origin === PUBLIC, { timeout: 60_000 });
  s.page = page;
  /** Orders on the site's API, then pays on Stripe's page. `cards`: tried in turn, the last one is taken. */
  s.buy = async (plan, interval, cards = ["4242424242424242"], { terms = "eu", confirm } = {}) => {
    const { status, body } = await s.ask("POST", "/account/checkout", { plan, interval, locale: lang, terms });
    if (status !== 200) throw new Error(`checkout ${status} ${JSON.stringify(body)}`);
    await page.goto(body.url, { waitUntil: "domcontentloaded" });
    const card = page.locator("#cardNumber");
    const choice = page.locator('[data-testid="card-accordion-item"], [data-testid="card-tab-button"]').first();
    await card.or(choice).first().waitFor();
    if (!(await card.isVisible())) await choice.click({ force: true });
    await card.waitFor();
    const said = (await page.locator("body").innerText()).replace(/\s+/g, " ");
    await shot("checkout");
    await page.locator("#cardExpiry").fill("12 / 34");
    await page.locator("#cardCvc").fill("123");
    if (await page.locator("#billingName").count()) await page.locator("#billingName").fill("Test Buyer");
    const link = page.locator("#enableStripePass");
    if ((await link.count()) && (await link.isChecked())) await link.uncheck({ force: true });
    const pay = page.locator(".SubmitButton, [data-testid='hosted-payment-submit-button']").first();
    const answers = [];
    for (const [i, number] of cards.entries()) {
      await card.fill(number);
      if (i === 0) {
        // The box is asked for: the first try goes without it.
        await pay.click();
        await sleep(1500);
        answers.push(new URL(page.url()).hostname === "checkout.stripe.com" ? "box required" : "NO BOX REQUIRED");
        await page.locator("#termsOfServiceConsentCheckbox").check({ force: true });
      }
      await pay.click();
      if (i < cards.length - 1) {
        const alert = page.locator(".FieldError, [role=alert]").filter({ hasText: /\S/ }).first();
        await alert.waitFor({ timeout: 45_000 });
        answers.push((await alert.innerText()).trim());
        await shot(`refused-${i + 1}`);
      }
    }
    if (confirm) await confirm(page);
    try {
      await isBack();
    } catch (error) {
      await shot("stuck");
      throw error;
    }
    await s.settle();
    return { said, answers, hasTrial: body.hasTrial };
  };
  /** The portal, on its first page or on a change asked for. */
  const portal = async (order) => {
    const { status, body } = await s.ask("POST", "/account/portal", order);
    if (status !== 200) throw new Error(`portal ${status} ${JSON.stringify(body)}`);
    await page.goto(body.url, { waitUntil: "domcontentloaded" });
    await page.waitForLoadState("networkidle", { timeout: 20_000 }).catch(() => {});
  };
  const button = (pattern) => page.locator("button, a").filter({ hasText: pattern }).first();
  const press = async (pattern, name) => {
    await button(pattern).waitFor().catch(async (error) => {
      await shot(`no-${name}`);
      throw error;
    });
    await button(pattern).click();
  };
  const text = async () => (await page.locator("body").innerText()).replace(/\s+/g, " ");
  s.change = async (plan, interval) => {
    await portal({ plan, interval });
    await button(/^\s*(confirm|confirmer|pay and subscribe|subscribe|s'abonner)/i).waitFor().catch(() => {});
    const said = await text();
    await shot(`change-${plan}-${interval}`);
    await press(/^\s*(confirm|confirmer|pay and subscribe|subscribe|s'abonner)/i, "confirm");
    await isBack().catch(() => shot("change-after"));
    await s.settle();
    return said;
  };
  s.cancel = async () => {
    await portal();
    const said = await text();
    await shot("portal");
    await press(/cancel subscription|annuler l.abonnement|résilier/i, "cancel");
    await sleep(2500);
    await shot("cancel-page");
    await press(/cancel subscription|annuler l.abonnement|résilier/i, "cancel-confirm");
    await sleep(3500);
    await shot("cancelled");
    await s.settle();
    return said;
  };
  s.resume = async () => {
    await portal();
    await shot("portal-ending");
    await press(/don.t cancel|renew subscription|resume|keep|ne pas annuler|renouveler|reprendre|conserver/i, "resume");
    await sleep(2500);
    await shot("resume-page");
    const again = button(/don.t cancel|renew subscription|^\s*renew|resume|ne pas annuler|renouveler|reprendre/i);
    if (await again.isVisible().catch(() => false)) await again.click();
    await sleep(3500);
    await shot("resumed");
    await s.settle();
  };
  return s;
}
const BEGUN = Date.now();
const card = async (s, name) => {
  const method = await api("POST", `payment_methods/${name}/attach`, { customer: s.customer });
  const sub = await s.sub();
  await api("POST", `subscriptions/${sub.id}`, { default_payment_method: method.id });
  await s.settle();
};

const STORIES = {
  /** Plus by the month: the free week, two payments, then a card that is refused until Stripe gives up. */
  async trial(s) {
    const { said, answers, hasTrial } = await s.buy("plus", "month");
    s.note(`payment page: ${said.slice(0, 420)}`);
    s.check("the free week is given, the terms' box is required", [true, ["box required"]], [hasTrial, answers]);
    s.check("bought: Plus is open, nothing paid", { stripe: "trialing", price: "vega_plus_month", ends: false, level: 2, paid: 0 }, { ...(await s.stands()), paid: (await s.paid()).reduce((a, b) => a + b, 0) });
    s.check("a second purchase is refused", "ALREADY_SUBSCRIBED", (await s.ask("POST", "/account/checkout", { plan: "pro", interval: "month", locale: "en", terms: "eu" })).code);
    await s.until(s.start + 3.5 * DAY);
    await s.daily();
    await s.daily();
    s.check("three days before the end of the trial, one reminder", 1, s.mails.filter((m) => /trial ends/.test(m)).length);
    await s.until(s.start + 7 * DAY + 2 * HOUR);
    s.check("the trial over: €6.99 is paid", { stripe: "active", price: "vega_plus_month", ends: false, level: 2, paid: [0, 699] }, { ...(await s.stands()), paid: await s.paid() });
    await s.until(s.end(await s.sub()) + 2 * HOUR);
    s.check("a month later: €6.99 again", { level: 2, paid: [0, 699, 699] }, { level: await s.level(), paid: await s.paid() });
    await card(s, "pm_card_chargeCustomerFail");
    const end = s.end(await s.sub());
    await s.until(end + 2 * HOUR);
    s.check("the card is refused: the plan stays open for now, one e-mail", { stripe: "past_due", level: 2, mails: 1 }, { stripe: (await s.sub()).status, level: await s.level(), mails: s.mails.filter((m) => /Payment pending/.test(m)).length });
    let day = 0, status = "past_due";
    for (; status === "past_due" && day < 45; ) {
      day += 3;
      await s.until(end + 2 * HOUR + day * DAY);
      ({ status } = await s.sub());
      if (day === 3) s.note(`three days after the refusal: level ${await s.level()}, ${status}`);
    }
    await s.daily();
    s.check("Stripe gives up: cancelled, Plus closed, one e-mail", { stripe: "canceled", level: 1, mails: 1 }, { stripe: status, level: await s.level(), mails: s.mails.filter((m) => /has ended/.test(m)).length });
    s.note(`Stripe gave up ${day} days after the first refusal (${status})`);
    s.check("a card refused does not lose the person: they can buy again, without a second trial", [200, false], await s.ask("POST", "/account/checkout", { plan: "plus", interval: "month", locale: "en", terms: "eu" }).then(({ status: code, body }) => [code, body.hasTrial]));
    const other = { id: `${s.id}-b`, email: s.email };
    s.check("nor under another account of the same address", false, (await s.ask("POST", "/account/checkout", { plan: "plus", interval: "month", locale: "en", terms: "eu" }, other)).body.hasTrial);
  },
  /** Plus by the year, in French: cancelled in the portal during the trial, taken back, cancelled again. */
  async leave(s) {
    await s.buy("plus", "year");
    s.check("an account that pays cannot be deleted", "SUBSCRIPTION_ACTIVE", (await s.ask("DELETE", "/account")).code);
    s.note(`portal: ${(await s.cancel()).slice(0, 400)}`);
    s.check("cancelled in the portal: Plus stays until the end", { stripe: "trialing", price: "vega_plus_year", ends: true, level: 2 }, await s.stands());
    await s.resume();
    s.check("taken back in the portal: it goes on", { stripe: "trialing", price: "vega_plus_year", ends: false, level: 2 }, await s.stands());
    await s.cancel();
    s.check("an e-mail for each: bought, cancelled, taken back, cancelled", 4, s.mails.length);
    s.note(`e-mails: ${s.mails.join(" | ")}`);
    await s.until(s.start + 7 * DAY + 2 * HOUR);
    s.check("the trial over: closed, nothing was paid", { stripe: "canceled", level: 1, paid: 0 }, { stripe: (await s.sub()).status, level: await s.level(), paid: (await s.paid()).reduce((a, b) => a + b, 0) });
    s.check("the account can be deleted", 200, (await s.ask("DELETE", "/account")).status);
  },
  /** Pro by the month: a refused card first, then down to Plus at the end of the month, then the end. */
  async down(s) {
    const { answers } = await s.buy("pro", "month", ["4000000000000002", "4000000000009995", "4242424242424242"]);
    s.note(`refusals on the payment page: ${JSON.stringify(answers)}`);
    s.check("bought after two refused cards: Pro is open, €19.99 once", { stripe: "active", price: "vega_pro_month", ends: false, level: 3, paid: [1999] }, { ...(await s.stands()), paid: await s.paid() });
    s.note(`portal, Pro to Plus: ${(await s.change("plus", "month")).slice(0, 500)}`);
    s.check("down to Plus: Pro stays until the end of the month, nothing taken or given back", { stripe: "active", price: "vega_pro_month", ends: false, level: 3, paid: [1999] }, { ...(await s.stands()), paid: await s.paid() });
    s.check("« My account » announces the change", { level: 2, amount: 699 }, await s.ask("POST", "/account/billing").then(({ body }) => ({ level: body.subscription?.next?.level, amount: body.subscription?.next?.amount })));
    s.note(`billing: ${JSON.stringify((await s.ask("GET", "/account/billing")).body.subscription)}`);
    s.check("one e-mail says when", 1, s.mails.filter((m) => /Change planned/.test(m)).length);
    await s.until(s.end(await s.sub()) + 2 * HOUR);
    await s.daily();
    s.check("the month over: Plus, €6.99", { stripe: "active", price: "vega_plus_month", ends: false, level: 2, paid: [1999, 699] }, { ...(await s.stands()), paid: await s.paid() });
    await s.cancel();
    s.check("cancelled: open until the end", { stripe: "active", price: "vega_plus_month", ends: true, level: 2 }, await s.stands());
    await s.until(s.end(await s.sub()) + 2 * HOUR);
    s.check("the end: closed, nothing more was paid", { stripe: "canceled", level: 1, paid: [1999, 699] }, { stripe: (await s.sub()).status, level: await s.level(), paid: await s.paid() });
    s.note(`e-mails: ${s.mails.join(" | ")}`);
  },
  /** Plus on trial, up to Pro at once, then a withdrawal three days later. */
  async up(s) {
    await s.buy("plus", "month");
    s.note(`portal, Plus on trial to Pro: ${(await s.change("pro", "month")).slice(0, 500)}`);
    s.check("up to Pro on trial: at once, €19.99", { stripe: "active", price: "vega_pro_month", ends: false, level: 3, paid: [0, 1999] }, { ...(await s.stands()), paid: await s.paid() });
    await s.until(s.now + 3 * DAY);
    const { status, body } = await s.ask("POST", "/account/withdrawal");
    await s.settle();
    s.check("withdrawn on day 3: stopped, Pro closed", { status: 200, outcome: "done", stripe: "canceled", level: 1 }, { status, outcome: body.outcome, stripe: (await s.sub()).status, level: await s.level() });
    s.check("the refund announced is the one made", body.refunded, await s.returned());
    s.note(`refunded €${euros(body.refunded)} of €${euros(body.paid)}`);
    s.check("asked again: nothing more", [body.refunded, true], await s.ask("POST", "/account/withdrawal").then(({ body: again }) => [again.refunded, again.again]));
    s.note(`e-mails: ${s.mails.join(" | ")}`);
  },
  /** Plus by the year once paid, to Pro by the month at once: the unused year pays the next months, or comes back. */
  async cross(s) {
    await s.buy("plus", "year");
    await s.until(s.start + 7 * DAY + 2 * HOUR);
    s.check("the trial over: €69", [0, 6900], await s.paid());
    s.note(`portal, yearly Plus to monthly Pro: ${(await s.change("pro", "month")).slice(0, 600)}`);
    s.check("yearly Plus to monthly Pro: at once", { stripe: "active", price: "vega_pro_month", ends: false, level: 3 }, await s.stands());
    s.note(`invoices paid: ${JSON.stringify(await s.paid())}, customer balance ${(await api("GET", `customers/${s.customer}`)).balance}`);
    await s.until(s.now + 2 * DAY);
    const { status, body } = await s.ask("POST", "/account/withdrawal");
    await s.settle();
    s.check("withdrawn: stopped, closed, and no credit left behind", { status: 200, outcome: "done", stripe: "canceled", level: 1, balance: 0 }, { status, outcome: body.outcome, stripe: (await s.sub()).status, level: await s.level(), balance: (await api("GET", `customers/${s.customer}`)).balance });
    s.check("the refund announced is the one made", body.refunded, await s.returned());
    s.note(`refunded €${euros(body.refunded)} of €${euros(body.paid)}`);
  },
  /** Pro by the year: the month to the year, the year back to the month, the reminder, the renewal. */
  async year(s) {
    await s.buy("pro", "month");
    s.note(`portal, month to year: ${(await s.change("pro", "year")).slice(0, 500)}`);
    s.check("monthly to yearly: at once, the month taken off", { stripe: "active", price: "vega_pro_year", ends: false, level: 3 }, await s.stands());
    s.note(`invoices paid: ${JSON.stringify(await s.paid())}`);
    const end = s.end(await s.sub());
    await s.until(end - 35 * DAY);
    await s.daily();
    await s.daily();
    s.check("35 days before the year ends, one reminder", 1, s.mails.filter((m) => /renews on/.test(m)).length);
    s.note(`portal, year to month: ${(await s.change("pro", "month")).slice(0, 500)}`);
    s.check("yearly to monthly: at the end of the year", { stripe: "active", price: "vega_pro_year", ends: false, level: 3 }, await s.stands());
    await s.until(end + 2 * HOUR);
    s.check("the year over: Pro by the month, €19.99", { stripe: "active", price: "vega_pro_month", ends: false, level: 3, last: 1999 }, { ...(await s.stands()), last: (await s.paid()).at(-1) });
    s.note(`e-mails: ${s.mails.join(" | ")}`);
  },
  /** A bank that asks for a confirmation: at the purchase, then at a renewal, when nobody is there. */
  async bank(s) {
    await s.buy("pro", "month", ["4000002500003155"], {
      async confirm(page) {
        const inner = page.frameLocator("iframe[src*='three-ds'], iframe[name^='__privateStripeFrame']").frameLocator("iframe#challengeFrame, iframe[name='acsFrame'], iframe[src*='3d_secure']");
        const complete = async () => {
          for (const frame of page.frames()) {
            const found = frame.locator("#test-source-authorize-3ds, button:has-text('Complete')").first();
            if (await found.isVisible().catch(() => false)) return found;
          }
          return null;
        };
        void inner;
        for (let tries = 0; tries < 40; tries++, await sleep(1000)) {
          const found = await complete();
          if (found) return found.click();
        }
        throw new Error("the bank's page did not come");
      },
    });
    s.check("bought through the bank's confirmation: Pro is open", { stripe: "active", price: "vega_pro_month", ends: false, level: 3 }, await s.stands());
    await card(s, "pm_card_authenticationRequired");
    await s.until(s.end(await s.sub()) + 2 * HOUR);
    s.check("the bank asks at the renewal: open for now, one e-mail", { stripe: "past_due", level: 3, mails: 1 }, { stripe: (await s.sub()).status, level: await s.level(), mails: s.mails.filter((m) => /Payment pending/.test(m)).length });
    await card(s, "pm_card_visa");
    const [open] = (await api("GET", "invoices", { customer: s.customer, status: "open" })).data;
    await api("POST", `invoices/${open.id}/pay`, { payment_method: (await s.sub()).default_payment_method });
    await s.settle();
    s.check("another card pays it: all is well again", { stripe: "active", level: 3, paid: [1999, 1999] }, { stripe: (await s.sub()).status, level: await s.level(), paid: await s.paid() });
    s.note(`e-mails: ${s.mails.join(" | ")}`);
  },
  /** A payment disputed at the bank: an alert, and a withdrawal that cannot give back what the bank holds. */
  async dispute(s) {
    await s.buy("pro", "month", ["4000000000000259"]);
    s.check("bought: Pro is open", 3, await s.level());
    await s.settle(6);
    s.check("the dispute rings the alert", true, s.logs.some((line) => /billing_review/.test(line) && /dispute/.test(line)));
    const { status, code } = await s.ask("POST", "/account/withdrawal");
    await s.settle();
    s.check("a withdrawal stops the plan, and says the refund is not made", { status: 502, code: "PAYMENTS_FAILED", stripe: "canceled", level: 1 }, { status, code, stripe: (await s.sub()).status, level: await s.level() });
  },
};

const chosen = Object.entries(STORIES).filter(([name]) => !ONLY.length || ONLY.includes(name));
const run = async ([name, story]) => {
  let s;
  try {
    s = await person(name, { lang: "en" });
    await story(s);
  } catch (error) {
    results.push({ story: name, name: "the story ends", ok: false, found: error.message.slice(0, 600) });
    console.log(`NOT OK ${name}: stopped: ${error.message.slice(0, 600)}`);
    await s?.page.screenshot({ path: path.join(OUT, `${name}-stopped.png`), fullPage: true }).catch(() => {});
  }
  if (s) {
    results.push({ story: name, refusals: s.refusals, told: s.told, logs: s.logs.filter((line) => /alert|stripe"|not_sent|exception/.test(line)), mails: s.mails });
    if (s.refusals.length) console.log(`       ${name}: refused by Stripe: ${s.refusals.join(" ; ").slice(0, 600)}`);
    if (process.env.KEEP !== "1") await s.close();
  }
};
// Two at a time: Stripe's test mode takes 25 requests a second.
const queue = [...chosen];
await Promise.all([0, 1].map(async () => {
  while (queue.length) await run(queue.shift());
}));
writeFileSync(path.join(OUT, "results.json"), JSON.stringify(results, null, 1));
await browser.close();
await pool.end();
await db.end();
const bad = results.filter(({ ok }) => ok === false);
console.log(`${results.filter(({ ok }) => ok).length} right, ${bad.length} wrong`);
process.exit(bad.length ? 1 : 0);
