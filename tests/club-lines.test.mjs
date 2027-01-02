// A club's profile on /clubs: one line per side of the game, its rank among its league and where each club stands.
//  CL-1 fewer chances conceded is better: the best defence is first, at the right end of its line.
//  CL-2 a club without the figure is neither ranked nor counted; the club read without it has no line.
//  CL-3 two clubs on the same figure share their rank, and a league where all are equal draws no false gap.
import test from "node:test";
import assert from "node:assert/strict";
import { clubLines } from "../dashboard/frontend/src/services/club-lines.js";

const club = (id, xg, xga, extra) => ({ id, name: id, values: { xg, xga, fieldTilt: 50, xgSet: 0.3, ...extra } });
const line = (lines, key) => lines.find((l) => l.key === key);

test("CL-1 the best is first and at the right end, whichever way the figure goes", () => {
  const all = [club("a", 2.4, 1.4), club("b", 1.2, 0.8), club("c", 1.8, 2)];
  const lines = clubLines(all[0], all);
  assert.deepEqual([line(lines, "xg").rank, line(lines, "xg").total], [1, 3]);
  assert.deepEqual(line(lines, "xg").clubs.map((c) => [c.id, +c.at.toFixed(2)]), [["a", 1], ["b", 0], ["c", 0.5]]);
  assert.equal(line(lines, "xga").rank, 2);
  assert.deepEqual(line(lines, "xga").clubs.map((c) => [c.id, +c.at.toFixed(2)]), [["a", 0.5], ["b", 1], ["c", 0]]);
});

test("CL-2 a missing figure is not ranked last", () => {
  const all = [club("a", 1.5, 1), club("b", null, 1.2), club("c", 1.1, 1.4, { xgSet: null })];
  assert.equal(line(clubLines(all[0], all), "xg").total, 2);
  assert.equal(line(clubLines(all[1], all), "xg"), undefined);
  assert.equal(line(clubLines(all[2], all), "xgSet"), undefined);
  assert.deepEqual(clubLines({ id: "d", name: "d", values: {} }, all), []);
});

test("CL-3 level clubs share their rank, in the middle when all are level", () => {
  const all = [club("a", 1.5, 1), club("b", 1.5, 1.2), club("c", 1.1, 1.4)];
  assert.deepEqual(all.map((c) => line(clubLines(c, all), "xg").rank), [1, 1, 3]);
  assert.deepEqual(line(clubLines(all[0], all), "fieldTilt").clubs.map((c) => c.at), [0.5, 0.5, 0.5]);
});
