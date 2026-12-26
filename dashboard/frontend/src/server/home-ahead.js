/**
 * The homes made while the site is built (home/[country]/page.jsx). Every publication starts with no page kept: the
 * first visitor of a language and country waited for theirs to be made (130 of 342 homes, 19 to 26 December 2026).
 *
 * The proxy asks for one page per language and country, and for a second one, with the season in progress, once the
 * browser has a home cookie (proxy.js, OverviewPage.jsx): its second visit and all the next. Any other pair is made at
 * its first visit, as before. `VEGA_HOMES_AHEAD=0` makes none; a preview makes none unless it is `1`.
 */
import { BUILD_PHASE } from "./sitemap-reads.js";
import { prepareHomeBootstrap } from "./home-bootstrap.js";

/** Every language needs one country at least: when one has none, Next makes no home for the others either. */
export const HOMES_AHEAD = Object.freeze({
  fr: ["FR", "BE"],
  en: ["GB", "US", "FR"],
  es: ["ES"],
  de: ["DE"],
  it: ["IT"],
  nl: ["NL"],
  pt: ["PT", "BR"],
  ru: ["RU"],
});

const BUILD_BUDGET_MS = 9000;

/** The time a home's reads may take: a build can wait for a slow API, a visitor cannot (home-bootstrap.js). */
export const homeBudget = (env = process.env) =>
  env.NEXT_PHASE === BUILD_PHASE ? BUILD_BUDGET_MS : undefined;

const wanted = (env) =>
  env.VEGA_HOMES_AHEAD
    ? env.VEGA_HOMES_AHEAD !== "0"
    : env.VERCEL_ENV !== "preview";

/**
 * `(lang)` gives the `country` params to make, none when the API does not give the home: a home made without its data
 * would be served as it is to its first visitor. The API is asked once for the eight languages.
 */
export function homesAhead({
  prepare = () =>
    prepareHomeBootstrap(new URLSearchParams(), null, undefined, undefined, {
      timeoutMs: BUILD_BUDGET_MS,
    }),
  env = process.env,
} = {}) {
  let first;
  return async (lang) => {
    if (!wanted(env)) return [];
    first ??= Promise.resolve()
      .then(prepare)
      .catch(() => null);
    const home = await first;
    if (!home?.homeReady) return [];
    const season = home.state.season.replace("/", "-");
    return HOMES_AHEAD[lang].flatMap((country) => [
      { country },
      { country: `${country}~_~${season}` },
    ]);
  };
}
