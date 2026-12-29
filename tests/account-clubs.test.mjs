// The account's notification settings only need the clubs in the loaded lists.
import test from "node:test";
import assert from "node:assert/strict";
import {
  React,
  defaultI18nStub,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import * as preferences from "../dashboard/frontend/src/services/user-preferences.js";
import { accountSummary } from "../dashboard/frontend/src/services/account-summary.js";
import { writeNotificationPrefs } from "../dashboard/frontend/src/services/local-preferences.js";
import { RESEARCH_KEY } from "../dashboard/frontend/src/services/research-storage.js";

const club = (id) => ({ kind: "clubs", id: "t_" + id });
const h = React.createElement;

async function fixture(t) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { render, act } = await mount(t);
  const events = new EventTarget();
  for (const method of [
    "addEventListener",
    "removeEventListener",
    "dispatchEvent",
  ])
    window[method] = events[method].bind(events);
  const data = new Map();
  window.localStorage = {
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: (key) => data.delete(key),
  };

  const football = { preferences: {}, preferencesReady: true };
  const account = {
    status: "signed-in",
    user: { id: "a" },
    sync: { state: "synced" },
  };
  const read = t.mock.fn(preferences.currentContract);
  const count = t.mock.fn(accountSummary);
  const load = tree({
    "next/navigation": { useRouter: () => ({ replace() {} }) },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "hooks/useAccount.js": { useAccount: () => account },
    "hooks/FootballContext.jsx": { useFootballData: () => football },
    "services/user-preferences.js": { ...preferences, currentContract: read },
    "services/account-summary.js": { accountSummary: count },
    "services/auth-client.js": { authClient: async () => null },
    "services/account-switch.js": { accountSyncOn: () => true },
    "services/account-state.js": {
      backFromPortal: () => false,
      fetchAccountBilling: async () => null,
    },
    "services/fantasy-client.js": {},
    "components/UI.jsx": {},
    "components/HomeCountryMenu.jsx": {},
    "components/CompetitionPicker.jsx": {},
  });
  const { useAccountPage } = load("components/AccountParts.jsx");
  const { ResearchProvider, useResearch } = load("hooks/ResearchContext.jsx");
  const result = { football, account, read, count, act };
  function Probe() {
    result.research = useResearch();
    result.page = useAccountPage();
    return null;
  }
  const screen = () =>
    h(
      ResearchProvider,
      { initialState: { personalTeams: ["t_seed"] } },
      h(Probe),
    );
  result.show = () => render(screen());
  result.server = () => renderToStaticMarkup(screen());
  t.after(
    preferences.connectPreferences({
      read: () =>
        football.preferencesReady && result.research?.ready
          ? preferences.toContract({
              preferences: football.preferences,
              research: result.research.data,
            })
          : null,
    }),
  );
  return result;
}

test("account settings need no whole-account read on mount, sync changes or the delayed refresh", async (t) => {
  const f = await fixture(t);
  await f.show();
  const scans = f.count.mock.callCount();
  await f.act(() => f.research.setComparisonKind("clubs"));
  for (const state of ["syncing", "failed", "synced"]) {
    f.account.sync = { state };
    await f.show();
  }
  await f.act(() => t.mock.timers.tick(2000));
  assert.equal(f.read.mock.callCount(), 0);
  assert.equal(f.count.mock.callCount(), scans);
});

test("notification settings follow all loaded club lists, including changes while sync is idle", async (t) => {
  const f = await fixture(t);
  const check = (count, delivery) => {
    assert.equal(f.page.followedClubsCount, count);
    assert.equal(f.page.notifications.effective.matchReports, delivery);
  };
  f.server();
  check(0, "no_teams");
  f.football.preferencesReady = false;
  window.localStorage.setItem(
    RESEARCH_KEY,
    JSON.stringify({
      version: 1,
      activeList: "main",
      lists: [
        {
          id: "main",
          entries: [
            club(0),
            null,
            { kind: "clubs", id: "bad" },
            { kind: "players", id: "p_1" },
          ],
        },
        {
          id: "other",
          entries: [
            club(0),
            { kind: "nations", id: "t_112" },
            ...Array.from({ length: 111 }, (_, i) => club(i)),
          ],
        },
      ],
    }),
  );
  await f.show();
  check(0, "no_teams");
  f.football.preferencesReady = true;
  await f.show();
  check(111, "push_needs_device");
  await f.act(() =>
    f.page.notifications.setChannel("matchReports", "email", true),
  );
  check(111, "email");
  await f.act(() => f.page.notifications.setDevicePush(true));
  check(111, "push_and_email");
  const remote = preferences.fromContract({
    lists: [{ id: "main", entries: [club(1)] }],
  });
  await f.act(() => f.research.update(() => remote.research));
  check(1, "push_and_email");
  await f.act(() => f.research.toggleFavorite(club(1)));
  check(0, "no_teams");

  f.account.status = "signed-out";
  await f.show();
  await f.act(() => writeNotificationPrefs(null));
  f.account.status = "signed-in";
  f.account.user = { id: "b" };
  await f.act(() => f.research.update(() => remote.research));
  check(1, "push");
  await f.act(() =>
    writeNotificationPrefs({ matchReports: { push: false, email: true } }),
  );
  check(1, "email");
  window.localStorage.setItem(RESEARCH_KEY, "{broken");
  await f.act(() =>
    window.dispatchEvent(
      Object.assign(new Event("storage"), { key: RESEARCH_KEY }),
    ),
  );
  check(0, "no_teams");
});
