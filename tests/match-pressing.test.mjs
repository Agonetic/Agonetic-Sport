import test from "node:test";
import assert from "node:assert/strict";
import {
  eventLens,
  pressStats,
  windowOf,
} from "../dashboard/frontend/src/services/match-lens.js";
import { matchPhases } from "../dashboard/frontend/src/services/match-phases.js";

const home = (events) =>
  pressStats(
    { actions: events.map((e) => ({ side: "home", period: 1, ...e })) },
    "home",
  );

test("each loss needs a later win by the same side in the same period", () => {
  const { rate } = home([
    { loss: true, seq: 1, at: 10 },
    { loss: true, seq: 2, at: 11 },
    { win: true, seq: 3, at: 16 }, // six seconds for the first, five for the second
    { loss: true, seq: 3, at: 16 }, // tied sequence
    { win: true, seq: 4, at: 17, side: "away" },
    { loss: true, seq: 5, at: 2800 },
    { win: true, seq: 8, at: 2700, period: 2 },
    { loss: true, seq: 6, at: 2701, period: 2 },
    { win: true, seq: 7, at: 2720, period: 2 },
  ]);
  assert.equal(rate, 40);
});

test("unsequenced losses count but cannot pair with a win", () => {
  const { rate } = home([
    { loss: true, seq: 5, at: 2 },
    { loss: true, at: 2 },
    { loss: true, seq: 1, at: 2 },
    { win: true, seq: 3, at: 3 },
  ]);
  assert.equal(rate, 100 / 3);
});

test("only the first high win starts a chain, with every shot in its original order", () => {
  const high = { win: true, x: 200 / 3, chain: 1 };
  const shot = { shot: {}, chain: 1 };
  const stats = home([
    { ...high, seq: 3, at: 10 },
    { ...high, seq: 1, at: 14 },
    { ...high, seq: 4, at: 10, chain: 2 },
    { ...high, seq: 5, at: 12, chain: 3 },
    { ...high, seq: 6, at: 13, chain: 4, x: 66 },
    { ...shot, seq: 3, at: 11, xg: 1 },
    { ...shot, seq: 7, at: 20, xg: 0.1 },
    { ...shot, seq: 8, at: 20, chain: 2, xg: 0.3 },
    { ...shot, seq: 9, at: 20, xg: 0.2 },
    { ...shot, seq: 10, at: 21, xg: 1 },
    { ...shot, seq: 11, at: 21, chain: 3, xg: null },
    { ...shot, seq: 12, at: 20, side: "away", xg: 1 },
  ]);
  assert.deepEqual(stats, {
    high: 3,
    finished: 3,
    xg: 0.1 + 0.2 + 0.3,
    rate: null,
  });
});

test("the selected score and time window keep own goals out of pressing shots", () => {
  const actions = [
    { kind: "loss", chain: 1, at: 50 },
    { kind: "tackle", chain: 2, at: 55 },
    { kind: "shot", chain: 2, at: 58, id: "own", goal: true },
    { kind: "loss", chain: 3, at: 59 },
    { kind: "recovery", chain: 4, at: 60 },
    { kind: "shot", chain: 4, at: 70, id: "attempt", goal: false },
  ].map((e, seq) => ({
    side: "home",
    period: 1,
    x: 80,
    y: 50,
    ok: true,
    name: "Player",
    seq,
    ...e,
  }));
  const rows = [
    {
      side: "home",
      id: "own",
      goal: true,
      score: "0–1",
      ownGoal: true,
      shotXg: 0.9,
    },
    { side: "home", id: "attempt", goal: false, shotXg: 0.2 },
  ];
  const lens = eventLens(matchPhases({ actions }, rows));
  const stats = (mode) =>
    pressStats(windowOf(lens, { mode, lo: 0, hi: 1 }), "home");
  assert.deepEqual(stats("all"), { high: 2, finished: 1, xg: 0.2, rate: 100 });
  assert.deepEqual(stats("draw"), { high: 1, finished: 0, xg: 0, rate: 100 });
  assert.deepEqual(stats("away"), { high: 1, finished: 1, xg: 0.2, rate: 100 });
  assert.deepEqual(stats("custom"), { high: 1, finished: 0, xg: 0, rate: 50 });
  assert.deepEqual(stats("second"), {
    high: 0,
    finished: 0,
    xg: 0,
    rate: null,
  });
});

test("pressing does not rescan the timeline for each loss or high regain", () => {
  let reads = 0;
  const actions = Array.from({ length: 600 }, (_, seq) => ({
    side: "home",
    period: 1,
    at: seq * 6,
    win: seq % 3 === 0,
    loss: seq % 3 === 2,
    x: 80,
    xg: 0.125,
    get seq() {
      reads++;
      return seq;
    },
    get chain() {
      reads++;
      return Math.floor(seq / 3);
    },
    get shot() {
      reads++;
      return seq % 3 === 1;
    },
  }));
  assert.deepEqual(pressStats({ actions }, "home"), {
    high: 200,
    finished: 200,
    xg: 25,
    rate: 0,
  });
  assert.ok(reads < actions.length * 30, `${reads} event field reads`);
});
