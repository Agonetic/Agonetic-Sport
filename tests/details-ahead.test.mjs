// The longer texts of a match, a player or a club in a language other than French (DA-1 to DA-5). They were asked for once the page's
// code had come, and a lost file was never asked again: the page showed French meanwhile, or for the rest of the visit.
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import path from "node:path";
import { compile, React, root, src } from "./support/render-component.mjs";

const { createRoot } = createRequire(path.join(root, "dashboard/package.json"))("react-dom/client");
const FR = { "a.word": "mot" }, EN = { "a.word": "word" };
const given = () => ({ ok: true, json: async () => EN });
const lost = () => Promise.reject(new TypeError("Failed to fetch"));
const { setTimeout: later } = globalThis;
const rest = (ms = 5) => new Promise((done) => later(done, ms));
let copy = 0;

/** A page of the site, its registry of longer texts, and what the browser would send it. */
async function site(t, answers, lang = "en") {
  const heard = {};
  const target = {
    addEventListener: (name, run) => (heard[name] ||= new Set()).add(run),
    removeEventListener: (name, run) => heard[name]?.delete(run),
  };
  const document = { ...target, nodeType: 9, activeElement: null, cookie: "", readyState: "complete" };
  const element = (name) => ({ addEventListener() {}, removeEventListener() {}, nodeType: 1, nodeName: name, tagName: name, ownerDocument: document, namespaceURI: "http://www.w3.org/1999/xhtml", style: {}, textContent: "", setAttribute() {}, removeAttribute() {}, getRootNode: () => document });
  document.createElement = element;
  document.documentElement = Object.assign(element("HTML"), { lang });
  document.body = element("BODY");
  const asked = [];
  const window = { ...target, document, location: { origin: "https://site.test" }, HTMLIFrameElement: class {}, HTMLElement: class {} };
  document.defaultView = window;
  const own = { window, document, IS_REACT_ACT_ENVIRONMENT: true, fetch: async (url) => (asked.push(url), (answers.shift() || given)()) };
  const before = Object.fromEntries(Object.keys(own).map((name) => [name, globalThis[name]]));
  Object.assign(globalThis, own);
  const details = await src(`i18n/details-registry.js?ahead${copy++}`);
  const config = await src("i18n/config.js");
  const core = { __esModule: true, default: {} };
  const { I18nProvider, useI18n } = await compile("i18n/I18nProvider.jsx", {
    "./config.js": config,
    "./engine.js": { setActiveLocale() {}, loadCoreMessages: async () => ({}), translate: (_, key) => key },
    "./messages-core/fr.js": core,
    "./extra-registry.js": { getCachedExtra: () => null, hasExtraConsumer: () => false, loadExtraMessages: async () => ({}), subscribeExtra: () => () => {} },
    "./details-registry.js": details,
    "../services/local-preferences.js": { applyLanguage() {}, readStoredLanguage: () => null },
    "../services/user-preferences.js": { preferencesChanged() {} },
  });
  let draws = 0, word;
  const Page = () => ((word = useI18n().td("a.word")), draws++, null);
  const renderer = createRoot(element("DIV"));
  const act = (run) => React.act(async () => (await run?.(), await rest()));
  await act(() => renderer.render(React.createElement(I18nProvider, { initialLang: lang, initialMessages: {} }, React.createElement(Page))));
  const close = () => act(() => renderer.unmount());
  t.after(async () => {
    await close();
    Object.assign(globalThis, before);
  });
  const send = (name, event) => act(() => [...(heard[name] || [])].forEach((run) => run(event)));
  const tap = (search, more = {}) => {
    const link = { origin: "https://site.test", search, ...more.link };
    return send("click", { target: { closest: () => link }, ...more.keys });
  };
  return { asked, details, tap, send, act, close, word: () => word, draws: () => draws, heard, code: () => act(() => details.registerFallbackDetails(FR)) };
}

test("DA-1: the texts are asked for at the tap, once, and the opened page starts in its language", async (t) => {
  const page = await site(t, []);
  await page.tap("?season=2026%2F2027&id=p_v0181635");
  assert.deepEqual(page.asked, ["/i18n/details/en.json"]);
  await page.code();
  assert.equal(page.word(), "word");
  assert.equal(page.asked.length, 1);
});

test("DA-2: the page being left is not drawn again for them, and a list that reads them is told", async (t) => {
  const page = await site(t, []);
  const draws = page.draws();
  await page.tap("?id=m_3qap9x");
  assert.equal(page.asked.length, 1);
  assert.equal(page.draws(), draws);
  await page.act(() => page.details.loadDetails("en"));
  assert.ok(page.draws() > draws);
  assert.equal(page.asked.length, 1);
});

test("DA-3: nothing is asked for another page, another site or a new tab", async (t) => {
  const page = await site(t, []);
  await page.tap("?view=all");
  await page.tap("?id=p_v0181635", { keys: { metaKey: true } });
  await page.tap("?id=p_v0181635", { link: { origin: "https://elsewhere.test" } });
  assert.deepEqual(page.asked, []);
});

test("DA-3b: nothing is asked for in French", async (t) => {
  const french = await site(t, [], "fr");
  await french.tap("?id=p_v0181635");
  assert.deepEqual(french.asked, []);
});

test("DA-4: a lost file is asked again, and the page comes to its language", async (t) => {
  const page = await site(t, [lost, lost]);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
  await React.act(async () => { page.details.registerFallbackDetails(FR); await settle(); });
  assert.equal(page.asked.length, 1);
  await React.act(async () => { t.mock.timers.tick(1_000); await settle(); });
  assert.equal(page.asked.length, 2);
  await React.act(async () => { t.mock.timers.tick(3_000); await settle(); });
  assert.equal(page.asked.length, 3);
  assert.equal(page.word(), "word");
  await React.act(async () => { t.mock.timers.tick(60_000); await settle(); });
  assert.equal(page.asked.length, 3);
  t.mock.timers.reset();
});

test("DA-5: a line back after the last try asks once more, and a closed page asks nothing", async (t) => {
  const page = await site(t, Array(5).fill(lost));
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
  await React.act(async () => { page.details.registerFallbackDetails(FR); await settle(); });
  for (const wait of [1_000, 3_000, 9_000, 27_000, 60_000]) await React.act(async () => { t.mock.timers.tick(wait); await settle(); });
  assert.equal(page.asked.length, 5);
  await React.act(async () => { [...page.heard.online].forEach((run) => run()); await settle(); });
  assert.equal(page.asked.length, 6);
  assert.equal(page.word(), "word");
  assert.equal(page.heard.online.size, 0);
  t.mock.timers.reset();
});

test("reconnecting during the first download keeps the entire retry schedule", async (t) => {
  const pending = Promise.withResolvers();
  const page = await site(t, [() => pending.promise, lost, lost, lost, given]);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  try {
    await page.code();
    await page.send("online");
    await page.send("online");
    assert.equal(page.asked.length, 1);
    await page.act(() => pending.resolve({ ok: false }));
    for (const [index, delay] of [1_000, 3_000, 9_000, 27_000].entries()) {
      await page.act(() => t.mock.timers.tick(delay));
      assert.equal(page.asked.length, index + 2);
    }
    assert.equal(page.word(), "word");
  } finally {
    t.mock.timers.reset();
  }
});
