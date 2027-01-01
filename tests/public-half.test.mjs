// The half of an answer that everyone reads (docs/COMPTES_SITE.md section 16, F1 to F4): what the site shows without the
// plan, the same from an API that already keeps the rest and from one that still gives everything.
import assert from "node:assert/strict";
import test from "node:test";
import { publicForecast, publicProfile, publicProjection } from "../dashboard/frontend/src/services/public-half.js";
import { knockoutRows, matchForecastReading, projectionRows, seasonProjectionResource } from "../dashboard/frontend/src/services/forecasts.js";
import { nationsProjectionRows } from "../dashboard/frontend/src/services/nations-projection.js";
import { seasonBoard, leagueColumns } from "../dashboard/frontend/src/services/season-board.js";

const FULL = { home: 0.5, draw: 0.3, away: 0.2, homeGoals: 1.6, awayGoals: 0.9, score: [1, 0], grid: [[0.1, 0.1], [0.2, 0.6]] };

test("F1 a match's public forecast holds its three chances, and nothing that gives the score", () => {
  const answer = { match: "m1", forecast: FULL, form: true, lineups: { home: { deviation: 0 }, away: { deviation: 1 }, forecast: { ...FULL, home: 0.6 } } };
  const half = publicForecast({ ...answer, neutral: true, rho: -0.13 });
  assert.equal(half.neutral, true);
  assert.ok(!("rho" in half));
  assert.deepEqual(half.forecast, { home: 0.5, draw: 0.3, away: 0.2 });
  assert.deepEqual(half.lineups.forecast, { home: 0.6, draw: 0.3, away: 0.2 });
  assert.equal(half.form, true);
  assert.equal(matchForecastReading(half, "A", "B").forecast.score, undefined);
  assert.equal(answer.forecast.score[0], 1, "the answer kept for the plan is left whole");
  assert.equal(publicForecast(null), null);
});

test("F2 a projection's public half: the points and the likeliest place, from either API", () => {
  const old = { format: "league", teams: [{ id: "a", points: 9, projectedPoints: 80, places: [0.2, 0.7, 0.1] }] };
  const now = { format: "league", teams: [{ id: "a", points: 9, projectedPoints: 80, place: 2 }] };
  assert.deepEqual(publicProjection(old).teams, now.teams);
  assert.deepEqual(publicProjection(now).teams, now.teams);
  const [row] = projectionRows(publicProjection(old));
  assert.deepEqual([row.place, row.title, row.topFour, row.bottomThree, row.stages], [2, null, null, null, null]);
  assert.equal(publicProjection(null), null);
  assert.equal(publicProjection(undefined), undefined);
});

test("F3 the tables stand without the chances: a cup by strength, the nations by group and points", () => {
  const cup = publicProjection({ format: "knockout", teams: [
    { id: "a", name: "A", elo: 1500, stages: { r16: 1, win: 0.4 } }, { id: "b", name: "B", elo: 1700, stages: { r16: 1, win: 0.1 } }] });
  assert.deepEqual([knockoutRows(cup).rows.map((r) => r.id), knockoutRows(cup).rounds], [["b", "a"], []]);
  const nations = publicProjection({ format: "nations", teams: [
    { id: "x", name: "X", group: "B2", points: 9, stages: { p1: 1 } }, { id: "y", name: "Y", group: "B1", points: 1, stages: { p1: 0 } },
    { id: "z", name: "Z", group: "B1", points: 4, stages: { p1: 1 } }] });
  const read = nationsProjectionRows(nations, "B");
  assert.deepEqual([read.rows.map((r) => r.id), read.columns], [["z", "y", "x"], []]);
});

test("F4 the league's table keeps its column, with the likeliest place", () => {
  const official = [{ id: "a", position: 1, points: 9, played: 3 }], matches = [];
  const projection = publicProjection({ teams: [{ id: "a", played: 3, points: 9, projectedPoints: 80, places: [1] }] });
  const [row] = seasonBoard({ matches, official, projection });
  assert.deepEqual([row.places, row.place], [null, 1]);
  assert.equal(leagueColumns(matches, official, projection).final, true);
});

test("F5 the main figures of a player's season stay, the others are the plan's", () => {
  const profile = { id: "p", minutes: 900, stats: { goals: 5, xg: 4.1, recoveries: 60, npxg: 3.2, finishing: 0.9 } };
  assert.deepEqual(publicProfile(profile), { id: "p", minutes: 900, stats: { goals: 5, xg: 4.1, finishing: 0.9 } });
});

test("F6 the two halves of a projection are two reads, kept apart", () => {
  const [plain] = seasonProjectionResource("l1", "2026/2027"), [full] = seasonProjectionResource("l1", "2026/2027", "full");
  assert.notEqual(plain, full);
});
