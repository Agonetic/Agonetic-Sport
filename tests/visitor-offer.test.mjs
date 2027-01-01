// The offer as a visitor's country sees it. hugo, 31 December 2026: prices are in roubles in Russia. No payment is
// possible from there yet: Stripe's answer for a card issued in Russia is a refusal, and since 25 January 2026 a company
// of the Union may not connect to Mir or SBP (Regulation 833/2014, article 5ac).
//
// Failure modes and expected outcomes:
//  VO-1 The pages are the same files for every country, kept at the edge: /offres drawn once in euros would be served in
//       Russia, or once in roubles everywhere. Expected: the proxy sends each country with prices of its own to a page of
//       its own, on a soft navigation too, and every other visitor to the page there was.
//  VO-2 That internal address leaks. Expected: a direct visit to it goes back to /offres.
//  VO-3 A lock on another page still says euros. Expected: the cookie the proxy sets tells the browser, and goes once the
//       visitor is elsewhere (a VPN). Nothing is written for the other countries.
//  VO-4 A price in roubles beside a button that ends on a refused card. Expected: no button to buy, no trial, no terms of
//       a sale; what the visitor can do (a free account, their own subscription) stays.
//  VO-5 Another country's page moves. Expected: euros, the buttons and the trial as before.
//  VO-6 « 599 RUB », « 599,00 ₽ ». Expected: « 599 ₽ », in the way of the language read.
import test from "node:test";
import assert from "node:assert/strict";
import { compile, defaultI18nContext, React, renderToStaticMarkup } from "./support/render-component.mjs";
import * as i18nConfig from "../dashboard/frontend/src/i18n/config.js";
import * as homePrefs from "../dashboard/frontend/src/services/home-bootstrap-preferences.js";
import * as playerMatchesPage from "../dashboard/frontend/src/services/player-matches-page.js";
import * as viewPages from "../dashboard/frontend/src/services/view-pages.js";
import * as planAccess from "../dashboard/frontend/src/services/plan-access.js";
import { publicPathname } from "../dashboard/frontend/src/services/route-data.js";
import * as grid from "../dashboard/shared/plan-access.js";
import { plansCopy } from "../dashboard/frontend/src/i18n/plans-server.js";
import * as visitorOffer from "../dashboard/frontend/src/services/visitor-offer.js";

const { OFFER_COOKIE, OFFERS, offerOf, priceText } = visitorOffer;
const h = React.createElement;
globalThis.React = React; // Some components leave it to the build.
const plain = (text) => text.replace(/[\u00a0\u202f]/g, " ");

async function loadProxy() {
  const answer = (kind) => (url, init) => {
    const set = [];
    return { kind, path: new URL(url).pathname + new URL(url).search, init, set, cookies: { set: (name, value, options) => set.push({ name, value, ...options }) } };
  };
  const { proxy } = await compile("../proxy.js", {
    "next/server": { NextResponse: { rewrite: answer("rewrite"), redirect: answer("redirect"), next: () => ({ kind: "next" }) } },
    "./src/i18n/config.js": i18nConfig,
    "./src/services/home-bootstrap-preferences.js": homePrefs,
    "./src/services/account-switch.js": await import("../dashboard/frontend/src/services/account-switch.js"),
    "./src/services/assistant-country.js": await import("../dashboard/frontend/src/services/assistant-country.js"),
    "./src/services/assistant-path.js": await import("../dashboard/frontend/src/services/assistant-path.js"),
    "./src/services/player-matches-page.js": playerMatchesPage,
    "./src/services/relay.js": await import("../dashboard/frontend/src/services/relay.js"),
    "./src/services/view-pages.js": viewPages,
    "./src/services/visitor-offer.js": visitorOffer,
  });
  return (path, { country, cookies = {}, rsc } = {}) => {
    const url = new URL(path, "https://app.agonetic.com");
    const headers = new Headers({ "accept-language": "fr", ...(country && { "x-vercel-ip-country": country }), ...(rsc && { rsc: "1" }) });
    return proxy({ url: url.href, nextUrl: url, headers, cookies: { get: (name) => (name in cookies ? { value: cookies[name] } : undefined) } });
  };
}

test("VO-1 the plans' page of a country with prices of its own, and the same page as before elsewhere", async () => {
  const visit = await loadProxy();
  for (const rsc of [false, true]) {
    assert.equal(visit("/offres?offre=pro", { country: "RU", rsc }).path, "/loc/fr/offres/ru?offre=pro");
    for (const country of ["FR", "US", undefined]) assert.equal(visit("/offres", { country, rsc }).path, "/loc/fr/offres");
  }
  assert.equal(visit("/connexion", { country: "RU" }).path, "/loc/fr/connexion");
});

test("VO-2 the internal address goes back to /offres", async () => {
  const visit = await loadProxy();
  const { kind, path } = visit("/loc/ru/offres/ru?offre=plus", { country: "FR" });
  assert.equal(kind, "redirect");
  assert.equal(path, "/offres?offre=plus");
  assert.equal(publicPathname("/loc/ru/offres/ru"), "/offres", "the site's own reading of it, on the server");
});

test("VO-3 the browser is told by a cookie of the session, taken back elsewhere", async () => {
  const visit = await loadProxy();
  const written = (options) => visit("/matchs", options).set.filter(({ name }) => name === OFFER_COOKIE);
  const [first] = written({ country: "RU" });
  assert.equal(first.value, "RU");
  assert.equal(first.path, "/");
  assert.equal("maxAge" in first, false, "the country is asked again at each session");
  assert.deepEqual(written({ country: "RU", cookies: { [OFFER_COOKIE]: "RU" } }), []);
  const [gone] = written({ country: "FR", cookies: { [OFFER_COOKIE]: "RU" } });
  assert.equal(gone.maxAge, 0);
  assert.deepEqual(written({ country: "FR" }), []);
  assert.deepEqual(written({ country: "RU", rsc: true }), [], "a soft navigation writes nothing");

  const had = Object.getOwnPropertyDescriptor(globalThis, "document");
  const seen = (cookie) => {
    Object.defineProperty(globalThis, "document", { configurable: true, value: { cookie } });
    return visitorOffer.offerHere();
  };
  try {
    assert.equal(seen(`vega.lang=fr; ${OFFER_COOKIE}=RU`), OFFERS.RU);
    for (const cookie of ["", `x${OFFER_COOKIE}=RU`, `${OFFER_COOKIE}=FR`, `${OFFER_COOKIE}=constructor`]) assert.equal(seen(cookie), offerOf("FR"), cookie);
  } finally {
    if (had) Object.defineProperty(globalThis, "document", had);
    else delete globalThis.document;
  }
});

const account = { status: "signed-out", purchase: null, user: null };
async function plansHead({ country, level = 0, billing } = {}) {
  const firstStates = [];
  const { default: PlanChoice } = await compile("components/PlanChoice.jsx", {
    // The subscription is read after the first render: given here to the one state that starts undefined.
    react: { ...React, useState: (first) => React.useState(first === undefined && firstStates.push(1) === 1 ? billing : first), useEffect: () => {} },
    "next/link": { __esModule: true, default: ({ prefetch, ...props }) => h("a", props) },
    "../../../shared/plan-access.js": grid,
    "../content/legal-regions.js": { saleTermsPath: () => "/conditions-generales-de-vente", saleTermsRegion: () => null },
    "../hooks/useAccess.js": { useLevel: () => level },
    "../hooks/useAccount.js": { useAccount: () => (level ? { ...account, status: "signed-in", user: { id: "u" } } : account) },
    "../hooks/useAfterReturn.js": { useAfterReturn: () => {} },
    "./PlanOrder.jsx": { default: () => null, __esModule: true },
    "../services/account-links.js": { safeNext: (x) => x, signInHref: (next) => `/connexion?next=${encodeURIComponent(next)}` },
    "../services/account-state.js": {},
    "../services/plan-access.js": planAccess,
    "../services/visitor-country.js": { fetchVisitorCountry: async () => null },
    "../services/visitor-offer.js": visitorOffer,
    "../views/PlansPage.module.css": { __esModule: true, default: new Proxy({}, { get: (_, key) => key }) },
  });
  const copy = { ...plansCopy("fr"), order: new Proxy({}, { get: (_, key) => `order.${String(key)}` }) };
  return plain(renderToStaticMarkup(h(PlanChoice, { copy, country, title: h("h1", null, copy.title), drawings: {} })));
}
const section = (html, plan) => html.split(`data-plan="${plan}"`)[1].split("</section>")[0];

test("VO-4 in Russia the prices are in roubles and nothing is offered that cannot be paid", async () => {
  const { unsold, notYet } = plansCopy("fr");
  for (const level of [0, 1]) {
    const html = await plansHead({ country: "RU", level, billing: null });
    assert.doesNotMatch(html, /€/);
    for (const plan of ["plus", "pro"]) {
      assert.match(section(html, plan), new RegExp(`<b>${plain(priceText(OFFERS.RU, OFFERS.RU.prices[plan].month, "fr-FR"))}</b>`));
      assert.doesNotMatch(section(html, plan), /<button|<a /, `${plan} at level ${level}`);
      assert.match(section(html, plan), new RegExp(notYet));
    }
    assert.doesNotMatch(html, /jours gratuits/);
    assert.doesNotMatch(html, /Stripe|conditions-generales-de-vente/);
    assert.match(html, new RegExp(unsold.replace(/[.]/g, "\\.")));
  }
  assert.match(section(await plansHead({ country: "RU" }), "free"), /<a [^>]*>Créer un compte/, "a free account is open");
  const subscriber = await plansHead({ country: "RU", level: 2, billing: { subscription: { interval: "month", status: "active" } } });
  assert.match(section(subscriber, "plus"), /<button[^>]*>Gérer mon abonnement/, "their own subscription");
  assert.doesNotMatch(section(subscriber, "pro"), /<button/);
});

test("VO-5 elsewhere the page is as it was", async () => {
  const { terms } = plansCopy("fr");
  const html = await plansHead();
  assert.match(section(html, "plus"), /<b>6,99 €<\/b>/);
  assert.match(section(html, "pro"), /<b>19,99 €<\/b>/);
  assert.match(section(html, "plus"), /<a [^>]*>Passer à Plus/);
  assert.match(section(html, "plus"), /7 jours gratuits/);
  assert.match(html, /−17 %/);
  assert.ok(html.includes(terms) && html.includes("/conditions-generales-de-vente"));
});

test("VO-6 each amount is whole, a year costs less than twelve months, and it reads as the language writes it", () => {
  for (const [country, { currency, prices, isSold }] of Object.entries(OFFERS)) {
    assert.match(country, /^[A-Z]{2}$/);
    assert.match(currency, /^[A-Z]{3}$/);
    assert.equal(typeof isSold, "boolean");
    assert.deepEqual(Object.keys(prices), Object.keys(grid.PRICES));
    for (const { month, year } of Object.values(prices)) assert.ok(Number.isInteger(month) && year > month && year < 12 * month);
  }
  assert.equal(offerOf("FR").prices, grid.PRICES);
  assert.equal(offerOf(null).currency, "EUR");
  assert.equal(plain(priceText({ currency: "RUB" }, 59900, "ru-RU")), "599 ₽");
  assert.equal(plain(priceText({ currency: "RUB" }, 599000, "fr-FR")), "5 990 ₽");
  assert.equal(plain(priceText(offerOf("FR"), 699, "fr-FR")), "6,99 €");
  assert.equal(plain(priceText(offerOf("FR"), 0, "fr-FR")), "0 €");
});

test("VO-7 a lock's card says the price of the visitor's country, without a trial that cannot start", async () => {
  const card = async (offer) => {
    const { PlanLock } = await compile("components/PlanGate.jsx", {
      react: { ...React, useSyncExternalStore: (_, now) => now() },
      "../../../shared/plan-access.js": grid,
      "../hooks/useAccess.js": { MatchOfPage: React.createContext(null), useAccess: () => "locked", useLevel: () => 0, useWeekly: () => null },
      "../i18n/tools.js": { useTools: () => ({ tl: (key, vars) => `${key} ${vars?.price ?? ""}` }) },
      "../services/account-links.js": { signInHref: (next) => next },
      "../services/account-state.js": {},
      "../services/plan-access.js": planAccess,
      "../services/reserved-analysis.js": {},
      "../services/resources.js": {},
      "../services/visitor-offer.js": { ...visitorOffer, offerHere: () => offer },
      "./PlansLink.jsx": { __esModule: true, default: ({ plan, ...props }) => h("a", props) },
      "./UI.jsx": { Missing: () => null, Skeleton: () => null },
      "./PlanGate.module.css": { __esModule: true, default: {} },
    });
    return plain(renderToStaticMarkup(h(PlanLock, { feature: "playerDepth", title: "Physique", says: "physical" })));
  };
  const russia = await card(OFFERS.RU), monthly = defaultI18nContext.t("account.plan.month", { price: "599 ₽" });
  assert.ok(russia.includes(plain(monthly)), russia);
  assert.doesNotMatch(russia, /€|lock\.trial/);
  const buy = defaultI18nContext.t("account.plan.upgrade", { plan: "" }).trim(), see = defaultI18nContext.t("account.plan.see");
  assert.ok(russia.includes(see) && !russia.includes(buy), "the button promises the plans, not a purchase");
  const elsewhere = await card(offerOf("FR"));
  assert.match(elsewhere, /lock\.trial 6,99 € \/ mois/);
  assert.ok(elsewhere.includes(buy));
});
