// What a missing starter changes (dashboard/frontend/src/services/lineup-swaps.js).
// Failure modes, written before the code:
// 1. One question per pair of players gives both rates; asking for every pair of starter and
//    substitute would send over a hundred.
// 2. Two players of different roles get no estimate from the API but both rates and roles:
//    they must be kept, and the two never swapped.
// 3. A goalkeeper asked with an outfield player leaves the other's role unknown: ask again.
// 4. A player the API does not know (404) must not lose the one he was asked with.
// 5. The effect equals the API's own estimate for the same two players.
// 6. Goalkeepers count only when both were measured, and then for half.
// 7. A player who starts, is out, or was already sent on is never proposed.
// 8. The failure of one question is not the failure of the page.
import test from "node:test";
import assert from "node:assert/strict";
import {
  readRates,
  replacements,
  swapElo,
} from "../dashboard/frontend/src/services/lineup-swaps.js";

const MODEL = { eloPerUnit: 36.8, error: 3.7 };
const BASE = {
  a: { rate: 0.02, role: "centre_back", minutes: 4135 },
  b: { rate: -0.002, role: "centre_back", minutes: 6577 },
  c: { rate: 0.098, role: "central_midfielder", minutes: 5732 },
  k: { rate: -0.094, role: "goalkeeper", minutes: 5940 },
  l: { rate: 0.1, role: "goalkeeper", minutes: 900, measured: true },
  m: { rate: 0.3, role: "goalkeeper", minutes: 900, measured: true },
  y: { rate: 0.5, role: "centre_back", minutes: 100 },
};
// The API's answer (backend/api/src/routes/rankings.mjs, swap).
const api = (asked, players = BASE) => async (out, into) => {
  asked.push([out, into]);
  if (out === "boom" || into === "boom") throw new Error("HTTP 503");
  const o = players[out],
    i = players[into];
  if (!o || !i) return null;
  const answer = {
    role: o.role,
    out: { id: out, rate: o.rate, minutes: o.minutes },
    in: { id: into, rate: i.rate, minutes: i.minutes },
    model: MODEL,
  };
  const keepers = [o, i].filter((p) => p.role === "goalkeeper").length;
  if (keepers && !(keepers === 2 && o.measured && i.measured))
    return { ...answer, reason: "goalkeeper" };
  if (o.role !== i.role) return { ...answer, reason: "role", inRole: i.role };
  if (Math.min(o.minutes, i.minutes) < 450)
    return { ...answer, reason: "minutes" };
  return { ...answer, estimate: {} };
};

test("pairs of players give every rate with few questions", async () => {
  const asked = [];
  const read = await readRates(["a", "b", "c", "y"], api(asked));
  assert.equal(asked.length, 2);
  assert.deepEqual(read.model, MODEL);
  assert.deepEqual(read.players.get("c"), {
    rate: 0.098,
    role: "central_midfielder",
    minutes: 5732,
    measured: false,
  });
  assert.equal(
    read.players.get("y").role,
    "centre_back",
    "asked with a midfielder",
  );
});

test("a goalkeeper, an unknown player and a failure do not lose their pair", async () => {
  const read = await readRates(
    ["k", "a", "ghost", "b", "boom", "c", "l", "m"],
    api([]),
  );
  assert.equal(read.players.get("a").role, "centre_back");
  assert.equal(read.players.get("b").rate, -0.002);
  assert.equal(read.players.get("c").rate, 0.098);
  assert.equal(read.players.get("k").role, "goalkeeper");
  assert.equal(read.players.get("l").measured, true);
  assert.ok(!read.players.has("ghost") && !read.players.has("boom"));
  assert.equal(await readRates(["ghost", "spectre"], api([])), null);
  assert.equal(await readRates([], api([])), null);
  // Nothing but failures is a failure to say and to ask again, not « no absence would cost anything ».
  await assert.rejects(readRates(["boom", "boom"], api([])), /503/);
});

test("both measured reserve keepers are compared with the starter", async () => {
  const field = Object.fromEntries(Array.from({ length: 19 }, (_, i) => ["p" + i, BASE.a]));
  for (const [measured, minutes, expected] of [[true, 450, ["m", "n"]], [false, 900, ["m"]], [true, 449, ["m"]]]) {
    const roster = { l: BASE.l, m: BASE.m, n: { ...BASE.l, rate: 0.2, measured, minutes }, ...field };
    const asked = [];
    const rates = await readRates(Object.keys(roster), api(asked, roster));
    const options = replacements({ id: "l" }, [{ id: "m" }, { id: "n" }], rates);
    assert.deepEqual(options.map(x => x.player.id), expected);
    assert.equal(rates.players.size, 22);
    if (expected.length === 2) {
      assert.equal(options[1].elo, MODEL.eloPerUnit * 0.1 / 2);
      assert.ok(asked.some(([out, into]) => out === "l" && into === "n"));
    }
  }
});

test("alternating unknown players cannot hide the known half of the squad", async () => {
  const players = Object.fromEntries(Array.from({ length: 11 }, (_, i) => ["p" + i, BASE.a]));
  const ids = Object.keys(players);
  const mixed = ids.flatMap((id, i) => i <= 1 || i % 2 === 0 ? [id, "?" + id] : ["?" + id, id]);
  for (const order of [ids.flatMap(id => [id, "?" + id]), ids.flatMap(id => ["?" + id, id]), [...ids, ...ids.map(id => "?" + id)], mixed, mixed.slice(2).concat(mixed.slice(0, 2))]) {
    const asked = [];
    const rates = await readRates(order, api(asked, players));
    assert.deepEqual(new Set(rates?.players.keys()), new Set(ids));
    assert.ok(asked.length <= 33, String(asked.length));
  }
});

test("a failed request for an isolated pair can still be retried", async () => {
  let first = true;
  const rates = await readRates(["a", "b"], async (...ids) => {
    if (!first) return api([])(...ids);
    first = false;
    throw new Error("HTTP 503");
  });
  assert.equal(rates.players.size, 2);
});

test("after independent pairs the remaining requests cover neighbouring pairs", async () => {
  for (const ids of [["a", "missing", "unknown", "b"], ["missing", "a", "b", "unknown"]]) {
    const asked = [];
    const rates = await readRates(ids, api(asked));
    assert.deepEqual(new Set(rates?.players.keys()), new Set(["a", "b"]));
    assert.ok(asked.length <= 6);
  }
});

test("the effect of a change, as the API estimates it", () => {
  const near = (x, y) => assert.ok(Math.abs(x - y) < 1e-9, `${x} ${y}`);
  near(swapElo(BASE.a, BASE.b, MODEL), 36.8 * -0.022);
  assert.equal(swapElo(BASE.a, BASE.c, MODEL), null, "another role");
  assert.equal(swapElo(BASE.a, BASE.y, MODEL), null, "too few minutes");
  assert.equal(
    swapElo(BASE.k, BASE.l, MODEL),
    null,
    "one goalkeeper not measured",
  );
  near(swapElo(BASE.l, BASE.m, MODEL), 0.5 * 36.8 * 0.2);
  assert.equal(swapElo(null, BASE.a, MODEL), null);
});

test("the substitutes of a starter, the best first", () => {
  const rates = {
    model: MODEL,
    players: new Map(Object.entries({ ...BASE, d: { ...BASE.a, rate: 0.01 } })),
  };
  const bench = ["b", "c", "d", "y"].map((id) => ({ id }));
  const list = replacements({ id: "a" }, bench, rates);
  assert.deepEqual(
    list.map((r) => r.player.id),
    ["d", "b"],
  );
  assert.ok(list[0].elo > list[1].elo);
  assert.deepEqual(
    replacements({ id: "a" }, bench, rates, new Set(["d"])).map(
      (r) => r.player.id,
    ),
    ["b"],
  );
  assert.deepEqual(replacements({ id: "ghost" }, bench, rates), []);
  assert.deepEqual(replacements({ id: "a" }, bench, null), []);
});
