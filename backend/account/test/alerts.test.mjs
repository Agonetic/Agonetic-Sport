// The alerts an account keeps (sql/014, src/alert-store.mjs), through the real store on a local PostgreSQL. Failure modes:
// FAILURE_MODES.md, section 22.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { MAILS_A_DAY, MAILS_A_DAY_IN_ALL } from "../src/alert-store.mjs";
import { isRule } from "../src/alert-rules.mjs";
import { createAddressSeal } from "../src/alert-address.mjs";
import { createAlertRun } from "../src/alert-run.mjs";
import { createFront } from "../src/front.mjs";
import { createSessionVerifier } from "../src/session.mjs";
import { createKeyring } from "../src/pass.mjs";
import { createStore, createPool } from "../src/store.mjs";
import { createStoreClient, localInvoker, StoreRefusal, StoreUnavailable } from "../src/store-client.mjs";
import { ALERT_PLANS } from "../../../dashboard/shared/assistant-plans.js";
import { AUTH_URL, DSN, event, freshBase, jwksServer, makeKey, NOW, rowsOf, SITE, skipDb as skip, token } from "./support.mjs";

const LIGUE_2 = [{ id: "l_0275VP", name: "Ligue 2" }];
const RISE = { kind: "rise", leagues: LIGUE_2, ageMax: 22 };
const SEALED = "p1.aaaa.bbbb.cccc";
const find = (n, more = {}) => ({ mark: `p_aaaaa${n}:2026/2027`, detail: { id: `p_aaaaa${n}`, name: `Joueur ${n}`, last: 57.9, ...more } });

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
const refusal = (promise, code) => assert.rejects(promise, (error) => error instanceof StoreRefusal && error.code === code);
/** An account with a plan. */
async function person(id, level = 3) {
  await store.call("session", { accountId: id });
  if (level > 1) await db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ($1, $2, 'test') ON CONFLICT (account_id) DO UPDATE SET level = excluded.level", [id, level]);
  return id;
}
const make = (accountId, more = {}) => store.call("createAlert", { accountId, title: "Un jeune explose en Ligue 2", rule: RISE, sealed: SEALED, lang: "fr", known: [], ...more });
const owedTo = async (accountId) => (await store.call("owedAlerts", {})).mails.find((mail) => mail.accountId === accountId) ?? null;
const forget = () => db.query("DELETE FROM account.accounts; DELETE FROM account.alert_deliveries");
// Move the delivery clock between hourly checks without waiting.
const later = (hours) => db.query("UPDATE account.alert_deliveries SET mailed_at = mailed_at - $1 * interval '1 hour', retry_at = retry_at - $1 * interval '1 hour'", [hours]);

test("a rule holds the fields of its kind and nothing else", () => {
  const player = { id: "p_aaaaa1", name: "Élie Durand" };
  for (const rule of [RISE, { kind: "starter", leagues: LIGUE_2, line: "A" }, { kind: "stat", stat: "goals", min: 10 }, { kind: "stat", stat: "xg", min: 7.5, leagues: LIGUE_2, ageMin: 18, ageMax: 21, minutes: 450 }, { kind: "player", player, on: "goal" }]) assert.ok(isRule(rule), JSON.stringify(rule));
  for (const rule of [
    null, [], {}, { kind: "toString" }, { kind: "rise" }, { ...RISE, leagues: [] }, { ...RISE, leagues: [LIGUE_2[0], LIGUE_2[0]] }, { ...RISE, leagues: [{ id: "l_0275VP" }] }, { ...RISE, leagues: [{ id: "all", name: "Toutes" }] },
    { ...RISE, ageMax: 22.5 }, { ...RISE, ageMax: 5 }, { ...RISE, ageMin: 23 }, { ...RISE, line: "BU" }, { ...RISE, extra: 1 }, { kind: "stat", stat: "goals" }, { kind: "stat", stat: "value", min: 1 }, { kind: "stat", stat: "goals", min: 0 }, { kind: "stat", stat: "goals", min: "10" },
    { kind: "player", player, on: "card" }, { kind: "player", player: { ...player, name: "a\u0000b" }, on: "goal" }, { kind: "player", player: { id: "t_aaaaa1", name: "Club" }, on: "goal" },
  ]) assert.equal(isRule(rule), false, JSON.stringify(rule));
});

test("L1: the address is read by who holds the pass key and for its own account alone", () => {
  const ring = (current, keys) => createKeyring({ current, keys });
  const key = (n) => Buffer.alloc(32, n);
  const seal = createAddressSeal(ring("p1", { p1: key(9) }));
  const sealed = seal.seal("acc-1", "person@example.com");
  assert.doesNotMatch(sealed, /person|example/);
  assert.notEqual(sealed, seal.seal("acc-1", "person@example.com"));
  assert.equal(seal.open("acc-1", sealed), "person@example.com");
  // Another account's row, another key, a changed character: nothing, never an error.
  assert.equal(seal.open("acc-2", sealed), null);
  assert.equal(createAddressSeal(ring("p1", { p1: key(8) })).open("acc-1", sealed), null);
  const changed = sealed.slice(0, -2) + (sealed.at(-2) === "A" ? "B" : "A") + sealed.at(-1);
  assert.notEqual(changed, sealed);
  assert.equal(seal.open("acc-1", changed), null);
  for (const bad of ["", "p1", "p2.a.b.c", null]) assert.equal(seal.open("acc-1", bad), null);
  // The key of the pass changed: the former one still opens while it is listed.
  assert.equal(createAddressSeal(ring("p2", { p1: key(9), p2: key(7) })).open("acc-1", sealed), "person@example.com");
});

test("an alert is made, listed with what it found, and deleted; its address goes with the last one", { skip }, async () => {
  const id = await person("a0");
  assert.deepEqual(await store.call("listAlerts", { accountId: id }), { level: 3, max: ALERT_PLANS[3], alerts: [] });
  const { alert, isNew, left } = await make(id, { known: [find(1)] });
  assert.deepEqual([alert.title, alert.found, isNew, left], ["Un jeune explose en Ligue 2", 0, true, ALERT_PLANS[3] - 1]);
  await store.call("recordFinds", { accountId: id, alertId: alert.id, finds: [find(1), find(2)] });
  const [held] = (await store.call("listAlerts", { accountId: id })).alerts;
  assert.deepEqual([held.found, held.last.names], [1, ["Joueur 2"]]);
  // Asked twice, there is one alert, and what it found stays.
  const again = await make(id, { title: "Autre titre" });
  assert.deepEqual([again.isNew, again.alert], [false, held]);
  const other = (await make(id, { rule: { ...RISE, ageMax: 21 } })).alert;
  assert.deepEqual(await store.call("deleteAlert", { accountId: id, alertId: alert.id }), { deleted: true });
  assert.equal((await rowsOf(db, id)).alert_targets, 1);
  assert.deepEqual(await store.call("deleteAlert", { accountId: id, alertId: alert.id }), { deleted: false });
  await store.call("deleteAlert", { accountId: id, alertId: other.id });
  const { alert_targets, alerts, alert_finds } = await rowsOf(db, id);
  assert.deepEqual([alert_targets, alerts, alert_finds], [0, 0, 0]);
});

test("L2: no plan, no alert; a plan has so many", { skip }, async () => {
  await refusal(make(await person("a2-free", 1)), "LEVEL_REQUIRED");
  assert.equal((await rowsOf(db, "a2-free")).alert_targets, 0);
  const id = await person("a2", 2);
  for (let n = 0; n < ALERT_PLANS[2]; n += 1) await make(id, { rule: { ...RISE, ageMax: 20 + n } });
  await refusal(make(id, { rule: { ...RISE, ageMax: 40 } }), "ALERTS_LIMIT");
  // The one it holds already is still found.
  assert.equal((await make(id, { rule: { ...RISE, ageMax: 20 } })).isNew, false);
});

test("L3: another account's alert is one that never was", { skip }, async () => {
  const mine = await person("a3"), other = await person("a3-other");
  const { alert } = await make(mine);
  assert.deepEqual(await store.call("deleteAlert", { accountId: other, alertId: alert.id }), { deleted: false });
  assert.deepEqual(await store.call("recordFinds", { accountId: other, alertId: alert.id, finds: [find(1)] }), { added: 0 });
  assert.deepEqual((await store.call("listAlerts", { accountId: other })).alerts, []);
});

test("L4: a find is owed until it was sent, once; what was true at first is never sent", { skip }, async () => {
  await forget();
  const id = await person("a4");
  const { alert } = await make(id, { known: [find(1)] });
  assert.equal(await owedTo(id), null);
  assert.deepEqual(await store.call("recordFinds", { accountId: id, alertId: alert.id, finds: [find(1), find(2)] }), { added: 1 });
  assert.deepEqual(await owedTo(id), { accountId: id, sealed: SEALED, lang: "fr", finds: [{ alertId: alert.id, title: "Un jeune explose en Ligue 2", kind: "rise", ...find(2) }] });
  // The same player found again an hour later, then again after the e-mail: nothing new.
  assert.deepEqual(await store.call("recordFinds", { accountId: id, alertId: alert.id, finds: [find(2, { last: 60 })] }), { added: 0 });
  assert.deepEqual(await store.call("markMailed", { accountId: id, finds: [{ alertId: alert.id, mark: find(2).mark }] }), { marked: 1 });
  assert.deepEqual(await store.call("markMailed", { accountId: id, finds: [{ alertId: alert.id, mark: find(2).mark }] }), { marked: 0 });
  await store.call("recordFinds", { accountId: id, alertId: alert.id, finds: [find(2)] });
  assert.equal(await owedTo(id), null);
});

test("L5: so many e-mails a day for one account, so many for all; the rest waits, none is lost", { skip }, async () => {
  await forget();
  const id = await person("a5");
  const { alert } = await make(id);
  for (let n = 1; n <= MAILS_A_DAY + 1; n += 1) {
    await later(2);
    await store.call("recordFinds", { accountId: id, alertId: alert.id, finds: [find(n)] });
    const owed = await owedTo(id);
    if (n > MAILS_A_DAY) {
      assert.equal(owed, null);
      assert.equal((await store.call("owedAlerts", {})).held, 1);
    } else await store.call("markMailed", { accountId: id, finds: owed.finds.map(({ alertId, mark }) => ({ alertId, mark })) });
  }
  await later(25);
  assert.equal((await owedTo(id)).finds.length, 1);
  // Everybody's: the one that waits the longest goes first.
  for (let n = 0; n < MAILS_A_DAY_IN_ALL + 2; n += 1) {
    const one = await person(`a5-${n}`);
    const made = await make(one);
    await store.call("recordFinds", { accountId: one, alertId: made.alert.id, finds: [find(1)] });
  }
  const { mails, held } = await store.call("owedAlerts", {});
  assert.deepEqual([mails.length, held, mails[0].accountId, mails[1].accountId], [MAILS_A_DAY_IN_ALL, 3, id, "a5-0"]);
});

test("L6: a plan that ends puts its alerts to sleep; one that comes back wakes them", { skip }, async () => {
  await forget();
  const id = await person("a6", 2);
  const { alert } = await make(id);
  await store.call("recordFinds", { accountId: id, alertId: alert.id, finds: [find(1)] });
  const due = async () => (await store.call("dueAlerts", {})).map(({ accountId, alertId, level, rule }) => [accountId, alertId, level, rule]);
  assert.deepEqual(await due(), [[id, alert.id, 2, RISE]]);
  await db.query("DELETE FROM account.grants WHERE account_id = $1", [id]);
  assert.deepEqual([await due(), await owedTo(id)], [[], null]);
  // Still listed, and still deletable.
  assert.deepEqual([(await store.call("listAlerts", { accountId: id })).alerts.length, (await store.call("listAlerts", { accountId: id })).max], [1, 0]);
  await person(id, 2);
  assert.equal((await due()).length, 1);
  assert.equal((await owedTo(id)).finds.length, 1);
});

test("the alerts left alone the longest are checked first", { skip }, async () => {
  await forget();
  const id = await person("a7");
  const [one, two] = [(await make(id)).alert.id, (await make(id, { rule: { ...RISE, ageMax: 20 } })).alert.id];
  await store.call("recordFinds", { accountId: id, alertId: one, finds: [] });
  assert.deepEqual((await store.call("dueAlerts", {})).map(({ alertId }) => alertId), [two, one]);
  await store.call("recordFinds", { accountId: id, alertId: two, finds: [] });
  assert.deepEqual((await store.call("dueAlerts", {})).map(({ alertId }) => alertId), [one, two]);
});

test("L7: exported with the account and erased with it; a command with a wrong value writes nothing", { skip }, async () => {
  const id = await person("a8");
  const { alert } = await make(id, { known: [find(1)] });
  await store.call("recordFinds", { accountId: id, alertId: alert.id, finds: [find(2)] });
  const { alerts } = await store.call("export", { accountId: id });
  assert.deepEqual([alerts.sealed, alerts.language, alerts.list.length, alerts.list[0].watches], [SEALED, "fr", 1, RISE]);
  assert.deepEqual(alerts.list[0].finds.map(({ name, wasAlreadyTrue = false, mailedAt }) => [name, wasAlreadyTrue, mailedAt]), [["Joueur 1", true, undefined], ["Joueur 2", false, null]]);
  for (const bad of [{ title: "" }, { title: "x".repeat(121) }, { rule: { kind: "rise" } }, { sealed: "person@example.com" }, { lang: "xx" }, { known: [{ mark: "x", detail: {} }] }, { known: [{ mark: find(1).mark, detail: [] }] }]) await refusal(make(id, bad), "INVALID_COMMAND");
  await store.call("erase", { accountId: id });
  const { alert_targets, alerts: left, alert_finds } = await rowsOf(db, id);
  assert.deepEqual([alert_targets, left, alert_finds], [0, 0, 0]);
  await refusal(make(id), "ACCOUNT_ERASED");
});

// The hourly check and the site's routes, on the real store; the read API and the sender are stand-ins.
const KEYRING = createKeyring({ current: "p1", keys: { p1: Buffer.alloc(32, 9) } });
const SEAL = createAddressSeal(KEYRING);
function outside({ up = [], isDown = false, client = store } = {}) {
  const at = { up, isDown, reads: [], mails: [], refuses: false, logs: [], drawn: [], draw: async () => new Response("png", { headers: { "content-type": "image/png", "x-club-colour": "#093877" } }), ms: Date.parse("2026-12-31T12:00:00Z") };
  const answers = (path) => {
    if (path === "/api/dashboard/manifest") return { defaultSeason: "2026/2027", seasons: [{ id: "2026/2027", chunks: [{ leagueId: "l_0275VP", meta: { startDate: "2026-08-08" } }] }], competitions: [] };
    if (path === "/api/player-form") return { data: { up: at.up } };
    return { data: { birth_date: "2006-01-01" } };
  };
  at.run = createAlertRun({
    store: client, origin: "https://read.example.com", keyring: KEYRING, seal: SEAL, site: "https://app.agonetic.com", now: () => at.ms, log: (line) => at.logs.push(line),
    fetch: async (url) => {
      at.reads.push(url.pathname);
      return at.isDown ? new Response("{}", { status: 503 }) : Response.json(answers(url.pathname));
    },
    draw: async (url, options) => (at.drawn.push(url), at.draw(url, options)),
    times: { check: 30_000, mail: 36_000, story: 200 },
    mailer: { contact: "hello@agonetic.com", deliver: async (to, mail, key) => {
      at.mails.push({ to, subject: mail.subject, html: mail.html, key });
      await at.duringDelivery?.();
      if (at.answer) return at.answer;
      if (at.refuses === true) return { ok: false, status: 422 };
      return { ok: !at.refuses, ...(at.refuses && { status: 409, name: at.refuses }) };
    } },
  });
  return at;
}
const riser = (n) => ({ id: `p_aaaaa${n}`, name: `Joueur ${n}`, team: { name: "Club" }, position: "Avant-centre", grade_before: 48, grade_last: 58, delta: 10 });

test("L13: an hour finds, writes once and sends once; one e-mail holds all of an account's alerts", { skip }, async () => {
  await forget();
  const [one, two] = [await person("r1"), await person("r2")];
  const sealed = (id) => SEAL.seal(id, `${id}@example.com`);
  await make(one, { sealed: sealed(one), known: [find(1)] });
  await make(one, { sealed: sealed(one), title: "Autre", rule: { ...RISE, ageMax: 21 }, known: [find(1)] });
  await make(two, { sealed: sealed(two), known: [find(1)] });
  const at = outside({ up: [riser(1)] });
  assert.deepEqual(await at.run(), { due: 3, checked: 3, failed: 0, found: 0, mailed: 0, plain: 0, unsent: 0, unreadable: 0, held: 0 });
  // Everybody's alerts on a competition cost one read of it.
  assert.equal(at.reads.filter((path) => path === "/api/player-form").length, 1);
  at.up = [riser(1), riser(2)];
  assert.deepEqual(await at.run(), { due: 3, checked: 3, failed: 0, found: 3, mailed: 2, plain: 2, unsent: 0, unreadable: 0, held: 0 });
  assert.deepEqual(at.mails.map(({ to, subject }) => [to, subject]).sort(), [["r1@example.com", "Alerte Agon : Joueur 2"], ["r2@example.com", "Alerte Agon : Joueur 2"]]);
  assert.equal((await at.run()).mailed, 0);
  assert.equal(at.mails.length, 2);
  assert.doesNotMatch(at.logs.join("\n"), /example|Joueur|r1|Ligue|p_/);
});

test("L14: the sender refuses: owed still, and the same e-mail an hour later; an address that does not open is counted and left", { skip }, async () => {
  await forget();
  const id = await person("r3"), lost = await person("r4");
  await make(id, { sealed: SEAL.seal(id, "r3@example.com") });
  await make(lost);
  const at = outside({ up: [riser(1)] });
  at.refuses = true;
  const { mailed, unsent, unreadable } = await at.run();
  assert.deepEqual([mailed, unsent, unreadable], [0, 1, 1]);
  at.refuses = false;
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails[0].key, at.mails[1].key);
});

test("L20: the picture is asked before the e-mail leaves; not drawn, late or not a picture, the e-mail leaves without", { skip }, async () => {
  const photo = `${"a".repeat(64)}.webp`, shown = { ...riser(1), image_url: `https://cdn.example/${photo}` };
  const answers = {
    "drawn": [undefined, 0],
    "refused": [async () => new Response(null, { status: 502 }), 1],
    "another page": [async () => new Response("<html>", { headers: { "content-type": "text/html" } }), 1],
    "no answer": [async () => Promise.reject(new TypeError("fetch failed")), 1],
    "late": [() => new Promise((resolve) => setTimeout(resolve, 600, new Response("png"))), 1],
  };
  for (const [i, [name, [draw, plain]]] of Object.entries(answers).entries()) {
    await forget();
    const id = await person(`q${i}`);
    await make(id, { sealed: SEAL.seal(id, `${id}@example.com`) });
    const at = outside({ up: [shown] });
    if (draw) at.draw = draw;
    const told = await at.run();
    assert.deepEqual([told.mailed, told.plain], [1, plain], name);
    assert.deepEqual(at.drawn, [`https://app.agonetic.com/api/alert-image?photo=${photo}`], name);
    assert.equal(at.mails[0].html.includes("/api/alert-image"), !plain, name);
  }
});

test("L21: it left, the base did not hear, and the picture changed: Resend refuses the second text, and it counts as sent", { skip }, async () => {
  await forget();
  const id = await person("q9");
  await make(id, { sealed: SEAL.seal(id, "q9@example.com") });
  const at = outside({ up: [riser(1)] });
  at.refuses = "invalid_idempotent_request";
  assert.equal((await at.run()).mailed, 1);
  assert.equal((await at.run()).mailed, 0);
  assert.equal(at.mails.length, 1);
});

test("L15: the read API is down: nothing found, nothing sent, nothing lost, and the queue still turns", { skip }, async () => {
  await forget();
  const id = await person("r5");
  await make(id, { sealed: SEAL.seal(id, "r5@example.com") });
  const at = outside({ up: [riser(1)], isDown: true });
  assert.deepEqual(await at.run(), { due: 1, checked: 0, failed: 1, found: 0, mailed: 0, plain: 0, unsent: 0, unreadable: 0, held: 0 });
  at.isDown = false;
  assert.equal((await at.run()).mailed, 1);
});

test("the site lists and deletes an account's alerts, by its session alone; its export holds the address, in clear", { skip }, async () => {
  await forget();
  const key = makeKey("neon-key-1"), logs = [];
  const front = createFront({ verifier: createSessionVerifier({ authUrl: AUTH_URL, fetchJwks: jwksServer(() => [key]).fetch, clock: () => NOW }), origins: [SITE], keyring: KEYRING, store, clock: () => NOW, log: (line) => logs.push(line) });
  const ask = async (method, path, sub, body, email = "new@example.com") => {
    const out = await front(event(method, path, { headers: { Origin: SITE, "X-Vega-Session": token(key, { sub, email }), ...(body && { "Content-Type": "application/json" }) }, body: body && JSON.stringify(body) }));
    return { status: out.statusCode, body: JSON.parse(out.body) };
  };
  const id = await person("s1"), other = await person("s2");
  const { alert } = await make(id, { sealed: SEAL.seal(id, "old@example.com") });
  assert.deepEqual((await ask("GET", "/account/alerts", other)).body.alerts, []);
  assert.equal((await rowsOf(db, other)).alert_targets, 0);
  // Listed, the alerts go to the address of today's session.
  assert.deepEqual((await ask("GET", "/account/alerts", id)).body, { level: 3, max: ALERT_PLANS[3], alerts: [alert] });
  const { body } = await ask("GET", "/account/export", id);
  assert.deepEqual([body.alerts.address, body.alerts.sealed, body.alerts.list.length], ["new@example.com", undefined, 1]);
  assert.deepEqual((await ask("GET", "/account/export", other)).body.alerts, { list: [] });
  assert.equal((await ask("POST", "/account/alerts/delete", id, { id: "x" })).status, 400);
  assert.deepEqual((await ask("POST", "/account/alerts/delete", other, { id: alert.id })).body, { deleted: false });
  assert.deepEqual((await ask("POST", "/account/alerts/delete", id, { id: alert.id })).body, { deleted: true });
  assert.equal((await ask("GET", "/account/alerts", id)).body.alerts.length, 0);
  assert.doesNotMatch(logs.join("\n"), new RegExp(`${alert.id}|example|Ligue`));
});

test("L16: only AWS starts the check, and each of its rules starts its own work", async () => {
  const ran = [];
  const front = createFront({ verifier: { verify: async () => ({ ok: false, reason: "missing" }) }, origins: [SITE], keyring: KEYRING, store: { call: async () => null }, billing: { daily: async () => ran.push("daily") }, runAlerts: async () => ran.push("alerts") });
  await front({ source: "aws.events", run: "alerts" });
  await front({ source: "aws.events" });
  await front({ ...event("POST", "/account/alerts"), source: "aws.events", run: "alerts" });
  assert.deepEqual(ran, ["alerts", "daily"]);
});

const startAlert = async (id) => (await make(id, { sealed: SEAL.seal(id, `${id}@example.com`) })).alert.id;

test("L5: a quick retry cannot send a second batch, even if the last alert was removed during delivery", { skip }, async () => {
  await forget();
  const id = await person("restart"), alertId = await startAlert(id);
  const at = outside({ up: [riser(1)] });
  at.duringDelivery = async () => {
    at.duringDelivery = null;
    await store.call("deleteAlert", { accountId: id, alertId });
  };
  assert.equal((await at.run()).mailed, 1);
  const { alert_targets, alerts, alert_finds } = await rowsOf(db, id);
  assert.deepEqual([alert_targets, alerts, alert_finds], [0, 0, 0]);
  await startAlert(id);
  at.up = [riser(2)];
  const { mailed, held, found } = await at.run();
  assert.deepEqual([mailed, held, found, at.mails.length], [0, 1, 1, 1]);
});

test("L5: a new find cannot trigger a second e-mail while the first one is leaving", { skip }, async () => {
  await forget();
  await startAlert(await person("overlap"));
  const at = outside({ up: [riser(1)] });
  let other;
  at.duringDelivery = async () => {
    at.duringDelivery = null;
    at.up = [riser(1), riser(2)];
    other = await at.run();
  };
  assert.equal((await at.run()).mailed, 1);
  assert.deepEqual([other.mailed, other.held, other.found, at.mails.length], [0, 1, 1, 1]);
});

test("L5: the global limit survives both alert deletion and account erasure", { skip }, async () => {
  await forget();
  const ids = [];
  for (let i = 0; i < MAILS_A_DAY_IN_ALL; i++) {
    const id = await person(`cap-${i}`);
    ids.push([id, await startAlert(id)]);
  }
  const at = outside({ up: [riser(1)] });
  assert.equal((await at.run()).mailed, MAILS_A_DAY_IN_ALL);
  for (const [i, [accountId, alertId]] of ids.entries()) {
    if (i % 2 === 0) await store.call("deleteAlert", { accountId, alertId });
    else await store.call("erase", { accountId });
  }
  await startAlert(await person("waiting"));
  const { mailed, held } = await at.run();
  assert.deepEqual([mailed, held], [0, 1]);
  assert.equal((await db.query("SELECT count(*)::int AS n FROM account.alert_deliveries WHERE account_id IS NULL")).rows[0].n, MAILS_A_DAY_IN_ALL / 2);
  await later(25);
  assert.equal((await at.run()).mailed, 1);
  assert.deepEqual((await db.query("SELECT account_id FROM account.alert_deliveries")).rows, [{ account_id: "waiting" }]);
});

test("L13: more than a thousand matches are acknowledged in bounded batches without blocking the next account", { skip }, async () => {
  await forget();
  const id = await person("many"), alertId = await startAlert(id);
  for (let page = 0; page < 11; page++) {
    const finds = Array.from({ length: page === 10 ? 1 : 100 }, (_, i) => {
      const n = page * 100 + i;
      const player = `p_${String(n).padStart(6, "0")}`;
      return { mark: `${player}:2027/2028`, detail: { id: player, name: `Player ${n}`, last: 58 } };
    });
    await store.call("recordFinds", { accountId: id, alertId, finds });
  }
  const next = await person("next");
  await store.call("recordFinds", { accountId: next, alertId: await startAlert(next), finds: [find(1)] });
  const at = outside();
  assert.equal((await at.run()).mailed, 2);
  assert.deepEqual(at.mails.map(({ to }) => to), ["many@example.com", "next@example.com"]);
  const pending = async () => (await db.query("SELECT count(*)::int AS n FROM account.alert_finds WHERE mailed_at IS NULL")).rows[0].n;
  assert.equal(await pending(), 1);
  assert.equal((await at.run()).mailed, 0);
  await later(2);
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails[2].subject, "Alerte Agon : Player 1000");
  assert.equal(await pending(), 0);
});

test("L5: deleting and recreating an alert each hour cannot reset the next 24 hours", { skip }, async () => {
  await forget();
  const id = await person("reopen"), at = outside({ up: [riser(1)] });
  for (let n = 0; n < MAILS_A_DAY; n++) {
    const alertId = await startAlert(id);
    assert.equal((await at.run()).mailed, 1);
    await store.call("deleteAlert", { accountId: id, alertId });
    await later(2);
  }
  await startAlert(id);
  const { mailed, held } = await at.run();
  assert.deepEqual([mailed, held], [0, 1]);
  await later(25);
  assert.equal((await at.run()).mailed, 1);
});

test("L13: if both attempts to acknowledge fail, a new player never changes the batch already sent", { skip }, async () => {
  await forget();
  await startAlert(await person("lost-ack"));
  let failures = 2;
  const client = {
    call(command, fields) {
      if (command === "markMailed" && failures-- > 0) throw new StoreUnavailable();
      return store.call(command, fields);
    },
  };
  const at = outside({ up: [riser(1)], client });
  await assert.rejects(at.run(), StoreUnavailable);
  at.up = [riser(1), riser(2)];
  await later(2 / 60);
  await at.run();
  assert.deepEqual(at.mails[1], at.mails[0]);
  assert.equal((await at.run()).mailed, 0);
  await later(2);
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails[2].subject, "Alerte Agon : Joueur 2");
  assert.notEqual(at.mails[2].key, at.mails[1].key);
});

test("L3: a deleted alert in a waiting account never leaves in another account's turn", { skip }, async () => {
  await forget();
  const first = await person("first"), last = await person("last");
  const one = await startAlert(first), two = await startAlert(last);
  await store.call("recordFinds", { accountId: first, alertId: one, finds: [find(1)] });
  await store.call("recordFinds", { accountId: last, alertId: two, finds: [find(2)] });
  const at = outside();
  at.duringDelivery = async () => store.call("deleteAlert", { accountId: last, alertId: two });
  await at.run();
  assert.deepEqual(at.mails.map(({ to }) => to), ["first@example.com"]);
});

test("L13: if one alert is deleted after a lost acknowledgement the surviving finds keep their delivery key", { skip }, async () => {
  await forget();
  const id = await person("lost-one"), first = await startAlert(id);
  const { alert: second } = await make(id, { rule: { ...RISE, ageMax: 20 }, sealed: SEAL.seal(id, "lost-one@example.com") });
  await store.call("recordFinds", { accountId: id, alertId: first, finds: [find(1)] });
  await store.call("recordFinds", { accountId: id, alertId: second.id, finds: [find(2)] });
  let blocked = true;
  const at = outside({ client: {
    call(command, fields) {
      if (command === "markMailed" && blocked) throw new StoreUnavailable();
      return store.call(command, fields);
    },
  } });
  await assert.rejects(at.run(), StoreUnavailable);
  blocked = false;
  await store.call("deleteAlert", { accountId: id, alertId: first });
  await later(2 / 60);
  at.answer = { ok: false, status: 409, name: "invalid_idempotent_request" };
  const { mailed, unsent } = await at.run();
  assert.equal(at.mails[1].subject, "Alerte Agon : Joueur 2");
  assert.equal(at.mails[1].key, at.mails[0].key);
  assert.deepEqual([mailed, unsent], [1, 0]);
  await later(2);
  assert.equal(await owedTo(id), null);
});

test("L13: a concurrent request or sender timeout stays unacknowledged, with the original key and finds", { skip }, async () => {
  for (const answer of [{ ok: false, status: 409, name: "concurrent_idempotent_requests" }, { ok: false, status: 0 }]) {
    await forget();
    const id = await person("unconfirmed");
    await startAlert(id);
    const at = outside({ up: [riser(1)] });
    at.answer = answer;
    const { mailed, unsent } = await at.run();
    assert.deepEqual([mailed, unsent], [0, 1]);
    const { alerts } = await store.call("export", { accountId: id });
    assert.equal(alerts.list[0].finds[0].mailedAt, null);
    await later(2 / 60);
    at.up = [riser(1), riser(2)];
    at.answer = { ok: true, status: 200 };
    assert.equal((await at.run()).mailed, 1);
    assert.deepEqual(at.mails[1], at.mails[0]);
    await later(2);
    assert.equal((await at.run()).mailed, 1);
    assert.equal(at.mails[2].subject, "Alerte Agon : Joueur 2");
  }
});

test("L3, L6: a deletion, new address or ended plan during picture preparation stops the old e-mail", { skip }, async () => {
  const cases = {
    deleted: (accountId, alertId) => store.call("deleteAlert", { accountId, alertId }),
    moved: (accountId) => store.call("moveAlerts", { accountId, sealed: SEAL.seal(accountId, "moved@example.com") }),
    expired: (accountId) => db.query("DELETE FROM account.grants WHERE account_id = $1", [accountId]),
  };
  for (const [name, change] of Object.entries(cases)) {
    await forget();
    const id = await person("during-picture"), alertId = await startAlert(id);
    const at = outside({ up: [{ ...riser(1), image_url: `https://cdn.example/${"a".repeat(64)}.webp` }] });
    at.draw = async () => {
      await change(id, alertId);
      return new Response("png", { headers: { "content-type": "image/png" } });
    };
    const { mailed } = await at.run();
    assert.deepEqual([at.drawn.length, mailed, at.mails.length], [1, 0, 0], name);
    assert.equal((await rowsOf(db, id)).alert_deliveries, 0);
    if (name === "moved") {
      at.draw = async () => new Response(null, { status: 404 });
      assert.equal((await at.run()).mailed, 1);
      assert.equal(at.mails[0].to, "moved@example.com");
    }
  }
});

test("L13: a refusal after a lost response cannot release the first delivery or add later finds", { skip }, async () => {
  await forget();
  const id = await person("lost-rejected"), first = await startAlert(id);
  const { alert: second } = await make(id, { rule: { ...RISE, ageMax: 20 }, sealed: SEAL.seal(id, "lost-rejected@example.com") });
  await store.call("recordFinds", { accountId: id, alertId: first, finds: [find(1)] });
  await store.call("recordFinds", { accountId: id, alertId: second.id, finds: [find(2)] });
  const at = outside();
  at.answer = { ok: false, status: 0 };
  assert.equal((await at.run()).unsent, 1);
  await store.call("deleteAlert", { accountId: id, alertId: first });
  await store.call("recordFinds", { accountId: id, alertId: second.id, finds: [find(3)] });
  await later(2 / 60);
  at.answer = { ok: false, status: 429 };
  assert.equal((await at.run()).unsent, 1);
  await later(2 / 60);
  at.answer = { ok: false, status: 409, name: "invalid_idempotent_request" };
  assert.equal((await at.run()).mailed, 1);
  assert.deepEqual(at.mails.map(({ key }) => key), Array(3).fill(at.mails[0].key));
  assert.equal(at.mails[2].subject, "Alerte Agon : Joueur 2");
  await later(2);
  at.answer = { ok: true, status: 200 };
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails[3].subject, "Alerte Agon : Joueur 3");
});

test("L5: the hour starts when a delayed retry succeeds", { skip }, async () => {
  await forget();
  const id = await person("late-success");
  await startAlert(id);
  const at = outside({ up: [riser(1)] });
  at.answer = { ok: false, status: 503 };
  assert.equal((await at.run()).unsent, 1);
  await later(2);
  at.answer = { ok: true, status: 200 };
  assert.equal((await at.run()).mailed, 1);
  await later(3 / 60);
  at.up = [riser(1), riser(2)];
  const { mailed, held } = await at.run();
  assert.deepEqual([mailed, held, at.mails.length], [0, 1, 2]);
  const { alerts } = await store.call("export", { accountId: id });
  const first = alerts.list[0].finds.find(({ mark }) => mark === find(1).mark);
  assert.ok(Date.now() - Date.parse(first.mailedAt) < 60_000);
  await later(1);
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails[2].subject, "Alerte Agon : Joueur 2");
});

test("L5: a late success counts toward the next rolling day", { skip }, async () => {
  await forget();
  await startAlert(await person("late-daily"));
  const at = outside({ up: [riser(1)] });
  at.answer = { ok: false, status: 503 };
  assert.equal((await at.run()).unsent, 1);
  await later(22);
  at.answer = { ok: true, status: 200 };
  assert.equal((await at.run()).mailed, 1);
  for (const n of [2, 3, 4]) {
    await later(n === 2 ? 2.1 : 1.1);
    at.up.push(riser(n));
    const { mailed, held } = await at.run();
    assert.deepEqual([mailed, held], n === 4 ? [0, 1] : [1, 0]);
  }
  await later(20);
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails.at(-1).subject, "Alerte Agon : Joueur 4");
});

test("L13: an expired unknown delivery is reported once, never resent with newer finds", { skip }, async () => {
  await forget();
  const id = await person("unresolved"), first = await startAlert(id);
  const { alert: second } = await make(id, { rule: { ...RISE, ageMax: 20 }, sealed: SEAL.seal(id, "unresolved@example.com") });
  await store.call("recordFinds", { accountId: id, alertId: first, finds: [find(1)] });
  await store.call("recordFinds", { accountId: id, alertId: second.id, finds: [find(2), find(3)] });
  const at = outside();
  at.answer = { ok: false, status: 0 };
  assert.equal((await at.run()).unsent, 1);
  await store.call("deleteAlert", { accountId: id, alertId: first });
  await store.call("recordFinds", { accountId: id, alertId: second.id, finds: [find(4)] });
  await db.query("DELETE FROM account.grants WHERE account_id = $1", [id]);
  await later(24.1);
  at.answer = { ok: true, status: 200 };
  await at.run();
  await person(id);
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails[1].subject, "Alerte Agon : Joueur 4");
  assert.deepEqual(at.logs.map(JSON.parse).filter(({ reason }) => reason === "DeliveryUnconfirmed"),
    [{ alerts: "broken", reason: "DeliveryUnconfirmed", count: 1 }]);
  const { alerts } = await store.call("export", { accountId: id });
  assert.deepEqual(alerts.list[0].finds.map((f) => [f.name, f.mailedAt === null, f.deliveryUnconfirmed]),
    [["Joueur 2", true, true], ["Joueur 3", true, true], ["Joueur 4", false, undefined]]);
  assert.deepEqual(await store.call("markMailed", { accountId: id, finds: [{ alertId: second.id, mark: find(2).mark }] }), { marked: 0 });
  await later(25);
  assert.equal((await at.run()).mailed, 0);
  assert.equal((await rowsOf(db, id)).alert_deliveries, 0);
});

test("L5: a late unknown retry still uses an hour and a place in the rolling allowance", { skip }, async () => {
  await forget();
  const id = await person("still-unknown");
  await startAlert(id);
  const at = outside({ up: [riser(1)] });
  at.answer = { ok: false, status: 0 };
  assert.equal((await at.run()).unsent, 1);
  await later(23.9);
  at.answer = { ok: false, status: 503 };
  assert.equal((await at.run()).unsent, 1);
  at.up.push(riser(2));
  await later(0.2);
  at.answer = { ok: true, status: 200 };
  const { mailed, held } = await at.run();
  assert.deepEqual([mailed, held, at.mails.length], [0, 1, 2]);
  for (const n of [2, 3, 4]) {
    await later(1.1);
    at.up = [riser(n)];
    assert.equal((await at.run()).mailed, n === 4 ? 0 : 1);
  }
  assert.equal(at.mails[2].subject, "Alerte Agon : Joueur 2");
  await later(21);
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails.at(-1).subject, "Alerte Agon : Joueur 4");
});

test("L13: a retry cannot begin if the sender may forget the key in this invocation", { skip }, async () => {
  await forget();
  await startAlert(await person("too-close"));
  const at = outside({ up: [riser(1)] });
  at.answer = { ok: false, status: 0 };
  assert.equal((await at.run()).unsent, 1);
  await later(24 - 0.5 / 60);
  at.answer = { ok: true, status: 200 };
  assert.equal((await at.run()).mailed, 0);
  assert.equal(at.mails.length, 1);
  await later(0.1);
  at.up.push(riser(2));
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails[1].subject, "Alerte Agon : Joueur 2");
});

test("L14: a definite first refusal is still owed even after a day", { skip }, async () => {
  await forget();
  await startAlert(await person("definite-refusal"));
  const at = outside({ up: [riser(1)] });
  at.answer = { ok: false, status: 422 };
  assert.equal((await at.run()).unsent, 1);
  await later(25);
  at.up.push(riser(2));
  at.answer = { ok: true, status: 200 };
  assert.equal((await at.run()).mailed, 1);
  assert.equal(at.mails[1].subject, "Alerte Agon : Joueur 1, Joueur 2");
  assert.doesNotMatch(at.logs.join(" "), /DeliveryUnconfirmed/);
});

test("L5: a send acknowledged by the previous store after migration counts once, even after deletion", { skip }, async () => {
  await forget();
  const id = await person("during-rollout"), alertId = await startAlert(id);
  const old = [find(1), find(2)];
  await store.call("recordFinds", { accountId: id, alertId, finds: old });
  // The exact write of the prior store, which can run between account SQL and the account stack update.
  const sent = await pool.query(
    `UPDATE account.alert_finds f SET mailed_at = now() FROM jsonb_to_recordset($2::jsonb) AS s("alertId" uuid, mark text)
     WHERE f.account_id = $1 AND f.alert_id = s."alertId" AND f.mark = s.mark AND f.mailed_at IS NULL`,
    [id, JSON.stringify(old.map(({ mark }) => ({ alertId, mark })))],
  );
  assert.equal(sent.rowCount, 2);
  await store.call("deleteAlert", { accountId: id, alertId });
  await startAlert(id);
  const at = outside({ up: [riser(3)] });
  assert.equal((await at.run()).mailed, 0);
  assert.equal((await rowsOf(db, id)).alert_deliveries, 1);
  await later(1.1);
  assert.equal((await at.run()).mailed, 1);
  assert.equal((await rowsOf(db, id)).alert_deliveries, 2);
  await later(1.1);
  const { alerts: [next] } = await store.call("listAlerts", { accountId: id });
  await store.call("recordFinds", { accountId: id, alertId: next.id, finds: [find(4), find(5)] });
  const { finds } = await owedTo(id);
  await store.call("markMailed", { accountId: id, finds: finds.map(({ alertId, mark }) => ({ alertId, mark })) });
  assert.equal((await rowsOf(db, id)).alert_deliveries, 3);
  await later(1.1);
  at.up = [riser(6)];
  assert.equal((await at.run()).mailed, 0);
  await later(21);
  assert.equal((await at.run()).mailed, 1);
});
