// The Passing view of a player's Scouting tab: what the read's rows become (services/player-passes.js).
import assert from "node:assert/strict";
import test from "node:test";
import {
  PASS_FILTERS,
  PASS_GROUPS,
  passNear,
  passRose,
  passRoutes,
  passTotals,
  passZones,
  passesByMatch,
} from "../dashboard/frontend/src/services/player-passes.js";

const read = (...rows) => ({ matches: [{ id: "m_aaaaa1", passes: rows }] });
const one = (...row) => passesByMatch(read(row)).get("m_aaaaa1")[0];

test("a pass is placed in metres, his attack to the right and his left at the top", () => {
  const pass = one(12, 50, 100, 100, 50, 1 + 2 + 4);
  assert.deepEqual([pass.from, pass.to, pass.minute], [{ x: 52.5, y: 0 }, { x: 105, y: 34 }, 12]);
  assert.deepEqual([pass.done, pass.key, pass.assist, pass.cross], [true, true, true, false]);
  assert.equal(passesByMatch(null).size, 0);
});

test("progressive: 30 m closer in his own half, 15 across the halves, 10 in the other half, in open play", () => {
  const along = (x, ex, marks = 1) => one(1, x / 1.05, 50, ex / 1.05, 50, marks).progressive;
  assert.deepEqual([along(10, 39), along(10, 41)], [false, true]);
  assert.deepEqual([along(45, 59), along(45, 61)], [false, true]);
  assert.deepEqual([along(60, 69), along(60, 71)], [false, true]);
  assert.equal(along(60, 71, 0), true, "a missed one is tried too: its line says how many came off");
  assert.equal(along(60, 71, 1 + 128), false, "a free kick");
  assert.equal(along(60, 71, 1 + 256), false, "a throw-in");
});

test("a cross and a throw-in are not among the passes; a cross still reaches the area", () => {
  const cross = one(5, 90, 5, 95, 50, 1 + 8), thrown = one(5, 60, 0, 70, 10, 1 + 256);
  assert.deepEqual([PASS_FILTERS.all(cross), PASS_FILTERS.cross(cross), PASS_FILTERS.area(cross)], [false, true, true]);
  assert.ok(!Object.values(PASS_FILTERS).some((filter) => filter(thrown)));
  assert.deepEqual(PASS_GROUPS.flat().sort(), Object.keys(PASS_FILTERS).sort());
});

test("totals, directions and zones add up to the passes", () => {
  const passes = passesByMatch(read([1, 50, 50, 70, 50, 1], [2, 50, 50, 50, 20, 1], [3, 50, 50, 30, 50, 0], [4, 99.9, 0, 100, 100, 1]))
    .get("m_aaaaa1");
  assert.deepEqual(passTotals(passes), { passes: 4, done: 3, share: 0.75, assists: 0 });
  assert.equal(passTotals([]).share, null);
  const rose = passRose(passes);
  assert.deepEqual([rose[0], rose[8]], [{ passes: 1, done: 1 }, { passes: 1, done: 0 }]);
  assert.equal(rose[4].passes, 1, "his right is a quarter turn clockwise");
  assert.equal(rose.reduce((sum, r) => sum + r.passes, 0), 4);
  for (const end of ["from", "to"])
    assert.ok(Math.abs(passZones(passes, end).reduce((a, b) => a + b, 0) - 1) < 1e-9);
  assert.ok(passZones([], "from").every((share) => share === 0));
});

test("the routes hold the passes of one zone to another, and leave the short ones out", () => {
  const same = Array.from({ length: 5 }, (_, i) => [i, 40, 50, 60, 80 + i, 1]);
  const routes = passRoutes(passesByMatch(read(...same, [9, 40, 50, 41, 51, 1], [9, 10, 10, 50, 50, 1])).get("m_aaaaa1"));
  assert.equal(routes.length, 1);
  assert.deepEqual([routes[0].passes, routes[0].done], [5, 5]);
});

test("the pointer finds the pass under it, and none far from all", () => {
  const passes = passesByMatch(read([1, 10, 50, 50, 50, 1], [2, 10, 10, 50, 10, 1])).get("m_aaaaa1");
  assert.equal(passNear(passes, { x: 30, y: 33 }), passes[0]);
  assert.equal(passNear(passes, { x: 30, y: 48 }), null);
});

test("the three progressive thresholds include exact gains on the provider grid", () => {
  for (const [x, y, ex, ey] of [[1, 41, 29.4, 50], [48.5, 50, 62.9, 45.5], [87, 40, 95, 50]]) {
    const eligible = (end, marks = 1) => PASS_FILTERS.progressive(one(5, x, y, end, ey, marks));
    assert.deepEqual([eligible(ex - 0.1), eligible(ex), eligible(ex + 0.1)], [false, true, true]);
    assert.deepEqual([eligible(ex, 129), eligible(ex, 257)], [false, false]);
  }
});

test("a six-metre average route qualifies in either order, a shorter one does not", () => {
  const count = (end, reverse) => {
    const rows = Array.from({ length: 7 }, (_, i) => [i, 12, 50, i === 6 ? end : 17.7, 50, 1]);
    return passRoutes(passesByMatch(read(...(reverse ? rows.reverse() : rows))).get("m_aaaaa1")).length;
  };
  for (const reversed of [false, true])
    assert.deepEqual([17.7, 17.8, 17.9].map(end => count(end, reversed)), [0, 1, 1]);
});
