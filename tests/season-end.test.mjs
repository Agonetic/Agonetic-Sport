// The title race goes to the season's last matchday, with the points the projection gives each club.
//  SE-1 the leader of the day is not always the club we see first at the end: the sentence says both.
//  SE-2 two clubs a point apart in the projection are level: saying one finishes ahead would be a coin toss told as a fact.
//  SE-3 a cup's league phase has no second leg: twice the other clubs is not its length, so it keeps the race as it is.
//  SE-4 a club we see first may not be among the six drawn.
//  SE-5 a season over, or one whose projection does not name the leader, has nothing ahead of it.
//  SE-6 the block says it, draws it dotted and lists it.
//  SE-7 the projection comes after the page: its place is held, so that nothing moves, and given back without one.
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, renderToStaticMarkup, src } from "./support/render-component.mjs";
import { seasonDays, seasonEnd } from "../dashboard/frontend/src/services/home-race.js";

const row = (id, points, played = 14) => ({ id, name: id, points, played });
const end = (id, projectedPoints) => ({ id, name: id, projectedPoints });
const TOP = [row("lev", 31), row("fre", 30), row("bay", 29)];

test("SE-1 the club seen first is told beside the leader of the day", () => {
  const seen = seasonEnd(TOP, [end("lev", 70.9), end("fre", 63.2), end("bay", 76.3)], 34);
  assert.equal(seen.kind, "change");
  assert.deepEqual([seen.first.id, seen.other.id], ["bay", "lev"]);
  assert.equal(seen.points.get("fre"), 63.2);
});

test("SE-1 a leader seen first at the end stays, beside the next best", () => {
  const seen = seasonEnd(TOP, [end("lev", 76), end("fre", 63), end("bay", 70)], 34);
  assert.equal(seen.kind, "stay");
  assert.deepEqual([seen.first.id, seen.other.id], ["lev", "bay"]);
});

test("SE-2 less than two points between them is level", () => {
  const seen = seasonEnd([row("por", 46, 16), row("ben", 43, 16)], [end("ben", 86.7), end("por", 86.4)], 34);
  assert.equal(seen.kind, "level");
  assert.deepEqual([seen.first.id, seen.other.id], ["ben", "por"]);
});

test("SE-3 only a league played home and away has a length", () => {
  assert.equal(seasonDays("l_1Isor4", 18), 34);
  assert.equal(seasonDays("l_4WFCIZ", 20), 38);
  assert.equal(seasonDays("l_0bfbkO", 36), null);
  assert.equal(seasonDays("l_1Isor4", undefined), null);
});

test("SE-4 a club outside the six is named", () => {
  const seen = seasonEnd(TOP, [end("lev", 70), end("fre", 63), end("bay", 65), end("dor", 78)], 34);
  assert.equal(seen.first.id, "dor");
});

test("SE-5 nothing ahead: no projection, a season over, a leader it does not name, no match played", () => {
  const all = [end("lev", 76), end("fre", 63), end("bay", 70)];
  assert.equal(seasonEnd(TOP, undefined, 34), null);
  assert.equal(seasonEnd(TOP.map((t) => ({ ...t, played: 34 })), all, 34), null);
  assert.equal(seasonEnd(TOP, all.slice(1), 34), null);
  assert.equal(seasonEnd(TOP.map((t) => ({ ...t, played: 0 })), all, 34), null);
  assert.equal(seasonEnd([], all, 34), null);
  assert.equal(seasonEnd(TOP, all, null), null);
});

const h = React.createElement;
const LEAGUE = "l_1Isor4";
async function race(projection, { taken = new Map(), lang = "fr" } = {}) {
  const asked = [];
  const { default: TitleRace } = await compile("components/HomeTitleRace.jsx", {
    "next/link": { __esModule: true, default: ({ children, href, prefetch, ...rest }) => h("a", { href, ...rest }, children) },
    "./Icon.jsx": { __esModule: true, default: () => null },
    "./UI.jsx": { Media: () => null },
    "../hooks/FootballContext.jsx": { useFootballData: () => ({ season: "2026/2027", href: (path) => path }) },
    "../hooks/useBoxWidth.js": () => [null, 520],
    "../hooks/useCrestColours.js": { __esModule: true, default: () => ({}) },
    "../hooks/usePointsTaken.js": { usePointsTaken: () => taken },
    "../services/home-insights.js": { shortCompetition: () => "" },
    "../services/home-race.js": await src("services/home-race.js"),
    "../services/forecasts.js": { seasonProjectionResource: (league, season) => [`${league}:${season}`, () => null] },
    "../services/resources.js": { useResource: (key, _load, enabled) => (enabled && asked.push(key), enabled ? projection : { value: null, loading: false }) },
    "./HomeCommon.jsx": { ChartGrid: () => null, ChartTip: () => null, Kicker: ({ children }) => children, FormDots: () => null, clubLabel: (name) => name },
  });
  const rows = TOP.map((team) => ({ ...team, form: [], cumulative: Array.from({ length: 14 }, (_, i) => Math.round((team.points * (i + 1)) / 14)) }));
  const draw = (leagueId, teamCount) =>
    renderToStaticMarkup(h(TitleRace, { tables: [{ leagueId, played: 14, teamCount, rows }], competitions: new Map(), initial: leagueId })).split("</style>").at(-1);
  return { draw, asked };
}
const ALL = { loading: false, value: { teams: [end("lev", 70.9), end("fre", 63.2), end("bay", 76.3)] } };

test("SE-6 the race says who finishes ahead, draws the way there dotted, and lists each club's end", async () => {
  const html = (await race(ALL)).draw(LEAGUE, 18);
  assert.match(html, /lev est premier, mais nous voyons bay finir devant\s: 76 points contre 71\./);
  assert.match(html, /J14 \/ 34/);
  assert.equal(html.match(/class="home-race-ahead"/g).length, 3);
  // The club seen first at the end is the one in its colour, not the leader of the day.
  assert.equal(html.match(/home-race-ahead"[^>]*stroke="var\(--club\)"/g).length, 1);
  assert.deepEqual([...html.matchAll(/home-race-finish"[^>]*>([^<]+)</g)].map((m) => m[1]), ["71", "63", "76"]);
  assert.match(html, /home-race-finish" data-first="">76</);
});

test("SE-7 the season's length, the sentence's line and the column are held while the projection is read", async () => {
  const html = (await race({ loading: true })).draw(LEAGUE, 18);
  assert.match(html, /J14 \/ 34/);
  assert.match(html, /<p class="home-race-say">\u00a0<\/p>/);
  assert.deepEqual([...html.matchAll(/home-race-finish"[^>]*>([^<]+)</g)].map((m) => m[1]), ["—", "—", "—"]);
  assert.doesNotMatch(html, /home-race-ahead/);
});

test("SE-3, SE-7 without a projection, or in a cup that is not even asked, the race is the one of the matches played", async () => {
  const none = await race({ loading: false, value: null });
  const cup = await race(ALL);
  for (const html of [none.draw(LEAGUE, 18), cup.draw("l_0bfbkO", 36)])
    assert.doesNotMatch(html, /home-race-(say|ahead|finish|now)|J14 \//);
  assert.deepEqual([none.asked.length, cup.asked.length], [1, 0]);
});
