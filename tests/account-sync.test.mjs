// The account adapter of the preferences sync (VI-38, site side) and its client of /api/account. Written before
// dashboard/frontend/src/services/account-sync.js, from docs/COMPTES_SITE.md section 5:
//  A1 first sign-in, the account empty: the browser's contract is PUT (If-None-Match: *), returned, the marker recorded.
//  A2 first sign-in on this browser, the account holding data: merged, PUT with If-Match only when it differs,
//     returned; the marker recorded only once the account holds it.
//  A3 marker present: the account's contract as it is, nothing written; the marker is per account id.
//  A4 the stores not loaded (readLocal gives null): load rejects, nothing written.
//  A5 an other-version contract: returned unmerged and unwritten (the seam stops and reports).
//  A6 409 on save: reload, three-way merge against the base, PUT with the new revision, 3 rounds at most; the merged
//     contract returned.
//  A7 one request at a time: two saves never overlap, each uses the revision the previous one left.
//  A8 401 is a failed save; 410 is reported (sync stopped).
//  A9 5xx / network: a failed load or save, status « failed », nothing thrown into the UI.
//  A10 onStatus: syncing, synced, failed, stopped.
//  A11 a body the server refuses (413, 400, 422 CONTRACT_*): reported.
//  A12 a change made while the account is still being read is kept, and saved.
//  A13 a change that never left (offline, the API down) is put back and saved at the next visit; a star taken off stays off.
//  A14 the page went while its save was on the way: arrived or refused, the next visit tells which, also when others
//     wrote several times since.
//  A15 at sign-out nothing of it stays, even when a save answers after; a full storage keeps no old change.
//  A16 a change the account refuses for good is not sent again at every page: it would block all the later ones.
//  A17 a second star while the first one's save meets another device's: both stand, and so does what the other added.
//  A18 the answer of a save is lost and the page stays, or the next page opens before that save arrives: a star taken off
//     afterwards, here or elsewhere, stays off; one that never arrived is saved.
// And through the real seam (setPreferencesSync): a 409 merge re-applied to the stores.
import test from "node:test";
import assert from "node:assert/strict";
import {
  AccountApiError,
  MERGED_KEY,
  UNSENT_KEY,
  createAccountAdapter,
  createAccountApi,
  forgetMerged,
  hasMerged,
} from "../dashboard/frontend/src/services/account-sync.js";
import { NOT_CHOSEN } from "../dashboard/frontend/src/services/account-merge.js";
import { unfollow } from "../dashboard/frontend/src/services/followed.js";
import {
  connectPreferences,
  createPreferencesSync,
  fromContract,
  setPreferencesSync,
  validateContract,
} from "../dashboard/frontend/src/services/user-preferences.js";

const contract = (values = {}) => validateContract({ v: 1, ...values });
const club = (id) => ({ id, kind: "clubs", name: id, season: "", imageUrl: "" });
const withClubs = (...clubs) => contract({ lists: [{ id: "main", name: "Ma sélection", entries: clubs.map(club) }] });
const clubsOf = (c) => c.lists.flatMap((l) => l.entries.map((e) => e.id));
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

function memoryStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    map,
  };
}

/** The account API as the store answers it: one document, revisions, If-Match → 409 STALE with the current one. */
function fakeServer(initial = null) {
  const server = {
    document: initial,
    revision: initial ? 1 : null,
    calls: [],
    fail: null, // (call) => AccountApiError | null
    mute: false, // the write is done, its answer lost
    gate: null, // a promise every call waits for
    active: 0,
    maxActive: 0,
  };
  const run = async (call, work) => {
    server.calls.push(call);
    server.active++;
    server.maxActive = Math.max(server.maxActive, server.active);
    try {
      if (server.gate) await server.gate;
      await tick();
      const error = server.fail?.(call);
      if (error) throw error;
      const answer = work();
      if (server.mute && call.method === "PUT") throw new AccountApiError(0, null);
      return answer;
    } finally {
      server.active--;
    }
  };
  server.api = {
    getPreferences: () => run({ method: "GET" }, () => ({ contract: server.document, revision: server.revision })),
    putPreferences: (body, ifMatch) =>
      run({ method: "PUT", ifMatch, body }, () => {
        if (ifMatch !== undefined && ifMatch !== null && ifMatch !== server.revision)
          throw new AccountApiError(409, { ok: false, revision: server.revision, error: { code: "STALE", message: "Les préférences ont changé depuis cette version.", retry: false } });
        server.document = JSON.parse(JSON.stringify(body));
        server.revision = (server.revision ?? 0) + 1;
        return { revision: server.revision };
      }),
  };
  return server;
}

function adapterFor(server, { local = contract(), accountId = "acc-1", storage = memoryStorage(), ...rest } = {}) {
  const statuses = [];
  const reports = [];
  let current = local;
  const adapter = createAccountAdapter({
    api: server.api,
    accountId,
    readLocal: () => current,
    storage,
    onStatus: (s) => statuses.push(s),
    ...rest,
  });
  const report = adapter.report;
  adapter.report = (error) => (reports.push(error), report(error));
  return { adapter, statuses, reports, storage, setLocal: (c) => (current = c) };
}

test("a removed adapter cannot start its queued first sign-in on an empty account", async () => {
  const server = fakeServer();
  const local = withClubs("t_mine");
  const { adapter } = adapterFor(server, { local });
  const sync = createPreferencesSync({ read: () => local, write: () => {} });
  sync.setAdapter(adapter);
  sync.setAdapter(null);
  // Let both the initial read and its possible first write settle.
  for (let i = 0; i < 3; i++) await tick();
  assert.deepEqual(server.calls, []);
  assert.equal(server.document, null);
});

test("A1 first sign-in on an empty account: the browser's contract is written and returned", async () => {
  const server = fakeServer();
  const local = withClubs("t_b1");
  const { adapter, storage } = adapterFor(server, { local });
  const loaded = await adapter.load();
  assert.deepEqual(loaded, local);
  const puts = server.calls.filter((c) => c.method === "PUT");
  assert.equal(puts.length, 1);
  assert.equal(puts[0].ifMatch, undefined);
  assert.deepEqual(server.document, local);
  assert.equal(hasMerged(storage, "acc-1"), true);
});

test("A2 first sign-in on an account with data: merged, written with If-Match, returned, marked", async () => {
  const server = fakeServer(withClubs("t_a1"));
  const { adapter, storage } = adapterFor(server, { local: withClubs("t_b1") });
  const loaded = await adapter.load();
  assert.deepEqual(clubsOf(loaded), ["t_a1", "t_b1"]);
  const put = server.calls.find((c) => c.method === "PUT");
  assert.equal(put.ifMatch, 1);
  assert.deepEqual(server.document, loaded);
  assert.equal(hasMerged(storage, "acc-1"), true);
});

test("A2 nothing to add: no write, still marked", async () => {
  const server = fakeServer(withClubs("t_a1"));
  const { adapter, storage } = adapterFor(server, { local: contract() });
  assert.deepEqual(await adapter.load(), withClubs("t_a1"));
  assert.equal(server.calls.filter((c) => c.method === "PUT").length, 0);
  assert.equal(hasMerged(storage, "acc-1"), true);
});

test("A2 the merge's write fails: load rejects, no marker", async () => {
  const server = fakeServer(withClubs("t_a1"));
  server.fail = (call) => (call.method === "PUT" ? new AccountApiError(503, { ok: false, error: { code: "STORE_UNAVAILABLE", message: "x", retry: true } }) : null);
  const { adapter, storage } = adapterFor(server, { local: withClubs("t_b1") });
  await assert.rejects(adapter.load());
  assert.equal(hasMerged(storage, "acc-1"), false);
});

test("A2 the merge's write meets a 409: merged again on the new document", async () => {
  const server = fakeServer(withClubs("t_a1"));
  let once = true;
  const original = server.api.putPreferences;
  server.api.putPreferences = async (body, ifMatch) => {
    if (once) {
      once = false;
      server.document = withClubs("t_a1", "t_a2");
      server.revision = 2;
    }
    return original(body, ifMatch);
  };
  const { adapter } = adapterFor(server, { local: withClubs("t_b1") });
  const loaded = await adapter.load();
  assert.deepEqual(clubsOf(loaded), ["t_a1", "t_a2", "t_b1"]);
  assert.deepEqual(server.document, loaded);
});

test("A3 marker present: the account's contract as it is, nothing written; per account id", async () => {
  const storage = memoryStorage();
  const server = fakeServer(withClubs("t_a1"));
  await adapterFor(server, { local: withClubs("t_b1"), storage }).adapter.load();
  // The browser still holds t_b1 and a deleted t_x; another device removed t_b1 from the account.
  server.document = withClubs("t_a1");
  server.revision = 7;
  const before = server.calls.length;
  const again = adapterFor(server, { local: withClubs("t_b1", "t_x"), storage });
  assert.deepEqual(await again.adapter.load(), withClubs("t_a1"));
  assert.equal(server.calls.slice(before).filter((c) => c.method === "PUT").length, 0);
  // Another account on this browser merges.
  assert.equal(hasMerged(storage, "acc-2"), false);
  const other = adapterFor(fakeServer(withClubs("t_o1")), { local: withClubs("t_b1"), storage, accountId: "acc-2" });
  assert.deepEqual(clubsOf(await other.adapter.load()), ["t_o1", "t_b1"]);
  // forgetMerged removes one account's marker only.
  forgetMerged(storage, "acc-1");
  assert.equal(hasMerged(storage, "acc-1"), false);
  assert.equal(hasMerged(storage, "acc-2"), true);
  assert.ok(storage.getItem(MERGED_KEY));
});

test("A3 a damaged or missing storage never throws", async () => {
  const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); }, removeItem: () => { throw new Error("denied"); } };
  assert.equal(hasMerged(broken, "acc-1"), false);
  forgetMerged(broken, "acc-1");
  const garbage = memoryStorage();
  garbage.setItem(MERGED_KEY, "{not json");
  assert.equal(hasMerged(garbage, "acc-1"), false);
  const { adapter } = adapterFor(fakeServer(), { storage: broken, local: withClubs("t_1") });
  assert.deepEqual(await adapter.load(), withClubs("t_1"));
});

test("A4 the stores not loaded: load rejects and writes nothing", async () => {
  const server = fakeServer(withClubs("t_a1"));
  const { adapter, storage } = adapterFor(server, { local: null });
  await assert.rejects(adapter.load());
  assert.equal(server.calls.filter((c) => c.method === "PUT").length, 0);
  assert.equal(hasMerged(storage, "acc-1"), false);
});

test("A5 an other-version contract is returned unmerged and never written", async () => {
  const future = { v: 2, lists: "whatever" };
  const server = fakeServer(future);
  const { adapter, storage } = adapterFor(server, { local: withClubs("t_b1") });
  assert.deepEqual(await adapter.load(), future);
  assert.equal(server.calls.filter((c) => c.method === "PUT").length, 0);
  assert.equal(hasMerged(storage, "acc-1"), false);
});

test("A6 409 on save: three-way merge against the base, written with the new revision, returned", async () => {
  const server = fakeServer(withClubs("t_a1"));
  const { adapter } = adapterFor(server, { local: withClubs("t_a1") });
  const base = await adapter.load(); // marker recorded, base = t_a1, revision 1
  assert.deepEqual(clubsOf(base), ["t_a1"]);
  // Device B removes t_a1 and adds t_b2 (revision 2); this device adds t_l1 on top of the base.
  server.document = withClubs("t_b2");
  server.revision = 2;
  const answer = await adapter.save(withClubs("t_a1", "t_l1"));
  assert.deepEqual(clubsOf(answer), ["t_b2", "t_l1"]);
  assert.deepEqual(server.document, answer);
  assert.equal(server.revision, 3);
  const puts = server.calls.filter((c) => c.method === "PUT");
  assert.deepEqual(puts.map((c) => c.ifMatch), [1, 2]);
  // The next save starts from that base and revision: no conflict.
  assert.equal(await adapter.save(withClubs("t_b2", "t_l1", "t_l2")), undefined);
  assert.equal(server.calls.at(-1).ifMatch, 3);
});

test("A6 the conflicts go on: at most 3 rounds, then a failed save", async () => {
  const server = fakeServer(withClubs("t_a1"));
  const { adapter, statuses } = adapterFor(server, { local: withClubs("t_a1") });
  await adapter.load();
  const put = server.api.putPreferences;
  server.api.putPreferences = (body, ifMatch) => {
    server.revision += 1; // another device writes every time
    return put(body, ifMatch);
  };
  await assert.rejects(adapter.save(withClubs("t_a1", "t_x")));
  assert.equal(server.calls.filter((c) => c.method === "PUT").length, 4); // the first try and 3 merges
  assert.equal(statuses.at(-1).state, "failed");
});

test("A6 the merge's write fails: the next save meets the conflict again, and the other device's change stays", async () => {
  const server = fakeServer(withClubs("t_a1"));
  const { adapter } = adapterFor(server, { local: withClubs("t_a1") });
  await adapter.load();
  server.document = withClubs("t_a1", "t_b2"); // another device
  server.revision = 2;
  const put = server.api.putPreferences;
  let puts = 0;
  server.api.putPreferences = (body, ifMatch) => {
    if (++puts === 2) throw unreachable(); // the connection drops between the 409 and the merge's write
    return put(body, ifMatch);
  };
  await assert.rejects(adapter.save(withClubs("t_a1", "t_l1")));
  const answer = await adapter.save(withClubs("t_a1", "t_l1", "t_l2"));
  assert.deepEqual(clubsOf(server.document).sort(), ["t_a1", "t_b2", "t_l1", "t_l2"]);
  assert.deepEqual(answer, server.document);
});

test("A7 one request at a time, each with the revision the previous one left", async () => {
  const server = fakeServer();
  const { adapter } = adapterFor(server, { local: contract() });
  await adapter.load(); // revision 1 (the browser's contract, written without If-Match)
  const before = server.calls.length;
  let open;
  server.gate = new Promise((resolve) => (open = resolve));
  const first = adapter.save(withClubs("t_1"));
  const second = adapter.flush(withClubs("t_1", "t_2"));
  await tick();
  open();
  await first;
  const out = await second;
  assert.equal(out.ok, true);
  assert.equal(server.maxActive, 1);
  assert.deepEqual(server.calls.slice(before).filter((c) => c.method === "PUT").map((c) => c.ifMatch), [1, 2]);
  assert.deepEqual(server.document, withClubs("t_1", "t_2"));
});

test("A8 401 is a failed save, 410 stops the sync through report", async () => {
  const server = fakeServer();
  const onExpired = [];
  const { adapter, statuses, reports } = adapterFor(server, { local: contract(), onSessionLost: () => onExpired.push(1) });
  await adapter.load();
  server.fail = () => new AccountApiError(401, { ok: false, error: { code: "SESSION_EXPIRED", message: "Session expirée.", retry: true } });
  await assert.rejects(adapter.save(withClubs("t_1")));
  assert.equal(statuses.at(-1).state, "failed");
  assert.equal(onExpired.length, 1);
  assert.equal(reports.length, 0);
  server.fail = () => new AccountApiError(410, { ok: false, error: { code: "ACCOUNT_ERASED", message: "Ce compte a été supprimé.", retry: false } });
  await assert.rejects(adapter.save(withClubs("t_1")));
  assert.equal(statuses.at(-1).state, "stopped");
  assert.match(statuses.at(-1).reason, /supprimé/);
});

test("A9 A10 a failing API: failed, then synced again; statuses in order", async () => {
  const server = fakeServer();
  const { adapter, statuses } = adapterFor(server, { local: contract() });
  server.fail = () => new TypeError("fetch failed");
  await assert.rejects(adapter.load());
  assert.deepEqual(statuses.map((s) => s.state), ["syncing", "failed"]);
  assert.ok(statuses[1].reason);
  server.fail = null;
  await adapter.load();
  assert.deepEqual(statuses.map((s) => s.state), ["syncing", "failed", "syncing", "synced"]);
  assert.equal(await adapter.save(withClubs("t_1")), undefined);
  assert.deepEqual(server.document, withClubs("t_1"));
  assert.deepEqual(statuses.slice(-2).map((s) => s.state), ["syncing", "synced"]);
  adapter.report(new Error("Version de préférences non reconnue : 2."));
  assert.deepEqual(statuses.at(-1), { state: "stopped", reason: "Version de préférences non reconnue : 2." });
});

test("A11 a document the server refuses is reported", async () => {
  const server = fakeServer();
  const { adapter, statuses } = adapterFor(server, { local: contract() });
  await adapter.load();
  server.fail = () => new AccountApiError(413, { ok: false, error: { code: "CONTRACT_LIMIT", message: "Préférences trop volumineuses.", retry: false } });
  await assert.rejects(adapter.save(withClubs("t_1")));
  assert.equal(statuses.at(-1).state, "stopped");
  assert.equal(statuses.at(-1).reason, "Préférences trop volumineuses.");
});

test("flush reports success or the failure, never throws", async () => {
  const server = fakeServer();
  const { adapter } = adapterFor(server, { local: contract() });
  await adapter.load();
  server.fail = () => new TypeError("fetch failed");
  const out = await adapter.flush(withClubs("t_2"));
  assert.equal(out.ok, false);
  assert.ok(out.error);
  // A flush before any load (sync never ready) does not write blindly over the account.
  const fresh = adapterFor(fakeServer(withClubs("t_a")), { local: contract() });
  const early = await fresh.adapter.flush(withClubs("t_z"));
  assert.equal(early.ok, false);
});

test("through the seam: a 409 merge is re-applied to the stores", async () => {
  const server = fakeServer(withClubs("t_a1"));
  let stores = withClubs("t_a1");
  const disconnect = connectPreferences({ read: () => stores, write: (c) => (stores = c) });
  const { adapter } = adapterFor(server, { local: stores });
  try {
    setPreferencesSync(adapter);
    await tick();
    await tick();
    await tick();
    // Another device adds t_b1; this browser adds t_l1.
    server.document = withClubs("t_a1", "t_b1");
    server.revision = 2;
    stores = withClubs("t_a1", "t_l1");
    // The seam debounces 1 s.
    const { preferencesChanged } = await import("../dashboard/frontend/src/services/user-preferences.js");
    preferencesChanged();
    await new Promise((resolve) => setTimeout(resolve, 1200));
    for (let i = 0; i < 10; i++) await tick();
    assert.deepEqual(clubsOf(stores), ["t_a1", "t_b1", "t_l1"]);
    assert.deepEqual(server.document, stores);
  } finally {
    setPreferencesSync(null);
    disconnect();
  }
});

/** One browser signed in to the account: `visit()` opens a page of the site, `gone()` ends it with nothing more run. */
function browser(server, first = server.document) {
  const kept = memoryStorage();
  kept.setItem(MERGED_KEY, JSON.stringify(["acc-1"]));
  let stores = first;
  async function visit({ settled = true } = {}) {
    let alive = true, timer = null;
    const own = { getItem: kept.getItem, setItem: (k, v) => alive && kept.setItem(k, v), removeItem: (k) => alive && kept.removeItem(k) };
    // An answer that comes once the page is gone is read by nobody.
    const heard = (call) => (...args) => new Promise((yes, no) => call(...args).then((v) => alive && yes(v), (e) => alive && no(e)));
    const api = { getPreferences: heard(server.api.getPreferences), putPreferences: heard(server.api.putPreferences) };
    const { adapter } = adapterFor(server, { api, storage: own, readLocal: () => stores });
    const sync = createPreferencesSync({ read: () => stores, write: (c) => alive && (stores = c), setTimer: (fn) => (timer = fn), clearTimer: () => (timer = null) });
    const wait = async () => { for (let i = 0; i < 12; i++) await tick(); };
    sync.setAdapter(adapter);
    if (settled) await wait();
    return {
      star(...ids) { (stores = withClubs(...ids)), sync.changed(); },
      async second() { const run = timer; (timer = null), run?.(), await wait(); },
      leave: () => sync.leaving(),
      gone: () => ((alive = false), sync.setAdapter(null)),
      wait,
    };
  }
  return { visit, kept, stars: () => clubsOf(stores), waits: () => kept.map.has(UNSENT_KEY) };
}
const unreachable = () => new AccountApiError(0, null);
const elsewhere = (server, ...ids) => ((server.document = withClubs(...ids)), server.revision++);

test("A12 a star chosen while the account is being read stays, and is saved with what came from elsewhere", async () => {
  const server = fakeServer(withClubs("t_a", "t_b")), b = browser(server);
  elsewhere(server, "t_a", "t_b", "t_phone");
  const page = await b.visit({ settled: false });
  page.star("t_b", "t_new"); // and t_a taken off
  await page.wait();
  assert.deepEqual(b.stars(), ["t_b", "t_phone", "t_new"]);
  await page.second();
  assert.deepEqual(clubsOf(server.document), ["t_b", "t_phone", "t_new"]);
  assert.equal(b.waits(), false);
});

test("A12 the account unreachable when the page opened: the star is there at the next visit", async () => {
  const server = fakeServer(withClubs("t_a")), b = browser(server);
  server.fail = unreachable;
  const page = await b.visit();
  page.star("t_a", "t_new"), page.gone();
  server.fail = null;
  await (await b.visit()).second();
  assert.deepEqual([b.stars(), clubsOf(server.document)], [["t_a", "t_new"], ["t_a", "t_new"]]);
});

test("A13 offline, then the page reloaded: the star added stays, the star taken off does not come back", async () => {
  const server = fakeServer(withClubs("t_a", "t_b")), b = browser(server);
  const page = await b.visit();
  server.fail = unreachable;
  page.star("t_b", "t_new"), await page.second(), page.gone();
  assert.equal(b.waits(), true);
  server.fail = null;
  elsewhere(server, "t_a", "t_b", "t_phone");
  const next = await b.visit();
  assert.deepEqual(b.stars(), ["t_b", "t_phone", "t_new"]);
  await next.second();
  assert.deepEqual(clubsOf(server.document), ["t_b", "t_phone", "t_new"]);
  assert.equal(b.waits(), false);
  const puts = server.calls.filter((c) => c.method === "PUT").length;
  await (await b.visit()).second();
  assert.equal(server.calls.filter((c) => c.method === "PUT").length, puts, "once saved, nothing more is sent");

  // A change that is undone before leaving needs no recovery record.
  const transient = browser(fakeServer(withClubs("t_a")));
  const samePage = await transient.visit();
  samePage.star("t_a", "t_new");
  assert.equal(transient.waits(), true);
  samePage.star("t_a");
  assert.equal(transient.waits(), false);
});

function largeAccount(n) {
  const size = 10000 / n;
  return contract({
    lists: Array.from({ length: n }, (_, i) => ({
      id: i ? "more" + i : "main", name: "Sélection " + i,
      entries: Array.from({ length: size }, (_, j) => ({
        id: "p_" + String(i * size + j).padStart(6, "0"), kind: "players", name: "Joueur " + j,
      })),
    })),
  });
}

function limitedStorage() {
  const storage = memoryStorage(), write = storage.setItem;
  storage.setItem = (key, value) => {
    let size = key.length + value.length;
    for (const [k, v] of storage.map) if (k !== key) size += k.length + v.length;
    if (size > 5 * 1024 * 1024) throw new Error("QuotaExceededError");
    write(key, value);
  };
  storage.setItem(MERGED_KEY, '["acc-1"]');
  return storage;
}

test("A13 two removals on a large account survive a lost save within the browser quota", async (t) => {
  const base = largeAccount(2);
  assert.equal(clubsOf(base).length, 10000);
  assert.ok(Buffer.byteLength(JSON.stringify(base)) < 2 * 1024 * 1024);
  // The account tab takes a star off every list holding it, here at opposite ends.
  const firstStar = base.lists[0].entries[0];
  base.lists[1].entries[4999] = firstStar;
  const sent = unfollow(base, "players", firstStar.id);
  const mine = unfollow(sent, "players", sent.lists[1].entries[2500].id);
  for (const arrived of [false, true]) await t.test(arrived ? "reply lost" : "request lost", async () => {
    const storage = limitedStorage();
    const server = fakeServer(base);
    const first = adapterFor(server, { local: base, storage });
    first.adapter.rebase(await first.adapter.load());
    const edit = (local) => {
      storage.setItem("statarena.research.v1", JSON.stringify(fromContract(local).research));
      first.setLocal(local);
      first.adapter.keep();
    };
    edit(sent);
    const pending = Promise.withResolvers();
    server.gate = pending.promise;
    if (arrived) server.mute = true;
    else server.fail = unreachable;
    const saving = first.adapter.save(sent);
    await tick();
    assert.equal(server.active, 1);
    edit(mine);
    pending.resolve();
    await assert.rejects(saving, AccountApiError);
    server.fail = null;
    server.mute = false;
    const next = adapterFor(server, { local: mine, storage }).adapter;
    const recovered = next.rebase(await next.load());
    assert.equal(clubsOf(recovered).length, 9997);
    assert.deepEqual(recovered, mine);
    await next.save(recovered);
    assert.deepEqual(server.document, mine);
    assert.equal(storage.getItem(UNSENT_KEY), null);
  });
});

test("A13 removing a list keeps the others even though their positions change", async () => {
  const base = largeAccount(4), server = fakeServer(base), storage = limitedStorage();
  const first = adapterFor(server, { local: base, storage });
  first.adapter.rebase(await first.adapter.load());
  const local = { ...base, activeList: "more1", lists: base.lists.slice(1) };
  storage.setItem("statarena.research.v1", JSON.stringify(fromContract(local).research));
  server.fail = unreachable;
  await assert.rejects(first.adapter.save(local), AccountApiError);
  server.fail = null;
  const next = adapterFor(server, { local, storage }).adapter;
  const recovered = next.rebase(await next.load());
  assert.equal(recovered.lists.length, 3);
  assert.deepEqual(recovered, local);
});

test("A13 full records remain readable in both directions when there is space", async () => {
  const base = withClubs("t_a"), mine = withClubs("t_b");
  const server = fakeServer(base), storage = memoryStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  storage.setItem(UNSENT_KEY, JSON.stringify({ id: "acc-1", base, revision: 1, mine, sent: mine }));
  const { adapter } = adapterFor(server, { local: mine, storage });
  assert.deepEqual(adapter.rebase(await adapter.load()), mine);
  const record = JSON.parse(storage.getItem(UNSENT_KEY));
  assert.deepEqual([record.base, record.mine, record.sent], [base, mine, mine]);
});

test("A13 an entry the current site drops cannot shift the other saved references", async () => {
  const account = withClubs("t_a", "t_b"), server = fakeServer(account);
  const base = structuredClone(account), mine = withClubs("t_a"), storage = memoryStorage();
  // A retired kind occupied position zero when this page saved the removal of t_b.
  base.lists[0].entries.unshift({ id: "x_old", kind: "retired" });
  const packed = structuredClone(mine);
  packed.lists[0].entries = [1];
  storage.setItem(MERGED_KEY, '["acc-1"]');
  storage.setItem(UNSENT_KEY, JSON.stringify({ id: "acc-1", base, revision: 1, packed: { mine: packed } }));
  const { adapter } = adapterFor(server, { local: mine, storage });
  assert.deepEqual(clubsOf(adapter.rebase(await adapter.load())), ["t_a"]);
});

test("A13 a full record takes precedence over an unrelated packed property", async () => {
  const base = withClubs("t_a"), mine = withClubs("t_b"), storage = memoryStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  storage.setItem(UNSENT_KEY, JSON.stringify({ id: "acc-1", base, revision: 1, mine, packed: { mine: withClubs("t_other") } }));
  const { adapter } = adapterFor(fakeServer(base), { local: mine, storage });
  assert.deepEqual(clubsOf(adapter.rebase(await adapter.load())), ["t_b"]);
  assert.equal(JSON.parse(storage.getItem(UNSENT_KEY)).packed, undefined);
});

test("A13 a reference to a broken base entry cannot silently remove a different star", async () => {
  const account = withClubs("t_a", "t_b"), storage = memoryStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  const base = structuredClone(account), mine = withClubs();
  base.lists[0].entries[0] = 1;
  mine.lists[0].entries = [0];
  storage.setItem(UNSENT_KEY, JSON.stringify({ id: "acc-1", base, revision: 1, packed: { mine } }));
  const { adapter } = adapterFor(fakeServer(account), { local: account, storage });
  assert.deepEqual(clubsOf(adapter.rebase(await adapter.load())), ["t_a", "t_b"]);
});

test("A13 duplicate base list ids and empty compact lists cannot erase a star", async () => {
  const account = withClubs("t_a", "t_b"), storage = memoryStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  for (const duplicate of [true, false]) {
    const base = structuredClone(account), mine = withClubs();
    if (duplicate) {
      base.lists.push({ ...base.lists[0], entries: [club("t_other")] });
      mine.lists[0].entries = [0];
    } else mine.lists = [];
    storage.setItem(UNSENT_KEY, JSON.stringify({ id: "acc-1", base, revision: 1, packed: { mine } }));
    const { adapter } = adapterFor(fakeServer(account), { local: account, storage });
    assert.deepEqual(adapter.rebase(await adapter.load()), account);
    assert.equal(storage.getItem(UNSENT_KEY), null);
  }
});

test("A13 invalid references discard the entire pending change", async () => {
  const base = withClubs("t_a"), mine = withClubs("t_new");
  const server = fakeServer(base), storage = memoryStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  for (const bad of [[0.5], [-1], [1], [0, 0], [Number.MAX_SAFE_INTEGER], Array(5001).fill(club("t_x"))]) {
    const sent = withClubs();
    sent.lists[0].entries = bad;
    storage.setItem(UNSENT_KEY, JSON.stringify({ id: "acc-1", base, revision: 1, packed: { mine, sent } }));
    const { adapter } = adapterFor(server, { local: base, storage });
    assert.deepEqual(adapter.rebase(await adapter.load()), base);
    assert.equal(storage.getItem(UNSENT_KEY), null);
  }
  for (const n of [2, 51]) {
    const sent = withClubs();
    sent.lists = Array(n).fill(sent.lists[0]);
    storage.setItem(UNSENT_KEY, JSON.stringify({ id: "acc-1", base, revision: 1, packed: { mine, sent } }));
    const { adapter } = adapterFor(server, { local: base, storage });
    assert.deepEqual(adapter.rebase(await adapter.load()), base);
  }
});

// Exercise the quota fallback on small fixtures, independently of their JSON length.
function compactStorage() {
  const storage = memoryStorage(), write = storage.setItem;
  storage.setItem = (key, value) => {
    if (key === UNSENT_KEY && !JSON.parse(value).packed) throw new Error("QuotaExceededError");
    write(key, value);
  };
  return storage;
}

test("A13 quota fallback references unchanged objects without serializing them individually", async (t) => {
  const base = withClubs("t_a", "t_b"), storage = compactStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  const first = adapterFor(fakeServer(base), { local: base, storage });
  const opened = first.adapter.rebase(await first.adapter.load());
  first.setLocal(unfollow(opened, "clubs", "t_b"));
  const stringify = t.mock.method(JSON, "stringify");
  first.adapter.keep();
  const record = JSON.parse(storage.getItem(UNSENT_KEY));
  assert.deepEqual(record.packed.mine.lists[0].entries, [0]);
  assert.equal(stringify.mock.calls.filter((call) => call.arguments[0]?.kind === "clubs").length, 0);
});

test("A13 fresh snapshots keep unchanged entries by position without serializing each one", async (t) => {
  const base = contract({ lists: [{ id: "main", name: "Mix", entries: [
    club("t_a"), { ...club("t_a"), kind: "nations" }, { id: "m_a", kind: "matches" },
    { id: "p_a", kind: "players", name: "Alex", scope: { leagues: ["l_abc123", "l_def456"] }, replaces: true },
  ] }] });
  const storage = compactStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  const first = adapterFor(fakeServer(base), { local: base, storage });
  first.adapter.rebase(await first.adapter.load());
  const local = structuredClone(base);
  local.lists[0].entries.shift();
  first.setLocal(local);
  const stringify = t.mock.method(JSON, "stringify");
  first.adapter.keep();
  const record = JSON.parse(storage.getItem(UNSENT_KEY));
  assert.deepEqual(record.packed.mine.lists[0].entries, [1, 2, 3]);
  assert.equal(stringify.mock.calls.filter((call) => call.arguments[0]?.kind).length, 0);
});

test("A13 an obvious change and its clean acknowledgement need no whole-document equality checks", async (t) => {
  const base = withClubs("t_a", "t_b"), storage = memoryStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  const server = fakeServer(base);
  const first = adapterFor(server, { local: base, storage });
  first.adapter.rebase(await first.adapter.load());
  const stringify = t.mock.method(JSON, "stringify");
  for (const local of [withClubs("t_a"), { ...withClubs("t_a"), language: "en" }]) {
    first.setLocal(local);
    first.adapter.keep();
    assert.deepEqual(JSON.parse(storage.getItem(UNSENT_KEY)).mine, local);
    await first.adapter.save(local);
    assert.equal(storage.getItem(UNSENT_KEY), null);
    assert.deepEqual(server.document, local);
  }
  // The fake server serializes each document it receives once.
  assert.equal(stringify.mock.calls.filter((call) => call.arguments[0]?.v === 1).length, 2);
});

test("A13 a fresh list snapshot keeps both kinds of a team and the latest nested player edit", async () => {
  const base = contract({ lists: [{ id: "main", name: "Mix", entries: [
    club("t_a"), { ...club("t_a"), kind: "nations" },
    { id: "p_a", kind: "players", name: "Alex", scope: { leagues: ["l_abc123"] } },
  ] }] });
  const storage = compactStorage(), server = fakeServer(base);
  storage.setItem(MERGED_KEY, '["acc-1"]');
  const first = adapterFor(server, { local: base, storage });
  first.adapter.rebase(await first.adapter.load());
  const local = structuredClone(base);
  local.lists[0].entries[2].scope.leagues.push("l_def456");
  first.setLocal(local);
  first.adapter.keep();
  local.lists[0].entries[2].scope.leagues[1] = "l_ghi789";
  first.adapter.keep();
  const packed = JSON.parse(storage.getItem(UNSENT_KEY)).packed;
  assert.deepEqual(packed.mine.lists[0].entries, [0, 1, local.lists[0].entries[2]]);
  const next = adapterFor(server, { local, storage }).adapter;
  assert.deepEqual(next.rebase(await next.load()), local);
});

test("A14 a compact save remembers which of two unanswered writes arrived", async () => {
  const base = withClubs("t_a", "t_b"), server = fakeServer(base), storage = compactStorage();
  storage.setItem(MERGED_KEY, '["acc-1"]');
  const first = adapterFor(server, { local: base, storage });
  first.adapter.rebase(await first.adapter.load());
  server.mute = true;
  await assert.rejects(first.adapter.save(withClubs("t_a", "t_b", "t_x")), AccountApiError);
  server.fail = unreachable;
  await assert.rejects(first.adapter.save(withClubs("t_a", "t_b", "t_x", "t_y")), AccountApiError);
  const local = withClubs("t_a", "t_b", "t_y");
  local.lists[0].entries[0].name = "Équipe 🏆";
  first.setLocal(local);
  first.adapter.keep();
  server.mute = false;
  server.fail = null;
  const next = adapterFor(server, { local, storage }).adapter;
  const recovered = next.rebase(await next.load());
  assert.deepEqual(recovered, local);
  elsewhere(server, "t_a", "t_b", "t_x", "t_pc");
  await next.save(recovered);
  assert.deepEqual(clubsOf(server.document), ["t_a", "t_b", "t_pc", "t_y"]);
  assert.equal(storage.getItem(UNSENT_KEY), null);
});

test("A14 the page went while its save was on the way", async (t) => {
  const start = async () => {
    const server = fakeServer(withClubs("t_a")), b = browser(server), page = await b.visit();
    let open;
    server.gate = new Promise((resolve) => (open = resolve));
    page.star("t_a", "t_new"), page.leave();
    await tick();
    return { server, b, page, arrives: async () => (page.gone(), (server.gate = null), open(), await page.wait()) };
  };
  await t.test("it never arrived: put back", async () => {
    const { server, b, page, arrives } = await start();
    server.fail = unreachable;
    await arrives();
    server.fail = null;
    await (await b.visit()).second();
    assert.deepEqual(clubsOf(server.document), ["t_a", "t_new"]);
  });
  await t.test("it arrived: nothing to send again", async () => {
    const { server, b, arrives } = await start();
    await arrives();
    await (await b.visit()).second();
    assert.deepEqual([b.stars(), server.revision, b.waits()], [["t_a", "t_new"], 2, false]);
  });
  await t.test("it arrived, but the star had been taken off here before the page went: it stays off", async () => {
    const { server, b, page, arrives } = await start();
    page.star("t_a");
    await arrives();
    assert.deepEqual(clubsOf(server.document), ["t_a", "t_new"]);
    await (await b.visit()).second();
    assert.deepEqual([b.stars(), clubsOf(server.document)], [["t_a"], ["t_a"]]);
  });
  await t.test("it was refused, another device having written first: both changes stand", async () => {
    const { server, b, arrives } = await start();
    elsewhere(server, "t_a", "t_phone");
    await arrives();
    await (await b.visit()).second();
    assert.deepEqual(clubsOf(server.document), ["t_a", "t_phone", "t_new"]);
  });
});

test("A14 the page went while its save was on the way, and others wrote several times since", async (t) => {
  const start = async (...stars) => {
    const server = fakeServer(withClubs("t_a", "t_b")), b = browser(server), page = await b.visit();
    let open;
    server.gate = new Promise((resolve) => (open = resolve));
    page.star(...stars), page.leave();
    await tick();
    return { server, b, page, arrives: async () => (page.gone(), (server.gate = null), open(), await page.wait()) };
  };
  await t.test("it was refused (a page open since before them): the star is put back", async () => {
    const { server, b, arrives } = await start("t_a", "t_b", "t_new");
    elsewhere(server, "t_a", "t_b", "t_pc1"), elsewhere(server, "t_a", "t_pc1", "t_pc2");
    await arrives();
    await (await b.visit()).second();
    assert.deepEqual([b.stars(), clubsOf(server.document)], [["t_a", "t_pc1", "t_pc2", "t_new"], ["t_a", "t_pc1", "t_pc2", "t_new"]]);
  });
  await t.test("it arrived, one of its two stars was taken off elsewhere: that one stays off", async () => {
    const { server, b, arrives } = await start("t_a", "t_b", "t_new", "t_new2");
    await arrives();
    elsewhere(server, "t_a", "t_b", "t_new2", "t_pc1");
    await (await b.visit()).second();
    const expected = ["t_a", "t_b", "t_new2", "t_pc1"];
    assert.deepEqual([b.stars(), clubsOf(server.document), b.waits()], [expected, expected, false]);
  });
  await t.test("it was refused, and one of its three stars was given elsewhere too: the other two are put back", async () => {
    const { server, b, arrives } = await start("t_a", "t_b", "t_new", "t_new2", "t_new3");
    elsewhere(server, "t_a", "t_b", "t_new"), elsewhere(server, "t_a", "t_b", "t_new", "t_pc1");
    await arrives();
    await (await b.visit()).second();
    assert.deepEqual(clubsOf(server.document), ["t_a", "t_b", "t_new", "t_pc1", "t_new2", "t_new3"]);
  });
});

test("A15 after a sign-out nothing of the account stays, even when a save fails after it", async () => {
  const server = fakeServer(withClubs("t_a")), b = browser(server), page = await b.visit();
  let open;
  server.gate = new Promise((resolve) => (open = resolve));
  page.star("t_a", "t_new"), page.leave();
  await tick();
  assert.equal(b.waits(), true);
  forgetMerged(b.kept, "acc-1");
  assert.equal(b.waits(), false);
  (server.fail = unreachable), open();
  await page.wait();
  assert.equal(b.waits(), false);
});

test("A15 a storage that is full keeps no older change, and another account's is not read", async () => {
  const server = fakeServer(withClubs("t_a")), b = browser(server), page = await b.visit();
  page.star("t_a", "t_new");
  const write = b.kept.setItem;
  b.kept.setItem = () => { throw new Error("full"); };
  page.star("t_a", "t_other");
  assert.equal(b.waits(), false);
  b.kept.setItem = write;
});

test("A15 compact records are replayed and cleared only for their owner", async () => {
  const base = withClubs("t_a"), mine = withClubs("t_mine");
  const server = fakeServer(base), storage = compactStorage();
  storage.setItem(MERGED_KEY, '["acc-1","acc-2"]');
  const first = adapterFor(server, { local: base, storage });
  first.adapter.rebase(await first.adapter.load());
  first.setLocal(mine);
  first.adapter.keep();
  const pending = storage.getItem(UNSENT_KEY);
  assert.ok(JSON.parse(pending).packed);
  const other = adapterFor(server, { local: base, storage, accountId: "acc-2" }).adapter;
  assert.deepEqual(other.rebase(await other.load()), base);
  assert.equal(storage.getItem(UNSENT_KEY), pending);
  storage.setItem = () => { throw new Error("full"); };
  first.setLocal(withClubs("t_next"));
  first.adapter.keep();
  assert.equal(storage.getItem(UNSENT_KEY), null);
});

test("A15 a quota retry respects a sign-out or another account's pending edit", async (t) => {
  for (const changedUser of [false, true]) await t.test(changedUser ? "new account" : "signed out", async () => {
    const base = withClubs("t_a"), storage = memoryStorage(), write = storage.setItem;
    storage.setItem(MERGED_KEY, '["acc-1"]');
    const first = adapterFor(fakeServer(base), { local: base, storage });
    first.adapter.rebase(await first.adapter.load());
    const other = changedUser ? JSON.stringify({ id: "acc-2", base, mine: withClubs("t_other") }) : null;
    storage.setItem = (key, value) => {
      if (key === UNSENT_KEY && !JSON.parse(value).packed) {
        if (changedUser) {
          write(MERGED_KEY, '["acc-1","acc-2"]');
          write(UNSENT_KEY, other);
        } else forgetMerged(storage, "acc-1");
        throw new Error("QuotaExceededError");
      }
      write(key, value);
    };
    first.setLocal(withClubs("t_mine"));
    first.adapter.keep();
    assert.equal(storage.getItem(UNSENT_KEY), other);
  });
});

test("A15 the late answer of a person who left does not erase the next one's change", async () => {
  const server = fakeServer(withClubs("t_a")), b = browser(server), page = await b.visit();
  let open;
  server.gate = new Promise((resolve) => (open = resolve));
  page.star("t_a", "t_new"), page.leave();
  await tick();
  forgetMerged(b.kept, "acc-1");
  const next = JSON.stringify({ id: "acc-2", base: withClubs("t_z"), revision: 1, mine: withClubs("t_z", "t_mine") });
  b.kept.setItem(UNSENT_KEY, next);
  (server.fail = unreachable), open();
  await page.wait();
  assert.equal(b.kept.getItem(UNSENT_KEY), next);
  forgetMerged(b.kept, "acc-2");
  assert.equal(b.waits(), false, "a sign-out empties it, whoever's");
});

test("A16 a change the account refuses for good is not sent again at every page, and a later one passes", async () => {
  const server = fakeServer(withClubs("t_a")), b = browser(server), page = await b.visit();
  server.fail = ({ method, body }) => (method === "PUT" && clubsOf(body).includes("t_bad") ? new AccountApiError(413, { ok: false, error: { code: "CONTRACT_LIMIT", message: "Préférences trop volumineuses.", retry: false } }) : null);
  page.star("t_a", "t_bad"), await page.second(), page.gone();
  assert.equal(b.waits(), false);
  const puts = () => server.calls.filter((c) => c.method === "PUT").length, sent = puts();
  const next = await b.visit();
  await next.second();
  assert.deepEqual([b.stars(), puts() - sent], [["t_a"], 0]);
  next.star("t_a", "t_good"), await next.second();
  assert.deepEqual(clubsOf(server.document), ["t_a", "t_good"]);
});

test("A17 a second star while the first one's save meets another device's: nothing is erased", async () => {
  const server = fakeServer(withClubs("t_a", "t_b")), b = browser(server), page = await b.visit();
  elsewhere(server, "t_a", "t_pc1", "t_pc2"); // on the computer: two added, t_b taken off
  page.star("t_a", "t_b", "t_x");
  let open;
  server.gate = new Promise((resolve) => (open = resolve));
  const saving = page.second();
  await tick();
  page.star("t_a", "t_b", "t_x", "t_y");
  (server.gate = null), open();
  await saving, await page.second();
  assert.deepEqual([b.stars(), clubsOf(server.document)], [["t_a", "t_pc1", "t_pc2", "t_x", "t_y"], ["t_a", "t_pc1", "t_pc2", "t_x", "t_y"]]);
  assert.equal(b.waits(), false);
});

test("A18 the answer of a save is lost and the page stays", async (t) => {
  /** Two clubs, a third starred here: saved, but nobody knows. */
  const start = async () => {
    const server = fakeServer(withClubs("t_a", "t_b")), b = browser(server), page = await b.visit();
    server.mute = true;
    page.star("t_a", "t_b", "t_new"), await page.second();
    server.mute = false;
    assert.deepEqual([clubsOf(server.document), b.waits()], [["t_a", "t_b", "t_new"], true]);
    return { server, b, page };
  };
  await t.test("the star taken off here stays off", async () => {
    const { server, b, page } = await start();
    page.star("t_a", "t_b"), await page.second();
    assert.deepEqual([b.stars(), clubsOf(server.document), b.waits()], [["t_a", "t_b"], ["t_a", "t_b"], false]);
  });
  await t.test("the star taken off elsewhere does not come back with the next one given here", async () => {
    const { server, b, page } = await start();
    elsewhere(server, "t_a", "t_b");
    page.star("t_a", "t_b", "t_new", "t_new2"), await page.second();
    assert.deepEqual([b.stars(), clubsOf(server.document)], [["t_a", "t_b", "t_new2"], ["t_a", "t_b", "t_new2"]]);
  });
  await t.test("a second star that never left, then the first taken off at the next page: only the second stays", async () => {
    const { server, b, page } = await start();
    server.fail = unreachable;
    page.star("t_a", "t_b", "t_new", "t_new2"), await page.second();
    page.star("t_a", "t_b", "t_new2"), page.gone();
    server.fail = null;
    await (await b.visit()).second();
    assert.deepEqual([b.stars(), clubsOf(server.document), b.waits()], [["t_a", "t_b", "t_new2"], ["t_a", "t_b", "t_new2"], false]);
  });
  await t.test("a star that never left is saved with the next one", async () => {
    const server = fakeServer(withClubs("t_a")), b = browser(server), page = await b.visit();
    server.fail = unreachable;
    page.star("t_a", "t_new"), await page.second();
    server.fail = null;
    elsewhere(server, "t_a", "t_phone");
    page.star("t_a", "t_new", "t_new2"), await page.second();
    assert.deepEqual(clubsOf(server.document), ["t_a", "t_phone", "t_new", "t_new2"]);
  });
});

test("A18 the next page opens before the save of the one that went arrives", async (t) => {
  const start = async () => {
    const server = fakeServer(withClubs("t_a")), b = browser(server), page = await b.visit();
    let open;
    server.gate = new Promise((resolve) => (open = resolve));
    page.star("t_a", "t_new"), page.leave();
    await tick();
    page.gone(), (server.gate = null);
    const next = await b.visit();
    assert.deepEqual([b.stars(), clubsOf(server.document)], [["t_a", "t_new"], ["t_a"]]);
    return { server, b, next, arrives: async () => (open(), await next.wait()) };
  };
  await t.test("the star taken off on it stays off", async () => {
    const { server, b, next, arrives } = await start();
    await arrives();
    next.star("t_a"), await next.second(), next.gone();
    await (await b.visit()).second();
    assert.deepEqual([b.stars(), clubsOf(server.document), b.waits()], [["t_a"], ["t_a"], false]);
  });
  await t.test("the star taken off elsewhere stays off", async () => {
    const { server, b, next, arrives } = await start();
    await arrives();
    elsewhere(server, "t_a");
    await next.second();
    assert.deepEqual([b.stars(), clubsOf(server.document)], [["t_a"], ["t_a"]]);
  });
  await t.test("it never arrives: the star is saved by the page that is open", async () => {
    const { server, b, next, arrives } = await start();
    server.fail = unreachable;
    await arrives();
    server.fail = null;
    await next.second();
    assert.deepEqual([clubsOf(server.document), b.waits()], [["t_a", "t_new"], false]);
  });
});

test("the client of /api/account: paths, methods, headers, errors", async () => {
  const seen = [];
  const answers = [];
  const fetch = async (url, init = {}) => {
    seen.push({ url, method: init.method || "GET", headers: init.headers || {}, body: init.body, keepalive: init.keepalive });
    const [status, body] = answers.shift();
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  };
  const api = createAccountApi({ fetch });
  answers.push([200, { accountId: "a", level: 1, isOnboarded: false, pass: "x" }]);
  assert.equal((await api.session()).level, 1);
  answers.push([200, { isOnboarded: true, onboardedAt: "2026-11-29T01:00:00.000Z" }]);
  assert.equal((await api.completeOnboarding()).isOnboarded, true);
  answers.push([200, { contract: null, revision: null }]);
  assert.deepEqual(await api.getPreferences(), { contract: null, revision: null });
  answers.push([200, { revision: 4 }]);
  assert.deepEqual(await api.putPreferences(NOT_CHOSEN, 3), { revision: 4 });
  answers.push([200, { revision: 1 }]);
  await api.putPreferences(NOT_CHOSEN);
  answers.push([200, { format: "vega-account-export" }]);
  assert.equal((await api.exportData()).format, "vega-account-export");
  answers.push([503, { ok: false, error: { code: "DELETION_UNAVAILABLE", message: "La suppression du compte n'est pas encore disponible.", retry: false } }]);
  const failure = await api.erase().catch((e) => e);
  assert.ok(failure instanceof AccountApiError);
  assert.equal(failure.status, 503);
  assert.equal(failure.code, "DELETION_UNAVAILABLE");
  assert.equal(failure.message, "La suppression du compte n'est pas encore disponible.");
  answers.push([409, { ok: false, revision: 9, error: { code: "STALE", message: "x", retry: false } }]);
  const stale = await api.putPreferences(NOT_CHOSEN, 3).catch((e) => e);
  assert.equal(stale.revision, 9);
  assert.deepEqual(
    seen.map((s) => `${s.method} ${s.url}`),
    ["POST /api/account/session", "POST /api/account/onboarding", "GET /api/account/preferences", "PUT /api/account/preferences", "PUT /api/account/preferences", "GET /api/account/export", "DELETE /api/account", "PUT /api/account/preferences"],
  );
  for (const s of seen.filter((s) => s.method !== "GET")) assert.equal(s.headers["content-type"], "application/json");
  assert.equal(seen[3].headers["if-match"], "3");
  assert.equal(seen[4].headers["if-match"], undefined);
  assert.equal(seen[4].headers["if-none-match"], "*");
  assert.deepEqual(JSON.parse(seen[3].body), NOT_CHOSEN);
  // A save outlives the page it is sent from; the other requests do not need to.
  assert.deepEqual(seen.map((s) => Boolean(s.keepalive)), seen.map((s) => s.method === "PUT"));
  // The billing read afresh asks Stripe; an account API that does not know how, or fails to, still says what it holds.
  seen.length = 0;
  answers.push([200, { level: 2 }]);
  assert.equal((await api.getBilling(true)).level, 2);
  answers.push([405, { ok: false, error: { code: "METHOD_NOT_ALLOWED", message: "x", retry: false } }], [200, { level: 3 }]);
  assert.equal((await api.getBilling(true)).level, 3);
  answers.push([200, { url: "https://billing.example" }], [200, { url: "https://billing.example" }]);
  await api.portal({ plan: "pro", interval: "year" });
  await api.portal();
  assert.deepEqual(
    seen.map((s) => `${s.method} ${s.url} ${s.body ?? ""}`.trim()),
    ["POST /api/account/billing", "POST /api/account/billing", "GET /api/account/billing", 'POST /api/account/portal {"plan":"pro","interval":"year"}', "POST /api/account/portal"],
  );
  // A network failure or a non-JSON answer is an AccountApiError of status 0 / the status, never a raw throw.
  const down = createAccountApi({ fetch: async () => { throw new TypeError("fetch failed"); } });
  const offline = await down.getPreferences().catch((e) => e);
  assert.ok(offline instanceof AccountApiError);
  assert.equal(offline.status, 0);
  const html = createAccountApi({ fetch: async () => new Response("<html>", { status: 502 }) });
  const bad = await html.getPreferences().catch((e) => e);
  assert.equal(bad.status, 502);
  assert.equal(bad.code, "ACCOUNT_UNREACHABLE");
});

test("signing out during first sign-in keeps both devices' merged favourites", async () => {
  const server = fakeServer(withClubs("t_remote"));
  const gate = Promise.withResolvers();
  server.gate = gate.promise;
  let local = withClubs("t_mine");
  const { adapter } = adapterFor(server, { readLocal: () => local });
  const sync = createPreferencesSync({ read: () => local, write: (value) => (local = value) });
  sync.setAdapter(adapter);
  await tick();
  assert.equal(server.calls[0].method, "GET");
  const final = adapter.flush(local);
  gate.resolve();
  assert.equal((await final).ok, true);
  sync.setAdapter(null);
  assert.deepEqual(clubsOf(server.document).sort(), ["t_mine", "t_remote"]);
});

for (const undo of [false, true]) {
  test("signing out during conflict resolution keeps the other device's edit and the latest " + (undo ? "removal" : "addition"), async () => {
    const original = withClubs("t_start");
    const server = fakeServer(original);
    const { adapter, setLocal } = adapterFor(server, { local: original });
    adapter.rebase(await adapter.load());
    elsewhere(server, "t_start", "t_remote");
    const gate = Promise.withResolvers();
    server.gate = gate.promise;
    const sent = withClubs("t_start", "t_mine");
    const pending = adapter.save(sent);
    await tick();
    const latest = undo ? original : withClubs("t_start", "t_mine", "t_last");
    setLocal(latest);
    adapter.keep();
    const final = adapter.flush(latest);
    gate.resolve();
    await pending;
    assert.equal((await final).ok, true);
    assert.deepEqual(clubsOf(server.document).sort(), [...clubsOf(latest), "t_remote"].sort());
    assert.equal(server.maxActive, 1);
  });
}

for (const [label, createStorage] of [["full", memoryStorage], ["compact", compactStorage]]) {
  test("a delayed tab cannot discard a newer " + label + " pending record from the same account", async () => {
    const storage = createStorage();
    storage.setItem(MERGED_KEY, '["acc-1"]');
    const original = withClubs("t_a");
    const server = fakeServer(original);
    const first = adapterFor(server, { storage, local: original });
    const next = adapterFor(server, {
      storage, local: original,
      api: { ...server.api, putPreferences: async () => { throw unreachable(); } },
    });
    first.adapter.rebase(await first.adapter.load());
    next.adapter.rebase(await next.adapter.load());
    const gate = Promise.withResolvers();
    server.gate = gate.promise;
    const old = first.adapter.save(withClubs("t_a", "t_b"));
    await tick();
    const latest = withClubs("t_a", "t_b", "t_c");
    next.setLocal(latest);
    next.adapter.keep();
    await assert.rejects(next.adapter.save(latest));
    const pending = storage.getItem(UNSENT_KEY);
    assert.ok(pending);
    gate.resolve();
    await old;
    assert.equal(storage.getItem(UNSENT_KEY), pending);
    // Applying a sync answer to the stores also fires the browser's change listener.
    first.setLocal(server.document);
    first.adapter.keep();
    assert.equal(storage.getItem(UNSENT_KEY), pending);
    const reload = adapterFor(server, { storage, local: latest }).adapter;
    assert.deepEqual(reload.rebase(await reload.load()), latest);
  });
}

test("signing out during reload keeps favourites left pending by an earlier page", async () => {
  const storage = memoryStorage(), original = withClubs("t_a");
  storage.setItem(MERGED_KEY, '["acc-1"]');
  const mine = withClubs("t_a", "t_local");
  storage.setItem(UNSENT_KEY, JSON.stringify({ id: "acc-1", base: original, revision: 1, mine }));
  const server = fakeServer(original);
  elsewhere(server, "t_a", "t_remote");
  const { adapter } = adapterFor(server, { local: mine, storage });
  const load = adapter.load();
  const final = adapter.flush(mine);
  await load;
  assert.equal((await final).ok, true);
  assert.deepEqual(clubsOf(server.document).sort(), ["t_a", "t_local", "t_remote"]);
});

test("a throttled conflict read delays the final save and retries the latest edit once", async (t) => {
  const now = Date.UTC(2028, 1, 1);
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now });
  const calls = [];
  let local = withClubs("t_start");
  let remote = local, revision = 1, throttle = true;
  const api = createAccountApi({ fetch: async (path, { method, headers, body }) => {
    if (path === "/api/account/billing") return Response.json({ level: 2 });
    assert.equal(path, "/api/account/preferences");
    calls.push(method);
    if (method === "PUT") {
      if (headers["if-match"] !== String(revision))
        return Response.json({ error: { code: "STALE" }, revision }, { status: 409 });
      remote = JSON.parse(body);
      return Response.json({ revision: ++revision });
    }
    if (revision === 2 && throttle) {
      throttle = false;
      return new Response(null, { status: 429, headers: { "Retry-After": "30" } });
    }
    return Response.json({ contract: remote, revision });
  } });
  const read = () => local;
  const adapter = createAccountAdapter({ api, accountId: "acc-1", readLocal: read, storage: memoryStorage() });
  const sync = createPreferencesSync({ read, write: (value) => (local = value) });
  const pass = async (ms) => {
    t.mock.timers.tick(ms);
    await new Promise((resolve) => setImmediate(resolve));
  };
  t.after(() => sync.setAdapter(null));
  sync.setAdapter(adapter);
  await pass(0);
  remote = withClubs("t_start", "t_remote");
  revision++;
  local = withClubs("t_start", "t_one");
  sync.changed();
  await pass(1000);
  assert.deepEqual(calls, ["GET", "PUT", "GET"]);
  local = withClubs("t_start", "t_one", "t_two");
  sync.changed();
  sync.leaving();
  await pass(1000);
  assert.equal((await adapter.flush(local)).ok, false);
  assert.equal((await api.getBilling()).level, 2);
  await pass(28_999);
  assert.deepEqual(calls, ["GET", "PUT", "GET"]);
  await pass(1);
  await pass(30_000);
  assert.deepEqual(calls, ["GET", "PUT", "GET", "PUT", "GET", "PUT"]);
  assert.deepEqual(clubsOf(remote).sort(), ["t_one", "t_remote", "t_start", "t_two"]);
});

test("two first sign-ins that both saw an empty account keep both browsers' favourites", async () => {
  let remote = null, revision = null, firstReads = 0;
  const ready = Promise.withResolvers(), puts = [];
  const fetch = async (_, { method, headers, body }) => {
    if (method === "GET") {
      const snapshot = { contract: remote, revision };
      if (revision == null) {
        if (++firstReads === 2) ready.resolve();
        await ready.promise;
      }
      return Response.json(snapshot);
    }
    puts.push([headers["if-none-match"], headers["if-match"]]);
    if ((headers["if-none-match"] === "*" && remote) ||
        (headers["if-match"] && Number(headers["if-match"]) !== revision))
      return Response.json({ error: { code: "STALE" }, revision }, { status: 409 });
    remote = JSON.parse(body);
    return Response.json({ revision: ++revision });
  };
  const clients = ["t_one", "t_two"].map((id) =>
    adapterFor({ api: createAccountApi({ fetch }) }, { local: withClubs(id) }));
  await Promise.all(clients.map(({ adapter }) => adapter.load()));
  assert.deepEqual(clubsOf(remote).sort(), ["t_one", "t_two"]);
  assert.deepEqual(puts, [["*", undefined], ["*", undefined], [undefined, "1"]]);
  assert.equal(revision, 2);
  assert.ok(clients.every(({ storage }) => hasMerged(storage, "acc-1")));
});
