// The questions, the personal keys and the calls an account may use (sql/006, src/assistant-store.mjs, src/keys.mjs),
// through the real front and the real store on a local PostgreSQL. Failure modes: FAILURE_MODES.md, section 18.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { ASSISTANT_LEVEL, ASSISTANT_PLANS, MCP_KEYS_MAX, MCP_PLANS, MCP_RECORDS, QUESTION_HELD, RECORD_MARKS, REFUNDS_PER_DAY } from "../../../dashboard/shared/assistant-plans.js";
import { recordsOf } from "../src/assistant-store.mjs";
import { createFront } from "../src/front.mjs";
import { createKey, readKey } from "../src/keys.mjs";
import { createSessionVerifier } from "../src/session.mjs";
import { createKeyring } from "../src/pass.mjs";
import { createStore, createPool } from "../src/store.mjs";
import { createStoreClient, localInvoker, StoreRefusal } from "../src/store-client.mjs";
import { AUTH_URL, DSN, SITE, NOW, event, freshBase, jwksServer, makeKey, rowsOf, skipDb as skip, token } from "./support.mjs";

let db, pool, store, front, key;
const logs = [];
before(async () => {
  if (skip) return;
  db = await freshBase();
  pool = createPool(DSN, { role: "vega_account", max: 4 });
  store = createStoreClient(localInvoker(createStore({ pool }).handle));
  key = makeKey("neon-key-1");
  front = createFront({
    verifier: createSessionVerifier({ authUrl: AUTH_URL, fetchJwks: jwksServer(() => [key]).fetch, clock: () => NOW }),
    origins: [SITE],
    keyring: createKeyring({ current: "p1", keys: { p1: Buffer.alloc(32, 9) } }),
    store,
    clock: () => NOW,
    log: (line) => logs.push(line),
  });
});
after(async () => {
  await pool?.end();
  await db?.end();
});

const USAGE = { input: 0, cached: 0, output: 0 };
const WEEK = ASSISTANT_PLANS[2].week;
/** The share of a Plus week that an amount is, as the reader sees it. */
const share = (cost) => Math.floor((100 * cost) / WEEK);
const nextMonday = async () => (await db.query("SELECT (date_trunc('week', now() AT TIME ZONE 'UTC')::date + 7)::text AS d")).rows[0].d;
const used = async (id) => (await store.call("getAssistant", { accountId: id })).used;
/** A question asked and closed at a cost. */
async function answered(id, cost, isRefunded = false) {
  const { attemptId } = await store.call("askQuestion", { accountId: id });
  return store.call("closeQuestion", { accountId: id, attemptId, isRefunded, usage: USAGE, cost });
}
const refusal = (promise, code, details = {}) =>
  assert.rejects(promise, (error) => {
    assert.ok(error instanceof StoreRefusal, String(error));
    assert.equal(error.code, code);
    for (const [name, value] of Object.entries(details)) assert.deepEqual(error.details[name], value, name);
    return true;
  });
/** An account at a level, given by hand as the founders' are. */
async function at(id, level) {
  await store.call("session", { accountId: id });
  if (level > 1) await db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ($1, $2, 'test') ON CONFLICT (account_id) DO UPDATE SET level = EXCLUDED.level", [id, level]);
  return id;
}
async function ask(method, path, sub, body) {
  const out = await front(event(method, path, { headers: { Origin: SITE, "X-Vega-Session": token(key, { sub }), ...(body && { "Content-Type": "application/json" }) }, body: body && JSON.stringify(body) }));
  return { status: out.statusCode, body: JSON.parse(out.body) };
}

test("Q1: a free account asks nothing, is told which plan does, and leaves no count", { skip }, async () => {
  const id = await at("q1", 1);
  await refusal(store.call("askQuestion", { accountId: id }), "LEVEL_REQUIRED", { minimumLevel: ASSISTANT_LEVEL });
  assert.deepEqual(await store.call("getAssistant", { accountId: id }), { level: 1, used: null, resetsOn: await nextMonday() });
  assert.equal((await rowsOf(db, id)).assistant_usage, 0);
});

test("Q2: Plus stops once its week has cost what it may, however many questions that took, and starts again on Monday", { skip }, async () => {
  const id = await at("q2", 2),
    resetsOn = await nextMonday();
  assert.equal(new Date(resetsOn).getUTCDay(), 1);
  assert.deepEqual(await answered(id, 1), { closed: true, refunded: false, used: 1 }, "the first answer shows, however small");
  assert.equal((await answered(id, WEEK / 2 - 1)).used, 50);
  // Under the whole, a question is still taken; its cost may go over.
  assert.equal((await answered(id, WEEK / 2 - 1)).used, 99);
  assert.equal((await answered(id, 40_000)).used, 100);
  await refusal(store.call("askQuestion", { accountId: id }), "QUOTA_REACHED", { scope: "week", level: 2, resetsOn });
  assert.deepEqual(await store.call("getAssistant", { accountId: id }), { level: 2, used: 100, resetsOn });
  // A higher plan opens at once, and what was used is a smaller share of it.
  await at(id, 3);
  assert.equal(await used(id), Math.floor((100 * (WEEK + 39_999)) / ASSISTANT_PLANS[3].week));
  await at(id, 2);
  // Last week's cost counts for nothing.
  await db.query("UPDATE account.assistant_usage SET day = date_trunc('week', now() AT TIME ZONE 'UTC')::date - 1 WHERE account_id = $1", [id]);
  assert.equal(await used(id), 0);
});

test("Q3: questions sent together hold their part of the week, so they never pass it as one", { skip }, async () => {
  const id = await at("q3", 2);
  await answered(id, WEEK - 2 * QUESTION_HELD);
  const outcomes = await Promise.allSettled(Array.from({ length: 6 }, () => store.call("askQuestion", { accountId: id })));
  assert.equal(outcomes.filter((o) => o.status === "fulfilled").length, 2);
});

test("Q4: a question that got no answer is given back, once at most, and its tokens stay counted", { skip }, async () => {
  const id = await at("q4", 2);
  const asked = await store.call("askQuestion", { accountId: id });
  const { attemptId } = asked;
  assert.equal(asked.used, share(QUESTION_HELD));
  assert.equal(await used(id), share(QUESTION_HELD), "an open question holds its part");
  await store.call("closeQuestion", { accountId: id, attemptId, isRefunded: true, usage: { input: 1200, cached: 900, output: 40 }, cost: 2890 });
  assert.equal(await used(id), 0);
  await store.call("closeQuestion", { accountId: id, attemptId, isRefunded: true, usage: USAGE, cost: 5000 });
  assert.deepEqual((await db.query("SELECT questions, cost::int AS cost, input_tokens::int AS i, cached_tokens::int AS c, output_tokens::int AS o FROM account.assistant_usage WHERE account_id = $1", [id])).rows, [{ questions: 0, cost: 0, i: 1200, c: 900, o: 40 }]);
});

test("Q5: the end of a question belongs to one account, and only its first result survives the retries", { skip }, async () => {
  const id = await at("q5", 2),
    other = await at("q5-other", 2);
  const spent = { input: 12, cached: 3, output: 5 };
  const settle = (accountId, attempt, usage, isRefunded, cost) => store.call("closeQuestion", { accountId, attemptId: attempt.attemptId, usage, isRefunded, cost });
  const a = await store.call("askQuestion", { accountId: id }),
    b = await store.call("askQuestion", { accountId: id });
  const held = (await store.call("askQuestion", { accountId: other })).used;
  assert.ok(a.attemptId && a.attemptId !== b.attemptId);
  assert.deepEqual(await settle(other, a, spent, true, 3000), { closed: false, refunded: false, used: held });
  for (const [attempt, refund, now] of [[a, true, share(QUESTION_HELD)], [b, false, share(3000)]]) {
    const replies = await Promise.all(Array.from({ length: 6 }, () => settle(id, attempt, spent, refund, 3000)));
    replies.push(await settle(id, attempt, USAGE, !refund, 90_000));
    for (const reply of replies) assert.deepEqual(reply, { closed: true, refunded: refund, used: now });
  }
  assert.deepEqual((await store.call("export", { accountId: id })).assistant.days, [{ day: a.day, questions: 1, refunds: 1, dollars: 0.003, tokens: { input: 24, cached: 6, output: 10 } }]);
  assert.equal(await used(other), held);
  await store.call("erase", { accountId: id });
  assert.equal((await db.query("SELECT 1 FROM account.assistant_attempts WHERE account_id = $1", [id])).rowCount, 0);
});

test("Q7: past the day's five, a question that cost something counts although nothing was answered; one that cost nothing never does", { skip }, async () => {
  const id = await at("q7", 2);
  for (let i = 0; i < REFUNDS_PER_DAY; i += 1) assert.deepEqual(await answered(id, 3000, true), { closed: true, refunded: true, used: 0 });
  assert.deepEqual(await answered(id, 3000, true), { closed: true, refunded: false, used: share(3000) });
  assert.deepEqual(await answered(id, 0, true), { closed: true, refunded: true, used: share(3000) });
});

test("Q6: the front tells the share used and the day it starts again, for the session's own account, and no amount", { skip }, async () => {
  const id = await at("q6", 2);
  await answered(id, WEEK / 5);
  const { status, body } = await ask("GET", "/account/assistant", id);
  assert.equal(status, 200);
  assert.deepEqual(body, { level: 2, used: 20, resetsOn: await nextMonday() });
});

test("P1: a key's text is given once; the base, the list, the export and the log never hold it", { skip }, async () => {
  const id = await at("p1", 3);
  const made = await ask("POST", "/account/keys", id, { name: "Claude Code" });
  assert.equal(made.status, 201);
  const { key: text } = made.body;
  const secret = text.split("_").slice(2).join("_");
  assert.ok(readKey(text));
  const listed = await ask("GET", "/account/keys", id);
  assert.deepEqual(listed.body.keys.map((k) => [k.id, k.name, k.lastUsedOn]), [[made.body.id, "Claude Code", null]]);
  const exported = await ask("GET", "/account/export", id);
  assert.equal(exported.body.mcp.keys.length, 1);
  const { secretHash } = readKey(text);
  for (const held of [JSON.stringify(listed.body), JSON.stringify(exported.body), logs.join("\n")]) {
    assert.ok(!held.includes(secret));
    assert.ok(!held.includes(secretHash));
  }
  assert.deepEqual((await db.query("SELECT secret_hash FROM account.mcp_keys WHERE account_id = $1", [id])).rows, [{ secret_hash: secretHash }]);
});

test("P2: every account makes a key, one that never opened the site too; five at most; a name with nothing hidden in it", { skip }, async () => {
  assert.equal((await ask("POST", "/account/keys", "p2-new", { name: "x" })).status, 201);
  const id = await at("p2-1", 1);
  for (const body of [{}, { name: "" }, { name: " x" }, { name: "x".repeat(41) }, { name: "a\u202eb" }, { name: "a\nb" }, { name: 3 }, { name: "x", level: 4 }, [], null]) assert.equal((await ask("POST", "/account/keys", id, body ?? [])).status, 400, JSON.stringify(body));
  for (let i = 0; i < MCP_KEYS_MAX; i++) assert.equal((await ask("POST", "/account/keys", id, { name: `clé ${i} 🔑` })).status, 201);
  assert.equal((await ask("POST", "/account/keys", id, { name: "de trop" })).body.error.code, "KEYS_LIMIT");
});

test("P3: a revoked key stops at once, and nobody revokes another account's", { skip }, async () => {
  const id = await at("p3", 3),
    other = await at("p3-other", 3);
  const { body } = await ask("POST", "/account/keys", id, { name: "poste" });
  const { keyId, secretHash } = readKey(body.key);
  assert.equal((await store.call("useMcpKey", { keyId, secretHash, calls: 0 })).accountId, id);
  assert.deepEqual((await ask("POST", "/account/keys/revoke", other, { id: keyId })).body, { revoked: false });
  assert.equal((await store.call("useMcpKey", { keyId, secretHash, calls: 0 })).accountId, id);
  assert.deepEqual((await ask("POST", "/account/keys/revoke", id, { id: keyId })).body, { revoked: true });
  await refusal(store.call("useMcpKey", { keyId, secretHash, calls: 0 }), "KEY_INVALID");
});

test("P4: a key whose name exists and whose secret is another's is refused like one that never was", { skip }, async () => {
  const id = await at("p4", 3);
  const { body } = await ask("POST", "/account/keys", id, { name: "poste" });
  await refusal(store.call("useMcpKey", { keyId: readKey(body.key).keyId, secretHash: createKey().secretHash, calls: 1 }), "KEY_INVALID");
  for (const text of ["", null, "agonetic_x", `${body.key}a`, body.key.slice(1), body.key.toUpperCase()]) assert.equal(readKey(text), null);
});

test("P5: calls are counted by the hour and the month; the refused one is not", { skip }, async () => {
  const id = await at("p5", 3),
    { hour, month } = MCP_PLANS[3],
    clientId = "client-p5";
  await store.call("allowApp", { accountId: id, clientId, name: "Claude", host: null });
  assert.deepEqual((await store.call("useMcp", { accountId: id, clientId, calls: 2 })).left, { hour: hour - 2, month: month - 2 });
  await db.query("UPDATE account.mcp_usage SET calls = $2 WHERE account_id = $1", [id, hour]);
  await refusal(store.call("useMcp", { accountId: id, clientId, calls: 1 }), "QUOTA_REACHED", { scope: "hour", limit: hour });
  assert.equal((await store.call("useMcp", { accountId: id, clientId, calls: 0 })).left.hour, 0);
  assert.equal((await db.query("SELECT sum(calls)::int AS n FROM account.mcp_usage WHERE account_id = $1", [id])).rows[0].n, hour);
});

/** `n` records as the MCP server tells them: places drawn by a hash, so some share one. */
const marksFor = (n, from = 0) => Array.from({ length: n }, (_, i) => createHash("sha256").update(`record ${from + i}`).digest().readUInt32BE() % RECORD_MARKS);
const handOver = (id, marks) => store.call("countRecords", { accountId: id, marks });

test("P9: records are counted once however often they are read, and the day's limit holds back the next ones", { skip }, async () => {
  const id = await at("p9", 1),
    { day } = MCP_RECORDS[1];
  const first = marksFor(day - 20);
  for (let i = 0; i < 30; i++) await handOver(id, first);
  const { rows: [{ xmin }] } = await db.query("SELECT xmin FROM account.mcp_records WHERE account_id = $1", [id]);
  await handOver(id, first);
  assert.equal((await db.query("SELECT xmin FROM account.mcp_records WHERE account_id = $1", [id])).rows[0].xmin, xmin, "nothing new, nothing written");
  // The answer that reaches the limit leaves whole; the next one does not, and neither does another call.
  await handOver(id, marksFor(60, 10_000));
  await refusal(handOver(id, marksFor(1, 20_000)), "RECORDS_REACHED", { records: "day", limit: day });
  await refusal(handOver(id, first), "RECORDS_REACHED");
  await store.call("allowApp", { accountId: id, clientId: "client-p9", name: "Claude", host: null });
  await refusal(store.call("useMcp", { accountId: id, clientId: "client-p9", calls: 1 }), "RECORDS_REACHED", { records: "day", limit: day });
  assert.equal((await db.query("SELECT count(*)::int AS n FROM account.mcp_usage WHERE account_id = $1", [id])).rows[0].n, 0, "a refused call is not counted");
  assert.equal((await store.call("useMcp", { accountId: id, clientId: "client-p9", calls: 0 })).level, 1, "listing still works");
  // A higher plan has room, and somebody else has their own count.
  await at(id, 3);
  await handOver(id, marksFor(50, 30_000));
  await handOver(await at("p9-other", 1), first);
});

test("P10: answers sent together do not pass the limit together", { skip }, async () => {
  const id = await at("p10", 1);
  const sent = await Promise.allSettled(Array.from({ length: 40 }, (_, i) => handOver(id, marksFor(50, i * 50))));
  const passed = sent.filter((one) => one.status === "fulfilled").length * 50;
  assert.ok(passed >= MCP_RECORDS[1].day && passed <= MCP_RECORDS[1].day + 50, String(passed));
});

test("P11: the month adds up its days, each record once, and forgets the months before", { skip }, async () => {
  const id = await at("p11", 1),
    { day, month } = MCP_RECORDS[1];
  // Written as if on another day of this month: its first, or its second when today is the first.
  const put = (when, marks) => db.query(`INSERT INTO account.mcp_records (account_id, day, seen) VALUES ($1, ${when}, $2::bit(${RECORD_MARKS}))`, [id, Array.from({ length: RECORD_MARKS }, (_, i) => Number(marks.has(i))).join("")]);
  const today = "(now() AT TIME ZONE 'UTC')::date", first = "date_trunc('month', now() AT TIME ZONE 'UTC')::date";
  await put(`${first} - 1`, new Set(marksFor(month * 2)));
  await handOver(id, marksFor(10));
  assert.equal((await db.query(`SELECT count(*)::int AS n FROM account.mcp_records WHERE account_id = $1 AND day < ${first}`, [id])).rows[0].n, 0, "the months before are erased");
  await put(`${first} + (${today} = ${first})::int`, new Set(marksFor(month - 40)));
  await handOver(id, marksFor(10));
  await handOver(id, marksFor(day / 2, 50_000));
  await refusal(handOver(id, marksFor(1)), "RECORDS_REACHED", { records: "month", limit: month });
});

test("P12: the count is within 5 % at every limit, and every plan that opens the server has one", { skip }, async () => {
  assert.deepEqual(Object.keys(MCP_RECORDS), Object.keys(MCP_PLANS));
  for (const n of new Set(Object.values(MCP_RECORDS).flatMap(Object.values))) {
    const found = recordsOf(new Set(marksFor(n)).size);
    assert.ok(Math.abs(found - n) <= n * 0.05, `${n} counted ${found}`);
  }
  assert.equal(recordsOf(0), 0);
  assert.equal(recordsOf(RECORD_MARKS), Infinity);
  for (const marks of [undefined, [], [-1], [RECORD_MARKS], [1.5], ["1"], "1", Array(RECORD_MARKS + 1).fill(0)]) await refusal(handOver("p12", marks), "INVALID_COMMAND");
});

test("P6: an account that leaves its plan keeps its keys, at the level and the limits it has now", { skip }, async () => {
  const id = await at("p6", 3);
  const { body } = await ask("POST", "/account/keys", id, { name: "poste" });
  const used = { ...readKey(body.key), calls: 1 };
  assert.equal((await store.call("useMcpKey", used)).level, 3);
  await db.query("DELETE FROM account.grants WHERE account_id = $1", [id]);
  const { level, left } = await store.call("useMcpKey", used);
  assert.deepEqual([level, left], [1, { hour: MCP_PLANS[1].hour - 2, month: MCP_PLANS[1].month - 2 }]);
  assert.equal((await ask("GET", "/account/keys", id)).body.keys.length, 1);
});

test("Q9: a question carries the account's favourites, a few of each kind, and a list the site would not write stops nothing", { skip }, async () => {
  const id = await at("q9", 2);
  const ask = async (lists) => {
    await db.query("INSERT INTO account.preferences (account_id, document) VALUES ($1, $2) ON CONFLICT (account_id) DO UPDATE SET document = EXCLUDED.document", [id, { v: 1, ...(lists !== undefined && { lists }) }]);
    return (await store.call("askQuestion", { accountId: id })).favorites;
  };
  assert.deepEqual((await store.call("askQuestion", { accountId: id })).favorites, [], "never saved");
  const club = (n) => ({ id: `t_club${n}a`, kind: "clubs", name: `Club ${n}` });
  assert.deepEqual(
    await ask([
      { id: "main", entries: [{ id: "p_217YMB", kind: "players", name: " Kylian\n Mbappé ", scope: {} }, { id: "m_1zb4HL", kind: "matches", name: "Lens" }, club(1), club(1)] },
      { id: "b", entries: [...[2, 3, 4, 5, 6].map(club), { id: "t_2ysHaw", kind: "nations", name: "France" }] },
    ]),
    [...[1, 2, 3, 4, 5].map((n) => ({ kind: "clubs", id: `t_club${n}a`, name: `Club ${n}` })), { kind: "nations", id: "t_2ysHaw", name: "France" }, { kind: "players", id: "p_217YMB", name: "Kylian Mbappé" }],
  );
  for (const odd of [undefined, null, "x", {}, [null, 3, { entries: "x" }, { entries: [null, 1, { kind: "constructor", id: "p_217YMB", name: "x" }, { kind: "players", id: "t_217YMB", name: "x" }, { kind: "players", id: "p_217YMB", name: 4 }, { kind: "clubs", id: "t_41iFW3); x", name: "x" }] }]]) assert.deepEqual(await ask(odd), []);
});

test("P7: a deleted account leaves no count and no key", { skip }, async () => {
  const id = await at("p7", 3);
  const { body } = await ask("POST", "/account/keys", id, { name: "poste" });
  await store.call("askQuestion", { accountId: id });
  await store.call("useMcpKey", { ...readKey(body.key), calls: 1 });
  await store.call("countRecords", { accountId: id, marks: [1, 2] });
  await store.call("erase", { accountId: id });
  const { assistant_usage, mcp_keys, mcp_records, mcp_usage } = await rowsOf(db, id);
  assert.deepEqual({ assistant_usage, mcp_keys, mcp_records, mcp_usage }, { assistant_usage: 0, mcp_keys: 0, mcp_records: 0, mcp_usage: 0 });
  await refusal(store.call("useMcpKey", { ...readKey(body.key), calls: 1 }), "KEY_INVALID");
  await refusal(store.call("askQuestion", { accountId: id }), "ACCOUNT_ERASED");
});

test("P8: a command with a missing, extra or foreign field reaches no statement", { skip }, async () => {
  const id = await at("p8", 3);
  const bad = [
    ["askQuestion", { accountId: id, level: 4 }],
    ["closeQuestion", { accountId: id, attemptId: "bad", isRefunded: true, usage: USAGE, cost: 0 }],
    ["closeQuestion", { accountId: id, day: "today", isRefunded: true, usage: USAGE, cost: 0 }],
    ["closeQuestion", { accountId: id, attemptId: "4350855c-dced-47a2-8980-99a5edb7e499", isRefunded: true, usage: USAGE }],
    ["closeQuestion", { accountId: id, attemptId: "4350855c-dced-47a2-8980-99a5edb7e499", isRefunded: true, usage: USAGE, cost: 0.5 }],
    ["closeQuestion", { accountId: id, attemptId: "4350855c-dced-47a2-8980-99a5edb7e499", isRefunded: true, usage: { input: -1, cached: 0, output: 0 }, cost: 0 }],
    ["createMcpKey", { accountId: id, keyId: "x", secretHash: "y", name: "z" }],
    ["useMcp", { accountId: id, clientId: "x", calls: 1.5 }],
    ["useMcpKey", { accountId: id, ...createKey(), text: undefined, calls: 1 }],
  ];
  for (const [command, fields] of bad) await refusal(store.call(command, fields), "INVALID_COMMAND");
});
