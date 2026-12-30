// Goals and assists per 90 minutes, and per match, are over all a player has played (docs/audits/2026-12-30/FAILURE_MODES_GOALS_PER_90.md).
// Where the source does not follow a match it gives a goal to its scorer, an assist to its passer, and nothing to anybody else. The site
// divided by the matches that carry a number: one goal in 937 minutes was shown as 7.50 per 90 minutes, the twelve minutes of one match.
import test from "node:test";
import assert from "node:assert/strict";
import { React, compile, renderToStaticMarkup } from "./support/render-component.mjs";
import * as profiles from "../dashboard/frontend/src/services/player-profile.js";
import * as seasons from "../dashboard/frontend/src/services/season-player.js";
import * as named from "../dashboard/shared/named-figures.js";
import { awardPlayerSummary } from "../dashboard/frontend/src/services/award-player-summary.js";
import { advancedMetric, buildCohorts, rankMetric } from "../dashboard/frontend/src/services/scouting.js";
import * as levels from "../dashboard/frontend/src/services/true-level.js";
import * as domain from "../dashboard/frontend/src/i18n/domain.js";

const { aggregateSeason, contributionRate, seasonMetric } = seasons, { belief, path, sampleOf, sampleOfTotals } = levels;
const near = (a, b, label = "") => assert.ok(Math.abs(a - b) < 1e-9, `${label} ${a} instead of ${b}`);
const BASES = ["total", "perMatch", "per90"];

/** A season, one appearance per item: [minutes, figures]. A figure the source did not give is not in its row, as the API sends it. */
const season = (games, id = "p_a", more = {}) =>
  games.map(([minutes, figures = {}], i) => ({
    playerId: id, matchId: `${id}-${i}`, name: "A", date: `2026-${String(8 + (i >> 4)).padStart(2, "0")}-${String((i % 16) + 1).padStart(2, "0")}`,
    season: "2026/2027", leagueId: "l_1", league: "Ligue 1", positionId: 104, minutes, statsReliable: true, starter: true, ...more, ...figures,
  }));
const FOLLOWED = { touches: 40, xg: 0.2, xa: 0.1 };
// 937 minutes in fifteen matches, a goal in one of them, of twelve minutes: the season that led its league.
const ONE_GOAL = [...Array(12).fill([75]), [15], [10], [12, { goals: 1 }]];
// One match followed, without a goal; then one goal in a match that is not, and nothing in another.
const MIXED = [[90, { ...FOLLOWED, goals: 0, assists: 0 }], [60, { goals: 1 }], [30]];
const EVERYWHERE = [[90, { ...FOLLOWED, goals: 1, assists: 1 }], [90, { ...FOLLOWED, goals: 1, assists: 0 }]];
// The minutes the source gave to the eleven of three cup matches of July 2025: 8,307 to 23,707 each.
const IMPOSSIBLE = [[90, { ...FOLLOWED, goals: 1, assists: 0 }], [60, { ...FOLLOWED, goals: 0, assists: 0 }], [8307]];

test("GP1 a goal is divided by every minute and every match he has played", () => {
  const one = aggregateSeason(season(ONE_GOAL), "p_a");
  assert.deepEqual([one.matches, one.minutes, one.stats.goals], [15, 937, { sum: 1, count: 1, minutes: 12 }]);
  near(seasonMetric(one, "goals", "per90").value, 90 / 937, "per 90");
  near(seasonMetric(one, "goals", "perMatch").value, 1 / 15, "per match");
  assert.equal(seasonMetric(one, "goals").value, 1);
  // The same assist, given by another match.
  const pass = aggregateSeason(season([[90], [90, { assists: 1 }], [10]]), "p_a");
  near(seasonMetric(pass, "assists", "per90").value, 90 / 190, "assists per 90");
  near(seasonMetric(pass, "assists", "perMatch").value, 1 / 3, "assists per match");
  // Partly followed, he is not left alone either: 0.60 for 0.50.
  const mixed = aggregateSeason(season(MIXED), "p_a");
  near(seasonMetric(mixed, "goals", "per90").value, 0.5, "mixed");
  near(seasonMetric(mixed, "goals", "perMatch").value, 1 / 3, "mixed, per match");
  // The API's profile, which has no appearances, says the same.
  near(seasonMetric({ ...one, rows: [] }, "goals", "per90").value, 90 / 937, "the list's profile");
});

test("GP2 followed everywhere, or never named, he keeps what he had", () => {
  const all = aggregateSeason(season(EVERYWHERE), "p_a"), none = aggregateSeason(season([[90], [90]]), "p_a");
  assert.deepEqual(BASES.map((basis) => seasonMetric(all, "goals", basis)), [
    { value: 2, count: 2, minutes: 180 }, { value: 1, count: 2, minutes: 180 }, { value: 1, count: 2, minutes: 180 },
  ]);
  for (const basis of BASES) for (const key of ["goals", "assists"]) assert.deepEqual(seasonMetric(none, key, basis), { value: null, count: 0, minutes: 0 });
});

test("GP3 every other figure keeps the matches that gave it", () => {
  const mixed = aggregateSeason(season(MIXED), "p_a");
  for (const [key, value] of [["xg", 0.2], ["xa", 0.1], ["touches", 40]])
    for (const basis of BASES) assert.deepEqual(seasonMetric(mixed, key, basis), { value, count: 1, minutes: 90 }, `${key} ${basis}`);
});

test("GP6 how many matches gave the figure is still said, and still decides a rank", () => {
  const goals = (n) => season([[450, { ...FOLLOWED, goals: n, assists: 0 }], [450, { ...FOLLOWED, goals: 0, assists: 0 }]], `p_${n}`);
  const peers = Array.from({ length: 40 }, (_, n) => aggregateSeason(goals(n), `p_${n}`));
  const one = aggregateSeason(season(ONE_GOAL), "p_a"), cohorts = buildCohorts([...peers, one], 450);
  // Measured in one match of fifteen: out of the group he is compared with, and without a rank in it.
  assert.equal(cohorts.groups.get("O").distributions.goals.length, 40);
  const { count, minutes } = seasonMetric(one, "goals", "per90");
  assert.deepEqual([count, minutes], [1, 12]);
  assert.equal(rankMetric(one, "goals", cohorts).percentile, null);
  assert.equal(advancedMetric(one, "goals", cohorts), null);
  assert.equal(advancedMetric(peers[39], "goals", cohorts).rank, 1);
  // Minutes per goal or assist wait for both to be known in every match, as before.
  assert.equal(contributionRate(one), null);
});

test("GP7 « Fiabilité » and the duel start from the figure of the page", () => {
  for (const games of [ONE_GOAL, MIXED, EVERYWHERE]) {
    const profile = aggregateSeason(season(games), "p_a"), sample = sampleOf("goals", profile.rows), raw = seasonMetric(profile, "goals", "per90").value;
    assert.deepEqual([sample.sum, sample.matches], [profile.stats.goals.sum, profile.matches]);
    near(sample.exposure, profile.minutes / 90);
    const page = belief("goals", "O", sample), duel = belief("goals", "O", sampleOfTotals("goals", profile.stats, profile));
    near(page.raw, raw);
    near(duel.raw, raw);
    near(page.value, duel.value);
    // The road counts every match played, from the first, and ends on today's belief.
    const steps = path("goals", "O", profile.rows);
    assert.equal(steps.length, profile.matches);
    near(steps[0].play, games[0][0] / 90);
    near(steps.at(-1).value, page.value);
  }
  // Nobody named him: no figure, on the page nor in the duel. The figures of one match stay over that match.
  const none = aggregateSeason(season([[90], [90]]), "p_a"), mixed = aggregateSeason(season(MIXED), "p_a");
  assert.equal(sampleOf("goals", none.rows).matches, 0);
  assert.equal(path("goals", "O", none.rows).length, 0);
  assert.equal(sampleOfTotals("goals", none.stats, none).exposure, 0);
  assert.equal(sampleOf("touches", mixed.rows).matches, 1);
  near(sampleOfTotals("touches", mixed.stats, mixed).exposure, 1);
});

test("GP7 the card of the duel gives each player the belief of his page", async () => {
  const whole = ({ children }) => children, none = () => null;
  const { default: Duel } = await compile("components/DuelTruth.jsx", {
    "../i18n/tools.js": { useTools: () => ({ tl: (key) => key, ready: true }) },
    "../services/true-level.js": levels,
    "./PlayerTruth.jsx": { SHOWN: ["goals"], digitsOf: () => 6, nameOf: (key) => key },
    "./ToolView.jsx": { ToolFailed: none },
    "./analysis-kit.jsx": { Analysis: whole, Block: whole, Chart: none, Face: none, fmt: (v, digits) => v.toFixed(digits), percent: String },
    "./truth-styles.js": { truthStyles: "" },
  });
  const samples = [ONE_GOAL, MIXED].map((games, i) => ({ name: `P ${i}`, profile: { ...aggregateSeason(season(games), "p_a"), role: { group: "O" } } }));
  const html = renderToStaticMarkup(React.createElement(Duel, { samples }));
  // One goal each, in 937 minutes and in 180.
  assert.deepEqual([...html.matchAll(/<output>([^<]+)<\/output>/g)].map((m) => m[1]),
    [937 / 90, 2].map((exposure) => belief("goals", "O", { sum: 1, exposure }).value.toFixed(6)), html);
});

test("GP7 the award's panel divides as the page does", () => {
  const read = (games) => awardPlayerSummary(season(games), "p_a", "2026/2027");
  assert.deepEqual(read(ONE_GOAL).metric("goals"), { total: 1, minutes: 937, rate: 90 / 937 });
  assert.deepEqual(read(MIXED).metric("goals"), { total: 1, minutes: 180, rate: 0.5 });
  assert.deepEqual(read(MIXED).metric("touches"), { total: 40, minutes: 90, rate: 40 });
  assert.equal(read([[90], [90]]).metric("goals"), null);
  // A match whose figures are not reliable still counts for nothing.
  assert.deepEqual(read([[90, { goals: 1 }], [90], [90, { goals: 5, statsReliable: false }]]).metric("goals"), { total: 1, minutes: 180, rate: 0.5 });
});

/** The cells of the goals' line when two leagues of a season are compared, without the tags. */
async function contexts(first, second) {
  const { default: Compare } = await compile("components/PlayerContextCompare.jsx", {
    "next/link": { __esModule: true, default: ({ children }) => children },
    "../hooks/FootballContext.jsx": { useFootball: () => ({ data: { matches: [] }, href: () => "#" }) },
    "../services/player-profile.js": profiles,
    "../services/season-player.js": seasons,
    "../../../shared/named-figures.js": named,
    "../i18n/domain.js": domain,
    "./UI.jsx": { Skeleton: () => null },
    "./SelectPill.jsx": { __esModule: true, default: () => null },
    "./PlayerScoreContext.jsx": { __esModule: true, default: () => null },
  });
  const rows = [...season(first), ...season(second, "p_b", { leagueId: "l_2", league: "Coupe" }).map((row) => ({ ...row, playerId: "p_a" }))];
  const html = renderToStaticMarkup(React.createElement(Compare, { profile: { ...aggregateSeason(rows, "p_a"), role: { group: "O" } } }));
  return /<tr><th scope="row">Buts<\/th>(.*?)<\/tr>/.exec(html)?.[1].replace(/<[^>]+>/g, "|") ?? html;
}
test("GP7 the comparison of two contexts names the minutes it divides by", async () => {
  const goals = await contexts(EVERYWHERE, [[90], [80], [10, { goals: 1 }]]);
  assert.match(goals, /0,50/, goals);
  assert.match(goals, /1\/3 · 180 min/, goals);
  // Never named, he has no figure, over no minute.
  const none = await contexts(EVERYWHERE, [[90], [80], [10]]);
  assert.match(none, /—\|*0\/3 · 0 min/, none);
  assert.match(await contexts(EVERYWHERE, IMPOSSIBLE), /0,60.*2\/3 · 150 min/);
});

test("GP12 a season with more minutes than its matches can last keeps those of the matches that gave the number", async () => {
  const profile = aggregateSeason(season(IMPOSSIBLE), "p_a"), pass = aggregateSeason(season([[90, { assists: 1 }], [23707]]), "p_a");
  assert.deepEqual([profile.matches, profile.minutes], [3, 8457]);
  assert.deepEqual(BASES.map((basis) => seasonMetric(profile, "goals", basis)), [
    { value: 1, count: 2, minutes: 150 }, { value: 0.5, count: 2, minutes: 150 }, { value: 0.6, count: 2, minutes: 150 },
  ]);
  near(seasonMetric(pass, "assists", "per90").value, 1);
  // « Fiabilité », its road, the duel and the award's panel with it.
  const sample = sampleOf("goals", profile.rows);
  assert.deepEqual([sample.sum, sample.matches], [1, 2]);
  near(sample.exposure, 150 / 90);
  assert.equal(path("goals", "O", profile.rows).length, 2);
  near(sampleOfTotals("goals", profile.stats, profile).exposure, 150 / 90);
  assert.deepEqual(awardPlayerSummary(season(IMPOSSIBLE), "p_a", "2026/2027").metric("goals"), { total: 1, minutes: 150, rate: 0.6 });
  // Extra time in each of his matches is not too long.
  near(seasonMetric(aggregateSeason(season([[120], [120, { goals: 1 }]]), "p_a"), "goals", "per90").value, 0.375);
});

test("GP7 a goal in a match of unknown minutes does not make the others matches without a goal", () => {
  const rows = season([[90], [90], [90]]).concat({ ...season([[null, { goals: 1 }]], "p_z")[0], playerId: "p_a" });
  assert.deepEqual(sampleOf("goals", rows), { sum: 0, exposure: 0, matches: 0 });
  assert.equal(aggregateSeason(rows, "p_a").stats.goals, undefined);
});
