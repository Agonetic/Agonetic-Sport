import test from "node:test";
import assert from "node:assert/strict";
import { React, renderToStaticMarkup } from "./support/render-component.mjs";
import { tree } from "./support/render-tree.mjs";
import { translate } from "../dashboard/frontend/src/i18n/engine.js";
import { localeOf } from "../dashboard/frontend/src/i18n/config.js";

for (const [lang, heading, country, missing] of [
  ["fr", "Diffusion", "États-Unis", "Aucun diffuseur officiel répertorié"],
  ["it", "Diretta", "Stati Uniti", "Nessuna emittente ufficiale indicata"],
  ["nl", "Uitzending", "Verenigde Staten", "Geen officiële zender vermeld"],
]) {
  test(lang + " broadcast labels separate the US name with and without a domestic channel", async () => {
    const { default: messages } = await import("../dashboard/frontend/src/i18n/messages-core/" + lang + ".js");
    const i18n = { lang, locale: localeOf(lang), t: (key, vars) => translate(messages, key, vars, lang) };
    const { MatchBroadcastStrip } = tree({
      "i18n/I18nProvider.jsx": { useI18n: () => i18n },
      "hooks/useBroadcastCountry.js": () => ({ country: "USA", autoCountry: "USA" }),
    })("components/MatchBroadcast.jsx");
    for (const available of [false, true]) {
      const match = { broadcasts: { [available ? "USA" : "FRA"]: ["canal_plus"] } };
      const html = renderToStaticMarkup(React.createElement(MatchBroadcastStrip, { match }));
      assert.equal(html.match(/data-country="USA" aria-label="([^"]+)"/)[1], heading + " (" + country + ")");
      assert.equal(html.includes(missing + " (" + country + ")."), !available);
      assert.equal(html.includes(">Canal+<"), available);
    }
  });
}
