// Payments end to end but for Stripe itself (test/stripe-stand-in.mjs): the real front, store and base. The buyer's
// path, the webhook, the withdrawal, the e-mails. Failure modes: FAILURE_MODES.md, section 14.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createFrontFromEnv } from "../src/front.mjs";
import { CONSENT, LANGUAGES, MAILS } from "../src/billing-texts.mjs";
import { mailsOwed, TERMS, termsLines, UNREAD, writeMail } from "../src/mails.mjs";
import { canWithdraw, createStripeBilling, isSigned, unusedPart } from "../src/stripe.mjs";
import { createStore, createPool } from "../src/store.mjs";
import { localInvoker } from "../src/store-client.mjs";
import { setUpStripe } from "../scripts/stripe-setup.mjs";
import { createStripeStandIn, KEY, SECRET, sign } from "./stripe-stand-in.mjs";
import { AUTH_URL, SITE, DSN, skipDb as skip, freshBase, makeKey, token, jwksServer, event } from "./support.mjs";

const DAY = 86_400, SITE_URL = "https://app.example";
const order = { plan: "plus", interval: "month", locale: "fr", terms: "eu" };
let db, pool, person = 0;
before(async () => {
  if (skip) return;
  db = await freshBase();
  pool = createPool(DSN, { role: "vega_account" });
});
after(async () => {
  await pool?.end();
  await db?.end();
});

/** The terms' page as the site serves it (dashboard/frontend/src/views/LegalPage.jsx). */
const termsPage = (path) => `<!doctype html><nav>Menu</nav><article class="legal"><header><svg><path d="M0"></path></svg><h1 class="legal-title">Conditions &amp; vente<span>*</span></h1><p class="legal-meta"><time>24 d&#233;cembre</time><a class="legal-sibling" href="/x">Ailleurs<svg></svg></a></p></header><section class="legal-facts"><h2>En bref</h2><ul><li>Fait</li></ul></section><nav>Sommaire</nav>${["Objet", "Prix", "Essai", "Fin", "Droit"]
  .map((title, i) => `<section class="legal-section"><h2><span class="legal-num">${i + 1}</span><span class="legal-heading">${title}</span></h2><div class="legal-prose"><p>Texte<!-- --> ${path} &lt;${i}&gt;</p><ul><li>Un <a href="/y">lien</a></li></ul><table><tr><td>Plus</td><td>6,99&nbsp;€</td></tr></table></div></section>`)
  .join("")}</article><script>secret()</script>`;

/** A site with Stripe connected, one signed-in person, and a clock that can be moved. */
async function open({ key = KEY, env = {}, id = `acc-${++person}`, email = `${id}@example.com`, stripe: shared } = {}) {
  const at = { offset: 0 }, clock = () => Date.now() / 1000 + at.offset, whole = () => Math.floor(clock());
  const stripe = shared ?? createStripeStandIn({ clock }), sent = [], logs = [], signer = makeKey("k1");
  await setUpStripe({ secretKey: key, accountApi: "https://account.example/", fetch: stripe.fetch, say() {} });
  stripe.calls.length = 0;
  const mail = { fail: false, noTerms: false }, neon = { ok: true }, base = { isDown: false }, store = localInvoker(createStore({ pool }).handle);
  const fetch = async (url, options) => {
    if (url.startsWith(SITE_URL)) return mail.noTerms ? new Response("no", { status: 404 }) : new Response(termsPage(new URL(url).pathname + (mail.edition ?? "")));
    if (!url.startsWith("https://api.resend.com/")) return stripe.fetch(url, options);
    if (mail.fail) return new Response("{}", { status: 500 });
    sent.push({ ...JSON.parse(options.body), key: options.headers["idempotency-key"] });
    return new Response('{"id":"m"}', { status: 200 });
  };
  const handler = createFrontFromEnv(
    {
      VEGA_NEON_AUTH_URL: AUTH_URL, VEGA_SITE_ORIGINS: SITE, VEGA_PASS_KEYS: `k1:${Buffer.alloc(32, 7).toString("base64url")}`, VEGA_PASS_KEY_CURRENT: "k1",
      VEGA_ACCOUNT_STORE_FUNCTION: "store", VEGA_STRIPE_SECRET_KEY: key, VEGA_STRIPE_WEBHOOK_SECRET: SECRET, VEGA_RESEND_API_KEY: "re_x", VEGA_MAIL_FROM: "Agonetic Sport <hello@app.example>", VEGA_SITE_URL: SITE_URL, ...env,
    },
    { invoke: async (payload) => (base.isDown ? Promise.reject(new Error("the base is down")) : store(payload)), fetchJwks: jwksServer(() => [signer]).fetch, clock: whole, stripeFetch: fetch, neon: { deleteUser: async () => ({ ok: neon.ok, retry: true }) }, log: (line) => logs.push(line) },
  );
  const ask = async (method, path, body) => {
    const headers = { "X-Vega-Session": token(signer, { sub: id, email, iat: whole() - 10, exp: whole() + 890 }), "Content-Type": "application/json" };
    const out = await handler(event(method, path, { headers, ...(body !== undefined && { body: JSON.stringify(body) }) }));
    return { status: out.statusCode, body: JSON.parse(out.body), code: JSON.parse(out.body).error?.code };
  };
  const hook = async ({ body, signature }, options = {}) => (await handler(event("POST", "/account/stripe", { headers: { "Stripe-Signature": signature }, body, ...options }))).statusCode;
  const session = () => [...stripe.kept.sessions.values()].at(-1);
  const level = async () => (await ask("POST", "/account/session")).body.level;
  /** The same at this clock: the base's own is not moved. */
  const levelNow = async () => (await db.query("SELECT account.level_of($1, to_timestamp($2)) AS level", [id, clock()])).rows[0].level;
  const isErased = async () => (await db.query("SELECT 1 FROM account.erasures WHERE account_id = $1", [id])).rowCount === 1;
  /** Buys: the payment page, the payment, Stripe's event. */
  const buy = async (more = {}) => {
    assert.equal((await ask("POST", "/account/checkout", { ...order, ...more })).status, 200);
    const sub = stripe.pay(session().id, { email });
    assert.equal(await hook(stripe.event("customer.subscription.created", sub)), 200);
    return sub;
  };
  /** Stripe's event after a change made at Stripe to the subscription, given whole. */
  const change = async (sub, values) => hook(stripe.event("customer.subscription.updated", Object.assign(stripe.kept.subscriptions.get(sub.id), values)));
  const price = (key) => [...stripe.kept.prices.values()].find((one) => one.lookup_key === key);
  const daily = () => handler({ version: "0", source: "aws.events", "detail-type": "Scheduled Event" });
  /** A subscription as Stripe holds it, to be changed there with no event sent. */
  const held = (sub) => stripe.kept.subscriptions.get(sub.id);
  const refunds = () => [...stripe.kept.refunds.values()].map(({ amount }) => amount);
  return { id, email, at, whole, stripe, sent, mail, neon, base, logs, handler, ask, hook, session, level, levelNow, isErased, buy, change, price, daily, held, refunds };
}
/** Stripe begins the next period of a subscription, and bills it unless the card is refused. */
function renew(s, sub, { isPaid = true } = {}) {
  const [item] = s.held(sub).items.data, start = item.current_period_end, end = start + (item.price.recurring.interval === "year" ? 365 : 30) * DAY;
  s.at.offset += start - s.whole();
  Object.assign(item, { current_period_start: start, current_period_end: end });
  if (isPaid) s.stripe.bill(sub.id, [{ amount: item.price.unit_amount, period: { start, end } }]);
  else s.held(sub).status = "past_due";
}
/** Plays the same story with each request to Stripe in turn failed, then answered to nobody, up to a run without fault. */
async function eachFault(play) {
  for (const isLost of [false, true]) for (let moment = 1, steps = 1; moment <= steps + 1; moment++) {
    const isOne = () => ++steps === moment;
    await play((stripe) => {
      steps = 0;
      if (!isLost) stripe.fail = isOne;
      else stripe.travel = async (method, path, isDone) => {
        if (isDone && isOne()) throw new Error("the answer is lost");
      };
    }, `request ${moment}${isLost ? ", its answer lost" : ""}`);
  }
}

test("K1: the payment page: the right price, the trial, the terms of the region, the box to tick, back to the site", { skip }, async () => {
  const s = await open();
  const out = await s.ask("POST", "/account/checkout", { ...order, locale: "en", terms: "uk" });
  assert.deepEqual([out.status, out.body], [200, { url: s.session().url, hasTrial: true }]);
  const asked = s.session().asked, price = s.stripe.kept.prices.get(asked.line_items[0].price);
  assert.deepEqual([price.lookup_key, price.unit_amount], ["vega_plus_month", 699]);
  assert.equal(asked.subscription_data.trial_period_days, "7");
  assert.equal(asked.payment_method_collection, "always");
  assert.equal(asked.consent_collection.terms_of_service, "required");
  assert.match(asked.custom_text.terms_of_service_acceptance.message, /I accept the \[Terms of Sale\]\(https:\/\/app\.example\/conditions-generales-de-vente\/royaume-uni\)/);
  assert.equal(asked.success_url, `${SITE_URL}/offres?paiement=ok`);
  const customer = s.stripe.kept.customers.get(asked.customer);
  assert.deepEqual([customer.metadata.vega_account, customer.email], [s.id, s.email], "the receipts go to the address of the account");
  await s.ask("POST", "/account/checkout", { ...order, plan: "pro", interval: "year" });
  assert.equal(s.session().asked.subscription_data.trial_period_days, undefined);
  assert.equal(s.stripe.kept.prices.get(s.session().asked.line_items[0].price).unit_amount, 19900);
  assert.equal(s.stripe.kept.customers.size, 1);
});

test("K2: paid, the plan opens by the webhook alone; ended, it closes; the order of the events does not matter", { skip }, async () => {
  const s = await open();
  assert.equal(await s.level(), 1);
  const sub = await s.buy();
  assert.equal(await s.level(), 2);
  const early = s.stripe.event("customer.subscription.created", structuredClone(sub));
  Object.assign(s.stripe.kept.subscriptions.get(sub.id), { status: "canceled" });
  assert.equal(await s.hook(s.stripe.event("customer.subscription.deleted", sub)), 200);
  assert.equal(await s.level(), 1);
  assert.equal(await s.hook(early), 200);
  assert.equal(await s.level(), 1);
});

test("K3: only Stripe opens a plan: forged, old, altered or unsigned events change nothing", { skip }, async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: Date.now() }); // a stopped clock: 301 s ahead is 300 one second later, and then good
  const s = await open();
  await s.ask("POST", "/account/checkout", order);
  const sub = s.stripe.pay(s.session().id), good = s.stripe.event("customer.subscription.created", sub);
  const at = s.whole();
  for (const [body, signature] of [
    [good.body, undefined], [good.body, ""], [good.body, "t=,v1="], [good.body, sign(good.body, at, "whsec_other")],
    [good.body.replace(sub.id, "sub_other"), good.signature], [good.body, sign(good.body, at - 301)], [good.body, sign(good.body, at + 301)],
    [good.body, good.signature.replace("v1=", "v0=")],
  ]) assert.equal(await s.hook({ body, signature }), 400);
  assert.equal(await s.level(), 1);
  assert.equal(isSigned(Buffer.from(good.body), `${good.signature},v1=${"0".repeat(64)}`, SECRET, at), true, "a secret being rotated signs twice");
  assert.equal(await s.hook(good, { base64: true }), 200);
  assert.equal(await s.level(), 2);
});

test("K4: a plan is changed in the portal, never bought twice, even when the base missed the first payment", { skip }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", order);
  const first = s.session();
  await s.ask("POST", "/account/checkout", order);
  assert.equal(first.status, "expired", "two tabs are one payment");
  s.stripe.pay(s.session().id); // its event never arrives
  assert.equal(await s.level(), 1);
  assert.deepEqual([(await s.ask("POST", "/account/checkout", order)).code, await s.level()], ["ALREADY_SUBSCRIBED", 2]);
  assert.match((await s.ask("POST", "/account/portal")).body.url, /^https:\/\/billing\.stripe\.com\//);
  assert.ok(s.stripe.calls.at(-1).params.configuration, "with our own portal, whose rules are known");
});

test("Concurrent offers never redirect to another price, trial or terms", { skip, timeout: 15000 }, async () => {
  for (const other of [{ plan: "pro", interval: "year" }, { interval: "year" }, { terms: "uk" }, {}]) {
    for (const first of [0, 1]) {
      const s = await open(), orders = [order, { ...order, ...other }];
      const both = Promise.withResolvers(), created = Promise.withResolvers(), gates = orders.map(() => Promise.withResolvers());
      let waiting = 0, made = 0;
      s.stripe.travel = async (method, path, after) => {
        if (method !== "POST" || path !== "checkout/sessions") return;
        if (!after) {
          const index = waiting++;
          if (waiting === 2) both.resolve();
          await gates[index].promise;
        } else {
          if (++made === 1) gates[1 - first].resolve();
          if (made === 2) created.resolve();
          await created.promise;
        }
      };
      const requests = orders.map((o) => s.ask("POST", "/account/checkout", o));
      await both.promise;
      gates[first].resolve();
      const responses = await Promise.all(requests);
      const pages = [...s.stripe.kept.sessions.values()].filter((p) => p.status === "open");
      assert.equal(pages.length, 1);
      const [winner] = pages;
      assert.equal(responses.filter((r) => r.status === 200).length, Object.keys(other).length ? 1 : 2);
      for (const [i, response] of responses.entries()) {
        if (response.status !== 200) {
          assert.deepEqual([response.status, response.code, response.body.url], [409, "CHECKOUT_SUPERSEDED", undefined]);
          continue;
        }
        const { plan, interval, terms } = orders[i];
        assert.equal(response.body.url, winner.url);
        assert.equal(winner.asked.line_items[0].price, s.price(`vega_${plan}_${interval}`).id);
        assert.equal(winner.asked.subscription_data.metadata.vega_terms, terms);
        assert.equal(response.body.hasTrial, !!winner.asked.subscription_data.trial_period_days);
      }
    }
  }
});

test("K17: two orders sent at the same instant are one payment page", { skip }, async () => {
  const s = await open();
  const pages = await Promise.all([1, 2, 3].map(() => s.ask("POST", "/account/checkout", order)));
  const left = [...s.stripe.kept.sessions.values()].filter(({ status }) => status === "open");
  assert.deepEqual([s.stripe.kept.sessions.size, left.length], [3, 1]);
  assert.ok(pages.some(({ body }) => body.url === left[0].url));
});

test("K4: a page paid while another is asked for, whatever the moment, is one subscription", { skip }, async () => {
  for (let moment = 1, steps = 1; moment <= steps; moment++) {
    const s = await open();
    await s.ask("POST", "/account/checkout", order);
    const first = s.session();
    steps = 0;
    s.stripe.travel = () => void (++steps === moment && first.status === "open" && s.stripe.pay(first.id));
    await s.ask("POST", "/account/checkout", order);
    s.stripe.travel = null;
    for (const page of s.stripe.kept.sessions.values()) if (page.status === "open") s.stripe.pay(page.id);
    assert.equal(s.stripe.kept.subscriptions.size, 1, `step ${moment}`);
  }
});

test("K4: a second checkout pauses before page creation while the first is paid", { skip, timeout: 15000 }, async () => {
  for (const plan of ["plus", "pro"]) {
    const s = await open(), blocked = Promise.withResolvers(), resume = Promise.withResolvers();
    const checkout = () => s.ask("POST", "/account/checkout", { ...order, plan });
    s.stripe.travel = async (method, path, done) => {
      if (method === "POST" && path === "checkout/sessions" && !done) {
        s.stripe.travel = null;
        blocked.resolve();
        await resume.promise;
      }
    };
    const delayed = checkout();
    await blocked.promise;
    try {
      assert.equal((await checkout()).status, 200);
      const sub = s.stripe.pay(s.session().id);
      assert.equal(await s.hook(s.stripe.event("customer.subscription.created", sub)), 200);
    } finally {
      resume.resolve();
    }
    const result = await delayed;
    assert.deepEqual([result.code, result.body.url, s.session().status], ["ALREADY_SUBSCRIBED", undefined, "expired"]);
    assert.equal(s.stripe.kept.subscriptions.size, 1);
  }
});

test("K5: an eleventh earlier customer can have used the trial", { skip }, async () => {
  const s = await open();
  for (let i = 0; i < 10; i++) {
    const id = `cus_prior${i}`;
    s.stripe.kept.customers.set(id, { id, email: s.email, metadata: { vega_account: `prior${i}` } });
  }
  await s.buy();
  const next = await open({ email: s.email, stripe: s.stripe });
  assert.equal((await next.ask("POST", "/account/checkout", order)).body.hasTrial, false);
});

test("K6: provisioning replaces a price with the wrong billing cadence before checkout", { skip }, async () => {
  const s = await open(), old = s.price("vega_plus_month");
  old.recurring.interval_count = 2;
  await setUpStripe({ secretKey: KEY, accountApi: "https://account.example/", fetch: s.stripe.fetch, say() {} });
  assert.notEqual(s.price("vega_plus_month").id, old.id);
  assert.equal((await s.ask("POST", "/account/checkout", order)).status, 200);
  assert.equal(old.recurring.interval_count, 2);
});

test("K15: five newer cancellations do not hide an older active subscription during sync", { skip }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", { ...order, plan: "pro" });
  const sub = s.stripe.pay(s.session().id);
  sub.start_date -= 60;
  for (let i = 0; i < 5; i++) {
    const id = `sub_ended${i}`;
    s.stripe.kept.subscriptions.set(id, { ...sub, id, status: "canceled", start_date: sub.start_date + i + 1, ended_at: s.whole() });
  }
  assert.equal(await s.level(), 1);
  assert.equal((await s.ask("POST", "/account/billing")).body.level, 3);
});

test("K5: one trial per person, whatever the plan, and under another account of the same address", { skip }, async () => {
  const s = await open();
  const sub = await s.buy();
  Object.assign(s.stripe.kept.subscriptions.get(sub.id), { status: "canceled" });
  await s.hook(s.stripe.event("customer.subscription.deleted", sub));
  assert.equal((await s.ask("POST", "/account/checkout", order)).body.hasTrial, false);
  assert.equal(s.session().asked.subscription_data.trial_period_days, undefined);
  const again = await open({ email: s.email.toUpperCase(), stripe: s.stripe }), other = await open({ stripe: s.stripe });
  assert.equal((await again.ask("POST", "/account/checkout", order)).body.hasTrial, false);
  assert.equal((await other.ask("POST", "/account/checkout", order)).body.hasTrial, true);
});

test("K5: a look that fails, at the address or at the other pages once ours is made, does not cost the purchase", { skip }, async () => {
  const s = await open();
  s.stripe.fail = (method, path) => method === "GET" && (path === "customers" || (path === "checkout/sessions" && s.session()));
  const { status, body } = await s.ask("POST", "/account/checkout", order);
  assert.deepEqual([status, body.hasTrial], [200, true]);
});

test("K6: Stripe charging another amount than the site's sells nothing", { skip }, async () => {
  const s = await open();
  for (const price of s.stripe.kept.prices.values()) if (price.lookup_key === "vega_plus_month") price.unit_amount = 799;
  assert.deepEqual([(await s.ask("POST", "/account/checkout", order)).code, s.stripe.kept.sessions.size], ["PAYMENTS_FAILED", 0]);
  assert.match(s.logs.join("\n"), /price_mismatch/);
});

test("K7: up in the portal opens Pro at once; cancelled, the plan stays until its last paid day", { skip }, async () => {
  const s = await open();
  const sub = await s.buy(), held = s.stripe.kept.subscriptions.get(sub.id);
  held.items.data[0].price = [...s.stripe.kept.prices.values()].find((price) => price.lookup_key === "vega_pro_month");
  await s.hook(s.stripe.event("customer.subscription.updated", held));
  assert.equal(await s.level(), 3);
  Object.assign(held, { cancel_at: held.items.data[0].current_period_end, canceled_at: s.whole() });
  await s.hook(s.stripe.event("customer.subscription.updated", held));
  const { body } = await s.ask("GET", "/account/billing");
  assert.deepEqual([body.level, body.subscription.cancelAtPeriodEnd], [3, true]);
});

test("K8: Stripe or the base down: the event is asked again, the buyer told to try again, and nothing secret is said", { skip }, async () => {
  const s = await open();
  s.stripe.fail = () => true;
  const out = await s.ask("POST", "/account/checkout", order);
  assert.deepEqual([out.status, out.code], [502, "PAYMENTS_FAILED"]);
  assert.equal(await s.hook(s.stripe.event("customer.subscription.updated", { id: "sub_1" })), 500);
  assert.doesNotMatch(JSON.stringify(out.body) + s.logs.join("\n"), /teststandin|failed for/);
  const down = await open({ id: s.id });
  const broken = createFrontFromEnv({}, {});
  assert.equal((await broken(event("POST", "/account/stripe", { body: "{}" }))).statusCode, 503);
  assert.equal(await down.hook(down.stripe.event("customer.subscription.updated", { id: "sub_gone" })), 200, "one Stripe no longer knows is not asked for ever");
});

test("K9: what else the Stripe account sells is not ours; a plan nobody knows is an error, not a free pass", { skip }, async () => {
  const s = await open();
  const sub = await s.buy(), held = s.stripe.kept.subscriptions.get(sub.id);
  held.items.data[0].price = { ...held.items.data[0].price, metadata: {} };
  assert.equal(await s.hook(s.stripe.event("customer.subscription.updated", held)), 500);
  s.stripe.kept.customers.get(sub.customer).metadata = {};
  assert.equal(await s.hook(s.stripe.event("customer.subscription.updated", held)), 200);
  assert.equal(await s.hook(s.stripe.event("invoice.paid", { id: "in_1" })), 200);
});

test("A paid invoice alone opens the plan, even if it arrives first or twice, and cannot reopen an ended plan", { skip }, async () => {
  const s = await open();
  assert.equal((await s.ask("POST", "/account/checkout", { ...order, plan: "pro" })).status, 200);
  const sub = s.stripe.pay(s.session().id, { email: s.email });
  const paid = s.stripe.event("invoice.paid", { id: "in_1", parent: { type: "subscription_details", subscription_details: { subscription: sub.id } } });
  s.base.isDown = true;
  assert.equal(await s.hook(paid), 503, "ask Stripe to retry while the account store is unavailable");
  s.base.isDown = false;
  assert.equal(await s.hook(paid), 200);
  assert.deepEqual([await s.level(), s.sent.length], [3, 1]);
  assert.equal(await s.hook(paid), 200);
  assert.equal(await s.hook(s.stripe.event("customer.subscription.created", sub)), 200);
  assert.equal(s.sent.length, 1);
  s.held(sub).status = "canceled";
  assert.equal(await s.hook(paid), 200);
  assert.equal(await s.level(), 1, "read the current subscription, not the old event");
});

test("Both kinds of outstanding invoice refresh the account and give one useful reminder, including legacy invoices", { skip }, async () => {
  for (const type of ["invoice.payment_action_required", "invoice.payment_failed"]) {
    const s = await open(), sub = await s.buy({ plan: "pro" });
    const invoice = type === "invoice.payment_failed" ? { subscription: sub.id } :
      { parent: { type: "subscription_details", subscription_details: { subscription: { id: sub.id } } } };
    const status = async () => (await s.ask("GET", "/account/billing")).body.subscription.status;
    s.sent.length = 0;
    s.held(sub).status = "past_due";
    const event = s.stripe.event(type, invoice);
    assert.equal(await s.hook(event), 200);
    assert.equal(await status(), "past_due", type);
    await s.hook(event);
    await s.change(sub, {});
    assert.equal(s.sent.length, 1);
    assert.match(s.sent[0].text, /banque.*Stripe/);
    assert.match(s.sent[0].text, /moyen de paiement/);
    s.held(sub).status = "active";
    await s.hook(s.stripe.event("invoice.paid", invoice));
    await s.hook(event);
    assert.equal(await status(), "active");
    assert.equal(s.sent.length, 1);
  }
});

test("One-off invoices, unlinked invoices and other invoice events leave account access alone", { skip }, async () => {
  const s = await open();
  for (const [type, data] of [["invoice.paid", { parent: null }], ["invoice.payment_failed", { parent: { type: "quote_details" } }],
    ["invoice.created", { subscription: "sub_other" }], ["invoice.paid", { subscription: { id: "in_1" } }]]) {
    assert.equal(await s.hook(s.stripe.event(type, data)), 200);
  }
  assert.deepEqual([s.stripe.calls.length, s.sent.length, await s.level()], [0, 0, 1]);
});

test("K10: from the test mode to the live one: the customer is made again, what the test bought is gone, and it lasted a day", { skip }, async () => {
  const trial = await open({ key: "sk_test_teststandin" });
  await trial.buy({ interval: "year", plan: "pro" });
  assert.equal(await trial.level(), 3);
  const { body } = await trial.ask("GET", "/account/billing");
  assert.ok(Date.parse(body.subscription.currentPeriodEnd) / 1000 <= trial.whole() + DAY + 1);
  const live = await open({ id: trial.id });
  // The live mode knows neither the customer nor the subscription, which is still running in the base: it ends within the day.
  assert.equal((await live.ask("POST", "/account/checkout", order)).code, "ALREADY_SUBSCRIBED");
  await db.query("UPDATE account.subscriptions SET current_period_end = now() - interval '1 second', access_until = NULL WHERE account_id = $1", [trial.id]);
  await live.buy();
  assert.equal(await live.level(), 2);
  assert.equal((await db.query("SELECT count(*)::int AS n FROM account.subscriptions WHERE account_id = $1", [trial.id])).rows[0].n, 1);
});

test("K10: what a test card buys lasts a day from the purchase, however often it is read again", { skip }, async () => {
  const s = await open({ key: "sk_test_teststandin" });
  await s.buy({ interval: "year", plan: "pro" });
  const levels = [await s.levelNow()];
  for (const day of [1, 2, 30]) {
    s.at.offset = day * DAY + 60;
    await s.daily();
    await s.ask("POST", "/account/billing");
    levels.push(await s.levelNow());
  }
  assert.deepEqual(levels, [3, 1, 1, 1]);
});

test("K11: an account is deleted once nothing is paid any more, whatever the base knows", { skip }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", order);
  const sub = s.stripe.pay(s.session().id); // its event never arrives: the base knows of no subscription
  assert.deepEqual([(await s.ask("DELETE", "/account")).code, await s.level()], ["SUBSCRIPTION_ACTIVE", 2]);
  await s.change(sub, { cancel_at_period_end: true, canceled_at: s.whole() });
  s.stripe.fail = () => true;
  assert.equal((await s.ask("DELETE", "/account")).code, "PAYMENTS_FAILED", "Stripe silent: nothing is erased on a guess");
  s.stripe.fail = null;
  s.neon.ok = false;
  assert.equal((await s.ask("DELETE", "/account")).code, "IDENTITY_DELETE_FAILED");
  s.neon.ok = true;
  assert.deepEqual((await s.ask("DELETE", "/account")).body, { erased: true, identityDeleted: true }, "the second try goes on from the first");
  assert.equal(await s.change(sub, {}), 200);
  assert.doesNotMatch(s.logs.join("\n"), /still paid/);
});

test("K11: an account deleted with a payment page open: the page is closed; what is paid all the same is given back", { skip }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", { ...order, plan: "pro" });
  const page = s.session();
  assert.equal((await s.ask("DELETE", "/account")).status, 200);
  assert.equal(page.status, "expired");
  page.status = "open";
  const sub = s.stripe.pay(page.id);
  assert.equal(await s.hook(s.stripe.event("customer.subscription.created", sub)), 200);
  assert.equal(s.stripe.kept.subscriptions.get(sub.id).status, "canceled");
  assert.deepEqual([...s.stripe.kept.refunds.values()].map(({ amount }) => amount), [1999]);
  assert.match(s.logs.join("\n"), /a deleted account still paid: stopped/);
  assert.equal(s.sent.length, 0);
});

test("K11: a page paid while the account is deleted, whatever the moment: nothing is erased, or nothing was sold", { skip }, async () => {
  for (let moment = 1, steps = 1; moment <= steps; moment++) {
    const s = await open();
    await s.ask("POST", "/account/checkout", { ...order, plan: "pro" });
    const page = s.session();
    steps = 0;
    s.stripe.travel = () => void (++steps === moment && page.status === "open" && s.stripe.pay(page.id));
    const { status } = await s.ask("DELETE", "/account"), isSold = page.status === "complete";
    assert.deepEqual([status === 200, await s.isErased()], [!isSold, !isSold], `step ${moment}`);
  }
});

test("K11: cancelled or over at Stripe, and the event is late: the account is deleted at once", { skip }, async () => {
  for (const values of [{ status: "canceled" }, { cancel_at_period_end: true }]) {
    const s = await open(), sub = await s.buy({ plan: "pro" });
    Object.assign(s.held(sub), values);
    assert.equal((await s.ask("DELETE", "/account")).status, 200);
  }
  // What the base cannot write (a plan nobody knows), or a customer made in the other mode, does not hold the account.
  const other = await open(), sold = await other.buy({ plan: "pro" }), test = await open({ key: "sk_test_teststandin" });
  await other.change(sold, { status: "canceled" });
  other.held(sold).items.data[0].price = { ...sold.items.data[0].price, metadata: {} };
  assert.equal((await other.ask("DELETE", "/account")).status, 200);
  await test.ask("POST", "/account/checkout", order);
  assert.equal((await (await open({ id: test.id })).ask("DELETE", "/account")).status, 200);
});

test("K11: a subscription that waits for a payment is stopped by the deletion, cancelled or not, a change planned or not", { skip }, async () => {
  for (const [values, planned] of [[{}], [{}, "vega_plus_month"], [{ cancel_at_period_end: true }], [{ status: "unpaid" }, "vega_plus_month"], [{ status: "paused" }]]) {
    const s = await open(), sub = await s.buy({ plan: "pro" });
    if (planned) s.stripe.plan(sub.id, planned);
    renew(s, sub, { isPaid: false });
    await s.change(sub, values);
    assert.deepEqual([(await s.ask("DELETE", "/account")).status, s.held(sub).status, s.refunds()], [200, "canceled", []], JSON.stringify([values, planned]));
  }
});

test("K11: whichever request of a deletion fails, or loses its answer, nothing is erased before all is stopped, and the next try ends it", { skip }, async () => {
  await eachFault(async (begin, name) => {
    const s = await open(), sub = await s.buy({ plan: "pro" }), page = s.session();
    s.stripe.plan(sub.id, "vega_plus_month");
    await s.change(sub, { status: "past_due" });
    page.status = "open";
    const isOver = () => s.held(sub).status === "canceled" && page.status === "expired";
    begin(s.stripe);
    const { status, code } = await s.ask("DELETE", "/account");
    s.stripe.fail = s.stripe.travel = null;
    assert.deepEqual([status, code, await s.isErased()], status === 200 ? [200, undefined, isOver()] : [502, "PAYMENTS_FAILED", false], name);
    assert.deepEqual([(await s.ask("DELETE", "/account")).status, isOver()], [200, true], `${name}, then again`);
  });
});

test("K11: a subscription that goes on after the deletion is stopped; a period just begun is given back, an older one is not", { skip }, async () => {
  for (const [isRenewed, expected] of [[true, [19900]], [false, []]]) {
    const s = await open(), sub = await s.buy({ plan: "pro", interval: "year" });
    s.at.offset = 100 * DAY;
    await s.change(sub, { cancel_at_period_end: true, canceled_at: s.whole() });
    assert.equal((await s.ask("DELETE", "/account")).status, 200);
    if (isRenewed) renew(s, sub);
    assert.equal(await s.change(sub, { cancel_at_period_end: false, canceled_at: null }), 200);
    assert.deepEqual([s.held(sub).status, s.refunds()], ["canceled", expected]);
  }
});

test("K12: half a configuration closes the payments alone", async () => {
  const logs = [];
  const handler = createFrontFromEnv(
    { VEGA_NEON_AUTH_URL: AUTH_URL, VEGA_SITE_ORIGINS: SITE, VEGA_PASS_KEYS: `k1:${Buffer.alloc(32, 7).toString("base64url")}`, VEGA_PASS_KEY_CURRENT: "k1", VEGA_ACCOUNT_STORE_FUNCTION: "store", VEGA_STRIPE_SECRET_KEY: KEY },
    { invoke: async () => "{}", log: (line) => logs.push(line) },
  );
  const out = await handler(event("POST", "/account/stripe", { body: "{}" }));
  assert.deepEqual([out.statusCode, JSON.parse(out.body).error.code], [503, "PAYMENTS_UNAVAILABLE"]);
  assert.match(logs.join("\n"), /missing VEGA_STRIPE_WEBHOOK_SECRET, VEGA_RESEND_API_KEY, VEGA_MAIL_FROM/);
  assert.equal((await handler(event("POST", "/account/session"))).statusCode, 401);
});

test("K14: a renewal whose news is late keeps the plan open two days; a plan that ends does not", { skip }, async () => {
  const s = await open();
  const sub = await s.buy({ plan: "pro" }), { rows } = await db.query("SELECT access_until - current_period_end = interval '2 days' AS is_late_allowed FROM account.subscriptions WHERE account_id = $1", [s.id]);
  assert.equal(rows[0].is_late_allowed, true);
  const move = (days) => db.query("UPDATE account.subscriptions SET current_period_end = current_period_end - $2 * interval '1 day', access_until = access_until - $2 * interval '1 day' WHERE account_id = $1", [s.id, days]);
  await move(31);
  assert.equal(await s.level(), 3);
  assert.equal((await s.ask("GET", "/account/billing")).body.hasActiveSubscription, true);
  await move(2);
  assert.equal(await s.level(), 1);
  // Asked again, Stripe says it was renewed.
  assert.equal((await s.ask("POST", "/account/billing")).body.level, 3);
  await s.change(sub, { cancel_at_period_end: true, canceled_at: s.whole() });
  await move(31);
  assert.equal(await s.level(), 1);
});

test("K15: the snapshot says what is paid, how often, and the change to come; read again at Stripe, and as it was if Stripe is silent", { skip }, async () => {
  const s = await open();
  const sub = await s.buy({ plan: "pro", interval: "year" });
  const said = async (method = "GET") => {
    const { level, subscription: { amount, interval, next } } = (await s.ask(method, "/account/billing")).body;
    return { level, amount, interval, next };
  };
  assert.deepEqual(await said(), { level: 3, amount: 19900, interval: "year", next: null });
  s.stripe.plan(sub.id, "vega_plus_month");
  const planned = { level: 3, amount: 19900, interval: "year", next: { level: 2, amount: 699, interval: "month" } };
  assert.deepEqual([(await said()).next, await said("POST")], [null, planned]);
  assert.deepEqual((await s.ask("GET", "/account/export")).body.stripe.subscriptions[0].next, planned.next);
  // The subscription answers and its schedule does not: what is read is written, the change to come stays the last one known.
  s.stripe.fail = (_, path) => path.startsWith("subscription_schedules");
  assert.equal(await s.change(sub, { status: "past_due" }), 200);
  assert.deepEqual(await said("POST"), planned);
  assert.equal((await s.ask("GET", "/account/export")).body.stripe.subscriptions[0].status, "past_due");
  s.stripe.fail = () => true;
  assert.deepEqual(await said("POST"), planned);
  s.stripe.fail = null;
  await s.change(sub, { schedule: null });
  assert.equal((await said()).next, null, "given up: Stripe says there is none");
});

test("K16: the portal opens on the change asked for, or on its first page when Stripe does not take it", { skip }, async () => {
  const s = await open();
  const sub = await s.buy(), portal = async (body) => {
    const { body: { url } } = await s.ask("POST", "/account/portal", body);
    return [url.endsWith("/confirm"), s.stripe.calls.at(-1).params];
  };
  const [isDirect, asked] = await portal({ plan: "pro", interval: "year" });
  assert.equal(isDirect, true);
  assert.deepEqual(asked.flow_data.subscription_update_confirm, { subscription: sub.id, items: [{ id: sub.items.data[0].id, price: s.price("vega_pro_year").id, quantity: "1" }] });
  assert.deepEqual([asked.return_url, asked.flow_data.after_completion.redirect.return_url], Array(2).fill(`${SITE_URL}/compte#abonnement`));
  assert.deepEqual([(await portal())[0], (await portal({ plan: "plus", interval: "month" }))[0]], [false, false], "nothing asked, or the plan already held");
  s.stripe.plan(sub.id, "vega_pro_month");
  assert.equal((await portal({ plan: "pro", interval: "year" }))[0], false);
  assert.equal((await s.ask("POST", "/account/portal", { plan: "founder", interval: "year" })).code, "INVALID_REQUEST");
});

test("K18: stopped before its term and the event lost: the daily run closes the plan, and sends the mail that failed", { skip }, async () => {
  const s = await open(), sub = await s.buy({ plan: "pro", interval: "year" });
  s.sent.length = 0;
  s.at.offset = 3 * DAY;
  Object.assign(s.held(sub), { status: "canceled", canceled_at: s.whole(), ended_at: s.whole(), cancellation_details: { reason: "payment_failed" } });
  assert.equal(await s.levelNow(), 3);
  assert.deepEqual([await s.daily(), await s.levelNow(), s.sent.map(({ subject }) => subject)], [{ read: 1, sent: 1 }, 1, ["Fin de votre abonnement Agonetic Sport Pro"]]);
  assert.equal((await s.daily()).sent, 0);
  s.at.offset = 366 * DAY;
  assert.equal((await s.daily()).read, 0, "its period over, it is not read any more");
});

test("K19: the customer is deleted in Stripe's Dashboard: the plan closes, told by the event or by the daily run; the person buys again, or leaves", { skip }, async () => {
  for (const isTold of [true, false]) {
    const s = await open(), sub = await s.buy({ plan: "pro", interval: "year" });
    s.stripe.deleteCustomer(sub.customer);
    if (isTold) await s.hook(s.stripe.event("customer.subscription.deleted", s.held(sub)));
    else await s.daily();
    assert.equal(await s.level(), 1);
    assert.equal((await s.ask("POST", "/account/checkout", order)).status, 200);
    assert.equal((await s.ask("DELETE", "/account")).status, 200);
  }
});

test("R1: a withdrawal during the trial stops the plan at once and costs nothing", { skip }, async () => {
  const s = await open();
  const { email } = s;
  assert.deepEqual((await s.ask("POST", "/account/withdrawal")).body, { outcome: "none", email });
  await s.buy();
  const done = { outcome: "done", refunded: 0, paid: 0, currency: "eur", email };
  assert.deepEqual((await s.ask("POST", "/account/withdrawal")).body, done);
  assert.equal(await s.level(), 1);
  assert.deepEqual((await s.ask("POST", "/account/withdrawal")).body, { ...done, again: true }, "a second click reads the same");
});

test("R2: a paid plan is refunded for the days not used, once, even when the first try stopped halfway", { skip }, async () => {
  const s = await open();
  const sub = await s.buy({ plan: "pro" });
  s.at.offset = 10 * DAY;
  s.stripe.fail = (method) => method === "DELETE";
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  s.stripe.fail = null;
  s.at.offset = 11 * DAY;
  const { body } = await s.ask("POST", "/account/withdrawal");
  assert.deepEqual(body, { outcome: "done", refunded: 1333, paid: 1999, currency: "eur", email: s.email }); // 20 of 30 days of 19.99 EUR
  assert.deepEqual([...s.stripe.kept.refunds.values()].map(({ amount }) => amount), [1333]);
  assert.equal(s.stripe.kept.subscriptions.get(sub.id).status, "canceled");
  assert.match(s.stripe.kept.subscriptions.get(sub.id).cancellation_details.comment, /^withdrawal 20\d\d-/);
});

test("R3: after the 14 days nothing is refunded and the plan goes on; three days of margin for weekends", { skip }, async () => {
  const s = await open();
  await s.buy({ plan: "pro" });
  s.at.offset = 18 * DAY;
  assert.deepEqual((await s.ask("POST", "/account/withdrawal")).body, { outcome: "late", email: s.email });
  assert.deepEqual([await s.level(), s.stripe.kept.refunds.size], [3, 0]);
  s.at.offset = 16 * DAY;
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.outcome, "done");
});

async function twoPaid() {
  const s = await open(), first = await s.buy({ plan: "pro" }), page = s.session();
  page.status = "open";
  s.held(first).start_date -= 1;
  s.stripe.pay(page.id);
  return s;
}

test("A two-contract withdrawal replays both amounts after restart and concurrent retries", { skip }, async () => {
  const s = await twoPaid();
  const first = await s.ask("POST", "/account/withdrawal");
  assert.deepEqual([first.body.outcome, first.body.paid, first.body.refunded], ["done", 3998, 3998]);
  const next = await open({ id: s.id, stripe: s.stripe });
  const results = await Promise.all([next, s].map((app) => app.ask("POST", "/account/withdrawal")));
  for (const { body } of results) assert.deepEqual(body, { ...first.body, again: true });
  assert.deepEqual(s.refunds(), [1999, 1999]);
});

test("Either refused refund prevents a success receipt on a retry", { skip }, async () => {
  for (const index of [0, 1]) {
    const s = await twoPaid();
    const refused = [...s.stripe.kept.invoices.values()][index].payments.data[0].payment.payment_intent;
    s.stripe.refuse = (method, path, p) => method === "POST" && path === "refunds" && p.payment_intent === refused && 400;
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    assert.deepEqual([...s.stripe.kept.subscriptions.values()].map((sub) => sub.status), ["canceled", "canceled"]);
    const next = await open({ id: s.id, stripe: s.stripe });
    assert.notEqual((await next.ask("POST", "/account/withdrawal")).body.outcome, "done");
    assert.deepEqual(s.refunds(), [1999]);
  }
});

test("A refused refund stays with support when stopping the subscription also fails", { skip }, async () => {
  for (const index of [0, 1]) {
    const s = await twoPaid();
    const invoices = [...s.stripe.kept.invoices.values()];
    const bad = invoices[index], other = invoices[1 - index];
    const refused = bad.payments.data[0].payment.payment_intent;
    s.stripe.refuse = (method, path, p) => method === "POST" && path === "refunds" && p.payment_intent === refused && 400;
    s.stripe.fail = (method, path) => method === "DELETE" && path === "subscriptions/" + bad.subscription;
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    assert.equal(s.stripe.kept.subscriptions.get(bad.subscription).status, "active");
    const refusedCalls = () => s.stripe.calls.filter((c) => c.path === "refunds" && c.method === "POST" && c.params.payment_intent === refused).length;
    assert.equal(refusedCalls(), 1);
    s.stripe.refuse = s.stripe.fail = null;
    const next = await open({ id: s.id, stripe: s.stripe }); // clears the request log
    for (let i = 0; i < 2; i++) {
      const retry = await next.ask("POST", "/account/withdrawal");
      assert.deepEqual([retry.body.outcome, retry.body.unresolved], ["none", true]);
      assert.deepEqual([...s.stripe.kept.subscriptions.values()].map((sub) => sub.status), ["canceled", "canceled"]);
      assert.deepEqual([...s.stripe.kept.refunds.values()].map((r) => r.payment_intent), [other.payments.data[0].payment.payment_intent]);
      assert.equal(refusedCalls(), 0);
    }
  }
});

test("An interrupted second refund keeps the date and total of the first statement", { skip }, async () => {
  for (const lost of [false, true]) {
    const s = await twoPaid();
    let attempts = 0;
    s.stripe.travel = async (method, path, after) => {
      if (method === "POST" && path === "refunds" && after === lost && ++attempts === 2) throw new Error("offline");
    };
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    s.stripe.travel = null;
    const next = await open({ id: s.id, stripe: s.stripe });
    next.at.offset = 19 * DAY;
    const { body } = await next.ask("POST", "/account/withdrawal");
    assert.deepEqual([body.outcome, body.paid, body.refunded], ["done", 3998, 3998]);
    assert.deepEqual(s.refunds(), [1999, 1999]);
  }
});

test("A paid obligation after one hundred zero invoices is included exactly once", { skip }, async () => {
  const s = await open(), sub = await s.buy({ plan: "pro" });
  for (let i = 0; i < 100; ++i) s.stripe.bill(sub.id, [{ amount: 0, period: { start: s.whole(), end: s.whole() + DAY } }]);
  for (let i = 0; i < 2; ++i) {
    const { body } = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([body.paid, body.refunded], [1999, 1999]);
  }
  assert.equal(s.stripe.calls.filter((c) => c.path === "invoices" && c.params.starting_after).length, 2);
  assert.deepEqual(s.refunds(), [1999]);
});

test("A zero trial invoice cannot replace a paid renewal when a statement is replayed", { skip }, async () => {
  const s = await open(), sub = await s.buy();
  renew(s, sub);
  s.held(sub).status = "active";
  const invoice = [...s.stripe.kept.invoices.values()].find((one) => one.amount_paid > 0);
  const first = await s.ask("POST", "/account/withdrawal");
  assert.deepEqual([first.body.outcome, first.body.paid, first.body.refunded], ["done", 699, 699]);
  const next = await open({ id: s.id, stripe: s.stripe });
  s.stripe.kept.invoices.delete(invoice.id);
  assert.equal((await next.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  s.stripe.kept.invoices.set(invoice.id, invoice);
  assert.deepEqual((await next.ask("POST", "/account/withdrawal")).body, { ...first.body, again: true });
  assert.deepEqual(s.refunds(), [699]);
});

test("An incomplete amount or service period cannot certify a settled withdrawal", { skip }, async () => {
  for (const bad of ["amount", "start", "end"]) {
    const s = await open(), sub = await s.buy({ plan: "pro" });
    const line = [...s.stripe.kept.invoices.values()][0].lines.data[0];
    const fields = bad === "amount" ? line : line.period, saved = fields[bad];
    delete fields[bad];
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED", bad);
    assert.deepEqual([s.held(sub).status, s.refunds()], ["active", []]);
    fields[bad] = saved;
    assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 1999);
  }
});

test("Simultaneous first statements agree across both contracts and debit each payment once", { skip }, async () => {
  const s = await twoPaid();
  const next = await open({ id: s.id, stripe: s.stripe });
  const calls = await Promise.all([s, next].map((app) => app.ask("POST", "/account/withdrawal")));
  for (const { body } of calls) assert.deepEqual([body.outcome, body.paid, body.refunded], ["done", 3998, 3998]);
  assert.deepEqual(s.refunds(), [1999, 1999]);
});

test("A disappeared paid invoice on either contract cannot turn a full receipt into half a receipt", { skip }, async () => {
  for (const index of [0, 1]) {
    const s = await twoPaid();
    assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 3998);
    const invoice = [...s.stripe.kept.invoices.values()][index];
    s.stripe.kept.invoices.delete(invoice.id);
    const next = await open({ id: s.id, stripe: s.stripe });
    const retry = await next.ask("POST", "/account/withdrawal");
    assert.equal(retry.code, "PAYMENTS_FAILED");
    s.stripe.kept.invoices.set(invoice.id, invoice);
    assert.equal((await next.ask("POST", "/account/withdrawal")).body.refunded, 3998);
    assert.deepEqual(s.refunds(), [1999, 1999]);
  }
});

test("An empty list of lines is not proof of a zero refund", { skip }, async () => {
  const s = await open(), sub = await s.buy({ plan: "pro" });
  const invoice = [...s.stripe.kept.invoices.values()][0], lines = invoice.lines;
  invoice.lines = { data: [], has_more: false };
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.equal(s.held(sub).status, "active");
  invoice.lines = lines;
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 1999);
});

test("A pending refund cannot be announced as complete, even after cancellation", { skip }, async () => {
  const s = await twoPaid();
  s.stripe.refundStatus = "pending";
  for (let i = 0; i < 2; i++) assert.notEqual((await s.ask("POST", "/account/withdrawal")).body.outcome, "done");
  for (const refund of s.stripe.kept.refunds.values()) refund.status = "succeeded";
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 3998);
  assert.deepEqual(s.refunds(), [1999, 1999]);
});

test("A later contract outside its window never inherits a different statement's refund", { skip }, async () => {
  const s = await open();
  await s.buy({ plan: "pro" });
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.paid, 1999);
  s.at.offset += DAY;
  await s.buy({ plan: "pro" });
  s.at.offset += 18 * DAY;
  assert.deepEqual((await s.ask("POST", "/account/withdrawal")).body, { outcome: "late", email: s.email });
  assert.deepEqual(s.refunds(), [1999]);
});

test("A new subscription starts a fresh statement, keeping prior refunds separate", { skip }, async () => {
  const s = await twoPaid();
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 3998);
  s.at.offset += DAY;
  await s.buy({ plan: "pro" });
  for (let i = 0; i < 2; i++) {
    const { body } = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([body.paid, body.refunded], [1999, 1999]);
  }
  assert.deepEqual(s.refunds(), [1999, 1999, 1999]);
});

test("An incomplete paid-invoice snapshot cannot yield a zero refund receipt", { skip }, async () => {
  for (const missing of [{ payments: { data: [], has_more: true } }, { total: undefined }]) {
    const s = await open(), sub = await s.buy({ plan: "pro" });
    const [invoice] = s.stripe.kept.invoices.values(), whole = { ...invoice };
    Object.assign(invoice, missing);
    const failed = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([failed.code, s.held(sub).status, s.refunds()], ["PAYMENTS_FAILED", "active", []]);
    Object.assign(invoice, whole);
    assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 1999);
  }
});

test("R4: the unused part counts a change of plan line by line", () => {
  const period = { start: 0, end: 30 * DAY };
  assert.equal(unusedPart({ amount_paid: 699, lines: { data: [{ amount: 699, period }] } }, 15 * DAY), 349.5);
  // From Plus to Pro on day 10: the credit of Plus and the price of Pro, both for the 20 days left.
  const change = { amount_paid: 867, lines: { data: [{ amount: -466, period: { start: 10 * DAY, end: 30 * DAY } }, { amount: 1333, period: { start: 10 * DAY, end: 30 * DAY } }] } };
  assert.equal(unusedPart(change, 10 * DAY), 867);
  assert.equal(unusedPart(change, 20 * DAY), 433.5);
  assert.equal(unusedPart(change, 31 * DAY), 0);
});

test("R5: after a change of plan, planned or made, the unused days are given back once, less what was given by hand", { skip }, async () => {
  const s = await open();
  const sub = await s.buy({ plan: "pro" }), [{ period }] = [...s.stripe.kept.invoices.values()][0].lines.data;
  // Ten days in, down to Plus at once (by hand at Stripe): a credit, on an invoice of nothing.
  s.at.offset = 10 * DAY;
  const rest = { start: s.whole(), end: period.end };
  s.stripe.bill(sub.id, [{ amount: -1333, period: rest }, { amount: 466, period: rest }]);
  Object.assign([...s.stripe.kept.invoices.values()].at(-1), { amount_paid: 0, payments: { data: [] } });
  const [{ payments }] = s.stripe.kept.invoices.values(), [{ payment: { payment_intent } }] = payments.data;
  s.stripe.kept.refunds.set("re_hand", { id: "re_hand", status: "succeeded", payment_intent, amount: 100, metadata: {} });
  s.stripe.kept.refunds.set("re_failed", { id: "re_failed", status: "failed", payment_intent, amount: 500, metadata: {} });
  s.stripe.plan(sub.id, "vega_plus_month");
  const { body } = await s.ask("POST", "/account/withdrawal");
  // 20 days of Pro, 1333, less the credit and the charge of the change: 466 is what these days cost in Plus.
  assert.deepEqual(body, { outcome: "done", refunded: 466, paid: 1999, currency: "eur", email: s.email });
  assert.equal([...s.stripe.kept.refunds.values()].at(-1).amount, 366);
  assert.equal(s.stripe.kept.subscriptions.get(sub.id).status, "canceled");
});

// Paid annual Plus to monthly Pro on the day of purchase. The portal leaves €49.01 on the
// customer's next invoice, separate from the initial €69 card payment. A real Stripe test clock
// gives the ledger entry below, including its type and the zero paid on the change invoice.
async function annualToMonthly(s, { credit = 0, before } = {}) {
  const sub = await s.buy({ plan: "plus", interval: "year" });
  const held = s.held(sub), item = held.items.data[0], start = s.whole();
  const owner = s.stripe.kept.customers.get(sub.customer);
  if (credit) s.stripe.balanceTransaction(sub.customer, -credit);
  const original = [...s.stripe.kept.invoices.values()].at(-1);
  // The initial trial has ended and the annual invoice has been paid.
  Object.assign(held, { status: "active", trial_end: start });
  item.current_period_end = start + 365 * DAY;
  assert.equal(original.amount_paid, 0);
  s.stripe.bill(sub.id, [{ amount: 6900, period: { start, end: item.current_period_end } }]);
  await before?.();
  const prorated = (amount, end) => ({ amount, period: { start, end }, parent: { type: "subscription_item_details", subscription_item_details: { proration: true } } });
  s.stripe.bill(sub.id, [prorated(-6900, item.current_period_end), prorated(1999, start + 30 * DAY)]);
  const change = [...s.stripe.kept.invoices.values()].at(-1);
  Object.assign(change, { billing_reason: "subscription_update", amount_paid: 0, customer: sub.customer, currency: "eur", total: -4901, starting_balance: owner.balance ?? 0, ending_balance: (owner.balance ?? 0) - 4901, payments: { data: [] } });
  s.stripe.balanceTransaction(sub.customer, -4901, { type: "applied_to_invoice", invoice: change.id });
  Object.assign(item, { price: s.price("vega_pro_month"), current_period_end: start + 30 * DAY });
  await s.change(sub, {});
  return { sub, owner, change };
}

test("Withdrawal returns the unused change credit to the card, preserves other credit and stays final on a repeat", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  s.stripe.balanceTransaction(sub.customer, -500); // unrelated credit from support
  const result = await s.ask("POST", "/account/withdrawal");
  assert.deepEqual([result.body.outcome, result.body.refunded, result.body.paid, owner.balance], ["done", 6900, 6900, -500]);
  assert.equal(s.held(sub).status, "canceled");
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 6900);
  assert.deepEqual(s.refunds(), [6900]);
  assert.equal(owner.balance, -500);
});

test("The unused days of monthly Pro and only the unspent part of its upgrade credit are returned", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  s.at.offset += 3 * DAY;
  s.stripe.balanceTransaction(sub.customer, 700, { type: "applied_to_invoice", invoice: "in_elsewhere" });
  s.stripe.balanceTransaction(sub.customer, -300); // unrelated, even though it arrived last
  const result = await s.ask("POST", "/account/withdrawal");
  // 90% of €19.99 rounded up, plus €42.01 still on the account.
  assert.deepEqual([result.body.refunded, owner.balance], [6001, -300]);
});

test("A credit consumed in full cannot be replaced with an unrelated credit", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  s.stripe.balanceTransaction(sub.customer, 4901, { type: "applied_to_invoice", invoice: "in_other" });
  s.stripe.balanceTransaction(sub.customer, -5500);
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 1999);
  assert.equal(owner.balance, -5500);
});

/** Bought by a customer who has `credit` left from an earlier subscription: Stripe takes it first, then the card. */
async function buyWithCredit(s, credit, more = { plan: "pro" }) {
  await s.ask("POST", "/account/checkout", { ...order, ...more });
  const owner = s.stripe.kept.customers.get(s.session().customer);
  s.stripe.balanceTransaction(owner.id, -credit);
  return { owner, sub: await s.buy(more) };
}

test("The unused days that an older credit paid go back to that credit, once", { skip }, async () => {
  // The credit, the days gone, then what goes to the card and the balance of the customer (a credit is negative).
  for (const [credit, days, refunded, balance] of [[4901, 0, 0, -4901], [500, 0, 1499, -500], [500, 10, 1333, 0], [1200, 10, 799, -534]]) {
    const s = await open(), { sub, owner } = await buyWithCredit(s, credit);
    s.at.offset = days * DAY;
    // The first try gives back, and its last request fails.
    s.stripe.fail = (method) => method === "DELETE";
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    s.stripe.fail = null;
    s.at.offset += DAY;
    const { body } = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([body.outcome, body.refunded, owner.balance, s.held(sub).status], ["done", refunded, balance, "canceled"], `${credit}, ${days} days`);
    assert.deepEqual((await s.ask("POST", "/account/withdrawal")).body, { ...body, again: true });
    assert.equal(owner.balance, balance);
  }
});

test("Whichever request fails, or loses its answer, an older credit comes back once, and not a day less; a person is told when its own request failed", { skip }, async () => {
  await eachFault(async (begin, name) => {
    const s = await open(), { sub, owner } = await buyWithCredit(s, 1200);
    s.at.offset = 10 * DAY;
    // A first try leaves the statement, its date, and nothing else.
    s.stripe.fail = (_, path) => path === "invoices";
    await s.ask("POST", "/account/withdrawal");
    s.stripe.fail = null;
    begin(s.stripe);
    await s.ask("POST", "/account/withdrawal");
    s.stripe.fail = s.stripe.travel = null;
    // Stripe would repeat that error for a day: the subscription does not wait for it.
    const isLeft = s.logs.some((line) => /"((GET|POST) customers|GET checkout\/sessions)","status":500/.test(line));
    if (isLeft) assert.deepEqual([s.held(sub).status, s.logs.some((line) => line.includes('"withdrawal_credit"'))], ["canceled", true], name);
    s.at.offset += 2 * DAY; // Stripe has forgotten the idempotency keys
    const { body } = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([body.outcome, s.refunds(), owner.balance, s.held(sub).status], isLeft ? ["none", [799], 0, "canceled"] : ["done", [799], -534, "canceled"], name);
  });
});

test("Two statements at once, or the same credit spent again on the next subscription: each time it comes back once", { skip, timeout: 15000 }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", { ...order, plan: "pro" });
  const owner = s.stripe.kept.customers.get(s.session().customer);
  s.stripe.balanceTransaction(owner.id, -4901);
  for (let i = 0; i < 2; i++) {
    const sub = await s.buy({ plan: "pro" }), both = Promise.withResolvers();
    assert.equal(owner.balance, -2902);
    let waiting = 0;
    // Each has read the ledger before the other writes in it: the key of the request alone keeps the second from paying.
    s.stripe.travel = async (method, path, isDone) => {
      if (isDone || method !== "POST" || !path.endsWith("balance_transactions")) return;
      if (++waiting === 2) both.resolve();
      await both.promise;
    };
    await Promise.all([1, 2].map(() => s.ask("POST", "/account/withdrawal")));
    s.stripe.travel = null;
    assert.equal(waiting, 2);
    assert.deepEqual([(await s.ask("POST", "/account/withdrawal")).body.outcome, owner.balance, s.held(sub).status], ["done", -4901, "canceled"]);
    s.at.offset += DAY;
  }
});

test("A credit spent on a later invoice, that of the end of the trial, comes back too", { skip }, async () => {
  const s = await open(), { sub, owner } = await buyWithCredit(s, 300, {});
  assert.equal(owner.balance, -300, "free days cost nothing");
  renew(s, sub);
  s.held(sub).status = "active";
  s.at.offset += 3 * DAY;
  const { body } = await s.ask("POST", "/account/withdrawal");
  // 27 days of 30 are worth 630: the card gets back its 399, the balance the rest.
  assert.deepEqual([body.outcome, body.refunded, owner.balance], ["done", 399, -231]);
});

test("An older credit and a change of plan: the card and the balance get back all they gave, no more", { skip }, async () => {
  const s = await open(), { owner } = await annualToMonthly(s, { credit: 6000 });
  assert.equal(owner.balance, -4901, "9 of the 69 euros by card, then the difference of the change");
  for (let i = 0; i < 2; i++) assert.equal((await s.ask("POST", "/account/withdrawal")).body.outcome, "done");
  assert.deepEqual([s.refunds(), owner.balance], [[900], -6000]);
});

test("A payment disputed at the bank does not hold back the older credit", { skip }, async () => {
  const s = await open(), { sub, owner } = await buyWithCredit(s, 500);
  s.stripe.refuse = (method, path) => method === "POST" && path === "refunds" && 400;
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  s.stripe.refuse = null;
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.unresolved, true);
  assert.deepEqual([s.refunds(), owner.balance, s.held(sub).status], [[], -500, "canceled"]);
});

test("A deleted account that still paid gets its older credit back too, once", { skip }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", { ...order, plan: "pro" });
  const page = s.session(), owner = s.stripe.kept.customers.get(page.customer);
  s.stripe.balanceTransaction(owner.id, -500);
  await s.ask("DELETE", "/account");
  page.status = "open";
  const sub = s.stripe.pay(page.id);
  for (let i = 0; i < 2; i++) assert.equal(await s.hook(s.stripe.event("customer.subscription.created", sub)), 200);
  assert.deepEqual([s.refunds(), owner.balance, s.held(sub).status], [[1499], -500, "canceled"]);
  assert.doesNotMatch(s.logs.join("\n"), /billing_review/);
});

test("A discount is no credit: nothing goes to the balance of the customer", { skip }, async () => {
  const s = await open(), sub = await s.buy({ plan: "pro" });
  Object.assign([...s.stripe.kept.invoices.values()].at(-1), { total: 999, amount_paid: 999 });
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.refunded, 999);
  assert.deepEqual([s.stripe.kept.balanceTransactions.size, s.held(sub).status], [0, "canceled"]);
});

test("What the machine cannot put back for sure is left to a person: the subscription stops, and nothing is tried again", { skip }, async () => {
  const unpaid = (s) => Object.assign([...s.stripe.kept.invoices.values()].at(-1), { amount_paid: 1499 }); // a credit note of support's
  const cases = {
    "Stripe says no": [4901, (s) => (s.stripe.refuse = (method, path) => method === "POST" && path.endsWith("/balance_transactions") && 403)],
    "its ledger cannot be read": [4901, (s) => (s.stripe.refuse = (_, path) => path.endsWith("/balance_transactions") && 403)],
    "the ledger does not say who paid": [0, unpaid],
    "it says less": [200, unpaid],
    "it speaks of another currency": [500, (s) => s.stripe.kept.balanceTransactions.forEach((row) => (row.currency = "usd"))],
    "it speaks of another bill": [500, (s) => s.stripe.kept.balanceTransactions.forEach((row) => row.amount > 0 && Object.assign(row, { type: "applied_to_invoice", invoice: "in_other" }))],
    "the payment page of an earlier subscription took it": [500, (s) => s.stripe.kept.balanceTransactions.forEach((row) => row.amount > 0 && (row.created -= 2 * DAY))],
    "the payment page that took it gave it back": [500, (s, sub) => s.stripe.balanceTransaction(sub.customer, -500, { type: "checkout_session_subscription_payment_canceled", checkout_session: s.session().id })],
    // Withdrawn before a credit was given back at all: support may have done it since.
    "the contract has stopped already": [4901, (s, sub) => Object.assign(s.held(sub), { status: "canceled", canceled_at: s.whole(), cancellation_details: { comment: "withdrawal 2026-12-26T10:00:00.000Z" } })],
  };
  for (const [name, [credit, set]] of Object.entries(cases)) {
    const s = await open(), { sub, owner } = await buyWithCredit(s, credit);
    set(s, sub);
    const { balance } = owner;
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED", name);
    assert.match(s.logs.join("\n"), /"billing_review","type":"withdrawal_credit"/, name);
    s.stripe.refuse = null;
    assert.notEqual((await s.ask("POST", "/account/withdrawal")).body.outcome, "done", name);
    assert.deepEqual([owner.balance, s.held(sub).status], [balance, "canceled"], name);
  }
});

/** The last bill as it stands when the card is refused: what the credit paid is gone, the rest is due. */
const refuseLast = (s, more = {}) => {
  const bill = [...s.stripe.kept.invoices.values()].at(-1), paid = { ...bill };
  Object.assign(bill, { status: "open", status_transitions: { paid_at: null }, amount_due: bill.amount_paid, amount_paid: 0, payments: { data: [] }, ...more });
  return { accept: () => Object.assign(bill, paid, { status_transitions: { paid_at: s.whole() } }) };
};

test("An open invoice alone cannot certify a zero withdrawal", { skip }, async () => {
  const s = await open(), sub = await s.buy({ plan: "pro" });
  refuseLast(s);
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.deepEqual([s.held(sub).status, s.refunds()], ["active", []]);
});

test("An expired invoice and incomplete renewal cannot certify a zero withdrawal", { skip }, async () => {
  const s = await open(), sub = await s.buy({ plan: "pro", interval: "year", terms: "uk" });
  renew(s, sub);
  refuseLast(s, { lines: { data: [], has_more: true } });
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.deepEqual([s.held(sub).status, s.refunds()], ["active", []]);
});

test("A bill the card never settled keeps the older credit it took: a person has to void it", { skip }, async () => {
  for (const status of ["open", "uncollectible"]) {
    const s = await open(), { sub, owner } = await buyWithCredit(s, 300, {});
    renew(s, sub);
    refuseLast(s, { status });
    s.held(sub).status = "past_due";
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    assert.match(s.logs.join("\n"), /"billing_review","type":"withdrawal_credit"/);
    assert.deepEqual([(await s.ask("POST", "/account/withdrawal")).body.unresolved, owner.balance, s.held(sub).status], [true, 0, "canceled"]);
  }
});

test("Charged again between two tries, the subscription still stops, and a person gives back what was taken since", { skip }, async () => {
  const cases = {
    "the free days end": { type: "withdrawal_refund" },
    "the card takes at last a bill it had refused": { isLate: true, type: "withdrawal_refund" },
    "a renewal by card, after the refund": { plan: "pro", refunds: 1, type: "withdrawal_refund" },
    "a renewal by a credit given since": { plan: "pro", gift: 2500, refunds: 1, type: "withdrawal_refund" },
    "a renewal by the credit just put back": { plan: "pro", credit: 4901, type: "withdrawal_credit" },
  };
  for (const [name, { plan = "plus", credit = 0, gift = 0, refunds = 0, isLate = false, type }] of Object.entries(cases)) {
    const s = await open(), { sub, owner } = await buyWithCredit(s, credit, { plan });
    if (isLate) renew(s, sub);
    const bill = isLate && refuseLast(s);
    s.at.offset += DAY;
    s.stripe.fail = (method) => method === "DELETE";
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED", name);
    s.stripe.fail = null;
    s.at.offset += DAY;
    s.stripe.balanceTransaction(owner.id, -gift);
    if (isLate) bill.accept();
    else renew(s, sub);
    const kept = [s.refunds(), owner.balance];
    assert.equal(kept[0].length, refunds, name);
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED", name);
    assert.match(s.logs.join("\n"), new RegExp(`"billing_review","type":"${type}"`), name);
    assert.deepEqual([(await s.ask("POST", "/account/withdrawal")).body.unresolved, s.held(sub).status, s.refunds(), owner.balance], [true, "canceled", ...kept], name);
  }
});

test("A change of plan between two tries credits days already given back: a person sees to it", { skip }, async () => {
  for (const credit of [0, 6900]) {
    const s = await open(), said = () => s.ask("POST", "/account/withdrawal");
    const { sub, owner } = await annualToMonthly(s, {
      credit,
      before: async () => {
        s.stripe.fail = (method) => method === "DELETE";
        assert.equal((await said()).code, "PAYMENTS_FAILED");
        s.stripe.fail = null;
        s.at.offset += DAY;
      },
    });
    const kept = [s.refunds(), owner.balance];
    assert.deepEqual(kept, credit ? [[], -6900 - 4901] : [[6900], -4901]);
    assert.equal((await said()).code, "PAYMENTS_FAILED");
    assert.match(s.logs.join("\n"), /"billing_review","type":"withdrawal_(credit|refund)"/);
    assert.deepEqual([(await said()).body.unresolved, s.held(sub).status, s.refunds(), owner.balance], [true, "canceled", ...kept]);
  }
});

test("R7: a contract that cannot be settled yet does not hold the other one", { skip }, async () => {
  const s = await twoPaid(), subs = [...s.stripe.kept.subscriptions.values()].reverse(); // in the order they are left
  const bill = [...s.stripe.kept.invoices.values()].find(({ subscription }) => subscription === subs[0].id), { payments } = bill;
  bill.payments = { data: [], has_more: true };
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.deepEqual([subs.map(({ status }) => status), s.refunds()], [["active", "canceled"], [1999]]);
  bill.payments = payments;
  assert.deepEqual([(await s.ask("POST", "/account/withdrawal")).body.refunded, subs.map(({ status }) => status)], [3998, ["canceled", "canceled"]]);
});

test("A refused card refund never removes the customer's invoice credit", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  s.stripe.refuse = (verb, path) => verb === "POST" && path === "refunds" && 400;
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.equal(owner.balance, -4901);
  assert.equal(s.held(sub).status, "canceled");
});

test("After a lost refund, adjustment or cancellation response, a retry converts the credit once", { skip }, async () => {
  for (const cut of ["refunds", "balance_transactions", "cancel"]) {
    const s = await open(), { sub, owner } = await annualToMonthly(s);
    s.stripe.travel = async (method, path, done) => {
      if (done && (cut === "cancel" ? method === "DELETE" : method === "POST" && path.endsWith(cut))) throw new Error("lost reply");
    };
    await s.ask("POST", "/account/withdrawal");
    s.stripe.travel = null;
    s.at.offset += DAY;
    const { body } = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([body.outcome, body.refunded, s.refunds(), owner.balance, s.held(sub).status], ["done", 6900, [6900], 0, "canceled"], cut);
  }
});

test("No debit on a changed balance during the refund, and the difference is flagged for review", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  s.stripe.travel = async (method, path, done) => {
    if (method === "POST" && path === "refunds" && done) s.stripe.balanceTransaction(sub.customer, 4901, { type: "applied_to_invoice", invoice: "in_other" });
  };
  await s.ask("POST", "/account/withdrawal");
  assert.equal(owner.balance, 0);
  assert.match(s.logs.join("\n"), /billing_review.*credit/);
});

test("If the credit is spent during the adjustment itself, undo only this adjustment and flag the difference", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  let spent = false;
  s.stripe.travel = async (method, path, done) => {
    if (!spent && method === "POST" && path.endsWith("balance_transactions") && !done) {
      spent = true;
      s.stripe.balanceTransaction(sub.customer, 4901, { type: "applied_to_invoice", invoice: "in_concurrent" });
    }
  };
  await s.ask("POST", "/account/withdrawal");
  assert.equal(spent, true);
  assert.equal(owner.balance, 0);
  assert.match(s.logs.join("\n"), /billing_review.*credit/);
  await s.ask("POST", "/account/withdrawal");
  assert.deepEqual([s.refunds(), owner.balance, s.held(sub).status], [[6900], 0, "canceled"]);
});

test("Without evidence of a matching credit, leave other credits alone and ask for review", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  [...s.stripe.kept.balanceTransactions.values()][0].invoice = "in_unrelated";
  const reply = await s.ask("POST", "/account/withdrawal");
  assert.equal(reply.code, "PAYMENTS_FAILED");
  assert.deepEqual([s.refunds(), owner.balance], [[], -4901]);
  assert.match(s.logs.join("\n"), /billing_review.*credit/);
});

test("Two concurrent withdrawals of a changed subscription refund and offset its credit only once", { skip }, async () => {
  const s = await open(), { owner } = await annualToMonthly(s);
  await Promise.all([s.ask("POST", "/account/withdrawal"), s.ask("POST", "/account/withdrawal")]);
  const reply = await s.ask("POST", "/account/withdrawal");
  assert.deepEqual([reply.body.refunded, s.refunds(), owner.balance], [6900, [6900], 0]);
});

test("A refund that returns an unsuccessful status does not consume any change credit or claim success", { skip }, async () => {
  for (const status of ["failed", "canceled", "requires_action"]) {
    const s = await open(), { sub, owner } = await annualToMonthly(s);
    s.stripe.refundStatus = status;
    const reply = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([reply.code, owner.balance, s.held(sub).status], ["PAYMENTS_FAILED", -4901, "canceled"]);
    assert.match(s.logs.join("\n"), /billing_review.*refund/);
  }
});

test("A pending refund is flagged for review before any credit is removed", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  s.stripe.refundStatus = "pending";
  await s.ask("POST", "/account/withdrawal");
  assert.deepEqual([owner.balance, s.held(sub).status, s.refunds()], [-4901, "canceled", [6900]]);
  assert.match(s.logs.join("\n"), /billing_review.*credit/);
});

test("A repeat after Stripe later rejects a withdrawal refund is left to support", { skip }, async () => {
  for (const status of ["failed", "canceled", "requires_action"]) {
    const s = await open();
    await s.buy({ plan: "pro" });
    const first = await s.ask("POST", "/account/withdrawal");
    assert.equal(first.body.refunded, 1999);
    [...s.stripe.kept.refunds.values()][0].status = status;
    const next = await s.ask("POST", "/account/withdrawal");
    assert.equal(next.code, "PAYMENTS_FAILED");
    assert.equal(s.stripe.kept.refunds.size, 1);
    assert.match(s.logs.join("\n"), /billing_review.*refund/);
  }
});

test("A permanent adjustment error after a card refund cannot leave renewal active", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  s.stripe.refuse = (method, path) => method === "POST" && path.endsWith("/balance_transactions") && 403;
  await s.ask("POST", "/account/withdrawal");
  assert.deepEqual([s.refunds(), owner.balance, s.held(sub).status], [[6900], -4901, "canceled"]);
  assert.match(s.logs.join("\n"), /billing_review.*credit/);
});

test("A lost answer to a concurrent adjustment unwinds a debit even if other credit hides it", { skip }, async () => {
  for (const [spent, other] of [[4901, 0], [300, 500]]) {
    const s = await open(), { sub, owner } = await annualToMonthly(s);
    if (other) s.stripe.balanceTransaction(sub.customer, -other);
    s.stripe.travel = async (method, path, done) => {
      if (method !== "POST" || !path.endsWith("balance_transactions")) return;
      if (!done) s.stripe.balanceTransaction(sub.customer, spent, { type: "applied_to_invoice", invoice: "in_concurrent" });
      else throw new Error("reply lost");
    };
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    s.stripe.travel = null;
    await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([s.refunds(), owner.balance, s.held(sub).status], [[6900], spent - 4901 - other, "canceled"]);
    assert.match(s.logs.join("\n"), /billing_review.*credit/);
  }
});

test("R6: in the United Kingdom, from 2027, the 14 days run again after a trial and at each yearly renewal", () => {
  const at = Date.UTC(2027, 1, 1) / 1000;
  const sub = (terms, interval, more) => ({ start_date: at, trial_end: null, metadata: { vega_terms: terms }, items: { data: [{ price: { recurring: { interval } }, current_period_start: at + 365 * DAY }] }, ...more });
  const ask = (days, ...args) => canWithdraw(sub(...args), at + days * DAY);
  assert.deepEqual([ask(16, "eu", "year"), ask(18, "eu", "year"), ask(370, "eu", "year"), ask(370, "uk", "year"), ask(383, "uk", "year"), ask(370, "uk", "month")], [true, false, false, true, false, false]);
  const trial = { trial_end: at + 7 * DAY };
  assert.deepEqual([ask(20, "eu", "month", trial), ask(20, "uk", "month", trial), ask(25, "uk", "month", trial)], [false, true, false]);
  assert.equal(canWithdraw(sub("uk", "month", { start_date: at - 60 * DAY, trial_end: at - 53 * DAY }), at - 40 * DAY), false, "not before the law");
});

test("R6: refunds on the expired annual payment do not reduce the UK renewal refund", { skip }, async () => {
  for (const amount of [1000, 19900]) {
    const s = await open(), sub = await s.buy({ plan: "pro", interval: "year", terms: "uk" });
    const [old] = s.stripe.kept.invoices.values();
    s.stripe.kept.refunds.set("re_hand", { id: "re_hand", status: "succeeded", amount, payment_intent: old.payments.data[0].payment.payment_intent, metadata: {} });
    renew(s, sub);
    for (let i = 0; i < 2; i++) {
      const { body } = await s.ask("POST", "/account/withdrawal");
      assert.deepEqual([body.outcome, body.paid, body.refunded, s.refunds()], ["done", 19900, 19900, [amount, 19900]]);
    }
  }
});

test("R6: renewal credit goes back to the balance and never to last year's card", { skip }, async () => {
  for (const credit of [500, 19900]) {
    const s = await open(), sub = await s.buy({ plan: "pro", interval: "year", terms: "uk" });
    const owner = s.stripe.kept.customers.get(sub.customer);
    s.stripe.balanceTransaction(owner.id, -credit);
    renew(s, sub);
    const renewal = [...s.stripe.kept.invoices.values()].at(-1), card = 19900 - credit;
    for (let i = 0; i < 2; i++) {
      const { body } = await s.ask("POST", "/account/withdrawal");
      assert.deepEqual([body.outcome, body.paid, body.refunded, owner.balance], ["done", card, card, -credit]);
      assert.deepEqual([...s.stripe.kept.refunds.values()].map((r) => [r.payment_intent, r.amount]),
        card ? [[renewal.payments.data[0].payment.payment_intent, card]] : []);
    }
  }
});

test("R6: checkout credit from last year does not fund a support note on the renewal", { skip }, async () => {
  const s = await open(), { sub, owner } = await buyWithCredit(s, 500, { plan: "pro", interval: "year", terms: "uk" });
  renew(s, sub);
  [...s.stripe.kept.invoices.values()].at(-1).amount_paid = 19400;
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.deepEqual([s.held(sub).status, s.refunds(), owner.balance], ["canceled", [19400], 0]);
});

test("R7: a checkout balance debit covers only the subscription bought on that page", { skip }, async () => {
  const s = await open(), { sub, owner } = await buyWithCredit(s, 500);
  s.at.offset += 600;
  const other = { ...s.session(), id: "cs_other", status: "open" };
  s.stripe.kept.sessions.set(other.id, other);
  const second = s.stripe.pay(other.id);
  [...s.stripe.kept.invoices.values()].at(-1).amount_paid = 1499; // Support note on the second order.
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.unresolved, true);
  assert.deepEqual([s.held(sub).status, s.held(second).status, s.refunds(), owner.balance], ["canceled", "canceled", [1499, 1499], -500]);
});

test("R7: two subscriptions that run side by side are both left, and one too old is not said to be stopped", { skip }, async () => {
  for (const [isOld, outcome, statuses] of [[false, "done", ["canceled", "canceled"]], [true, "late", ["active", "canceled"]]]) {
    const s = await open(), first = await s.buy({ plan: "pro" }), page = s.session();
    page.status = "open";
    const second = s.stripe.pay(page.id);
    if (isOld) s.held(first).start_date -= 40 * DAY;
    const { body } = await s.ask("POST", "/account/withdrawal"), sum = isOld ? 1999 : 3998;
    assert.deepEqual([body.outcome, body.refunded, body.paid, [first, second].map((sub) => s.held(sub).status)], [outcome, sum, sum, statuses]);
    assert.deepEqual([s.refunds(), await s.level()], [isOld ? [1999] : [1999, 1999], isOld ? 3 : 1]);
  }
});

test("R8: given back and stopped, then the base or Stripe fails, or an answer is lost on the way: it is said to be done", { skip }, async () => {
  for (const cut of ["base", "stripe", "answer", "release"]) {
    const s = await open(), sub = await s.buy({ plan: "pro" });
    s.stripe.plan(sub.id, "vega_plus_month");
    s.stripe.travel = async (method, path, isDone) => {
      if (!isDone || !(cut === "release" ? path.endsWith("/release") : method === "DELETE")) return;
      if (cut === "base") s.base.isDown = true;
      else if (cut === "stripe") s.stripe.fail = () => true;
      else throw new Error("the answer is lost");
    };
    const { body } = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([body.outcome, body.refunded, s.refunds(), s.held(sub).status], ["done", 1999, [1999], "canceled"], cut);
  }
});

test("R8: whichever request of a withdrawal fails, or loses its answer: « done » once all is stopped and given back, by the next try at the latest", { skip }, async () => {
  await eachFault(async (begin, name) => {
    const s = await open(), subs = [await s.buy({ plan: "pro" })], page = s.session();
    page.status = "open";
    subs.push(s.stripe.pay(page.id));
    s.stripe.plan(subs[0].id, "vega_plus_month");
    s.at.offset = 10 * DAY;
    const state = () => [s.refunds(), subs.map((sub) => s.held(sub).status)], over = [[1333, 1333], ["canceled", "canceled"]];
    begin(s.stripe);
    const { code, body } = await s.ask("POST", "/account/withdrawal");
    s.stripe.fail = s.stripe.travel = null;
    if (body.outcome === "done") assert.deepEqual(state(), over, name);
    else assert.equal(code, "PAYMENTS_FAILED", name);
    assert.equal((await s.ask("POST", "/account/withdrawal")).body.outcome, "done", `${name}, then again`);
    assert.deepEqual(state(), over, `${name}, then again`);
  });
});

test("R9: a refund that Stripe refuses (a payment disputed at the bank) stops the subscription all the same, and is left to a person each time", { skip }, async () => {
  const s = await open(), older = await s.buy({ plan: "pro" }), page = s.session();
  page.status = "open";
  s.held(older).start_date -= 1;
  // Of the last one, paid in two times, the second payment is disputed.
  const sub = s.stripe.pay(page.id), [{ current_period_start: start, current_period_end: end }] = sub.items.data;
  s.stripe.bill(sub.id, [{ amount: 500, period: { start, end } }]);
  const [{ payment: disputed }] = [...s.stripe.kept.invoices.values()].at(-1).payments.data;
  s.stripe.refuse = (method, path, { payment_intent }) => method === "POST" && path === "refunds" && payment_intent === disputed.payment_intent && 400;
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.deepEqual([[sub, older].map((one) => s.held(one).status), s.refunds(), await s.level()], [["canceled", "canceled"], [1999], 1], "the other one is given back");
  assert.match(s.held(sub).cancellation_details.comment, /^refund refused, withdrawal 20/);
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.outcome, "none", "sent again, it is not said to be done");
});

test("R9: a refund the bank sends back before the subscription has stopped does not keep it renewing", { skip }, async () => {
  for (const status of ["failed", "canceled", "requires_action"]) for (const isDeleted of [false, true]) {
    const s = await open();
    await s.ask("POST", "/account/checkout", { ...order, plan: "pro" });
    const page = s.session();
    if (isDeleted) await s.ask("DELETE", "/account");
    page.status = "open";
    const sub = s.stripe.pay(page.id), said = () => (isDeleted ? s.hook(s.stripe.event("customer.subscription.created", sub)) : s.ask("POST", "/account/withdrawal").then(({ code }) => code));
    s.stripe.fail = (method) => method === "DELETE";
    assert.deepEqual([await said(), s.held(sub).status, s.refunds()], [isDeleted ? 500 : "PAYMENTS_FAILED", "active", [1999]]);
    s.stripe.fail = null;
    [...s.stripe.kept.refunds.values()][0].status = status;
    assert.deepEqual([await said(), s.held(sub).status, s.refunds()], [isDeleted ? 200 : "PAYMENTS_FAILED", "canceled", [1999]], status);
    assert.match(s.held(sub).cancellation_details.comment, /^refund refused, /, "a person sees to the money");
    assert.match(s.logs.join("\n"), /billing_review.*refund/);
  }
});

test("R9: the same when that refund carried the credit of a change of plan, whose amounts are kept from the first try", { skip }, async () => {
  const s = await open(), { sub, owner } = await annualToMonthly(s);
  s.stripe.fail = (method) => method === "DELETE";
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.deepEqual([s.refunds(), owner.balance, s.held(sub).status], [[6900], 0, "active"]);
  s.stripe.fail = null;
  [...s.stripe.kept.refunds.values()][0].status = "failed";
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.deepEqual([s.refunds(), owner.balance, s.held(sub).status], [[6900], 0, "canceled"]);
  assert.equal((await s.ask("POST", "/account/withdrawal")).body.unresolved, true);
});

test("R9: a refund sent back on one of two contracts does not hold the other one", { skip }, async () => {
  for (const index of [0, 1]) {
    const s = await twoPaid(), subs = [...s.stripe.kept.subscriptions.values()].reverse(); // in the order they are left
    s.stripe.fail = (method, path) => method === "DELETE" && path.endsWith(subs[index].id);
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    s.stripe.fail = null;
    [...s.stripe.kept.refunds.values()].at(-1).status = "failed";
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    assert.deepEqual([subs.map(({ status }) => status), s.refunds()], [["canceled", "canceled"], [1999, 1999]], `contract ${index + 1}`);
  }
});

test("R9: an answer that only asks for another try is no refusal: nothing stops, and the refund is asked again", { skip }, async () => {
  for (const status of [409, 424, 429]) for (const [credit, path, refunded] of [[0, /^refunds$/, 1999], [4901, /\/balance_transactions$/, 0]]) {
    const s = await open(), { sub, owner } = await buyWithCredit(s, credit);
    s.stripe.refuse = (method, asked) => method === "POST" && path.test(asked) && status;
    assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
    assert.equal(s.held(sub).status, "active");
    s.stripe.refuse = null;
    const { body } = await s.ask("POST", "/account/withdrawal");
    assert.deepEqual([body.outcome, body.refunded, owner.balance, s.held(sub).status], ["done", refunded, 0 - credit, "canceled"]);
  }
});

test("R9: once the bank has sent a refund back, nothing more goes out by itself: a person settles the whole", { skip }, async () => {
  const s = await open(), sub = await s.buy({ plan: "pro" }), [{ period }] = [...s.stripe.kept.invoices.values()][0].lines.data;
  s.stripe.bill(sub.id, [{ amount: 500, period }]);
  let asked = 0;
  s.stripe.fail = (method, path) => method === "POST" && path === "refunds" && ++asked === 2;
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  s.stripe.fail = null;
  const [refund, ...others] = s.stripe.kept.refunds.values();
  assert.deepEqual([others.length, refund.metadata.vega_due, s.held(sub).status], [0, "2499", "active"], "what is owed in all is on the refund");
  refund.status = "failed";
  assert.equal((await s.ask("POST", "/account/withdrawal")).code, "PAYMENTS_FAILED");
  assert.deepEqual([s.refunds().length, s.held(sub).status, (await s.ask("POST", "/account/withdrawal")).body.unresolved], [1, "canceled", true]);
});

test("R9: the same on a deleted account: stopped at the first event, with an alert that says so", { skip }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", { ...order, plan: "pro" });
  const page = s.session();
  await s.ask("DELETE", "/account");
  page.status = "open";
  const sub = s.stripe.pay(page.id);
  s.stripe.refuse = (method, path) => method === "POST" && path === "refunds" && 400;
  assert.equal(await s.hook(s.stripe.event("customer.subscription.created", sub)), 200);
  assert.equal(s.held(sub).status, "canceled");
  assert.match(s.logs.join("\n"), /a deleted account still paid: stopped.+"refund":"refused"/);
});

// New purchases awaiting their first webhook. The store decides which reads still apply.
function mailBatch() {
  const clock = () => 1_800_000_000;
  const stripe = createStripeStandIn({ clock }), sent = [], logs = [];
  const purchase = (id, plan = "pro") => {
    const customer = `cus_${id}`;
    stripe.kept.customers.set(customer, { id: customer, email: `${id}@example.com`, metadata: { vega_account: id } });
    const price = { id: "price_" + id, unit_amount: 1999, currency: "eur", metadata: { vega_plan: plan }, recurring: { interval: "month" } };
    const sub = { id: "sub_" + id, customer, status: "active", start_date: clock(), metadata: {}, items: { data: [{ price, current_period_end: clock() + 30 * DAY }] } };
    stripe.kept.subscriptions.set(sub.id, sub);
    return sub;
  };
  const store = { call: async () => ({ written: true }) };
  const billing = createStripeBilling({
    secretKey: KEY, webhookSecret: SECRET, clock, store, site: SITE_URL, log: (line) => logs.push(JSON.parse(line)),
    mailer: { contact: "a@b.c", send: async (to) => { sent.push(to); return true; } },
    fetch: (url, options) => url.startsWith(SITE_URL) ? new Response(termsPage("/terms")) : stripe.fetch(url, options),
  });
  return { purchase, stripe, billing, store, sent, logs };
}

test("a superseded subscription read sends and stamps nothing, including on the daily run", async () => {
  const { purchase, stripe, billing, store, sent } = mailBatch();
  const sub = purchase("older");
  store.call = async (command) => {
    assert.equal(command, "recordSubscription");
    return { written: false };
  };
  const { body, signature } = stripe.event("customer.subscription.created", sub);
  assert.deepEqual(await billing.webhook({ raw: Buffer.from(body), signature }), { ok: true });
  assert.deepEqual(await billing.daily(), { read: 1, sent: 0 });
  assert.deepEqual(sent, []);
  assert.deepEqual(sub.metadata, {});
});

test("K9: an unknown daily price never triggers a Plus confirmation", async () => {
  const { purchase, billing, sent, logs } = mailBatch();
  const sub = purchase("unknown", null);
  assert.deepEqual(await billing.daily(), { read: 1, sent: 0 });
  assert.equal(logs.at(-1).unwritten, 1);
  assert.deepEqual(sent, []);
  assert.deepEqual(sub.metadata, {});
});

test("daily reports each concurrent confirmation exactly once", async () => {
  const { purchase, billing, sent, logs } = mailBatch();
  purchase("a");
  purchase("b");
  assert.deepEqual(await billing.daily(), { read: 2, sent: 2 });
  assert.deepEqual(sent.sort(), ["a@example.com", "b@example.com"]);
  assert.equal(logs.at(-1).sent, 2);
  assert.deepEqual(await billing.daily(), { read: 2, sent: 0 });
});

test("M1: each mail once: the confirmation, the end of the trial, the cancellation", { skip }, async () => {
  const s = await open();
  const sub = await s.buy(), held = s.stripe.kept.subscriptions.get(sub.id);
  await s.hook(s.stripe.event("customer.subscription.updated", held));
  const [mail] = s.sent;
  // It asks not to reply; a subscriber who does is read all the same.
  assert.deepEqual([s.sent.length, mail.to, mail.from, mail.reply_to], [1, [s.email], "Agonetic Sport <noreply@app.example>", "hello@app.example"]);
  for (const body of [mail.text, mail.html]) assert.match(body, /merci de ne pas y répondre/);
  assert.equal(mail.subject, "Votre abonnement Agonetic Sport Plus");
  assert.match(mail.text, /6,99\s€ par mois/);
  for (const url of ["/compte", "/conditions-generales-de-vente", "/retractation"]) assert.ok(mail.text.includes(SITE_URL + url), url);
  s.at.offset = 3 * DAY + 60;
  assert.equal((await s.daily()).sent, 1);
  assert.match(s.sent[1].subject, /^Votre essai Agonetic Sport Plus se termine le /);
  assert.equal((await s.daily()).sent, 0);
  Object.assign(held, { cancel_at_period_end: true, canceled_at: s.whole() });
  await s.hook(s.stripe.event("customer.subscription.updated", held));
  assert.match(s.sent[2].subject, /^Résiliation/);
});

test("M2: a mail that fails does not stop the plan from opening, and the daily run sends it", { skip }, async () => {
  const s = await open();
  s.mail.fail = true;
  await s.buy();
  assert.deepEqual([await s.level(), s.sent.length], [2, 0]);
  s.mail.fail = false;
  s.base.isDown = true;
  assert.deepEqual(await s.daily(), { read: 1, sent: 1 }, "the base down or not");
});

test("M5: the confirmation carries the terms accepted, word for word; no other mail does", { skip }, async () => {
  const s = await open();
  await s.buy({ terms: "us", locale: "en" });
  const [{ text, html }] = s.sent;
  assert.ok(text.includes("Conditions & vente*\n\n24 décembre\n\nEn bref\n\n- Fait\n\n1. Objet\n\nTexte /conditions-generales-de-vente/etats-unis <0>\n\n- Un lien\n\nPlus | 6,99\u00a0€\n\n2. Prix"), text);
  assert.ok(html.includes("<b>5. Droit</b>") && html.includes("etats-unis &lt;4&gt;"));
  assert.doesNotMatch(text + html, /Menu|Sommaire|Ailleurs|secret|<svg/);
  assert.match(text, /En bref/, "the key points, in the reader's language when the contract is in another");
  const fr = await open();
  await fr.buy();
  assert.doesNotMatch(fr.sent[0].text, /En bref/);
  s.at.offset = 3 * DAY + 60;
  await s.daily();
  assert.equal(s.sent.length, 2);
  assert.doesNotMatch(s.sent[1].text, /1\. Objet/);
});

test("M6: the terms cannot be read: the confirmation waits for them two days, then goes with their address", { skip }, async () => {
  const s = await open();
  s.mail.noTerms = true;
  await s.buy();
  assert.deepEqual([await s.level(), s.sent.length], [2, 0]);
  assert.match(s.logs.join("\n"), /the terms could not be read/);
  s.at.offset = DAY;
  assert.equal((await s.daily()).sent, 0);
  s.at.offset = 2 * DAY + 60;
  assert.equal((await s.daily()).sent, 1);
  assert.ok(s.sent[0].text.includes(`${SITE_URL}/conditions-generales-de-vente`));
  assert.equal(termsLines("<html>404</html>"), null);
});

test("M5: orders predating the archive keep the first available text through a delivery retry", { skip }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", order);
  const sub = s.stripe.pay(s.session().id);
  delete s.held(sub).metadata.vega_edition;
  s.mail.fail = true;
  s.mail.edition = "available";
  assert.equal((await s.daily()).sent, 0);
  s.mail.fail = false;
  s.mail.edition = "changed";
  s.at.offset = DAY;
  assert.equal((await s.daily()).sent, 1);
  assert.match(s.sent[0].text, /venteavailable/);
  assert.doesNotMatch(s.sent[0].text, /ventechanged/);
});

test("M5: delayed confirmations retain each buyer's checkout text, even when the displayed date does not change", { skip }, async () => {
  const first = await open(), second = await open();
  for (const [s, edition] of [[first, "original"], [second, "revised"]]) {
    s.mail.edition = edition;
    assert.equal((await s.ask("POST", "/account/checkout", { ...order, terms: "uk", locale: "en" })).status, 200);
    s.stripe.pay(s.session().id, { email: s.email }); // no webhook
    s.mail.edition = "later";
  }
  assert.equal((await first.ask("PUT", "/account/preferences", { v: 1, language: "fr" })).status, 200);
  for (const [s, edition] of [[first, "original"], [second, "revised"]]) {
    s.at.offset = DAY;
    assert.equal((await s.daily()).sent, 1);
    const [receipt] = s.sent;
    for (const body of [receipt.text, receipt.html]) {
      assert.ok(body.includes("/royaume-uni" + edition));
      assert.doesNotMatch(body, /later/);
      assert.match(body, /En bref/);
    }
    assert.match(receipt.html, s === first ? /lang="fr"/ : /lang="en"/);
    assert.equal((await s.daily()).sent, 0);
  }
});

test("M2, M5: a failed delivery retries with the original terms after edits and a site outage", { skip }, async () => {
  const s = await open();
  s.mail.fail = true;
  s.mail.edition = "purchase";
  await s.buy();
  s.mail.edition = "revised";
  assert.equal((await s.daily()).sent, 0);
  s.at.offset = DAY;
  s.mail.fail = false;
  s.mail.noTerms = true;
  assert.equal((await s.daily()).sent, 1);
  assert.match(s.sent[0].text, /ventepurchase/);
  assert.doesNotMatch(s.sent[0].html, /venterevised/);
});

test("M2, M6: a missing edition or store outage cannot substitute another edition", { skip }, async () => {
  const s = await open();
  s.mail.fail = true;
  const sub = await s.buy();
  s.mail.fail = false;
  s.mail.edition = "edited";
  s.base.isDown = true;
  assert.equal((await s.daily()).sent, 0);
  s.base.isDown = false;
  s.held(sub).metadata.vega_edition = "0".repeat(64);
  s.at.offset = DAY;
  assert.equal((await s.daily()).sent, 0);
  s.at.offset = 2 * DAY + 1;
  assert.equal((await s.daily()).sent, 1);
  assert.match(s.sent[0].text, /conditions-generales-de-vente/);
  assert.doesNotMatch(s.sent[0].text, /1\. Objet|edited/);
});

test("M6: a previously unavailable checkout page cannot supply a new contract on retry", { skip }, async () => {
  const s = await open();
  s.mail.noTerms = true;
  await s.buy();
  s.mail.noTerms = false;
  s.mail.edition = "edited";
  s.at.offset = DAY;
  assert.equal((await s.daily()).sent, 0);
  s.at.offset = 2 * DAY + 1;
  assert.equal((await s.daily()).sent, 1);
  assert.doesNotMatch(s.sent[0].text, /1\. Objet|edited/);
});

test("K17: the same public terms are stored once and an updated edition is a different offer", { skip }, async () => {
  const s = await open();
  const page = async () => {
    assert.equal((await s.ask("POST", "/account/checkout", order)).status, 200);
    return s.session();
  };
  s.mail.edition = "first";
  const one = await page(), same = await page();
  s.mail.edition = "updated";
  const another = await page();
  assert.equal(one.metadata.vega_offer, same.metadata.vega_offer);
  assert.notEqual(one.metadata.vega_offer, another.metadata.vega_offer);
  const edition = (page) => page.asked.subscription_data.metadata.vega_edition;
  assert.equal(edition(one), edition(same));
  assert.notEqual(edition(one), edition(another));
  const { rows } = await db.query("SELECT edition FROM account.sale_terms WHERE edition = ANY($1)", [[edition(one), edition(another)]]);
  assert.equal(rows.length, 2);
});

test("M3: the reminders the law asks for: a year 35 days before, a month every half year, never to someone who left", () => {
  const start = 1_800_000_000, sub = (interval, end, more = {}) => ({ status: "active", start_date: start, trial_end: null, metadata: {}, items: { data: [{ price: { recurring: { interval } }, current_period_end: end }] }, ...more });
  const kinds = (held, now) => mailsOwed(held, now).map(({ kind }) => kind);
  const year = start + 365 * DAY;
  assert.deepEqual([kinds(sub("year", year), year - 37 * DAY), kinds(sub("year", year), year - 35.5 * DAY)], [[], ["renewal"]]);
  for (let month = 1; month <= 12; month++) {
    const end = start + Math.round(month * 30.44 * DAY);
    assert.deepEqual(kinds(sub("month", end), end - 7 * DAY), month % 6 ? [] : ["renewal"], `month ${month}`);
  }
  assert.deepEqual(kinds(sub("year", year, { cancel_at_period_end: true, canceled_at: 5, metadata: { vega_mail_cancelled: "5" } }), year - 35 * DAY), []);
  assert.deepEqual(kinds(sub("year", year, { status: "canceled" }), year - 35 * DAY), []);
  assert.deepEqual(kinds(sub("year", year, { metadata: { vega_mail_renewal: String(year) } }), year - 35 * DAY), []);
});

test("M7: a change of plan is told, made or planned, and a cancellation taken back", { skip }, async () => {
  const s = await open();
  const sub = await s.buy({ plan: "pro" }), held = s.stripe.kept.subscriptions.get(sub.id), subjects = () => s.sent.splice(0).map(({ subject }) => subject);
  assert.deepEqual(subjects(), ["Votre abonnement Agonetic Sport Pro"]);
  s.stripe.plan(sub.id, "vega_plus_month");
  await s.change(sub, {});
  assert.match(s.sent[0].text, /passera à Agonetic Sport Plus le .+, à 6,99\s€ par mois\. Rien ne change d'ici là\./);
  assert.match(subjects().join(), /^Changement prévu le .+ : Agonetic Sport Plus$/);
  await s.change(sub, {});
  await s.daily();
  assert.deepEqual(subjects(), [], "once");
  held.items.data[0].price = s.price("vega_plus_month");
  await s.change(sub, { schedule: null });
  assert.match(s.sent[0].text, /est maintenant Agonetic Sport Plus\n\nVous payez 6,99\s€ par mois/);
  assert.deepEqual(subjects(), ["Votre abonnement passe à Agonetic Sport Plus"]);
  await s.change(sub, { cancel_at_period_end: true, canceled_at: s.whole() });
  assert.deepEqual(subjects(), ["Résiliation de votre abonnement Agonetic Sport Plus"]);
  await s.change(sub, { cancel_at_period_end: false, canceled_at: null });
  assert.deepEqual(subjects(), ["Votre abonnement Agonetic Sport Plus continue"]);
});

test("M8: a subscription sold before the changes were told is noted in silence; a change nobody could read waits", { skip }, async () => {
  const s = await open();
  const sub = await s.buy({ plan: "pro" }), held = s.stripe.kept.subscriptions.get(sub.id);
  s.sent.length = 0;
  delete held.metadata.vega_mail_state;
  held.items.data[0].price = s.price("vega_plus_month");
  await s.change(sub, {});
  assert.deepEqual([s.sent.length, held.metadata.vega_mail_state], [0, `${s.price("vega_plus_month").id}||`]);
  s.stripe.plan(sub.id, "vega_pro_month");
  s.stripe.fail = (_, path) => path.startsWith("subscription_schedules");
  await s.change(sub, {});
  assert.equal(s.sent.length, 0);
  s.stripe.fail = null;
  assert.equal((await s.daily()).sent, 1);
});

test("A renewal reminder in every language covers bank confirmation as well as a card change", { skip }, async () => {
  for (const locale of LANGUAGES) {
    const s = await open(), sub = await s.buy({ plan: "pro", locale });
    await s.change(sub, { status: "past_due" });
    const reminder = s.sent.at(-1);
    assert.match(reminder.html, new RegExp(`lang="${locale}"`), locale);
    assert.match(reminder.text, /Stripe/, locale);
    assert.ok(reminder.text.includes(SITE_URL + "/compte#abonnement"), locale);
  }
});

test("M9: a payment refused is told once a period, and the end that follows; not the one the person chose", { skip }, async () => {
  const s = await open();
  const sub = await s.buy({ plan: "pro" });
  s.sent.length = 0;
  await s.change(sub, { status: "past_due" });
  await s.change(sub, {});
  assert.deepEqual([s.sent.length, s.sent[0].subject, await s.level()], [1, "Paiement en attente pour votre abonnement Agonetic Sport Pro", 3]);
  assert.match(s.sent[0].text, /banque.*Stripe/);
  await s.change(sub, { status: "canceled", canceled_at: s.whole(), ended_at: s.whole(), cancellation_details: { reason: "payment_failed" } });
  assert.deepEqual([s.sent.length, s.sent[1].subject, await s.level()], [2, "Fin de votre abonnement Agonetic Sport Pro", 1]);
  const other = await open(), left = await other.buy({ plan: "pro" });
  other.sent.length = 0;
  await other.change(left, { status: "canceled", canceled_at: other.whole(), ended_at: other.whole(), cancellation_details: { reason: "cancellation_requested" } });
  assert.equal(other.sent.length, 0);
});

test("M10: the renewal names the plan and the price it renews into", () => {
  const price = (plan, unit_amount, interval) => ({ id: `price_${plan}`, unit_amount, currency: "eur", metadata: { vega_plan: plan }, recurring: { interval } });
  const start = 1_800_000_000, end = start + 365 * DAY, sub = { status: "active", start_date: start, trial_end: null, metadata: { vega_lang: "fr" }, items: { data: [{ price: price("pro", 19900, "year"), current_period_end: end }] } };
  const next = { price: price("plus", 699, "month"), at: end }, at = end - 30 * DAY;
  assert.deepEqual([mailsOwed(sub, at, next).map(({ kind }) => kind), mailsOwed(sub, at, UNREAD), mailsOwed(sub, at, null).length], [["renewal"], [], 1]);
  const { subject, text } = writeMail("renewal", sub, { site: SITE_URL, contact: "a@b.c", next });
  assert.match(subject, /^Votre abonnement Agonetic Sport Plus se renouvelle/);
  assert.match(text, /6,99\s€ seront prélevés ce jour-là, puis 6,99\s€ par mois/);
});

test("M11: a confirmation sent after a cancellation announces no payment; dates as each country writes them", () => {
  const sub = (lang, more) => ({ status: "active", start_date: 1_801_000_000, metadata: { vega_lang: lang }, items: { data: [{ price: { unit_amount: 699, currency: "eur", metadata: { vega_plan: "plus" }, recurring: { interval: "month" } }, current_period_end: Date.UTC(2027, 1, 1, 12) / 1000 }] }, ...more });
  const text = (...args) => writeMail("confirm", sub(...args), { site: SITE_URL, contact: "a@b.c" }).text;
  assert.match(text("fr"), /Prochain paiement : le 1er février 2027\./);
  assert.doesNotMatch(text("fr", { cancel_at_period_end: true }), /Prochain paiement|se renouvelle/);
  assert.match(text("fr", { cancel_at_period_end: true }), /jusqu'au 1er février 2027/);
  assert.match(text("en", { cancel_at: Date.UTC(2027, 1, 1, 12) / 1000 }), /access until 1 February 2027/);
  assert.match(text("en"), /€6\.99 per month\. Next payment: 1 February 2027\./);
  assert.match(text("ru"), /1 февраля 2027 г\.\n/);
  assert.match(text("fr"), /seule la part déjà fournie reste due\./);
  assert.match(text("fr", { trial_end: 1_801_604_800 }), /reste due, jamais les jours d'essai\./);
});

test("M12: the e-mails speak the language chosen on the site since the order", { skip }, async () => {
  const s = await open();
  const sub = await s.buy();
  assert.match(s.sent.at(-1).html, /lang="fr"/);
  const first = s.sent.length;
  assert.equal((await s.ask("PUT", "/account/preferences", { v: 1, language: "de" })).status, 200);
  await s.change(sub, { cancel_at: sub.items.data[0].current_period_end, canceled_at: s.whole() });
  assert.equal(s.sent.length, first + 1);
  assert.match(s.sent.at(-1).html, /lang="de"/);
});

test("M13: a deleted account gets no mail, even while its subscription cannot be stopped; the next daily run stops it", { skip }, async () => {
  const s = await open();
  await s.ask("POST", "/account/checkout", { ...order, plan: "pro" });
  const page = s.session();
  await s.ask("DELETE", "/account");
  page.status = "open";
  const sub = s.stripe.pay(page.id);
  s.stripe.fail = (method) => method === "DELETE";
  await s.daily();
  assert.deepEqual([s.sent.length, s.held(sub).status], [0, "active"]);
  s.stripe.fail = null;
  await s.daily();
  assert.deepEqual([s.sent.length, s.held(sub).status, s.refunds()], [0, "canceled", [1999]]);
});

test("M4: every text in every language, no blank left, under Stripe's limit", () => {
  const sub = { status: "trialing", start_date: 1_800_000_000, metadata: { vega_terms: "us" }, items: { data: [{ price: { unit_amount: 19900, currency: "eur", metadata: { vega_plan: "pro" }, recurring: { interval: "year" } }, current_period_end: 1_800_604_800 }] } };
  assert.equal(LANGUAGES.length, 8);
  for (const lang of LANGUAGES) {
    for (const path of Object.values(TERMS)) assert.ok(CONSENT[lang].replace("{url}", `https://app.agonetic.com${path}`).length < 1200);
    assert.match(CONSENT[lang], /\]\(\{url\}\)/);
    for (const kind of ["confirm", "ending", "renewal", "cancelled", "changed", "planned", "resumed", "failed", "ended"]) for (const status of ["trialing", "active"]) {
      const mail = writeMail(kind, { ...sub, status }, { site: SITE_URL, contact: "a@b.c", lang, ...(kind === "planned" && { next: { price: sub.items.data[0].price, at: 1_800_604_800 } }) });
      const all = mail.subject + mail.text + mail.html;
      assert.doesNotMatch(all, /undefined|\{\w+\}|NaN|Invalid/, `${lang} ${kind}`);
      assert.match(all, /Agonetic Sport Pro/);
      // The price stands out where one is or will be paid, and nowhere else.
      assert.equal(/class="rows line"/.test(mail.html), !["cancelled", "ended"].includes(kind), `${lang} ${kind}`);
    }
    assert.deepEqual(Object.keys(MAILS[lang]).sort(), Object.keys(MAILS.fr).sort());
  }
});

test("P1: the setup script: four prices equal to the site's, our portal, the webhook; run again, nothing twice", async () => {
  const stripe = createStripeStandIn({ clock: () => Date.now() / 1000 });
  const said = [], run = () => setUpStripe({ secretKey: KEY, accountApi: "https://account.example/", fetch: stripe.fetch, say: (line) => said.push(line) });
  const first = await run();
  assert.deepEqual(Object.keys(first.prices), ["vega_plus_month", "vega_plus_year", "vega_pro_month", "vega_pro_year"]);
  assert.equal(first.webhookSecret, "whsec_madehere");
  assert.doesNotMatch(said.join("\n"), /whsec|sk_/);
  const again = await run();
  assert.deepEqual([again.prices, again.webhookSecret], [first.prices, null]);
  assert.deepEqual([stripe.kept.products.size, stripe.kept.prices.size, stripe.kept.configurations.size, stripe.kept.endpoints.size], [2, 4, 1, 1]);
  const { features } = [...stripe.kept.configurations.values()][0];
  assert.deepEqual([features.subscription_cancel.mode, features.subscription_update.proration_behavior, features.subscription_update.products.map((p) => p.prices.length)], ["at_period_end", "always_invoice", [2, 2]]);
  assert.equal([...stripe.kept.endpoints.values()][0].url, "https://account.example/account/stripe");
  await assert.rejects(setUpStripe({ secretKey: "pk_live_x", accountApi: "https://a.example", fetch: stripe.fetch }), /secret key/);
});

test("P2: the webhook's secret, given once: the script makes sure it can keep it before it asks Stripe for anything", (t) => {
  const folder = mkdtempSync(join(tmpdir(), "vega-setup-"));
  t.after(() => rmSync(folder, { recursive: true }));
  const stub = join(folder, "stripe.mjs"), file = join(folder, "secret.txt"), script = new URL("../scripts/stripe-setup.mjs", import.meta.url);
  // Stripe replaced in the child, which says how many calls it made; `STANDING`: a webhook made before.
  writeFileSync(stub, `import { createStripeStandIn } from ${JSON.stringify(new URL("./stripe-stand-in.mjs", import.meta.url).href)};
    const stripe = createStripeStandIn({ clock: () => Date.now() / 1000 });
    if (process.env.STANDING) stripe.kept.endpoints.set("we_1", { id: "we_1", url: "https://account.example/account/stripe", enabled_events: ["*"] });
    import fs from "node:fs";
    import { syncBuiltinESMExports } from "node:module";
    const open = fs.openSync, write = fs.writeSync, flush = fs.fsyncSync;
    let destination;
    fs.openSync = (path, ...args) => {
      const fd = open(path, ...args);
      if (path === process.argv[3]) destination = fd;
      return fd;
    };
    fs.writeSync = (fd, data, ...args) => {
      if (fd !== destination) return write(fd, data, ...args);
      if (process.env.WRITE === "zero") return 0;
      if (process.env.WRITE === "short") {
        if (typeof data === "string") return write(fd, data.slice(0, 1), ...args);
        return write(fd, data, args[0] ?? 0, 1);
      }
      return write(fd, data, ...args);
    };
    fs.fsyncSync = (fd) => {
      if (fd === destination && process.env.WRITE === "full") throw new Error("storage full");
      return flush(fd);
    };
    syncBuiltinESMExports();
    globalThis.fetch = stripe.fetch;
    process.on("exit", () => console.log("calls=" + stripe.calls.length));`);
  const run = (to, more = {}) => spawnSync(process.execPath, ["--import", pathToFileURL(stub).href, fileURLToPath(script), "https://account.example/", to],
    { encoding: "utf8", env: { PATH: process.env.PATH, STRIPE_SECRET_KEY: KEY, ...more } });

  writeFileSync(file, "whsec_ofthetestmode");
  const held = run(file);
  assert.equal(held.status, 1);
  assert.match(held.stdout, /calls=0/);
  assert.match(held.stderr, /secret\.txt already exists/);
  assert.equal(readFileSync(file, "utf8"), "whsec_ofthetestmode");
  const nowhere = run(join(folder, "none", "secret.txt"));
  assert.deepEqual([nowhere.status, /calls=0/.test(nowhere.stdout)], [1, true]);

  rmSync(file);
  const kept = run(file);
  assert.equal(kept.status, 0, kept.stderr);
  assert.deepEqual([readFileSync(file, "utf8"), statSync(file).mode & 0o777], ["whsec_madehere", 0o600]);
  assert.doesNotMatch(kept.stdout + kept.stderr, /whsec|sk_/);

  const partial = join(folder, "partial.txt");
  const short = run(partial, { WRITE: "short" });
  assert.equal(short.status, 0, short.stderr);
  assert.equal(readFileSync(partial, "utf8"), "whsec_madehere");
  for (const mode of ["zero", "full"]) {
    const failed = run(join(folder, mode), { WRITE: mode });
    assert.equal(failed.status, 1);
    assert.match(failed.stderr, /webhook/i);
    assert.doesNotMatch(failed.stdout + failed.stderr, /whsec|sk_|\bdone\b/);
  }

  // No secret to keep, no empty file left for the next run to stumble on.
  rmSync(file);
  assert.equal(run(file, { STANDING: "1" }).status, 0);
  assert.equal(existsSync(file), false);
  assert.equal(run(file, { STRIPE_SECRET_KEY: "pk_live_x" }).status, 1);
  assert.equal(existsSync(file), false);
});

test("Setup upgrades the existing offers in place without touching unrelated products or custom names", async () => {
  const stripe = createStripeStandIn({ clock: () => Date.now() / 1000 });
  const run = () => setUpStripe({ secretKey: KEY, accountApi: "https://account.example/", fetch: stripe.fetch, say() {} });
  const { prices } = await run(), products = [...stripe.kept.products.values()];
  stripe.kept.products.set("prod_other", { id: "prod_other", active: true, name: "Vega Sport Plus", metadata: {} });
  for (const product of products) product.name = product.name.replace("Agonetic", "Vega");
  assert.deepEqual((await run()).prices, prices);
  assert.deepEqual(products.map(({ name }) => name), ["Agonetic Sport Plus", "Agonetic Sport Pro"]);
  assert.equal(stripe.kept.products.get("prod_other").name, "Vega Sport Plus");
  products[1].name = "Custom Pro";
  stripe.calls.length = 0;
  await run();
  assert.equal(stripe.calls.some(({ method, path }) => method === "POST" && path.startsWith("products")), false);
  assert.deepEqual([stripe.kept.products.size, stripe.kept.prices.size], [3, 4]);
});

test("Setup keeps the destination, other events and custom descriptions when adding invoice and review events", async () => {
  const stripe = createStripeStandIn({ clock: () => Date.now() / 1000 });
  const run = () => setUpStripe({ secretKey: KEY, accountApi: "https://account.example/", fetch: stripe.fetch, say() {} });
  await run();
  const [endpoint] = stripe.kept.endpoints.values();
  const required = ["checkout.session.completed", "customer.subscription.created", "customer.subscription.updated",
    "customer.subscription.deleted", "customer.subscription.paused", "customer.subscription.resumed",
    "invoice.paid", "invoice.payment_failed", "invoice.payment_action_required", "charge.dispute.created",
    "radar.early_fraud_warning.created", "refund.created", "refund.failed", "invoice.finalization_failed"];
  const first = endpoint.enabled_events;
  Object.assign(endpoint, { enabled_events: ["checkout.session.completed", "invoice.created"], description: "Vega Sport: subscriptions" });
  assert.equal((await run()).webhookSecret, null);
  assert.deepEqual([...endpoint.enabled_events].sort(), [...required, "invoice.created"].sort());
  assert.equal(endpoint.description, "Agonetic Sport: subscriptions");
  assert.deepEqual([...first].sort(), [...required].sort());
  Object.assign(endpoint, { enabled_events: ["*"], description: "Operations" });
  await run();
  assert.deepEqual([endpoint.enabled_events, endpoint.description, stripe.kept.endpoints.size], [["*"], "Operations", 1]);
});

test("Setup does not register a second destination when the existing one is past the first page", async () => {
  const stripe = createStripeStandIn({ clock: () => Date.now() / 1000 });
  for (let i = 0; i < 100; ++i) {
    const id = "we_" + i;
    stripe.kept.endpoints.set(id, { id, url: "https://other.example/" + i, enabled_events: ["*"] });
  }
  stripe.kept.endpoints.set("we_present", { id: "we_present", url: "https://account.example/account/stripe", enabled_events: ["*"] });
  const result = await setUpStripe({ secretKey: KEY, accountApi: "https://account.example/", fetch: stripe.fetch, say() {} });
  assert.equal(result.webhookSecret, null);
  assert.equal(stripe.kept.endpoints.size, 101);
});

test("Setup reports recovery when registration succeeded without returning the one-time value", async () => {
  const stripe = createStripeStandIn({ clock: () => Date.now() / 1000 });
  const fetch = async (url, options) => {
    const answer = await stripe.fetch(url, options);
    if (options.method !== "POST" || !url.endsWith("/webhook_endpoints")) return answer;
    const { secret, ...rest } = await answer.json();
    return Response.json(rest);
  };
  await assert.rejects(setUpStripe({ secretKey: KEY, accountApi: "https://account.example/", fetch, say() {} }), /recover/i);
  assert.equal(stripe.kept.endpoints.size, 1);
});
