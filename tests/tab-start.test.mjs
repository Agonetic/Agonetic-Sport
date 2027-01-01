// A tab chosen from the bar stuck to the top opens at its start (iPhone checks of 28 December 2026).
//  T1  The bar is stuck and the panel's start is above it: the panel starts right under the bar.
//  T2  The bar is at its place in the page: nothing moves.
//  T3  On a computer the header gives way to the stuck bar: each jump says that a tab made it, or the header came back under
//      the mouse and its menu opened by itself.
//  T4  A match's figures stand above the bar in every tab but « Direct », a player's filters take one row or two: they pushed
//      the new tab down, or its start under the bar.
//  T5  Both bars, a match's and the shared one, correct it once the new tab is drawn, and only for a tab just chosen.
//  T6  On a computer the players' tabs share the stuck row with the filters, on one line or two: the view starts under the
//      whole row, and « Transfer », which has no filters, under the one line that is left.
import assert from "node:assert/strict";
import test from "node:test";
import { openPage } from "./support/drive-component.mjs";
import { React, src } from "./support/render-component.mjs";
import { TAB_START } from "../dashboard/frontend/src/services/secondary-nav.js";
import { holdStart, showFromStart } from "../dashboard/frontend/src/services/tab-start.js";

const initial = ["window", "document", "getComputedStyle"].map((name) =>
  [name, Object.getOwnPropertyDescriptor(globalThis, name)],
);
test.beforeEach(() => {
  for (const [name, descriptor] of initial) assert.deepEqual(Object.getOwnPropertyDescriptor(globalThis, name), descriptor, name);
});

function restoreBrowser() {
  for (const [name, descriptor] of initial) {
    if (descriptor) Object.defineProperty(globalThis, name, descriptor);
    else delete globalThis[name];
  }
}

function page(t, { bar, panel }) {
  t.after(restoreBrowser);
  const seen = { moves: [], told: 0, panel };
  globalThis.window = {
    scrollBy: (options) => seen.moves.push(options),
    dispatchEvent: (event) => (seen.told += event.type === TAB_START ? 1 : 0),
  };
  globalThis.getComputedStyle = () => ({ marginBottom: "12px" });
  globalThis.document = {
    getElementById: (id) => (id === "panel" ? { getBoundingClientRect: () => ({ top: seen.panel }) } : null),
  };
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

test("T5: the start is held once the chosen tab is drawn, and only then", async (t) => {
  const { useTabStart } = await src("hooks/useTabStart.js");
  const { window, place } = openPage(t);
  const moves = [];
  let top = -900, startAt;
  window.scrollBy = (move) => moves.push(move.top);
  window.dispatchEvent = () => {};
  window.document.getElementById = () => ({ getBoundingClientRect: () => ({ top }) });
  t.after(restoreBrowser);
  globalThis.getComputedStyle = () => ({ marginBottom: "12px" });
  const bar = { current: { getBoundingClientRect: () => ({ bottom: 88 }) } };
  const render = place();
  const Tabs = ({ open }) => ((startAt = useTabStart(bar, "panel", open)), null);
  const open = (tab) => render(React.createElement(Tabs, { open: tab }));
  await open("matches");
  assert.deepEqual(moves, []);
  startAt("analysis");
  top = 52; // drawn with one row of filters less
  await open("analysis");
  assert.deepEqual(moves.splice(0), [-1000, -48]);
  // The open tab again, then another one from a link: nothing is left to hold.
  top = -900;
  startAt("analysis");
  assert.deepEqual(moves.splice(0), [-1000]);
  top = 300;
  await open("matches");
  assert.deepEqual(moves, []);
});

test("T6: a view starts under the whole row that holds its tabs, whatever its lines", async (t) => {
  const { useTabStart } = await src("hooks/useTabStart.js");
  const { window, place } = openPage(t);
  // The page as a browser lays it out: the row at 84 px, stuck 8 px under the top, the panel 14 px under the row.
  const LINE = 40, TWO = 90, rowTop = 84;
  let height = TWO, scroll = 600, startAt;
  const bottom = () => Math.max(rowTop - scroll, 8) + height;
  const row = { getBoundingClientRect: () => ({ bottom: bottom() }), get offsetHeight() { return height; } };
  const tabs = { current: {
    closest: (rule) => (rule === "[data-secondary-nav]" ? row : null),
    getBoundingClientRect: () => ({ bottom: bottom() - height + LINE }),
  } };
  window.scrollBy = (move) => (scroll += move.top);
  window.dispatchEvent = () => {};
  window.document.getElementById = () => ({ getBoundingClientRect: () => ({ top: rowTop + height + 14 - scroll }) });
  t.after(restoreBrowser);
  globalThis.getComputedStyle = (node) => ({ marginBottom: node === row ? "14px" : "0px" });
  const render = place();
  const Tabs = ({ open }) => ((startAt = useTabStart(tabs, "panel", open)), null);
  const choose = async (tab, lines) => {
    scroll = 600;
    startAt(tab);
    height = lines;
    await render(React.createElement(Tabs, { open: tab }));
    return rowTop + height + 14 - scroll - bottom();
  };
  await render(React.createElement(Tabs, { open: "table" }));
  assert.equal(await choose("finds", TWO), 14, "two lines, then two");
  assert.equal(await choose("transfer", LINE), 14, "the filters go");
  assert.equal(await choose("table", TWO), 14, "they come back");
});

test("a bar or a panel that is not there moves nothing", (t) => {
  page(t, { bar: 100, panel: 0 });
  assert.doesNotThrow(() => showFromStart(null, "panel"));
  assert.doesNotThrow(() => showFromStart({ getBoundingClientRect: () => ({ bottom: 0 }) }, "absent"));
  assert.doesNotThrow(() => holdStart("absent", 100));
});
