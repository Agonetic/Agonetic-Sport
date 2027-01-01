import { historicalFixture } from "./historical-matches.js";
import { readPages } from "../season_data.js";
import { apiUrl } from "../data-url.js";
import { readFixturePage } from "./match-pages.js";
import {
  PUBLICATION_UNAVAILABLE,
  isExplicitPublication,
  notifyPublicationChanged,
} from "./publication-change.js";
import { publicApiFetch, wasPublicApiThrottle } from "./public-api-fetch.js";
import { createResourceCache } from "./resource-cache.js";
import { parisDay, shiftDay } from "./fixtures.js";

/** Normalize hyphenated dual-year native seasons (e.g. "2026-2027") to the Read API's slash contract ("2026/2027"). */
export const normalizeFixtureSeason = (season) =>
  typeof season === "string"
    ? season.trim().replace(/^(\d{4})-(\d{4})$/, "$1/$2")
    : season;

/** Overview cards need a few results and upcoming games, not a season calendar.
 *  Past/archived seasons skip `status=upcoming` (no upcoming matches exist). */
export async function competitionFixturePreview(
  { league, season, generation, now = Date.now(), archived = false },
  { signal, fetcher = fetch } = {},
) {
  const common = {
    league,
    season: normalizeFixtureSeason(season),
    limit: "30",
  };
  const read = (held) =>
    archived
      ? Promise.all([
          readFixturePage(
            { ...common, status: "played", order: "desc" },
            { signal, fetcher, generation: held },
          ),
        ])
      : Promise.all([
          readFixturePage(
            { ...common, status: "played", order: "desc" },
            { signal, fetcher, generation: held },
          ),
          readFixturePage(
            {
              ...common,
              status: "upcoming",
              order: "asc",
              from: shiftDay(parisDay(now), -1),
            },
            { signal, fetcher, generation: held },
          ),
        ]);
  // Both first pages of one publication, the site's or a newer one (its manifest is then
  // re-read: readFixturePage). Pages of two publications are read again once.
  const same = (pages) =>
    pages.every((page) => page.pagination) &&
    (pages.length < 2 ||
      pages[0].pagination.generation === pages[1].pagination.generation);
  let pages = await read(generation || null);
  if (!same(pages)) pages = await read(null);
  if (!same(pages)) {
    const error = new Error(PUBLICATION_UNAVAILABLE);
    error.status = 409;
    throw error;
  }
  return {
    matches: [
      ...new Map(
        pages
          .flatMap((page) => page.data.matches)
          .map((match) => [match.id, match]),
      ).values(),
    ],
    source: "api",
  };
}

// Share a season read by publication, league, season and detail. The last reader leaving cancels it (GH129).
const seasons = createResourceCache({ maxEntries: 24 });
const SEASON_UNSERVED = Symbol("season read unserved");
const SEASON_UNAVAILABLE = Symbol("season read unavailable");
const otherPublication = () =>
  Object.assign(new Error(PUBLICATION_UNAVAILABLE), {
    code: "PUBLICATION_CHANGED",
  });

// Edition-versioned compact nav season read (GH #394 SP-5): omits generation= so
// CloudFront & browsers reuse 304s across unrelated global publication bumps.
async function readSeasonNav(league, season, signal) {
  const response = await publicApiFetch(
    apiUrl(
      "/api/fixtures/season?" +
        new URLSearchParams({ league, season, detail: "nav" }),
    ),
    { signal },
  );
  if ([400, 404, 405, 413, 501].includes(response.status))
    return SEASON_UNSERVED;
  if (response.status === 409) throw otherPublication();
  if (!response.ok)
    throw new Error("Données indisponibles (HTTP " + response.status + ").");
  const body = await response.json();
  if (!Array.isArray(body?.data?.matches))
    throw new Error("Page de rencontres invalide.");
  return [body.data];
}

// Pinned to the manifest's publication (GH129-i): the API refuses another (409), and an answer of another generation
// (an edge holding an older one) is never kept under the one asked. Without a generation, the current publication's:
// one answer is of one publication, whichever it is.
async function readSeason(league, season, generation, signal) {
  const response = await publicApiFetch(
    apiUrl(
      "/api/fixtures/season?" +
        new URLSearchParams({
          league,
          season,
          ...(generation && { generation }),
        }),
    ),
    { signal },
  );
  // A season longer than the read takes (413), invalid season format (400), or an API without it: fall back cleanly.
  if ([400, 404, 405, 413, 501].includes(response.status))
    return SEASON_UNSERVED;
  // Read for no manifest, a base that could not give the whole season is asked for its pages, as it always was.
  if (!generation && response.status >= 500 && !wasPublicApiThrottle(response))
    return SEASON_UNAVAILABLE;
  if (response.status === 409) throw otherPublication();
  if (!response.ok)
    throw new Error("Données indisponibles (HTTP " + response.status + ").");
  const body = await response.json();
  if (!Array.isArray(body?.data?.matches) || body.meta?.generation == null)
    throw new Error("Page de rencontres invalide.");
  if (generation && String(body.meta.generation) !== generation)
    throw otherPublication();
  return [body.data];
}

/** Compact navigation reads name the edition without a generation, even though the local key includes the
 * publication. Full seasons and paged reads use the held generation when present (GH129-m). A mismatch
 * prompts one manifest refresh, except for explicit ?v=N links which skip compact reads and stay on N. */
export async function completeFixtures(
  { day, league, season: rawSeason },
  { signal, manifest, nav = false } = {},
) {
  const season = normalizeFixtureSeason(rawSeason);
  const filters = day
    ? { from: day, to: day, status: "all" }
    : { league, season, status: "all" };
  const held =
    manifest?.storage === "aws-relational" && manifest.publicationVersion
      ? String(manifest.publicationVersion)
      : null;
  let told = false;
  const tell = () => {
    if (told || isExplicitPublication(held)) return;
    told = true;
    notifyPublicationChanged();
  };
  let pages = null;
  if (
    nav &&
    !day &&
    league &&
    season &&
    !isExplicitPublication(held) &&
    manifest?.capabilities?.navSeasonFixtures === true
  ) {
    const navKey = `season-fixtures-nav:${held || ""}:${league}:${season}`;
    try {
      const read = await seasons.read(
        navKey,
        ({ signal: shared }) => readSeasonNav(league, season, shared),
        { signal },
      );
      if (read !== SEASON_UNSERVED) pages = read;
      else seasons.forget(navKey);
    } catch (error) {
      if (error?.code !== "PUBLICATION_CHANGED") throw error;
      seasons.forget(navKey);
      tell();
    }
  }
  if (
    !pages &&
    !day &&
    league &&
    season &&
    held &&
    manifest.capabilities?.seasonFixtures === true
  ) {
    const key = `season-fixtures:${held}:${league}:${season}`;
    try {
      const read = await seasons.read(
        key,
        ({ signal: shared }) => readSeason(league, season, held, shared),
        { signal },
      );
      if (read !== SEASON_UNSERVED) pages = read;
      else seasons.forget(key);
    } catch (error) {
      if (error?.code !== "PUBLICATION_CHANGED") throw error;
      // Another publication than the manifest's: nothing kept; the manifest is read again, the pages (of N) meanwhile.
      seasons.forget(key);
      tell();
    }
  }
  // A cup's reader names no manifest (cup-worker-client.js): its season came fifty matches at a time, each page waiting
  // for the one before it (five for the Champions League, nine for the Conference League).
  let unavailable = false;
  if (!pages && !manifest && !day && league && season) {
    const read = await readSeason(league, season, null, signal);
    unavailable = read === SEASON_UNAVAILABLE;
    if (!unavailable && read !== SEASON_UNSERVED) pages = read;
  }
  if (!pages) {
    try {
      pages = await readPages("/api/fixtures", filters, fetch, {
        signal,
        // An API in trouble is not asked more than before: its second read is the small page the pages would try next.
        unavailable,
        ...(held && { expectedGeneration: held }),
      });
    } catch (error) {
      if (!held || error?.code !== "PUBLICATION_CHANGED") throw error;
      tell();
      throw otherPublication();
    }
  }
  const matches = new Map();
  for (const page of pages) {
    if (!Array.isArray(page.matches))
      throw new Error("Page de rencontres invalide.");
    for (const match of page.matches) {
      if (typeof match?.id !== "string" || !match.id)
        throw new Error("Identifiant de rencontre absent.");
      // Older league envelopes can carry the league once for the entire page.
      // Date scopes must keep each fixture's own competition identity.
      const value =
        !day && !match.league && page.league
          ? { ...match, league: page.league }
          : match;
      matches.set(match.id, historicalFixture(value, league, season));
    }
  }
  return [...matches.values()];
}
