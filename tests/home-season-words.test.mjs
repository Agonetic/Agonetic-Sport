// The winning streak's next match wrote « Racing Club de Lens » and « Paris Saint-Germain FC », cut to « Racing Cl… » and
// « Paris Saint… » at every width, where the rest of the home writes « Lens » and « Paris Saint-Germain ». So did the
// week of the visitor's players, on one line.
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, renderToStaticMarkup, src } from "./support/render-component.mjs";

const h = React.createElement;
const { clubLabel } = await src("services/club-names.js");
const stubs = {
  "next/link": { __esModule: true, default: ({ children, href, prefetch, ...rest }) => h("a", { href, ...rest }, children) },
  "./Icon.jsx": { __esModule: true, default: () => null },
  "./UI.jsx": { Media: () => null, Segments: () => null },
  "../hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2026/2027", href: (path, query) => `${path}?${new URLSearchParams(query)}` }) },
  "../hooks/usePointsTaken.js": { usePointsTaken: () => new Map() },
  "../services/home-race.js": await src("services/home-race.js"),
  "../services/home-insights.js": await src("services/home-insights.js"),
  "../services/format.js": await src("services/format.js"),
  "../services/player-leaderboard.js": { playerLeaderboardHref: () => "#" },
  "../i18n/formatters.js": { formatClock: () => "20:45", useVisitorTimeZone: () => "Europe/Paris" },
  "./HomeCommon.jsx": { Kicker: ({ children }) => children, clubLabel, ordinal: (n) => `${n}e`, relativeDay: () => "dimanche", shortDay: () => "27 déc.", fixtureHref: () => "#next" },
  "./HomeGrade.jsx": { GradePill: () => null, countLabel: String, tally: () => [] },
};
const { default: SeasonTables } = await compile("components/HomeSeasonTables.jsx", stubs);
const { default: YourPlayers } = await compile("components/HomeYourPlayers.jsx", stubs);

const streak = { id: "t_1D0RwI", name: "Paris Saint-Germain FC", leagueId: "l_3FJFUl", streak: 11, rank: 1, points: 35, played: 14 };
const drawn = (home, away) =>
  renderToStaticMarkup(h(SeasonTables, { streak, streakNext: { time: 0, fixture: { home_team: { name: home }, away_team: { name: away } } }, defences: [], competitions: new Map(), now: 0 }));

test("a winning streak's next match writes the clubs by the names of the rest of the home, the full ones on hover", () => {
  const next = drawn("Racing Club de Lens", "Paris Saint-Germain FC").split('href="#next"')[1];
  assert.deepEqual([...next.matchAll(/<strong[^>]*>([^<]*)<\/strong>/g)].map(([, name]) => name), ["Lens", "Paris Saint-Germain"]);
  assert.deepEqual([...next.matchAll(/title="([^"]*)"/g)].map(([, name]) => name), ["Racing Club de Lens", "Paris Saint-Germain FC"]);
});

test("the week of the visitor's players writes the clubs by the same names", () => {
  const player = { playerId: "p_1", name: "A", team: "Paris Saint-Germain FC", matches: [{ matchId: "m_1", date: "2026-12-27", opponent: "Olympique de Marseille", score: [2, 1] }], next: { time: 1, home: { name: "Racing Club de Lens" }, away: { name: "Paris Saint-Germain FC" } } };
  const card = renderToStaticMarkup(h(YourPlayers, { players: [player], period: null, now: 0 })).split("</style>")[1].replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
  assert.match(card, /A Paris Saint-Germain 27 déc\..* Marseille .*· Lens – Paris Saint-Germain/);
  assert.doesNotMatch(card, /Racing Club|Olympique|FC/);
});
