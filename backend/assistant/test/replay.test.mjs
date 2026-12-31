// The rest of a season played again (src/tools/replay.mjs), against what is known without it: the site's own replays and
// the exact chances of one match. Failure modes: FAILURE_MODES.md, section 9.
import { test } from "node:test";
import assert from "node:assert/strict";
import { outcomeOf, outlook } from "../../../dashboard/frontend/src/services/analysis-models.js";
import { generator } from "../../../dashboard/frontend/src/services/analysis-models.js";
import { replaySeason, RUNS, scoreGiven } from "../src/tools/replay.mjs";
import { moved } from "../src/tools/scenarios.mjs";
import { CLUBS, MATCHES, startOf } from "./fixtures/season.mjs";

const start = startOf();
const near = (a, b, gap, what) => assert.ok(Math.abs(a - b) <= gap, `${what}: ${a} is not ${b} within ${gap}`);
const [AUE, , , , , FULDA] = CLUBS.map((c) => c.id);
const comingOf = (id) => start.coming.filter(({ match: m }) => [m.home.id, m.away.id].includes(id)).map(({ match }) => match);
const wins = (id, matches) => new Map(matches.map((m) => [m.id, m.home.id === id ? "home" : "away"]));

test("X1: without a question, before and after are the same, and the site's own replays agree", () => {
  const { before, after } = replaySeason(start);
  assert.deepEqual(before, after);
  const matches = MATCHES.map((m) => ({ id: m.id, status: m.status, rates: m.rates, home: { id: m.home_team.id, score: m.score_home }, away: { id: m.away_team.id, score: m.score_away } }));
  for (const { id, name } of CLUBS) {
    const site = outlook(matches, { club: id, runs: RUNS });
    near(before.get(id).points, site.points, 0.15, name);
    site.places.forEach((share, place) => near(before.get(id).places[place], share, 0.025, `${name}, place ${place + 1}`));
    near(before.get(id).places.reduce((a, b) => a + b, 0), 1, 1e-9, name);
  }
});

test("X2: a score drawn for a result has that result, as often as the goals make it", () => {
  const rates = [1.7, 0.9],
    random = generator(3),
    runs = 20_000;
  const law = (rate, k) => (Math.exp(-rate) * rate ** k) / [1, 1, 2, 6, 24, 120, 720][k];
  for (const [result, holds] of [["home", (h, a) => h > a], ["draw", (h, a) => h === a], ["away", (h, a) => h < a]]) {
    const seen = new Map();
    for (let i = 0; i < runs; i++) {
      const score = scoreGiven(result, rates, random(), random());
      assert.ok(holds(...score), `${result}: ${score}`);
      seen.set(String(score), (seen.get(String(score)) ?? 0) + 1);
    }
    const total = outcomeOf(rates)[result];
    for (let h = 0; h < 4; h++)
      for (let a = 0; a < 4; a++) if (holds(h, a)) near((seen.get(`${h},${a}`) ?? 0) / runs, (law(rates[0], h) * law(rates[1], a)) / total, 0.01, `${result} ${h}-${a}`);
  }
  // At the ends of the draw, and for a side that hardly scores.
  for (const u of [0, 1 - 1e-12]) for (const v of [0, 1 - 1e-12]) for (const pair of [[0.01, 4], [4, 0.01], [1.3, 1.3]]) {
    const [h, a] = scoreGiven("home", pair, u, v);
    assert.ok(h > a, `${pair} ${u} ${v}: ${h}-${a}`);
    const [x, y] = scoreGiven("draw", pair, u, v);
    assert.equal(x, y);
  }
});

test("X3: a result imposed is worth what the match did not already promise, and its loser pays", () => {
  const [match] = comingOf(FULDA);
  const { before, after } = replaySeason(start, { results: wins(FULDA, [match]) });
  const odds = outcomeOf([match.rates.home, match.rates.away]);
  const isHome = match.home.id === FULDA;
  const promised = 3 * odds[isHome ? "home" : "away"] + odds.draw;
  near(after.get(FULDA).points - before.get(FULDA).points, 3 - promised, 0.06, "the winner");
  const loser = isHome ? match.away.id : match.home.id;
  near(after.get(loser).points - before.get(loser).points, -(3 * odds[isHome ? "away" : "home"] + odds.draw), 0.06, "the loser");
  for (const { id } of CLUBS) if (![FULDA, loser].includes(id)) assert.equal(after.get(id).points, before.get(id).points);
});

test("X3: every match imposed leaves nothing to chance but the goals", () => {
  const { after } = replaySeason(start, { runs: 200, results: wins(FULDA, comingOf(FULDA)) });
  const i = start.index.get(FULDA);
  assert.equal(after.get(FULDA).points, start.points[i] + 3 * start.left[i]);
});

test("a club far below zero in goal difference keeps its points", () => {
  const poor = { ...start, margin: start.margin.map((m, i) => (i === start.index.get(FULDA) ? -90 : m)) };
  const { before } = replaySeason(poor, { runs: 500 }),
    { before: usual } = replaySeason(start, { runs: 500 });
  assert.equal(before.get(FULDA).points, usual.get(FULDA).points);
});

test("X6: a level gained helps, one lost hurts, and a club out of the league changes nothing", () => {
  const points = (levels) => {
    const { before, after } = replaySeason(start, { levels });
    return after.get(AUE).points - before.get(AUE).points;
  };
  const up = points(new Map([[AUE, 40]]));
  assert.ok(up > 0.1 && up < 1.5, String(up));
  near(points(new Map([[AUE, -40]])), -up, 0.15, "as much down as up");
  assert.equal(points(new Map([["t_nobody", 400]])), 0);
});

test("X4: a published chance moves with the replays, and never leaves 0 to 100 %", () => {
  assert.equal(moved(0.12, 0.13, 0.13), 0.12);
  assert.equal(moved(0.12, 0.13, 0), 0);
  assert.equal(moved(0.12, 0.13, 1), 1);
  near(moved(0.5, 0.5, 0.6), 0.6, 1e-9, "the same chances before");
  assert.ok(moved(0.002, 0.004, 0.001) > 0 && moved(0.002, 0.004, 0.001) < 0.002);
  assert.ok(moved(0, 0.001, 0.02) > 0 && moved(0, 0.001, 0.02) < 0.02);
  assert.ok(moved(1, 0.999, 0.9) < 1);
});
