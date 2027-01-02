// The store's commands (src/store.mjs) and the seam the front reaches them through
// (src/store-client.mjs), on the disposable local base. Failure modes: FAILURE_MODES.md,
// section 7 (D1 to D14), C6, S16, S17 and section 9.
//
//   VEGA_V2_ACCOUNT_TEST_DSN=postgresql://<owner>@127.0.0.1:5432/vega_v2_account_test npm test
//
// The store runs as the group role vega_account (the production login's group), not as the owner.
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { ContractError } from "../src/contract.mjs";
import { createStore, createPool } from "../src/store.mjs";
import { createStoreClient, localInvoker, lambdaInvoker, StoreRefusal, StoreUnavailable, MAX_PAYLOAD } from "../src/store-client.mjs";
import { DSN, skipDb as skip, freshBase, rowsOf, contract } from "./support.mjs";

let db, pool, store;
before(async () => {
  if (skip) return;
  db = await freshBase();
  pool = createPool(DSN, { role: "vega_account" });
  store = createStore({ pool });
});
after(async () => {
  await pool?.end();
  await db?.end();
});
const one = async (sql, values) => Object.values((await db.query(sql, values)).rows[0])[0];
const NONE = { accounts: 0, preferences: 0, stripe_customers: 0, subscriptions: 0, grants: 0, withdrawals: 0, assistant_attempts: 0, assistant_usage: 0, assistant_conversations: 0, assistant_turns: 0, alert_targets: 0, alerts: 0, alert_finds: 0, alert_deliveries: 0, mcp_apps: 0, mcp_keys: 0, mcp_records: 0, mcp_usage: 0, weekly_matches: 0, erasures: 0 };
const ok = async (command) => {
  const out = await store.handle(command);
  assert.equal(out.ok, true, JSON.stringify(out).slice(0, 300));
  return out.value;
};
const refusal = async (command, code) => {
  const out = await store.handle(command);
  assert.equal(out.ok, false, JSON.stringify(out).slice(0, 300));
  assert.equal(out.code, code, JSON.stringify(out).slice(0, 300));
  return out;
};

test("D1: an unknown command, a bad account id, extra fields or a bad ifMatch are refused before any statement", { skip }, async () => {
  for (const command of [
    null, "session", {}, { command: "drop", accountId: "d1" }, { command: "session" }, { command: "session", accountId: "a b" },
    { command: "session", accountId: "d1", level: 3 },
    { command: "putPreferences", accountId: "d1" }, { command: "getPreferences", accountId: "d1", preferences: {} }, { command: "__proto__", accountId: "d1" },
    { command: "mergePreferences", accountId: "d1", preferences: contract() },
    ...[0, -1, 1.5, "1", null].map((ifMatch) => ({ command: "putPreferences", accountId: "d1", preferences: contract(), ifMatch })),
  ])
    await refusal(command, "INVALID_COMMAND");
  assert.deepEqual(await rowsOf(db, "d1"), NONE);
});

test("D2: a document that fails its checks is refused by the store too, nothing written", { skip }, async () => {
  await refusal({ command: "putPreferences", accountId: "d2", preferences: { ...contract(), v: 2 } }, "CONTRACT_VERSION");
  await refusal({ command: "putPreferences", accountId: "d2", preferences: [] }, "CONTRACT_INVALID");
  await refusal({ command: "putPreferences", accountId: "d2", preferences: { v: 1, pad: "x".repeat(2 * 1024 * 1024) } }, "CONTRACT_LIMIT");
  await refusal({ command: "putPreferences", accountId: "d2", preferences: { v: 1, name: "a\u0000b" } }, "CONTRACT_INVALID");
  assert.deepEqual(await rowsOf(db, "d2"), NONE);
});

test("D3, D4, D15: a session creates the account once, at level 1, not onboarded, and moves last_seen_on at most once a day", { skip }, async () => {
  assert.deepEqual(await ok({ command: "session", accountId: "d3" }), { created: true, level: 1, isOnboarded: false, weekly: null });
  assert.equal(await one("SELECT last_seen_on = current_date FROM account.accounts WHERE account_id = 'd3'"), true);
  assert.deepEqual(await ok({ command: "session", accountId: "d3" }), { created: false, level: 1, isOnboarded: false, weekly: null });
  await db.query("UPDATE account.accounts SET last_seen_on = current_date - 3 WHERE account_id = 'd3'");
  const xmin = await one("SELECT xmin::text FROM account.accounts WHERE account_id = 'd3'");
  await ok({ command: "session", accountId: "d3" });
  assert.equal(await one("SELECT last_seen_on = current_date FROM account.accounts WHERE account_id = 'd3'"), true);
  const moved = await one("SELECT xmin::text FROM account.accounts WHERE account_id = 'd3'");
  assert.notEqual(moved, xmin);
  await ok({ command: "session", accountId: "d3" });
  assert.equal(await one("SELECT xmin::text FROM account.accounts WHERE account_id = 'd3'"), moved); // no write the same day
  await db.query("SELECT account.record_subscription('sub_d3', 'd3', 2::smallint, 'active', now() + interval '10 days', false, now())");
  assert.deepEqual(await ok({ command: "session", accountId: "d3" }), { created: false, level: 2, isOnboarded: false, weekly: null });
  // Backfilled existing account (founder from 003) reports isOnboarded: true.
  const founder = await ok({ command: "session", accountId: "38d9b62e-78fb-4343-aad5-0cbe338c5dc7" });
  assert.deepEqual(founder, { created: false, level: 4, isOnboarded: true, weekly: null });
});

test("D16: completeOnboarding marks is_onboarded once, works before session, is idempotent, refuses erased or extra fields", { skip }, async () => {
  await refusal({ command: "completeOnboarding", accountId: "d16", extra: true }, "INVALID_COMMAND");
  await refusal({ command: "completeOnboarding", accountId: "bad id" }, "INVALID_COMMAND");
  // Existing account created via session starts false, then completes.
  assert.deepEqual(await ok({ command: "session", accountId: "d16" }), { created: true, level: 1, isOnboarded: false, weekly: null });
  const first = await ok({ command: "completeOnboarding", accountId: "d16" });
  assert.equal(first.isOnboarded, true);
  assert.ok(!Number.isNaN(Date.parse(first.onboardedAt)));
  const xmin = await one("SELECT xmin::text FROM account.accounts WHERE account_id = 'd16'");
  // Repeating completeOnboarding writes nothing and preserves onboardedAt.
  const second = await ok({ command: "completeOnboarding", accountId: "d16" });
  assert.deepEqual(second, first);
  assert.equal(await one("SELECT xmin::text FROM account.accounts WHERE account_id = 'd16'"), xmin);
  assert.deepEqual(await ok({ command: "session", accountId: "d16" }), { created: false, level: 1, isOnboarded: true, weekly: null });
  // Called before any session: creates the row already onboarded.
  const direct = await ok({ command: "completeOnboarding", accountId: "d16-direct" });
  assert.equal(direct.isOnboarded, true);
  assert.ok(!Number.isNaN(Date.parse(direct.onboardedAt)));
  assert.deepEqual(await ok({ command: "session", accountId: "d16-direct" }), { created: false, level: 1, isOnboarded: true, weekly: null });
});

test("D5: reading preferences never saved, or of an unknown account, is null and creates nothing", { skip }, async () => {
  assert.deepEqual(await ok({ command: "getPreferences", accountId: "d5-unknown" }), { contract: null, revision: null });
  assert.deepEqual(await rowsOf(db, "d5-unknown"), NONE);
  await ok({ command: "session", accountId: "d5" });
  assert.deepEqual(await ok({ command: "getPreferences", accountId: "d5" }), { contract: null, revision: null });
});

test("C6, D7, D8: the document comes back deep-equal; the revision starts at 1 and grows by one", { skip }, async () => {
  const value = contract();
  assert.deepEqual(await ok({ command: "putPreferences", accountId: "d7", preferences: value }), { revision: 1 });
  assert.equal((await rowsOf(db, "d7")).accounts, 1);
  const read = await ok({ command: "getPreferences", accountId: "d7" });
  assert.deepEqual(read, { contract: value, revision: 1 });
  // Through the seam (JSON text both ways), as in production.
  const client = createStoreClient(localInvoker(store.handle));
  assert.deepEqual(await client.call("getPreferences", { accountId: "d7" }), { contract: value, revision: 1 });
  const before = await one("SELECT updated_at FROM account.preferences WHERE account_id = 'd7'");
  assert.deepEqual(await ok({ command: "putPreferences", accountId: "d7", preferences: value }), { revision: 2 });
  assert.deepEqual(await ok({ command: "putPreferences", accountId: "d7", preferences: { v: 1 } }), { revision: 3 });
  assert.deepEqual(await ok({ command: "getPreferences", accountId: "d7" }), { contract: { v: 1 }, revision: 3 });
  assert.ok((await one("SELECT updated_at FROM account.preferences WHERE account_id = 'd7'")) >= before);
});

test("D6: a write that fails in the base changes nothing, the account row included", { skip }, async () => {
  const broken = createStore({ pool, hooks: { beforeDocument: () => { throw new Error("connection lost"); } } });
  await assert.rejects(broken.handle({ command: "putPreferences", accountId: "d6", preferences: contract() }));
  assert.deepEqual(await rowsOf(db, "d6"), NONE);
});

test("D6: a document refused inside the transaction rolls back before the refusal reaches the caller", { skip }, async () => {
  for (const [error, code, message] of [
    [new ContractError("CONTRACT_LIMIT", "too large"), "CONTRACT_LIMIT", "too large"],
    [Object.assign(new Error("jsonb"), { code: "22P05" }), "CONTRACT_INVALID", "the preferences hold text the base cannot store"],
  ]) {
    const failing = createStore({ pool, hooks: { beforeDocument() { throw error; } } });
    const result = await failing.handle({ command: "putPreferences", accountId: "d6-refused", preferences: contract() });
    assert.deepEqual(result, { ok: false, code, message });
    assert.deepEqual(await rowsOf(db, "d6-refused"), NONE);
  }
});

test("D9: two writes at once for one account: each its revision, one document whole", { skip }, async () => {
  const a = contract({ theme: "light", lists: [{ id: "a", name: "A", entries: [] }] });
  const b = contract({ theme: "dark", lists: [{ id: "b", name: "B", entries: [] }] });
  const second = createStore({ pool: createPool(DSN, { role: "vega_account" }) });
  let results;
  try {
    results = await Promise.all([store.handle({ command: "putPreferences", accountId: "d9", preferences: a }), second.handle({ command: "putPreferences", accountId: "d9", preferences: b })]);
  } finally {
    await second.end();
  }
  assert.deepEqual(results.map((r) => r.value.revision).sort(), [1, 2]);
  const read = await ok({ command: "getPreferences", accountId: "d9" });
  const last = results.find((r) => r.value.revision === 2) === results[0] ? a : b;
  assert.deepEqual(read, { contract: last, revision: 2 });
});

test("D14: ifMatch writes only over the revision it names; otherwise STALE with the current one", { skip }, async () => {
  const stale = await refusal({ command: "putPreferences", accountId: "d14", preferences: contract(), ifMatch: 1 }, "STALE");
  assert.equal(stale.revision, null); // never saved
  assert.deepEqual(await rowsOf(db, "d14"), NONE);
  await ok({ command: "putPreferences", accountId: "d14", preferences: contract({ theme: "dark" }) });
  assert.deepEqual(await ok({ command: "putPreferences", accountId: "d14", preferences: contract({ theme: "light" }), ifMatch: 1 }), { revision: 2 });
  const again = await refusal({ command: "putPreferences", accountId: "d14", preferences: contract({ theme: null }), ifMatch: 1 }, "STALE");
  assert.equal(again.revision, 2);
  assert.deepEqual(await ok({ command: "getPreferences", accountId: "d14" }), { contract: contract({ theme: "light" }), revision: 2 });
  // The refusal crosses the seam with its revision.
  const client = createStoreClient(localInvoker(store.handle));
  await assert.rejects(client.call("putPreferences", { accountId: "d14", preferences: contract(), ifMatch: 7 }), (e) => e instanceof StoreRefusal && e.code === "STALE" && e.details.revision === 2);
});

test("S16, D10: an erased account is refused by every command but the erasure, which can be repeated", { skip }, async () => {
  await ok({ command: "putPreferences", accountId: "d10", preferences: contract() });
  assert.deepEqual(await ok({ command: "erase", accountId: "d10" }), { erased: true });
  assert.deepEqual(await rowsOf(db, "d10"), { ...NONE, erasures: 1 });
  for (const command of ["session", "completeOnboarding", "getPreferences", "export"]) await refusal({ command, accountId: "d10" }, "ACCOUNT_ERASED");
  await refusal({ command: "putPreferences", accountId: "d10", preferences: contract() }, "ACCOUNT_ERASED");
  assert.deepEqual(await ok({ command: "erase", accountId: "d10" }), { erased: false });
  assert.deepEqual(await rowsOf(db, "d10"), { ...NONE, erasures: 1 });
  assert.deepEqual((await db.query("SELECT column_name FROM information_schema.columns WHERE table_schema = 'account' AND table_name = 'erasures' ORDER BY ordinal_position")).rows.map((r) => r.column_name), ["account_id", "erased_at"]);
});

test("X7: a live subscription blocks the erasure, an ended one does not", { skip }, async () => {
  await ok({ command: "session", accountId: "x7" });
  await db.query("SELECT account.record_subscription('sub_x7', 'x7', 3::smallint, 'past_due', now() + interval '3 days', false, now())");
  await refusal({ command: "erase", accountId: "x7" }, "SUBSCRIPTION_ACTIVE");
  assert.equal((await rowsOf(db, "x7")).accounts, 1);
  await db.query("SELECT account.record_subscription('sub_x7', 'x7', 3::smallint, 'canceled', now() - interval '1 day', false, now())");
  assert.deepEqual(await ok({ command: "erase", accountId: "x7" }), { erased: true });
});

test("export: every row the base holds for the account, nothing of another (X1, X2)", { skip }, async () => {
  await ok({ command: "putPreferences", accountId: "xe", preferences: contract() });
  await ok({ command: "putPreferences", accountId: "xe-other", preferences: contract({ theme: "dark", country: "BRA" }) });
  await db.query("INSERT INTO account.stripe_customers (account_id, customer_id) VALUES ('xe', 'cus_xe')");
  await db.query("SELECT account.record_subscription('sub_xe', 'xe', 2::smallint, 'canceled', '2026-10-01', false, '2026-09-01')");
  const out = await ok({ command: "export", accountId: "xe" });
  assert.deepEqual(Object.keys(out), ["account", "preferences", "assistant", "mcp", "conversations", "alerts", "stripe"]);
  assert.equal(out.account.accountId, "xe");
  assert.equal(out.account.level, 1);
  assert.equal(out.account.isOnboarded, false);
  assert.equal(out.account.onboardedAt, null);
  assert.match(out.account.lastSeenOn, /^\d{4}-\d{2}-\d{2}$/);
  assert.ok(!Number.isNaN(Date.parse(out.account.createdAt)));
  await ok({ command: "completeOnboarding", accountId: "xe" });
  const onboardedExport = await ok({ command: "export", accountId: "xe" });
  assert.equal(onboardedExport.account.isOnboarded, true);
  assert.ok(!Number.isNaN(Date.parse(onboardedExport.account.onboardedAt)));
  assert.deepEqual(out.preferences.contract, contract());
  assert.equal(out.preferences.revision, 1);
  assert.ok(!Number.isNaN(Date.parse(out.preferences.updatedAt)));
  assert.equal(out.stripe.customer.customerId, "cus_xe");
  assert.deepEqual(out.stripe.subscriptions.map((s) => [s.subscriptionId, s.level, s.status]), [["sub_xe", 2, "canceled"]]);
  assert.ok(!JSON.stringify(out).includes("xe-other") && !JSON.stringify(out).includes("BRA"));
  assert.equal(out.account.grant, null);
  // A grant is exported with the account, even when a subscription gives a higher level (S18).
  await db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ('xe', 2, 'testeur')");
  await db.query("SELECT account.record_subscription('sub_xe', 'xe', 3::smallint, 'active', '2099-01-01', false, '2026-09-02')");
  const granted = await ok({ command: "export", accountId: "xe" });
  assert.equal(granted.account.level, 3);
  assert.deepEqual({ ...granted.account.grant, grantedAt: undefined }, { level: 2, reason: "testeur", grantedAt: undefined });
  assert.ok(!Number.isNaN(Date.parse(granted.account.grant.grantedAt)));

  const billing = await ok({ command: "getBilling", accountId: "xe" });
  assert.equal(billing.level, 3);
  assert.equal(billing.hasActiveSubscription, true);
  assert.equal(billing.subscription.subscriptionId, "sub_xe");
  assert.equal(billing.subscription.status, "active");
  assert.equal(billing.grant.level, 2);
  assert.equal(billing.grant.reason, "testeur");
  const freeBilling = await ok({ command: "getBilling", accountId: "xe-unknown" });
  assert.deepEqual(freeBilling, {
    level: 1,
    hasStripeCustomer: false,
    hasActiveSubscription: false,
    grant: null,
    subscription: null,
  });
});

test("S21: billing prefers a live subscription, then level, period end and latest update, independently of a grant", { skip }, async () => {
  const accountId = "billing-order";
  await ok({ command: "session", accountId });
  await db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ($1, 4, 'founder')", [accountId]);
  const expect = async (subscriptionId, active) => {
    const billing = await ok({ command: "getBilling", accountId });
    assert.equal(billing.level, 4);
    assert.equal(billing.hasActiveSubscription, active);
    assert.equal(billing.subscription.subscriptionId, subscriptionId);
  };
  await db.query(`INSERT INTO account.subscriptions
    (account_id, subscription_id, level, status, current_period_end, access_until, event_created)
    VALUES ($1, 'sub_canceled', 3, 'canceled', now() + interval '1 year', NULL, now()),
           ($1, 'sub_late', 2, 'past_due', now() - interval '1 day', now() + interval '1 day', now())`, [accountId]);
  await expect("sub_late", true);
  await db.query("UPDATE account.subscriptions SET access_until = NULL WHERE account_id = $1", [accountId]);
  await expect("sub_canceled", false);
  await db.query(`INSERT INTO account.subscriptions
    (account_id, subscription_id, level, status, current_period_end, event_created, updated_at)
    VALUES ($1, 'sub_lower', 2, 'active', now() + interval '3 days', now(), now()),
           ($1, 'sub_short', 3, 'active', now() + interval '1 day', now(), now()),
           ($1, 'sub_old', 3, 'active', now() + interval '2 days', now(), now() - interval '1 day'),
           ($1, 'sub_latest', 3, 'trialing', now() + interval '2 days', now(), now())`, [accountId]);
  await expect("sub_latest", true);
});

test("D11: the seam refuses a payload beyond 6 MB either way, in both transports", { skip }, async () => {
  const client = createStoreClient(localInvoker(store.handle));
  await assert.rejects(client.call("putPreferences", { accountId: "d11", preferences: { v: 1, pad: "x".repeat(MAX_PAYLOAD) } }), (e) => e instanceof StoreRefusal && e.code === "PAYLOAD_TOO_LARGE");
  const big = createStoreClient(localInvoker(async () => ({ ok: true, value: "x".repeat(MAX_PAYLOAD) })));
  await assert.rejects(big.call("session", { accountId: "d11" }), StoreUnavailable);
  const lambdaBig = createStoreClient(lambdaInvoker({ functionName: "vega-v2-account-store", send: async () => ({ StatusCode: 200, Payload: Buffer.from(JSON.stringify({ ok: true, value: "x".repeat(MAX_PAYLOAD) })) }) }));
  await assert.rejects(lambdaBig.call("session", { accountId: "d11" }), StoreUnavailable);
});

test("D12: a failing store is StoreUnavailable through either transport; a refusal is a StoreRefusal", { skip }, async () => {
  const local = createStoreClient(localInvoker(async () => { throw new Error("relation does not exist"); }));
  await assert.rejects(local.call("session", { accountId: "d12" }), (e) => e instanceof StoreUnavailable && !/relation/.test(e.message));
  for (const send of [
    async () => ({ StatusCode: 200, FunctionError: "Unhandled", Payload: Buffer.from('{"errorMessage":"boom"}') }),
    async () => { const e = new Error("Rate exceeded"); e.name = "TooManyRequestsException"; throw e; },
    async () => { throw new Error("socket hang up"); },
    async () => ({ StatusCode: 200, Payload: Buffer.from("not json") }),
  ])
    await assert.rejects(createStoreClient(lambdaInvoker({ functionName: "f", send })).call("session", { accountId: "d12" }), StoreUnavailable);
  const sent = [];
  const lambda = createStoreClient(lambdaInvoker({ functionName: "vega-v2-account-store", send: async (input) => { sent.push(input); return { StatusCode: 200, Payload: Buffer.from(JSON.stringify(await store.handle(JSON.parse(Buffer.from(input.Payload).toString())))) }; } }));
  assert.deepEqual(await lambda.call("session", { accountId: "d12" }), { created: true, level: 1, isOnboarded: false, weekly: null });
  assert.equal(sent[0].FunctionName, "vega-v2-account-store");
  assert.equal(sent[0].InvocationType, "RequestResponse");
  await assert.rejects(lambda.call("session", { accountId: "a b" }), (e) => e instanceof StoreRefusal && e.code === "INVALID_COMMAND");
});

test("D13: the store holds nothing beyond its group role", { skip }, async () => {
  const roles = (await pool.query("SELECT current_setting('role') AS role")).rows[0];
  assert.equal(roles.role, "vega_account");
  await assert.rejects(pool.query("CREATE TABLE account.extra (x int)"), (e) => e.code === "42501");
});

test("A withdrawal reserves all contracts once, only for the current customer, and follows account erasure", { skip }, async () => {
  const accountId = "withdraw-1", customerId = "cus_a";
  await ok({ command: "saveCustomer", accountId, customerId });
  const command = { command: "beginWithdrawal", accountId, customerId, ids: ["sub_a", "sub_b"], at: 123 };
  const [first, second] = await Promise.all([ok(command), ok(command)]);
  assert.deepEqual(first, second);
  assert.deepEqual(first, { ids: command.ids, at: 123 });
  assert.deepEqual(await ok({ ...command, at: 456, ids: ["sub_b"] }), first);
  assert.deepEqual(await ok({ ...command, at: 789, ids: [] }), first);
  assert.equal((await ok({ command: "export", accountId })).stripe.withdrawals.length, 2);
  await refusal({ ...command, ids: ["invalid"] }, "INVALID_COMMAND");
  await refusal({ ...command, ids: ["sub_a", "sub_a"] }, "INVALID_COMMAND");
  await ok({ command: "saveCustomer", accountId, customerId: "cus_b" });
  await refusal(command, "INVALID_COMMAND");
  await ok({ command: "erase", accountId });
  assert.equal(await one("SELECT count(*)::int FROM account.withdrawals WHERE account_id=$1", [accountId]), 0);
});

test("One amount is recorded for each declared subscription and retries cannot change it", { skip }, async () => {
  const accountId = "withdraw-amount", customerId = "cus_totals";
  await ok({ command: "saveCustomer", accountId, customerId });
  const put = { command: "recordWithdrawalAmount", accountId, customerId, subscriptionId: "sub_one", currency: "eur", paid: 1999, due: 1499 };
  assert.deepEqual(await ok(put), { matches: false });
  await ok({ command: "beginWithdrawal", accountId, customerId, ids: ["sub_one", "sub_two"], at: 123 });
  const [first, second] = await Promise.all([ok(put), ok(put)]);
  assert.deepEqual(first, { matches: true });
  assert.deepEqual(second, first);
  const version = () => one("SELECT xmin::text FROM account.withdrawals WHERE account_id=$1 AND subscription_id=$2", [accountId, put.subscriptionId]);
  const before = await version();
  for (const change of [{ paid: 1998 }, { due: 1400 }, { currency: "usd" }, { subscriptionId: "sub_other" }, { customerId: "cus_other" }])
    assert.deepEqual(await ok({ ...put, ...change }), { matches: false });
  assert.deepEqual(await ok(put), first);
  assert.equal(await version(), before);
  for (const change of [{ due: 2000 }, { due: -1 }, { paid: null }, { paid: 19.99 }, { currency: "EURO" }, { subscriptionId: null }])
    await refusal({ ...put, ...change }, "INVALID_COMMAND");
  const history = (await ok({ command: "export", accountId })).stripe.withdrawals;
  assert.deepEqual(history[0], { subscriptionId: "sub_one", requestedAt: new Date(123000).toISOString(), currency: "eur", paid: 1999, due: 1499 });
  assert.equal(history[1].paid, undefined);
});

test("Only a recorded obligation can be marked refused and retries cannot clear it", { skip }, async () => {
  const accountId = "withdraw-flag", customerId = "cus_totals2", subscriptionId = "sub_refused";
  await ok({ command: "saveCustomer", accountId, customerId });
  const start = { command: "beginWithdrawal", accountId, customerId, ids: [subscriptionId, "sub_ok"], at: 123 };
  await ok(start);
  const put = { command: "recordWithdrawalAmount", accountId, customerId, subscriptionId, currency: "eur", paid: 1999, due: 1499 };
  const failed = { ...put, refused: true };
  assert.deepEqual(await ok(failed), { matches: false });
  await ok(put);
  await refusal({ ...put, refused: false }, "INVALID_COMMAND");
  assert.deepEqual(await ok({ ...failed, due: 0 }), { matches: false });
  assert.deepEqual(await ok({ ...failed, customerId: "cus_another" }), { matches: false });
  assert.deepEqual(await ok(failed), { matches: true, refused: true });
  const version = () => one("SELECT xmin::text FROM account.withdrawals WHERE account_id=$1 AND subscription_id=$2", [accountId, subscriptionId]);
  const before = await version();
  for (const command of [failed, put]) assert.deepEqual(await ok(command), { matches: true, refused: true });
  assert.equal(await version(), before);
  assert.deepEqual((await ok({ ...start, ids: [] })).refused, [subscriptionId]);
  const history = (await ok({ command: "export", accountId })).stripe.withdrawals;
  assert.equal(history[0].refused, true);
  assert.equal(history[1].refused, undefined);
});

test("W1, W2: a free account opens one match a week; the same again is the same, another is refused until the week is over", { skip }, async () => {
  const A = "m_AbC123", B = "m_v0000042";
  const { level, weekly } = await ok({ command: "openMatch", accountId: "w1", match: A });
  assert.deepEqual([level, weekly.match], [1, A]);
  const left = Date.parse(weekly.until) - Date.now();
  assert.ok(left > 6.99 * 864e5 && left <= 7 * 864e5);
  assert.deepEqual((await ok({ command: "openMatch", accountId: "w1", match: A })).weekly, weekly);
  assert.equal((await refusal({ command: "openMatch", accountId: "w1", match: B }, "WEEKLY_USED")).until, weekly.until);
  assert.deepEqual((await ok({ command: "session", accountId: "w1" })).weekly, weekly);
  await db.query("UPDATE account.weekly_matches SET opened_at = now() - interval '7 days 1 second' WHERE account_id = 'w1'");
  assert.equal((await ok({ command: "session", accountId: "w1" })).weekly, null);
  assert.equal((await ok({ command: "openMatch", accountId: "w1", match: B })).weekly.match, B);
  assert.equal((await rowsOf(db, "w1")).weekly_matches, 1);
});

test("a weekly choice and refusal use the same seven-day interval as PostgreSQL", { skip }, async (t) => {
  const accountId = "weekly-clock", match = "m_aaaaa1";
  const first = await ok({ command: "openMatch", accountId, match });
  const now = t.mock.method(Date, "now", () => Date.parse(first.weekly.until));
  assert.deepEqual(await ok({ command: "openMatch", accountId, match }), first);
  assert.equal((await refusal({ command: "openMatch", accountId, match: "m_aaaaa2" }, "WEEKLY_USED")).until, first.weekly.until);
  assert.deepEqual((await ok({ command: "session", accountId })).weekly, first.weekly);
  now.mock.mockImplementation(() => Date.parse(first.weekly.until) - 8 * 86400000);
  await db.query("UPDATE account.weekly_matches SET opened_at=now()-interval '7 days' WHERE account_id=$1", [accountId]);
  assert.equal((await ok({ command: "session", accountId })).weekly, null);
  assert.equal((await ok({ command: "openMatch", accountId, match: "m_aaaaa2" })).weekly.match, "m_aaaaa2");
});

test("W3: two matches asked at once: one opens, the other is refused", { skip }, async () => {
  const outs = await Promise.all(["m_aaaaa1", "m_aaaaa2", "m_aaaaa3"].map((match) => store.handle({ command: "openMatch", accountId: "w3", match })));
  assert.deepEqual(outs.map((o) => o.ok).sort(), [false, false, true]);
});

test("W4: a plan needs no choice and spends none; what is not a match is refused; the choice is exported, then erased with the account", { skip }, async () => {
  await ok({ command: "session", accountId: "w4" });
  await db.query("INSERT INTO account.grants (account_id, level, reason) VALUES ('w4', 2, 'test')");
  assert.deepEqual(await ok({ command: "openMatch", accountId: "w4", match: "m_AbC123" }), { level: 2, weekly: null });
  assert.equal((await rowsOf(db, "w4")).weekly_matches, 0);
  for (const match of ["p_AbC123", "m_AbC12", "m_AbC123/x", "", null, 4]) await refusal({ command: "openMatch", accountId: "w4", match }, "INVALID_COMMAND");
  await ok({ command: "openMatch", accountId: "w5", match: "m_AbC123" });
  assert.equal((await ok({ command: "export", accountId: "w5" })).weeklyMatch.match, "m_AbC123");
  await ok({ command: "erase", accountId: "w5" });
  assert.equal((await rowsOf(db, "w5")).weekly_matches, 0);
  await refusal({ command: "openMatch", accountId: "w5", match: "m_AbC123" }, "ACCOUNT_ERASED");
});

test("two concurrent conditional creates leave the first document at revision one", { skip }, async () => {
  const second = createStore({ pool: createPool(DSN, { role: "vega_account" }) });
  const accountId = "first-two", documents = ["dark", "light"].map(theme => contract({ theme }));
  let results;
  try {
    results = await Promise.all([store, second].map((writer, index) =>
      writer.handle({ command: "putPreferences", accountId, preferences: documents[index], createOnly: true })));
  } finally {
    await second.end();
  }
  const winner = results.findIndex(r => r.ok);
  assert.notEqual(winner, -1);
  assert.equal(results[winner].value.revision, 1);
  assert.equal(results[1 - winner].code, "STALE");
  assert.equal(results[1 - winner].revision, 1);
  assert.deepEqual(await ok({ command: "getPreferences", accountId }), { contract: documents[winner], revision: 1 });
});
