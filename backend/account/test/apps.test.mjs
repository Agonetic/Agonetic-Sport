// The applications an account let in, and the way out (sql/012, src/apps.mjs), through the real front and the real store
// on a local PostgreSQL. Failure modes: FAILURE_MODES.md, section 20.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { MCP_APPS_MAX, MCP_PLANS } from "../../../dashboard/shared/assistant-plans.js";
import { createFront } from "../src/front.mjs";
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

const CLAUDE = { clientId: "https://claude.ai/oauth/mcp-oauth-client-metadata", name: "Claude", host: "claude.ai" };
const DEVICE = { clientId: "Zk3vQ1x7", name: "Claude Code", host: null };
async function ask(method, path, sub, body) {
  const out = await front(event(method, path, { headers: { Origin: SITE, "X-Vega-Session": token(key, { sub }), ...(body !== undefined && { "Content-Type": "application/json" }) }, body: body === undefined ? undefined : JSON.stringify(body) }));
  return { status: out.statusCode, body: JSON.parse(out.body) };
}
const allow = (id, app) => ask("POST", "/account/apps", id, app);
const remove = (id, clientId) => ask("POST", "/account/apps/remove", id, { clientId });
const listed = async (id) => (await ask("GET", "/account/keys", id)).body.apps;
const use = (accountId, clientId, calls = 1) => store.call("useMcp", { accountId, clientId, calls });
const refusal = (promise, code) => assert.rejects(promise, (error) => error instanceof StoreRefusal && error.code === code);

test("A1: a token opens nothing before its person let the application in on the site, and does right after", { skip }, async () => {
  await refusal(use("a1", CLAUDE.clientId), "APP_UNKNOWN");
  assert.equal((await rowsOf(db, "a1")).accounts, 0, "a refusal writes nothing");
  // Somebody who signed up from the application has no row here yet.
  assert.deepEqual(await allow("a1", CLAUDE), { status: 200, body: { isNew: true } });
  assert.deepEqual(await use("a1", CLAUDE.clientId), { accountId: "a1", level: 1, left: { hour: MCP_PLANS[1].hour - 1, month: MCP_PLANS[1].month - 1 } });
  await refusal(use("a1", DEVICE.clientId), "APP_UNKNOWN");
  await refusal(use("a1-other", CLAUDE.clientId), "APP_UNKNOWN");
});

test("A2: disconnected, it is refused at its next request, whatever token it holds or renews, until let in again", { skip }, async () => {
  await allow("a2", CLAUDE);
  await allow("a2", DEVICE);
  await use("a2", CLAUDE.clientId);
  assert.deepEqual((await remove("a2", CLAUDE.clientId)).body, { removed: true });
  for (const calls of [0, 1]) await refusal(use("a2", CLAUDE.clientId, calls), "APP_UNKNOWN");
  await use("a2", DEVICE.clientId);
  assert.deepEqual((await listed("a2")).map((app) => app.name), ["Claude Code"]);
  assert.deepEqual((await remove("a2", CLAUDE.clientId)).body, { removed: false });
  assert.deepEqual((await allow("a2", CLAUDE)).body, { isNew: true });
  await use("a2", CLAUDE.clientId);
});

test("A3: nobody disconnects another account's application", { skip }, async () => {
  await allow("a3", CLAUDE);
  await allow("a3-other", DEVICE);
  assert.deepEqual((await remove("a3-other", CLAUDE.clientId)).body, { removed: false });
  await use("a3", CLAUDE.clientId);
});

test("A4: the list says who, where, since when and the last day used; accepted twice, it is there once under its new name", { skip }, async () => {
  await allow("a4", { ...CLAUDE, name: "Old" });
  const { rows: [{ allowed_at: first }] } = await db.query("SELECT allowed_at FROM account.mcp_apps WHERE account_id = 'a4'");
  assert.deepEqual((await allow("a4", CLAUDE)).body, { isNew: false });
  await allow("a4", DEVICE);
  await use("a4", CLAUDE.clientId, 0);
  const [device, claude] = await listed("a4");
  assert.deepEqual(device, { clientId: DEVICE.clientId, name: "Claude Code", host: null, allowedAt: device.allowedAt, lastUsedOn: null });
  assert.deepEqual([claude.name, claude.host, claude.lastUsedOn], ["Claude", "claude.ai", null], "connecting is not using");
  assert.equal(claude.allowedAt, first.toISOString());
  await use("a4", CLAUDE.clientId);
  assert.equal((await listed("a4"))[1].lastUsedOn, new Date().toISOString().slice(0, 10));
});

test("A5: an account holds a bounded number of them, and is told so before anything is agreed to", { skip }, async () => {
  for (let i = 0; i < MCP_APPS_MAX; i += 1) assert.equal((await allow("a5", { ...DEVICE, clientId: `client-${i}` })).status, 200);
  const over = await allow("a5", CLAUDE);
  assert.deepEqual([over.status, over.body.error.code], [409, "APPS_LIMIT"]);
  assert.equal((await allow("a5", { ...DEVICE, clientId: "client-0" })).status, 200, "one it holds already is not one more");
});

test("A6: a field missing, extra, too long or with something hidden in it is refused", { skip }, async () => {
  const bad = [{}, { ...CLAUDE, level: 4 }, { ...CLAUDE, host: undefined }, { ...CLAUDE, clientId: "" }, { ...CLAUDE, clientId: "a b" }, { ...CLAUDE, clientId: "x".repeat(501) }, { ...CLAUDE, clientId: 3 }, { ...CLAUDE, name: "" }, { ...CLAUDE, name: "a\u202eb" }, { ...CLAUDE, name: "x".repeat(81) }, { ...CLAUDE, host: "" }, { ...CLAUDE, host: "a/b" }, []];
  for (const body of bad) assert.equal((await allow("a6", body)).status, 400, JSON.stringify(body));
  for (const clientId of [undefined, "", 3, "a b"]) assert.equal((await remove("a6", clientId)).status, 400);
  await refusal(store.call("useMcp", { accountId: "a6", calls: 1 }), "INVALID_COMMAND");
  assert.equal((await allow("a6", { ...CLAUDE, name: "Клод ⚽", host: "localhost:3118" })).status, 200);
});

test("A7: the applications go with the account and are in its export; a deleted account lets nothing in", { skip }, async () => {
  await allow("a7", CLAUDE);
  const exported = (await ask("GET", "/account/export", "a7")).body.mcp.apps;
  assert.deepEqual(exported.map(({ clientId, name, host }) => ({ clientId, name, host })), [CLAUDE]);
  await store.call("erase", { accountId: "a7" });
  assert.equal((await rowsOf(db, "a7")).mcp_apps, 0);
  await refusal(use("a7", CLAUDE.clientId), "ACCOUNT_ERASED");
  assert.equal((await allow("a7", CLAUDE)).status, 410);
});

test("A8: no log line holds an application, a host or an account", { skip }, async () => {
  assert.ok(logs.length);
  for (const secret of ["claude.ai", "Claude", DEVICE.clientId, "a4"]) assert.ok(!logs.join("\n").includes(secret), secret);
});
