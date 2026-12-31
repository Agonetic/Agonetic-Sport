import test from "node:test";
import assert from "node:assert/strict";
import { changesOf } from "../src/alert-story.mjs";

const LEAGUE = "l_1";
const match = (day, over = {}) => ({ date: `2026-10-${String(day).padStart(2, "0")}`, leagueId: LEAGUE, minutes: 90, grade: 50, goals: 0, assists: 0, shots: 1, chancesCreated: 1, interceptions: 1, tackles: 1, dribbles: 0, duelsWon: 4, duelsLost: 4, passesAccurate: 30, passesAttempted: 40, ...over });
/** Ten matches: five as `before` says, five as `last` does. */
const ten = (before, last) => Array.from({ length: 10 }, (_, i) => match(i + 1, i < 5 ? before : last));

test("the story: nothing moved, nothing is said", () => assert.deepEqual(changesOf(ten({}, {}), LEAGUE), []));

test("the story: goals and assists count together, a share is of what he tried", () => {
  assert.deepEqual(changesOf(ten({}, { goals: 1, duelsWon: 6, duelsLost: 2 }), LEAGUE), [
    { key: "duels", unit: "percent", before: 50, last: 75 },
    { key: "goalsAndAssists", unit: "count", before: 0, last: 5 },
  ]);
});

test("the story: two changes at most, the largest first", () => {
  const all = changesOf(ten({}, { goals: 2, chancesCreated: 6, shots: 5, dribbles: 4 }), LEAGUE);
  assert.deepEqual(all.map(({ key }) => key), ["chances", "goalsAndAssists"]);
});

test("the story: more minutes alone are no change", () => assert.deepEqual(changesOf(ten({ minutes: 30, interceptions: 1, tackles: 1 }, { interceptions: 3, tackles: 3 }), LEAGUE), []));

test("the story: a few duels make no share", () => assert.deepEqual(changesOf(ten({ duelsWon: 0, duelsLost: 1 }, { duelsWon: 1, duelsLost: 0 }), LEAGUE), []));

test("the story: the ten matches of his grade alone, in any order", () => {
  const all = ten({}, { duelsWon: 6, duelsLost: 2 });
  const others = [match(20, { leagueId: "l_2", duelsWon: 0, duelsLost: 30 }), match(21, { minutes: 12, duelsWon: 0, duelsLost: 30 }), match(22, { grade: undefined, duelsWon: 0, duelsLost: 30 })];
  assert.deepEqual(changesOf([...others, ...all].reverse(), LEAGUE), changesOf(all, LEAGUE));
  assert.equal(changesOf(all, LEAGUE)[0].last, 75);
});

test("the story: fewer than ten matches, or a figure missing, and that change is not told", () => {
  assert.deepEqual(changesOf(ten({}, { goals: 1 }).slice(1), LEAGUE), []);
  assert.deepEqual(changesOf(ten({ duelsWon: undefined }, { duelsWon: 8, duelsLost: 0 }), LEAGUE), []);
});
