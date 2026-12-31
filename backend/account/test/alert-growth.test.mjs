// The hourly check against the account store. Only the public API and outgoing mail are simulated.
import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { createAlertRun } from "../src/alert-run.mjs";
import { createAddressSeal } from "../src/alert-address.mjs";
import { createKeyring } from "../src/pass.mjs";
import { createPool, createStore } from "../src/store.mjs";
import { createStoreClient, localInvoker } from "../src/store-client.mjs";
import { DSN, freshBase, SITE, skipDb as skip } from "./support.mjs";

const season = "2027/2028";
const league = { id: "l_0275VP", name: "Ligue 2" };
const keyring = createKeyring({ current: "p1", keys: { p1: Buffer.alloc(32, 3) } });
const seal = createAddressSeal(keyring);
let db, pool, store;
before(async () => {
  if (skip) return;
  db = await freshBase();
  pool = createPool(DSN, { role: "vega_account" });
  store = createStoreClient(localInvoker(createStore({ pool }).handle));
});
after(async () => {
  await pool?.end();
  await db?.end();
});

async function watch(rule, answer, known = [], { birth = () => Response.json({ data: { birth_date: "2008-05-01" } }), times, beforeMail } = {}) {
  const accountId = "watch";
  await db.query("DELETE FROM account.accounts");
  await store.call("session", { accountId });
  await db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ($1, 3, 'test')", [accountId]);
  await store.call("createAlert", { accountId, title: "Ligue 2", rule, known, sealed: seal.seal(accountId, "me@example.com"), lang: "fr" });
  const mails = [];
  const run = createAlertRun({
    store: { call(command, fields) {
      if (command === "owedAlerts") beforeMail?.();
      return store.call(command, fields);
    } },
    times, origin: "https://read.example.com", keyring, seal, site: SITE, now: () => Date.parse("2028-03-05T12:15:00Z"),
    draw: async () => new Response(null, { status: 404 }),
    fetch: async ({ pathname, searchParams }, { signal }) => {
      if (pathname === "/api/dashboard/manifest") return Response.json({ defaultSeason: season, seasons: [{ id: season, chunks: [] }], competitions: [] });
      if (pathname === "/api/read/player") return new Response("{}", { status: 404 });
      if (pathname.startsWith("/api/players/")) return birth(signal, pathname);
      return Response.json(answer(pathname, searchParams));
    },
    mailer: { contact: "hello@example.com", deliver: async (_, mail) => (mails.push(mail), { ok: true }) },
  });
  return { run, mails, accountId };
}

for (const kind of ["rise", "starter"]) {
  test(`L8: ${kind} includes a wide midfielder among midfielders, without the winger`, { skip }, async () => {
    const rows = ["Milieu excentré", "Ailier / milieu offensif"].map((position, i) => ({
      id: `p_aaaaa${i}`, name: `Player ${i}`, position, grade_before: 48, grade_last: 61, minutes_before: 45, minutes_last: 315, delta: kind === "rise" ? 13 : 270,
    }));
    const { run, mails } = await watch({ kind, leagues: [league], line: "M" }, () => ({ data: { up: rows, minutes: rows } }));
    assert.equal((await run()).found, 1);
    assert.equal(mails[0].subject, "Alerte Agon : Player 0");
  });
}

const player = (n) => ({ id: `p_${String(n).padStart(6, "0")}`, name: `Player ${n}`, goals: 10 });
const stat = { kind: "stat", stat: "goals", min: 10, leagues: [league] };
const known = Array.from({ length: 99 }, (_, n) => ({ mark: `${player(n + 1).id}:${season}`, detail: player(n + 1) }));
const ranking = (page, generation = "12") => ({
  data: { players: Array.from({ length: page === 1 ? 100 : 2 }, (_, i) => player((page - 1) * 100 + i + 1)) },
  pagination: { page, limit: 100, total: 102, pages: 2, generation },
});

test("L4: a rule that grows past one page mails every new player once, including 101st place", { skip }, async () => {
  const pages = [];
  const { run, mails } = await watch(stat, (_, params) => {
    const page = Number(params.get("page"));
    pages.push([page, params.get("generation")]);
    return ranking(page);
  }, known);
  assert.equal((await run()).found, 3);
  assert.deepEqual(pages, [[1, null], [2, "12"]]);
  assert.equal(mails[0].subject, "Alerte Agon : Player 100, Player 101, Player 102");
  assert.equal((await run()).found, 0);
  assert.equal(mails.length, 1);
});

test("L15: a changed or incomplete second page leaves even the first page unannounced", { skip }, async () => {
  for (const bad of [ranking(2, "13"), { ...ranking(2), data: { players: [player(101)] } }]) {
    const { run, mails } = await watch(stat, (_, params) => params.get("page") === "1" ? ranking(1) : bad, known);
    const { found, failed } = await run();
    assert.deepEqual([found, failed, mails.length], [0, 1, 0]);
  }
});

test("L15: a ranking of 99 without an age condition never depends on 99 profile reads", { skip }, async () => {
  let profiles = 0, checked;
  const { run, mails } = await watch(stat, () => ({ data: { players: Array.from({ length: 99 }, (_, i) => player(i)) } }), [], {
    beforeMail: () => { checked = profiles; },
    birth: () => { profiles++; return new Response("{}", { status: 503 }); },
  });
  const { found, failed } = await run();
  assert.deepEqual([checked, found, failed, mails.length], [0, 99, 0, 1]);
  assert.ok(profiles <= 32); // At most the 16 named players, and the API's one extra attempt on a 503.
});

test("L19: the displayed scorers keep their age when available, without reading the whole ranking", { skip }, async () => {
  const reads = new Set();
  const players = Array.from({ length: 99 }, (_, i) => ({ ...player(i), team: "Club" }));
  const { run, mails } = await watch(stat, () => ({ data: { players } }), [], {
    birth: (_, path) => {
      reads.add(path);
      return Response.json({ data: { birth_date: "2008-02-01" } });
    },
  });
  assert.equal((await run()).mailed, 1);
  assert.ok(mails[0].html.includes("20 ans · Club"));
  assert.equal(mails[0].text.match(/20 ans · Club/g)?.length, 16);
  assert.ok(mails[0].text.includes("\n\n+83\n\n"));
  assert.deepEqual(reads, new Set(players.slice(0, 16).map(({ id }) => "/api/players/" + id)));
});

test("L19: a missing optional age cannot hold the e-mail or leave a pending request", { skip }, async () => {
  let interrupted = false;
  const { run, mails } = await watch(stat, () => ({ data: { players: [{ ...player(1), team: "Club" }] } }), [], {
    birth: (signal) => new Promise((resolve) => {
      const late = setTimeout(() => resolve(Response.json({ data: { birth_date: "2008-02-01" } })), 500);
      signal.addEventListener("abort", () => { interrupted = true; clearTimeout(late); resolve(new Response("{}", { status: 404 })); }, { once: true });
    }),
  });
  assert.equal((await run()).mailed, 1);
  assert.equal(interrupted, true);
  assert.ok(mails[0].text.includes("Club") && !mails[0].text.includes("20 ans"));
});

test("L15: a slow age check is cancelled inside the rule and mail already owed can still leave", { skip }, async () => {
  let interrupted = false;
  const { run, mails, accountId } = await watch({ ...stat, ageMax: 22 }, () => ({ data: { players: [player(100)] } }), [], {
    times: { check: 100, mail: 1000, story: 200 },
    birth: (signal) => new Promise((resolve) => {
      // The API timeout alone would allow repeated waves of reads long beyond the check's deadline.
      const reply = setTimeout(() => resolve(Response.json({ data: { birth_date: "2008-05-01" } })), 300);
      signal.addEventListener("abort", () => { interrupted = true; clearTimeout(reply); resolve(new Response("{}", { status: 503 })); }, { once: true });
    }),
  });
  const { alerts: [alert] } = await store.call("listAlerts", { accountId });
  await store.call("recordFinds", { accountId, alertId: alert.id, finds: [{ mark: known[0].mark, detail: { ...player(1), value: 10 } }] });
  const { found, failed, mailed } = await run();
  assert.deepEqual([interrupted, found, failed, mailed, mails[0].subject], [true, 0, 1, 1, "Alerte Agon : Player 1"]);
});
