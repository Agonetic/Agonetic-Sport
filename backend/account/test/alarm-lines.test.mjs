// The five figures infra/aws/account.yaml draws from the front's log, against the lines the real front writes: one
// purchase, its event, its e-mails, the daily run, a deletion, a code of Neon's, and each way they fail. Stripe is the
// stand-in, the store a map (no base). Failure modes: docs/audits/2026-12-25/FAILURE_MODES_ACCOUNT_ALARMS.md, B to D, F, G.
import { test } from "node:test";
import assert from "node:assert/strict";
import { randomUUID, sign as signEd25519 } from "node:crypto";
import { readFileSync } from "node:fs";
import { createAlertRun } from "../src/alert-run.mjs";
import { createFrontFromEnv } from "../src/front.mjs";
import { setUpStripe } from "../scripts/stripe-setup.mjs";
import { createStripeStandIn, KEY, SECRET, sign } from "./stripe-stand-in.mjs";
import { AUTH_URL, SITE, event, jwksServer, makeKey, token } from "./support.mjs";

const template = readFileSync(new URL("../../../infra/aws/account.yaml", import.meta.url), "utf8");
/** Figure -> the expression that feeds it, given to CloudWatch between two `%`. */
const patterns = Object.fromEntries([...template.matchAll(/FilterPattern: '%(.+)%'\n\s+MetricTransformations:\n\s+- \{MetricNamespace: Vega\/Account, MetricName: (\w+),/g)].map(([, source, metric]) => [metric, new RegExp(source)]));
const PAYS = "PaymentFailures", UNDONE = "LeftUndone", RUNS = "DailyRuns", LOST = "CodesLost", FULL = "MailsNearLimit";
/** What CloudWatch reads: the runtime puts console.log's text in the `message` of a JSON line (LoggingConfig, JSON). */
const asLogged = (line) => JSON.stringify({ timestamp: new Date().toISOString(), level: "INFO", requestId: randomUUID(), message: line });

const SITE_URL = "https://app.example";
const order = { plan: "plus", interval: "month", locale: "fr", terms: "eu" };
const TERMS_PAGE = `<!doctype html><article class="legal"><h1 class="legal-title">Conditions</h1>${["Objet", "Prix", "Durée", "Rétractation"].map((title, i) => `<section class="legal-section"><h2><span class="legal-num">${i + 1}</span><span class="legal-heading">${title}</span></h2><div class="legal-prose"><p>Texte ${i}</p></div></section>`).join("")}</article>`;

/** One signed-in person on a site where payments are open. `act` runs a step and gives the lines it wrote. */
async function open(env = {}) {
  const id = "acc-alarms", email = "person@example.com", signer = makeKey("k1"), logs = [], customers = new Map();
  const clock = () => Date.now() / 1000, whole = () => Math.floor(clock());
  const stripe = createStripeStandIn({ clock });
  await setUpStripe({ secretKey: KEY, accountApi: "https://account.example/", fetch: stripe.fetch, say() {} });
  const broken = { store: false, writes: false, mail: false, neon: false, erased: false, refused: null, quota: null };
  const editions = new Map();
  const answers = {
    keepTerms: ({ edition, lines }) => {
      if (!editions.has(edition)) editions.set(edition, lines);
    },
    getTerms: ({ edition }) => editions.get(edition) ?? null,
    getBilling: () => ({ hasActiveSubscription: false, hasStripeCustomer: customers.has(id) }),
    getCustomer: () => ({ customerId: customers.get(id) ?? null }),
    beginWithdrawal: ({ ids, at }) => ids.length ? { ids, at } : null,
    recordWithdrawalAmount: () => ({ matches: true }),
    saveCustomer: ({ customerId }) => customers.set(id, customerId) && {},
    recordSubscription: () => ({ language: "fr" }),
    erase: () => ({}),
  };
  const invoke = async (text) => {
    const { command, ...fields } = JSON.parse(text);
    if (broken.store || (broken.writes && command === "recordSubscription")) throw new Error("the store is down");
    if (broken.erased && command === "recordSubscription") return JSON.stringify({ ok: false, code: "ACCOUNT_ERASED" });
    return JSON.stringify({ ok: true, value: answers[command](fields) });
  };
  // A mail being sent answers 409 to whoever asks for the same one, then its own answer (resend.com/docs, idempotency keys).
  const mails = new Map();
  const resend = async (key) => {
    if (broken.mail) return new Response("{}", { status: 500 });
    if (broken.quota > 100) return new Response('{"name":"daily_quota_exceeded"}', { status: 429, headers: { "x-resend-daily-quota": "100" } });
    if (mails.get(key) === "leaving") return new Response('{"name":"concurrent_idempotent_requests"}', { status: 409 });
    if (!mails.has(key)) {
      mails.set(key, "leaving");
      await new Promise((resolve) => setTimeout(resolve, 30));
      mails.set(key, "sent");
    }
    return new Response('{"id":"m"}', { status: 200, headers: broken.quota ? { "x-resend-daily-quota": String(broken.quota) } : {} });
  };
  const stripeFetch = async (url, options) => {
    if (url.startsWith(SITE_URL)) return new Response(TERMS_PAGE);
    if (url.startsWith("https://api.resend.com/")) return resend(options.headers["idempotency-key"]);
    // What Stripe refuses for good: a payment disputed at the bank cannot be given back (docs.stripe.com/disputes).
    if (options.method === "POST" && broken.refused?.test(url)) return new Response('{"error":{"type":"invalid_request_error","code":"charge_disputed"}}', { status: 400 });
    return stripe.fetch(url, options);
  };
  const handler = createFrontFromEnv(
    {
      VEGA_NEON_AUTH_URL: AUTH_URL, VEGA_SITE_ORIGINS: SITE, VEGA_PASS_KEYS: `k1:${Buffer.alloc(32, 7).toString("base64url")}`, VEGA_PASS_KEY_CURRENT: "k1", VEGA_ACCOUNT_STORE_FUNCTION: "store",
      VEGA_STRIPE_SECRET_KEY: KEY, VEGA_STRIPE_WEBHOOK_SECRET: SECRET, VEGA_RESEND_API_KEY: "re_x", VEGA_MAIL_FROM: "Agonetic Sport <hello@app.example>", VEGA_SITE_URL: SITE_URL, ...env,
    },
    { invoke, fetchJwks: jwksServer(() => [signer]).fetch, clock: whole, stripeFetch, mailFetch: stripeFetch, neon: { deleteUser: async () => ({ ok: !broken.neon, retry: true }) }, log: (line) => logs.push(line) },
  );
  const ask = async (method, path, body) =>
    (await handler(event(method, path, { headers: { "X-Vega-Session": token(signer, { sub: id, email, iat: whole() - 10, exp: whole() + 890 }), "Content-Type": "application/json" }, ...(body && { body: typeof body === "string" ? body : JSON.stringify(body) }) }))).statusCode;
  const hook = async ({ body, signature }) => (await handler(event("POST", "/account/stripe", { headers: { "Stripe-Signature": signature }, body }))).statusCode;
  /** Neon asks for a code to be sent, as its documentation signs it. */
  const code = async ({ attempt = 1, by = signer } = {}) => {
    const at = String(Math.floor(clock() * 1000)), b64 = (text) => Buffer.from(text).toString("base64url"), head = b64('{"alg":"EdDSA","kid":"k1"}');
    const body = JSON.stringify({ event_id: randomUUID(), event_type: "send.otp", timestamp: new Date(Number(at)).toISOString(), user: { email }, event_data: { otp_code: "482913", otp_type: "email-verification" } });
    const signature = signEd25519(null, Buffer.from(`${head}.${b64(`${at}.${b64(body)}`)}`), by.privateKey).toString("base64url");
    const headers = { "Neon-Better-Auth-Signature": `${head}..${signature}`, "Neon-Better-Auth-Signature-Kid": "k1", "Neon-Better-Auth-Timestamp": at, "Neon-Better-Auth-Delivery-Attempt": String(attempt) };
    return (await handler(event("POST", "/account/auth-mail", { headers, body }))).statusCode;
  };
  const daily = () => handler({ version: "0", source: "aws.events", "detail-type": "Scheduled Event" });
  const act = async (work, expected) => {
    logs.length = 0;
    if (expected !== undefined) assert.equal(await work(), expected);
    else await work();
    return [...logs];
  };
  /** A purchase as far as Stripe: the event is still to come. */
  const pay = async (asked = order) => {
    assert.equal(await ask("POST", "/account/checkout", asked), 200);
    return stripe.pay([...stripe.kept.sessions.values()].at(-1).id, { email });
  };
  return { stripe, broken, logs, mails, ask, hook, code, daily, act, pay };
}
const count = (metric, lines) => lines.filter((line) => patterns[metric].test(asLogged(line))).length;

test("Only signed billing incidents ask for review, without customer data, duplicate refunds or access changes", async () => {
  const s = await open();
  const sub = await s.pay({ ...order, plan: "pro" });
  await s.hook(s.stripe.event("customer.subscription.created", sub));
  const ours = { vega_withdrawal: sub.id };
  s.stripe.calls.length = 0;
  for (const [type, id, metadata, expected] of [
    ["charge.dispute.created", "dp_1", {}, 1],
    ["radar.early_fraud_warning.created", "issfr_1", {}, 1],
    ["invoice.finalization_failed", "in_1", {}, 1],
    ["refund.created", "re_1", {}, 1],
    ["refund.created", "re_2", ours, 0],
    ["refund.failed", "re_2", ours, 1],
    ["refund.updated", "re_3", {}, 0],
  ]) {
    const evt = s.stripe.event(type, { id, metadata, amount: 25, customer_email: "private@example.com", reason: "secret words" });
    const lines = await s.act(() => s.hook(evt), 200);
    assert.equal(count(UNDONE, lines), expected, type);
    if (expected) {
      const line = lines.find((entry) => entry.includes("billing_review"));
      assert.ok(line.includes(type) && line.includes(id) && line.includes(JSON.parse(evt.body).id));
    }
    assert.doesNotMatch(lines.join(" "), /private@example|secret words/);
    const invalid = await s.act(() => s.hook({ ...evt, signature: "" }), 400);
    assert.equal(count(UNDONE, invalid), 0);
  }
  assert.deepEqual([s.stripe.calls.length, s.stripe.kept.refunds.size, s.stripe.kept.subscriptions.get(sub.id).status], [0, 0, "active"]);
});

test("the patterns use only what CloudWatch documents for an expression", () => {
  assert.deepEqual(Object.keys(patterns), [PAYS, UNDONE, RUNS, LOST, FULL]);
  for (const [metric, pattern] of Object.entries(patterns)) assert.match(pattern.source.replaceAll("\\/", "/"), /^[A-Za-z0-9:_#=@/;,\-^$?[\]{}|\\*+.]+$/, metric);
});

test("B1, B2, B3, B5, B7: a failure that Stripe or the person tries again counts once a request", async () => {
  const s = await open(), counted = {};
  const once = async (name, work, expected) => {
    const lines = await s.act(work, expected);
    counted[name] = count(PAYS, lines);
    assert.equal(count(UNDONE, lines), 0, name);
  };
  const sub = await s.pay();
  const created = s.stripe.event("customer.subscription.created", sub);
  await once("forged", () => s.hook({ body: created.body, signature: sign(created.body, Math.floor(Date.now() / 1000), "whsec_other") }), 400);
  s.broken.store = true;
  await once("event, store down", () => s.hook(created), 503);
  await once("payment page, store down", () => s.ask("POST", "/account/checkout", order), 503);
  await once("portal, store down", () => s.ask("POST", "/account/portal"), 503);
  await once("withdrawal, store down", () => s.ask("POST", "/account/withdrawal"), 503);
  s.broken.store = false;
  s.stripe.fail = () => true;
  await once("event, Stripe down", () => s.hook(created), 500);
  await once("payment page, Stripe down", () => s.ask("POST", "/account/checkout", order), 502);
  await once("withdrawal, Stripe down", () => s.ask("POST", "/account/withdrawal"), 502);
  s.stripe.fail = null;
  for (const price of s.stripe.kept.prices.values()) price.unit_amount += 100;
  await once("payment page, another price at Stripe", () => s.ask("POST", "/account/checkout", { ...order, plan: "pro" }), 502);
  Object.assign(s.stripe.kept.subscriptions.get(sub.id), { status: "canceled" });
  s.broken.neon = true;
  await once("identity left at Neon", () => s.ask("DELETE", "/account"), 502);
  assert.deepEqual(counted, Object.fromEntries(Object.keys(counted).map((name) => [name, 1])));
  assert.equal(Object.keys(counted).length, 10);
});

test("C1 to C4: what waits for the next morning, or for somebody, is counted", async () => {
  const waits = async (name, play) => {
    const s = await open(), sub = await s.pay({ ...order, plan: "pro" });
    const lines = await play(s, s.stripe.event("customer.subscription.created", sub));
    assert.equal(count(UNDONE, lines), 1, `${name}: ${lines.join("\n")}`);
  };
  await waits("an e-mail not sent", (s, created) => {
    s.broken.mail = true;
    return s.act(() => s.hook(created), 200);
  });
  await waits("a subscription the daily run cannot write", (s) => {
    s.broken.writes = true;
    return s.act(() => s.daily());
  });
  await waits("a withdrawal whose refund is refused", (s) => {
    s.broken.refused = /\/refunds$/;
    return s.act(() => s.ask("POST", "/account/withdrawal"), 502);
  });
  // Paid by an account deleted meanwhile: its event stops the subscription, and nobody is there to ask again.
  await waits("the refund of a deleted account", (s, created) => {
    Object.assign(s.broken, { erased: true, refused: /\/refunds$/ });
    return s.act(() => s.hook(created));
  });
  // The mail left and Stripe did not note it: it would leave again every day.
  await waits("the note of a mail that left", (s, created) => {
    s.broken.refused = /\/subscriptions\/\w+$/;
    return s.act(() => s.hook(created), 200);
  });
});

test("C5: the events of one purchase come together: one e-mail leaves and nothing is counted", async () => {
  const s = await open(), sub = await s.pay();
  const together = ["customer.subscription.created", "customer.subscription.updated", "customer.subscription.updated"].map((type) => s.stripe.event(type, sub));
  const lines = await s.act(async () => assert.deepEqual(await Promise.all(together.map(s.hook)), [200, 200, 200]));
  assert.deepEqual([...s.mails.values()], ["sent"]);
  assert.equal(count(PAYS, lines) + count(UNDONE, lines), 0, lines.join("\n"));
});

test("B6, B8: settings that close the payments count at the start; absent ones do not", async () => {
  assert.equal(count(PAYS, (await open({ VEGA_STRIPE_WEBHOOK_SECRET: "not-one" })).logs), 1);
  assert.equal(count(PAYS, (await open({ VEGA_STRIPE_SECRET_KEY: "", VEGA_STRIPE_WEBHOOK_SECRET: "", VEGA_RESEND_API_KEY: "", VEGA_MAIL_FROM: "" })).logs), 0);
});

test("B4, A6: what works, and what is refused for good reason, is not a failure", async () => {
  const s = await open();
  const lines = [];
  const quiet = async (work, expected) => lines.push(...(await s.act(work, expected)));
  let sub;
  await quiet(async () => (sub = await s.pay()));
  await quiet(() => s.hook(s.stripe.event("customer.subscription.created", sub)), 200);
  await quiet(() => s.hook(s.stripe.event("invoice.paid", { id: "in_1" })), 200);
  await quiet(() => s.daily());
  s.stripe.plan(sub.id, "vega_pro_month");
  await quiet(() => s.ask("POST", "/account/portal", { plan: "pro", interval: "year" }), 200);
  assert.ok(lines.some((line) => /^\{"stripe":"POST billing_portal/.test(line)), "Stripe refused the change, and the portal opened");
  await quiet(() => s.ask("POST", "/account/checkout", { plan: "plus" }), 400);
  await quiet(() => s.ask("GET", "/account/nothing-here"), 404);
  await quiet(() => s.ask("GET", "/account/stripe"), 404);
  assert.ok(lines.length >= 8);
  assert.deepEqual(lines.filter((line) => count(PAYS, [line]) + count(UNDONE, [line])), []);
});

test("A6, A8: nothing a visitor sends makes the front fail, which AWS would count as a 5xx", async () => {
  const s = await open(), nested = (levels) => "[".repeat(levels) + "]".repeat(levels);
  const refused = [
    ["PUT", "/account/preferences", `{"v":1,"a":${nested(5_000)}}`],
    ["PUT", "/account/preferences", `{"v":1,"a":${nested(1_000_000)}}`],
    ["PUT", "/account/preferences", '{"v":1,"a":"\\ud800"}'],
    ["PUT", "/account/preferences", "{"],
    ["POST", "/account/checkout", `{"plan":${nested(100_000)},"interval":"month","locale":"fr","terms":"eu"}`],
    ["POST", "/account/checkout", '{"plan":"__proto__","interval":"constructor","locale":"fr","terms":"toString"}'],
    ["POST", "/account/portal", nested(100_000)],
  ];
  for (const [method, path, body] of refused) assert.equal(await s.ask(method, path, body), 400, `${method} ${path} ${body.slice(0, 40)}`);
});

test("D1, D5: the daily run's last line, and nothing else, says it finished", async () => {
  const s = await open();
  const sub = await s.pay();
  assert.equal(count(RUNS, await s.act(() => s.hook(s.stripe.event("customer.subscription.created", sub)), 200)), 0);
  assert.equal(count(RUNS, await s.act(() => s.daily())), 1);
  s.stripe.fail = () => true;
  assert.equal(count(RUNS, await s.act(() => assert.rejects(s.daily()))), 0, "a run Stripe refused did not finish");
  const closed = await open({ VEGA_STRIPE_SECRET_KEY: "", VEGA_STRIPE_WEBHOOK_SECRET: "", VEGA_RESEND_API_KEY: "", VEGA_MAIL_FROM: "" });
  assert.equal(count(RUNS, await closed.act(() => closed.daily())), 0, "without payments there is no run to wait for");
});

test("F1 to F4: a code that nobody will send again counts once; one that Neon asks again, or a stranger's call, does not", async () => {
  const s = await open(), figures = (lines) => [PAYS, UNDONE, LOST, FULL].map((metric) => count(metric, lines));
  assert.deepEqual(figures(await s.act(() => s.code(), 200)), [0, 0, 0, 0]);
  s.broken.mail = true;
  assert.deepEqual(figures(await s.act(() => s.code(), 503)), [0, 0, 0, 0]);
  assert.deepEqual(figures(await s.act(() => s.code({ attempt: 3 }), 503)), [0, 0, 1, 0]);
  s.broken.mail = false;
  assert.deepEqual(figures(await s.act(() => s.code({ by: makeKey("k1") }), 400)), [0, 0, 1, 0]);
  assert.deepEqual(figures(await s.act(() => s.ask("POST", "/account/auth-mail", "{}"), 400)), [0, 0, 0, 0]);
  const closed = await open({ VEGA_RESEND_API_KEY: "" });
  assert.deepEqual(figures(await closed.act(() => closed.code(), 503)), [0, 0, 1, 0]);
});

test("G1, G2: the day's limit is told before it is reached, whichever e-mail reaches it, and its loss apart", async () => {
  const s = await open(), sub = await s.pay();
  s.broken.quota = 79;
  assert.equal(count(FULL, await s.act(() => s.code(), 200)), 0);
  s.broken.quota = 80;
  assert.equal(count(FULL, await s.act(() => s.code(), 200)), 1);
  assert.equal(count(FULL, await s.act(() => s.hook(s.stripe.event("customer.subscription.created", sub)), 200)), 1);
  s.broken.quota = 101;
  const refused = await s.act(() => s.code(), 422);
  assert.deepEqual([count(LOST, refused), count(FULL, refused)], [1, 1]);
});

test("L17: an hour of the alerts that broke counts, and an address no key opens; an hour that went well, or waits, does not", async () => {
  const held = { dueAlerts: [], owedAlerts: { mails: [], held: 2 } }, lines = [];
  const run = createAlertRun({
    store: { call: async (command) => held[command] ?? assert.fail(command) }, origin: "https://read.example.com", keyring: { current: "k1", keys: new Map([["k1", Buffer.alloc(32, 7)]]) },
    seal: { open: () => null }, mailer: { contact: "hello@app.example" }, site: SITE_URL, log: (line) => lines.push(line),
  });
  const told = async (work) => {
    lines.length = 0;
    await work();
    return count(UNDONE, lines);
  };
  assert.equal(await told(run), 0);
  held.owedAlerts = { mails: [], held: 0, unconfirmed: 2 };
  assert.equal(await told(run), 1);
  held.owedAlerts = { mails: [{ accountId: "a", sealed: "x", lang: "fr", finds: [] }], held: 0 };
  assert.equal(await told(run), 1);
  held.dueAlerts = null;
  assert.equal(await told(() => assert.rejects(run())), 1);
});
