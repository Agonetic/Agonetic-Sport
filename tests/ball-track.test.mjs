// The ball on a match's Board (services/ball-track.js): legs between touches, on the Board's clock.
import assert from "node:assert/strict";
import test from "node:test";
import { ballAt, ballTrack, goalMoves, lastTouches, legAt, playOn, trailOf } from "../dashboard/frontend/src/services/ball-track.js";

const action = (seq, over) => ({ seq, kind: "pass", at: 60 * seq, period: 1, side: "home", name: "", x: 50, y: 50, chain: 1, ok: true, ...over });
const goal = { id: "9", kind: "goal", at: 4, side: "home", from: { x: 94.5, y: 34 }, to: { x: 105, y: 30 } };
const ACTIONS = [
  action(0, { player: "a", ex: 60, ey: 50 }),
  action(1, { player: "b", x: 60, y: 50, ex: 80, ey: 100 }),
  action(2, { player: "c", x: 85, y: 90, ex: 90, ey: 50 }),
  action(3, { player: "a", kind: "shot", id: "9", goal: true, x: 90, y: 50 }),
  action(4, { player: "z", side: "away", chain: 2, x: 50, y: 50, ex: 40, ey: 50 }),
  action(50, { seq: 5, player: "z", side: "away", chain: 2, period: 2, at: 2700, x: 10, y: 0 }),
];
const track = ballTrack(ACTIONS, [goal], 90.6);

test("the legs follow each other in time, and the ball never jumps inside a move", () => {
  for (const [i, leg] of track.legs.entries()) {
    if (!i) continue;
    assert.ok(leg.at > track.legs[i - 1].at, String(i));
    if (leg.chain === track.legs[i - 1].chain && leg.kind === "run") assert.deepEqual(leg.from, track.legs[i - 1].to);
  }
  assert.equal(ballTrack([], [], 90), null);
});

test("the shot is struck when the Board shows it, towards where it ended; the away side attacks to the left", () => {
  const shot = track.legs.find((leg) => leg.kind === "shot");
  assert.equal(shot.at, goal.at);
  assert.deepEqual(shot.to, { x: 105, y: 38 });
  const away = track.legs[track.starts[5]];
  assert.ok(Math.abs(away.from.x - 94.5) < 1e-9 && away.from.y === 0, "his right is at the top when he attacks to the left");
  assert.ok(away.at > 45, "the second half starts after the first");
});

test("an own goal starts where the preceding pass landed without a return to the passer", () => {
  const actions = [
    action(0, { side: "away", ex: 60, ey: 50 }),
    action(1, { side: "away", x: 60, ex: 94, ey: 50 }),
    action(2, { kind: "shot", chain: 2, id: "9", goal: true }),
  ];
  const { legs } = ballTrack(actions, [{ ...goal, ownGoal: true }], 90);
  assert.deepEqual(legs.map(leg => leg.kind), ["pass", "pass", "shot"]);
  assert.ok(Math.abs(legs[1].to.x - 6.3) < 1e-9);
  assert.deepEqual(legs[2].from, legs[1].to);
  assert.deepEqual(legs[2].to, { x: 0, y: 34 });
});

test("actions of the same second, and shots told in another order, keep the time going forward", () => {
  const same = Array.from({ length: 6 }, (_, i) => action(i, { at: 600, player: "a", ex: 51, ey: 50, ...(i > 3 && { kind: "shot", id: String(i) }) }));
  const { legs } = ballTrack(same, [{ ...goal, id: "4", at: 12 }, { ...goal, id: "5", at: 11 }], 90.6);
  for (let i = 1; i < legs.length; i++) assert.ok(legs[i].at > legs[i - 1].at);
});

test("the ball moves along its leg, and playing on lasts what the legs last", () => {
  assert.equal(legAt(track, -1), -1);
  assert.equal(ballAt(track, -1), null);
  const first = ballAt(track, track.legs[0].at);
  assert.deepEqual([first.x, first.y], [52.5, 34]);
  const total = track.legs.reduce((sum, leg) => sum + leg.ms, 0);
  let now = track.legs[0].at;
  for (let ms = 0; ms < total + 100; ms += 50) {
    const next = playOn(track, now, 50);
    assert.ok(next >= now);
    now = next;
  }
  assert.equal(now, track.end);
  assert.ok(Math.abs(playOn(track, 0, track.legs[0].ms) - track.legs[1].at) < 1e-9);
});

test("the last pass has time to reach its destination before the board stops in added time", () => {
  for (const minute of [91, 94]) {
    const end = 90.6;
    const last = action(4, { at: minute * 60, period: 2, x: 35, ex: 94, ey: 52 });
    const late = ballTrack([...ACTIONS.slice(0, 4), last], [goal], end);
    assert.ok(late.legs.at(-1).at < end);
    assert.equal(ballAt(late, end).x, 94 * 1.05);
    assert.equal(late.end, end);
  }
});

test("a player stands where he last touched the ball, or where the pass to him lands", () => {
  const during = lastTouches(track, track.starts[1]);
  assert.deepEqual(during.get("c"), track.legs[track.starts[1]].to);
  assert.equal(during.get("a"), track.legs[0].from);
  assert.equal(during.has("z"), false);
  assert.deepEqual(trailOf(track, track.starts[3]).map((leg) => leg.kind), ["pass", "pass", "run", "pass", "shot"]);
  assert.ok(trailOf(track, track.starts[4]).every((leg) => leg.side === "away"));
});

test("a goal's move: its legs from the first touch, its passes and its seconds; no own goal", () => {
  const finish = { id: "9", row: { goal: true }, steps: ACTIONS.slice(0, 4), end: ACTIONS[3] };
  const [move, ...rest] = goalMoves(track, [finish, { ...finish, row: { goal: true, ownGoal: true } }, { ...finish, row: {} }]);
  assert.equal(rest.length, 0);
  assert.deepEqual([move.passes, move.seconds, move.from, move.legs.length], [3, 180, track.legs[0].at, 5]);
});
