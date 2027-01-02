// What is typed, and what a button without a state is asked, before the page's code runs
// (docs/audits/2026-12-26/FAILURE_MODES_EARLY_INPUT.md, EI-1 to EI-8). The page of tags is the one of early-tap.test.mjs.
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { readdirSync, readFileSync } from "node:fs";
import { React, root } from "./support/render-component.mjs";
import { Click, page, taken } from "./support/early-page.mjs";

const { CLOSED, NEVER } = await import("../dashboard/frontend/src/services/early-tap.js");
const h = React.createElement;
const source = path.join(root, "dashboard/frontend/src");

const field = (p, own) => { const one = p.main.appendChild(p.field(own)); p.document.activeElement = one; return one; };
const type = (p, one, text) => { one.shows = text; const event = new Click("input"); event.isTrusted = true; one.dispatchEvent(event); };
test("a paste supersedes an earlier tap before hydration, a synthetic replay does not", () => {
  for (const trusted of [false, true]) {
    const p = page([["Next", { "aria-expanded": "false" }]]), done = [], input = field(p);
    p.tap("Next");
    input.shows = "new search";
    input.dispatchEvent(Object.assign(new Click("input"), { inputType: "insertFromPaste", isTrusted: trusted }));
    taken(p.button("Next"), done);
    p.pass(10_000);
    assert.deepEqual(done, trusted ? [] : ["Next"]);
  }
});
/** Stands for React: the props on the tag, the last value it wrote or read, and a listener that hears only another one. */
const take = (one, told) => {
  const { get, set } = Object.getOwnPropertyDescriptor(one.constructor.prototype, "value");
  let last = one.value;
  one.__reactProps$x = {};
  Object.defineProperty(one, "value", { configurable: true, get() { return get.call(this); }, set(text) { last = text; set.call(this, text); } });
  one.addEventListener("input", () => { if (one.value !== last) { last = one.value; told.push(one.value); } });
};

for (const delayed of [false, true]) {
  test("EI-1 React hears the whole search once when it attaches " + (delayed ? "after the first replay" : "before replay"), { timeout: 5000 }, async () => {
    const p = page([]), told = [], one = field(p);
    let release, committed, suspended = delayed;
    const gate = new Promise((resolve) => { release = resolve; });
    const ready = new Promise((resolve) => { committed = resolve; });
    function Search() {
      if (suspended) throw gate;
      const [text, setText] = React.useState(""), [drawn, again] = React.useState(false);
      React.useEffect(() => { if (drawn) committed(); else again(true); }, [drawn]);
      return h("input", { type: "search", "aria-label": "Search", value: text,
        onChange: (event) => { told.push(event.target.value); setText(event.target.value); } });
    }
    type(p, one, "m"); type(p, one, "mb");
    p.pass(1000);
    const react = await p.start(h(Search));
    try {
      if (!delayed) await ready;
      assert.deepEqual([one.value, told], ["mb", []], "React cannot erase typing on its first draw");
      await React.act(async () => p.pass(60));
      if (delayed) {
        assert.deepEqual([one.value, told, p.waiting()], ["mb", [], 1]);
        suspended = false;
        await React.act(async () => release());
        await ready;
      }
      // React is attached now. Only the fixture clock can fire another pending replay.
      for (let turn = 0; turn < 3 && p.waiting(); turn++) await React.act(async () => p.pass(60));
      assert.deepEqual([one.value, told, p.waiting()], ["mb", ["mb"], 0]);
      await React.act(async () => type(p, one, "mba"));
      await React.act(async () => p.pass(60_000));
      assert.deepEqual([one.value, told], ["mba", ["mb", "mba"]], "a live field keeps handling new letters");
      assert.deepEqual(react.errors, []);
      one.value = "";
      assert.equal(one.value, "", "the page can still write afterwards");
    } finally { await react.end(); }
  });
}

test("EI-1 nothing is written in the field while a word is being typed: a keyboard may hold it", () => {
  const p = page([]), told = [], one = field(p);
  type(p, one, "mb");
  let writes = 0;
  Object.defineProperty(one, "shows", { get: () => "mb", set: () => writes++ });
  take(one, told);
  one.value = "";
  p.pass(100);
  assert.deepEqual([told, writes], [["mb"], 0]);
});

test("EI-2 React stops the event on its way, the part is not ready: told again later; a code that never comes ends it", () => {
  const p = page([]), told = [], one = field(p), way = { type: "input", act: (event) => event.stopPropagation(), capture: true };
  type(p, one, "mb");
  take(one, told);
  p.document.all.push(way);
  p.pass(200);
  assert.deepEqual([told, p.waiting()], [[], 1]);
  p.document.all.splice(p.document.all.indexOf(way), 1);
  p.pass(60);
  assert.deepEqual([told, p.waiting()], [["mb"], 0]);
  const never = page([]), late = field(never), heard = [];
  type(never, late, "mb");
  never.pass(20_000);
  assert.equal(never.waiting(), 0);
  // Twenty seconds: React's writing is still held off, and is what tells.
  take(late, heard);
  late.value = "";
  assert.equal(late.value, "mb");
  never.pass(60);
  assert.deepEqual(heard, ["mb"]);
});

test("EI-3 the field drawn anew: the only one of its name gets the letters; two of them, or one already typed in, none", () => {
  for (const [names, want, own] of [[["Search"], ["mb"]], [["Search", "Search"], []], [["Else"], []], [["Search"], [], "x"]]) {
    const p = page([]), told = [], one = field(p);
    type(p, one, "mb");
    p.main.childNodes.splice(0).forEach((old) => (old.parentNode = null));
    for (const name of names) { const anew = field(p, { "aria-label": name }); if (own) anew.value = own; take(anew, told); }
    p.pass(100);
    assert.deepEqual(told, want);
  }
});

test("EI-4 the visitor went on, or the page has something else to show: the letters go as before", () => {
  const after = (change, own) => { const p = page([]), told = [], one = field(p, own); type(p, one, "mb"); change(p, one); take(one, told); one.value = one.defaultValue; p.pass(20_000); assert.equal(p.waiting(), 0); return [told.length, one.value]; };
  assert.deepEqual(after(() => {}), [1, "mb"]);
  assert.deepEqual(after((p) => (p.window.location.pathname = "/players")), [0, ""]);
  assert.deepEqual(after((p) => (p.window.location.search = "?id=other")), [0, ""]);
  assert.deepEqual(after((p) => (p.document.activeElement = p.main)), [1, "mb"], "a filter keeps its letters");
  assert.deepEqual(after((p) => (p.document.activeElement = p.main), { role: "combobox" }), [0, ""], "no list over what is read now");
  assert.deepEqual(after((p, one) => type(p, one, "")), [0, ""]);
  const p = page([]), told = [], one = field(p);
  type(p, one, "mb");
  take(one, told);
  one.value = "remembered";
  p.pass(20_000);
  assert.deepEqual([told, one.value], [[], "remembered"]);
});

test("EI-5 only a field one types words in: no password, no box to tick, nothing a window or a mark holds", () => {
  for (const own of [{ type: "password" }, { type: "checkbox" }, { type: "hidden" }, { "data-no-early-tap": "" }]) {
    const p = page([]);
    type(p, field(p, own), "x");
    assert.equal(p.waiting(), 0, JSON.stringify(own));
  }
  const p = page([]), one = field(p);
  one.value = "x";
  one.dispatchEvent(new Click("input"));
  assert.equal(p.waiting(), 0, "written by the page's own code");
});

test("EI-6 a button without a state is answered once, and not when what is written around it changed", () => {
  const after = (change = () => {}) => {
    const p = page([]), done = [], nav = p.main.appendChild(p.tag("nav", { "aria-label": "Pages" }, ["1–20 / 215"]));
    const next = nav.appendChild(p.tag("button", {}, ["Next"]));
    p.tap(next); p.pass(400); p.tap(next); p.pass(60);
    change(p, nav, next);
    taken(next, done);
    p.pass(20_000);
    return done.length;
  };
  assert.equal(after(), 1, "an impatient double tap turns one page");
  assert.equal(after((p, nav) => (nav.childNodes[0].data = "1–24 / 215")), 1, "a taller window shows more rows");
  assert.equal(after((p, nav) => (nav.childNodes[0].data = "1–20 / 215 in Spain")), 0, "the pages of something else");
  assert.equal(after((p) => (p.scrollY = 600)), 0);
  assert.equal(after((p) => p.tap(p.main)), 0);
});

test("EI-7 on a page where one pays, signs in or sends, a button without a state is not kept", () => {
  for (const [at, want] of [["/offres", 0], ["/en/offres/", 0], ["/compte", 0], ["/ru/connexion", 0], ["/retractation", 0], ["/rapport", 0], ["/agon", 0], ["/de/agon/", 0], ["/agon/0b9f3c1e", 0], ["/autoriser", 0], ["/es/autoriser/connexion", 0], ["/joueurs", 1], ["/clubs", 1]]) {
    const p = page([["Two", {}]]);
    p.window.location.pathname = at;
    p.tap("Two");
    assert.equal(p.waiting(), want, at);
  }
});

/* What each of these files writes, and why no early tap can do it. A new one must say so here. */
const WRITERS = {
  "components/AccountEntry.jsx": "drawn once the session is read, never by the server",
  "components/AccountParts.jsx": "closed page",
  "components/account/AccountKeys.jsx": "closed page",
  "components/AssistantChat.jsx": "closed page",
  "components/account/AccountFantasySection.jsx": "closed page",
  "components/PlanChoice.jsx": "closed page",
  "components/PlanOrder.jsx": "closed page",
  "views/SignInPage.jsx": "closed page",
  "views/ReportPage.jsx": "closed page",
  "components/WithdrawalForm.jsx": "closed page",
  "components/HomeFollowing.jsx": "favourite",
  "components/ResearchUI.jsx": "favourite",
  "components/PageFeedback.jsx": "form",
  "components/ShotZones.jsx": "mark",
  "components/CopyButton.jsx": "mark",
  "components/DossierLive.jsx": "mark",
  "components/WikiExplorer.jsx": "mark",
};
test("EI-8 every file that pays, signs out, sends, copies or leaves the site is known, and closed to early taps", () => {
  const files = readdirSync(source, { recursive: true }).filter((name) => name.endsWith(".jsx")).map((name) => name.replaceAll(path.sep, "/"));
  const writes = /navigator\s*\??\.\s*(clipboard|share)\b|window\.(open|print)\(|\bsignOut\b|\bcheckout\(|\bportal\(|orderPlan|toggleFavorite\(|method: "(POST|PUT|DELETE|PATCH)"|location\.(assign|replace)\(|location(\.href)? = /;
  const found = files.filter((name) => writes.test(readFileSync(path.join(source, name), "utf8")));
  assert.deepEqual(found.filter((name) => !WRITERS[name]), [], "say here why an early tap cannot do it, or put data-no-early-tap on the button");
  for (const [name, why] of Object.entries(WRITERS)) {
    const text = readFileSync(path.join(source, name), "utf8");
    if (why === "mark") for (const part of text.split("<button").slice(1)) if (/clipboard|onCopyLink|handleCopy/.test(part.split("</button>")[0])) assert.match(part.split(">")[0] + part.split("</button>")[0], /data-no-early-tap/, name);
    if (why === "form") assert.match(text, /<form\b[\s\S]*onSubmit/, name);
  }
  for (const name of ["offres", "compte", "connexion", "retractation", "rapport", "agon", "autoriser"]) assert.match(`/${name}`, new RegExp(CLOSED));
  assert.match(NEVER, /dialog/);
});
