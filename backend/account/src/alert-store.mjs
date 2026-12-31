/**
 * The store's commands for the alerts (sql/014 and 015). Agon and the site make, list and delete those of one account; the hourly
 * check (alert-run.mjs) reads everybody's, writes what each found and what was sent. An alert whose account no longer has
 * the plan stays, sleeps, and wakes with it. Failure modes: FAILURE_MODES.md, section 22.
 */
import { createHash } from "node:crypto";
import { ALERT_PLANS, ALERT_TITLE_MAX } from "../../../dashboard/shared/assistant-plans.js";
import { isRule } from "./alert-rules.mjs";
import { isName } from "./apps.mjs";

/** The e-mails of alerts in a day: for one account, and in all. Our sender gives 100, which the sign-in codes need first. */
export const MAILS_A_DAY = 3;
export const MAILS_A_DAY_IN_ALL = 30;
/** How many finds fit in the initial rule or a single store write during an hourly check. */
export const FINDS_MAX = 100;
const DUE_MAX = 200;
/** A single message and its acknowledgement both fit the store's payload limit. */
const MAIL_MAX = 1000;

const ALERT_ID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const SEALED = /^[\w-]{1,16}(\.[\w-]{1,700}){3}$/;
const MARK = /^p_[A-Za-z0-9]{6,8}:[\w/.-]{1,60}$/;
export const isAlertId = (value) => typeof value === "string" && ALERT_ID.test(value);
const isSealed = (value) => typeof value === "string" && value.length <= 800 && SEALED.test(value);
const LANGS = ["fr", "en", "es", "pt", "de", "nl", "it", "ru"];
const isLang = (value) => LANGS.includes(value);
const isMark = (value) => typeof value === "string" && MARK.test(value);
const isFinds = (value) =>
  Array.isArray(value) && value.length <= FINDS_MAX && value.every((one) => isMark(one?.mark) && one.detail !== null && typeof one.detail === "object" && !Array.isArray(one.detail) && JSON.stringify(one.detail).length <= 1000 && !JSON.stringify(one.detail).includes("\\u0000"));

export const ALERT_COMMANDS = {
  listAlerts: { required: [], optional: [] },
  createAlert: {
    required: ["title", "rule", "sealed", "lang", "known"],
    optional: [],
    isValid: (c) => isName(c.title, ALERT_TITLE_MAX) && isRule(c.rule) && isSealed(c.sealed) && isLang(c.lang) && isFinds(c.known),
  },
  deleteAlert: { required: ["alertId"], optional: [], isValid: (c) => isAlertId(c.alertId) },
  moveAlerts: { required: ["sealed"], optional: [], isValid: (c) => isSealed(c.sealed) },
  recordFinds: { required: ["alertId", "finds"], optional: [], isValid: (c) => isAlertId(c.alertId) && isFinds(c.finds) },
  reserveAlertMail: { required: ["sealed", "lang"], optional: [], isValid: (c) => isSealed(c.sealed) && isLang(c.lang) },
  checkAlertMail: {
    required: ["sealed", "lang", "deliveryId", "size"], optional: [],
    isValid: (c) => isSealed(c.sealed) && isLang(c.lang) && isAlertId(c.deliveryId) && Number.isInteger(c.size) && c.size > 0 && c.size <= MAIL_MAX,
  },
  releaseAlertMail: { required: ["deliveryId"], optional: [], isValid: (c) => isAlertId(c.deliveryId) },
  markMailed: {
    required: [], optional: ["deliveryId", "finds"],
    isValid: (c) => c.deliveryId !== undefined ? isAlertId(c.deliveryId) && c.finds === undefined
      : Array.isArray(c.finds) && c.finds.length >= 1 && c.finds.length <= MAIL_MAX && c.finds.every((one) => isAlertId(one?.alertId) && isMark(one.mark)),
  },
  // Everybody's: for the hourly check alone, which has no account of its own.
  dueAlerts: { required: [], optional: [], keyed: true },
  owedAlerts: { required: [], optional: ["headersOnly"], keyed: true, isValid: (c) => c.headersOnly === undefined || c.headersOnly === true },
};

const PLANS = Object.keys(ALERT_PLANS).map(Number);
export const ALERT_LEVEL = Math.min(...PLANS);
const maxOf = (level) => ALERT_PLANS[level] ?? 0;
// The account's level, read once per account: the function reads its subscriptions.
const AWAKE = `awake AS MATERIALIZED (SELECT account_id, lang, sealed, account.level_of(account_id) AS level FROM account.alert_targets)`;

const LIST_SQL = `SELECT a.alert_id, a.title, a.created_at, f.found_at, f.names, coalesce(f.total, 0)::int AS total
  FROM account.alerts a LEFT JOIN LATERAL (
    SELECT max(found_at) AS found_at, count(*) AS total, (array_agg(detail->>'name' ORDER BY found_at DESC, mark))[1:3] AS names
    FROM account.alert_finds WHERE account_id = a.account_id AND alert_id = a.alert_id AND NOT is_known) f ON true
  WHERE a.account_id = $1 ORDER BY a.created_at DESC, a.alert_id`;
const alertOf = (row) => ({ id: row.alert_id, title: row.title, createdAt: row.created_at.toISOString(), found: row.total, ...(row.total && { last: { at: row.found_at.toISOString(), names: [...new Set(row.names)] } }) });

const INSERT_FINDS = `INSERT INTO account.alert_finds (account_id, alert_id, mark, detail, is_known)
  SELECT a.account_id, a.alert_id, f.mark, f.detail, $4 FROM account.alerts a, jsonb_to_recordset($3::jsonb) AS f(mark text, detail jsonb)
  WHERE a.account_id = $1 AND a.alert_id = $2 ON CONFLICT DO NOTHING`;

/** The sender remembers a key for 24 hours. Retire a delivery still in doubt without inventing a mailing date.
 * The last attempt may have succeeded right up to the end of its one-minute lease. Keep that place for a day. */
async function expireDeliveries(client) {
  const { rows: [result] } = await client.query(
    `WITH expired AS (
       UPDATE account.alert_deliveries SET mailed_at = retry_at, retry_at = NULL
       WHERE retry_at <= now() AND mailed_at <= now() - interval '24 hours' RETURNING delivery_id
     ), unresolved AS (
       UPDATE account.alert_finds f SET delivery_unconfirmed = true, delivery_id = NULL FROM expired
       WHERE f.delivery_id = expired.delivery_id RETURNING expired.delivery_id
     ) SELECT count(DISTINCT delivery_id)::int AS unconfirmed FROM unresolved`,
  );
  await client.query("DELETE FROM account.alert_deliveries WHERE retry_at IS NULL AND mailed_at <= now() - interval '24 hours'");
  return result.unconfirmed;
}

/** One day of receipts, including any e-mail in flight. A retry already has a place in both allowances.
 * Leave a full invocation before the key expires. */
async function allowance(client) {
  const { rows } = await client.query(
    `SELECT account_id, delivery_id, greatest(mailed_at, retry_at) > now() - interval '1 hour' AS recent,
       retry_at IS NOT NULL AND (retry_at > now() OR mailed_at <= now() - interval '23 hours 59 minutes') AS sending,
       retry_at <= now() AND EXISTS (SELECT 1 FROM account.alert_finds f WHERE f.delivery_id = d.delivery_id) AS retry
     FROM account.alert_deliveries d WHERE retry_at IS NOT NULL OR mailed_at > now() - interval '24 hours'`,
  );
  const byAccount = Map.groupBy(rows, (row) => row.account_id);
  let room = MAILS_A_DAY_IN_ALL - rows.length;
  return (id) => {
    const mine = byAccount.get(id) ?? [];
    if (mine.some((row) => row.sending)) return null;
    const retry = mine.find((row) => row.retry);
    if (retry) return { deliveryId: retry.delivery_id };
    if (room <= 0 || mine.length >= MAILS_A_DAY || mine.some((row) => row.recent)) return null;
    room--;
    return { deliveryId: null };
  };
}

async function batchOf(client, id, deliveryId) {
  const { rows } = await client.query(
    `SELECT f.alert_id AS "alertId", a.title, a.rule->>'kind' AS kind, a.rule->>'stat' AS stat, f.mark, f.detail
     FROM account.alert_finds f JOIN account.alerts a USING (account_id, alert_id)
     WHERE f.account_id = $1 AND f.mailed_at IS NULL AND NOT f.is_known AND NOT f.delivery_unconfirmed
       AND f.delivery_id IS NOT DISTINCT FROM $2::uuid
     ORDER BY f.found_at, a.created_at, f.alert_id, f.mark LIMIT $3`, [id, deliveryId, MAIL_MAX],
  );
  return rows.map(({ stat, ...row }) => stat ? { ...row, stat } : row);
}

/** `transaction`, `withRetry` and `Refusal` are the store's own (store.mjs). */
export function alertCommands({ transaction, withRetry, Refusal }) {
  const levelOf = async (client, id) => Math.max(1, (await client.query("SELECT account.level_of($1) AS level", [id])).rows[0].level);
  const listOf = async (client, id) => {
    const level = await levelOf(client, id);
    return { level, max: maxOf(level), alerts: (await client.query(LIST_SQL, [id])).rows.map(alertOf) };
  };

  return {
    listAlerts: (id) => transaction(id, (client) => listOf(client, id), { write: false }),
    /** One more, or the one that already watches this very thing: { alert, isNew, left }. `known`: what is already true, never sent. */
    createAlert: (id, { title, rule, sealed, lang, known }) =>
      transaction(id, async (client) => {
        const max = maxOf(await levelOf(client, id));
        if (!max) throw new Refusal("LEVEL_REQUIRED", "the plan does not open the alerts", { minimumLevel: ALERT_LEVEL });
        await client.query("INSERT INTO account.accounts (account_id) VALUES ($1) ON CONFLICT DO NOTHING", [id]);
        const { rows: [held] } = await client.query("SELECT count(*)::int AS n, (array_agg(alert_id) FILTER (WHERE rule = $2::jsonb))[1] AS same FROM account.alerts WHERE account_id = $1", [id, JSON.stringify(rule)]);
        if (!held.same && held.n >= max) throw new Refusal("ALERTS_LIMIT", "too many alerts", { max });
        await client.query("INSERT INTO account.alert_targets (account_id, sealed, lang) VALUES ($1, $2, $3) ON CONFLICT (account_id) DO UPDATE SET sealed = EXCLUDED.sealed, lang = EXCLUDED.lang, updated_at = now()", [id, sealed, lang]);
        const alertId = held.same ?? (await client.query("INSERT INTO account.alerts (account_id, title, rule) VALUES ($1, $2, $3::jsonb) RETURNING alert_id", [id, title, JSON.stringify(rule)])).rows[0].alert_id;
        if (!held.same && known.length) await client.query(INSERT_FINDS, [id, alertId, JSON.stringify(known), true]);
        const { alerts } = await listOf(client, id);
        return { alert: alerts.find((one) => one.id === alertId), isNew: !held.same, left: max - alerts.length };
      }, { write: true }),
    /** Gone, with what it found. The address goes with the last one. */
    deleteAlert: (id, { alertId }) =>
      transaction(id, async (client) => {
        const { rowCount } = await client.query("DELETE FROM account.alerts WHERE account_id = $1 AND alert_id = $2", [id, alertId]);
        await client.query("DELETE FROM account.alert_targets t WHERE t.account_id = $1 AND NOT EXISTS (SELECT 1 FROM account.alerts a WHERE a.account_id = t.account_id)", [id]);
        return { deleted: rowCount === 1 };
      }, { write: true }),
    /** The address of the session, where the account has an alert: it may have changed, or been sealed by a former key. */
    moveAlerts: (id, { sealed }) =>
      transaction(id, async (client) => ({ moved: (await client.query("UPDATE account.alert_targets SET sealed = $2, updated_at = now() WHERE account_id = $1", [id, sealed])).rowCount === 1 }), { write: true }),

    /** The alerts to check, those left alone the longest first: [{ accountId, alertId, level, rule }]. */
    dueAlerts: () =>
      withRetry(async (client) => {
        const { rows } = await client.query(`WITH ${AWAKE} SELECT a.account_id, a.alert_id, a.rule, w.level FROM account.alerts a JOIN awake w USING (account_id) WHERE w.level >= $1 ORDER BY a.checked_at NULLS FIRST, a.alert_id LIMIT $2`, [ALERT_LEVEL, DUE_MAX]);
        return { ok: true, value: rows.map((row) => ({ accountId: row.account_id, alertId: row.alert_id, level: row.level, rule: row.rule })) };
      }),
    /** What a check found: { added }. An alert deleted meanwhile takes nothing. */
    recordFinds: (id, { alertId, finds }) =>
      transaction(id, async (client) => {
        await client.query("UPDATE account.alerts SET checked_at = now() WHERE account_id = $1 AND alert_id = $2", [id, alertId]);
        return { added: finds.length ? (await client.query(INSERT_FINDS, [id, alertId, JSON.stringify(finds), false])).rowCount : 0 };
      }, { write: true }),
    /** Oldest find first. The hourly run asks only for headers, so 30 large messages never cross in one invocation. */
    owedAlerts: (_, { headersOnly }) =>
      withRetry(async (client) => {
        const unconfirmed = await expireDeliveries(client);
        const { rows } = await client.query(
          `WITH ${AWAKE} SELECT w.account_id, w.sealed, w.lang
           FROM account.alert_finds f JOIN awake w USING (account_id)
           WHERE f.mailed_at IS NULL AND NOT f.is_known AND NOT f.delivery_unconfirmed AND w.level >= $1
           GROUP BY w.account_id, w.sealed, w.lang ORDER BY min(f.found_at), w.account_id`, [ALERT_LEVEL],
        );
        const placeFor = await allowance(client), mails = [];
        for (const { account_id: accountId, sealed, lang } of rows) {
          const place = placeFor(accountId);
          if (!place) continue;
          mails.push({ accountId, sealed, lang, ...(!headersOnly && { finds: await batchOf(client, accountId, place.deliveryId) }) });
        }
        return { ok: true, value: { mails, held: rows.length - mails.length, ...(unconfirmed && { unconfirmed }) } };
      }),
    /** Lock only while reserving the sender's allowance. Never hold a transaction over the network call. */
    reserveAlertMail: (id, { sealed, lang }) =>
      transaction(id, async (client) => {
        const target = await client.query(
          "SELECT 1 FROM account.alert_targets WHERE account_id = $1 AND sealed = $2 AND lang = $3 AND account.level_of(account_id) >= $4",
          [id, sealed, lang, ALERT_LEVEL],
        );
        if (!target.rowCount) return null;
        await client.query("SELECT pg_advisory_xact_lock(38, 15)");
        const place = (await allowance(client))(id);
        if (!place) return null;
        const finds = await batchOf(client, id, place.deliveryId);
        if (!finds.length) return null;
        // A front invocation lives for 60 s at most. A later one retries the exact same batch if no answer came.
        if (place.deliveryId) {
          await client.query("UPDATE account.alert_deliveries SET retry_at = now() + interval '1 minute' WHERE account_id = $1 AND delivery_id = $2", [id, place.deliveryId]);
          return { ...place, finds, retry: true };
        }
        // The same finds get the same key even after a definite refusal released the slot. Keep it through a
        // partial deletion too, without retaining any address, name, or copy of the deleted alert.
        const items = JSON.stringify(finds.map(({ alertId, mark }) => ({ alertId, mark })));
        const key = createHash("sha256").update(items).digest("hex").slice(0, 32);
        const { rows: [receipt] } = await client.query(
          "INSERT INTO account.alert_deliveries (account_id, delivery_id, retry_at) VALUES ($1, $2, now() + interval '1 minute') RETURNING delivery_id", [id, key],
        );
        await client.query(
          `UPDATE account.alert_finds f SET delivery_id = $3 FROM jsonb_to_recordset($2::jsonb) AS s("alertId" uuid, mark text)
           WHERE f.account_id = $1 AND f.alert_id = s."alertId" AND f.mark = s.mark`,
          [id, items, receipt.delivery_id],
        );
        return { deliveryId: receipt.delivery_id, finds };
      }, { write: true }),
    /** Drawing the poster can take seconds. The account, recipient, plan and every alert must still be there. */
    checkAlertMail: (id, { sealed, lang, deliveryId, size }) =>
      transaction(id, async (client) => {
        const { rowCount } = await client.query(
          `SELECT 1 FROM account.alert_targets WHERE account_id = $1 AND sealed = $2 AND lang = $3
           AND account.level_of(account_id) >= $4
           AND (SELECT count(*) FROM account.alert_finds WHERE account_id = $1 AND delivery_id = $5) = $6`,
          [id, sealed, lang, ALERT_LEVEL, deliveryId, size],
        );
        return rowCount === 1;
      }, { write: false }),
    /** A definite refusal gives back the place and detaches the finds. */
    releaseAlertMail: (id, { deliveryId }) =>
      transaction(id, async (client) => {
        await client.query("DELETE FROM account.alert_deliveries WHERE account_id = $1 AND delivery_id = $2 AND retry_at IS NOT NULL", [id, deliveryId]);
      }, { write: true }),
    markMailed: (id, { deliveryId, finds }) =>
      transaction(id, async (client) => {
        if (deliveryId) {
          const { rowCount } = await client.query(
            `WITH sent AS (
               UPDATE account.alert_deliveries SET mailed_at = now(), retry_at = NULL
               WHERE account_id = $1 AND delivery_id = $2 AND retry_at IS NOT NULL RETURNING mailed_at)
             UPDATE account.alert_finds f SET mailed_at = sent.mailed_at, delivery_id = NULL FROM sent
             WHERE f.account_id = $1 AND f.delivery_id = $2`, [id, deliveryId],
          );
          return { marked: rowCount };
        }
        // The previous front may still be running during the rollout.
        const { rowCount } = await client.query(
          `UPDATE account.alert_finds f SET mailed_at = now() FROM jsonb_to_recordset($2::jsonb) AS s("alertId" uuid, mark text)
           WHERE f.account_id = $1 AND f.alert_id = s."alertId" AND f.mark = s.mark AND f.mailed_at IS NULL
             AND NOT f.is_known AND NOT f.delivery_unconfirmed AND f.delivery_id IS NULL`,
          [id, JSON.stringify(finds)],
        );
        if (rowCount) await client.query("INSERT INTO account.alert_deliveries (account_id) VALUES ($1)", [id]);
        return { marked: rowCount };
      }, { write: true }),
  };
}

/** The alerts of one account, for its export. `sealed`: the front opens it (front.mjs). */
export async function alertsExportOf(client, id) {
  const target = (await client.query("SELECT sealed, lang FROM account.alert_targets WHERE account_id = $1", [id])).rows[0];
  const alerts = (await client.query("SELECT alert_id, title, rule, created_at, checked_at FROM account.alerts WHERE account_id = $1 ORDER BY created_at, alert_id", [id])).rows;
  const finds = Map.groupBy((await client.query("SELECT alert_id, mark, detail, is_known, found_at, mailed_at, delivery_unconfirmed FROM account.alert_finds WHERE account_id = $1 ORDER BY found_at, mark", [id])).rows, (row) => row.alert_id);
  const iso = (value) => value?.toISOString() ?? null;
  return {
    ...(target && { sealed: target.sealed, language: target.lang }),
    list: alerts.map((a) => ({
      title: a.title,
      watches: a.rule,
      createdAt: iso(a.created_at),
      checkedAt: iso(a.checked_at),
      finds: (finds.get(a.alert_id) ?? []).map((f) => ({
        mark: f.mark, ...f.detail, foundAt: iso(f.found_at), ...(f.is_known ? { wasAlreadyTrue: true } : { mailedAt: iso(f.mailed_at) }),
        ...(f.delivery_unconfirmed && { deliveryUnconfirmed: true }),
      })),
    })),
  };
}
