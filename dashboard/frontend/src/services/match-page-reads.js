/**
 * What a finished match's page reads when it opens comes in one answer (backend/api/src/routes/match-page.mjs). The page's
 * HTML asks for it while the code loads (server/match-reads-ahead.js), or the first read of a match opened from another
 * page does; each read then takes its part (reads-ahead.js), and is sent as before when it has none.
 */
import { apiUrl } from "../data-url.js";
import { gradesOf, matchGradesKey } from "./match-grades-of.js";
import { matchReadSource, matchResourceKey } from "./match-resources.js";

export const PAGE_TIMEOUT_MS = 15_000;

/** The addresses in it, those of the API's list (tests/match-page-reads.test.mjs). */
export const matchPageParts = (id) => [
  ...[
    "summary",
    "momentum",
    "events",
    "stats",
    "shots",
    "players/display",
    "highlights",
    "lineups",
    "absences",
    "heatmaps",
    "territory",
  ].map((family) => `/api/matches/${id}/${family}`),
  `/api/rankings/match?match=${id}`,
  `/api/forecasts/live?match=${id}`,
];

/** The match's one answer, or null: a match that is not over, or an API without this answer. */
export const matchPagePath = (manifest, match) =>
  manifest?.capabilities?.matchPage &&
  match?.id &&
  match.status === "finished" &&
  match.summaryState !== "pending"
    ? `/api/matches/${encodeURIComponent(match.id)}/page`
    : null;
export const matchPageUrl = (manifest, match) => {
  const path = matchPagePath(manifest, match);
  return path && apiUrl(path);
};

/**
 * Its parts and until when they may be used, or null. Self-contained: its source
 * is also in the page's HTML. On « back » the browser would answer with its copy, however old: it is asked whether that is
 * still the current one.
 */
export function askMatchPage(url, timeout, validate = false) {
  var stop = new AbortController(),
    back =
      performance.getEntriesByType("navigation")[0]?.type === "back_forward",
    late = setTimeout(function () {
      stop.abort();
    }, timeout);
  return fetch(url, {
    signal: stop.signal,
    cache: back || validate ? "no-cache" : "default",
  })
    .then(function (response) {
      if (!response.ok) return null;
      var control = response.headers.get("cache-control") || "",
        kept = /(?:^|,)\s*max-age\s*=\s*"?(\d+)/i.exec(control),
        age = Math.max(0, +response.headers.get("age") || 0),
        lifetime = Math.max(0, (kept ? +kept[1] : 30) - age);
      if (/\bno-(?:store|cache)\b/i.test(control)) lifetime = 0;
      // Only a public player page with max-age=0 shares its parts for the same slow opening.
      else if (
        kept &&
        +kept[1] === 0 &&
        /(?:^|,)\s*public\s*(?:,|$)/i.test(control) &&
        /\/api\/players\/[^/?]+\/page\?/.test(url)
      )
        lifetime = 30;
      return response.json().then(function (body) {
        var at = Date.now();
        // The HTML can receive a stale public copy, or it can expire
        // before the first reader opens. Only check this prefetch once.
        var publicMatch =
          !back &&
          kept &&
          +kept[1] > 0 &&
          /(?:^|,)\s*public\s*(?:,|$)/i.test(control) &&
          !/\b(?:private|no-store|no-cache)\b/i.test(control) &&
          /\/api\/matches\/[^/?]+\/page$/.test(url);
        return {
          parts: body.data.parts,
          at,
          until: at + lifetime * 1000,
          publicMatch,
        };
      });
    })
    .catch(function () {
      return null;
    })
    .finally(function () {
      clearTimeout(late);
    });
}

/** Says that the page of this answer opens: its reads, `paths` and those that `more` tells, take their parts. Asks nothing
 * by itself. */
export function expectPage(url, paths, more, generation) {
  const held = globalThis.window?.__vegaMatchPage;
  if (!globalThis.window) return;
  if (held?.url === url && held.left) {
    // A refresh of this opening goes to the individual addresses, even for
    // parts the first render already had from the HTML. Retire pending reads too.
    if (held.generation !== generation)
      window.__vegaMatchPage = { url, generation, left: new Map() };
    return;
  }
  window.__vegaMatchPage = {
    url,
    generation,
    answer: held?.url === url ? held.answer : null,
    left: new Map(paths.map((part) => [apiUrl(part), part])),
    more,
  };
}
export function expectMatchPage(manifest, match) {
  const url = matchPageUrl(manifest, match);
  if (url) expectPage(url, matchPageParts(match.id));
}

/** What « Résumé » draws, 16 KB compressed. Each player's figures, 135 KB, are left to the page's one answer. */
const DRAWN = [
  "shots",
  "momentum",
  "events",
  "stats",
  "highlights",
  "heatmaps",
  "territory",
];
/** `depth`: the plan's own read, with the exact scores. */
export const forecastKey = (matchId, depth) =>
  `match-forecast:${matchId || "none"}${depth ? `:${depth}` : ""}`;
export const winProbabilityKey = (id) =>
  `match-win-probability:${id || "none"}`;

/** The page's first view from its one answer, as its hooks keep it (useMatchSection, match-grades.js, forecasts.js): what the
 * page's HTML is drawn with. A part that is missing, or that the match does not have, is left to them. `drawn`: the
 * families of the match among them. */
export function matchPageResources(manifest, match, parts, drawn = DRAWN) {
  const { id } = match,
    resources = {};
  const body = (part) =>
    parts?.[part]?.status === 200 ? parts[part].body : null;
  for (const section of drawn) {
    const answer = body(`/api/matches/${id}/${section}`);
    if (answer)
      resources[
        matchResourceKey(
          manifest,
          "section",
          match,
          section,
          matchReadSource(manifest),
          0,
        )
      ] = { data: answer.data, source: "api" };
  }
  const grades = body(`/api/rankings/match?match=${id}`);
  if (grades) resources[matchGradesKey(id)] = gradesOf(grades);
  const chances = body(`/api/forecasts/live?match=${id}`);
  if (chances) resources[winProbabilityKey(id)] = chances;
  return resources;
}
