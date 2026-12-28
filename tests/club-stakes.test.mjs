import test from "node:test";
import assert from "node:assert/strict";
import { React } from "./support/render-component.mjs";
import { mount, tree } from "./support/render-tree.mjs";
import * as models from "../dashboard/frontend/src/services/analysis-models.js";

const clubs = Array.from({ length: 6 }, (_, i) => ({
  id: `t_${i}`,
  name: `FC Club ${i}`,
}));
const teams = clubs.map(({ id }, i) => ({
  id,
  points: i,
  places: Array(clubs.length).fill(1 / clubs.length),
}));
// Ten fixtures, two on the same day. The club plays at home and away.
const matches = [9, 1, 2, 4, 3, 5, 6, 7, 8, 10].map((n) => {
  const rival = clubs[((n - 1) % 5) + 1];
  return {
    id: `m_${n}`,
    home: n % 2 ? clubs[0] : rival,
    away: n % 2 ? rival : clubs[0],
    date: `2027-01-${String(n === 4 ? 3 : n).padStart(2, "0")}`,
    status: "not_started",
    rates: { home: 1.5, away: 1.1 },
  };
});
const href = (path, params) => path + "?" + new URLSearchParams(params);

/** Mount the club's analysis, counting calls to the real model and reading the props of its board. */
async function analysis(t) {
  const page = await mount(t);
  const state = {
    football: { href },
    td: (key) => key,
    projection: { teams },
    calendar: { matches },
    dossier: {
      id: clubs[0].id,
      league: { id: "l_test" },
      season: "2026/2027",
      leagueRows: [],
      squad: { profiles: [] },
    },
    calls: 0,
  };
  const ClubAnalysis = tree({
    "hooks/FootballContext.jsx": { useFootballData: () => state.football },
    "hooks/useLeagueSeason.js": () => state.calendar,
    "i18n/I18nProvider.jsx": { useI18n: () => ({ t: state.td, td: state.td }) },
    "services/forecasts.js": { useSeasonProjection: () => state.projection },
    "services/ballon-dor.js": { usePlayerPower: () => null },
    "services/analysis-models.js": {
      ...models,
      leagueStakes(...args) {
        state.calls++;
        return models.leagueStakes(...args);
      },
    },
    "components/PlanGate.jsx": { LockMark: () => null },
    "components/analysis-kit.jsx": {
      Analysis: ({ children }) => children,
      Block: ({ title, children }) => {
        state.title = title;
        return children;
      },
    },
    "components/analysis-boards.jsx": {
      StakesBoard: (props) => {
        state.board = props;
        return null;
      },
    },
    "components/UI.jsx": { Empty: () => null, Skeleton: () => null },
  })("components/ClubAnalysis.jsx").default;
  state.render = async () => {
    state.board = state.title = null;
    await page.render(
      React.createElement(ClubAnalysis, {
        view: "analysis",
        dossier: { ...state.dossier },
      }),
    );
    return state.board;
  };
  return state;
}

test("club odds survive new navigation and translations while the links and venue follow them", async (t) => {
  const state = await analysis(t);
  const first = await state.render();
  const ids = [1, 2, 4, 3, 5, 6, 7, 8].map((n) => `m_${n}`);
  const goal = models.stakeOf(teams[0].places);
  const odds = models.leagueStakes(matches, {
    targets: ids,
    clubs: [clubs[0].id],
    reaches: goal.reaches,
    official: teams,
  });
  assert.equal(first.now, goal.share);
  assert.deepEqual(
    first.rows.map((r) => r.id),
    ids,
  );
  assert.equal(first.rows[0].label, "Club 1");
  assert.equal(first.rows[0].venue, "match.homeShort");
  assert.equal(first.rows[1].venue, "match.awayShort");
  for (const row of first.rows) {
    assert.deepEqual(
      row.odds,
      models.anchored(odds.get(row.id).get(clubs[0].id), goal.share),
    );
    assert.equal(
      row.href,
      `/matchs/?id=${row.id}&competition=l_test&sourceSeason=2026%2F2027`,
    );
  }
  state.football = { href: (...args) => "/new" + href(...args) };
  const linked = await state.render();
  assert.deepEqual(
    linked.rows,
    first.rows.map((r) => ({ ...r, href: "/new" + r.href })),
  );
  assert.equal(state.calls, 1);
  state.td = (key) => "en:" + key;
  const translated = await state.render();
  assert.equal(state.title, "en:analysis.stakes.title.top4");
  assert.deepEqual(
    translated.rows,
    linked.rows.map((r) => ({ ...r, venue: "en:" + r.venue })),
  );
  assert.equal(state.calls, 1);
  // The same calendar can be reached with a different spelling of the season.
  state.dossier.season = "2026-2027";
  assert.match((await state.render()).rows[0].href, /sourceSeason=2026-2027/);
  assert.equal(state.calls, 1);
});

test("club odds follow changed fixtures, official data and clubs, and clear while a new season loads", async (t) => {
  const state = await analysis(t);
  const before = await state.render();
  state.football = { href, client: {}, manifest: { publicationVersion: "2" } };
  assert.deepEqual(await state.render(), before);
  assert.equal(state.calls, 1);
  state.calendar = { matches: matches.filter((m) => m.id !== "m_1") };
  assert.equal((await state.render()).rows[0].id, "m_2");
  assert.equal(state.calls, 2);
  state.projection = {
    teams: [{ ...teams[0], places: [0.5, 0, 0, 0, 0, 0.5] }, ...teams.slice(1)],
  };
  assert.notEqual((await state.render()).now, before.now);
  assert.equal(state.calls, 3);
  state.dossier.id = clubs[2].id;
  const other = await state.render();
  assert.deepEqual(
    other.rows.map((r) => r.id),
    ["m_2", "m_7"],
  );
  assert.equal(state.calls, 4);
  state.dossier.season = "2027/2028";
  state.calendar = { matches: null, loading: true };
  assert.equal(await state.render(), null);
  assert.ok(state.title);
  state.calendar = { matches: null, loading: false };
  assert.equal(await state.render(), null);
  assert.equal(state.title, null);
  state.calendar = { matches };
  assert.match((await state.render()).rows[0].href, /sourceSeason=2027%2F2028/);
  assert.equal(state.calls, 5);
  state.dossier.league = { id: "l_other" };
  assert.match((await state.render()).rows[0].href, /competition=l_other/);
  assert.equal(state.calls, 6);
  state.projection = { teams: [{ id: clubs[2].id, places: [1, 0] }] };
  assert.equal(await state.render(), null);
  assert.equal(state.title, null);
  state.projection = null;
  assert.equal(await state.render(), null);
  assert.equal(state.title, null);
});
