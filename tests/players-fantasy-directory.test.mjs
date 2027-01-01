import assert from "node:assert/strict";
import test from "node:test";
import { mount, tree } from "./support/render-tree.mjs";
import { React, defaultI18nStub } from "./support/render-component.mjs";
import { PUBLICATION_UNAVAILABLE } from "../dashboard/frontend/src/services/publication-change.js";
import { buildFantasyIndex } from "../dashboard/frontend/src/services/fantasy-squads.js";
import { EMPTY_ADVANCED } from "../dashboard/frontend/src/services/advanced-filters.js";
import {
  playerProfileRecord,
  playerReadRecord,
} from "../backend/api/src/routes/players.mjs";

const season = "2026/2027",
  fr = "l_3FJFUl",
  en = "l_4WFCIZ";
const rosters = [
  ["p_000001", "t_000001", fr, 73],
  ["p_000002", "t_000002", en, 81],
  ["p_000003", "t_000001", fr, null],
  ["p_000004", "t_000001", fr, 94],
];
const squad = (...ids) => ({
  players: ids.map((i) => ({
    vegaPlayerId: rosters[i][0],
    vegaTeamId: rosters[i][1],
  })),
});
const synced = [
  { id: "fantasy-fpl", entries: [{ kind: "players", id: rosters[1][0] }] },
];

async function directory(t, squads, lists = [], publication) {
  const { render, act } = await mount(t);
  if (publication) {
    class Entry {
      state = { __NA: true };
      replaceState(next) {
        this.state = structuredClone(next);
      }
    }
    const before = Object.getOwnPropertyDescriptor(globalThis, "History");
    globalThis.History = Entry;
    window.history = new Entry();
    t.after(() =>
      before
        ? Object.defineProperty(globalThis, "History", before)
        : delete globalThis.History,
    );
  }
  const params = new URLSearchParams(),
    index = buildFantasyIndex(squads, lists);
  const f = {
    season,
    compactMode: true,
    focus: "all",
    data: { teams: [], matches: [], appearances: [] },
    filters: {
      league: "all",
      leagues: [],
      match: "all",
      minutes: 0,
      basis: "perMatch",
      query: "",
      advanced: EMPTY_ADVANCED,
    },
    manifest: {
      depth: "full",
      storage: "aws-relational",
      publicationVersion: "1",
      seasons: [
        { id: season, chunks: [fr, en].map((leagueId) => ({ leagueId })) },
      ],
      capabilities: {
        wholeSelection: true,
        playerCohortFilters: true,
        versionedReads: { players: true },
      },
    },
  };
  const page = { params, f },
    none = () => null;
  const View = tree({
    "i18n/I18nProvider.jsx": defaultI18nStub,
    "next/navigation": { useSearchParams: () => params },
    "hooks/usePreselect.js": none,
    "hooks/useAccess.js": { useAccess: () => "open" },
    "hooks/useFantasySquads.js": () => ({ ...index, hasFantasyPlayers: true }),
    "hooks/FootballContext.jsx": {
      useFootball: () => f,
      useFootballData: () => f,
      useFootballFilters: () => f,
      FootballContext: React.createContext(),
      FootballDataContext: React.createContext(),
      FootballFilterContext: React.createContext(),
    },
    "hooks/useCompactRead.js": (kind, query, options) => {
      if (!options.enabled) return { loading: true };
      assert.equal(kind, "players");
      page.query = query;
      page.allPages = options.allPages;
      if (publication) {
        publication.calls.push([query.page, query.v, query.generation]);
        if (query.v && query.v !== publication.version)
          return { error: PUBLICATION_UNAVAILABLE };
      }
      const players = rosters
        .filter(
          ([, team, league]) =>
            (!query.teams || query.teams.split(",").includes(team)) &&
            (query.leagues === "all" ||
              query.leagues.split(",").includes(league)) &&
            (!query.from || query.from <= "2026-09-10"),
        )
        .map(([id, team, league, score]) => {
          const parts = {
            p: {
              player_id: id,
              name: id,
              teams: [team],
              team_ids: [team],
              leagues: [league],
              league_ids: [league],
              matches: 3,
              total_minutes: 270,
              minutes: 90,
            },
          };
          return query.detail === "profile"
            ? playerProfileRecord(parts)
            : {
                ...playerReadRecord(parts),
                power: score == null ? null : { score },
              };
        });
      return {
        value: { data: { players }, meta: { version: publication?.version } },
      };
    },
    "components/Layout.jsx": ({ children }) => children,
    "components/ResearchUI.jsx": { ResearchComparisonTray: none },
    "components/PlayersSkeleton.jsx": none,
    "components/PlayerWorkspace.jsx": (props) => {
      page.table = props;
      return null;
    },
  })("views/PlayersPage.jsx").default;
  page.show = () => render(React.createElement(View));
  page.toggle = () => act(() => page.table.onFantasyOnly(true));
  page.next = (number = 2) => act(() => page.table.onPage(number));
  page.back = async () => {
    await render(null);
    await page.show();
  };
  page.scores = () => page.table.rows.map(({ id, score }) => [id, score]);
  await page.show();
  return page;
}

for (const [label, squads, lists, expected] of [
  ["manual MPG", { mpg: squad(0, 2) }, [], [["p_000001", 73]]],
  ["synced FPL", {}, synced, [["p_000002", 81]]],
  ["live FPL", { fpl: squad(1) }, [], [["p_000002", 81]]],
]) {
  test(
    label + " keeps the directory scores and omits only unranked squad members",
    async (t) => {
      const page = await directory(t, squads, lists);
      assert.equal(page.table.ranking, "score");
      await page.toggle();
      assert.deepEqual(page.scores(), expected);
      assert.equal(page.query.depth, "full");
      assert.equal(page.query.basis, "perMatch");
      if (squads.fpl)
        assert.deepEqual(
          [page.query.leagues, page.query.teams],
          [en, "t_000002"],
        );
    },
  );
}

test("all rankings keep unknown scores and synced players from teams outside a local squad", async (t) => {
  const page = await directory(t, { mpg: squad(0, 2) }, synced);
  page.f.filters.ranking = "all";
  await page.toggle();
  assert.deepEqual(page.scores().sort(), [
    ["p_000001", 73],
    ["p_000002", 81],
    ["p_000003", null],
  ]);
  assert.equal(page.allPages, true);
});

test("a fantasy squad respects the same date range and public depth as the directory", async (t) => {
  const page = await directory(t, { mpg: squad(0) });
  page.f.filters = {
    ...page.f.filters,
    ranking: "all",
    advanced: { ...EMPTY_ADVANCED, from: "2026-10-01" },
  };
  delete page.f.manifest.depth;
  await page.toggle();
  assert.equal(page.query.depth, undefined);
  assert.equal(page.query.from, "2026-10-01");
  assert.deepEqual(page.scores(), []);
});

test("the replacement reference ignores the table's second page and fantasy switch", async (t) => {
  const page = await directory(t, { mpg: squad(0) });
  await page.next();
  assert.equal(page.query.page, 2);
  page.params.set("playersView", "replace");
  await page.show();
  assert.equal(page.query.page, 1);
  page.params.delete("playersView");
  await page.show();
  await page.toggle();
  page.params.set("playersView", "replace");
  await page.show();
  assert.equal(page.table.fantasyOnly, false);
  assert.equal(page.query.page, 1);
  assert.equal(page.query.teams, undefined);
});

test("Fantrax members from another league survive a synced FPL list", async (t) => {
  const page = await directory(t, { fantrax: squad(0) }, synced);
  await page.toggle();
  assert.deepEqual(page.scores(), [
    ["p_000002", 81],
    ["p_000001", 73],
  ]);
});

test("returning to a directory page remembers its recovered publication", async (t) => {
  const stale = "a".repeat(16),
    current = "b".repeat(16);
  const publication = { version: stale, calls: [] };
  const page = await directory(t, {}, [], publication);
  await page.next(3);
  assert.equal(page.query.v, stale);
  publication.version = current;
  page.f.manifest.publicationVersion = "2";
  await page.back();
  assert.ok(publication.calls.some(([n, v]) => n === 3 && v === stale));
  assert.equal(page.query.page, 3);
  assert.equal(page.query.v, undefined);
  for (const clock of ["3", "4", "5"]) {
    page.f.manifest.publicationVersion = clock;
    publication.calls.length = 0;
    await page.back();
    assert.equal(page.query.page, 3);
    assert.ok(publication.calls.every(([n, v]) => n === 3 && v !== stale));
  }
  await page.next(4);
  assert.equal(page.query.v, current);
  assert.equal(window.history.state.__NA, true);
  page.f.manifest.explicitPublication = true;
  await page.back();
  assert.equal(page.query.v, undefined);
  assert.equal(page.query.generation, "5");
});
