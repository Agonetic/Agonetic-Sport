// « Pépites » (docs/FAILURE_MODES_TOOLS.md, FD-1 to FD-4), written before the code.
import test from "node:test";
import assert from "node:assert/strict";
import { PROFILES, rate } from "../dashboard/frontend/src/services/finds.js";
import { LEVELS } from "../dashboard/frontend/src/services/true-level.js";

const player = (id, minutes, per90) => ({ id, name: id, role: { group: "O" }, minutes, stats: Object.fromEntries(Object.entries(per90).map(([k, v]) => [k, { sum: (v * minutes) / 90, count: Math.ceil(minutes / 90), minutes }])) });

test("FD-1 a substitute's great half-hour does not beat a proven season", () => {
  const keys = ["shots"], hot = player("hot", 60, { shots: 9 }), proven = player("proven", 2400, { shots: 4 });
  const [first, second] = rate([hot, proven], keys, "O");
  assert.equal(first.player.id, "proven");
  assert.ok(first.chance > 0.8 && second.chance < first.chance);
  assert.ok(second.raw > first.raw);
});

test("FD-3 a profile joins its measures on one scale", () => {
  const both = player("both", 1800, { shots: 4, touchesBox: 8 }), one = player("one", 1800, { shots: 6, touchesBox: 1 });
  const [first] = rate([one, both], ["shots", "touchesBox"], "O");
  assert.equal(first.player.id, "both");
  for (const [, keys] of Object.entries(PROFILES.O)) for (const key of keys) assert.ok(LEVELS[key], key);
});

test("FD-4 a player without the measure is left out of it", () => {
  const list = rate([player("none", 900, { shots: 3 }), player("ok", 900, { tackles: 2 })], ["tackles"], "O");
  assert.deepEqual(list.map((r) => r.player.id), ["ok"]);
});

test("FD-2 the cone of a whole profile narrows too, and is tighter than that of one measure", async () => {
  const { cone } = await import("../dashboard/frontend/src/services/finds.js");
  assert.ok(cone(["shots", "touchesBox", "xg"], "O", 300) > cone(["shots", "touchesBox", "xg"], "O", 2000));
  assert.ok(cone(["shots", "shots"], "O", 900) < cone(["shots"], "O", 900));
  assert.ok(Number.isFinite(cone(["passAccuracy", "duelRate"], "M", 900)));
});

test("the list and the player's matches agree on paired successes after packing", async () => {
  const { aggregateSeason } = await import("../dashboard/frontend/src/services/season-player.js");
  const { pack, unpack } = await import("../dashboard/frontend/src/services/finds-list.js");
  const id = "p_player";
  const profile = aggregateSeason([
    { playerId: id, matchId: "a", minutes: 90, passesAccurate: 40, passesAttempted: 50, duelsWon: 3, duelsLost: 2 },
    { playerId: id, matchId: "b", minutes: 90, passesAccurate: 48, duelsWon: 6, duelsLost: null },
  ], id);
  const packed = pack([{ profile }], "M");
  const keys = ["passAccuracy", "duelRate"];
  for (const players of [[profile], unpack(JSON.parse(JSON.stringify(packed)))]) {
    const [row] = rate(players, keys, "M");
    assert.deepEqual(row.parts.map(({ shown }) => shown), [80, 60]);
    for (const part of row.parts) assert.ok(part.believed <= 100);
  }
  // Old snapshots only carry the two totals. Equal partial counts can still name different games.
  const legacy = { keys: ["passesAccurate", "passesAttempted"], players: [[id, "P", null, null, 180, 2, [[30, 90, 1], [50, 90, 1]]]] };
  assert.deepEqual(rate(unpack(legacy), ["passAccuracy"], "M"), []);
  legacy.players[0][6] = [30, 50];
  assert.equal(rate(unpack(legacy), ["passAccuracy"], "M")[0].parts[0].shown, 60);
});
