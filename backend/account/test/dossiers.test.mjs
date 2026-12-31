// The match dossiers (sql/013, src/dossier-store.mjs) on a local PostgreSQL, through the store's own client.
// Failure modes: FAILURE_MODES.md, section 21.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { createStore, createPool } from "../src/store.mjs";
import { createStoreClient, localInvoker, StoreRefusal } from "../src/store-client.mjs";
import { DSN, freshBase, skipDb as skip } from "./support.mjs";

let db, pool, store;
before(async () => {
  if (skip) return;
  db = await freshBase();
  pool = createPool(DSN, { role: "vega_account", max: 4 });
  store = createStoreClient(localInvoker(createStore({ pool }).handle));
});
after(async () => {
  await pool?.end();
  await db?.end();
});

const FROM = "a".repeat(64);
const SAME = { matchId: "m_0EOsXz", lang: "fr", madeFrom: FROM };
const CONTENT = { version: 1, words: { title: "Brest reçoit Marseille" } };
const keep = (more = {}) => store.call("keepDossier", { dossierId: randomUUID(), ...SAME, content: CONTENT, ...more });
const refusal = (promise, code) => assert.rejects(promise, (error) => error instanceof StoreRefusal && error.code === code);

test("a dossier kept is opened by its link alone, and found again for the same match, language and figures", { skip }, async () => {
  const { id } = await keep();
  const { madeAt, ...opened } = await store.call("openDossier", { dossierId: id });
  assert.deepEqual(opened, { id, match: "m_0EOsXz", lang: "fr", content: CONTENT });
  assert.ok(Math.abs(Date.parse(madeAt) - Date.now()) < 60_000);
  assert.deepEqual(await store.call("findDossier", SAME), { id, content: CONTENT });
  for (const other of [{ matchId: "m_1fjpeO" }, { lang: "en" }, { madeFrom: "b".repeat(64) }]) assert.deepEqual(await store.call("findDossier", { ...SAME, ...other }), { id: null, content: null });
});

test("D3: sent again after a lost reply, the first one stays as it was shared", { skip }, async () => {
  const dossierId = randomUUID();
  await keep({ dossierId });
  assert.deepEqual(await keep({ dossierId, content: { version: 1, words: { title: "Autre" } } }), { id: dossierId });
  assert.deepEqual((await store.call("openDossier", { dossierId })).content, CONTENT);
});

test("D4: a day later the same match is written again, and the old link still opens", { skip }, async () => {
  const more = { matchId: "m_2aaaaa" };
  const { id } = await keep(more);
  await db.query("UPDATE account.match_dossiers SET made_at = made_at - interval '25 hours' WHERE dossier_id = $1", [id]);
  assert.deepEqual(await store.call("findDossier", { ...SAME, ...more }), { id: null, content: null });
  const { id: newer } = await keep(more);
  assert.equal((await store.call("findDossier", { ...SAME, ...more })).id, newer);
  assert.equal((await store.call("openDossier", { dossierId: id })).id, id);
});

test("D1, D5: an account's name or a malformed field is refused before any statement", { skip }, async () => {
  const rows = async () => Number((await db.query("SELECT count(*) FROM account.match_dossiers")).rows[0].count);
  const before = await rows();
  for (const wrong of [{ accountId: "v0" }, { dossierId: "one" }, { matchId: "m_1; DROP" }, { lang: "xx" }, { madeFrom: "A".repeat(64) }, { content: [] }, { content: null }, { content: { a: "\0" } }, { content: { a: "\ud83d" } }, { content: { a: "x".repeat(80_001) } }, { question: "?" }])
    await refusal(keep(wrong), "INVALID_COMMAND");
  assert.equal(await rows(), before);
});

test("D6: a link that never was, and the store's right to read and add alone", { skip }, async () => {
  await refusal(store.call("openDossier", { dossierId: randomUUID() }), "DOSSIER_GONE");
  const { rows } = await db.query("SELECT string_agg(privilege_type, ',' ORDER BY privilege_type) AS held FROM information_schema.role_table_grants WHERE grantee = 'vega_account' AND table_name = 'match_dossiers'");
  assert.equal(rows[0].held, "INSERT,SELECT");
});
