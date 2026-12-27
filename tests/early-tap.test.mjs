// A tap made before the page's code runs (docs/audits/2026-12-26/FAILURE_MODES_EARLY_TAPS.md, ET-1 to ET-11). The script as
// the page's head carries it, on a page of a few tags where a click goes down and up, with React's real start on it.
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { React, root } from "./support/render-component.mjs";

const local = createRequire(path.join(root, "dashboard/package.json"));
const { earlyTapScript, KEPT_MS } = await import("../dashboard/frontend/src/services/early-tap.js").catch(() => ({}));
const h = React.createElement;

class Click {
  constructor(type, from = {}) { this.type = type; this.detail = from.detail ?? 0; this.clientX = from.clientX ?? 0; this.clientY = from.clientY ?? 0; this.bubbles = true; this.isTrusted = false; this.timeStamp = 0; this.button = 0; }
  stopPropagation() { this.stopped = true; }
  stopImmediatePropagation() { this.stopped = this.over = true; }
  preventDefault() { this.defaultPrevented = true; }
}
/** A page of buttons as the server sends them: `buttons` = [name, attributes]; the script in its head; a clock run by hand. */
function page(buttons, { app } = {}) {
  let clock = 0, timers = [], ids = 0;
  const hearing = () => { const all = []; return { all, addEventListener(type, act, options) { const capture = options === true || !!options?.capture; if (!all.some((l) => l.type === type && l.act === act && l.capture === capture)) all.push({ type, act, capture, once: !!options?.once }); }, removeEventListener(type, act) { const at = all.findIndex((l) => l.type === type && l.act === act); if (at >= 0) all.splice(at, 1); } }; };
  const window = { ...hearing(), HTMLIFrameElement: class {}, innerHeight: 800, location: new URL("https://site.example/") };
  const document = { ...hearing(), nodeType: 9, nodeName: "#document", activeElement: null, childNodes: [], parentNode: null, defaultView: window };
  window.document = document;
  const node = (nodeType, more) => ({
    ...hearing(), nodeType, ownerDocument: document, parentNode: null, childNodes: [], own: {}, style: {}, namespaceURI: "http://www.w3.org/1999/xhtml", box: { width: 80, top: 100, bottom: 130 },
    get attributes() { return Object.entries(this.own).map(([name, value]) => ({ name, value })); },
    get firstChild() { return this.childNodes[0] || null; },
    get nextSibling() { const all = this.parentNode?.childNodes || []; return all[all.indexOf(this) + 1] || null; },
    get textContent() { return this.childNodes.map((child) => child.textContent).join(""); },
    get isConnected() { let at = this; while (at.parentNode) at = at.parentNode; return at === document; },
    getAttribute(name) { return this.own[name] ?? null; }, hasAttribute(name) { return name in this.own; }, setAttribute(name, value) { this.own[name] = String(value); }, removeAttribute(name) { delete this.own[name]; },
    getRootNode: () => document, getBoundingClientRect() { return this.box; },
    removeChild(child) { this.childNodes.splice(this.childNodes.indexOf(child), 1); child.parentNode = null; return child; },
    appendChild(child) { child.parentNode = this; this.childNodes.push(child); return child; },
    insertBefore(child, other) { child.parentNode = this; this.childNodes.splice(this.childNodes.indexOf(other), 0, child); return child; },
    matches(list) { return list.split(",").some((one) => { const [, tag, name, value, kind] = /^(\w+)?(?:\[([\w-]+)(?:=(\w+))?\])?(?:\.([\w-]+))?$/.exec(one); return (!tag || this.nodeName === tag.toUpperCase()) && (!name || (name in this.own && (!value || this.own[name] === value))) && (!kind || (this.own.class || "").split(" ").includes(kind)); }); },
    closest(list) { for (let at = this; at?.matches; at = at.parentNode) if (at.matches(list)) return at; return null; },
    dispatchEvent(event) {
      const way = []; for (let at = this; at; at = at.parentNode) way.push(at); way.push(window);
      event.target = this;
      const hear = (at, capture) => { event.currentTarget = at; const before = window.event; window.event = event; for (const one of [...at.all]) if (!event.over && one.type === event.type && one.capture === capture) { if (one.once) at.all.splice(at.all.indexOf(one), 1); one.act(event); } window.event = before; };
      for (const at of [...way].reverse()) if (!event.stopped) hear(at, true);
      for (const at of way) if (!event.stopped) hear(at, false);
    },
    ...more,
  });
  const tag = (name, own = {}, children = []) => { const one = node(1, { nodeName: name.toUpperCase(), tagName: name.toUpperCase(), localName: name }); Object.assign(one.own, own); if (own.form) one.form = {}; for (const child of children) one.appendChild(typeof child === "string" ? text(child) : child); return one; };
  const text = (value) => node(3, { nodeName: "#text", nodeValue: value, data: value, get textContent() { return this.data; }, set textContent(v) { this.data = v; } });
  Object.assign(document, { createElement: (name) => tag(name), createTextNode: text, getRootNode: () => document, contains: () => true });
  const main = tag("main", {}, buttons.map(([name, own]) => tag("button", own, [name])));
  const body = tag("body", {}, [main]), html = tag("html", {}, [body]);
  html.parentNode = document; document.childNodes.push(html);
  Object.assign(document, { documentElement: html, body, firstChild: html });
  const every = (from) => [from, ...from.childNodes.flatMap(every)];
  document.querySelectorAll = (list) => every(html).filter((one) => one.nodeType === 1 && one.matches(list));
  document.querySelector = (list) => (list === "dialog[open]" ? every(html).find((one) => one.nodeName === "DIALOG" && "open" in one.own) : document.querySelectorAll(list)[0]) || null;
  const state = {
    document, window, main, tag, scrollY: 0, comment: (data) => node(8, { nodeName: "#comment", data }),
    button: (name) => document.querySelectorAll("button").find((one) => one.textContent === name),
    tap(name, more = {}) { const event = Object.assign(new Click("click"), { isTrusted: true, detail: 1, clientX: 40, clientY: 115, timeStamp: clock }, more); (typeof name === "string" ? this.button(name) : name).dispatchEvent(event); },
    say(type, event = {}) { for (const one of [...window.all]) if (one.type === type) one.act({ type, isTrusted: true, ...event }); },
    pass(ms) { const until = clock + ms; for (;;) { timers.sort((a, b) => a.at - b.at); if (!timers.length || timers[0].at > until) break; const next = timers.shift(); clock = next.at; next.act(); } clock = until; },
    waiting: () => timers.length,
    async start(tree) {
      const before = { window: globalThis.window, document: globalThis.document };
      Object.assign(globalThis, { window, document });
      const errors = [], drawing = local("react-dom/client").hydrateRoot(main, tree, { onRecoverableError: (error) => errors.push(error.message) });
      await new Promise((done) => setTimeout(done, 40));
      return { errors, async end() { drawing.unmount(); await new Promise((done) => setTimeout(done, 20)); for (const key of ["window", "document"]) before[key] === undefined ? delete globalThis[key] : (globalThis[key] = before[key]); } };
    },
  };
  const later = (act, ms = 0) => { timers.push({ act, at: clock + ms, id: ++ids }); return ids; };
  new Function("page", "document", "addEventListener", "innerHeight", "location", "performance", "setTimeout", "clearTimeout", "requestAnimationFrame", `with (page) { ${earlyTapScript} }`)(state, document, (...all) => window.addEventListener(...all), 800, window.location, { now: () => clock }, later, (id) => { timers = timers.filter((one) => one.id !== id); }, (act) => later(act, 16));
  return state;
}
const TABS = [["One", { "aria-selected": "true" }], ["Two", { "aria-selected": "false" }], ["Three", { "aria-selected": "false" }]];
/** What React draws of these buttons; each click is written in `done`. */
const drawn = (buttons, done) => buttons.map(([name, own]) => { const { class: className, form, ...rest } = own; return h("button", { key: name, ...rest, ...(className ? { className } : {}), onClick: (event) => done.push([name, event.detail]) }, name); });
/** Stands for React without starting it: only the props left on the tag, and a listener. */
const taken = (button, done, name = button.textContent) => { button.__reactProps$x = {}; button.addEventListener("click", () => done.push(name)); };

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

test("ET-7 never replayed: a link, a field, a form's button, a favourite, a button without a state", () => {
  for (const own of [{}, { "aria-pressed": "false", form: "first-clubs" }, { "aria-pressed": "false", class: "research-bookmark home-star" }, { "aria-pressed": "false", "data-no-early-tap": "" }]) {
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
  assert.ok(Buffer.byteLength(earlyTapScript) < 6000);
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
