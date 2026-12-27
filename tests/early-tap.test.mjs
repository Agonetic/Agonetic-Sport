// A tap made before the page's code runs (docs/audits/2026-12-26/FAILURE_MODES_EARLY_TAPS.md, ET-1 to ET-11). The script as
// the page's head carries it, on a page of a few tags where a click goes down and up, with React's real start on it.
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { readFileSync } from "node:fs";
import { React, root } from "./support/render-component.mjs";
import { Click, page, taken } from "./support/early-page.mjs";

const { earlyTapScript, KEPT_MS } = await import("../dashboard/frontend/src/services/early-tap.js").catch(() => ({}));
const h = React.createElement;

const TABS = [["One", { "aria-selected": "true" }], ["Two", { "aria-selected": "false" }], ["Three", { "aria-selected": "false" }]];
/** What React draws of these buttons; each click is written in `done`. */
const drawn = (buttons, done) => buttons.map(([name, own]) => { const { class: className, form, ...rest } = own; return h("button", { key: name, ...rest, ...(className ? { className } : {}), onClick: (event) => done.push([name, event.detail]) }, name); });
test("ET-1 a tap made before the code is answered once React has the button, once, as it was made", async () => {
  const p = page(TABS), done = [];
  p.tap("Two");
  p.pass(3000);
  assert.deepEqual(done, []);
  const react = await p.start(drawn(TABS, done));
  try {
    assert.deepEqual(react.errors, []);
    assert.deepEqual(done, [], "React keeps a click made before it started: this script is no longer needed");
    p.pass(60);
    assert.deepEqual(done, [["Two", 1]]);
    p.pass(60_000);
    assert.equal(done.length, 1);
    p.tap("Three");
    p.pass(60_000);
    assert.deepEqual(done, [["Two", 1], ["Three", 1]], "a tap on a live button is the button's alone");
  } finally { await react.end(); }
});

test("ET-2 a part of the page whose code is late: the tap waits for that part, and React's own answer is not doubled", async () => {
  const p = page([]), done = [];
  for (const one of [p.comment("$"), p.tag("button", { "aria-pressed": "false" }, ["Late"]), p.comment("/$")]) p.main.appendChild(one);
  let come;
  const Late = React.lazy(() => new Promise((good) => (come = () => good({ default: () => drawn([["Late", { "aria-pressed": "false" }]], done) }))));
  const react = await p.start(h(React.Suspense, { fallback: null }, h(Late)));
  try {
    p.tap("Late");
    p.pass(1000);
    assert.deepEqual(done, []);
    assert.equal(p.waiting(), 1, "React stops the click, and the tap is kept");
    come();
    await new Promise((good) => setTimeout(good, 60));
    p.pass(2000);
    assert.deepEqual(done, [["Late", 1]]);
    assert.deepEqual(react.errors, []);
  } finally { await react.end(); }
});

test("ET-3 only the last tap; an impatient double tap on a toggle is one", () => {
  const p = page([["Fold", { "aria-expanded": "false" }], ["Other", { "aria-pressed": "false" }]]), done = [];
  p.tap("Other"); p.pass(400); p.tap("Fold"); p.pass(400); p.tap("Fold");
  for (const name of ["Fold", "Other"]) taken(p.button(name), done);
  p.pass(10_000);
  assert.deepEqual(done, ["Fold"]);
});

test("ET-4 a tap made again once the button is live leaves nothing to replay", () => {
  const p = page([["Fold", { "aria-expanded": "false" }]]), done = [];
  p.tap("Fold"); p.pass(75);
  taken(p.button("Fold"), done);
  p.tap("Fold");
  p.pass(10_000);
  assert.deepEqual(done, ["Fold"]);
});

test("ET-5 the button drawn anew: the only one of the same name in the same group, or none", () => {
  const again = (names, group) => {
    const p = page(TABS), done = [];
    p.tap("Two");
    p.main.childNodes.splice(0).forEach((one) => (one.parentNode = null));
    const list = p.main.appendChild(p.tag("div", group ? { role: "tablist", "aria-label": group } : {}));
    for (const name of names) taken(list.appendChild(p.tag("button", { "aria-selected": "false" }, [name])), done);
    p.pass(10_000);
    return done;
  };
  assert.deepEqual(again(["One", "Two", "Three"]), ["Two"]);
  assert.deepEqual(again(["Two", "Two"]), []);
  assert.deepEqual(again(["One", "Three"]), []);
  assert.deepEqual(again(["One", "Two"], "Another list"), []);
  // A twin further down the page, before or after: which one was meant is not known.
  const twins = (before, after) => {
    const p = page([["Fold", { "aria-expanded": "false" }], ...(before ? [["Fold", { "aria-expanded": "false" }]] : [])]), done = [];
    p.tap("Fold"); p.pass(60);
    p.main.childNodes.splice(0).forEach((one) => (one.parentNode = null));
    for (const top of [100, ...(after ? [2000] : [])]) { const one = p.main.appendChild(p.tag("button", { "aria-expanded": "false" }, ["Fold"])); one.box = { width: 80, top, bottom: top + 30 }; taken(one, done); }
    p.pass(10_000);
    return done.length;
  };
  assert.deepEqual([twins(false, false), twins(true, false), twins(false, true)], [1, 0, 0]);
  // The same tag, become another button.
  const p = page(TABS), done = [], two = p.button("Two");
  p.tap("Two");
  two.childNodes[0].data = "Else";
  taken(two, done);
  p.pass(10_000);
  assert.deepEqual(done, []);
});

test("ET-5 a picker stays the same one whatever its value; a picture become initials changes no name", () => {
  const p = page([["Season", { "aria-haspopup": "dialog", "aria-label": "Season : 2026/2027" }], ["Player", { "aria-pressed": "false" }]]), done = [];
  p.tap("Season");
  p.button("Season").setAttribute("aria-label", "Season : 2025/2026");
  taken(p.button("Season"), done);
  p.pass(400);
  const player = p.button("Player");
  p.tap("Player");
  player.appendChild(p.tag("span", { "aria-hidden": "true" }, ["PL"]));
  taken(player, done, "Player");
  p.pass(100);
  assert.deepEqual(done, ["Season", "Player"]);
  // The number of matches being played changes between the page's making and its reading.
  const live = page([["Live (5)", { "aria-pressed": "false" }]]), heard = [], filter = live.button("Live (5)");
  live.tap("Live (5)");
  filter.childNodes[0].data = "Live (1)";
  taken(filter, heard, "Live");
  live.pass(100);
  assert.deepEqual(heard, ["Live"]);
});

test("ET-6 what the tap asked for is there already, or the visitor went elsewhere: nothing", () => {
  const after = (change, wait = 100) => { const p = page(TABS), done = [], two = p.button("Two"); p.tap("Two"); p.pass(60); change(p, two); taken(two, done); p.pass(wait); assert.equal(p.waiting() > 0 && wait > KEPT_MS, false); return done.length; };
  assert.equal(after(() => {}), 1);
  assert.equal(after((p, two) => two.setAttribute("aria-selected", "true")), 0, "chosen meanwhile");
  assert.equal(after((p, two) => (two.box = { width: 80, top: -900, bottom: -870 })), 0, "scrolled away");
  assert.equal(after((p, two) => (two.box = { width: 0, top: 0, bottom: 0 })), 0, "no longer shown");
  assert.equal(after((p) => p.main.appendChild(p.tag("dialog", { open: "" }))), 0, "a window over the page");
  assert.equal(after((p) => p.tap(p.main)), 0, "a tap elsewhere");
  assert.equal(after((p) => p.say("keydown")), 0, "a key");
  assert.equal(after((p) => p.say("popstate")), 0, "back");
  assert.equal(after((p) => p.say("pagehide")), 0, "left the page, which may come back whole");
  assert.equal(after((p) => (p.scrollY = 150)), 1, "a small move");
  assert.equal(after((p) => (p.scrollY = 600)), 0, "reading further down, under a bar of tabs that stays in sight");
  assert.equal(after((p) => (p.window.location.search = "?season=2026&view=x")), 1, "the same page under a fuller address");
  assert.equal(after((p) => (p.window.location.pathname = "/players")), 0, "another page, by a link");
  assert.equal(after((p) => (p.window.location.search = "?id=other")), 0, "another club, by a link");
  assert.equal(after((p) => p.pass(KEPT_MS)), 0, "too old");
});

test("ET-7 never replayed: a link, a field, a form's button, a favourite, a button that says no", () => {
  for (const own of [{ form: "first-clubs" }, { "data-no-early-tap": "" }, { "aria-pressed": "false", form: "first-clubs" }, { "aria-pressed": "false", class: "research-bookmark home-star" }, { "aria-pressed": "false", "data-no-early-tap": "" }]) {
    const p = page([["Two", own]]), done = [];
    p.tap("Two");
    assert.equal(p.waiting(), 0);
    taken(p.button("Two"), done);
    p.pass(10_000);
    assert.deepEqual(done, []);
  }
  const p = page([]);
  for (const name of ["a", "input", "select"]) { p.tap(p.main.appendChild(p.tag(name, { "aria-expanded": "false" }))); assert.equal(p.waiting(), 0); }
});

test("ET-7 the buttons that write are told apart: a favourite has its class, and the server draws it off", () => {
  for (const file of ["components/ResearchUI.jsx", "components/HomeFollowing.jsx"]) {
    const source = readFileSync(path.join(root, "dashboard/frontend/src", file), "utf8"), tags = source.split("<button").filter((part) => part.split("</button>")[0].includes("toggleFavorite"));
    assert.ok(tags.length, file);
    for (const part of tags) assert.match(part, /className=[{`"]+research-bookmark[\s\S]*disabled=\{!(?:research\.)?ready\}/, file);
  }
});

test("ET-8 the code never comes: a few looks, then nothing", () => {
  const p = page(TABS);
  p.tap("Two");
  p.pass(KEPT_MS + 100);
  assert.equal(p.waiting(), 0);
});

test("ET-9 a click made by the page's own code is not a tap", () => {
  const p = page(TABS);
  p.tap("Two", { isTrusted: false });
  assert.equal(p.waiting(), 0);
});

test("ET-10 one setting takes the script away, and the page's head has it before all code", () => {
  const layout = readFileSync(path.join(root, "dashboard/frontend/app/(locale)/loc/[lang]/layout.jsx"), "utf8");
  assert.match(layout, /process\.env\.VEGA_EARLY_TAPS !== "off" && \(\s*<script\s+id="vega-early-tap"/);
  assert.ok(layout.indexOf('id="vega-early-tap"') < layout.indexOf("</head>"));
  assert.ok(Buffer.byteLength(earlyTapScript) < 8500);
});

test("ET-11 an impatient visitor's next tap, made before the answer was seen, does not undo it", () => {
  const live = (more) => { const p = page([["Fold", { "aria-expanded": "false" }]]), done = []; p.tap("Fold"); taken(p.button("Fold"), done); p.pass(55); assert.deepEqual(done, ["Fold"]); p.pass(more.after ?? 0); p.tap(more.on ? p.main : "Fold", more.event); return { done, p }; };
  assert.equal(live({}).done.length, 1, "before the next picture");
  assert.equal(live({ after: 200 }).done.length, 1, "before one could have stopped");
  assert.equal(live({ after: 5000, event: { timeStamp: 60 } }).done.length, 1, "made early, heard late");
  assert.equal(live({ after: 300 }).done.length, 2, "once the answer is seen, a tap is a tap");
  assert.equal(live({ event: { clientX: 300 } }).done.length, 2, "elsewhere");
  assert.equal(live({ event: { detail: 0 } }).done.length, 2, "a key");
  // What the answer opened under the finger is not chosen by it.
  const { p } = live({}), late = Object.assign(new Click("click"), { isTrusted: true, detail: 1, clientX: 40, clientY: 115, timeStamp: 56 });
  p.main.dispatchEvent(late);
  assert.equal(late.stopped && late.defaultPrevented, true);
});
