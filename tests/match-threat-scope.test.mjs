import test from "node:test";
import assert from "node:assert/strict";
import { compile } from "./support/render-component.mjs";
import { openPage } from "./support/drive-component.mjs";
import * as lensLib from "../dashboard/frontend/src/services/match-lens.js";
import * as threat from "../dashboard/frontend/src/services/threat-map.js";
import * as matchXg from "../dashboard/frontend/src/services/match-xg.js";
import * as format from "../dashboard/frontend/src/services/format.js";

const { default: Threat } = await compile("components/MatchThreat.jsx", {
  "../services/analysis-models.js": {}, "../services/match-lens.js": lensLib,
  "../services/threat-map.js": threat, "../services/match-xg.js": matchXg,
  "./HomeCommon.jsx": { clubLabel: String }, "./UI.jsx": {}, "./analysis-kit.jsx": format,
});
const match = { home: { name: "Home", id: "h" }, away: { name: "Away", id: "a" } };
function props(passes, range = { mode: "all", lo: 0, hi: 90 }, setPieces = true) {
  const lens = { length: 90, markers: [], finishes: [], added: [0, 0, 0],
    actions: passes.map(([name, minute, xt, restart], i) => ({
      name, minute, xt, restart, at: minute * 60, kind: "pass", moved: true,
      x: 10, y: 15, ex: 55, ey: 55, side: "home", chain: i, seq: i,
    })),
  };
  return { match, view: lensLib.windowOf(lens, range), lens, range, images: new Map(), completeXg: false, setPieces };
}
const alice = (e) => e.type === "button" && e.key === "Alice";
const names = (chart) => chart.find((e) => e.props.moves).props.moves.map((p) => p.name);

test("Threat uses the visible team's moves if a selected passer drops out of the window or set pieces", async (t) => {
  const passes = [["Alice", 5, 0.1, true], ["Carla", 70, 0.1]];
  const chart = await openPage(t).mount(Threat, props(passes));
  await chart.fire(alice);
  assert.deepEqual(names(chart), ["Alice"]);
  for (const next of [props(passes, { mode: "custom", lo: 60, hi: 90 }), props(passes, undefined, false)]) {
    await chart.render(next);
    assert.equal(chart.has(alice), false);
    assert.deepEqual(names(chart), ["Carla"]);
    assert.doesNotMatch(chart.find((e) => e.props.id === "threat-where").props.title, /Alice/);
  }
});

test("Threat does not keep a hidden thirteenth player as the sole filter", async (t) => {
  const passes = [["Alice", 1, 0.2], ["Alice", 55, 0.01],
    ...Array.from({ length: 12 }, (_, i) => ["Player " + i, 70, 0.1])];
  const chart = await openPage(t).mount(Threat, props(passes));
  await chart.fire(alice);
  await chart.render(props(passes, { mode: "custom", lo: 45, hi: 90 }));
  assert.equal(chart.has(alice), false);
  assert.equal(names(chart).length, 13);
});
