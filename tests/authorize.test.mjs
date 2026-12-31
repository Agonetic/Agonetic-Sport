// Adding Agonetic Sport to an AI (/plugins) and letting it in (/autoriser), browser side: src/services/authorize.js,
// src/i18n/plugins-server.js, dashboard/shared/plugins.js. The whole sign-in, with a real OAuth server and a real MCP
// client, is tests/e2e/accounts/plugin.e2e.mjs.
//  R1 a request is Neon's signed query, given back as it came; unsigned, without its client or out of time, it is none.
//  R2 the page says where the person goes back to: a site by its host, whatever the name the application gave itself.
//  R3 a request kept while the person signs in survives a reload; without storage, nothing breaks.
//  R4 the account lets an application in before Neon does, under a name a person can read; what Neon then refuses is undone,
//     unless it was in already.
//  R5 what Neon still holds of an application the account took out is erased, so that it asks again if it comes back.
//  P1 every language has every text, with the same holes.
//  P2 the address of the server is in Claude's own link; nothing else of the site's is.
//  P3 the pages exist only while the MCP server is on, and no search engine is sent to the agreement's.
//  P4 OpenAI's proof of the domain is the setting's value alone, and a 404 without it.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { AUTHORIZE_PATH, ENTER_PATH, forgetOthers, keepRequest, keptRequest, letIn, nameOf, requestOf, returnOf } from "../dashboard/frontend/src/services/authorize.js";
import { authorizeCopy, pluginsCopy } from "../dashboard/frontend/src/i18n/plugins-server.js";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";
import { PLUGINS } from "../dashboard/shared/plugins.js";

const FRONTEND = new URL("../dashboard/frontend/", import.meta.url);
const read = (path) => fs.readFileSync(new URL(path, FRONTEND), "utf8");
const holes = (text) => (text.match(/\{\w+\}/g) || []).sort().join();
const NOW = 1_800_000_000_000;
const QUERY = "client_id=c_1&redirect_uri=https%3A%2F%2Fclaude.ai%2Fapi%2Fmcp%2Fauth_callback&scope=openid+offline_access&state=a%2Bb&exp=1800000600&sig=x%2Fy%3D";

test("R1 a request is a signed query, given back as it came", () => {
  const request = requestOf(`?${QUERY}`, NOW);
  assert.equal(request.query, QUERY);
  assert.equal(request.clientId, "c_1");
  assert.deepEqual([...request.scopes], ["openid", "offline_access"]);
  assert.equal(request.returns, "claude.ai");
  assert.deepEqual([...requestOf("client_id=c&exp=1800000600&sig=x", NOW).scopes], []);
  for (const bad of ["", null, undefined, "?", QUERY.replace(/&sig=.*/, ""), QUERY.replace("client_id=c_1&", ""), QUERY.replace("exp=1800000600&", ""), QUERY.replace("1800000600", "abc"), QUERY.replace("1800000600", "1800000000")]) assert.equal(requestOf(bad, NOW), null, String(bad));
});

test("R2 where the person goes back to", () => {
  assert.equal(returnOf("https://claude.ai.evil.example/api"), "claude.ai.evil.example");
  assert.equal(returnOf("https://claude.ai@evil.example/"), "evil.example");
  assert.equal(returnOf("https://chatgpt.com:8443/x"), "chatgpt.com:8443");
  assert.equal(returnOf("http://evil.example/x"), "evil.example");
  for (const device of ["http://localhost:3118/callback", "http://127.0.0.1:9/x", "http://[::1]:9/x", "https://localhost/x", "cursor://anysphere/callback"]) assert.equal(returnOf(device), "local", device);
  for (const none of ["", null, undefined, "/relative"]) assert.equal(returnOf(none), null);
});

test("R3 a request kept survives a reload", (t) => {
  const saved = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  t.after(() => (saved ? Object.defineProperty(globalThis, "sessionStorage", saved) : delete globalThis.sessionStorage));
  const kept = new Map();
  const set = (value) => Object.defineProperty(globalThis, "sessionStorage", { configurable: true, ...value });
  set({ value: { getItem: (key) => kept.get(key) ?? null, setItem: (key, text) => kept.set(key, text), removeItem: (key) => kept.delete(key) } });
  keepRequest(QUERY);
  assert.deepEqual([...kept.keys()], ["vega.authorize"]);
  assert.equal(keptRequest(), QUERY);
  assert.equal(keptRequest(), QUERY);
  // A browser that refuses its storage throws on the name itself.
  set({ get() { throw new Error("SecurityError"); } });
  keepRequest(QUERY);
  assert.equal(keptRequest(), "");
});

test("R4 the account lets an application in, then Neon", async () => {
  const request = requestOf(QUERY, NOW);
  const play = ({ isNew = true, refuses } = {}) => {
    const done = [];
    const call = async (method, path, { body }) => {
      done.push([method, path, body]);
      if (refuses === "account") throw Object.assign(new Error("full"), { code: "APPS_LIMIT" });
      return { isNew };
    };
    const consent = async () => {
      done.push("consent");
      if (refuses === "neon") throw new Error("neon");
    };
    return { done, work: letIn(request, "Claude", { call, consent }) };
  };
  const enter = ["POST", "/apps", { clientId: "c_1", name: "Claude", host: "claude.ai" }];
  const leave = ["POST", "/apps/remove", { clientId: "c_1" }];
  const good = play();
  await good.work;
  assert.deepEqual(good.done, [enter, "consent"]);
  const full = play({ refuses: "account" });
  await assert.rejects(full.work, { code: "APPS_LIMIT" });
  assert.deepEqual(full.done, [enter]);
  const refused = play({ refuses: "neon" });
  await assert.rejects(refused.work, /neon/);
  assert.deepEqual(refused.done, [enter, "consent", leave]);
  const known = play({ refuses: "neon", isNew: false });
  await assert.rejects(known.work, /neon/);
  assert.deepEqual(known.done, [enter, "consent"]);
  // An application of the device has no host to say.
  const sent = [];
  await letIn({ ...request, returns: "local" }, "Claude Code", { call: async (...asked) => (sent.push(asked), {}), consent: async () => {} });
  assert.equal(sent[0][2].body.host, null);

  // The store takes a name of 80 characters at most, with nothing hidden in it (backend/account/src/apps.mjs).
  assert.equal(nameOf("  Cla\u202eude\n Code\u0000 "), "Claude Code");
  assert.equal([...nameOf("🏟".repeat(200))].length, 80);
  for (const none of ["", "  \u200b ", null, undefined, 3]) assert.equal(nameOf(none), "");
});

test("R5 what Neon holds of an application taken out is erased", async () => {
  const erased = [];
  const held = [{ id: "1", clientId: "in" }, { id: "2", clientId: "out" }, { id: "3", clientId: "out" }];
  const oauth2 = { getConsents: async () => ({ data: held }), deleteConsent: async ({ id }) => (erased.push(id), {}) };
  await forgetOthers(async () => ({ oauth2 }), [{ clientId: "in" }]);
  assert.deepEqual(erased, ["2", "3"]);
  // Neon out of reach, or its OAuth server off: the account's own list has decided already.
  await forgetOthers(async () => ({ oauth2: { getConsents: async () => ({ error: { status: 404 } }) } }), []);
  await forgetOthers(async () => ({ oauth2: { getConsents: async () => { throw new Error("down"); } } }), []);
  await forgetOthers(async () => null, []);
  // A list the account could not give erases nothing.
  await forgetOthers(async () => ({ oauth2 }), undefined);
  assert.equal(erased.length, 2);
});

test("P1 the texts, in every language", () => {
  const flat = (value, at = "") => (typeof value === "string" ? [[at, value]] : Object.entries(value).flatMap(([key, v]) => flat(v, `${at}.${key}`)));
  for (const of of [pluginsCopy, authorizeCopy]) {
    const reference = new Map(flat(of("fr")));
    for (const lang of SUPPORTED_LANGUAGES) {
      const texts = flat(of(lang));
      assert.deepEqual(texts.map(([key]) => key).sort(), [...reference.keys()].sort(), lang);
      for (const [key, value] of texts) {
        assert.ok(value.trim(), `${lang} ${key}`);
        assert.equal(holes(value), holes(reference.get(key)), `${lang} ${key}`);
      }
    }
  }
  for (const { id } of PLUGINS) assert.ok(pluginsCopy("fr").apps[id].steps.length, id);
});

test("P2 the links to the applications", () => {
  const address = "https://app.agonetic.com/mcp";
  const link = new URL(PLUGINS.find(({ id }) => id === "claude").add(address));
  assert.equal(link.origin + link.pathname, "https://claude.ai/customize/connectors");
  assert.deepEqual(Object.fromEntries(link.searchParams), { modal: "add-custom-connector", connectorName: "Agonetic Sport", connectorUrl: address });
  for (const { add } of PLUGINS) if (add) assert.equal(new URL(add(address)).protocol, "https:");
});

test("P3 the pages only while the server is on", () => {
  for (const path of ["plugins", "autoriser", "autoriser/connexion"]) assert.match(read(`app/(locale)/loc/[lang]/${path}/page.jsx`), /if \(!mcpOn\(\)\) notFound\(\);/, path);
  const listed = read("proxy.js");
  for (const path of [AUTHORIZE_PATH, ENTER_PATH, "/plugins"]) assert.ok(listed.includes(`"${path}"`), path);
  assert.ok(read("app/robots.js").includes(`"${AUTHORIZE_PATH}"`));
  assert.match(read("src/views/AuthorizePage.jsx"), /robots: \{ index: false \}/);
});

test("P4 OpenAI's proof of the domain", async (t) => {
  const { GET } = await import("../dashboard/frontend/app/.well-known/openai-apps-challenge/route.js");
  const saved = process.env.OPENAI_APPS_CHALLENGE;
  t.after(() => {
    if (saved === undefined) delete process.env.OPENAI_APPS_CHALLENGE;
    else process.env.OPENAI_APPS_CHALLENGE = saved;
  });
  delete process.env.OPENAI_APPS_CHALLENGE;
  assert.equal((await GET()).status, 404);
  process.env.OPENAI_APPS_CHALLENGE = "tok_123";
  const answer = await GET();
  assert.equal(answer.status, 200);
  assert.match(answer.headers.get("content-type"), /^text\/plain/);
  assert.equal(await answer.text(), "tok_123");
});
