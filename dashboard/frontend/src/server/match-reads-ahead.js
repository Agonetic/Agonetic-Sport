/**
 * « Avant-match » of a match to come waits for five reads: its forecast, its insights, the clubs' meetings and each
 * club's season. The page's code asked for them once it had started. A small inline script asks for them while the
 * HTML loads; the page then takes the same answers (services/reads-ahead.js).
 */
import { apiUrl } from "../data-url.js";
import { actorReadParams } from "../services/actor-reads.js";
import { compactReadPath } from "../services/compact-reads.js";
import {
  askMatchPage,
  matchPageUrl,
  PAGE_TIMEOUT_MS,
} from "../services/match-page-reads.js";
import { matchResourceKey } from "../services/match-resources.js";

const TIMEOUT_MS = 15_000;
/** A value as the script writes it: nothing in it can close the script. */
const quoted = (value) => JSON.stringify(value).replace(/</g, "\\u003c");

/**
 * The addresses, as the page writes them (tests/match-reads-ahead.test.mjs), of the reads whose answer the HTML does not
 * hold already (server/coming-match.js), and the kick-off; or null.
 */
export function matchReadsAhead(bootstrap, now = Date.now()) {
  if (bootstrap?.entityReady?.kind !== "match") return null;
  const { id } = bootstrap.entityReady,
    { manifest } = bootstrap.resources;
  const match = bootstrap.resources[matchResourceKey(manifest, "summary", id)];
  const kickoff = Date.parse(match?.timeUtc || "");
  const clubs = [match?.home?.id, match?.away?.id];
  if (
    match?.status !== "not_started" ||
    !(kickoff > now) ||
    !match.leagueId ||
    !match.season ||
    !clubs.every(Boolean) ||
    // Another API pages the clubs' season otherwise: the page reads it as before.
    !manifest.capabilities?.clubPreview ||
    !manifest.capabilities.versionedReads?.club
  )
    return null;
  const season = (team) =>
    compactReadPath("club", {
      ...actorReadParams(manifest, "club", {
        id: team,
        season: match.season,
        include: "appearances",
        preview: true,
      }),
      page: 1,
    });
  const meetings = new URLSearchParams({
    teams: [...clubs].sort().join(","),
    status: "all",
    limit: "50",
  });
  const context = matchResourceKey(
    manifest,
    "context",
    match,
    match.leagueId,
    match.season,
  );
  const reads = Object.entries({
    [`match-forecast:${id}`]: [
      `/api/forecasts/match?${new URLSearchParams({ match: id })}`,
    ],
    [`preview-insights:${id}`]: [
      `/api/matches/${encodeURIComponent(id)}/preview`,
    ],
    [context]: [`/api/fixtures?${meetings}`, ...clubs.map(season)],
  })
    .filter(([key]) => bootstrap.resources[key] === undefined)
    .flatMap(([, paths]) => paths.map(apiUrl));
  return reads.length ? { kickoff, reads } : null;
}

/** The address of all that a finished match's page reads, in one answer, or null. */
export function matchPageAhead(bootstrap) {
  if (bootstrap?.entityReady?.kind !== "match") return null;
  const { manifest } = bootstrap.resources;
  return matchPageUrl(
    manifest,
    bootstrap.resources[
      matchResourceKey(manifest, "summary", bootstrap.entityReady.id)
    ],
  );
}

/** One answer, 25 KB compressed: it is asked on a phone too, where each of the reads it replaces waited for the code. */
export const matchPageScript = (url) =>
  `window.__vegaMatchPage={url:${quoted(url)},answer:(${askMatchPage})(${quoted(url)},${PAGE_TIMEOUT_MS})}`;

/** Plain DOM and self-contained: its source is the inline script. The HTML may be kept: opened once the match has
 * started, it asks nothing. Nor on « back » or in a tab opened again: while such a page loads, the browser answers a read
 * with the last visit's copy, however old. Nor on a phone: on a slow line the reads take their bytes from the page's code,
 * which is most of the wait there. Every tab of the page waits for these reads, for the strip under the teams. */
function readsAhead(kickoff, urls, timeout) {
  if (
    Date.now() >= kickoff ||
    performance.getEntriesByType("navigation")[0]?.type === "back_forward" ||
    matchMedia("(max-width: 480px)").matches
  )
    return;
  var stop = new AbortController(),
    reads = {};
  urls.forEach(function (url) {
    // Whole: the time limit below must not cut an answer that is in and that the page has not read yet.
    reads[url] = fetch(url, { signal: stop.signal })
      .then(function (response) {
        return response.arrayBuffer().then(function (body) {
          return new Response(body, response);
        });
      })
      .catch(function () {
        return null;
      });
  });
  window.__vegaReadsAhead = { at: Date.now(), reads: reads };
  setTimeout(function () {
    stop.abort();
  }, timeout);
}

export const readsAheadScript = ({ kickoff, reads }) =>
  `(${readsAhead})(${[kickoff, reads, TIMEOUT_MS].map(quoted).join()})`;
