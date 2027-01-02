import test from "node:test";
import assert from "node:assert/strict";
import { compile, React, renderToStaticMarkup } from "./support/render-component.mjs";
import { SUPPORTED_LANGUAGES } from "../dashboard/frontend/src/i18n/config.js";
import { legalPageCopy } from "../dashboard/frontend/src/i18n/legal-server.js";
import * as identity from "../dashboard/frontend/src/content/legal-identity.js";
import * as changes from "../dashboard/frontend/src/content/legal-plan-changes.js";
import { saleTermsRegion } from "../dashboard/frontend/src/content/legal-regions.js";
import * as accountSwitch from "../dashboard/frontend/src/services/account-switch.js";
import { accessTo, levelNow } from "../dashboard/frontend/src/services/plan-access.js";

const legal = await compile("components/Legal.jsx", { "../content/legal-identity.js": identity });
test.beforeEach(t => {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "React");
  globalThis.React = React;
  t.after(() => descriptor ? Object.defineProperty(globalThis, "React", descriptor) : delete globalThis.React);
});
const parts = {
  "../components/Legal.jsx": legal,
  "next/link": ({ href, children }) => React.createElement("a", { href }, children),
};
const saleParts = await compile("content/legal-sale-shared.jsx", parts);
async function notice(file, key) {
  return (await compile("content/legal-" + file + ".jsx", {
    ...parts,
    "../services/account-switch.js": accountSwitch,
    "./legal-sale-shared.jsx": saleParts,
    "./legal-plan-changes.js": changes,
  }))[key];
}

const privacy = () => notice("privacy", "privacy");
const section = (doc, id) => renderToStaticMarkup(doc.sections.find(item => item.id === id).body)
  .replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

test("all sales contracts link to withdrawal and the same two legal notices", async () => {
  for (const [file, name] of [["sale", "sale"], ["sale-uk", "saleUk"], ["sale-us", "saleUs"], ["sale-intl", "saleIntl"]]) {
    const doc = await notice(file, name);
    assert.deepEqual(doc.siblings.map(link => link.path), ["/conditions-utilisation/", "/confidentialite/"]);
    const html = doc.sections.map(item => renderToStaticMarkup(item.body)).join("");
    assert.match(html, /href="\/retractation"/, file);
    if (doc.language === "en") {
      assert.match(html, /<caption[^>]*>Plans and prices<\/caption>/, file);
      assert.match(html, /href="\/retractation">Withdraw from contract here<\/a>/, file);
    }
  }
});

test("Swiss buyers get the international terms throughout the page", async () => {
  const doc = await notice("sale-intl", "saleIntl");
  assert.equal(saleTermsRegion("CH"), "intl");
  for (const lang of SUPPORTED_LANGUAGES) {
    const copy = legalPageCopy(doc.path, lang) || doc;
    for (const text of [copy.description, copy.intro]) {
      assert.doesNotMatch(text, /outside Europe\b/i);
      assert.match(text, /EU\b.*EEA\b/);
    }
  }
});

test("deletion steps and localized summaries cover renewal before deletion", async () => {
  const renewal = { fr: /renouvellement/i, en: /renewal/i, es: /renovación/i, de: /verlängerung/i,
    it: /rinnovo/i, nl: /verlenging/i, pt: /renovação/i, ru: /продлени/i };
  for (const [doc, id] of [[await privacy(), "supprimer"], [await notice("terms", "terms"), "compte"]]) {
    assert.match(section(doc, id), renewal.fr);
    for (const lang of SUPPORTED_LANGUAGES) {
      const index = doc.facts.findIndex(fact => fact.section === id);
      assert.match(legalPageCopy(doc.path, lang)?.facts[index][1] ?? doc.facts[index].value, renewal[lang]);
    }
  }
});

test("the privacy notice distinguishes public pages from tools with restricted access", async () => {
  const visitor = levelNow({ status: "signed-out" }, "on");
  assert.equal(accessTo("matchAnalysis", visitor), "locked");
  const text = section(await privacy(), "sans-compte");
  assert.doesNotMatch(text, /tout le site sans compte/);
  assert.match(text, /pages publiques.*sans compte.*certains outils.*abonnement/i);
});

test("privacy covers synced settings and language kept after sign-out", async () => {
  const account = section(await privacy(), "avec-un-compte");
  assert.match(account, /langue.*notifications.*[Ff]antasy/);
  assert.match(account, /déconnexion.*thème.*langue/);
});

test("country lookup and form limits explain their different uses of the IP address", async () => {
  const doc = await privacy();
  const visitors = section(doc, "sans-compte");
  assert.match(visitors, /adresse IP.*mémoire.*rétractation/);
  assert.doesNotMatch(section(doc, "cookies"), /Le site ne lit pas et ne garde pas votre adresse IP/);
});
