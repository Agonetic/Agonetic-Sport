// A page of a few tags for the script that stands in every page's head (services/early-tap.js): a click goes down and up, a
// clock is run by hand, and React's real start can be made on it. Suites: early-tap.test.mjs, early-input.test.mjs.
import path from "node:path";
import { createRequire } from "node:module";
import { React, root } from "./render-component.mjs";

const local = createRequire(path.join(root, "dashboard/package.json"));
const { earlyTapScript } = await import("../../dashboard/frontend/src/services/early-tap.js").catch(() => ({}));

export class Click {
  constructor(type, from = {}) { this.type = type; this.detail = from.detail ?? 0; this.clientX = from.clientX ?? 0; this.clientY = from.clientY ?? 0; this.bubbles = true; this.isTrusted = false; this.timeStamp = 0; this.button = 0; }
  stopPropagation() { this.stopped = true; }
  stopImmediatePropagation() { this.stopped = this.over = true; }
  preventDefault() { this.defaultPrevented = true; }
}
/** A page of buttons as the server sends them: `buttons` = [name, attributes]; the script in its head; a clock run by hand. */
export function page(buttons, { app } = {}) {
  let clock = 0, timers = [], ids = 0;
  const hearing = () => { const all = []; return { all, addEventListener(type, act, options) { const capture = options === true || !!options?.capture; if (!all.some((l) => l.type === type && l.act === act && l.capture === capture)) all.push({ type, act, capture, once: !!options?.once }); }, removeEventListener(type, act) { const at = all.findIndex((l) => l.type === type && l.act === act); if (at >= 0) all.splice(at, 1); } }; };
  const window = { ...hearing(), HTMLIFrameElement: class {}, innerHeight: 800, location: new URL("https://site.example/") };
  const document = { ...hearing(), nodeType: 9, nodeName: "#document", activeElement: null, oninput: null, childNodes: [], parentNode: null, defaultView: window };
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
  // A field keeps what it shows apart from its attribute, as a browser does.
  class Field { get value() { return this.shows ?? this.own.value ?? ""; } set value(text) { this.shows = String(text); } get defaultValue() { return this.own.value ?? ""; } set defaultValue(text) { this.own.value = String(text); } }
  const state = {
    Field, field: (own = {}) => { const one = tag("input", { type: "search", "aria-label": "Search", value: "", ...own }); Object.defineProperty(one, "type", { get: () => one.own.type, set: (type) => (one.own.type = type), configurable: true }); return Object.setPrototypeOf(one, Field.prototype); },
    document, window, main, tag, scrollY: 0, comment: (data) => node(8, { nodeName: "#comment", data }),
    button: (name) => document.querySelectorAll("button").find((one) => one.textContent === name),
    tap(name, more = {}) { const event = Object.assign(new Click("click"), { isTrusted: true, detail: 1, clientX: 40, clientY: 115, timeStamp: clock }, more); (typeof name === "string" ? this.button(name) : name).dispatchEvent(event); },
    say(type, event = {}) { for (const one of [...window.all]) if (one.type === type) one.act({ type, isTrusted: true, ...event }); },
    pass(ms) { const until = clock + ms; for (;;) { timers.sort((a, b) => a.at - b.at); if (!timers.length || timers[0].at > until) break; const next = timers.shift(); clock = next.at; next.act(); } clock = until; },
    waiting: () => timers.length,
    async start(tree) {
      const before = { window: globalThis.window, document: globalThis.document, IS_REACT_ACT_ENVIRONMENT: globalThis.IS_REACT_ACT_ENVIRONMENT };
      Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
      const restore = () => {
        for (const key of Object.keys(before)) before[key] === undefined ? delete globalThis[key] : (globalThis[key] = before[key]);
      };
      const errors = [];
      let drawing;
      try {
        // Flush the work React can perform now. A lazy boundary can still be waiting
        // for its module. Only pass() advances the page's actual replay deadline.
        await React.act(async () => {
          drawing = local("react-dom/client").hydrateRoot(main, tree, { onRecoverableError: (error) => errors.push(error.message) });
        });
      } catch (error) {
        restore();
        throw error;
      }
      return { errors, async end() {
        try { await React.act(async () => drawing.unmount()); }
        finally { restore(); }
      } };
    },
  };
  const later = (act, ms = 0) => { timers.push({ act, at: clock + ms, id: ++ids }); return ids; };
  new Function("page", "document", "addEventListener", "innerHeight", "location", "performance", "setTimeout", "clearTimeout", "requestAnimationFrame", "HTMLInputElement", "InputEvent", `with (page) { ${earlyTapScript} }`)(state, document, (...all) => window.addEventListener(...all), 800, window.location, { now: () => clock }, later, (id) => { timers = timers.filter((one) => one.id !== id); }, (act) => later(act, 16), state.Field, class extends Click { constructor(type) { super(type); } });
  return state;
}
/** Stands for React without starting it: only the props left on the tag, and a listener. */
export const taken = (button, done, name = button.textContent) => { button.__reactProps$x = {}; button.addEventListener("click", () => done.push(name)); };
