/**
 * The hourly check of everybody's alerts (the rule vega-v2-account-alerts, infra/aws/account.yaml): what each finds is
 * written, then the e-mails owed leave. No model is asked anything. It runs in the front, which alone holds the sender's key
 * and the pass keys. What does not fit in its time waits for the next hour, the alerts left alone the longest first.
 * Failure modes: FAILURE_MODES.md, section 22.
 */
import { createHash } from "node:crypto";
import { createApi } from "../../assistant/src/tools/api.mjs";
import { createCatalogue } from "../../assistant/src/tools/scope.mjs";
import { writeAlertMail } from "./alert-mails.mjs";
import { createBirths, findsOf } from "./alert-watch.mjs";
import { StoreRefusal, StoreUnavailable } from "./store-client.mjs";

/** Of the function's 60 s: when no more alert is begun, and when no more e-mail is. */
export const CHECK_MS = 30_000;
export const MAIL_MS = 48_000;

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
export function createAlertRun({ store, origin, keyring, seal, mailer, site, now = Date.now, log = () => {}, fetch, times = { check: CHECK_MS, mail: MAIL_MS } }) {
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

  async function check() {
    const started = now(), today = new Date(started).toISOString().slice(0, 10), held = new Map();
    const told = { due: 0, checked: 0, failed: 0, found: 0, mailed: 0, unsent: 0, unreadable: 0, held: 0 };
    const due = await store.call("dueAlerts");
    told.due = due.length;
    for (const { accountId, alertId, level, rule } of due) {
      if (now() - started > times.check) break;
      let finds = [];
      try {
        ({ finds } = await findsOf(rule, { read: shared(api.reader({ accountId, level }), held, level), catalogue, today, birthOf }));
        told.checked += 1;
      } catch {
        // Written as checked all the same: one that always fails must not stay ahead of the others.
        told.failed += 1;
      }
      told.found += (await write("recordFinds", { accountId, alertId, finds }))?.added ?? 0;
    }

    const { mails, held: waiting } = await store.call("owedAlerts");
    told.held = waiting;
    for (const [i, owed] of mails.entries()) {
      const { accountId, sealed, lang, finds } = owed;
      if (!mailer || now() - started > times.mail) {
        told.held += mails.length - i;
        break;
      }
      const to = seal.open(accountId, sealed);
      if (!to) {
        told.unreadable += 1;
        continue;
      }
      // The same finds give the same key: should the base not hear that they left, Resend sends them once.
      const key = `vega-alert-${createHash("sha256").update(JSON.stringify([accountId, lang, finds])).digest("hex").slice(0, 48)}`;
      if (!(await mailer.deliver(to, writeAlertMail({ lang, finds }, { site, contact: mailer.contact }), key)).ok) {
        told.unsent += 1;
        continue;
      }
      await write("markMailed", { accountId, finds: finds.map(({ alertId, mark }) => ({ alertId, mark })) });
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
