// The assistant's conversations an account keeps (sql/011, src/conversation-store.mjs), through the real front and the
// real store on a local PostgreSQL. Failure modes: FAILURE_MODES.md, section 19.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { titleOf } from "../src/conversation-store.mjs";
import { createFront } from "../src/front.mjs";
import { createSessionVerifier } from "../src/session.mjs";
import { createKeyring } from "../src/pass.mjs";
import { createStore, createPool } from "../src/store.mjs";
import { createStoreClient, localInvoker, StoreRefusal } from "../src/store-client.mjs";
import { AUTH_URL, DSN, SITE, NOW, event, freshBase, jwksServer, makeKey, rowsOf, skipDb as skip, token } from "./support.mjs";

let db, pool, store, front, key;
const logs = [];
const storeOf = (limits) => createStoreClient(localInvoker(createStore({ pool, ...(limits && { limits }) }).handle));
before(async () => {
  if (skip) return;
  db = await freshBase();
  pool = createPool(DSN, { role: "vega_account", max: 4 });
  store = storeOf();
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

const STEPS = [{ tool: "meilleurs_joueurs", subject: "Ligue 1" }];
const CHART = { scope: "Ligue 1 2026/2027", measures: [{ key: "goals" }], rows: [{ name: "Élie Durand", values: [3] }] };
const account = async (id) => (await store.call("session", { accountId: id }), id);
/** A turn kept by the assistant: `more` replaces a field. */
const keep = (id, conversationId, more = {}, on = store) =>
  on.call("keepTurn", { accountId: id, conversationId, turnId: randomUUID(), isFirst: true, question: "Qui marque le plus ?", answer: "Durand.", stop: "end", steps: STEPS, charts: [], ...more });
const refusal = (promise, code) => assert.rejects(promise, (error) => error instanceof StoreRefusal && error.code === code);
async function ask(method, path, sub, body) {
  const out = await front(event(method, path, { headers: { Origin: SITE, "X-Vega-Session": token(key, { sub }), ...(body && { "Content-Type": "application/json" }) }, body: body && JSON.stringify(body) }));
  return { status: out.statusCode, body: JSON.parse(out.body) };
}

test("a conversation is listed, opened as it was shown, gone on with and deleted, by the session's account", { skip }, async () => {
  const id = await account("v0"),
    [one, two] = [randomUUID(), randomUUID()];
  assert.deepEqual((await ask("GET", "/account/conversations", id)).body, { conversations: [] });
  assert.deepEqual(await keep(id, one, { charts: [CHART] }), { kept: true });
  await keep(id, two, { question: "Et en Liga ?" });
  await keep(id, one, { isFirst: false, question: "Et l'an dernier ?", answer: "Lui aussi", stop: "stopped", steps: [] });
  // The last one used first, under its first question.
  const { conversations } = (await ask("GET", "/account/conversations", id)).body;
  assert.deepEqual(conversations.map(({ id, title }) => [id, title]), [[one, "Qui marque le plus ?"], [two, "Et en Liga ?"]]);
  const opened = await ask("POST", "/account/conversations/open", id, { id: one });
  assert.equal(opened.status, 200);
  assert.deepEqual(opened.body, {
    ...conversations[0],
    turns: [
      { question: "Qui marque le plus ?", answer: "Durand.", stop: "end", steps: STEPS, charts: [CHART] },
      { question: "Et l'an dernier ?", answer: "Lui aussi", stop: "stopped", steps: [] },
    ],
  });
  assert.deepEqual((await ask("POST", "/account/conversations/delete", id, { id: one })).body, { deleted: true });
  assert.deepEqual((await ask("GET", "/account/conversations", id)).body.conversations.map((c) => c.id), [two]);
  assert.equal((await rowsOf(db, id)).assistant_turns, 1);
  assert.doesNotMatch(logs.join("\n"), new RegExp(`${one}|marque|Durand`));
});

test("V1: another account's conversation is one that never was, to read, to go on with or to delete", { skip }, async () => {
  const mine = await account("v1"),
    other = await account("v1-other"),
    name = randomUUID();
  await keep(mine, name);
  const refused = await ask("POST", "/account/conversations/open", other, { id: name });
  assert.deepEqual([refused.status, refused.body.error.code], [404, "CONVERSATION_GONE"]);
  assert.deepEqual(refused.body, (await ask("POST", "/account/conversations/open", other, { id: randomUUID() })).body);
  assert.deepEqual((await ask("POST", "/account/conversations/delete", other, { id: name })).body, { deleted: false });
  assert.deepEqual(await keep(other, name, { isFirst: false }), { kept: false });
  // The same name chosen by both: two conversations.
  await keep(other, name, { question: "La mienne" });
  assert.equal((await store.call("openConversation", { accountId: mine, conversationId: name })).turns[0].question, "Qui marque le plus ?");
  assert.equal((await store.call("openConversation", { accountId: other, conversationId: name })).turns.length, 1);
});

test("V2: a turn sent again after a lost reply is kept once, and still said kept", { skip }, async () => {
  const id = await account("v2"),
    name = randomUUID(),
    turnId = randomUUID();
  assert.deepEqual(await Promise.all([keep(id, name, { turnId }), keep(id, name, { turnId })]), [{ kept: true }, { kept: true }]);
  assert.equal((await store.call("openConversation", { accountId: id, conversationId: name })).turns.length, 1);
  const { rows } = await db.query("SELECT bytes FROM account.assistant_conversations WHERE account_id = $1", [id]);
  assert.equal(rows[0].bytes, Buffer.byteLength("Qui marque le plus ?Durand.[]") + Buffer.byteLength(JSON.stringify(STEPS)));
});

test("V3: a conversation deleted while it goes on elsewhere stays deleted", { skip }, async () => {
  const id = await account("v3"),
    name = randomUUID();
  await keep(id, name);
  await store.call("deleteConversation", { accountId: id, conversationId: name });
  assert.deepEqual(await keep(id, name, { isFirst: false }), { kept: false });
  assert.deepEqual((await store.call("listConversations", { accountId: id })).conversations, []);
});

test("V4: past its number or its size, the conversation left alone the longest goes first, never the one in use", { skip }, async () => {
  const id = await account("v4");
  const names = [randomUUID(), randomUUID(), randomUUID(), randomUUID()];
  const held = async () => (await store.call("listConversations", { accountId: id })).conversations.map((c) => names.indexOf(c.id));
  const few = storeOf({ conversations: 3, bytes: 1e6 });
  for (const name of names.slice(0, 3)) await keep(id, name, {}, few);
  await keep(id, names[0], { isFirst: false }, few);
  await keep(id, names[3], {}, few);
  assert.deepEqual(await held(), [3, 0, 2]);
  const small = storeOf({ conversations: 100, bytes: 1500 });
  await keep(id, names[2], { isFirst: false, answer: "a".repeat(1200) }, small);
  assert.deepEqual(await held(), [2, 3]);
  // One conversation alone past the bound takes no more turns, and keeps what it has.
  assert.deepEqual(await keep(id, names[2], { isFirst: false, answer: "b".repeat(1200) }, small), { kept: false });
  assert.deepEqual(await held(), [2, 3]);
});

test("V5: without a plan any more, the conversations are still read and deleted", { skip }, async () => {
  const id = await account("v5"),
    name = randomUUID();
  await keep(id, name);
  assert.equal((await store.call("getAssistant", { accountId: id })).level, 1);
  assert.equal((await ask("POST", "/account/conversations/open", id, { id: name })).body.turns.length, 1);
  assert.deepEqual((await ask("POST", "/account/conversations/delete", id, { id: name })).body, { deleted: true });
});

test("V6: the export holds every conversation; the account's deletion leaves none", { skip }, async () => {
  const id = await account("v6"),
    name = randomUUID();
  await keep(id, name, { charts: [CHART] });
  const { conversations } = (await ask("GET", "/account/export", id)).body;
  assert.deepEqual([conversations.length, conversations[0].title, conversations[0].turns[0].answer, conversations[0].turns[0].charts], [1, "Qui marque le plus ?", "Durand.", [CHART]]);
  await store.call("erase", { accountId: id });
  const { assistant_conversations, assistant_turns } = await rowsOf(db, id);
  assert.deepEqual([assistant_conversations, assistant_turns], [0, 0]);
  await refusal(keep(id, name), "ACCOUNT_ERASED");
  assert.equal((await ask("GET", "/account/conversations", id)).status, 410);
});

test("V7: a command or a body of another form reaches no statement", { skip }, async () => {
  const id = await account("v7"),
    name = randomUUID();
  for (const more of [{ conversationId: "x" }, { turnId: undefined }, { question: " " }, { question: "a\0b" }, { answer: "\ud83d" }, { answer: "a".repeat(60_001) }, { stop: "refused" }, { steps: {} }, { charts: ["a".repeat(200_001)] }, { level: 4 }])
    await refusal(keep(id, name, more), "INVALID_COMMAND");
  for (const body of [{}, { id: "x" }, { id: name.toUpperCase() }, { id: name, accountId: "v1" }]) assert.equal((await ask("POST", "/account/conversations/open", id, body)).status, 400);
  assert.equal((await ask("GET", "/account/conversations/open", id)).status, 405);
  assert.equal((await rowsOf(db, id)).assistant_conversations, 0);
});

test("V8: the title is the first question on one line, never cut inside a character", () => {
  assert.equal(titleOf("  Qui marque\n le plus ?  "), "Qui marque le plus ?");
  const long = titleOf("⚽️".repeat(90));
  assert.ok(long.isWellFormed() && [...long].length <= 80 && long.endsWith("…"));
  assert.equal([...titleOf("é".repeat(80))].length, 80);
});
