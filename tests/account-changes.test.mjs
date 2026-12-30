// A save of long lists goes as what changed in them (VI-38, docs/COMPTES_SITE.md section 5, C1 to C8). The browser's
// client (account-sync.js), the site's route (account-proxy.js) and an account API that keeps one document, as
// PostgreSQL's jsonb gives it back: its keys in another order.
//  C1 one star in 4,900 favourites sends a few hundred bytes, which outlive the page; the account holds the whole.
//  C2 whatever changed, the account holds what a whole save would have written.
//  C3 another device wrote meanwhile: refused before anything is written, then merged as before.
//  C4 the answer lost, then another star: nothing lost, nothing twice, nothing back.
//  C5 a site that does not know changes, or whose lists are not those the browser means: the lists go whole.
//  C6 a short document goes whole, as before; so does a first one.
//  C7 the account API failing at either half: its answer, and nothing written by halves.
//  C8 a request made by hand cannot grow the document nor write another.
import test from "node:test";
import assert from "node:assert/strict";
import { applyChanges, changesOf, CHANGES_TYPE } from "../dashboard/frontend/src/services/account-changes.js";
import { createAccountAdapter, createAccountApi, MERGED_KEY, UNSENT_KEY } from "../dashboard/frontend/src/services/account-sync.js";
import { handleAccountRequest } from "../dashboard/frontend/src/server/account-proxy.js";
import { createPreferencesSync, validateContract, fromContract } from "../dashboard/frontend/src/services/user-preferences.js";

import { setImmediate } from "node:timers/promises";
import { mount, tree } from "./support/render-tree.mjs";
import { React, defaultI18nStub } from "./support/render-component.mjs";
import * as researchStorage from "../dashboard/frontend/src/services/research-storage.js";

const SITE = "https://app.agonetic.com";
const JWT = "eyJhbGciOiJFZERTQSJ9.eyJzdWIiOiJhIn0.c2ln";
const id = (i) => `p_${(100000 + i).toString(36)}`;
const player = (i, more = {}) => ({ id: id(i), kind: "players", name: `Joueur Numéro ${i}`, season: "2026/2027", imageUrl: `https://cdn.example/${"0123456789abcdef".repeat(4)}/${i}.webp`, ...more });
const players = (from, to) => Array.from({ length: to - from }, (_, i) => player(from + i));
const listOf = (entries, more = {}) => ({ id: "main", name: "Ma sélection", entries, ...more });
const contract = (values = {}) => validateContract({ v: 1, ...values });
const withPlayers = (...entries) => contract({ lists: [listOf(entries)] });
const idsOf = (c) => c.lists.flatMap((list) => list.entries.map((entry) => entry.id));
/** As jsonb gives an object back: shorter keys first. */
const jsonb = (value) =>
  Array.isArray(value) ? value.map(jsonb)
  : value && typeof value === "object" ? Object.fromEntries(Object.keys(value).sort((a, b) => a.length - b.length || (a < b ? -1 : 1)).map((key) => [key, jsonb(value[key])]))
  : value;

/** The account API: one document, its revision, If-Match. `fail(method)`: an answer in its place. */
function accountApi(document) {
  const api = { document: jsonb(document), revision: 1, calls: [], fail: null, before: null };
  const answer = (status, body) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  api.fetch = async (url, init) => {
    api.calls.push(init.method);
    const failure = api.fail?.(init.method);
    if (failure) return answer(...failure);
    if (init.method === "GET") return answer(200, { contract: api.document, revision: api.revision });
    api.before?.();
    assert.equal(init.headers["content-type"], "application/json");
    const ifMatch = init.headers["if-match"];
    if (ifMatch !== undefined && Number(ifMatch) !== api.revision) return answer(409, { ok: false, revision: api.revision, error: { code: "STALE", message: "x", retry: false } });
    api.document = jsonb(JSON.parse(init.body));
    return answer(200, { revision: ++api.revision });
  };
  return api;
}
const relay = (api) => (request) =>
  handleAccountRequest(request, { features: { auth: true, sync: true }, upstream: "https://abc.lambda-url.us-east-2.on.aws", getToken: async () => ({ token: JWT }), fetch: api.fetch, tokenCoalescer: null });
/** The browser's client, through the site's route. `sent`: what left the browser; `mute`: its answers are lost. */
function browser(api, site = relay(api)) {
  const wire = { sent: [], mute: false };
  wire.api = createAccountApi({
    async fetch(url, init) {
      if (init.method === "PUT") wire.sent.push({ type: init.headers["content-type"], length: init.body.length, keepalive: Boolean(init.keepalive) });
      const response = await site(new Request(`${SITE}${url}`, { method: init.method, headers: { ...init.headers, "sec-fetch-site": "same-origin", origin: SITE }, body: init.body }));
      if (wire.mute && init.method === "PUT") throw new TypeError("connection lost");
      return response;
    },
  });
  return wire;
}
async function signedIn(api, start, site) {
  const wire = browser(api, site);
  const map = new Map([[MERGED_KEY, '["acc-1"]']]);
  const storage = { getItem: (k) => map.get(k) ?? null, setItem: (k, v) => map.set(k, v), removeItem: (k) => map.delete(k) };
  const page = { local: start };
  const adapter = createAccountAdapter({ api: wire.api, accountId: "acc-1", readLocal: () => page.local, storage });
  page.local = await adapter.load();
  const choose = (next) => ((page.local = next), adapter.keep());
  return { wire, adapter, page, choose, save: async () => (page.local = (await adapter.save(page.local)) ?? page.local) };
}

test("C1 one star in 4,900: a few hundred bytes, sent even if the page closes, and the account holds all of it", async () => {
  const start = withPlayers(...players(0, 4900));
  const api = accountApi(start);
  const one = await signedIn(api, start);
  const next = withPlayers(...players(0, 4900), player(9000));
  one.choose(next);
  await one.save();
  assert.equal(one.wire.sent.length, 1);
  assert.ok(one.wire.sent[0].length < 2000, `${one.wire.sent[0].length} characters`);
  assert.equal(one.wire.sent[0].keepalive, true);
  assert.deepEqual(validateContract(api.document), next);
  assert.equal(api.revision, 2);
  // Taken off again, from the middle: as short.
  one.choose(withPlayers(...players(0, 2000), ...players(2001, 4900), player(9000)));
  await one.save();
  assert.ok(one.wire.sent[1].length < 2000);
  assert.deepEqual(validateContract(api.document), one.page.local);
});

test("C2 a fresh snapshot can reuse unchanged entries without serializing them individually", (t) => {
  const held = withPlayers(player(1), player(2, { replaces: true, scope: { leagues: ["l_abc123", "l_def456"] } }), player(3));
  const to = structuredClone(held);
  to.lists[0].entries.shift();
  const stringify = t.mock.method(JSON, "stringify");
  const changes = changesOf(held, to);
  assert.deepEqual(changes.contract.lists[0].entries, [[1, 2]]);
  assert.equal(stringify.mock.calls.filter((call) => call.arguments[0]?.kind === "players").length, 0);
  assert.deepEqual(applyChanges(held.lists, changes), to);
});

test("C2 editing each player sends the changed data without serializing every comparison", (t) => {
  const held = withPlayers(player(1), player(2, { scope: { leagues: ["l_abc123"] } }), player(3));
  const to = structuredClone(held);
  const entries = to.lists[0].entries;
  entries[0].name = "Équipe 🏆";
  entries[1].scope.leagues[0] = "l_def456";
  entries[2].scope.venue = "away";
  const stringify = t.mock.method(JSON, "stringify");
  const changes = changesOf(held, to);
  assert.deepEqual(changes.contract.lists[0].entries, entries);
  assert.equal(stringify.mock.calls.filter((call) => call.arguments[0]?.kind === "players").length, 0);
  assert.deepEqual(applyChanges(held.lists, changes), to);
});

test("C2 a reference means exactly the same JSON, including field order and the full scope", () => {
  const held = withPlayers(player(1, { name: "Équipe 🏆", scope: { leagues: ["l_abc123", "l_def456"] } }));
  const [entry] = held.lists[0].entries;
  const reversed = (value) => Object.fromEntries(Object.entries(value).reverse());
  for (const next of [
    reversed(entry), { ...entry, scope: reversed(entry.scope) },
    { ...entry, scope: { ...entry.scope, leagues: [...entry.scope.leagues].reverse() } },
    { ...entry, scope: { ...entry.scope, future: true } },
    { ...entry, replaces: true }, { ...entry, future: { score: 0 } }, { ...entry, future: undefined },
  ]) {
    const to = { ...held, lists: [listOf([next])] };
    const changes = changesOf(held, to);
    const identical = JSON.stringify(entry) === JSON.stringify(next);
    assert.deepEqual(changes.contract.lists[0].entries, identical ? [[0, 1]] : [next]);
    assert.equal(JSON.stringify(applyChanges(held.lists, changes)), JSON.stringify(to));
  }
});

test("C2 whatever changed, the account holds what a whole save writes", () => {
  let seed = 7;
  const random = (n) => ((seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff) >>> 8) % n;
  let held = contract({ lists: [listOf(players(0, 60)), { id: "l2", name: "Deux", entries: players(20, 40) }] });
  for (let round = 0; round < 400; round++) {
    const next = structuredClone(held);
    for (let step = 0; step <= random(4); step++) {
      const list = next.lists[random(next.lists.length)];
      const at = random(list.entries.length + 1);
      const turn = random(9);
      if (turn < 3) list.entries.push(player(100 + random(900)));
      else if (turn < 5) list.entries.splice(at, 1 + random(5));
      else if (turn === 5) list.entries.unshift(...list.entries.splice(at, 3));
      else if (turn === 6 && list.entries[at]) Object.assign(list.entries[at], random(2) ? { season: "2025/2026" } : { replaces: true });
      else if (turn === 7) next.lists.push({ id: `n${round}${step}`, name: "Neuve", entries: players(random(50), 60) });
      else if (next.lists.length > 1) next.lists.splice(random(next.lists.length), 1);
      next.theme = ["light", "dark", null][random(3)];
    }
    const to = validateContract(next);
    const sent = JSON.parse(JSON.stringify(changesOf(held, to)));
    assert.deepEqual(applyChanges(validateContract(jsonb(held)).lists, sent), to);
    held = to;
  }
});

test("C3 two devices: the second is refused before anything is written, then merged", async () => {
  const start = withPlayers(...players(0, 300));
  const api = accountApi(start);
  const phone = await signedIn(api, start),
    computer = await signedIn(api, start);
  phone.choose(withPlayers(...players(1, 300), player(5000)));
  await phone.save();
  api.calls.length = 0;
  computer.choose(withPlayers(...players(0, 299), player(6000)));
  await computer.save();
  // Asked for the account's, refused; the browser reads it, merges, and sends what changed in that one.
  assert.deepEqual(api.calls, ["GET", "GET", "GET", "PUT"]);
  assert.deepEqual(idsOf(validateContract(api.document)), [...players(1, 299), player(5000), player(6000)].map((entry) => entry.id));
  assert.ok(computer.wire.sent.every((put) => put.type === CHANGES_TYPE && put.length < 5000));
  // A write between the route's read and its save is still refused by the account API.
  api.before = () => ((api.before = null), (api.document = jsonb(withPlayers(...players(1, 299), player(5000), player(6000), player(7000)))), api.revision++);
  computer.choose(withPlayers(...players(1, 299), player(5000), player(6000), player(8000)));
  await computer.save();
  assert.deepEqual(idsOf(validateContract(api.document)).slice(-4), [5000, 6000, 7000, 8000].map(id));
});

test("C4 the answer is lost: the star given is there once, the one taken off stays off", async () => {
  const start = withPlayers(...players(0, 300));
  const api = accountApi(start);
  const one = await signedIn(api, start);
  one.wire.mute = true;
  one.choose(withPlayers(...players(0, 300), player(5000)));
  await assert.rejects(one.save());
  assert.equal(api.revision, 2, "it arrived");
  one.wire.mute = false;
  one.choose(withPlayers(...players(0, 300), player(6000)));
  await one.save();
  assert.deepEqual(idsOf(validateContract(api.document)), [...players(0, 300), player(6000)].map((entry) => entry.id));
});

test("C5 the lists go whole to a site that cannot read changes, and to one that holds others", async (t) => {
  const start = withPlayers(...players(0, 300));
  const next = withPlayers(...players(0, 300), player(5000));
  await t.test("another release answers: it refuses the type", async () => {
    const api = accountApi(start);
    const now = relay(api);
    const older = async (request) => (request.headers.get("content-type") === CHANGES_TYPE ? new Response(JSON.stringify({ ok: false, error: { code: "UNSUPPORTED_MEDIA_TYPE", message: "Corps JSON attendu.", retry: false } }), { status: 415 }) : now(request));
    const one = await signedIn(api, start, older);
    one.choose(next);
    await one.save();
    assert.deepEqual(one.wire.sent.map((put) => put.type), [CHANGES_TYPE, "application/json"]);
    assert.deepEqual(validateContract(api.document), next);
    one.choose(start);
    await one.save();
    assert.equal(one.wire.sent.length, 3, "not asked again");
    assert.deepEqual(validateContract(api.document), start);
  });
  await t.test("a 403 page is not evidence that the route wants a larger body", async () => {
    const api = accountApi(start);
    const now = relay(api);
    const one = await signedIn(api, start, async (request) => (request.headers.get("content-type") === CHANGES_TYPE ? new Response("<html>", { status: 403 }) : now(request)));
    one.choose(next);
    await assert.rejects(one.save(), { status: 403 });
    assert.deepEqual(validateContract(api.document), start);
    assert.deepEqual(one.wire.sent.map((put) => put.type), [CHANGES_TYPE]);
  });
  await t.test("the same revision, another list", async () => {
    const api = accountApi(start);
    const one = await signedIn(api, start);
    api.document = jsonb(withPlayers(...players(0, 299), player(299, { name: "Autrement" })));
    one.choose(next);
    await one.save();
    assert.deepEqual(one.wire.sent.map((put) => put.type), [CHANGES_TYPE, "application/json"]);
    assert.deepEqual(validateContract(api.document), next);
  });
});

test("C6 a short document goes whole in one request, and so does the first one", async () => {
  const start = withPlayers(...players(0, 25));
  const api = accountApi(start);
  const one = await signedIn(api, start);
  api.calls.length = 0;
  one.choose(withPlayers(...players(0, 26)));
  await one.save();
  assert.deepEqual([one.wire.sent[0].type, one.wire.sent[0].keepalive, api.calls], ["application/json", true, ["PUT"]]);
  const { api: client, sent } = browser(api);
  await client.putPreferences(withPlayers(...players(0, 300)));
  assert.equal(sent[0].type, "application/json");
});

test("C7 the account API fails at either half: its answer, nothing written", async () => {
  const start = withPlayers(...players(0, 300));
  const changes = JSON.stringify(changesOf(start, withPlayers(...players(0, 301))));
  const put = (api, headers = { "if-match": "1" }, path = "/api/account/preferences") =>
    relay(api)(new Request(`${SITE}${path}`, { method: "PUT", headers: { "content-type": CHANGES_TYPE, "sec-fetch-site": "same-origin", ...headers }, body: changes }));
  for (const half of ["GET", "PUT"])
    for (const [status, code] of [[503, "STORE_UNAVAILABLE"], [401, "SESSION_EXPIRED"], [410, "ACCOUNT_ERASED"]]) {
      const api = accountApi(start);
      api.fail = (method) => method === half && [status, { ok: false, error: { code, message: "m", retry: false } }];
      const response = await put(api);
      assert.equal(response.status, status);
      assert.equal((await response.json()).error.code, code);
      assert.equal(response.headers.get("cache-control"), "no-store");
      assert.equal(api.revision, 1);
    }
  // From another site, without a revision, or anywhere else: refused, nothing asked.
  for (const [headers, path, status] of [[{ "if-match": "1", "sec-fetch-site": "cross-site" }, undefined, 403], [{}, undefined, 422]]) {
    const api = accountApi(start);
    assert.equal((await put(api, headers, path)).status, status);
    assert.deepEqual(api.calls, []);
  }
  const api = accountApi(start);
  const order = await relay(api)(new Request(`${SITE}/api/account/checkout`, { method: "POST", headers: { "content-type": CHANGES_TYPE, "sec-fetch-site": "same-origin" }, body: "{}" }));
  assert.equal(order.status, 415);
});

test("C8 a request made by hand: refused, nothing written", async () => {
  const start = withPlayers(...players(0, 300));
  const good = changesOf(start, withPlayers(...players(0, 301)));
  const withEntries = (entries) => ({ ...good, contract: { ...good.contract, lists: [listOf(entries)] } });
  for (const body of [
    "{", "null", "[]", "{}",
    JSON.stringify({ ...good, check: "0" }),
    JSON.stringify({ contract: good.contract }),
    ...[[[0, 300], [0, 300]], [[0, 301]], [[-1, 2]], [[0, 0]], [["0", "1"]], [[0]], [null], [[0, 1e9]]].map((entries) => JSON.stringify(withEntries(entries))),
  ]) {
    const api = accountApi(start);
    const response = await relay(api)(new Request(`${SITE}/api/account/preferences`, { method: "PUT", headers: { "content-type": CHANGES_TYPE, "if-match": "1", "sec-fetch-site": "same-origin" }, body }));
    assert.equal(response.status, 422, body.slice(0, 80));
    assert.equal((await response.json()).error.code, "CHANGES_REFUSED");
    assert.deepEqual(api.calls, ["GET"]);
  }
});

async function drain() {
  for (let turn = 0; turn < 4; turn++) await setImmediate();
}

function stores(start) {
  const values = new Map([
    [MERGED_KEY, '["acc-1"]'],
    [researchStorage.RESEARCH_KEY, JSON.stringify(fromContract(start).research)],
  ]);
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  };
}

// A real mounted bookmark and provider, the browser's preference stores and the account proxy.
// Only the wire and the passing of the debounce delay are under test control.
async function bookmarks(t, count, { firstSignIn = false, remote } = {}) {
  const page = await mount(t), start = remote || withPlayers(...players(0, count)), account = accountApi(start);
  const local = window.localStorage = stores(start), wire = browser(account);
  if (firstSignIn) {
    local.removeItem(MERGED_KEY);
    local.setItem(researchStorage.RESEARCH_KEY, JSON.stringify(fromContract(withPlayers(player(9000))).research));
  }
  let star, research, sync, alarm;
  const empty = { __esModule: true, default: () => null };
  const load = tree({
    react: {
      ...React,
      createElement(type, props, ...children) {
        if (type === "button" && props.className?.includes("research-bookmark")) star = props;
        return React.createElement(type, props, ...children);
      },
    },
    "services/research-storage.js": researchStorage,
    "hooks/FootballContext.jsx": {}, "components/UI.jsx": {}, "components/Icon.jsx": empty,
    "components/PageFeedback.jsx": empty, "next/link": empty, "i18n/I18nProvider.jsx": defaultI18nStub,
  });
  const { ResearchProvider, useResearch } = load("hooks/ResearchContext.jsx");
  const { BookmarkButton } = load("components/ResearchUI.jsx");
  function Screen() {
    research = useResearch();
    React.useEffect(() => { sync?.changed(); }, [research.data]);
    return React.createElement(BookmarkButton, { ...player(9000), compact: true });
  }
  await page.render(React.createElement(ResearchProvider, {}, React.createElement(Screen)));
  const read = () => validateContract({ ...start, lists: research.data.lists, activeList: research.data.activeList });
  sync = createPreferencesSync({
    read, write: (contract) => research.update(() => fromContract(contract).research),
    setTimer: (fn) => (alarm = fn), clearTimer: () => (alarm = null),
  });
  const adapter = createAccountAdapter({ api: wire.api, accountId: "acc-1", readLocal: read, storage: local });
  await page.act(async () => { sync.setAdapter(adapter); await drain(); });
  t.after(() => sync.setAdapter(null));
  const send = () => page.act(async () => { const fire = alarm; alarm = null; fire?.(); await drain(); });
  await send();
  assert.equal(wire.sent.length, 0);
  return {
    account, wire, send, read,
    click: () => page.act(() => star.onClick()),
    selected: () => star["aria-pressed"],
    message: () => research.message,
    removeFirst: () => page.act(() => research.toggleFavorite(player(0))),
    elsewhere: () => browser(account).api.putPreferences(withPlayers(...players(0, count), player(9001)), 1, start),
  };
}

test("C9 an occupied last slot is explained, and removing a star makes room", async (t) => {
  const page = await bookmarks(t, 5000);
  await page.click();
  await page.send();
  assert.equal(page.selected(), false);
  assert.equal(page.wire.sent.length, 0);
  assert.match(page.message(), /liste.*(pleine|complète)/i);
  await page.removeFirst();
  await page.click();
  await page.send();
  assert.equal(page.message(), "");
  assert.equal(page.selected(), true);
  assert.equal(page.account.document.lists[0].entries.length, 5000);
  assert.equal(idsOf(page.account.document).includes(player(0).id), false);
  assert.deepEqual(validateContract(page.account.document), page.read());
});

for (const count of [4998, 4999]) {
  test("C10 two phones compete for the last places in a list of " + count, async (t) => {
    const page = await bookmarks(t, count);
    await page.click();
    assert.equal(page.selected(), true);
    await page.elsewhere();
    await page.send();
    assert.equal(page.selected(), count === 4998);
    assert.ok(idsOf(page.account.document).includes(player(9001).id));
    assert.deepEqual(validateContract(page.account.document), page.read());
    if (count === 4998) assert.equal(page.message(), "");
    else assert.match(page.message(), /liste.*(pleine|complète)/i);
  });
}

for (const stage of ["GET", "PUT"]) {
  test("C11 a 429 during " + stage + " keeps the compact favorite pending until Retry-After", async (t) => {
    const clock = Date.UTC(2027, 3, 10, 12);
    t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: clock });
    const start = withPlayers(...players(0, 500)), account = accountApi(start);
    const original = account.fetch;
    let throttle = false;
    account.fetch = async (url, init) => {
      if (!throttle || init.method !== stage) return original(url, init);
      throttle = false;
      const until = stage === "GET" ? "10" : new Date(clock + 11000).toUTCString();
      return Response.json({ error: { code: "RATE_LIMITED", retry: true } }, {
        status: 429, headers: { "Retry-After": until },
      });
    };
    const storage = stores(start), wire = browser(account);
    let value = start;
    const read = () => value;
    const adapter = createAccountAdapter({ api: wire.api, accountId: "acc-1", readLocal: read, storage });
    const sync = createPreferencesSync({ read, write: (next) => { value = next; } });
    t.after(() => sync.setAdapter(null));
    sync.setAdapter(adapter);
    await drain();
    const pass = async (ms) => { t.mock.timers.tick(ms); await drain(); };
    const update = (...added) => {
      value = withPlayers(...players(0, 500), ...added.map((n) => player(n)));
      sync.changed();
    };
    throttle = true;
    update(9000);
    await pass(1000);
    assert.deepEqual(wire.sent.map((s) => s.type), [CHANGES_TYPE]);
    assert.ok(storage.getItem(UNSENT_KEY));
    assert.equal(account.revision, 1);
    await pass(2000);
    update(9000, 9001);
    sync.leaving();
    await pass(7999);
    assert.equal(wire.sent.length, 1, "neither a new edit nor leaving can bypass a server delay");
    await pass(1);
    assert.deepEqual(validateContract(account.document), value);
    assert.equal(storage.getItem(UNSENT_KEY), null);
    update(9000, 9001, 9002);
    await pass(1000);
    assert.deepEqual(validateContract(account.document), value);
    assert.equal(wire.sent.length, 3);
    assert.ok(wire.sent.every((s) => s.keepalive && s.type === CHANGES_TYPE && s.length < 3000));
  });
}

test("C12 a refusal unrelated to the change format never triggers a full upload", async () => {
  for (const status of [400, 403, 413, 422, 429]) {
    const start = withPlayers(...players(0, 500)), account = accountApi(start);
    const one = await signedIn(account, start);
    account.fail = () => [status, { error: { code: "REFUSED" } }];
    one.choose(withPlayers(...players(0, 500), player(9000)));
    await assert.rejects(one.save(), {status});
    assert.deepEqual(one.wire.sent.map((s) => s.type), [CHANGES_TYPE], String(status));
  }
});

test("C13 an upstream throttle without JSON protects even a sign-out flush", async (t) => {
  const start = withPlayers(...players(0, 500)), account = accountApi(start);
  const original = account.fetch;
  let once = false;
  account.fetch = (url, init) => {
    if (!once) return original(url, init);
    once = false;
    return new Response("rate limit", { status: 429, headers: { "Retry-After": "30" } });
  };
  t.mock.timers.enable({ apis: ["Date"], now: Date.UTC(2027, 3, 10) });
  const one = await signedIn(account, start);
  const next = withPlayers(...players(0, 500), player(9000));
  one.choose(next);
  once = true;
  await assert.rejects(one.save(), {status: 429});
  assert.equal((await one.adapter.flush(next)).ok, false);
  assert.equal(one.wire.sent.length, 1);
  t.mock.timers.tick(30_000);
  assert.equal((await one.adapter.flush(next)).ok, true);
  assert.deepEqual(one.wire.sent.map((s) => s.type), [CHANGES_TYPE, CHANGES_TYPE]);
  assert.deepEqual(validateContract(account.document), next);
});

test("C14 a first sign-in cannot silently lose a local star in an already full account", async (t) => {
  const page = await bookmarks(t, 5000, { firstSignIn: true });
  assert.equal(page.selected(), false);
  assert.match(page.message(), /liste.*(pleine|complète)/i);
  assert.deepEqual(validateContract(page.account.document), page.read());
});

test("C15 changing the active list on first sign-in cannot dismiss a warning that a local list did not fit", async (t) => {
  const remote = contract({ lists: Array.from({length: 100}, (_, i) => listOf([player(i)], { id: "remote-" + i })) });
  const page = await bookmarks(t, 0, { firstSignIn: true, remote });
  assert.equal(page.selected(), false);
  assert.match(page.message(), /listes/i);
  assert.deepEqual(validateContract(page.account.document), page.read());
});
