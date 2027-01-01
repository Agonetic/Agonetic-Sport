// The Scouting tab of a player (services/player-scouting.js): his shots in their match, and what an average finisher does.
import assert from "node:assert/strict";
import test from "node:test";
import {
  averageFinisher,
  finishingRun,
  passes,
  scoutingGames,
  teamShooters,
  totalsOf,
} from "../dashboard/frontend/src/services/player-scouting.js";

const shot = (id, over) => ({ id, teamId: "t", playerId: "p", playerName: "P", period: "first_half", minute: 10, x: 95, y: 34, xg: 0.2, isGoal: false, isOnTarget: false, situation: "RegularPlay", shotType: "left_foot", ...over });
const match = (id, date, shots, score = [1, 1]) => ({ id, date, home: { id: "t", score: score[0] }, away: { id: "o", score: score[1] }, shots });
const row = (matchId, minutes = 90) => ({ matchId, minutes, teamId: "t" });

test("his matches in order, each shot with the score of that moment; no shoot-out, no match he did not play", () => {
  const games = scoutingGames([
    match("m2", "2026-09-02", []),
    match("m1", "2026-09-01", [
      shot("4", { minute: 70, period: "second_half" }), shot("1", { minute: 5 }), shot("2", { minute: 20, teamId: "o", playerId: "x", isGoal: true }),
      shot("3", { minute: 30 }), shot("5", { minute: 60, period: "second_half", isGoal: true }), shot("9", { period: "penalty_shootout", isGoal: true }),
    ]),
    match("m3", "2026-09-03", []),
  ], [row("m1"), row("m2"), row("m3", 0)], "p");
  assert.deepEqual(games.map((g) => g.id), ["m1", "m2"]);
  const mine = games[0].shots.filter((s) => s.mine);
  assert.deepEqual(mine.map((s) => [s.id, s.lead]), [["1", 0], ["3", -1], ["5", -1], ["4", 0]]);
});

test("a score that the shots do not add up to: when it was reached is unknown", () => {
  const [game] = scoutingGames([match("m1", "2026-09-01", [shot("1", { isGoal: true })], [3, 0])], [row("m1")], "p");
  assert.equal(game.shots[0].lead, null);
});

test("an unknown half keeps the player's shot and its clock without counting shoot-outs", () => {
  const [game] = scoutingGames([match("m", "2030-01-01", [
    shot("a", { minute: 49, period: null }), shot("b", { minute: 48, period: "FirstHalf", minuteAdded: 3 }),
    shot("c", { period: "penalty_shootout" }), shot("d", { period: "Penalties" }),
  ], [0, 0])], [{ ...row("m"), shots: 2 }], "p");
  assert.equal(game.measured, true);
  assert.deepEqual(game.shots.map(s => [s.id, s.period, s.minuteAdded]), [["b", "FirstHalf", 3], ["a", null, undefined]]);
});

test("a shared extra period keeps event order when stoppage time overlaps the next half", () => {
  const [game] = scoutingGames([match("m", "2030-01-01", [
    shot("a", { minute: 107, period: "extra_time", isGoal: true }), shot("b", { minute: 106, period: "extra_time" }),
  ], [1, 0])], [row("m")], "p");
  assert.deepEqual(game.shots.map(s => [s.id, s.lead]), [["a", 0], ["b", 1]]);
});

test("an untimed first-half goal precedes second-half attempts, even if the feed delivers it last", () => {
  const goal = shot("goal", { minute: null, isGoal: true, xg: 0.35 });
  const miss = shot("miss", { period: "second_half", minute: 60, xg: 0.27 });
  for (const shots of [[goal, miss], [miss, goal]]) {
    const [game] = scoutingGames([match("m", "2030-01-01", shots, [1, 0])], [{ ...row("m"), shots: 2, goals: 1 }], "p");
    assert.equal(game.measured, true);
    assert.deepEqual(game.shots.map(s => [s.id, s.lead]), [["goal", 0], ["miss", 1]]);
    assert.equal(totalsOf(game.shots.filter(passes("ahead"))).xg, 0.27);
  }
});

test("only shots whose score depends on the missing clock lose their lead", () => {
  const goal = shot("goal", { minute: null, isGoal: true, teamId: "o", playerId: "x", period: "SecondHalf" });
  const shots = [shot("early"), goal, shot("late", { minute: 60, period: "second_half" })];
  const replay = () => scoutingGames([match("m", "2030-01-01", shots, [0, 1])], [row("m")], "p")[0].shots.filter(s => s.mine);
  assert.deepEqual(replay().map(s => s.lead), [0, null]);
  goal.period = null;
  assert.deepEqual(replay().map(s => s.lead), [null, null]);
  goal.minute = 65;
  shots[2].minute = null;
  assert.deepEqual(replay().map(s => s.lead), [0, null]);
});

test("an unattributed penalty cannot turn evidence of an attempt into a measured zero", () => {
  const saved = shot("saved", { playerId: null, period: null, type: "saved", situation: "Penalty", isOnTarget: true, xg: 0.35, xgot: 0.42 });
  const appearance = { ...row("m"), shots: null, goals: 0, npxg: 0 };
  const measure = stats => scoutingGames([match("m", "2030-01-01", [saved], [0, 0])], [{ ...appearance, ...stats }], "p")[0];
  for (const stats of [{ shotsOnTarget: 1 }, { xg: 0.35 }, { xgot: 0.42 }]) {
    const game = measure(stats);
    assert.equal(game.measured, false);
    assert.equal(game.shots[0].mine, false);
  }
  saved.playerId = "p";
  assert.equal(measure({ xg: 0.35, shotsOnTarget: 1 }).measured, true);
});

test("a known off-target attempt cannot account for an unnamed penalty on target", () => {
  const miss = shot("miss", { minute: 18, xg: 0.1, isOnTarget: false });
  for (const isGoal of [true, false]) {
    const penalty = shot("pen", { minute: 85, period: "second_half", playerId: null, xg: 0.76, isOnTarget: true, isGoal, situation: "Penalty" });
    const stats = { ...row("m"), shots: null, goals: isGoal ? null : 0, shotsOnTarget: 1, npxg: 0.1, xg: 0.86, xgot: 0.42 };
    const read = (first, last) => scoutingGames([match("m", "2030-01-01", [first, last], [+isGoal, 0])], [stats], "p")[0];
    assert.equal(read(miss, penalty).measured, false);
    assert.equal(read(miss, { ...penalty, playerId: "p" }).measured, true);
    assert.equal(read({ ...miss, isOnTarget: null }, penalty).measured, true);
  }
});

test("an unplaced shot cannot reverse known periods around it", () => {
  const [game] = scoutingGames([match("m", "2030-01-01", [
    shot("late", { minute: 60, period: "second_half" }),
    shot("unknown", { minute: null, period: null }),
    shot("early", { minute: null, isGoal: true }),
  ], [1, 0])], [row("m")], "p");
  assert.deepEqual(game.shots.map(s => [s.id, s.lead]), [["early", 0], ["late", 1], ["unknown", null]]);
});

test("an unattributed chance is not a measured zero when the appearance proves an attempt", () => {
  const game = match("m", "2030-01-01", [shot("a", { playerId: null, isGoal: true })], [1, 0]);
  const measured = changes => scoutingGames([game], [{ ...row("m"), ...changes }], "p")[0].measured;
  assert.equal(measured({ goals: 1 }), false);
  assert.equal(measured({ npxg: 0.1 }), false);
  assert.equal(measured({ shots: 0, goals: 0, npxg: 0 }), true);
});

test("equal finishing totals select the same probability tail in either shot order", () => {
  const chances = [...some(1, 1, 0.73), ...some(9, 0, 0.03)];
  for (const shots of [chances, [...chances].reverse()]) {
    assert.equal(averageFinisher(shots).above, true);
    assert.equal(Math.round(100 * averageFinisher(shots).share), 79);
    assert.equal(finishingRun(shots).at(-1).value, 0);
    assert.equal(totalsOf(shots).xg, 1);
  }
});

test("every filter but its own leaves the penalties out", () => {
  const penalty = { situation: "penalty", body: "left", zone: "box", lead: 0 };
  for (const key of ["all", "left", "box", "level"]) assert.equal(passes(key)(penalty), false, key);
  assert.equal(passes("penalty")(penalty), true);
});

const some = (count, goals, xg = 0.1) => Array.from({ length: count }, (_, i) => ({ goal: i < goals, xg, framed: i < goals }));

test("an average finisher: how often he does as well from the same shots, or as badly", () => {
  assert.equal(averageFinisher(some(9, 3)), null, "too few shots");
  const good = averageFinisher(some(10, 1, 0.1)), bad = averageFinisher(some(10, 0, 0.1));
  assert.ok(good.above && Math.abs(good.share - (1 - 0.9 ** 10)) < 1e-9);
  assert.ok(!bad.above && Math.abs(bad.share - 0.9 ** 10) < 1e-9);
});

test("goals minus xG, shot after shot, inside the band of eight average finishers in ten", () => {
  const run = finishingRun(some(20, 2, 0.1));
  assert.equal(run.length, 21);
  assert.ok(Math.abs(run.at(-1).value) < 1e-9);
  for (const point of run) assert.ok(point.low <= point.high);
  assert.deepEqual(finishingRun([]), [{ value: 0, low: 0, high: 0 }]);
});

test("his team's shooters, the most xG first, penalties left out", () => {
  const by = (playerId, xg, over) => ({ team: true, playerId, playerName: playerId, mine: playerId === "p", xg, ...over });
  const rows = teamShooters([{ shots: [by("p", 0.1), by("q", 0.5), by("p", 0.76, { situation: "penalty" }), by("z", 0.9, { team: false })] }]);
  assert.deepEqual(rows.map((r) => [r.id, r.shots, r.mine]), [["q", 1, false], ["p", 1, true]]);
  assert.deepEqual(totalsOf([]), { shots: 0, goals: 0, xg: 0, each: null, framed: 0 });
});

test("unlinked names count for the team without awarding one profile everybody's chances", () => {
  const games = scoutingGames([
    match("m1", "2026-09-01", [
      shot("1", { playerId: null, playerName: "J. A", xg: 0.1 }),
      shot("2", { playerId: null, playerName: "K. B", xg: 0.3, isGoal: true }),
      shot("3", { playerId: "", playerName: "P", xg: 0.1 }),
      shot("4", { playerId: undefined, playerName: "P", xg: 0.1 }),
      shot("5", { playerId: "p", playerName: "P", xg: 0.4 }),
    ], [1, 0]),
  ], [row("m1")], "p");
  const team = totalsOf(games.flatMap((game) => game.shots.filter((s) => s.team && passes("all")(s))));
  assert.deepEqual([team.shots, team.goals, team.xg], [5, 1, 1]);
  assert.deepEqual(teamShooters(games).map((p) => [p.id, p.name, p.shots, p.goals, p.xg]), [["p", "P", 1, 0, 0.4]]);
});
