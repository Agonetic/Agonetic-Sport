/**
 * Creates in Stripe everything the site sells, from the grid (dashboard/shared/plan-access.js): the two products, their
 * four prices, the customer portal and the webhook. Run again, it changes only what differs. Run it with the test key
 * first, then with the live one (DEPLOYMENT.md, section 7):
 *
 *   STRIPE_SECRET_KEY=sk_test_... node backend/account/scripts/stripe-setup.mjs <account API address> [file for the webhook's secret]
 *
 * The key is read from the environment and never written; the webhook's secret, which Stripe gives once, goes to a file
 * only its owner can read, made before Stripe is asked. Tests: test/stripe.test.mjs, P1 and P2.
 */
import { closeSync, fsyncSync, openSync, rmSync, writeSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { PRICES } from "../../../dashboard/shared/plan-access.js";
import { BILLING_EVENTS, encodeForm, STRIPE_VERSION, stripeList } from "../src/stripe.mjs";
import { WEBHOOK } from "../src/front.mjs";

const NAMES = { plus: "Agonetic Sport Plus", pro: "Agonetic Sport Pro" };
export const EVENTS = BILLING_EVENTS;
const DESCRIPTION = "Agonetic Sport: subscriptions";

/**
 * { prices, webhookSecret } ; the secret is null when the webhook existed already. `say`: one line per change.
 * No `accountApi`: no webhook, for a test on one machine that Stripe cannot reach (tests/e2e/accounts/stripe-test-mode.mjs).
 */
export async function setUpStripe({ secretKey, accountApi, site = "https://app.agonetic.com", fetch = globalThis.fetch, say = console.log }) {
  if (!/^(sk|rk)_(test|live)_\w+$/.test(secretKey ?? "")) throw new Error("STRIPE_SECRET_KEY: a Stripe secret key is expected (sk_test_... or sk_live_...)");
  const origin = accountApi && new URL(accountApi).origin;
  if (origin && !origin.startsWith("https://")) throw new Error("the account API's address is https");
  async function call(method, path, params = {}) {
    const form = encodeForm(params).toString(), isRead = method === "GET";
    const response = await fetch(`https://api.stripe.com/v1/${path}${isRead && form ? `?${form}` : ""}`, {
      method,
      headers: { authorization: `Bearer ${secretKey}`, "stripe-version": STRIPE_VERSION, ...(!isRead && { "content-type": "application/x-www-form-urlencoded" }) },
      ...(!isRead && { body: form }),
    });
    const body = await response.json();
    if (!response.ok) throw new Error(`Stripe refused ${method} ${path}: ${body.error?.message ?? response.status}`);
    return body;
  }
  const list = (path, params) => stripeList(call, path, params);

  const products = await list("products", { active: true });
  const sold = [], prices = {};
  for (const [plan, amounts] of Object.entries(PRICES)) {
    let product = products.find(({ metadata }) => metadata.vega_plan === plan);
    if (!product) {
      product = await call("POST", "products", { name: NAMES[plan], metadata: { vega_plan: plan } });
      say(`product created: ${NAMES[plan]}`);
    } else if (product.name === NAMES[plan].replace("Agonetic", "Vega")) {
      product = await call("POST", `products/${product.id}`, { name: NAMES[plan] });
      say(`product renamed: ${NAMES[plan]}`);
    }
    for (const [interval, amount] of Object.entries(amounts)) {
      const key = `vega_${plan}_${interval}`;
      let [price] = await list("prices", { lookup_keys: [key], active: true });
      if (!(price?.unit_amount === amount && price.currency === "eur" && price.recurring?.interval === interval && price.tax_behavior === "inclusive" && price.metadata?.vega_plan === plan)) {
        // A price never changes at Stripe: a new one takes the name, and those who subscribed keep theirs.
        price = await call("POST", "prices", { product: product.id, currency: "eur", unit_amount: amount, recurring: { interval }, tax_behavior: "inclusive", lookup_key: key, transfer_lookup_key: true, metadata: { vega_plan: plan } });
        say(`price created: ${NAMES[plan]}, ${(amount / 100).toFixed(2)} EUR per ${interval}`);
      }
      prices[key] = price.id;
    }
    sold.push({ product: product.id, prices: Object.keys(amounts).map((interval) => prices[`vega_${plan}_${interval}`]) });
  }

  const portal = {
    default_return_url: `${site}/compte`,
    business_profile: { privacy_policy_url: `${site}/confidentialite`, terms_of_service_url: `${site}/conditions-generales-de-vente` },
    features: {
      customer_update: { enabled: true, allowed_updates: ["email", "name", "address"] },
      invoice_history: { enabled: true },
      payment_method_update: { enabled: true },
      // The reasons are not asked, yet Stripe wants two of them.
      subscription_cancel: { enabled: true, mode: "at_period_end", cancellation_reason: { enabled: false, options: ["other", "unused"] } },
      // Upgrades are immediate even from annual Plus to monthly Pro. Only downgrades and a shorter interval
      // on the same plan wait for renewal.
      subscription_update: {
        enabled: true,
        default_allowed_updates: ["price"],
        proration_behavior: "always_invoice",
        trial_update_behavior: "end_trial",
        schedule_at_period_end: { conditions: [{ type: "decreasing_item_amount" }, { type: "shortening_interval" }] },
        products: sold,
      },
    },
    metadata: { vega: "1" },
  };
  const held = (await list("billing_portal/configurations", { active: true })).find(({ metadata }) => metadata?.vega === "1");
  await call("POST", `billing_portal/configurations${held ? `/${held.id}` : ""}`, portal);
  say(`customer portal ${held ? "updated" : "created"}`);

  if (!origin) return { prices, webhookSecret: null };

  const url = origin + WEBHOOK;
  const endpoint = (await list("webhook_endpoints")).find((one) => one.url === url);
  if (endpoint) {
    const current = endpoint.enabled_events;
    const changes = {};
    if (!current.includes("*") && EVENTS.some((type) => !current.includes(type))) {
      changes.enabled_events = [...new Set([...current, ...EVENTS])];
    }
    if (endpoint.description === "Vega Sport: subscriptions") changes.description = DESCRIPTION;
    if (Object.keys(changes).length) await call("POST", `webhook_endpoints/${endpoint.id}`, changes);
    say("webhook already there: its secret is the one saved the first time");
    return { prices, webhookSecret: null };
  }
  const { secret } = await call("POST", "webhook_endpoints", { url, enabled_events: EVENTS, api_version: STRIPE_VERSION, description: DESCRIPTION });
  if (typeof secret !== "string" || !/^whsec_[A-Za-z0-9_]+$/.test(secret))
    throw new Error("Webhook created without a usable signing secret. Recover it in Stripe before using this destination.");
  say(`webhook created: ${url}`);
  return { prices, webhookSecret: secret };
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  const [accountApi, file = "stripe-webhook-secret.txt"] = process.argv.slice(2);
  try {
    if (!accountApi) throw new Error("the account API's address is missing (output FrontUrl of the stack vega-v2-account)");
    // Stripe gives the secret once: its file is made before the webhook, and only where none was. An older one holds
    // the test mode's secret, with which the site would refuse every real payment's event.
    let kept;
    try {
      kept = openSync(file, "wx", 0o600);
    } catch (error) {
      if (error.code === "EEXIST") throw new Error(`${file} already exists: store the secret it holds, delete it, then run this again. Nothing was asked of Stripe`);
      throw error;
    }
    let webhookSecret = null;
    try {
      ({ webhookSecret } = await setUpStripe({ secretKey: process.env.STRIPE_SECRET_KEY, accountApi }));
      if (webhookSecret) {
        // A short write is permitted even on an already-open file. The webhook now
        // exists. Keep the reservation on failure and never report a partial file as saved.
        try {
          // The validated signing secret is ASCII, so one byte is one character.
          for (let offset = 0; offset < webhookSecret.length;) {
            const n = writeSync(kept, webhookSecret.slice(offset));
            if (!n) throw new Error("no progress");
            offset += n;
          }
          fsyncSync(kept);
        } catch {
          throw new Error("Webhook created but the file could not be saved in full. Recover the signing secret in Stripe before using this destination.");
        }
      }
    } finally {
      closeSync(kept);
      if (!webhookSecret) rmSync(file);
    }
    if (webhookSecret) console.log(`the webhook's secret is in ${file}: put it in SSM (DEPLOYMENT.md, section 7), then delete the file`);
    console.log("done");
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
