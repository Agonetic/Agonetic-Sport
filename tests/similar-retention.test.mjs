import assert from "node:assert/strict";
import test from "node:test";
import { setImmediate } from "node:timers/promises";
import v8 from "node:v8";
import vm from "node:vm";
import { similarProfiles } from "../dashboard/frontend/src/server/similar-profiles.js";
import {
  askAnalysis,
  useReservedAnalysis,
} from "../dashboard/frontend/src/services/reserved-analysis.js";
import {
  ROLE_PROFILES,
  STYLE_KEYS,
} from "../dashboard/frontend/src/services/scouting.js";
import { similarShown } from "../dashboard/frontend/src/services/similar-profiles.js";
import { openPage } from "./support/drive-component.mjs";
import { React } from "./support/render-component.mjs";

const keys = [
  ...new Set([...STYLE_KEYS, ...ROLE_PROFILES.flatMap((role) => role.keys)]),
];
const question = {
  keys,
  target: "p_0",
  rows: Array.from({ length: 1_000 }, (_, i) => [
    "p_" + i,
    ...keys.map((_, j) =>
      i && (i + 11 * j) % 29 === 0 ? null : ((i * 13 + j) % 1000) / 10,
    ),
  ]),
};

test("the shared similarity read lets go of parsed rankings and restores every role offline", async (t) => {
  v8.setFlagsFromString("--expose-gc");
  const collect = vm.runInNewContext("gc");
  const expected = similarProfiles(question);
  // The key numbers come from the question. A short list can name a high index.
  expected.roles.more = expected.all.map(([id, score], i) => [
    id,
    score,
    [i % 60, 0],
  ]);
  const seen = [];
  let calls = 0,
    shown = 0;
  t.mock.method(globalThis, "fetch", async () => {
    calls++;
    return {
      ok: true,
      async json() {
        const data = structuredClone(expected);
        for (const ranking of [data.all, ...Object.values(data.roles)]) {
          seen.push(
            new WeakRef(ranking),
            new WeakRef(ranking[0]),
            new WeakRef(ranking[0][2]),
          );
        }
        return { data };
      },
    };
  });
  const render = openPage(t).place();
  function Page() {
    const { value } = useReservedAnalysis("similar-profiles", question);
    if (value) {
      shown++;
      assert.deepEqual(value, expected);
    }
    return null;
  }
  await render(React.createElement(Page));
  await render(null);
  await setImmediate();
  collect();
  assert.ok(seen.length > 0);
  assert.equal(
    seen.filter((ref) => ref.deref()).length,
    0,
    "the cache still holds the parsed rankings",
  );
  const before = shown;
  await render(React.createElement(Page));
  assert.ok(before > 0 && shown > before);
  assert.equal(calls, 1);
});

test("tied ranks, zeroes, duplicate IDs and metric order survive a change of profiles", async (t) => {
  const all = Array.from({ length: 1_000 }, (_, i) => [
    "p_" + i,
    99.9999,
    [3, 0, 4, 2, 1],
  ]);
  all.push(["p_4", 0, [0, 3, 1, 2, 4]]);
  const build = all.map(([id, score]) => [id, score, [3, 0, 4]]).reverse();
  const data = { all, roles: { build, empty: [] } };
  t.mock.method(globalThis, "fetch", async () => Response.json({ data }));
  const answer = await askAnalysis("similar-profiles", "{}");
  assert.deepEqual(answer, data);
  const profile = { id: "p", role: { group: "D" } };
  for (const name of ["old", "new"]) {
    const peer = { id: "p_4", name };
    const cohorts = {
      groups: new Map([["D", { profiles: [{ id: "p_4" }, peer] }]]),
    };
    for (const role of ["", "build", "empty", "missing"]) {
      const shown = similarShown(answer, role, profile, cohorts);
      assert.deepEqual(shown, similarShown(data, role, profile, cohorts));
      for (const row of shown) assert.equal(row.profile, peer);
    }
  }
});

test("reopening without WeakRef restores short and full rankings, even with no shared figures", async (t) => {
  const all = Array.from({ length: 1_000 }, (_, i) => [
    "p_" + i,
    i === 0 ? 100 : i / 1e4,
    Array.from({ length: i % 16 }, (_, j) => (j * 7) % 15),
  ]);
  const data = {
    all,
    roles: {
      build: all.map(([id, score], i) => [
        id,
        score,
        i % 2 ? [17, 0, 4] : [0, 4],
      ]),
    },
  };
  t.mock.method(globalThis, "fetch", async () => Response.json({ data }));
  const original = globalThis.WeakRef;
  try {
    globalThis.WeakRef = undefined;
    const answer = await askAnalysis("similar-profiles", "{}");
    assert.deepEqual(answer, data);
    assert.deepEqual(answer, data);
  } finally {
    globalThis.WeakRef = original;
  }
});

test("a future answer, extra precision or an unexpected row is preserved", async (t) => {
  const rows = Array.from({ length: 1_000 }, (_, i) => ["p_" + i, 80, [0]]);
  let data;
  t.mock.method(globalThis, "fetch", async () => ({
    ok: true,
    json: async () => ({ data: structuredClone(data) }),
  }));
  for (data of [
    null,
    { all: [], roles: {} },
    { other: true },
    { all: rows, roles: { build: null }, revision: "next" },
  ])
    assert.deepEqual(await askAnalysis("similar-profiles", "{}"), data);
  for (const row of [
    ["p_x", 0.00001, [0]],
    ["p_x", NaN, [0]],
    ["p_x", -0, [0]],
    ["p_x", 80, [-0]],
    ["p_x", 80, [256]],
    ["p_x", 80, [0], "extra"],
    ["p_x", 80, Array(16).fill(0)],
    null,
  ]) {
    data = { all: [...rows, row], roles: {} };
    const answer = await askAnalysis("similar-profiles", "{}");
    assert.equal(Object.getOwnPropertyDescriptor(answer, "all").get, undefined);
    assert.deepEqual(answer.all.at(-1), row);
  }
});

test("other analyses, small lists and wider metric sets keep their original rows", async (t) => {
  const rows = Array.from({ length: 1_000 }, (_, i) => ["p_" + i, 80, [0]]);
  let data;
  t.mock.method(globalThis, "fetch", async () => ({
    ok: true,
    json: async () => ({ data }),
  }));
  for (const [kind, all] of [
    ["match-plan", rows],
    ["similar-profiles", rows.slice(0, 20)],
    [
      "similar-profiles",
      rows.map(([id, score]) => [id, score, Array(16).fill(0)]),
    ],
  ]) {
    data = { all, roles: {} };
    const answer = await askAnalysis(kind, "{}");
    assert.equal(Object.getOwnPropertyDescriptor(answer, "all").value, all);
  }
});
