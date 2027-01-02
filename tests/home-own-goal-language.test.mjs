// S078-06: beside the scorer, the match of the week says « own goal » in the visitor's language. The home page never
// loads the details pack (td gives the key back there), so the text is one of the core pack.
import test from "node:test";
import assert from "node:assert/strict";
import { defaultI18nContext } from "./support/render-component.mjs";
import { featuredMatch } from "./support/featured-match.mjs";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";
import { loadMessages, translate } from "../dashboard/frontend/src/i18n/engine.js";

let i18n;
const render = await featuredMatch({
  goals: [{ side: "home", player: "Buteur", minute: 12, shotId: "s1", ownGoal: true }],
  shotMinute: (g) => `${g.minute}′`,
  useI18n: () => i18n,
});

test("an own goal of the match of the week is marked in each of the eight languages", async () => {
  const marks = {};
  for (const lang of SUPPORTED_LANGUAGES) {
    const messages = await loadMessages(lang);
    i18n = { ...defaultI18nContext, lang, t: (key, vars) => translate(messages, key, vars), td: (key) => key };
    const html = render();
    marks[lang] = html.match(/Buteur 12′\s*(.*?)<\/button>/)[1];
  }
  assert.deepEqual(marks, { fr: "(csc)", en: "(OG)", es: "(p.p.)", pt: "(GC)", de: "(ET)", nl: "(e.d.)", it: "(aut.)", ru: "(аг)" });
});
