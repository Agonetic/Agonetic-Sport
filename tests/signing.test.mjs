// « Recruter » (docs/FAILURE_MODES_TOOLS.md, SG-1 and SG-2).
import test from "node:test";
import assert from "node:assert/strict";
import { frontier, spaced } from "../dashboard/frontend/src/services/signing.js";

test("SG-1 the frontier holds only signings that no cheaper one matches", () => {
  const rows = [[80, 3], [20, 1], [50, 0.5], [60, 2], [20, 0.4], [90, 3], [10, -1]].map(([value, gain]) => ({ value, gain }));
  assert.deepEqual(frontier(rows).map((r) => [r.value, r.gain]), [[20, 1], [60, 2], [80, 3]]);
  assert.deepEqual(frontier([{ value: 5, gain: -2 }]), []);
  assert.deepEqual(frontier([]), []);
});

test("SG-2 the players looked at go down the ranking, each once", () => {
  const rows = Array.from({ length: 50 }, (_, i) => i), out = spaced(rows, 20);
  assert.equal(new Set(out).size, 20);
  assert.deepEqual(out.slice(0, 8), [0, 1, 2, 3, 4, 5, 6, 7]);
  assert.equal(out.at(-1), 49);
  assert.deepEqual(spaced(rows.slice(0, 6), 20), rows.slice(0, 6));
});

test("SG-8 and SG-9 the limits of price and age; an unknown age is never a young one", async () => {
  const { affordable, AGES } = await import("../dashboard/frontend/src/services/signing.js");
  const rows = [{ id: "old", value: 1, age: 34 }, { id: "young", value: 40, age: 21 }, { id: "dear", value: 90, age: 24 }, { id: "unknown", value: 5, age: null }, { id: "edge", value: 60, age: 30 }];
  const ids = (limits) => affordable(rows, limits).map((r) => r.id);
  assert.deepEqual(ids({ budget: 60, age: 30 }), ["young", "edge"]);
  assert.deepEqual(ids({ budget: 60, age: 20 }), []);
  assert.deepEqual(ids({ budget: 200, age: AGES.most }), ["old", "young", "dear", "unknown", "edge"]);
});

test("Recruter requests a single reserved read in ranking order, using the same price and UTC birthday rules", async () => {
  const { readCandidates } = await import("../dashboard/frontend/src/services/signing.js");
  const { levelOfRead } = await import("../dashboard/shared/plan-access.js");
  const ids = ["p_aaaab1", "p_aaaab4", "p_aaaab3", "p_zzzzzz"];
  const swaps = [{ in: { id: ids[0] }, estimate: { pointsPerSeason: 0 }, model: { error: 3.2, eloPerUnit: 44.8 } }, null, { in: { id: ids[2] }, reason: "goalkeeper" }, null];
  const sheets = [
    { id: ids[2], market_value_eur: 0 },
    { id: ids[1], birth_date: "1996-05-04", market_value_eur: null },
    { id: ids[0], birth_date: "1996-05-03", market_value_eur: 500000 },
  ];
  const requests = [];
  const result = await readCandidates("2025/2026", "p_aaaab2", ids, async (url) => {
    requests.push(url);
    return { swaps, sheets };
  }, new Date("2026-05-03T00:00:00Z"));
  assert.deepEqual(requests, ["/api/forecasts/swap?season=2025%2F2026&out=p_aaaab2&candidates=" + ids.join("%2C")]);
  assert.equal(levelOfRead(requests[0]), 3);
  assert.deepEqual(result, { swaps, sheets: {
    p_aaaab1: { value: 0.5, age: 30 }, p_aaaab4: { value: null, age: 29 }, p_aaaab3: { value: null, age: null },
  } });
});

test("only an earlier API's unknown parameter (400) calls for individual reads", async () => {
  const { readCandidates } = await import("../dashboard/frontend/src/services/signing.js");
  const ids = ["p_aaaab1", "p_aaaab4"];
  const read = (ask) => readCandidates("2025/2026", "p_aaaab2", ids, ask);
  const refused = (status) => Object.assign(new Error("refused"), { status });
  assert.equal(await read(async () => { throw refused(400); }), null);
  for (const error of [refused(401), refused(403), refused(404), refused(429), refused(503), new DOMException("Gone", "AbortError"), Object.assign(new Error(), { code: "PLAN_REQUIRED" })]) {
    await assert.rejects(read(async () => { throw error; }), (e) => e === error);
  }
  await assert.rejects(read(async () => ({ swaps: [null, null], sheets: [] })), /No sheet/);
  await assert.rejects(read(async () => ({ swaps: [null], sheets: [{ id: ids[0] }] })));
  await assert.rejects(read(async () => ({ swaps: [{ in: { id: ids[1] } }, null], sheets: [{ id: ids[0] }] })));
});
