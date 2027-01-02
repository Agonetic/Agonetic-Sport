import test from "node:test";
import assert from "node:assert/strict";
import { tree } from "./support/render-tree.mjs";
import { React, defaultI18nStub } from "./support/render-component.mjs";
import { lateReads, openPage, says } from "./support/drive-component.mjs";
import { translate } from "../dashboard/frontend/src/i18n/engine.js";
import english from "../dashboard/frontend/src/i18n/messages-core/en.js";
import accountWords from "../dashboard/frontend/src/i18n/messages-extra/en.js";
import { cleanFantasySquad } from "../dashboard/frontend/src/services/fantasy-squads.js";
import {
  FANTASY_BY_ID,
  FANTASY_PROVIDERS,
} from "../dashboard/frontend/src/services/fantasy-leagues.js";

const player = { name: "Lima", matched: true, vegaPlayerId: "p_abc123" };
const button = (key) => (e) => e.type === "button" && says(key)(e);
const field = (e) => e.type === "input" && e.props.type === "text";
const picker = (e) => e.type === "select";
const submit = (row) => row.fire((e) => e.type === "form", "onSubmit");
const choose = (id) => ({
  ok: true,
  needsTeamSelection: true,
  teams: [
    { id, name: id },
    { id: "other", name: "Other" },
  ],
});

async function account(t, initial = {}) {
  const page = openPage(t),
    sync = lateReads(),
    search = lateReads(),
    roster = lateReads();
  const saved = [],
    f = { season: "2026/2027", preferences: {}, href: String };
  let links = initial,
    state;
  const load = tree({
    "next/navigation": { useRouter: () => ({}) },
    "next/link": ({ children }) => children,
    "hooks/FootballContext.jsx": { useFootballData: () => f },
    "hooks/useAccount.js": { useAccount: () => ({ status: "loading" }) },
    "hooks/ResearchContext.jsx": { useResearch: () => null },
    "hooks/useFantasySquads.js": {
      __esModule: true,
      default: () => ({
        squads: {},
        saveSquad: (id, squad) => {
          saved.push(id);
          return cleanFantasySquad(id, squad);
        },
        removeSquad() {},
      }),
    },
    "services/local-preferences.js": {
      readTheme: () => null,
      readNotificationPrefs: () => null,
      readDevicePush: () => null,
      readFantasyLinks: () => links,
      writeFantasyLinks: (next) => (links = next),
    },
    "services/account-switch.js": { accountSyncOn: () => false },
    "services/account-state.js": { backFromPortal: () => false },
    "services/auth-client.js": {},
    "services/fantasy-client.js": {
      syncFantasyProvider: sync.read,
      resolveFantasyRoster: roster.read,
      searchCartolaTeams: (q, { signal }) => search.read({ q, signal }),
    },
    "services/global-search-client.js": {
      searchIdentities: (q, season, { signal }) => search.read({ q, signal, season }),
    },
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "components/UI.jsx": {},
    "components/NationalFlag.jsx": () => null,
    "components/HomeCountryMenu.jsx": {},
    "components/CompetitionPicker.jsx": {},
  });
  const { useAccountPage } = load("components/AccountParts.jsx");
  await page.mount(() => {
    state = useAccountPage();
    return null;
  });
  const Section = load("components/account/AccountFantasySection.jsx").default;
  const section = async (id, fantasy = state.fantasy) => {
    if (id)
      page.window.location = new URL(
        "https://site.test/?fantasyImport=" + id + "&roster=Lima#fantasy",
      );
    return page.mount(Section, { page: { f, fantasy } });
  };
  const row = async (provider, squad, t = (key) => key) => {
    const Row = (await section()).find(
      (e) => e.props.provider?.id === "fpl",
    ).type;
    return page.mount(Row, {
      provider: FANTASY_BY_ID[provider],
      linkedId: links[provider],
      squad,
      f,
      fantasy: state.fantasy,
      lang: "en",
      t,
    });
  };
  return {
    page,
    section,
    row,
    sync,
    search,
    roster,
    saved,
    links: () => links,
    fantasy: () => state.fantasy,
  };
}

test("the imported squad badge and confirmation describe one player", async t => {
  const a = await account(t, { mpg: "mine" });
  const texts = { ...english, ...accountWords };
  const row = await a.row("mpg", { players: [player] }, (key, vars) => translate(texts, key, vars, "en"));
  const labels = row.html();
  await row.fire(button("Squad"));
  await row.fire(e => e.props.onSave, "onSave", [player, { ...player }]);
  assert.match(row.html(), /Squad saved \(1 player\)\./);
  assert.match(labels, /Players: 1/);
  await row.fire(button("Squad"));
  await row.fire(e => e.props.onSave, "onSave", [player, { name: "Unmatched", matched: false }]);
  assert.match(row.html(), /Squad saved \(2 players\)\./);
});

test("a bookmarklet import saves every manual roster with a valid ID and preserves existing links", async (t) => {
  const a = await account(t, { mpg: "mine" });
  for (const provider of FANTASY_PROVIDERS.filter(
    (p) => p.syncMode === "squad_import",
  )) {
    const section = await a.section(provider.id);
    await a.roster.answer(a.roster.asked.length - 1, {
      ok: true,
      players: [player],
    });
    assert.equal(
      a.links()[provider.id],
      provider.id === "mpg" ? "mine" : provider.id + "-xi",
    );
    assert.equal(a.saved.at(-1), provider.id);
    assert.ok(section.has((e) => e.props.href === "/clubs/"));
  }
});

test("a refused save does not claim the team can be analysed", async (t) => {
  const a = await account(t);
  const section = await a.section("mpg", {
    ...a.fantasy(),
    saveManualSquad: () => ({ ok: false }),
  });
  await a.roster.answer(0, { ok: true, players: [player] });
  assert.equal(
    section.has((e) => e.props.href === "/clubs/"),
    false,
  );
  assert.equal(
    section.find((e) => e.props.className === "fc-strip").props.role,
    "alert",
  );
});

test("Fantrax discards old league choices and accepts a second selection prompt", async (t) => {
  const a = await account(t, { fantrax: "leagueABC" }),
    row = await a.row("fantrax");
  await submit(row);
  await a.sync.answer(0, choose("teamA"));
  assert.equal(row.find(picker).props.value, "teamA");
  await row.fire(field, "onChange", { target: { value: "leagueDEF" } });
  assert.equal(row.has(picker), false);
  await submit(row);
  await a.sync.answer(1, choose("teamB"));
  await row.fire((e) => e.props.type === "button" && button("syncAction")(e));
  assert.equal(a.sync.asked[2].params.subTeamId, "teamB");
  await a.sync.answer(2, choose("teamC"));
  assert.equal(row.find(picker).props.value, "teamC");
  assert.equal(row.find(field).props.value, "leagueDEF");
  assert.deepEqual(a.saved, []);
});

test("disconnect wins over a late team refresh", async (t) => {
  const a = await account(t, { fpl: "1234" }),
    row = await a.row("fpl");
  await submit(row);
  await row.fire(button("disconnect"));
  await a.sync.answer(0, { ok: true, teamId: "1234", players: [player] });
  assert.deepEqual(a.links(), {});
  assert.deepEqual(a.saved, []);
  assert.equal(row.find(field)?.props.value || "", "");
});

test("closing the builder during club lookup cancels the save", async (t) => {
  const a = await account(t, { mpg: "mine" }),
    row = await a.row("mpg", { players: [player] });
  await row.fire(button("squadAction"));
  const builder = row.find((e) => e.props.onSave);
  const editor = await a.page.mount(builder.type, builder.props);
  await editor.fire(button("saveSquadAction"));
  await editor.fire(button("account.cancel"));
  assert.equal(
    row.has((e) => e.props.onSave),
    false,
  );
  await a.roster.answer(0, {
    ok: true,
    players: [{ ...player, vegaTeamId: "t_abc123" }],
  });
  assert.deepEqual(a.saved, []);
});

test("an older league cannot replace the team picked after editing", async (t) => {
  const a = await account(t, { fantrax: "leagueABC" }),
    row = await a.row("fantrax");
  await submit(row);
  await row.fire(field, "onChange", { target: { value: "leagueDEF" } });
  await submit(row);
  await a.sync.answer(1, { ok: true, teamId: "leagueDEF", players: [player] });
  await a.sync.answer(0, choose("oldTeam"));
  assert.equal(row.has(picker), false);
  assert.equal(row.find(field).props.value, "leagueDEF");
  assert.deepEqual(a.links(), { fantrax: "leagueDEF" });
  assert.deepEqual(a.saved, ["fantrax"]);
});

test("a pending bookmarklet cannot reconnect a team that was removed", async (t) => {
  const a = await account(t, { mpg: "mine" });
  const row = await a.row("mpg");
  const section = await a.section("mpg");
  await row.fire(button("disconnect"));
  await a.roster.answer(0, { ok: true, players: [player] });
  assert.deepEqual(a.links(), {});
  assert.deepEqual(a.saved, []);
  assert.equal(
    section.has((e) => e.props.href === "/clubs/"),
    false,
  );
});

for (const [provider, list, delay] of [["mpg", "players", 240], ["cartola", "teams", 260]]) {
  test(`late ${list} cannot replace the results of a newer fantasy search`, async (t) => {
    const a = await account(t, { [provider]: "mine" });
    const row = await a.row(provider);
    let panel = row;
    if (provider === "cartola") {
      await row.fire((e) => e.props.className === "account-help-trigger");
    } else {
      await row.fire(button("squadAction"));
      const builder = row.find((e) => e.props.onSave);
      panel = await a.page.mount(builder.type, builder.props);
    }
    t.mock.timers.enable({ apis: ["setTimeout"] });
    const wait = (ms) => React.act(() => t.mock.timers.tick(ms));
    const type = (value) => panel.fire((e) => e.type === "input" && e.props.type === "search", "onChange", { target: { value } });
    await type(" first ");
    await wait(delay - 1);
    assert.equal(a.search.asked.length, 0);
    await wait(1);
    const { q, signal, season } = a.search.asked[0].params;
    assert.equal(q, "first");
    assert.equal(season, provider === "cartola" ? undefined : "2026/2027");
    assert.equal(signal.aborted, false);
    await type("second");
    assert.equal(signal.aborted, true);
    await wait(delay);
    const answer = (n, name) => a.search.answer(n, { [list]: [{ name, id: name, slug: name }] });
    await answer(1, "New");
    await answer(0, "Old");
    assert.ok(panel.has((e) => e.type === "strong" && e.props.children === "New"));
    assert.equal(panel.has((e) => e.type === "strong" && e.props.children === "Old"), false);
  });
}

test("a builder lookup cannot save over a changed team", async (t) => {
  const a = await account(t, { mpg: "mine" });
  const row = await a.row("mpg", { players: [player] });
  await row.fire(button("squadAction"));
  const builder = row.find((e) => e.props.onSave);
  const editor = await a.page.mount(builder.type, builder.props);
  await editor.fire(button("saveSquadAction"));
  await row.fire(field, "onChange", { target: { value: "another" } });
  await submit(row);
  await a.roster.answer(0, { ok: true, players: [player] });
  assert.deepEqual(a.links(), { mpg: "another" });
  assert.deepEqual(a.saved, []);
});

test("removing a player during a club lookup invalidates the old roster", async (t) => {
  const a = await account(t, { mpg: "mine" });
  const row = await a.row("mpg", { players: [player] });
  await row.fire(button("squadAction"));
  const builder = row.find((e) => e.props.onSave);
  const editor = await a.page.mount(builder.type, builder.props);
  await editor.fire(button("saveSquadAction"));
  await editor.fire((e) => e.props.className === "account-chip-remove");
  await a.roster.answer(0, { ok: true, players: [player] });
  assert.deepEqual(a.saved, []);
  assert.equal(
    editor.has((e) => e.props.className === "account-chip-remove"),
    false,
  );
});
