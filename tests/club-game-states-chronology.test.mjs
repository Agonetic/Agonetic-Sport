// The club's game states need each goal's minute (VI-22, handoff of the VI-23 calculation audit).
// Written before the change to services/club-game-states.js. Expected behaviour:
//
// - A goal without a minute does not count as minute 0: its match has no known chronology, so it
//   is left out of every count (time leading, first goal, comebacks, halves), like a timeline that
//   does not give the final score.
// - Without any match of known chronology, the time spent leading, level or behind is unknown
//   (null), not 0 % each.
// - A goal after the 90th minute without the source's period may be stoppage time or extra time:
//   its match keeps its chronology but leaves the halves (halfMatches counts those kept).
// - Matches whose every goal has its half keep the halves exactly as before.
import assert from "node:assert/strict";
import test from "node:test";
import { gameStates } from "../dashboard/frontend/src/services/club-game-states.js";

const CLUB = "t_club", OTHER = "t_other";
const goal = (minute, mine, extra = {}) => ({ isGoal: true, minute, teamId: mine ? CLUB : OTHER, ...extra });
const row = (gf, ga, shots) => ({ gf, ga, points: gf > ga ? 3 : gf === ga ? 1 : 0, result: gf > ga ? "V" : gf === ga ? "N" : "D", match: { shots } });

test("the source orders goals in overlapping extra-time halves, with or without a shot feed", () => {
  const goals = [goal(107, true, {period:"extra_time"}), goal(106, false, {period:"extra_time"})];
  for (const match of [{ shots:goals }, { goals }]) {
    const states = gameStates([{...row(1,1,[]), match}], CLUB);
    assert.deepEqual([states.scoredFirst.matches, states.pointsDropped, states.pointsFromBehind], [1,2,0]);
    assert.equal(states.minutes.lead + states.minutes.level + states.minutes.behind,120);
  }
});

test("a missed extra-time attempt extends a level game, a shoot-out alone does not", () => {
  const shots = [goal(30,true), goal(70,false), goal(120,true,{period:"Penalties"}), goal(120,false,{period:"penalty_shootout"})];
  const during = (extra) => gameStates([row(1,1,[...shots,extra])],CLUB).minutes;
  assert.deepEqual(during({minute:110,period:"extra_time"}), {lead:40,level:80,behind:0});
  assert.deepEqual(during({minute:92,period:"SecondHalf"}), {lead:40,level:53,behind:0});
});

test("the first extra half ends at 105 on the time-leading chart", () => {
  const times = (minute, minuteAdded) => gameStates([row(1,0,[goal(minute,true,{minuteAdded,period:"ExtraFirstHalf"})])],CLUB).minutes;
  assert.deepEqual(times(107, null), {lead:15,level:105,behind:0});
  assert.deepEqual(times(105, 2), times(107, 2));
});

test("the two clock encodings of a 120+2 winner have one duration", () => {
  const times = minute => gameStates([row(1,0,[goal(minute,true,{minuteAdded:2,period:"extra_time"})])],CLUB).minutes;
  assert.deepEqual(times(122), times(120));
});

test("a goal without a minute leaves its match out of every count", () => {
  const states = gameStates([
    // 1-0 at minute 20: known.
    row(1, 0, [goal(20, true)]),
    // 1-1, the club's goal has no minute: who scored first is unknown.
    row(1, 1, [goal(null, true), goal(70, false)]),
  ], CLUB);
  assert.equal(states.matches, 1);
  assert.equal(states.halfMatches, 1);
  assert.deepEqual([states.scoredFirst.matches, states.concededFirst.matches], [1, 0]);
  assert.equal(states.pointsFromBehind, 0);
  // 20 minutes level, then 73 leading (to minute 93).
  assert.deepEqual(states.minutes, { lead: 73, level: 20, behind: 0 });
  assert.deepEqual(states.halves, { first: { gf: 1, ga: 0 }, second: { gf: 0, ga: 0 }, halfTimePoints: 3, points: 3 });
});

test("no match of known chronology: the time in each state is unknown", () => {
  const states = gameStates([row(1, 0, [goal(undefined, true)])], CLUB);
  assert.equal(states.matches, 0);
  assert.equal(states.minutes, null);
  assert.equal(states.halfMatches, 0);
});

test("a goal after the 90th minute without its period leaves the halves only", () => {
  const states = gameStates([
    row(1, 0, [goal(30, true)]),
    // 0-0 at the break, 1-0 at minute 95: stoppage time or extra time, the source does not say.
    row(1, 0, [goal(95, true)]),
  ], CLUB);
  assert.equal(states.matches, 2);
  assert.equal(states.scoredFirst.matches, 2);
  assert.equal(states.halfMatches, 1);
  assert.deepEqual(states.halves, { first: { gf: 1, ga: 0 }, second: { gf: 0, ga: 0 }, halfTimePoints: 3, points: 3 });
  assert.notEqual(states.minutes, null);
});
