// End to end: a person's key from « Mon compte » to a tool's answer. The key is made through the account API's own
// front, the MCP server counts through the real seam (JSON text, as a Lambda Invoke) in the real store as the role
// vega_account, on a local PostgreSQL rebuilt from backend/account/sql; a real client speaks to it over HTTP.
// The read API is played (fixtures/api.mjs). Failure modes: FAILURE_MODES.md, section 5 (M19 to M21, M24, M41).
//
//   VEGA_V2_ACCOUNT_TEST_DSN=postgresql://<owner>@127.0.0.1:5432/vega_v2_account_test node --test test/mcp-store.e2e.test.mjs
//
// Needs `npm ci` in backend/account too.
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { Client, StreamableHTTPClientTransport } from "@modelcontextprotocol/client";
import { MCP_PLANS, MCP_RECORDS } from "../../../dashboard/shared/assistant-plans.js";
import { createKeyring } from "../../account/src/pass.mjs";
import { createStoreClient, localInvoker } from "../../account/src/store-client.mjs";
import { createApi } from "../src/tools/api.mjs";
import { TOOLS } from "../src/tools/index.mjs";
import { createMcp } from "../src/mcp/server.mjs";
import { createTokenVerifier } from "../src/mcp/tokens.mjs";
import { fakeApi, json } from "./fixtures/api.mjs";
import { ADDRESS, APP, ISSUER, issuerKey, listen, NOW, SITE } from "./mcp-support.mjs";

const skip = !process.env.VEGA_V2_ACCOUNT_TEST_DSN && "requires VEGA_V2_ACCOUNT_TEST_DSN (local vega_v2_account_test)";
const PRO = "acc-pro",
  FREE = "acc-free";
const issuer = issuerKey();
let db, pool, server, account, logs;
/** The read of the players as it is: 15,000 of them, page after page, no two the same. */
function everyPlayer({ pathname, searchParams: q }) {
  if (pathname !== "/api/read/players") return null;
  const limit = Number(q.get("limit")), first = (Number(q.get("page")) - 1) * limit;
  const players = Array.from({ length: limit }, (_, i) => ({ id: `p_${String(first + i).padStart(6, "0")}`, name: `Joueur ${first + i}`, team: "Paris", position: "Avant-centre", matches: 10, profile: { minutes: 900 }, [q.get("sort")]: 20 - (first + i) / 1000 }));
  return json({ data: { players }, pagination: { total: 15000 } });
}

before(async () => {
  if (skip) return;
  // pg is backend/account's own: loaded only with a base.
  const [support, { createPool, createStore }, { createFront }, { createSessionVerifier }] = await Promise.all([import("../../account/test/support.mjs"), import("../../account/src/store.mjs"), import("../../account/src/front.mjs"), import("../../account/src/session.mjs")]);
  db = await support.freshBase();
  pool = createPool(support.DSN, { role: "vega_account" });
  const store = createStoreClient(localInvoker(createStore({ pool }).handle));
  const keyring = createKeyring({ current: "p1", keys: { p1: Buffer.alloc(32, 9) } });
  const neon = support.makeKey("neon-1");
  const front = createFront({ verifier: createSessionVerifier({ authUrl: support.AUTH_URL, fetchJwks: support.jwksServer(() => [neon]).fetch, clock: () => support.NOW }), origins: [SITE], keyring, store, neon: null, clock: () => support.NOW });
  account = async (accountId, method, path, body) => {
    const out = await front(support.event(method, path, { headers: { "x-vega-session": support.token(neon, { sub: accountId }), "content-type": "application/json" }, ...(body && { body: JSON.stringify(body) }) }));
    return { status: out.statusCode, body: JSON.parse(out.body) };
  };
  await db.query("INSERT INTO account.accounts (account_id) VALUES ($1), ($2)", [PRO, FREE]);
  await db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ($1, 3, 'test')", [PRO]);
  logs = [];
  server = await listen(createMcp({
    store,
    api: createApi({ origin: "https://read.test", keyring, fetch: fakeApi({ instead: everyPlayer }).fetch, clock: () => NOW }),
    siteOrigin: SITE,
    address: ADDRESS,
    tokens: createTokenVerifier({ issuer: ISSUER, address: ADDRESS, clock: () => NOW, fetch: async () => json(issuer.jwks) }),
    clock: () => NOW,
    log: (line) => logs.push(line),
  }));
});
after(async () => {
  await server?.close();
  await pool?.end();
  await db?.end();
});

async function connect(bearer, mode = "legacy") {
  const client = new Client({ name: "test", version: "1" }, { versionNegotiation: { mode }, logger: {} });
  await client.connect(new StreamableHTTPClientTransport(server.url, { requestInit: { headers: { authorization: `Bearer ${bearer}` } } }));
  return client;
}
/** The answer « Autoriser » gives on the site (dashboard/frontend/src/components/Authorize.jsx). */
const letIn = (id, clientId = APP) => account(id, "POST", "/account/apps", { clientId, name: "Claude", host: "claude.ai" });
const counted = async () => (await db.query("SELECT coalesce(sum(calls), 0)::int AS n FROM account.mcp_usage WHERE account_id = $1", [PRO])).rows[0].n;

test("M19 a key made in « Mon compte » opens the server, is counted, reaches its limit, and closes when revoked", { skip }, async () => {
  const made = await account(PRO, "POST", "/account/keys", { name: "Claude" });
  assert.equal(made.status, 201);
  for (const mode of ["legacy", "auto"]) {
    const client = await connect(made.body.key, mode);
    const before_ = await counted();
    assert.equal((await client.listTools()).tools.length, Object.keys(TOOLS).length);
    assert.equal(await counted(), before_, "listing is free");
    const result = await client.callTool({ name: "classement", arguments: { competition: "Ligue 1" } });
    assert.ok(!result.isError);
    assert.equal(await counted(), before_ + 1);
    await client.close();
  }
  const listed = await account(PRO, "GET", "/account/keys");
  assert.equal(listed.body.keys[0].lastUsedOn, new Date().toISOString().slice(0, 10));
  assert.equal(listed.body.left.hour, MCP_PLANS[3].hour - 2);

  const client = await connect(made.body.key);
  await db.query("UPDATE account.mcp_usage SET calls = $2 WHERE account_id = $1", [PRO, MCP_PLANS[3].hour]);
  const full = await client.callTool({ name: "classement", arguments: { competition: "Ligue 1" } });
  assert.equal(full.isError, true);
  assert.match(full.content[0].text, new RegExp(`Limite de ${MCP_PLANS[3].hour} appels par heure`));
  assert.equal(await counted(), MCP_PLANS[3].hour, "a refused call is not counted");
  await db.query("DELETE FROM account.mcp_usage");

  assert.deepEqual((await account(PRO, "POST", "/account/keys/revoke", { id: made.body.id })).body, { revoked: true });
  await assert.rejects(client.callTool({ name: "classement", arguments: { competition: "Ligue 1" } }));
  await assert.rejects(connect(made.body.key));
  assert.ok(!logs.join().includes(made.body.key) && !logs.join().includes(PRO));
});

test("M20 an access token opens it for its own account, at its plan of the moment", { skip }, async () => {
  const forecast = async (client) => {
    const { isError, content } = await client.callTool({ name: "prevision_match", arguments: { match: "m_aaaaa3" } });
    assert.ok(!isError, content[0].text);
    return JSON.parse(content[0].text);
  };
  for (const id of [PRO, FREE]) assert.deepEqual((await letIn(id)).body, { isNew: true });
  const client = await connect(issuer.token({ sub: PRO }), "auto");
  assert.ok((await forecast(client)).buts_attendus);
  const free = await forecast(await connect(issuer.token({ sub: FREE })));
  assert.deepEqual([Boolean(free.chances_pourcent), "buts_attendus" in free, /hors de l'offre de ce compte\.$/.test(free.reserve)], [true, false, true]);
  // The plan ends while the application stays connected: the next call reads the public half.
  await db.query("DELETE FROM account.grants WHERE account_id = $1", [PRO]);
  assert.ok(!("buts_attendus" in (await forecast(client))));
});

test("M21 somebody who signs up from the application is counted like the others; an erased account stays closed", { skip }, async () => {
  const held = async (id) => (await db.query("SELECT 1 FROM account.accounts WHERE account_id = $1", [id])).rowCount;
  await assert.rejects(connect(issuer.token({ sub: "acc-new" })));
  assert.equal(await held("acc-new"), 0, "a token alone opens nothing and writes nothing");
  assert.equal((await letIn("acc-new")).status, 200);
  const client = await connect(issuer.token({ sub: "acc-new" }));
  assert.ok(!(await client.callTool({ name: "ballon_or", arguments: {} })).isError);
  await db.query("DELETE FROM account.accounts WHERE account_id = 'acc-new'");
  await db.query("INSERT INTO account.erasures (account_id) VALUES ('acc-new')");
  await assert.rejects(client.callTool({ name: "ballon_or", arguments: {} }));
  assert.equal(await held("acc-new"), 0);
});

test("M24 « Déconnecter » closes the server to one application, from its next request, and leaves the others and the keys", { skip }, async () => {
  const OTHER = "https://other.test/client.json";
  const ask = (client) => client.callTool({ name: "ballon_or", arguments: {} });
  for (const clientId of [APP, OTHER]) await letIn(PRO, clientId);
  const key = await connect((await account(PRO, "POST", "/account/keys", { name: "Mac" })).body.key);
  const [one, other] = await Promise.all([APP, OTHER].map((client_id) => connect(issuer.token({ sub: PRO, client_id }))));
  for (const client of [one, other, key]) assert.ok(!(await ask(client)).isError);
  const { apps } = (await account(PRO, "GET", "/account/keys")).body;
  assert.deepEqual(apps.map((app) => app.clientId).sort(), [APP, OTHER].sort());
  assert.ok(apps.every((app) => app.name === "Claude" && app.host === "claude.ai" && app.lastUsedOn === new Date().toISOString().slice(0, 10)));

  assert.deepEqual((await account(PRO, "POST", "/account/apps/remove", { clientId: APP })).body, { removed: true });
  await assert.rejects(ask(one));
  // A token renewed since is a new one, for the same application.
  await assert.rejects(connect(issuer.token({ sub: PRO, iat: NOW })));
  for (const client of [other, key]) assert.ok(!(await ask(client)).isError);
  // Somebody else's agreement is their own.
  assert.ok(!(await ask(await connect(issuer.token({ sub: FREE })))).isError);
  // Let in again, it works again.
  await letIn(PRO);
  assert.ok(!(await ask(one)).isError);
});

test("M41 a program that turns the pages to copy the players stops at the day's limit, one call after the other or all at once", { skip }, async () => {
  const limit = MCP_RECORDS[1].day;
  const copy = async (id, { isAtOnce }) => {
    await letIn(id);
    const client = await connect(issuer.token({ sub: id }));
    const given = new Set();
    let refusals = 0;
    const turn = async (page) => {
      const { isError, content, _meta } = await client.callTool({ name: "meilleurs_joueurs", arguments: { statistique: "buts", limite: 20, page } });
      if (isError) {
        assert.match(content[0].text, new RegExp(`Limite de ${limit} joueurs, clubs et matchs différents par jour`));
        return void refusals++;
      }
      for (const [found] of (content[0].text + JSON.stringify(_meta ?? "")).matchAll(/p_\d{6}/g)) given.add(found);
    };
    const pages = Array.from({ length: 30 }, (_, i) => i + 1);
    if (isAtOnce) await Promise.all(pages.map(turn));
    else for (const page of pages) await turn(page);
    return { client, given: given.size, refusals };
  };
  for (const [id, isAtOnce] of [["acc-copy-1", false], ["acc-copy-2", true]]) {
    const { client, given, refusals } = await copy(id, { isAtOnce });
    // 30 pages of 20 and a chart of 50 would be 630: the limit, within the count's 5 %, and the answer that reaches it.
    assert.ok(given >= limit * 0.95 && given <= limit * 1.05 + 20, `${id}: ${given} players`);
    assert.ok(refusals >= 10, `${id}: ${refusals} refusals`);
    // What it already read is closed too, for the day; what it may do stays in sight.
    assert.equal((await client.callTool({ name: "ballon_or", arguments: {} })).isError, true);
    assert.equal((await client.listTools()).tools.length, Object.keys(TOOLS).length);
  }
  assert.ok(logs.some((line) => JSON.parse(line).reason === "RECORDS_REACHED") && !logs.join().includes("acc-copy"));
});

test("M42 a person who asks the same thing all day is never held back", { skip }, async () => {
  const id = "acc-daily";
  await letIn(id);
  const client = await connect(issuer.token({ sub: id }));
  for (let i = 0; i < 20; i++) assert.ok(!(await client.callTool({ name: "meilleurs_joueurs", arguments: { statistique: "buts", limite: 20 } })).isError);
  const { rows } = await db.query("SELECT bit_count(seen)::int AS n FROM account.mcp_records WHERE account_id = $1", [id]);
  assert.ok(rows.length === 1 && rows[0].n <= 50, JSON.stringify(rows));
});
