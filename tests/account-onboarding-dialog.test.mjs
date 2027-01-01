import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nStub, React } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { openPage } from "./support/drive-component.mjs";
import * as sync from "../dashboard/frontend/src/services/account-sync.js";
import {
  fromContract,
  toContract,
} from "../dashboard/frontend/src/services/user-preferences.js";

const initial = toContract({
  preferences: {
    focus: "all",
    favoriteLeagueIds: ["l_old"],
    homeCountry: "ESP",
  },
  language: "es",
  theme: "dark",
  competition: "l_old",
  fantasy: { fpl: "123" },
  notifications: { newsletter: { email: true } },
});
const has = (key, value) => (e) => e.props[key] === value;
const proceed = has("className", "onb-cta");
const item = (id) => has("data-id", id);
const club = { id: "t_home", name: "Madrid" };
const player = { id: "p_home", name: "Madrid" };
const settle = () => new Promise((resolve) => setImmediate(resolve));

async function open(t, { save, search, opener } = {}) {
  const page = openPage(t);
  document.activeElement = opener;
  const stores = fromContract(initial);
  const football = {
    season: "2026/2027",
    filters: { league: "all" },
    preferences: stores.preferences,
    competitions: [{ id: "l_new", name: "League" }],
    allCatalog: [{ id: "l_new", name: "League", country: "FRA" }],
    changeFocus(focus) {
      football.preferences.focus = focus;
    },
    setFilters() {},
    savePreferences(patch) {
      Object.assign(football.preferences, patch);
    },
  };
  const research = {
    data: stores.research,
    update(fn) {
      research.data = fn(research.data);
    },
  };
  const wire = [];
  const api = {
    session: async () => ({ level: 1, isOnboarded: false }),
    getPreferences: async () => ({ contract: initial, revision: 7 }),
    putPreferences: async (contract, revision) => {
      wire.push({ call: "PUT", contract, revision });
      await save?.(wire.length);
      return { revision: revision + 1 };
    },
    completeOnboarding: async () => {
      wire.push({ call: "POST" });
    },
  };
  const load = tree({
    "hooks/FootballContext.jsx": { useFootball: () => football },
    "hooks/ResearchContext.jsx": { useResearch: () => research },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "i18n/extra-client.js": { useI18nExtra() {} },
    "services/resources.js": {
      json: async (url) =>
        url.includes("power") ? [club] : url.includes("level") ? [player] : [],
    },
    "services/global-search-client.js": { searchIdentities: search },
    "services/account-switch.js": {
      accountsOn: () => true,
      accountSyncOn: () => true,
    },
    "services/account-sync.js": { ...sync, createAccountApi: () => api },
    "services/auth-client.js": {
      authClient: async () => ({
        getSession: async () => ({ data: { user: { id: "example" } } }),
      }),
    },
    "services/plan-access.js": { providePass() {}, paywallMode: () => false },
    "components/UI.jsx": {},
    "components/AccountArt.jsx": () => null,
  });
  const prefs = load("services/user-preferences.js");
  const state = load("services/account-state.js");
  const disconnect = prefs.connectPreferences({
    read: () =>
      toContract({
        ...stores,
        preferences: football.preferences,
        research: research.data,
      }),
    write: (contract) => {
      const next = fromContract(contract);
      research.data = next.research;
      football.preferences = next.preferences;
    },
  });
  state.provideLocalPreferences(prefs.currentContract);
  await state.refreshSession({ force: true });
  await settle();
  assert.equal(state.getAccountState().sync.state, "synced");
  assert.deepEqual(wire, []);
  const { default: Dialog } = load("components/AccountOnboardingDialog.jsx");
  const panel = await page.mount(Dialog);
  return {
    panel,
    football,
    research,
    wire,
    disconnect,
    flushChanges() {
      prefs.preferencesChanged();
      page.window.emit("pagehide");
      return settle();
    },
    click: (element) =>
      React.act(async () => {
        panel.find(element).props.onClick();
        await settle();
      }),
    calls: () => wire.map((r) => r.call),
    selectClub: async () => {
      await panel.fire(proceed);
      await panel.fire(proceed);
      await panel.fire(item(club.id));
      await panel.fire(proceed);
    },
  };
}

test("the first accepted onboarding save preserves every unrelated setting", async (t) => {
  const { click, wire, calls, selectClub } = await open(t);
  await selectClub();
  await click(proceed);
  assert.deepEqual(calls(), ["PUT", "POST"]);
  const { lists, ...body } = wire[0].contract;
  assert.deepEqual(
    lists[0].entries.map((e) => e.id),
    [club.id],
  );
  const { lists: _, ...prior } = initial;
  assert.deepEqual(body, prior);
});

test("after a rejected favourites-only save Finish retries before completing", async (t) => {
  const { click, wire, calls, selectClub, panel } = await open(t, {
    save(n) {
      if (n === 1) throw new Error("offline");
    },
  });
  await selectClub();
  await click(proceed);
  assert.ok(panel.has(has("role", "alert")));
  assert.deepEqual(calls(), ["PUT"]);
  await click(proceed);
  assert.deepEqual(calls(), ["PUT", "PUT", "POST"]);
  assert.equal(wire[1].revision, 7);
  assert.deepEqual(
    wire[1].contract.lists[0].entries.map((e) => e.id),
    [club.id],
  );
});

test("after a refusal only this attempt's new favourites can be undone", async (t) => {
  const { panel, research, selectClub, click, wire, calls } = await open(t, {
    save(n) {
      if (n === 1) throw new Error("offline");
    },
  });
  const old = { ...player, kind: "players", season: "2026/2027", imageUrl: "" };
  research.data.lists[0].entries.push(old);
  await selectClub();
  await click(item(player.id));
  await click(proceed);
  await click(item(player.id));
  await click((e) => e.props.className?.startsWith("onb-progress-bar"));
  await click(proceed);
  await click(proceed);
  assert.ok(panel.has(item(club.id)));
  await click(item(club.id));
  await click(proceed);
  await click(proceed);
  assert.deepEqual(calls(), ["PUT", "PUT", "POST"]);
  assert.deepEqual(
    wire[1].contract.lists[0].entries.map((e) => e.id),
    [player.id],
  );
  assert.deepEqual(
    research.data.lists[0].entries.map((e) => e.id),
    [player.id],
  );
});

test("a pending save cannot be skipped or changed", async (t) => {
  const waiting = Promise.withResolvers();
  const { selectClub, panel, click, calls } = await open(t, {
    save: () => waiting.promise,
  });
  await selectClub();
  await click(proceed);
  await React.act(() =>
    document.emit("keydown", { key: "Escape", preventDefault() {} }),
  );
  assert.deepEqual(calls(), ["PUT"]);
  assert.ok(panel.find(item(player.id)).props.disabled);
  await React.act(async () => {
    waiting.resolve();
    await settle();
  });
  assert.deepEqual(calls(), ["PUT", "POST"]);
});

test("Finish waits for an earlier save, then uses its new revision", async (t) => {
  const first = Promise.withResolvers();
  const { football, flushChanges, selectClub, click, calls, wire } = await open(
    t,
    { save: (n) => (n === 1 ? first.promise : null) },
  );
  await selectClub();
  football.preferences.defaultSeason = "2025/2026";
  await flushChanges();
  await click(proceed);
  assert.deepEqual(calls(), ["PUT"]);
  await React.act(async () => {
    first.resolve();
    await settle();
  });
  assert.deepEqual(calls(), ["PUT", "PUT", "POST"]);
  assert.equal(wire[1].revision, 8);
  assert.equal(wire[1].contract.defaultSeason, "2025/2026");
  assert.deepEqual(
    wire[1].contract.lists[0].entries.map((e) => e.id),
    [club.id],
  );
});

test("searching by the catalogue country and selecting a league updates only the draft scope", async (t) => {
  const { panel, click, wire } = await open(t);
  await click(proceed);
  await panel.fire(has("type", "search"), "onChange", {
    target: { value: "France" },
  });
  await click(item("l_new"));
  await click(proceed);
  await click(proceed);
  await click(proceed);
  assert.deepEqual(wire[0].contract, {
    ...initial,
    leagues: ["l_old", "l_new"],
    onboarded: true,
  });
});

test("without a complete preferences read a change stays pending", async (t) => {
  const { selectClub, panel, disconnect, click, calls } = await open(t);
  await selectClub();
  disconnect();
  await click(proceed);
  assert.deepEqual(calls(), []);
  assert.ok(panel.has(has("role", "alert")));
});

for (const [kind, local, remote] of [
  ["clubs", club, "t_remote"],
  ["players", player, "p_remote"],
])
  test(
    kind +
      " keeps local matches but drops stale results on both query and season changes",
    async (t) => {
      const { panel, click, football } = await open(t, {
        search: async (q) => ({ [kind]: [{ id: remote, name: q }] }),
      });
      await click(proceed);
      await click(proceed);
      if (kind === "players") await click(proceed);
      t.mock.timers.enable({ apis: ["setTimeout"] });
      const change = (value) =>
        panel.fire(has("type", "search"), "onChange", { target: { value } });
      const tick = () =>
        React.act(async () => {
          t.mock.timers.tick(180);
        });
      await change("Paris");
      await tick();
      assert.ok(panel.has(item(remote)));
      await change("Madrid");
      assert.ok(panel.has(item(local.id)));
      assert.ok(!panel.has(item(remote)));
      await tick();
      assert.ok(panel.has(item(remote)));
      football.season = "2025/2026";
      await panel.render({});
      assert.ok(!panel.has(item(remote)));
      await tick();
      assert.ok(panel.has(item(remote)));
    },
  );

test("Tab wraps at both ends, Escape skips and the opener regains focus", async (t) => {
  const control = () => ({
    isConnected: true,
    focus() {
      document.activeElement = this;
    },
  });
  const opener = control(),
    first = control(),
    last = control();
  const { panel, calls } = await open(t, { opener });
  const card = {
    ...control(),
    querySelectorAll: () => [first, last],
    contains: (e) => e === first || e === last,
  };
  panel.find(has("role", "dialog")).props.ref.current = card;
  const press = async (key, shiftKey = false) => {
    let prevented = false;
    await React.act(async () => {
      document.emit("keydown", {
        key,
        shiftKey,
        preventDefault() {
          prevented = true;
        },
      });
      await settle();
    });
    return prevented;
  };
  last.focus();
  assert.equal(await press("Tab"), true);
  assert.equal(document.activeElement, first);
  assert.equal(await press("Tab", true), true);
  assert.equal(document.activeElement, last);
  assert.equal(await press("Escape"), true);
  assert.deepEqual(calls(), ["POST"]);
  const pageDocument = document;
  t.after(() => assert.equal(pageDocument.activeElement, opener));
});
