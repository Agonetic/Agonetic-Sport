import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultI18nContext as lang,
  defaultI18nStub,
  React,
  renderToStaticMarkup,
} from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import * as board from "../dashboard/frontend/src/services/season-board.js";
import { percent } from "../dashboard/frontend/src/services/format.js";

const noop = () => null;
const wrap = ({ children }) => children;
const stubs = {
  "next/link": ({ prefetch, ...props }) => React.createElement("a", props),
  "hooks/FootballContext.jsx": { useFootballData: () => ({ href: () => "/" }) },
  "i18n/I18nProvider.jsx": defaultI18nStub,
  "components/HomeCommon.jsx": { clubLabel: String },
  "components/PlanGate.jsx": {
    __esModule: true,
    default: () => "gate",
    LockMark: noop,
  },
  "components/RatingBoard.jsx": { PlayerDetail: wrap },
  "components/CompetitionStandings.jsx": { zoneLabel: String },
  "components/SelectPill.jsx": noop,
  "components/SeasonTip.jsx": wrap,
  "components/Icon.jsx": noop,
  "components/ToolLink.jsx": { ToolLink: noop },
  "components/PhoneFold.jsx": {},
  "components/ApiImage.jsx": noop,
  "components/DirectMediaImage.jsx": noop,
  "services/resources.js": {},
  "services/compact-reads.js": {},
  "services/season-board.js": {
    ...board,
    readBoard: () => board.readBoard("#home/next", ""),
  },
};
const real = tree(stubs);
const load = tree({
  ...stubs,
  "components/UI.jsx": {
    ...real("components/UI.jsx"),
    Media: noop,
    Segments: noop,
  },
  "hooks/useLeagueStats.js": {
    ...real("hooks/useLeagueStats.js"),
    __esModule: true,
    default: () => ({}),
  },
});
const Board = load("components/SeasonBoard.jsx").default;
const Panel = load("components/SeasonPanel.jsx").default;
const Scatter = load("components/SeasonScatter.jsx").default;
const { FixtureChip } = load("components/season-board-format.jsx");
const render = (component, props) =>
  renderToStaticMarkup(React.createElement(component, props));
const [alpha, beta, gamma, delta] = ["Alpha", "Beta", "Gamma", "Delta"].map(
  (name) => ({ name, id: "t_" + name }),
);
const played = (home_team, away_team, score_home) => ({
  id: "past" + home_team.id,
  home_team,
  away_team,
  status: "finished",
  date: "2026-01-03",
  score_home,
  score_away: 0,
});
const future = (home_team, away_team, home) => ({
  id: "next" + home_team.id,
  home_team,
  away_team,
  status: "not_started",
  date: "2099-01-05",
  forecast: home == null ? null : { home, draw: 0, away: 1 - home },
});
const shared = {
  zones: [],
  competition: { id: "l_Test" },
  season: "2026",
  linkClub: () => "/",
};
const panel = (all, club, versus, stats = { teams: [] }) =>
  render(Panel, { ...shared, all, club, versus, stats });

test("the selected home schedule can be sorted on xPts even if every team's full schedule is incomplete", () => {
  const matches = [
    played(alpha, delta, 1),
    played(beta, gamma, 0),
    future(alpha, gamma, 0.6),
    future(beta, delta, 0.8),
    future(gamma, alpha),
    future(delta, beta),
  ];
  assert.ok(board.seasonBoard({ matches }).every((r) => r.nextXpts == null));
  const home = board.seasonBoard({ matches, venue: "home" });
  assert.equal(home[0].id, alpha.id);
  assert.ok(home[1].nextXpts > home[0].nextXpts);
  const html = render(Board, { ...shared, matches, rows: [] });
  assert.equal(
    html.match(/<th[^>]+aria-sort="descending"/)?.[0],
    '<th scope="col" class="sb-num sb-nextx" aria-sort="descending"',
  );
  assert.equal(html.match(/<tr[^>]+data-id="([^"]+)"/)?.[1], beta.id);
});

test("the simulated club keeps its own odds and places on either side", () => {
  const teams = [
    beta,
    gamma,
    delta,
    ...Array.from({ length: 13 }, (_, i) => ({
      id: "t_" + i,
      name: "Club " + i,
    })),
  ];
  const places = Array(16).fill(1 / 16);
  const all = board.seasonBoard({
    matches: [
      played(alpha, { id: "t_rest", name: "Rest" }, 1),
      ...Array.from({ length: 8 }, (_, i) =>
        future(teams[2 * i], teams[2 * i + 1]),
      ),
    ],
    projection: {
      teams: teams.map(({ id }) => ({
        id,
        played: 0,
        points: 0,
        place: 2,
        places,
      })),
    },
  });
  assert.equal(all.length, 18);
  const a = all.find((c) => c.id === alpha.id),
    b = all.find((c) => c.id === beta.id);
  assert.equal(a.places, null);
  assert.deepEqual(b.places, places);
  for (const [x, y] of [
    [a, b],
    [b, a],
  ]) {
    const html = panel(all, x, y);
    const odds = html.match(/<table class="sb-versus">.*?<\/table>/s)[0];
    assert.ok(odds.includes("25,0%"), odds);
    const bars = html.match(/<div class="sb-hist".*?<\/section>/s)?.[0];
    assert.ok(bars?.includes("Beta 6,3%"), bars);
    assert.doesNotMatch(bars, /Alpha/);
    assert.ok(bars.includes('data-now="' + (x === b ? "a" : "b") + '"'));
    const publicHtml = panel(
      all,
      { ...x, places: null },
      { ...y, places: null },
    );
    assert.ok(publicHtml.includes("gate"));
    assert.ok(publicHtml.includes("Beta 2"));
    assert.doesNotMatch(publicHtml, /class="sb-hist"/);
  }
  const both = panel(
    all,
    b,
    all.find((c) => c.id === gamma.id),
  );
  assert.ok(both.includes('class="sb-hist" data-two="true"'));
  assert.ok(both.includes("Beta 6,3%, Gamma 6,3%"));
});

test("the next win chance agrees with the tooltip and never rounds a possible result to impossible or certain", () => {
  for (const [win, value] of [
    [0.001, "&lt;1"],
    [0.999, "&gt;99"],
    [0.995, "&gt;99"],
    [0, "0"],
    [1, "100"],
    [0.005, "1"],
    [null, "–"],
  ]) {
    const all = board.seasonBoard({
      matches: [played(alpha, beta, 1), future(alpha, beta, win)],
    });
    const mark = render(FixtureChip, { ...shared, match: all[0].ahead[0] });
    assert.ok(mark.endsWith(">" + value + "</a>"), mark);
    if (win != null) {
      assert.ok(
        mark.includes(lang.td("club.upcoming.win") + " " + value + "%"),
        mark,
      );
      assert.equal(
        percent(win).replace("<", "&lt;").replace(">", "&gt;"),
        value + " %",
      );
    }
    assert.ok(panel(all, all[0]).includes("<span>" + value + "</span></a>"));
  }
});

test("the comparison uses the right profile and treats values printed alike as tied", () => {
  const all = board.seasonBoard({ matches: [played(alpha, beta, 1)] });
  const a = { ...all[0], xpts: 1.04 },
    b = { ...all[1], xpts: 1.02 };
  const html = panel(all, a, b, {
    teams: [
      { ...b, xga: 1.22 },
      { ...a, xga: 1.23 },
    ],
  });
  assert.match(
    html,
    /<td data-best="false">1,0<\/td><th[^>]*>[^<]+<\/th><td data-best="false">1,0<\/td>/,
  );
  assert.match(html, /Alpha 1,23 · 2[^\n]*\nBeta 1,22 · 1/);
});

const scatter = (stats) =>
  render(Scatter, { stats, axes: { x: "xg", y: "xga" } });
test("the panel offers a retry without a single measured profile axis", () => {
  const all = board.seasonBoard({ matches: [played(alpha, beta, 1)] });
  const stats = { teams: all, error: new Error("HTTP 503"), retry: noop };
  assert.ok(panel(all, all[0], null, stats).includes(lang.t("errors.retry")));
  assert.ok(
    !panel(all, all[0], null, { teams: all }).includes(lang.t("errors.retry")),
  );
  assert.ok(
    scatter(stats).includes('class="sb-cloud"'),
    "keep usable fallback axes",
  );
});
test("the scatter keeps failed reads distinct from missing coverage", () => {
  const teams = board.seasonBoard({ matches: [future(alpha, beta)] });
  assert.equal(teams.length, 2);
  assert.ok(scatter({ teams }).includes(lang.td("chart.scatterUnavailable")));
  const html = scatter({ teams, error: new Error("HTTP 503"), retry: noop });
  assert.ok(html.includes(lang.t("errors.retry")));
  assert.ok(!html.includes(lang.td("chart.scatterUnavailable")));
});

test("both axis labels distinguish neighboring ticks on narrow and constant ranges", () => {
  const tied = {};
  for (const delta of [0.01, 0.002, 0, 1e-10, 10]) {
    const teams = [
      { ...alpha, xg: 1.22, xga: 1.22 + delta },
      { ...beta, xg: 1.22 + delta, xga: 1.22 },
    ];
    const html = scatter({ teams });
    assert.doesNotMatch(html, /NaN|Infinity/);
    for (const axis of ["X", "Y"]) {
      const labels = [
        ...html.matchAll(
          /<span style="[^"]+translate([XY])[^"]+">([^<]+)<\/span>/g,
        ),
      ]
        .filter((m) => m[1] === axis)
        .map((m) => m[2]);
      assert.ok(labels.length >= 2);
      assert.equal(new Set(labels).size, labels.length, labels.join(", "));
      if (delta === 0) tied[axis] = labels;
      if (delta === 1e-10) assert.deepEqual(labels, tied[axis]);
    }
  }
});
