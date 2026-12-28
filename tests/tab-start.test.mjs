// A tab chosen from the bar stuck to the top opens at its start (iPhone checks of 28 December 2026).
//  T1  The bar is stuck and the panel's start is above it: the panel starts right under the bar.
//  T2  The bar is at its place in the page: nothing moves.
//  T3  On a computer the header gives way to the stuck bar: each jump says that a tab made it, or the header came back under
//      the mouse and its menu opened by itself.
//  T4  A match's figures stand above the bar in every tab but « Direct »: they pushed the new tab down, or its start under the bar.
import assert from "node:assert/strict";
import test from "node:test";
import { TAB_START, holdStart, showFromStart } from "../dashboard/frontend/src/services/tab-start.js";

function page(t, { bar, panel }) {
  const kept = ["window", "document", "getComputedStyle"].map((name) => [name, globalThis[name]]);
  const seen = { moves: [], told: 0, panel };
  globalThis.window = {
    scrollBy: (options) => seen.moves.push(options),
    dispatchEvent: (event) => (seen.told += event.type === TAB_START ? 1 : 0),
  };
  globalThis.getComputedStyle = () => ({ marginBottom: "12px" });
  globalThis.document = {
    getElementById: (id) => (id === "panel" ? { getBoundingClientRect: () => ({ top: seen.panel }) } : null),
  };
  t.after(() => kept.forEach(([name, value]) => (globalThis[name] = value)));
  seen.start = showFromStart({ getBoundingClientRect: () => ({ bottom: bar }) }, "panel");
  return seen;
}

test("T1: the panel starts under the stuck bar", (t) => {
  assert.deepEqual(page(t, { bar: 100, panel: -700 }).moves, [{ top: -812, behavior: "instant" }]);
});

test("T2: nothing moves while the bar is at its place", (t) => {
  for (const panel of [412, 440]) {
    const { moves, told, start } = page(t, { bar: 400, panel });
    assert.deepEqual([moves, told, start], [[], 0, null]);
  }
});

test("T3: each jump says that a tab made it", (t) => {
  const seen = page(t, { bar: 48, panel: -300 });
  assert.deepEqual(seen.moves, [{ top: -360, behavior: "instant" }], "under the bar where it stands, no room for the header");
  assert.equal(seen.told, 1);
  seen.panel = 137;
  holdStart("panel", seen.start);
  assert.equal(seen.told, 2);
});

test("T4: what the new tab adds or takes away above the bar does not move its start", (t) => {
  const seen = page(t, { bar: 88, panel: -900 });
  assert.equal(seen.start, 100);
  const drawn = (top, start = seen.start) => {
    seen.moves.length = 0;
    seen.panel = top;
    holdStart("panel", start);
    return [...seen.moves];
  };
  assert.deepEqual(drawn(170), [{ top: 70, behavior: "instant" }], "the figures appear");
  assert.deepEqual(drawn(30), [{ top: -70, behavior: "instant" }], "they go");
  assert.deepEqual(drawn(100.4), []);
  assert.deepEqual(drawn(500, null), [], "nothing had moved: nothing is held");
});

test("a bar or a panel that is not there moves nothing", (t) => {
  page(t, { bar: 100, panel: 0 });
  assert.doesNotThrow(() => showFromStart(null, "panel"));
  assert.doesNotThrow(() => showFromStart({ getBoundingClientRect: () => ({ bottom: 0 }) }, "absent"));
  assert.doesNotThrow(() => holdStart("absent", 100));
});
