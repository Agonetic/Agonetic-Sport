/**
 * The mailer (Resend), and the e-mails of a subscription: confirmation, end of the trial, renewal, cancellation or its
 * return, a change of plan made or to come, a payment refused.
 * `mailsOwed` reads them off the subscription alone, so the webhook and the daily run ask the same question and a mail
 * that failed is sent by the next run. What was sent is written on the subscription at Stripe (metadata), which spares
 * the base a table. Failure modes: FAILURE_MODES.md, section 14 (M1 to M11).
 */
import { button, escapeHtml, footLines, links, mailPage, paragraph, rows, under } from "../../../dashboard/shared/mail-page.js";
import { MAILS } from "./billing-texts.mjs";
import { withTimeout } from "./session.mjs";

const DAY = 86_400;
const MONTH = 30.44 * DAY;
/** Days left to change one's mind after the subscription starts. */
export const WITHDRAWAL_DAYS = 14;
/** The terms' addresses on the site, by region (the site's content/legal-regions.js). */
export const TERMS = {
  eu: "/conditions-generales-de-vente",
  uk: "/conditions-generales-de-vente/royaume-uni",
  us: "/conditions-generales-de-vente/etats-unis",
  intl: "/conditions-generales-de-vente/international",
};

const NAMED = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00a0" };
const HEADING = "\u0001";
/**
 * The lines of a terms page of the site, out of its HTML: { heading, text }. The confirmation carries the terms
 * themselves: a link to a page that can change is not a durable medium (CJEU, C-49/11). Null when this is no such page.
 * `hasSummary`: with the page's key points, which a reader of another language than the contract's gets in their own.
 */
export function termsLines(page, { hasSummary = false } = {}) {
  const article = /<article class="legal">([\s\S]*?)<\/article>/.exec(page)?.[1];
  if (!article) return null;
  const lines = article
    .replace(/<!--[\s\S]*?-->|<(svg|nav|button|script|style)\b[\s\S]*?<\/\1>/g, "")
    // The links to the other texts are the page's, not the contract's, and so is the summary at the top.
    .replace(/<a\b[^>]*"legal-sibling"[\s\S]*?<\/a>/g, "")
    .replace(/<section class="legal-facts"[\s\S]*?<\/section>/g, hasSummary ? "$&" : "")
    .replace(/\s+/g, " ")
    .replace(/<\/span><span class="legal-heading">/g, ". ")
    .replace(/<h[1-6]\b[^>]*>/g, `\n${HEADING}`)
    .replace(/<li\b[^>]*>/g, "\n- ")
    .replace(/<\/(?:th|td)>(?=<t[hd]\b)/g, " | ")
    .replace(/<\/?(?:p|h[1-6]|li|ul|ol|div|section|header|table|caption|tr)\b[^>]*>/g, "\n")
    .replace(/<[^>]+>/g, "")
    .replace(/&(?:#(\d+)|#x([\da-f]+)|(\w+));/gi, (all, decimal, hex, name) => (name ? (NAMED[name] ?? all) : String.fromCodePoint(decimal ? Number(decimal) : parseInt(hex, 16))))
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && line !== "-" && line !== HEADING)
    .map((line) => ({ heading: line.startsWith(HEADING), text: line.replace(HEADING, "").trim() }));
  return lines.filter(({ heading }) => heading).length >= 5 ? lines : null;
}

const itemOf = (sub) => sub.items.data[0];
/** The end of the period paid for, or of the trial. */
export const periodEnd = (sub) => Math.max(...sub.items.data.map((item) => item.current_period_end));
/** Cancelled, and still running until its end: Stripe says it either way. */
export const isEnding = (sub) => Boolean(sub.cancel_at_period_end) || sub.cancel_at != null;

/** A change to come that Stripe did not let us read: what depends on it waits for the next run. */
export const UNREAD = Symbol("unread");
/**
 * How a subscription stands, as a change of it is told: the price paid, the one to come, whether it ends. Null when it
 * is over or when the change to come is unread.
 */
export const stateOf = (sub, next = null) => (next === UNREAD || !["trialing", "active", "past_due"].includes(sub.status) ? null : [itemOf(sub).price.id, next?.price.id ?? "", isEnding(sub) ? "ending" : ""].join("|"));

/** What changed since `was`, an earlier state: the mail that tells it, or null. A cancellation has its own. */
function changeSince(was, sub, next) {
  const [price, planned, ending] = was.split("|");
  if (itemOf(sub).price.id !== price) return "changed";
  if (next && next.price.id !== planned) return "planned";
  return ending && !isEnding(sub) ? "resumed" : null;
}

/**
 * The mails a subscription is owed at `now` (whole seconds): [{ kind, stamp, mark }]. A stamp already written under
 * `vega_mail_<mark>` (its kind by default) was sent. `next`: the change to come, { price, at }, null or UNREAD. The
 * daily run may be a day late: each window is a day wider than what the terms promise.
 */
export function mailsOwed(sub, now, next = null) {
  const owed = [], end = periodEnd(sub), left = end - now;
  // Over for want of payment. One that the person cancelled was told when they did it.
  const over = sub.ended_at ?? sub.canceled_at;
  if (sub.status === "canceled" && sub.cancellation_details?.reason === "payment_failed" && now - over < 3 * DAY) owed.push({ kind: "ended", stamp: String(over) });
  if (["trialing", "active", "past_due"].includes(sub.status)) {
    // Sent in the hour; a fortnight of tries, for the terms it carries are owed.
    if (now - sub.start_date < WITHDRAWAL_DAYS * DAY) owed.push({ kind: "confirm", stamp: String(sub.start_date) });
    const state = stateOf(sub, next), was = sub.metadata?.vega_mail_state;
    const change = state && was ? changeSince(was, sub, next) : null;
    if (change) owed.push({ kind: change, stamp: state, mark: "state" });
    if (isEnding(sub)) owed.push({ kind: "cancelled", stamp: String(sub.canceled_at ?? sub.cancel_at ?? end) });
    else if (sub.status === "past_due") owed.push({ kind: "failed", stamp: String(end) });
    else if (left > 0 && sub.status === "trialing") {
      if (left <= 4 * DAY) owed.push({ kind: "ending", stamp: String(end) });
    } else if (left > 0 && next !== UNREAD) {
      // A year: 35 days before. A month: 7 days before the payment that closes each half year.
      const yearly = itemOf(sub).price.recurring.interval === "year";
      const months = Math.round((end - (sub.trial_end ?? sub.start_date)) / MONTH);
      if (yearly ? left <= 36 * DAY : left <= 8 * DAY && months > 0 && months % 6 === 0) owed.push({ kind: "renewal", stamp: String(end) });
    }
  }
  return owed.filter(({ kind, mark = kind, stamp }) => sub.metadata?.[`vega_mail_${mark}`] !== stamp);
}

/** The site the e-mails lead to, and read their picture from. */
export const siteOf = (env) => env.VEGA_SITE_URL || "https://app.agonetic.com";

/** The regional page linked from checkout and the confirmation. The archived edition supplies the text. */
export const termsUrl = (sub, site) => site + (TERMS[sub.metadata?.vega_terms] ?? TERMS.eu);

/** The language a subscriber bought in, one of ours. */
export const languageOf = (sub) => (Object.hasOwn(MAILS, sub.metadata?.vega_lang ?? "") ? sub.metadata.vega_lang : "fr");
/** How dates and amounts are written, where the language alone would give another country's way. */
export const LOCALES = { en: "en-GB", pt: "pt-BR" };

/**
 * One mail, written: { subject, text, html }. `terms`: termsLines() of the terms accepted, for the confirmation.
 * `next`: the change to come, { price, at }.
 */
export function writeMail(kind, sub, { site, contact, terms = [], next = null, lang = languageOf(sub) }) {
  const copy = MAILS[lang], locale = LOCALES[lang] ?? lang;
  // The renewal is paid at the price of the plan it renews into.
  const { price } = next?.price && (kind === "planned" || kind === "renewal") ? next : itemOf(sub);
  const day = (at) => new Intl.DateTimeFormat(locale, { dateStyle: "long", timeZone: "Europe/Paris" }).format(at * 1000).replace(/^1 (?=\p{L})/u, lang === "fr" ? "1er " : "1 ");
  const values = {
    plan: `Agonetic Sport ${price.metadata.vega_plan === "pro" ? "Pro" : "Plus"}`,
    price: new Intl.NumberFormat(locale, { style: "currency", currency: price.currency }).format(price.unit_amount / 100),
    every: price.recurring.interval === "year" ? copy.perYear : copy.perMonth,
    date: day(kind === "planned" ? next.at : periodEnd(sub)),
    deadline: day(sub.start_date + WITHDRAWAL_DAYS * DAY),
  };
  // A Russian date ends with a full stop of its own.
  const fill = (text) => text.replace(/\{(, [^}]+)\}/, sub.trial_end ? "$1" : "").replace(/\{(\w+)\}/g, (_, name) => values[name]).replace(/г\.\./g, "г.");
  const pays = isEnding(sub) ? [] : [sub.status === "trialing" ? copy.trial : copy.paid];
  const [subject, first] = copy[kind].map(fill);
  const more = {
    confirm: [...pays, pays.length ? copy.renews : copy.cancelled[1], copy.withdrawal],
    ending: [copy.stop],
    renewal: [copy.stop],
    cancelled: [copy.back],
    changed: pays,
    planned: [copy.back],
    resumed: pays,
    failed: [copy.card],
    ended: [copy.again],
  }[kind].map(fill);
  // Where the first sentence says all that the subject does, it is the title.
  const isTitle = kind === "confirm" || kind === "changed";
  const title = isTitle ? first.replace(/\.$/, "") : subject;
  const lines = isTitle ? more : [first, ...more];
  const account = [copy.account, `${site}/compte#abonnement`];
  const others = kind === "confirm" ? [[copy.terms, termsUrl(sub, site)], [copy.withdraw, `${site}/retractation`]] : [];
  return {
    subject,
    text: [title, ...lines, ...[account, ...others].map(([name, url]) => `${name} : ${url}`), footLines(lang, contact).join("\n"), ...(terms.length ? ["* * *"] : []), ...terms.map(({ text }) => text)].join("\n\n"),
    html: mailPage({
      lang,
      subject,
      title,
      site,
      contact,
      inner:
        // The price of a plan that goes on, or that waits to be paid.
        (kind === "cancelled" || kind === "ended" || isEnding(sub) ? "" : rows([[values.plan, `${values.price} ${values.every}`]])) +
        lines.map((line) => paragraph(line)).join("") +
        button(...account) +
        (others.length ? links(others) : "") +
        (terms.length ? under(terms.map(({ heading, text }) => `<p class="${heading ? "ink" : "soft"}" style="margin:0 0 12px;font-size:13px;line-height:1.55;color:${heading ? "#121517" : "#6b6e70"}">${heading ? `<b>${escapeHtml(text)}</b>` : escapeHtml(text)}</p>`).join("")) : ""),
    }),
  };
}

/** Resend's word when a key comes back with another text within the day: the first one has left (resend.com/docs/api-reference/errors). */
export const ALREADY_LEFT = "invalid_idempotent_request";
/** E-mails sent in the day from which each one says so: Resend's free plan stops at 100. */
export const DAILY_WARNING = 80;

/**
 * `send(to, mail, key)`: true once Resend took it; the key makes a second identical request count once. `deliver` says
 * more: { ok, status (0: no answer), name (Resend's own word for a refusal) }.
 */
export function createMailer({ apiKey, from, fetch = globalThis.fetch, timeoutMs = 4000, pauseMs = 500, log = () => {} }) {
  const contact = /([^\s<>]+@[^\s<>]+)>?$/.exec(from ?? "")?.[1];
  if (!apiKey || !contact) throw new Error("a Resend key and a sender are required");
  // Nobody reads a reply there: the e-mails say so, and give the contact.
  const sender = from.replace(contact, `noreply@${contact.split("@")[1]}`);
  const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function deliver(to, mail, key) {
    const ask = () =>
      withTimeout(timeoutMs, async (signal) => {
        const response = await fetch("https://api.resend.com/emails", {
          method: "POST",
          headers: { authorization: `Bearer ${apiKey}`, "content-type": "application/json", "idempotency-key": key },
          body: JSON.stringify({ from: sender, to: [to], ...mail }),
          redirect: "error",
          signal,
        });
        const said = await response.json().catch(() => null);
        // Given on the free plan alone (resend.com/docs/api-reference/rate-limit).
        const used = Number(response.headers.get("x-resend-daily-quota"));
        if (used >= DAILY_WARNING) log(JSON.stringify({ mail_quota: used }));
        return { status: response.status, name: said?.name, wait: Number(response.headers.get("retry-after")) };
      }).catch(() => ({ status: 0 }));
    let answer = await ask();
    // 409: this very mail is leaving, for the events of one purchase come together. Asked again, Resend gives its answer.
    for (let tries = 4; answer.status === 409 && answer.name !== ALREADY_LEFT && tries > 0; tries -= 1) {
      await pause(pauseMs);
      answer = await ask();
    }
    // More than ten requests in a second, for the whole account.
    if (answer.status === 429 && answer.name === "rate_limit_exceeded") {
      await pause(Math.min(1000, (answer.wait || 0) * 1000));
      answer = await ask();
    }
    return { ok: answer.status >= 200 && answer.status < 300, status: answer.status, name: answer.name };
  }

  return {
    /** Where people write to us. */
    contact,
    deliver,
    // A subscriber who answers all the same is read: a cancellation or a withdrawal may be written that way.
    send: async (to, mail, key) => (await deliver(to, { reply_to: contact, ...mail }, key)).ok,
  };
}

/** The mailer from the environment, or null while Resend is not connected. One of its two settings alone is an error. */
export function mailerFromEnv(env, deps = {}) {
  const missing = ["VEGA_RESEND_API_KEY", "VEGA_MAIL_FROM"].filter((name) => !env[name]);
  if (missing.length === 2) return null;
  if (missing.length) throw new Error(`missing ${missing[0]}`);
  return createMailer({ ...deps, apiKey: env.VEGA_RESEND_API_KEY, from: env.VEGA_MAIL_FROM });
}
