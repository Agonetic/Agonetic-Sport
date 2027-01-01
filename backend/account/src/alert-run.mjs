/**
 * The hourly check of everybody's alerts (the rule vega-v2-account-alerts, infra/aws/account.yaml): what each finds is
 * written, then the e-mails owed leave. No model is asked anything. It runs in the front, which alone holds the sender's key
 * and the pass keys. What does not fit in its time waits for the next hour, the alerts left alone the longest first.
 * Failure modes: FAILURE_MODES.md, section 22.
 */
import { createApi } from "../../assistant/src/tools/api.mjs";
import { createCatalogue } from "../../assistant/src/tools/scope.mjs";
import { posterPath } from "../../../dashboard/shared/alert-poster.js";
import { shownInMail, writeAlertMail } from "./alert-mails.mjs";
import { leadOf, storyOf } from "./alert-story.mjs";
import { FINDS_MAX } from "./alert-store.mjs";
import { addAges, createBirths, findsOf } from "./alert-watch.mjs";
import { ALREADY_LEFT } from "./mails.mjs";
import { StoreRefusal, StoreUnavailable } from "./store-client.mjs";

/** Of the function's 60 s: when no more alert is begun, and when no more e-mail is. */
export const CHECK_MS = 30_000;
export const MAIL_MS = 36_000;
/** For what an e-mail shows of its player, reads and picture together: past it, the e-mail leaves without. */
export const STORY_MS = 8_000;

/** The same read for all who have the same plan: a hundred alerts on Ligue 2 cost one. A read that failed is asked again. */
function shared(read, held, level) {
  return (path, params = {}) => {
    const key = JSON.stringify([level, path, Object.entries(params).filter(([, value]) => value !== undefined && value !== null).sort()]);
    if (!held.has(key)) {
      const answer = read(path, params);
      held.set(key, answer);
      answer.catch(() => held.delete(key));
    }
    return held.get(key);
  };
}

/** `origin`: the read API's; `seal`: createAddressSeal; `mailer`: createMailer, or null: nothing leaves, all stays owed. `now`: milliseconds. */
export function createAlertRun({ store, origin, keyring, seal, mailer, site, now = Date.now, log = () => {}, fetch, draw = globalThis.fetch, times = { check: CHECK_MS, mail: MAIL_MS, story: STORY_MS } }) {
  const api = createApi({ origin, keyring, clock: () => Math.floor(now() / 1000), ...(fetch && { fetch }) });
  const catalogue = createCatalogue({ now });
  const birthOf = createBirths();
  /** A write whose answer was lost is sent once more: both of ours may be. Null for an account erased meanwhile. */
  async function write(command, fields) {
    for (let last = false; ; last = true) {
      try {
        return await store.call(command, fields);
      } catch (error) {
        if (error instanceof StoreRefusal && error.code === "ACCOUNT_ERASED") return null;
        if (last || !(error instanceof StoreUnavailable)) throw error;
      }
    }
  }

  /**
   * The story of a find, with `isDrawn` and the club's `colour` once the site has drawn its picture: asked before the e-mail
   * leaves, it is ready when the e-mail is opened, and one that cannot be drawn is left out.
   */
  async function drawn(find, read) {
    const story = await storyOf(find, read);
    const path = posterPath(story);
    if (!path) return story;
    try {
      const response = await draw(site + path, { redirect: "error", signal: AbortSignal.timeout(times.story) });
      const size = (await response.arrayBuffer()).byteLength;
      if (!response.ok || !size || response.headers.get("content-type") !== "image/png") return story;
      const colour = response.headers.get("x-club-colour");
      return { ...story, isDrawn: true, colour: /^#[0-9a-f]{6}$/.test(colour ?? "") ? colour : null };
    } catch {
      return story;
    }
  }

  /** Nothing of the story once its time is up. */
  async function storyInTime(find, read) {
    let timer;
    const late = new Promise((resolve) => (timer = setTimeout(resolve, times.story, {})));
    return Promise.race([drawn(find, read), late]).finally(() => clearTimeout(timer));
  }

  async function check() {
    const started = now(), today = new Date(started).toISOString().slice(0, 10), held = new Map();
    const told = { due: 0, checked: 0, failed: 0, found: 0, mailed: 0, plain: 0, unsent: 0, unreadable: 0, held: 0 };
    const signal = AbortSignal.timeout(times.check);
    const due = await store.call("dueAlerts");
    told.due = due.length;
    for (const { accountId, alertId, level, rule } of due) {
      if (signal.aborted || now() - started > times.check) break;
      let finds = [];
      try {
        ({ finds } = await findsOf(rule, { read: shared(api.reader({ accountId, level, signal }), held, level), catalogue, today, birthOf, checking: true }));
        told.checked += 1;
      } catch {
        // Written as checked all the same: one that always fails must not stay ahead of the others.
        told.failed += 1;
      }
      // Keep each store call bounded. Even an empty or failed check must move to the back of the queue.
      for (let i = 0; i === 0 || i < finds.length; i += FINDS_MAX) {
        told.found += (await write("recordFinds", { accountId, alertId, finds: finds.slice(i, i + FINDS_MAX) }))?.added ?? 0;
      }
    }

    const { mails, held: waiting, unconfirmed } = await store.call("owedAlerts", { headersOnly: true });
    if (unconfirmed) log(JSON.stringify({ alerts: "broken", reason: "DeliveryUnconfirmed", count: unconfirmed }));
    told.held = waiting;
    for (const [i, owed] of mails.entries()) {
      const { accountId, sealed, lang } = owed;
      if (!mailer || now() - started > times.mail) {
        told.held += mails.length - i;
        break;
      }
      const to = seal.open(accountId, sealed);
      if (!to) {
        told.unreadable += 1;
        continue;
      }
      const batch = await write("reserveAlertMail", { accountId, sealed, lang });
      if (!batch) {
        told.held += 1;
        continue;
      }
      const { deliveryId, finds } = batch;
      // An interrupted send uses the same key, even if new finds arrived between attempts.
      const key = `vega-alert-${deliveryId}`;
      // Only public reads. Ages that were not required by the rule have the time of the poster and no more.
      const lead = leadOf(finds), ages = new AbortController();
      const read = shared(api.reader({ accountId, level: 1, signal: ages.signal }), held, 1);
      void addAges(shownInMail(finds, lead), { read, today, birthOf, signal: ages.signal });
      let story, ready;
      try {
        story = await storyInTime(lead, shared(api.reader({ accountId, level: 1 }), held, 1));
        ready = await write("checkAlertMail", { accountId, sealed, lang, deliveryId, size: finds.length });
      } finally {
        ages.abort();
      }
      if (!ready) {
        // A retry might already have left. Only a new, unsent reservation can be returned here.
        if (!batch.retry) await write("releaseAlertMail", { accountId, deliveryId });
        told.held += 1;
        continue;
      }
      const answer = await mailer.deliver(to, writeAlertMail({ lang, finds, story }, { site, contact: mailer.contact }), key);
      // Resend distinguishes a key already used with another body (e.g. a deleted alert) from a request still in flight.
      const alreadySent = answer.status === 409 && answer.name === ALREADY_LEFT;
      if (!answer.ok && !alreadySent) {
        // A refusal of a retry says nothing about whether the original request was accepted.
        if (!batch.retry && answer.status >= 400 && answer.status < 500 && answer.status !== 409) await write("releaseAlertMail", { accountId, deliveryId });
        told.unsent += 1;
        continue;
      }
      if (!story.isDrawn) told.plain += 1;
      await write("markMailed", { accountId, deliveryId });
      told.mailed += 1;
    }
    // Counts alone: no address, no account and nothing of what is watched.
    log(JSON.stringify({ alerts: told, ms: now() - started }));
    return told;
  }

  return async function run() {
    try {
      return await check();
    } catch (error) {
      // AWS tries again, twice. An alarm reads this line (infra/aws/account.yaml).
      log(JSON.stringify({ alerts: "broken", reason: error?.name ?? "Error" }));
      throw error;
    }
  };
}
