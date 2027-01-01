import test from "node:test";
import assert from "node:assert/strict";
import { compile, React, src } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { plansCopy } from "../dashboard/frontend/src/i18n/plans-server.js";
import { orderCopy } from "../dashboard/frontend/src/i18n/subscription-server.js";
import * as access from "../dashboard/frontend/src/services/plan-access.js";
import * as sync from "../dashboard/frontend/src/services/account-sync.js";

async function plans(t, account, billing = null) {
  const page = openPage(t), urls = [], payments = [];
  const copy = { ...plansCopy("fr"), order: orderCopy("fr") };
  const path = access.PLANS_PATH, search = account.purchase ? "?paiement=ok" : "";
  page.window.location = { href: "https://site.example" + path + search, pathname: path, search };
  page.window.history = { replaceState: (_, __, url) => urls.push(url) };
  const { default: Choice } = await compile("components/PlanChoice.jsx", {
    "next/link": { __esModule: true, default: "a" },
    "./PlanOrder.jsx": { __esModule: true, default: () => null },
    "../../../shared/plan-access.js": await import("../dashboard/shared/plan-access.js"),
    "../content/legal-regions.js": await src("content/legal-regions.js"),
    "../hooks/useAccess.js": { useLevel: () => account.level },
    "../hooks/useAccount.js": { useAccount: () => ({ status: "signed-in", user: { id: "one" }, ...account }) },
    "../hooks/useAfterReturn.js": { useAfterReturn() {} },
    "../services/account-links.js": await src("services/account-links.js"),
    "../services/account-state.js": {
      refreshSession: async () => ({ status: "signed-in", level: account.level }),
      awaitPlan: async () => account.purchase,
      fetchAccountBilling: async () => billing,
      openPayment: async (...args) => { payments.push(args); return { ok: false, code: "NO_CUSTOMER" }; },
    },
    "../services/plan-access.js": { ...access, lockedPage: () => "/clubs/?id=t_a" },
    "../services/visitor-country.js": { fetchVisitorCountry: async () => "FR" },
    "../services/visitor-offer.js": await src("services/visitor-offer.js"),
  });
  const props = { copy, drawings: {} };
  let view;
  await React.act(async () => { view = await page.mount(Choice, props); });
  return { view, props, copy, payments, urls };
}

for (const slow of [false, true])
  test("a purchase returns to the saved page on " + (slow ? "retry" : "first activation"), async (t) => {
    const account = slow ? { level: 1, purchase: "slow" } : { level: 2, purchase: "open" };
    const { view, props, urls, payments } = await plans(t, account);
    if (slow) {
      assert.deepEqual(urls, []);
      Object.assign(account, { level: 2, purchase: "open" });
      const retry = view.find((e) => e.type === "button" && !e.props["data-interval"]);
      await React.act(async () => retry.props.onClick());
      await React.act(async () => view.render(props));
    }
    assert.deepEqual(urls, [access.PLANS_PATH]);
    assert.ok(view.has((e) => e.props.href === "/clubs/?id=t_a"));
    assert.deepEqual(payments, []);
  });

test("a missing billing response cannot label a higher plan as the current one", async (t) => {
  const { view, payments, copy } = await plans(t, { level: 2 });
  const choose = view.find((e) => e.type === "button" && e.props.children?.includes?.("Pro"));
  await React.act(async () => choose.props.onClick());
  assert.equal(payments.length, 1);
  assert.equal(payments[0][0], null, "no second checkout");
  assert.equal(view.find((e) => e.type === "p" && e.props.role === "status").props.children, copy.failed);
});

const selected = (now) => ({ level: 1, weekly: { match: "m_a", until: new Date(now + 10_000).toISOString() },
  pass: "fresh", passExpiresAt: Math.floor(now / 1000) + 10 });

async function store(api) {
  let user = { id: "test" };
  const load = tree({
    "services/account-switch.js": { accountsOn: () => true, accountSyncOn: () => true },
    "services/account-sync.js": { ...sync, createAccountApi: () => api },
    "services/auth-client.js": { authClient: async () => ({ getSession: async () => ({ data: user && { user } }) }) },
    "services/plan-access.js": { providePass() {}, paywallMode: () => "on" },
  });
  const state = load("services/account-state.js");
  const change = (next) => { user = next; return state.refreshSession({ force: true }); };
  await change(user);
  assert.equal(state.getAccountState().status, "signed-in");
  return { ...state, change };
}

function weeklyTest(title, run) {
  test(title, async (t) => {
    t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.UTC(2026, 11, 24) });
    await run(t);
  });
}

weeklyTest("a successful weekly choice supersedes an older level read", async () => {
  const older = Promise.withResolvers(), answer = selected(Date.now());
  const state = await store({ session: () => older.promise, openMatch: async () => answer });
  const pending = state.refreshLevel();
  assert.ok((await state.openWeeklyMatch("m_a")).ok);
  older.resolve({ level: 1, weekly: null, pass: "old" });
  await pending;
  assert.deepEqual(state.getAccountState().weekly, answer.weekly);
  await state.change(null);
  assert.equal(state.getAccountState().weekly, null);
});

weeklyTest("a late weekly refusal cannot refresh a signed-out account", async () => {
  const older = Promise.withResolvers(), calls = [];
  const state = await store({ session: () => calls.push("session"), openMatch: () => older.promise });
  const pending = state.openWeeklyMatch("m_a");
  await state.change(null);
  older.reject({ status: 401 });
  assert.deepEqual(await pending, { ok: false });
  assert.deepEqual(calls, []);
});

weeklyTest("the open page clears a weekly choice at its exact deadline", async (t) => {
  const choice = selected(Date.now());
  const state = await store({ session: async () => choice });
  await state.refreshLevel();
  t.mock.timers.tick(9999);
  assert.deepEqual(state.getAccountState().weekly, choice.weekly);
  t.mock.timers.tick(1);
  assert.equal(state.getAccountState().weekly, null);
});

weeklyTest("a reply already expired on arrival cannot reopen the match", async () => {
  const state = await store({ session: async () => selected(Date.now() - 11_000) });
  await state.refreshLevel();
  assert.equal(state.getAccountState().weekly, null);
});

weeklyTest("a changed account starts with no weekly selection, even after a late success", async () => {
  const delayed = Promise.withResolvers();
  const state = await store({ session: async () => selected(Date.now()), openMatch: () => delayed.promise });
  await state.refreshLevel();
  const pending = state.openWeeklyMatch("m_a");
  await state.change({ id: "another" });
  delayed.resolve(selected(Date.now()));
  assert.equal((await pending).ok, false);
  assert.equal(state.getAccountState().weekly, null);
});

for (const refused of [false, true])
  weeklyTest("a weekly " + (refused ? "refusal" : "success") + " cannot cross sign-out and re-entry to the same account", async () => {
    const delayed = Promise.withResolvers(), fresh = { level: 2, weekly: null };
    let reads = 0;
    const state = await store({
      openMatch: () => delayed.promise,
      session: async () => { reads++; return fresh; },
    });
    const pending = state.openWeeklyMatch("m_a");
    await state.change(null);
    await state.change({ id: "test" });
    await state.refreshLevel();
    if (refused) delayed.reject({ status: 409 });
    else delayed.resolve(selected(Date.now()));
    assert.deepEqual(await pending, { ok: false });
    assert.equal(state.getAccountState().level, 2);
    assert.equal(state.getAccountState().weekly, null);
    assert.equal(reads, 1);
    await state.change(null);
  });

weeklyTest("a weekly conflict reads the other tab's choice even when a stale level read is pending", async () => {
  const prior = Promise.withResolvers(), newer = selected(Date.now());
  let reads = 0;
  const state = await store({
    openMatch: async () => { throw { status: 409 }; },
    session: async () => ++reads === 1 ? prior.promise : newer,
  });
  const pending = state.refreshLevel();
  const choice = state.openWeeklyMatch("m_b");
  await Promise.resolve();
  prior.resolve({ level: 1, weekly: null });
  assert.deepEqual(await choice, { ok: false });
  await pending;
  assert.equal(reads, 2);
  assert.deepEqual(state.getAccountState().weekly, newer.weekly);
  await state.change(null);
});
