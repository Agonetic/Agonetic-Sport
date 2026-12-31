import assert from "node:assert/strict";
import test from "node:test";
import { packPartition } from "../backend/api/src/partition-wire.mjs";
import { decodeTables } from "../dashboard/frontend/src/packed_data.js";
import { decodePartition } from "../dashboard/frontend/src/season_data.js";

function page(appearances = [], matches = []) {
  return { teams: [], competitions: [], fixtures: [], matches, appearances };
}

test("a season reads the common columns once per table", () => {
  const appearances = Array.from({ length: 64 }, (_, id) => ({
    id,
    minutes: 0,
    grade: null,
    starter: false,
    role: id % 2 ? "keeper" : "forward",
  }));
  const match = { players: [2, 1, "other"], shots: [{ x: 0 }], stats: [] };
  const season = page(appearances, [match]);
  const packed = JSON.parse(JSON.stringify(packPartition(season)));
  const table = packed.tables.appearances;
  let reads = 0;
  table.constants = new Proxy(table.constants, {
    ownKeys(target) {
      reads++;
      return Reflect.ownKeys(target);
    },
  });
  assert.deepEqual(JSON.parse(JSON.stringify(decodePartition(packed))), season);
  assert.equal(reads, 1);
  assert.deepEqual(decodeTables(packed).appearances[0], {
    id: 0,
    role: "forward",
  });
});

for (const fallback of [false, true]) {
  test(
    "season columns keep their order and absent values" +
      (fallback ? " without code generation" : ""),
    (t) => {
      if (fallback)
        t.mock.method(globalThis, "Function", function () {
          throw new EvalError("unavailable");
        });
      const name = 'metric "A"\n\\B';
      const shared = { unit: "m" };
      const packed = packPartition(page());
      packed.tables.appearances = {
        keys: ["id", "team", "grade", "played"],
        dictionaries: { 1: ["home", "away"], 3: [false, true] },
        rows: [
          [0, 0, 7, 0],
          [1, null, null, 1],
          [2, 1, null, null],
        ],
        missing: { 1: [1, 2] },
        constants: { [name]: shared, grade: 0, constructor: null },
      };
      const before = structuredClone(packed.tables.appearances);
      const rows = decodePartition(packed).appearances;
      const expected = [
        {
          id: 0,
          team: "home",
          grade: 0,
          played: false,
          [name]: shared,
          constructor: null,
        },
        { id: 1, played: true, [name]: shared, grade: 0, constructor: null },
        {
          id: 2,
          team: "away",
          grade: 0,
          played: null,
          [name]: shared,
          constructor: null,
        },
      ];
      assert.deepEqual(rows, expected);
      assert.equal(JSON.stringify(rows), JSON.stringify(expected));
      for (const row of rows) assert.equal(row[name], shared);
      assert.deepEqual(packed.tables.appearances, before);
    },
  );
}

test("a metric named __proto__ stays an own data property", () => {
  const packed = packPartition(page());
  const metric = { value: 0 };
  packed.tables.teams = {
    keys: ["__proto__"],
    rows: [[metric], [null]],
    missing: { 1: [0] },
    constants: { name: "Team" },
  };
  packed.tables.appearances = {
    keys: ["id"],
    rows: [[1]],
    constants: { ["__proto__"]: metric },
  };
  const { teams, appearances } = decodePartition(packed);
  assert.deepEqual(teams, [
    { ["__proto__"]: metric, name: "Team" },
    { name: "Team" },
  ]);
  assert.deepEqual(appearances, [{ id: 1, ["__proto__"]: metric }]);
});
