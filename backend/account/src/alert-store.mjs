/**
 * The store's commands for the alerts (sql/014). Agon and the site make, list and delete those of one account; the hourly
 * check (alert-run.mjs) reads everybody's, writes what each found and what was sent. An alert whose account no longer has
 * the plan stays, sleeps, and wakes with it. Failure modes: FAILURE_MODES.md, section 22.
 */
import { ALERT_PLANS, ALERT_TITLE_MAX } from "../../../dashboard/shared/assistant-plans.js";
import { isRule } from "./alert-rules.mjs";
import { isName } from "./apps.mjs";

/** The e-mails of alerts in a day: for one account, and in all. Our sender gives 100, which the sign-in codes need first. */
export const MAILS_A_DAY = 3;
export const MAILS_A_DAY_IN_ALL = 30;
/** What one check of an alert may add: past it, the rule is too wide to be of use. */
export const FINDS_MAX = 100;
const DUE_MAX = 200;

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
  markMailed: { required: ["finds"], optional: [], isValid: (c) => Array.isArray(c.finds) && c.finds.length >= 1 && c.finds.length <= 1000 && c.finds.every((one) => isAlertId(one?.alertId) && isMark(one.mark)) },
  // Everybody's: for the hourly check alone, which has no account of its own.
  dueAlerts: { required: [], optional: [], keyed: true },
  owedAlerts: { required: [], optional: [], keyed: true },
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
    /**
     * The e-mails owed, one an account: { mails: [{ accountId, sealed, lang, finds: [{ alertId, title, kind, stat, mark, detail }] }], held }.
     * `held`: the accounts that wait for the day's limits, theirs or everybody's. The oldest find first, so that none waits for ever.
     */
    owedAlerts: () =>
      withRetry(async (client) => {
        const { rows } = await client.query(
          `WITH ${AWAKE}, sent AS (
             SELECT account_id, count(DISTINCT mailed_at)::int AS n FROM account.alert_finds WHERE mailed_at > now() - interval '24 hours' GROUP BY account_id)
           SELECT w.account_id, w.sealed, w.lang, coalesce(s.n, 0) AS sent, (SELECT coalesce(sum(n), 0) FROM sent)::int AS sent_in_all,
             jsonb_agg(jsonb_build_object('alertId', a.alert_id, 'title', a.title, 'rule', a.rule, 'mark', f.mark, 'detail', f.detail) ORDER BY a.created_at, a.alert_id, f.found_at, f.mark) AS finds
           FROM account.alert_finds f JOIN account.alerts a USING (account_id, alert_id) JOIN awake w USING (account_id) LEFT JOIN sent s USING (account_id)
           WHERE f.mailed_at IS NULL AND NOT f.is_known AND w.level >= $1
           GROUP BY w.account_id, w.sealed, w.lang, s.n ORDER BY min(f.found_at), w.account_id`,
          [ALERT_LEVEL],
        );
        const room = Math.max(0, MAILS_A_DAY_IN_ALL - (rows[0]?.sent_in_all ?? 0));
        const ready = rows.filter((row) => row.sent < MAILS_A_DAY).slice(0, room);
        const findOf = ({ alertId, title, rule, mark, detail }) => ({ alertId, title, kind: rule.kind, ...(rule.stat && { stat: rule.stat }), mark, detail });
        return { ok: true, value: { mails: ready.map((row) => ({ accountId: row.account_id, sealed: row.sealed, lang: row.lang, finds: row.finds.map(findOf) })), held: rows.length - ready.length } };
      }),
    /** Sent, all at one instant: an e-mail counts once in its day. */
    markMailed: (id, { finds }) =>
      transaction(id, async (client) => ({
        marked: (await client.query(
          `UPDATE account.alert_finds f SET mailed_at = now() FROM jsonb_to_recordset($2::jsonb) AS s("alertId" uuid, mark text)
           WHERE f.account_id = $1 AND f.alert_id = s."alertId" AND f.mark = s.mark AND f.mailed_at IS NULL`, [id, JSON.stringify(finds)])).rowCount,
      }), { write: true }),
  };
}

/** The alerts of one account, for its export. `sealed`: the front opens it (front.mjs). */
export async function alertsExportOf(client, id) {
  const target = (await client.query("SELECT sealed, lang FROM account.alert_targets WHERE account_id = $1", [id])).rows[0];
  const alerts = (await client.query("SELECT alert_id, title, rule, created_at, checked_at FROM account.alerts WHERE account_id = $1 ORDER BY created_at, alert_id", [id])).rows;
  const finds = Map.groupBy((await client.query("SELECT alert_id, mark, detail, is_known, found_at, mailed_at FROM account.alert_finds WHERE account_id = $1 ORDER BY found_at, mark", [id])).rows, (row) => row.alert_id);
  const iso = (value) => value?.toISOString() ?? null;
  return {
    ...(target && { sealed: target.sealed, language: target.lang }),
    list: alerts.map((a) => ({
      title: a.title,
      watches: a.rule,
      createdAt: iso(a.created_at),
      checkedAt: iso(a.checked_at),
      finds: (finds.get(a.alert_id) ?? []).map((f) => ({ mark: f.mark, ...f.detail, foundAt: iso(f.found_at), ...(f.is_known ? { wasAlreadyTrue: true } : { mailedAt: iso(f.mailed_at) }) })),
    })),
  };
}
