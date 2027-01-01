// S090-21: a language whose texts do not come (server fault, connection cut). The menu said « English » over French texts,
// and choosing English again asked for nothing. The page keeps its language, and the next choice asks again.
import test from "node:test";
import assert from "node:assert/strict";
import { openPage } from "./support/drive-component.mjs";
import { compile, React, src } from "./support/render-component.mjs";

const fr = { __esModule: true, default: { "test.word": "mot" } };

/** The language engine and its provider as a browser has them, on a real React root that draws nothing. */
async function site(t, answers, saved = null) {
  const { place } = openPage(t);
  const asked = [], stored = [], frames = [];
  const own = {
    requestAnimationFrame: (run) => frames.push(run),
    cancelAnimationFrame: (id) => { if (id) frames[id - 1] = null; },
  };
  const before = Object.keys(own).map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)]);
  Object.assign(globalThis, own);
  t.after(() => {
    for (const [name, desc] of before) desc ? Object.defineProperty(globalThis, name, desc) : delete globalThis[name];
  });
  t.mock.method(globalThis, "fetch", async (url) => (asked.push(url), answers.shift()()));
  document.documentElement.lang = "fr";
  document.readyState = "complete";

  const config = await src("i18n/config.js");
  const extra = { getCachedExtra: () => null, hasExtraConsumer: () => false, loadExtraMessages: async () => ({}), subscribeExtra: () => () => {} };
  const engine = await compile("i18n/engine.js", {
    "./config.js": config,
    "./messages-core/fr.js": fr,
    "./messages-loader.js": await src("i18n/messages-loader.browser.js"),
    "./extra-registry.js": extra,
    "./region-names.js": {},
  });
  const { I18nProvider, useI18n } = await compile("i18n/I18nProvider.jsx", {
    "./config.js": config,
    "./engine.js": engine,
    "./messages-core/fr.js": fr,
    "./extra-registry.js": extra,
    "./details-registry.js": await src("i18n/details-registry.js?switch"), // its own: no page here reads the details
    "../services/local-preferences.js": { applyLanguage: (lang) => stored.push(lang), readStoredLanguage: () => saved },
    "../services/user-preferences.js": { preferencesChanged() {} },
  });
  const { default: Picker } = await compile("components/LanguagePicker.jsx", {
    "../hooks/useChoiceMenu.js": await src("hooks/useChoiceMenu.js"),
    "../i18n/config.js": config, "../i18n/I18nProvider.jsx": { useI18n },
    "lucide-react": { ChevronDown: () => null, Globe: () => null },
  });
  let i18n, menu;
  function Page() {
    i18n = useI18n();
    menu = Picker({});
    return null;
  }
  await place()(React.createElement(I18nProvider, { initialMessages: fr.default }, React.createElement(Page)));
  return {
    asked,
    flushFrames: () => React.act(async () => { for (const run of frames) run?.(); }),
    async pick(lang) {
      await React.act(() => menu.props.children[0].props.onClick());
      const option = menu.props.children[1].props.children.find((item) => item.props["data-lang-option"] === lang);
      await React.act(() => option.props.onClick());
    },
    choose: (lang) => React.act(() => i18n.setLanguage(lang)),
    page: () => ({ menu: i18n.lang, html: document.documentElement.lang, word: i18n.t("test.word"), stored: stored.at(-1), loading: i18n.loading }),
  };
}

for (const [fault, answer] of [
  ["a server fault", () => ({ ok: false, status: 503 })],
  ["a connection cut", () => { throw new TypeError("Failed to fetch"); }],
])
  test(`${fault}: the page keeps its language, and the same choice made again works`, async (t) => {
    const { asked, choose, page } = await site(t, [answer, () => ({ ok: true, json: async () => ({ "test.word": "word" }) })]);
    await choose("en");
    assert.deepEqual(page(), { menu: "fr", html: "fr", word: "mot", stored: undefined, loading: false });
    await choose("en");
    assert.deepEqual(page(), { menu: "en", html: "en", word: "word", stored: "en", loading: false });
    assert.deepEqual(asked, ["/i18n/core/en.json", "/i18n/core/en.json"]);
  });

const english = () => ({ ok: true, json: async () => ({ "test.word": "word" }) });

test("picking the displayed language cancels a slower menu choice", async (t) => {
  const pending = Promise.withResolvers();
  const { pick, page } = await site(t, [() => pending.promise]);
  await pick("en");
  assert.equal(page().loading, true);
  await pick("fr");
  await React.act(async () => pending.resolve(english()));
  assert.deepEqual(page(), { menu: "fr", html: "fr", word: "mot", stored: "fr", loading: false });
});

test("a delayed correction from storage yields to a new choice", async (t) => {
  const { choose, page, flushFrames, asked } = await site(t, [english, english], "de");
  await choose("en");
  await flushFrames();
  assert.equal(page().menu, "en");
  assert.equal(page().stored, "en");
  assert.deepEqual(asked, ["/i18n/core/en.json"]);
});

test("without another choice the delayed correction still restores the saved language", async (t) => {
  const { page, flushFrames } = await site(t, [english], "en");
  await flushFrames();
  assert.equal(page().menu, "en");
});
