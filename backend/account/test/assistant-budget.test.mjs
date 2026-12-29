// The real store, one pool per process, no connection outside the disposable account database.
import { test } from "node:test";
import assert from "node:assert/strict";
import { fork } from "node:child_process";
import { once } from "node:events";
import { fileURLToPath } from "node:url";
import { ASSISTANT_PLANS, TRIALS_PER_DAY } from "../../../dashboard/shared/assistant-plans.js";
import { createPool, createStore } from "../src/store.mjs";
import { createStoreClient, localInvoker } from "../src/store-client.mjs";
import { DSN, skipDb as skip, freshBase } from "./support.mjs";

const spent = { input: 12, cached: 3, output: 5 };
const empty = { input: 0, cached: 0, output: 0 };
const exhausted = (error) => error.code === "QUOTA_REACHED" && error.details.scope === "trials";

async function start(t) {
  const db = await freshBase();
  const pool = createPool(DSN, { role: "vega_account", max: 6 });
  t.after(async () => { await pool.end(); await db.end(); });
  const store = createStoreClient(localInvoker(createStore({ pool }).handle));
  const take = (accountId) => store.call("askQuestion", { accountId });
  const settle = (accountId, attempt, usage, isRefunded = true) =>
    store.call("closeQuestion", { accountId, attemptId: attempt.attemptId, usage, isRefunded });
  async function upgrade(accountId) {
    await store.call("session", { accountId });
    await db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ($1, 2, 'test')", [accountId]);
  }
  async function nearLimit() {
    // Reservations are made by the store. Setting an aggregate by hand would not test the actual limit.
    const batch = ASSISTANT_PLANS[1].trial;
    for (let i = 0; i < TRIALS_PER_DAY - 1; i++) await take("trial-" + Math.floor(i / batch));
  }
  return { db, store, take, settle, upgrade, nearLimit };
}

test("a completion is private to one account and only its original result survives retries", { skip }, async (t) => {
  const { db, store, take, settle } = await start(t);
  const a = await take("first"), b = await take("first");
  const other = await take("other");
  assert.ok(a.attemptId && a.attemptId !== b.attemptId);
  assert.deepEqual(await settle("other", a, spent), { closed: false, refunded: false });
  for (const [attempt, refund] of [[a, true], [b, false]]) {
    const replies = await Promise.all(Array.from({ length: 6 }, () => settle("first", attempt, spent, refund)));
    replies.push(await settle("first", attempt, empty, !refund));
    for (const reply of replies) assert.deepEqual(reply, { closed: true, refunded: refund });
  }
  const doc = await store.call("export", { accountId: "first" });
  assert.deepEqual(doc.assistant.days, [{ day: a.day, questions: 1, trials: 1, refunds: 1, tokens: { input: 24, cached: 6, output: 10 } }]);
  assert.deepEqual((await store.call("getAssistant", { accountId: "other" })).left, other.left);
  await store.call("erase", { accountId: "first" });
  assert.equal((await db.query("SELECT 1 FROM account.assistant_attempts WHERE account_id = 'first'")).rowCount, 0);
});

for (const mode of ["free", "upgraded", "paid refund", "billed trial refund", "unbilled trial refund", "deleted"]) {
  test("daily cap with one free slot and an account " + mode, { skip }, async (t) => {
    const { nearLimit, take, upgrade, settle, store } = await start(t);
    await nearLimit();
    if (mode === "paid refund") await upgrade("holder");
    const trial = await take("holder");
    if (mode === "upgraded") {
      await upgrade("holder");
      assert.equal((await take("holder")).isTrial, false);
    }
    if (mode === "deleted") await store.call("erase", { accountId: "holder" });
    if (mode.endsWith("refund")) {
      const usage = mode === "unbilled trial refund" ? empty : spent;
      assert.equal((await settle("holder", trial, usage)).refunded, true);
    }
    if (mode === "unbilled trial refund" || mode === "paid refund") assert.ok((await take("next")).isTrial);
    await assert.rejects(take("extra"), exhausted);
  });
}

test("four accounts race for a single free slot across connections and processes", { skip }, async (t) => {
  const { db, nearLimit, take, settle } = await start(t);
  await nearLimit();
  const claim = async (id) => {
    try { return await take(id); }
    catch (error) { if (!exhausted(error)) throw error; return null; }
  };
  const ids = ["north", "south", "east", "west"];
  // Force the old check-then-write race: all stores may read, none may insert usage yet.
  // With the daily reservation, all but one stop at the day's row before they reach usage.
  await db.query("BEGIN");
  await db.query("LOCK TABLE account.assistant_usage IN SHARE MODE");
  const racing = Promise.all(ids.map(claim));
  try {
    const until = Date.now() + 2000;
    for (;;) {
      await db.query("SELECT pg_stat_clear_snapshot()");
      const { rows } = await db.query(`SELECT count(*)::int AS n FROM pg_stat_activity
        WHERE datname = current_database() AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()`);
      if (rows[0].n >= ids.length) break;
      assert.ok(Date.now() < until, "all stores must arrive before releasing the barrier");
    }
  } finally { await db.query("COMMIT"); }
  const simultaneous = await racing;
  assert.equal(simultaneous.filter(Boolean).length, 1);
  const winner = simultaneous.findIndex(Boolean);
  await settle(ids[winner], simultaneous[winner], empty);
  const children = ids.map(() => fork(fileURLToPath(new URL("./trial-process.mjs", import.meta.url)), [], {
    execArgv: [], env: { VEGA_V2_ACCOUNT_TEST_DSN: DSN },
  }));
  t.after(() => children.forEach((c) => c.kill()));
  await Promise.all(children.map((child) => once(child, "message")));
  for (let round = 0; round < 8; round++) {
    const results = round < 4 ? await Promise.all(ids.map(claim)) : await Promise.all(children.map(async (child, i) => {
      const reply = once(child, "message");
      child.send(ids[i]);
      const [data] = await reply;
      if (data.ok) return data.value;
      assert.equal(data.code, "QUOTA_REACHED");
      assert.equal(data.scope, "trials");
      return null;
    }));
    assert.equal(results.filter(Boolean).length, 1);
    const i = results.findIndex(Boolean);
    const release = () => settle(ids[i], results[i], empty);
    for (const reply of await Promise.all([release(), release()])) assert.equal(reply.refunded, true);
  }
});

test("refunding yesterday's reservation releases only yesterday's slot", { skip }, async (t) => {
  const { db, nearLimit, take, settle } = await start(t);
  const trial = await take("yesterday");
  await db.query("UPDATE account.assistant_usage SET day = day - 1");
  await db.query("UPDATE account.assistant_trial_days SET day = day - 1");
  await nearLimit();
  assert.equal((await take("today")).day, trial.day);
  assert.ok((await settle("yesterday", trial, empty)).refunded);
  await assert.rejects(take("extra"), exhausted);
  assert.deepEqual((await db.query("SELECT reserved FROM account.assistant_trial_days ORDER BY day")).rows, [{ reserved: 0 }, { reserved: TRIALS_PER_DAY }]);
});
