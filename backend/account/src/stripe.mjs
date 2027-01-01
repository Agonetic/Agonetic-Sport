/**
 * Stripe, for what Agonetic asks of it: the payment page, the customer portal, the webhook, a withdrawal and the daily
 * e-mails. `createStripeBilling` is the `billing` provider of front.mjs. Stripe's API over fetch, without its library:
 * a dozen requests, their version pinned. Failure modes: FAILURE_MODES.md, section 14.
 *
 * What a plan is lives on the prices (metadata `vega_plan`, lookup key `vega_<plan>_<interval>`), written by
 * scripts/stripe-setup.mjs; what they cost and open, in dashboard/shared/plan-access.js. The account id is on the
 * customer, and on the subscription should the customer be deleted (metadata `vega_account`). Card, address, e-mail and
 * invoices stay at Stripe.
 */
import { createHash, createHmac, timingSafeEqual } from "node:crypto";
import { LEVELS, PRICES, TRIAL_DAYS } from "../../../dashboard/shared/plan-access.js";
import { CONSENT, LANGUAGES } from "./billing-texts.mjs";
import { isEnding, languageOf, mailerFromEnv, mailsOwed, periodEnd, siteOf, stateOf, TERMS, termsLines, termsUrl, UNREAD, WITHDRAWAL_DAYS, writeMail } from "./mails.mjs";
import { withTimeout } from "./session.mjs";
import { StoreRefusal, StoreUnavailable } from "./store-client.mjs";

export const STRIPE_VERSION = "2026-12-16.endive";
const INVOICE_EVENTS = new Set(["invoice.paid", "invoice.payment_failed", "invoice.payment_action_required"]);
const REVIEW_EVENTS = new Set([
  "charge.dispute.created", "radar.early_fraud_warning.created", "invoice.finalization_failed", "refund.created", "refund.failed",
]);
/** One list for initial setup and upgrades of the existing destination. */
export const BILLING_EVENTS = [
  "checkout.session.completed", "customer.subscription.created", "customer.subscription.updated",
  "customer.subscription.deleted", "customer.subscription.paused", "customer.subscription.resumed",
  ...INVOICE_EVENTS, ...REVIEW_EVENTS,
];

/** Current and older invoice formats, with an expanded subscription or just its id. One-off invoices have neither. */
function subscriptionId(type, object) {
  let ref;
  if (type?.startsWith("customer.subscription.")) ref = object;
  else if (type === "checkout.session.completed") ref = object?.subscription;
  else if (INVOICE_EVENTS.has(type)) ref = object?.parent?.subscription_details?.subscription ?? object?.subscription;
  const id = typeof ref === "string" ? ref : ref?.id;
  return typeof id === "string" && /^sub_\w+$/.test(id) ? id : null;
}

const API = "https://api.stripe.com/v1/";
const DAY = 86_400;
// Hash the actual confirmation lines, including translated summaries. jsonb can reorder an object's keys.
const editionOf = (lines) => createHash("sha256").update(JSON.stringify(lines, ["heading", "text"])).digest("hex");
/** A signature older than this is refused: a captured event cannot be sent again later. */
export const TOLERANCE = 300;
/** Statuses that hold a contract. `incomplete` is a first payment never finished: Stripe drops it in a day. */
const HELD = new Set(["trialing", "active", "past_due", "unpaid", "paused"]);
/** Those that open a plan and still take money. */
const PAYING = new Set(["trialing", "active", "past_due"]);
/** Those that wait for a payment: refused, given up, or without a card to ask. */
const OWING = new Set(["past_due", "unpaid", "paused"]);
/** Days added to the 14: a period that ends on a weekend or a holiday runs to the next working day. */
const GRACE_DAYS = 3;
/** Days a plan that renews stays open past its period, while Stripe's news of the renewal is late. */
const LATE_DAYS = 2;
/** 1 Jan 2027: in the United Kingdom, 14 days run again from the end of a trial and from each yearly renewal. */
const UK_RENEWALS = 1_798_761_600;
const GONE = "resource_missing";
/** What Stripe would refuse again (docs.stripe.com/api/errors): 409, 424 and 429 only ask for another try. */
const isRefusal = ({ status }) => status >= 400 && status < 500 && ![409, 424, 429].includes(status);

/** A refusal that has its own answer (`code` of front.mjs), or a failure of Stripe (`status` 0: no answer). */
export class BillingError extends Error {
  constructor(code, { status = 0, stripeCode } = {}) {
    super(code);
    this.code = code;
    this.status = status;
    this.stripeCode = stripeCode;
  }
}

/** Stripe's form encoding: `{ a: [{ b: 1 }] }` is `a[0][b]=1`; undefined is left out. */
export function encodeForm(value, prefix = "", out = new URLSearchParams()) {
  for (const [key, held] of Object.entries(value)) {
    const name = prefix ? `${prefix}[${key}]` : key;
    if (held === undefined || held === null) continue;
    if (typeof held === "object") encodeForm(held, name, out);
    else out.append(name, String(held));
  }
  return out;
}

/** Whether `header` (Stripe-Signature) signs the raw bytes `raw`, now. */
export function isSigned(raw, header, secret, now) {
  const parts = String(header ?? "").split(",").map((part) => part.trim().split("="));
  const at = parts.find(([name]) => name === "t")?.[1];
  if (!/^\d{1,12}$/.test(at ?? "") || Math.abs(now - Number(at)) > TOLERANCE) return false;
  const expected = createHmac("sha256", secret).update(`${at}.`).update(raw).digest();
  return parts.some(([name, value]) => name === "v1" && /^[a-f0-9]{64}$/.test(value ?? "") && timingSafeEqual(Buffer.from(value, "hex"), expected));
}

/**
 * What the unused days of an invoice are worth, in cents: each line's share still to come, never the free days. Below
 * zero for a change that gave more back than it charged: the invoices of a subscription are added up, then rounded.
 */
export function unusedPart(invoice, now) {
  return invoice.lines.data.reduce((sum, { amount, period }) => {
    const length = period.end - period.start;
    return sum + (length > 0 ? amount * Math.min(1, Math.max(0, (period.end - now) / length)) : 0);
  }, 0);
}

/** Whether the contract can still be withdrawn from at `now`. */
export function canWithdraw(sub, now) {
  const starts = [sub.start_date];
  if (sub.metadata?.vega_terms === "uk") {
    if (sub.trial_end) starts.push(sub.trial_end);
    for (const { price, current_period_start: start } of sub.items.data) if (price.recurring.interval === "year") starts.push(start);
  }
  return starts.some((start, i) => start <= now && now <= start + (WITHDRAWAL_DAYS + GRACE_DAYS) * DAY && (i === 0 || start >= UK_RENEWALS));
}

/** Complete a provider list before using it for registration, billing or refunds. */
export async function stripeList(call, path, params) {
  const rows = [], seen = new Set();
  let after;
  for (;;) {
    const page = await call("GET", path, { limit: 100, ...params, starting_after: after });
    rows.push(...page.data);
    if (!page.has_more) return rows;
    after = page.data.at(-1)?.id;
    if (!after || seen.has(after)) throw new BillingError("PAYMENTS_FAILED");
    seen.add(after);
  }
}

/** Provisioning and checkout must agree on the amount and billing cadence. */
export function matchesOffer(price, plan, interval) {
  return price?.unit_amount === PRICES[plan][interval] && price.currency === "eur" && price.recurring?.interval === interval &&
    price.recurring.interval_count === 1 && price.tax_behavior !== "exclusive" && price.metadata?.vega_plan === plan;
}

export function createStripeBilling({ secretKey, webhookSecret, store, mailer, site, fetch = globalThis.fetch, timeoutMs = 4000, clock = () => Date.now() / 1000, log = () => {} }) {
  if (!/^(sk|rk)_(test|live)_\w+$/.test(secretKey ?? "")) throw new Error("not a Stripe secret key");
  if (!/^whsec_\w+$/.test(webhookSecret ?? "")) throw new Error("not a Stripe webhook secret");
  const isTest = /^.k_test_/.test(secretKey);
  const now = () => Math.floor(clock());

  async function call(method, path, params = {}, key) {
    const form = encodeForm(params).toString();
    const isRead = method === "GET";
    let status = 0, body = null;
    try {
      [status, body] = await withTimeout(timeoutMs, async (signal) => {
        const response = await fetch(`${API}${path}${isRead && form ? `?${form}` : ""}`, {
          method,
          headers: {
            authorization: `Bearer ${secretKey}`,
            "stripe-version": STRIPE_VERSION,
            ...(!isRead && { "content-type": "application/x-www-form-urlencoded" }),
            ...(key && { "idempotency-key": key }),
          },
          ...(!isRead && { body: form }),
          redirect: "error",
          signal,
        });
        return [response.status, await response.json()];
      });
    } catch {}
    if (status === 200 && body) return body;
    const { code, type, param } = body?.error ?? {};
    // Stripe's own words stay out: they may quote a key or an address.
    if (code !== GONE) log(JSON.stringify({ stripe: `${method} ${path.split("/").slice(0, 2).join("/").replace(/\/\w+_\w+$/, "")}`, status, code: code ?? type ?? null, param: param ?? null }));
    throw new BillingError("PAYMENTS_FAILED", { status, stripeCode: code });
  }
  const list = (path, params) => stripeList(call, path, params);
  /** Nothing, for a customer Stripe does not know: made in the other mode. */
  const noneIfGone = (error) => {
    if (error.stripeCode === GONE) return [];
    throw error;
  };

  /** Every subscription of a customer, the last one begun first. */
  const subscriptionsOf = async (customer) => (await list("subscriptions", { customer, status: "all", expand: ["data.customer"] }).catch(noneIfGone)).sort((a, b) => b.start_date - a.start_date);
  const openPages = (customer) => list("checkout/sessions", { customer, status: "open" }).catch(noneIfGone);
  const closePage = ({ id }) => call("POST", `checkout/sessions/${id}/expire`);
  /** Closes the open payment pages: always before the subscriptions are read, so that one paid meanwhile is among them. */
  const closePages = async (customer) => void (await Promise.all((await openPages(customer)).map(closePage)));

  /**
   * The account's customer at Stripe, made at its first payment, under the address the person signs in with: the
   * receipts and our e-mails go there. One known to the other mode, or erased, is replaced.
   */
  async function customerOf(accountId, locale, email) {
    const { customerId } = await store.call("getCustomer", { accountId });
    const speak = (id, more) => call("POST", `customers/${id}`, { preferred_locales: [locale], ...more });
    if (customerId) {
      try {
        const held = await speak(customerId);
        // An address changed in the portal stays the person's choice.
        if (!held.email && email) await speak(customerId, { email });
        return held.id;
      } catch (error) {
        if (error.stripeCode !== GONE) throw error;
      }
    }
    const mark = email ? `-${createHash("sha256").update(email).digest("hex").slice(0, 16)}` : "";
    const { id } = await call("POST", "customers", { email, metadata: { vega_account: accountId } }, `vega-customer-${accountId}-${customerId ?? "first"}${mark}`);
    await store.call("saveCustomer", { accountId, customerId: id });
    await speak(id);
    return id;
  }

  /** Whether this address already had a subscription under another account: the trial is offered once to a person. */
  async function hadTrial(email, customer) {
    if (!email) return false;
    const others = (await list("customers", { email })).filter(({ id, metadata }) => id !== customer && metadata?.vega_account);
    for (let i = 0; i < others.length; i += 10) {
      const held = await Promise.all(others.slice(i, i + 10).map(({ id }) => subscriptionsOf(id).catch(() => [])));
      if (held.some((subs) => subs.length > 0)) return true;
    }
    return false;
  }

  async function checkoutHistory(customer, page) {
    const held = await subscriptionsOf(customer);
    const live = held.find(({ status }) => HELD.has(status));
    if (!live) return held;
    if (page) await closePage(page).catch(() => {});
    await refresh(live.id);
    throw new BillingError("ALREADY_SUBSCRIBED");
  }

  async function priceOf(plan, interval) {
    const [price] = await list("prices", { lookup_keys: [`vega_${plan}_${interval}`], active: true });
    if (matchesOffer(price, plan, interval)) return price.id;
    // The site shows one amount and Stripe would charge another: nothing is sold until they agree.
    log(JSON.stringify({ stripe: "price", key: `vega_${plan}_${interval}`, code: price ? "price_mismatch" : "price_missing" }));
    throw new BillingError("PAYMENTS_FAILED");
  }

  /** The change asked for the end of the period: { price, at }, null when there is none, UNREAD when Stripe did not say. */
  async function nextOf(sub) {
    const id = sub.schedule?.id ?? sub.schedule;
    if (!id) return null;
    try {
      const { phases } = await call("GET", `subscription_schedules/${id}`, { expand: ["phases.items.price"] });
      const phase = phases.find(({ start_date }) => start_date > now());
      const price = phase?.items[0]?.price;
      return price && price.id !== sub.items.data[0].price.id ? { price, at: phase.start_date } : null;
    } catch {
      return UNREAD;
    }
  }

  function refundProblem(refund, subscription) {
    if (refund.status === "succeeded" || refund.status === "pending") return null;
    log(JSON.stringify({ alert: "billing_review", type: "withdrawal_refund", object: refund.id, subscription }));
    return new BillingError("PAYMENTS_FAILED");
  }

  /**
   * The refunds of a payment: those that stand, and `ours`, made for this withdrawal, whatever became of them. `problem`:
   * one of ours failed after its acceptance. A repeat must not promise it again, or pay it out twice.
   */
  async function refundsOf(payment, subscription) {
    const all = await list("refunds", { payment_intent: payment });
    const ours = all.filter(({ metadata }) => metadata?.vega_withdrawal === subscription);
    const [problem = null] = ours.map((refund) => refundProblem(refund, subscription)).filter(Boolean);
    return { refunds: all.filter(({ status }) => status !== "failed" && status !== "canceled"), ours, problem };
  }

  /**
   * Annual Plus to monthly Pro can leave a negative invoice. Stripe carries that difference forward
   * on the customer, separate from the payment. Only convert credit traced to this subscription's
   * prorations. A later debit consumes it first, even if an unrelated credit has since arrived.
   */
  function changeCredit(sub, invoices) {
    const customer = sub.customer.id, currency = sub.currency;
    const eligible = invoices.filter((i) => i.customer === customer && i.currency === currency &&
      i.billing_reason === "subscription_update" && i.total < 0 && i.ending_balance < i.starting_balance &&
      i.lines.data.some((line) => line.amount < 0 && (line.parent?.subscription_item_details?.proration ?? line.proration)));
    if (!eligible.length) return null;
    const path = `customers/${customer}/balance_transactions`;
    const review = () => log(JSON.stringify({ alert: "billing_review", type: "withdrawal_credit", object: sub.id }));
    async function read() {
      const expected = new Map(eligible.map((i) => [i.id, Math.min(-i.total, i.starting_balance - i.ending_balance)]));
      const rows = await list(path);
      let available = 0, converted = 0, balance = 0, unexpectedDebit = false;
      for (const row of rows.reverse()) {
        if (row.currency !== currency || row.customer !== customer) continue;
        balance = row.ending_balance;
        if (row.type === "adjustment" && row.metadata?.vega_withdrawal === sub.id) {
          converted += row.amount;
          // Other credits can hide a shortfall even when Stripe's balance never goes positive.
          if (row.amount > 0 && (balance > 0 || row.amount > available)) unexpectedDebit = true;
        }
        if (row.type === "applied_to_invoice" && row.amount < 0 && expected.has(row.invoice)) {
          available += Math.min(-row.amount, expected.get(row.invoice));
          expected.delete(row.invoice);
        } else if (row.amount > 0) available -= row.amount;
        available = Math.max(0, Math.min(available, -balance));
      }
      // Incomplete or ambiguous history must be checked before promising a refund.
      if (expected.size || !Number.isSafeInteger(available)) throw new BillingError("PAYMENTS_FAILED");
      return { available, converted, balance, unexpectedDebit };
    }
    const adjust = (amount, suffix) => call("POST", path, { amount, currency, metadata: { vega_withdrawal: sub.id } }, `vega-credit-${sub.id}-${suffix}`);
    return {
      review,
      async remaining() {
        try {
          return (await read()).available;
        } catch (error) {
          review();
          throw error;
        }
      },
      // Offset the credit only after returning it to the original payment. A lost reply can
      // be recovered from the ledger even after the Stripe idempotency key has expired.
      async offset(amount) {
        try {
          const current = await read();
          if (current.converted === amount) {
            if (current.unexpectedDebit) {
              await adjust(-amount, "reverse");
              review();
            }
            return;
          }
          if (current.converted !== 0 || current.available < amount) return review();
          const change = await adjust(amount, "refund");
          // A different invoice may have used credit between the read and the write. Never leave
          // the customer with a debit in that case. Undo this adjustment only.
          if (change.ending_balance !== current.balance + amount) {
            await adjust(-amount, "reverse");
            review();
          }
        } catch (error) {
          review();
          throw error;
        }
      },
    };
  }

  /** Whether one of these bills was made after `at`, or paid after it. */
  const isBilledSince = (bills, at) => bills.some(({ created, status_transitions }) => (status_transitions?.paid_at ?? created) > at);

  /**
   * The unused days that the card did not pay, `left` cents: an older credit of the customer did. They go back to the
   * balance, once, and only what the balance is seen to have paid: a discount, or a credit note, is no credit. False: a
   * person sees to it. So it is for a contract already stopped, which pays nothing more by itself, for one billed again
   * since its credit went back, and for a bill never settled: it keeps the credit it took until somebody voids it
   * (billing/customer/balance).
   */
  async function restoreCredit(sub, bills, left) {
    const paid = bills.filter(({ status }) => status === "paid");
    const gaps = new Map(paid.filter(({ total, amount_paid }) => total > amount_paid).map(({ id, total, amount_paid }) => [id, total - amount_paid]));
    const amount = Math.min(left, [...gaps.values()].reduce((sum, gap) => sum + gap, 0));
    let isBack = amount <= 0;
    if (!isBack) {
      const path = `customers/${sub.customer.id}/balance_transactions`;
      try {
        const rows = (await list(path)).filter(({ currency }) => currency === sub.currency);
        const before = rows.find(({ metadata }) => metadata?.vega_restored === sub.id);
        // A checkout debit names its session, not the invoice. The same customer can buy twice
        // within minutes. Only that session's first invoice can have spent the balance this way.
        const atCheckout = paid.some(({ id, lines }) => gaps.has(id) && lines.data.some(({ period }) => period.start === sub.start_date));
        const pages = atCheckout && !before ? await list("checkout/sessions", { customer: sub.customer.id, status: "complete" }) : [];
        const page = pages.find(({ subscription }) => subscription === sub.id);
        const isOurs = ({ invoice, checkout_session, type, created }) => invoice ? gaps.has(invoice) :
          page && checkout_session === page.id && created >= page.created && /^checkout_session_subscription_payment/.test(type);
        const spent = rows.filter(isOurs).reduce((sum, row) => sum + row.amount, 0);
        isBack = before ? !isBilledSince(paid, before.created) : sub.status !== "canceled" && spent >= amount;
        if (isBack && !before) await call("POST", path, { amount: -amount, currency: sub.currency, metadata: { vega_restored: sub.id } }, `vega-credit-${sub.id}-restore`);
      } catch (error) {
        // An error of Stripe's own is kept under the key for a day (error-low-level): to ask again would only keep the
        // subscription renewing. A person looks whether the credit went back.
        if (!isRefusal(error) && !(error.status >= 500)) throw error;
        isBack = false;
      }
    }
    if (isBack && !bills.some(({ status, total, amount_due }) => (status === "open" || status === "uncollectible") && total > amount_due)) return true;
    log(JSON.stringify({ alert: "billing_review", type: "withdrawal_credit", object: sub.id }));
    return false;
  }

  /** Stops a subscription at once, for good. The answer may be all that was lost: read again before it is a failure. */
  async function stop({ id, schedule }, reason) {
    // One held by a schedule cannot be stopped as the others are. Not released, it is the cancellation that fails.
    if (schedule) await call("POST", `subscription_schedules/${schedule.id ?? schedule}/release`).catch(() => {});
    const comment = `${reason} ${new Date(now() * 1000).toISOString()}`;
    await call("DELETE", `subscriptions/${id}`, { prorate: false, invoice_now: false, cancellation_details: { comment } }).catch(async (error) => {
      if ((await call("GET", `subscriptions/${id}`)).status !== "canceled") throw error;
    });
  }

  /**
   * Stops a subscription at once and gives back what was not used: { refunded, paid }, in cents. Asked again after a
   * try that stopped halfway, it pays what that try owed, not a day less, and nothing twice. `refusal`: Stripe said no
   * to a refund (a payment disputed at the bank), or the bank has sent one back since, or an older credit could not be
   * put back, or Stripe has billed it again since that try. It stops all the same, and a person sees to the money.
   */
  async function settle(sub, reason, requestedAt = now(), accountId) {
    const history = await list("invoices", { subscription: sub.id, expand: ["data.payments"] });
    // Keep every proration covering this period, including the original charge. A renewal
    // starts a new refund window. A retry still belongs to the day of the declaration.
    const start = Math.min(requestedAt, sub.items.data[0].current_period_start);
    const unsettled = (status) => status === "open" || status === "uncollectible";
    const bills = history.filter(({ status, total, amount_paid, payments: made, lines }) => {
      if (status !== "paid" && !unsettled(status)) return true;
      // An expanded list can be truncated. Do not cancel against a partial
      // receipt, or attribute a split payment to one of its cards.
      if (!Number.isSafeInteger(total) || !Number.isSafeInteger(amount_paid) || amount_paid < 0 || !Array.isArray(lines?.data) || !lines.data.length || lines.has_more || made?.has_more
          || lines.data.some(({ amount, period }) => !Number.isSafeInteger(amount) || !Number.isSafeInteger(period?.start)
            || !Number.isSafeInteger(period?.end) || period.end < period.start))
        throw new BillingError("PAYMENTS_FAILED");
      return lines.data.some(({ period }) => period.end > start);
    });
    const invoices = bills.filter(({ status }) => status === "paid").sort((a, b) => b.created - a.created);
    if (!invoices.length && reason === "withdrawal") {
      // A refused renewal can follow a paid period or a free trial. Even that trial leaves
      // a zero-value paid invoice. Without both records the history may be incomplete.
      if (!history.some(({ status }) => status === "paid") || !bills.some(({ status }) => unsettled(status)))
        throw new BillingError("PAYMENTS_FAILED");
    }
    const payments = [];
    let refusal = null;
    for (const { id, amount_paid, payments: made } of invoices) {
      if (amount_paid <= 0) continue;
      const settled = made?.data.filter(({ status }) => status === "paid") ?? [];
      const intent = settled[0]?.payment;
      if (settled.length !== 1 || intent?.type !== "payment_intent" || !intent.payment_intent)
        throw new BillingError("PAYMENTS_FAILED");
      const payment = intent.payment_intent, { refunds, ours, problem } = await refundsOf(payment, sub.id);
      refusal ??= problem;
      payments.push({ invoice: id, payment, left: amount_paid, refunds, ours });
    }
    const paid = payments.reduce((sum, { left }) => sum + left, 0);
    // One the bank sent back still tells what the first try owed.
    const before = payments.flatMap(({ refunds }) => refunds), ours = payments.flatMap((payment) => payment.ours);
    const total = (refunds) => refunds.reduce((sum, { amount }) => sum + amount, 0);
    let refunded = total(before);
    const unused = Math.max(0, Math.ceil(invoices.reduce((sum, invoice) => sum + unusedPart(invoice, requestedAt), 0) - 1e-9));
    const ordinary = Math.min(paid, unused);
    const ledger = changeCredit(sub, invoices);
    const credit = ours.length ? Number(ours[0].metadata.vega_credit ?? 0)
      : Math.min(paid - ordinary, (await ledger?.remaining()) ?? 0);
    const due = ours.length ? Number(ours[0].metadata.vega_due ?? refunded) : ordinary + credit;
    if (!Number.isSafeInteger(due) || due < 0 || due > paid || !Number.isSafeInteger(credit) || credit < 0 || credit > due)
      throw new BillingError("PAYMENTS_FAILED");
    const obligation = { accountId, customerId: sub.customer.id, subscriptionId: sub.id, currency: sub.currency, paid, due };
    let isStale = false;
    if (accountId) {
      const confirmed = await store.call("recordWithdrawalAmount", obligation), last = Math.max(0, ...ours.map(({ created }) => created));
      // Billed again between two tries (a renewal, the end of the trial, a change of plan), or charged at last: the sums
      // of the first one no longer hold. To wait for them would leave the subscription renewing, so it stops, and a
      // person settles what came since.
      isStale = confirmed?.matches ? last > 0 && isBilledSince(invoices, last) : isBilledSince(bills, requestedAt);
      if (confirmed?.refused || (!confirmed?.matches && !isStale)) throw new BillingError("PAYMENTS_FAILED");
      if (isStale) {
        log(JSON.stringify({ alert: "billing_review", type: "withdrawal_refund", object: sub.id, subscription: sub.id }));
        refusal ??= new BillingError("PAYMENTS_FAILED");
      }
    }
    let owed = refusal ? 0 : Math.max(0, due - refunded);
    // A canceled contract has already been processed. Verify each refund
    // at its source, even on a later retry after a provider rejection.
    if (sub.status === "canceled" && owed > 0) throw new BillingError("PAYMENTS_FAILED");
    let pending = before.some((refund) => refund.status !== "succeeded");
    for (const { invoice, payment, left, refunds } of payments) {
      const amount = Math.min(owed, left - total(refunds));
      if (amount <= 0) continue;
      try {
        const metadata = { vega_withdrawal: sub.id, vega_due: due, ...(credit > 0 && { vega_credit: credit }) };
        const refund = await call("POST", "refunds", { payment_intent: payment, amount, metadata }, `vega-withdrawal-${invoice}-${due}`);
        refusal = refundProblem(refund, sub.id);
        if (refusal) break;
        if (refund.status === "pending") pending = true;
      } catch (error) {
        if (!isRefusal(error)) throw error;
        refusal = error;
        break;
      }
      owed -= amount;
      refunded += amount;
    }
    if (credit > 0 && !refusal && !owed && ledger) {
      if (pending) ledger.review();
      else {
        try {
          await ledger.offset(credit);
        } catch (error) {
          // The card refund has succeeded. An adjustment refused for good needs manual review,
          // but must not keep the subscription renewing. For a transient error a retry resumes it.
          if (!isRefusal(error)) throw error;
        }
      }
    }
    if (!isStale && !(await restoreCredit(sub, bills, unused - paid))) refusal ??= new BillingError("PAYMENTS_FAILED");
    // A refused request can leave no refund at Stripe and cancellation
    // can fail too. Keep its disposition before attempting the cancellation.
    // If the store is down, still stop renewal and leave Stripe the note.
    try {
      if (accountId && refusal) await store.call("recordWithdrawalAmount", { ...obligation, refused: true });
    } finally {
      if (sub.status !== "canceled") await stop(sub, refusal ? `refund refused, ${reason}` : reason);
    }
    if (pending || owed > 0) refusal ??= new BillingError("PAYMENTS_FAILED");
    return { refunded, paid, refusal };
  }

  const levelOf = (price) => LEVELS[price.metadata?.vega_plan] ?? 0;
  /** The account of a subscription: on its customer or, once the customer is deleted (only its id is left), on itself. */
  const accountOf = ({ customer, metadata }) => customer?.metadata?.vega_account ?? (customer?.deleted ? metadata?.vega_account : undefined);
  /**
   * Writes a subscription, just read from Stripe, on its account. False: superseded, foreign or already erased. One
   * that still renews on a deleted account is stopped, for nobody could cancel it any more; a period begun within the
   * days of a withdrawal is given back, an older one is not.
   */
  async function record(sub, readAt, next) {
    const accountId = accountOf(sub);
    if (!accountId) return false;
    const level = Math.max(...sub.items.data.map(({ price }) => levelOf(price)));
    if (!(level >= LEVELS.plus)) throw new Error("a subscription to no known plan");
    const { price } = sub.items.data[0], end = periodEnd(sub);
    // A test card costs nothing: what it buys on a real site lasts a day, from the purchase.
    const last = isTest ? sub.start_date + DAY : Infinity;
    const isLateAllowed = PAYING.has(sub.status) && !isEnding(sub);
    try {
      const { written, language } = await store.call("recordSubscription", {
        accountId,
        customerId: sub.customer.id,
        subscription: {
          id: sub.id,
          level,
          status: sub.status,
          // Stopped before its term (a withdrawal, a payment that never came): the day it stopped, not the day it would have.
          periodEnd: Math.min(end, last, sub.ended_at ?? Infinity),
          accessUntil: Math.min(end + (isLateAllowed ? LATE_DAYS * DAY : 0), last),
          isEnding: isEnding(sub),
          amount: price.unit_amount,
          interval: price.recurring.interval,
          ...(next === UNREAD && { isNextUnread: true }),
          ...(next?.price && levelOf(next.price) >= LEVELS.plus && { next: { level: levelOf(next.price), amount: next.price.unit_amount, interval: next.price.recurring.interval } }),
          readAt,
        },
      });
      if (written === false) return false;
      // The e-mails speak the language chosen on the site since, not the one of the day of the order.
      if (LANGUAGES.includes(language)) sub.metadata = { ...sub.metadata, vega_lang: language };
    } catch (error) {
      if (!(error instanceof StoreRefusal && error.code === "ACCOUNT_ERASED")) throw error;
      if (HELD.has(sub.status) && !isEnding(sub)) {
        const isRecent = now() - sub.items.data[0].current_period_start <= (WITHDRAWAL_DAYS + GRACE_DAYS) * DAY;
        let refunded = 0, refusal = null;
        if (isRecent) ({ refunded, refusal } = await settle(sub, "account deleted"));
        else await stop(sub, "account deleted");
        log(JSON.stringify({ alert: "a deleted account still paid: stopped", subscription: sub.id, refunded, ...(refusal && { refund: "refused" }) }));
      }
      return false;
    }
    return true;
  }
  /** Reads a subscription and writes it: the event only says which one, so their order does not matter. */
  async function refresh(id) {
    const readAt = clock();
    const sub = await call("GET", `subscriptions/${id}`, { expand: ["customer"] });
    const next = await nextOf(sub);
    return { sub, next, isOurs: await record(sub, readAt, next) };
  }

  /** The terms as the site shows them now: lines, or null. */
  async function publishedTerms(sub) {
    const lang = languageOf(sub);
    return withTimeout(timeoutMs, async (signal) => {
      const response = await fetch(termsUrl(sub, site), { headers: { accept: "text/html", "accept-language": lang }, signal });
      return response.ok ? termsLines(await response.text(), { hasSummary: lang !== "fr" }) : null;
    }).catch(() => null);
  }

  async function confirmationTerms(sub, note) {
    const edition = sub.metadata?.vega_edition ?? sub.metadata?.vega_mail_terms;
    if (edition === "unavailable") return null;
    const saved = edition && await store.call("getTerms", { edition }).catch(() => null);
    // The daily run can still send during a store outage, but never with a different edition.
    const lines = saved ?? await publishedTerms(sub);
    if (!lines) return null;
    const current = editionOf(lines);
    if (edition) return current === edition ? lines : null;
    // Older orders have no checkout edition. Keep the first copy used for delivery distinct from one recorded at purchase.
    await store.call("keepTerms", { edition: current, lines }).catch((error) => {
      if (!(error instanceof StoreUnavailable)) throw error;
    });
    await note({ vega_mail_terms: current });
    return lines;
  }

  /** Sends what a subscription is owed. A failure is left to the daily run. */
  async function sendOwed(sub, next) {
    const to = sub.customer?.email;
    if (!to) return 0;
    const note = (metadata) => call("POST", `subscriptions/${sub.id}`, { metadata });
    const owed = mailsOwed(sub, now(), next), state = stateOf(sub, next);
    // How the subscription stands, noted when no mail has to tell it: seen for the first time, or told by another mail.
    let silent = state !== null && state !== sub.metadata?.vega_mail_state && !owed.some(({ mark }) => mark === "state") ? { vega_mail_state: state } : null;
    let sent = 0;
    for (const { kind, mark = kind, stamp } of owed) {
      const terms = kind === "confirm" ? await confirmationTerms(sub, note) : [];
      // Two days of tries for a confirmation with its terms; then their address alone, rather than no confirmation.
      const isLast = now() - sub.start_date > 2 * DAY;
      if (!terms) log(JSON.stringify({ alert: "the terms could not be read", subscription: sub.id, terms: termsUrl(sub, site), sent: isLast }));
      const isSent = (terms || isLast) && (await mailer.send(to, writeMail(kind, sub, { site, contact: mailer.contact, terms: terms ?? [], next }), `${sub.id}-${kind}-${stamp}`));
      if (!isSent) {
        log(JSON.stringify({ mail: kind, subscription: sub.id, code: "not_sent" }));
        continue;
      }
      await note({ ...silent, [`vega_mail_${mark}`]: stamp });
      silent = null;
      sent += 1;
    }
    if (silent) await note(silent);
    return sent;
  }

  return {
    /** The payment page: { url, hasTrial }. The site compares `hasTrial` with what it showed. */
    async checkout({ accountId, email = null, plan, interval, locale, terms }) {
      const metadata = { vega_account: accountId, vega_lang: locale, vega_terms: terms };
      const [customer, price, lines] = await Promise.all([customerOf(accountId, locale, email), priceOf(plan, interval), publishedTerms({ metadata })]);
      // Pin the edition before handing out a payment page. A page missing now cannot be identified by a later read.
      metadata.vega_edition = lines ? editionOf(lines) : "unavailable";
      if (lines) await store.call("keepTerms", { edition: metadata.vega_edition, lines });
      // Two tabs would be two subscriptions.
      await closePages(customer);
      const held = await checkoutHistory(customer);
      // An address that cannot be looked up does not cost the purchase.
      const hasTrial = plan === "plus" && TRIAL_DAYS > 0 && held.length === 0 && !(await hadTrial(email, customer).catch(() => false));
      // Checkout list responses contain session metadata, not the line items
      // or subscription terms. Include everything the caller consented to.
      const offer = JSON.stringify([price, plan, interval, locale, terms, hasTrial ? TRIAL_DAYS : 0, metadata.vega_edition]);
      const mine = await call("POST", "checkout/sessions", {
        mode: "subscription",
        metadata: { vega_offer: offer },
        customer,
        locale,
        line_items: [{ price, quantity: 1 }],
        success_url: `${site}/offres?paiement=ok`,
        cancel_url: `${site}/offres?offre=${plan}&periode=${interval}`,
        expires_at: now() + 1860,
        payment_method_collection: "always",
        // The price stays the one of the site and of the terms, in euros.
        adaptive_pricing: { enabled: false },
        consent_collection: { terms_of_service: "required" },
        custom_text: { terms_of_service_acceptance: { message: CONSENT[locale].replace("{url}", site + TERMS[terms]) } },
        subscription_data: { metadata, ...(hasTrial && { trial_period_days: TRIAL_DAYS }) },
      });
      // Two orders at the same instant did not see each other above: only equivalent orders can share the last page.
      const [last = mine, ...others] = (await openPages(customer).catch(() => [])).sort((a, b) => b.created - a.created || (a.id < b.id ? 1 : -1));
      await Promise.all(others.map((page) => closePage(page).catch(() => {})));
      // A competing page paid during creation has disappeared from the open list.
      await checkoutHistory(customer, last);
      if (last.id !== mine.id && last.metadata?.vega_offer !== offer) throw new BillingError("CHECKOUT_SUPERSEDED");
      return { url: last.url, hasTrial };
    },

    /** The customer portal: { url }. With `order` ({ plan, interval }), on the page that confirms this change. */
    async portal({ accountId, order = null }) {
      const { customerId: customer } = await store.call("getCustomer", { accountId });
      const back = `${site}/compte#abonnement`;
      const ours = (await list("billing_portal/configurations", { active: true })).find(({ metadata }) => metadata?.vega === "1");
      const open = (flow) => call("POST", "billing_portal/sessions", { customer, return_url: back, configuration: ours?.id, ...(flow && { flow_data: flow }) });
      if (!order) return open();
      try {
        const [price, held] = await Promise.all([priceOf(order.plan, order.interval), subscriptionsOf(customer)]);
        const live = held.find(({ status }) => PAYING.has(status));
        const [item, ...others] = live?.items.data ?? [];
        if (!item || others.length || item.price.id === price) return await open();
        return await open({
          type: "subscription_update_confirm",
          subscription_update_confirm: { subscription: live.id, items: [{ id: item.id, price, quantity: 1 }] },
          after_completion: { type: "redirect", redirect: { return_url: back } },
        });
      } catch {
        // A change Stripe does not take as it stands (a payment late, a change already planned): its page says why.
        return open();
      }
    },

    /** The account's subscriptions read again at Stripe and written: for a news that is late. */
    async sync({ accountId }) {
      const { customerId } = await store.call("getCustomer", { accountId });
      if (!customerId) return;
      const readAt = clock();
      for (const [index, sub] of (await subscriptionsOf(customerId)).entries()) {
        // Limit writes for old cancellations without hiding a contract that still runs.
        if (index < 5 || HELD.has(sub.status)) await record(sub, readAt, await nextOf(sub));
      }
    },

    /**
     * Before an account is deleted: nothing may take money after it. { isPaying: true }: a subscription still renews,
     * and the person cancels it first. Open payment pages are closed, and a subscription that waits for a payment is
     * stopped, cancelled or not: Stripe would go on trying the card.
     */
    async leave({ accountId }) {
      const { customerId: customer } = await store.call("getCustomer", { accountId });
      if (!customer) return { isPaying: false };
      await closePages(customer);
      const readAt = clock(), all = await subscriptionsOf(customer);
      const paying = all.filter((sub) => HELD.has(sub.status) && !OWING.has(sub.status) && !isEnding(sub));
      if (paying.length) {
        for (const { id } of paying) await refresh(id);
        return { isPaying: true };
      }
      // Each is written as it stands: an event may be late, and the base keeps an account whose plan it believes to renew.
      for (const sub of all) {
        if (!OWING.has(sub.status)) await record(sub, readAt).catch(() => {});
        else {
          await stop(sub, "account deleted");
          await refresh(sub.id);
        }
      }
      return { isPaying: false };
    },

    /** One event: { ok } (false: not signed by Stripe). A throw asks Stripe to send it again. */
    async webhook({ raw, signature }) {
      if (!isSigned(raw, signature, webhookSecret, now())) return { ok: false };
      const { id: event, type, data } = JSON.parse(raw.toString("utf8"));
      const object = data?.object;
      // Partial refunds and warnings are not cancellations. Alert on manual refunds and on failures of any refund,
      // including our own withdrawals. Keep only the references needed to find the incident in Stripe.
      if (REVIEW_EVENTS.has(type)) {
        if (type !== "refund.created" || !object?.metadata?.vega_withdrawal) {
          log(JSON.stringify({ alert: "billing_review", event, type, object: object?.id }));
        }
        return { ok: true };
      }
      const id = subscriptionId(type, object);
      if (!id) return { ok: true };
      let found;
      try {
        found = await refresh(id);
      } catch (error) {
        if (error.stripeCode === GONE) return { ok: true };
        throw error;
      }
      // The access is written; a mail that fails must not have Stripe send everything again.
      if (found.isOurs) await sendOwed(found.sub, found.next).catch(() => {});
      return { ok: true };
    },

    /**
     * The right to withdraw (14 days): what was not used is refunded, then the subscription stops at once. Two that run
     * side by side are both left: the statement does not say which one. A refund refused throws, once all is stopped.
     * { outcome: "done", refunded, paid, currency, again } (`again`: it was done before, nothing new) |
     * { outcome: "late" } (with these sums if another one was in time) | { outcome: "none" }.
     */
    async withdraw({ accountId }) {
      const { customerId } = await store.call("getCustomer", { accountId });
      if (!customerId) return { outcome: "none" };
      const at = now(), all = await subscriptionsOf(customerId);
      const held = all.filter(({ status }) => HELD.has(status));
      const ids = held.filter((one) => canWithdraw(one, at)).map((sub) => sub.id);
      const statement = await store.call("beginWithdrawal", { accountId, customerId, ids, at });
      if (!statement) {
        if (held.length) return { outcome: "late" };
        // Before statements were recorded, a lone cancelled subscription is
        // unambiguous. Never guess which of several contracts were in a batch.
        if (!/^withdrawal /.test(all[0]?.cancellation_details?.comment ?? "")) return { outcome: "none" };
        if (all.length !== 1) throw new BillingError("PAYMENTS_FAILED");
        const [last] = all;
        const one = await settle(last, "withdrawal", last.canceled_at);
        if (one.refusal) throw one.refusal;
        return { outcome: "done", paid: one.paid, refunded: one.refunded, currency: last.currency, again: true };
      }
      // A newer contract bought after this declaration is a different request.
      if (!ids.length && held.some((sub) => sub.start_date > statement.at)) return { outcome: "late" };
      const members = statement.ids.map((id) => all.find((sub) => sub.id === id));
      if (members.some((sub) => !sub || sub.currency !== members[0].currency)) throw new BillingError("PAYMENTS_FAILED");
      const again = members.every((sub) => sub.status === "canceled");
      let refunded = 0, paid = 0, refusal = null, refusedBefore = false;
      for (const sub of members) {
        if (statement.refused?.includes(sub.id) || /^refund refused, withdrawal /.test(sub.cancellation_details?.comment ?? "")) {
          if (sub.status !== "canceled") {
            await stop(sub, "refund refused, withdrawal");
            await refresh(sub.id).catch(() => {});
          }
          refusedBefore = true;
          continue; // R9: a permanent refusal stays with support. Do not retry the charge.
        }
        try {
          const one = await settle(sub, "withdrawal", statement.at, accountId);
          refunded += one.refunded;
          paid += one.paid;
          refusal ??= one.refusal;
        } catch (error) {
          // This contract waits for the next try; the other one does not wait for it.
          refusal ??= error;
          continue;
        }
        if (sub.status !== "canceled") await refresh(sub.id).catch(() => {});
      }
      if (refusal) throw refusal;
      if (refusedBefore) return { outcome: "none", unresolved: true };
      const sums = { refunded, paid, currency: members[0].currency };
      if (held.some((sub) => !statement.ids.includes(sub.id))) return { outcome: "late", ...sums };
      return { outcome: "done", ...sums, ...(again && { again: true }) };
    },

    /**
     * Once a day: the mails due, and each subscription written again, should an event have been lost. The cancelled ones
     * are asked for by name, those whose period is not over: the base would keep their plan open until then.
     */
    async daily() {
      let after, sent = 0, read = 0, unwritten = 0;
      for (const which of [{}, { status: "canceled", current_period_end: { gt: now() } }]) do {
        const readAt = clock();
        const page = await call("GET", "subscriptions", { limit: 100, starting_after: after, expand: ["data.customer"], ...which });
        const look = async (sub) => {
          const next = await nextOf(sub);
          const isOurs = await record(sub, readAt, next).catch((error) => {
            unwritten += 1;
            // Only a storage outage permits delivery without a confirmed write (M2).
            return error instanceof StoreUnavailable;
          });
          if (!isOurs) return;
          const count = await sendOwed(sub, next).catch(() => 0);
          sent += count;
        };
        read += page.data.length;
        const ours = page.data.filter(accountOf);
        // A few at a time: the store has eight copies, shared with everybody's requests.
        for (let i = 0; i < ours.length; i += 4) await Promise.all(ours.slice(i, i + 4).map(look));
        after = page.has_more ? page.data.at(-1).id : null;
      } while (after);
      log(JSON.stringify({ daily: "subscriptions", read, sent, unwritten }));
      return { read, sent };
    },
  };
}

/**
 * The provider from the environment, or null while Stripe is not connected. Half a configuration is an error: a payment
 * needs its e-mails, though Resend's two settings may stand alone (the sign-in e-mails, auth-mails.mjs).
 */
export function stripeFromEnv(env, { store, ...deps }) {
  const stripe = ["VEGA_STRIPE_SECRET_KEY", "VEGA_STRIPE_WEBHOOK_SECRET"];
  if (!stripe.some((name) => env[name])) return null;
  const missing = [...stripe, "VEGA_RESEND_API_KEY", "VEGA_MAIL_FROM"].filter((name) => !env[name]);
  if (missing.length) throw new Error(`missing ${missing.join(", ")}`);
  return createStripeBilling({
    ...deps,
    store,
    secretKey: env.VEGA_STRIPE_SECRET_KEY,
    webhookSecret: env.VEGA_STRIPE_WEBHOOK_SECRET,
    mailer: mailerFromEnv(env, { ...(deps.fetch && { fetch: deps.fetch }), ...(deps.log && { log: deps.log }) }),
    site: siteOf(env),
  });
}
