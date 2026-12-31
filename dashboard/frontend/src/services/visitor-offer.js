/**
 * The offer as a visitor's country sees it: euros, sold by Stripe, unless the country is in OFFERS. The pages are the
 * same files for every country, kept at the edge: proxy.js sends these countries to a page of their own for the plans
 * (/offres), and tells the browser by a cookie for what the other pages say of a price (components/PlanGate.jsx).
 *
 * What is charged is Stripe's alone (dashboard/shared/plan-access.js, PRICES): a price here is shown, never paid.
 */
import { PRICES } from "../../../shared/plan-access.js";

export const OFFER_COOKIE = "vega.country";

/**
 * By country (ISO-2): `prices` in hundredths of `currency`, taxes included, and whether it can be paid from there.
 * Russia: shown in roubles (hugo, 31 December 2026), the euro's at the Bank of Russia's rate of that day (88.50),
 * rounded. Not sold: Stripe refuses the cards issued there, and the Union forbids a company to connect to Mir or SBP.
 */
export const OFFERS = {
  RU: {
    currency: "RUB",
    prices: {
      plus: { month: 59900, year: 599000 },
      pro: { month: 179000, year: 1790000 },
    },
    isSold: false,
  },
};
const EURO = { currency: "EUR", prices: PRICES, isSold: true };

export const hasOwnOffer = (country) => Object.hasOwn(OFFERS, country || "");
export const offerOf = (country) =>
  hasOwnOffer(country) ? OFFERS[country] : EURO;

/** In the browser: the offer of the country the proxy saw. */
export const offerHere = () =>
  offerOf(`; ${document.cookie}`.split(`; ${OFFER_COOKIE}=`)[1]?.split(";")[0]);

/** An amount as a language writes it: « 6,99 € », « 599 ₽ », without decimals when it is whole. */
export const priceText = ({ currency }, amount, locale) =>
  new Intl.NumberFormat(locale, {
    style: "currency",
    currency,
    currencyDisplay: "narrowSymbol",
    minimumFractionDigits: amount % 100 ? 2 : 0,
  }).format(amount / 100);
