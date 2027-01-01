/**
 * The store's commands for the assistant and the MCP server (sql/006, 008, 010 and 017): how much of its week an account has used, its
 * personal keys, its calls and what they gave it. The applications it let in are apps.mjs. The quotas are dashboard/shared/assistant-plans.js; this file is the only one that counts.
 * Counting and allowing are one transaction under the account's lock, so two questions sent together never both take
 * what is left. Failure modes: FAILURE_MODES.md, section 18.
 */
import { timingSafeEqual } from "node:crypto";
import { APP_COMMANDS, appCommands, appsOf, isClientId, isName } from "./apps.mjs";
import { ASSISTANT_LEVEL, ASSISTANT_PLANS, KEY_NAME_MAX, MCP_KEYS_MAX, MCP_LEVEL, MCP_PLANS, MCP_RECORDS, QUESTION_HELD, RECORD_MARKS, REFUNDS_PER_DAY } from "../../../dashboard/shared/assistant-plans.js";

const KEY_ID = /^[a-f0-9]{12}$/;
const HASH = /^[a-f0-9]{64}$/;
const ATTEMPT = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const count = (value, most = 1e9) => Number.isSafeInteger(value) && value >= 0 && value <= most;
export const isKeyName = (value) => isName(value, KEY_NAME_MAX);

/** Each command's fields and the check of their values. `keyed`: the account is the key's, not the caller's word. */
export const ASSISTANT_COMMANDS = {
  getAssistant: { required: [], optional: [] },
  askQuestion: { required: [], optional: [] },
  closeQuestion: {
    required: ["attemptId", "isRefunded", "usage", "cost"],
    optional: [],
    isValid: (c) => typeof c.attemptId === "string" && ATTEMPT.test(c.attemptId) && typeof c.isRefunded === "boolean" && count(c.cost) && ["input", "cached", "output"].every((key) => count(c.usage?.[key])),
  },
  listMcpKeys: { required: [], optional: [] },
  createMcpKey: { required: ["keyId", "secretHash", "name"], optional: [], isValid: (c) => KEY_ID.test(c.keyId) && HASH.test(c.secretHash) && isKeyName(c.name) },
  revokeMcpKey: { required: ["keyId"], optional: [], isValid: (c) => KEY_ID.test(c.keyId) },
  ...APP_COMMANDS,
  useMcp: { required: ["clientId", "calls"], optional: [], isValid: (c) => isClientId(c.clientId) && count(c.calls, 100) },
  useMcpKey: { required: ["keyId", "secretHash", "calls"], optional: [], keyed: true, isValid: (c) => KEY_ID.test(c.keyId) && HASH.test(c.secretHash) && count(c.calls, 100) },
  countRecords: { required: ["marks"], optional: [], isValid: (c) => Array.isArray(c.marks) && c.marks.length > 0 && c.marks.length <= RECORD_MARKS && c.marks.every((mark) => count(mark, RECORD_MARKS - 1)) },
};

const TODAY = "(statement_timestamp() AT TIME ZONE 'UTC')::date";
const MONDAY = "date_trunc('week', statement_timestamp() AT TIME ZONE 'UTC')::date";
const USED_SQL = `SELECT account.level_of($1, statement_timestamp()) AS level, ${TODAY}::text AS today, (${MONDAY} + 7)::text AS resets_on,
  ((SELECT coalesce(sum(cost), 0) FROM account.assistant_usage WHERE account_id = $1 AND day >= ${MONDAY})
   + ${QUESTION_HELD} * (SELECT count(*) FROM account.assistant_attempts WHERE account_id = $1 AND day >= ${MONDAY} AND refunded IS NULL))::float8 AS cost`;
const CALLS_SQL = `SELECT account.level_of($1) AS level,
  coalesce(sum(calls) FILTER (WHERE hour = date_trunc('hour', now(), 'UTC')), 0)::int AS hour,
  coalesce(sum(calls), 0)::int AS month
  FROM account.mcp_usage WHERE account_id = $1 AND hour >= date_trunc('month', now(), 'UTC')`;
const MONTH = "date_trunc('month', statement_timestamp() AT TIME ZONE 'UTC')::date";
const RECORDS_SQL = `SELECT greatest(1, account.level_of($1)) AS level,
  coalesce(bit_count(bit_or(seen) FILTER (WHERE day = ${TODAY})), 0)::int AS day, coalesce(bit_count(bit_or(seen)), 0)::int AS month
  FROM account.mcp_records WHERE account_id = $1 AND day >= ${MONTH}`;
const SEEN_SQL = `WITH past AS (DELETE FROM account.mcp_records WHERE account_id = $1 AND day < ${MONTH})
  INSERT INTO account.mcp_records AS r (account_id, day, seen) VALUES ($1, ${TODAY}, $2::bit(${RECORD_MARKS}))
  ON CONFLICT (account_id, day) DO UPDATE SET seen = r.seen | EXCLUDED.seen WHERE r.seen | EXCLUDED.seen <> r.seen`;
const KEYS_SQL = "SELECT key_id, name, created_at, last_used_on::text AS last_used_on FROM account.mcp_keys WHERE account_id = $1 ORDER BY created_at, key_id";

/** The favourites a question carries, by kind: identifier's letter and how many. The site keeps thousands (FAILURE_MODES.md, section 18). */
const FAVORITES = { clubs: ["t", 5], nations: ["t", 3], players: ["p", 10] };
const FAVORITE_NAME_MAX = 60;
/** The site's lists of favourites as { kind, id, name }, each once, in their order; the site owns their shape, so what does not read is left out. */
export function favoritesOf(lists) {
  const kept = new Map(Object.keys(FAVORITES).map((kind) => [kind, new Map()]));
  for (const list of Array.isArray(lists) ? lists : [])
    for (const entry of Array.isArray(list?.entries) ? list.entries : []) {
      const [letter, most] = (Object.hasOwn(FAVORITES, entry?.kind) && FAVORITES[entry.kind]) || [];
      if (!letter || typeof entry.id !== "string" || !/^[a-z]_[A-Za-z0-9]{6,8}$/.test(entry.id) || entry.id[0] !== letter) continue;
      const name = typeof entry.name === "string" ? [...entry.name.replace(/[\p{C}\s]+/gu, " ").trim()].slice(0, FAVORITE_NAME_MAX).join("") : "";
      const held = kept.get(entry.kind);
      if (name && held.size < most && !held.has(entry.id)) held.set(entry.id, name);
    }
  return [...kept].flatMap(([kind, held]) => [...held].map(([id, name]) => ({ kind, id, name })));
}

/** How many records took that many places, several sharing one (linear counting): within 5 % at the limits of MCP_RECORDS. */
export const recordsOf = (places) => (places >= RECORD_MARKS ? Infinity : Math.round(-RECORD_MARKS * Math.log1p(-places / RECORD_MARKS)));

/** What is left of each limit of a plan. */
const leftOf = (plan, used) => Object.fromEntries(Object.entries(plan ?? {}).map(([limit, most]) => [limit, Math.max(0, most - used[limit])]));
/** The share of a plan's week that is used, 0 to 100: under 100 while a question may still be asked. Null without a plan. */
const shareOf = (plan, cost) => (plan ? Math.min(100, cost && Math.max(1, Math.floor((100 * cost) / plan.week))) : null);
const keyOf = (row) => ({ id: row.key_id, name: row.name, createdAt: row.created_at.toISOString(), lastUsedOn: row.last_used_on });

/** `transaction`, `withRetry`, `refuse` and `Refusal` are the store's own (store.mjs). */
export function assistantCommands({ transaction, withRetry, refuse, Refusal }) {
  // Somebody who signed up from a plugin has an account at the issuer and may never have opened the site.
  const ensure = (client, id) => client.query("INSERT INTO account.accounts (account_id) VALUES ($1) ON CONFLICT DO NOTHING", [id]);

  async function weekOf(client, id) {
    const row = (await client.query(USED_SQL, [id])).rows[0];
    const level = Math.max(1, row.level);
    return { level, plan: ASSISTANT_PLANS[level], cost: row.cost, today: row.today, resetsOn: row.resets_on };
  }
  async function callsOf(client, id) {
    const used = (await client.query(CALLS_SQL, [id])).rows[0];
    const level = Math.max(1, used.level);
    const plan = MCP_PLANS[level];
    return { level, plan, left: leftOf(plan, used) };
  }

  /** Refuses an account that was given all the records of its plan, today or this month. */
  async function checkRecords(client, id) {
    const { level, ...places } = (await client.query(RECORDS_SQL, [id])).rows[0];
    const plan = MCP_RECORDS[level] ?? {};
    const records = ["month", "day"].find((limit) => !(recordsOf(places[limit]) < plan[limit]));
    if (records) throw new Refusal("RECORDS_REACHED", "no record left", { records, limit: plan[records] ?? 0 });
  }

  /** `calls` tool calls counted for a verified account, by a key or an application of its own, or refused; 0 only asks whether they open the server. */
  const use = (id, calls, { keyId = null, clientId = null }) =>
    transaction(id, async (client) => {
      if (clientId && !(await client.query("SELECT 1 FROM account.mcp_apps WHERE account_id = $1 AND client_id = $2", [id, clientId])).rowCount) throw new Refusal("APP_UNKNOWN", "the account did not let this application in");
      const { level, plan, left } = await callsOf(client, id);
      if (!plan) throw new Refusal("LEVEL_REQUIRED", "the plan does not open the MCP server", { minimumLevel: MCP_LEVEL });
      const scope = Object.keys(plan).find((limit) => left[limit] < calls);
      if (scope) throw new Refusal("QUOTA_REACHED", "no call left", { scope, limit: plan[scope] });
      if (calls) {
        await checkRecords(client, id);
        await client.query(
          "INSERT INTO account.mcp_usage AS u (account_id, hour, calls) VALUES ($1, date_trunc('hour', now(), 'UTC'), $2) ON CONFLICT (account_id, hour) DO UPDATE SET calls = u.calls + EXCLUDED.calls",
          [id, calls],
        );
        if (keyId) await client.query(`UPDATE account.mcp_keys SET last_used_on = ${TODAY} WHERE key_id = $1 AND last_used_on IS DISTINCT FROM ${TODAY}`, [keyId]);
        if (clientId) await client.query(`UPDATE account.mcp_apps SET last_used_on = ${TODAY} WHERE account_id = $1 AND client_id = $2 AND last_used_on IS DISTINCT FROM ${TODAY}`, [id, clientId]);
      }
      return { accountId: id, level, left: Object.fromEntries(Object.entries(left).map(([limit, n]) => [limit, n - calls])) };
    }, { write: true });

  return {
    getAssistant: (id) =>
      transaction(id, async (client) => {
        const { level, plan, cost, resetsOn } = await weekOf(client, id);
        return { level, used: shareOf(plan, cost), resetsOn };
      }, { write: false }),
    /** One question opened, before the model is called, while the week is not used up: the last one may go over it. With the reader's favourites, which « mon équipe » means. */
    askQuestion: (id) =>
      transaction(id, async (client) => {
        const { level, plan, cost, today, resetsOn } = await weekOf(client, id);
        if (!plan) throw new Refusal("LEVEL_REQUIRED", "the plan does not open the assistant", { minimumLevel: ASSISTANT_LEVEL });
        if (cost >= plan.week) throw new Refusal("QUOTA_REACHED", "the week is used up", { scope: "week", level, resetsOn });
        await client.query(
          "INSERT INTO account.assistant_usage AS u (account_id, day, questions) VALUES ($1, $2, 1) ON CONFLICT (account_id, day) DO UPDATE SET questions = u.questions + 1",
          [id, today],
        );
        const { rows } = await client.query("INSERT INTO account.assistant_attempts (account_id, day) VALUES ($1, $2) RETURNING attempt_id", [id, today]);
        const { rows: [saved] } = await client.query("SELECT document->'lists' AS lists FROM account.preferences WHERE account_id = $1", [id]);
        return { level, attemptId: rows[0].attempt_id, day: today, used: shareOf(plan, cost + QUESTION_HELD), resetsOn, favorites: favoritesOf(saved?.lists) };
      }, { write: true }),
    /** The end of a question: its cost counted, or given back when asked, within REFUNDS_PER_DAY if it cost anything. */
    closeQuestion: (id, { attemptId, isRefunded, usage, cost }) =>
      transaction(id, async (client) => {
        // A retry after COMMIT finds the receipt. The account's write lock serializes two
        // simultaneous closes too. Only the reservation decides its day.
        const { rows: [row] } = await client.query(
          `SELECT a.day::text AS day, a.refunded, u.questions, u.refunds
           FROM account.assistant_attempts a JOIN account.assistant_usage u USING (account_id, day)
           WHERE a.account_id = $1 AND a.attempt_id = $2`,
          [id, attemptId],
        );
        const usedNow = async () => {
          const week = await weekOf(client, id);
          return shareOf(week.plan, week.cost);
        };
        if (!row) return { closed: false, refunded: false, used: await usedNow() };
        if (row.refunded !== null) return { closed: true, refunded: row.refunded, used: await usedNow() };
        const refunded = isRefunded && row.questions > 0 && !(cost && row.refunds >= REFUNDS_PER_DAY);
        const back = Number(refunded);
        await client.query(
          `UPDATE account.assistant_usage SET questions = questions - $3, refunds = refunds + $4,
             input_tokens = input_tokens + $5, cached_tokens = cached_tokens + $6, output_tokens = output_tokens + $7, cost = cost + $8
           WHERE account_id = $1 AND day = $2`,
          [id, row.day, back, cost ? back : 0, usage.input, usage.cached, usage.output, refunded ? 0 : cost],
        );
        await client.query("UPDATE account.assistant_attempts SET refunded = $3 WHERE account_id = $1 AND attempt_id = $2", [id, attemptId, refunded]);
        return { closed: true, refunded, used: await usedNow() };
      }, { write: true }),
    listMcpKeys: (id) =>
      transaction(id, async (client) => {
        const { level, plan, left } = await callsOf(client, id);
        return { level, plan: plan ?? null, left, max: MCP_KEYS_MAX, keys: (await client.query(KEYS_SQL, [id])).rows.map(keyOf), apps: await appsOf(client, id) };
      }, { write: false }),
    createMcpKey: (id, { keyId, secretHash, name }) =>
      transaction(id, async (client) => {
        const { plan } = await callsOf(client, id);
        if (!plan) throw new Refusal("LEVEL_REQUIRED", "the plan does not open the MCP server", { minimumLevel: MCP_LEVEL });
        if ((await client.query("SELECT 1 FROM account.mcp_keys WHERE account_id = $1", [id])).rowCount >= MCP_KEYS_MAX) throw new Refusal("KEYS_LIMIT", "too many keys", { max: MCP_KEYS_MAX });
        await ensure(client, id);
        const { rows } = await client.query("INSERT INTO account.mcp_keys (key_id, account_id, name, secret_hash) VALUES ($1, $2, $3, $4) RETURNING key_id, name, created_at, last_used_on::text AS last_used_on", [keyId, id, name, secretHash]);
        return keyOf(rows[0]);
      }, { write: true }),
    revokeMcpKey: (id, { keyId }) =>
      transaction(id, async (client) => ({ revoked: (await client.query("DELETE FROM account.mcp_keys WHERE account_id = $1 AND key_id = $2", [id, keyId])).rowCount === 1 }), { write: true }),
    ...appCommands({ transaction, Refusal, ensure }),
    useMcp: (id, { clientId, calls }) => use(id, calls, { clientId }),
    /**
     * What an answer is about to give, counted under the account's lock, or refused: answers made at the same time are
     * counted one after the other, so they never pass the limit together. The one that reaches it still leaves.
     */
    countRecords: (id, { marks }) =>
      transaction(id, async (client) => {
        await checkRecords(client, id);
        const seen = new Uint8Array(RECORD_MARKS);
        for (const mark of marks) seen[mark] = 1;
        await client.query(SEEN_SQL, [id, seen.join("")]);
        return {};
      }, { write: true }),
    async useMcpKey(_, { keyId, secretHash, calls }) {
      const held = await withRetry(async (client) => (await client.query("SELECT account_id, secret_hash FROM account.mcp_keys WHERE key_id = $1", [keyId])).rows[0]);
      if (!held || !timingSafeEqual(Buffer.from(held.secret_hash, "hex"), Buffer.from(secretHash, "hex"))) return refuse("KEY_INVALID", "no such key");
      return use(held.account_id, calls, { keyId });
    },
  };
}

/** What the base holds of all this for one account, for its export: never a key's hash. */
export async function assistantExportOf(client, id) {
  const days = (await client.query("SELECT day::text AS day, questions, refunds, input_tokens::float8 AS input, cached_tokens::float8 AS cached, output_tokens::float8 AS output, cost::float8 AS cost FROM account.assistant_usage WHERE account_id = $1 ORDER BY day", [id])).rows;
  const hours = (await client.query("SELECT hour, calls FROM account.mcp_usage WHERE account_id = $1 ORDER BY hour", [id])).rows;
  const keys = (await client.query(KEYS_SQL, [id])).rows;
  const given = (await client.query("SELECT day::text AS day, bit_count(seen)::int AS places FROM account.mcp_records WHERE account_id = $1 ORDER BY day", [id])).rows;
  return {
    assistant: { days: days.map((d) => ({ day: d.day, questions: d.questions, refunds: d.refunds, dollars: d.cost / 1e6, tokens: { input: d.input, cached: d.cached, output: d.output } })) },
    mcp: { keys: keys.map(keyOf), apps: await appsOf(client, id), hours: hours.map((h) => ({ hour: h.hour.toISOString(), calls: h.calls })), records: given.map((g) => ({ day: g.day, records: recordsOf(g.places) })) },
  };
}
