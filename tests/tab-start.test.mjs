// A tab chosen from its sticky bar (iPhone, 28 December 2026): scrolled down a match, another tab opened in its middle.
//  T1  The bar is stuck and the panel's start is above it: the panel starts right under the bar.
//  T2  The bar is at its place in the page: nothing moves.
//  T3  On a computer the header gives way to the stuck bar, and comes back when the page goes up: its height is kept too.
import assert from "node:assert/strict";
import test from "node:test";
import { showFromStart } from "../dashboard/frontend/src/services/tab-start.js";

function page(t, { bar, panel, takeover = false }) {
  const kept = ["window", "document", "getComputedStyle"].map((name) => [name, globalThis[name]]);
  const moves = [];
  globalThis.window = { scrollBy: (options) => moves.push(options) };
  globalThis.getComputedStyle = () => ({ marginBottom: "12px" });
  globalThis.document = {
    documentElement: { dataset: takeover ? { subnavTakeover: "true" } : {} },
    querySelector: (selector) => (selector === ".topbar" ? { offsetHeight: 56 } : null),
    getElementById: (id) => (id === "panel" ? { getBoundingClientRect: () => ({ top: panel }) } : null),
  };
  t.after(() => kept.forEach(([name, value]) => (globalThis[name] = value)));
  showFromStart({ getBoundingClientRect: () => ({ bottom: bar }) }, "panel");
  return moves;
}

test("T1: the panel starts under the stuck bar", (t) => {
  assert.deepEqual(page(t, { bar: 100, panel: -700 }), [{ top: -812, behavior: "instant" }]);
});

test("T2: nothing moves while the bar is at its place", (t) => {
  assert.deepEqual(page(t, { bar: 400, panel: 412 }), []);
  assert.deepEqual(page(t, { bar: 400, panel: 440 }), []);
});

test("T3: room for the header that comes back", (t) => {
  assert.deepEqual(page(t, { bar: 48, panel: -300, takeover: true }), [{ top: -416, behavior: "instant" }]);
});

test("a bar or a panel that is not there moves nothing", (t) => {
  page(t, { bar: 0, panel: 0 });
  assert.doesNotThrow(() => showFromStart(null, "panel"));
  assert.doesNotThrow(() => showFromStart({ getBoundingClientRect: () => ({ bottom: 0 }) }, "absent"));
});
