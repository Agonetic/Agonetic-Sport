/**
 * What a club's page shows first, for its HTML: its place in its league, and its profile among the clubs of its level
 * (docs/audits/2026-12-26/FAILURE_MODES_CLUB_PROFILE.md). The browser works both out from the matches of the whole
 * league and the clubs of Europe, 1.4 MB it asks for once all its code has started.
 */
import {
  clubFirst,
  clubLeagues,
  deductionsOf,
  isClubRead,
  officialCohort,
  publicationOf,
  readLeagueCohort,
  teamRows,
} from "../services/club-scout.js";
import { buildEuropePoolFromSummary } from "../../../shared/europe-pool.js";
import { readBeside, within } from "./page-read.js";
import { officialTable } from "./points-taken.js";
import { shownUntil, unchangedS } from "./shown-until.js";

// The API gives up a read after 8 s. The last answer kept replaces one later than `waitMs`: an hour old at most, since a
// match may have ended meanwhile, and up to `UNCHANGED_S` while none of the league has.
const READ = Object.freeze({
  waitMs: 250,
  bareMs: 8000,
  budgetMs: 8000,
  keptS: 3600,
  revalidate: 300,
});
const UNCHANGED_S = 6 * 3600;
// When the league's next match ends does not change within these hours.
const CALENDAR_READ = Object.freeze({
  ...READ,
  revalidate: 3600,
  keptS: UNCHANGED_S,
});
// What the page waits for all of it, counted from its own read of the club. A visitor is there when the page is made for
// the first time (madeBefore): what is kept is used at once, and the rest is waited for. Without it the visitor waits
// longer: the page's code, then the same reads (5.3 s on a slow phone, 2.1 s with this wait, CP-16).
const WAIT_MS = 1200;
// The clubs of its level play in other leagues: their centiles move a little without a match of its own.
const SHOWN_MS = 12 * 3600_000;

const readEurope = (fetchJson, season) =>
  readBeside(
    fetchJson,
    `/api/clubs/europe/summary?${new URLSearchParams({ season })}`,
    READ,
  );

/** Compare the fixtures themselves before applying sanctions. Scores can change without altering either goal total. */
function sameMatches(data, league, id, cohort) {
  const own = teamRows(data.matches, id, league.id);
  const rows = cohort.clubs.find((club) => club.id === id)?.rows;
  if (!rows || rows.length !== own.length) return false;
  const matches = new Map(own.map(({ match }) => [match.id, match]));
  if (matches.size !== own.length) return false;
  return rows.every(({ match }) => {
    const other = matches.get(match.id);
    return (
      other &&
      matches.delete(match.id) &&
      ["home", "away"].every(
        (side) =>
          other[side].id === match[side].id &&
          other[side].score === match[side].score,
      )
    );
  });
}

async function made({
  id,
  season,
  manifest,
  data,
  europe,
  table: asked,
  fetchJson,
  now,
  again,
}) {
  const { league } = clubLeagues(data, id);
  if (!league || !isClubRead(data, id)) return null;
  let oldest = now;
  const take = async (beside, limit) => {
    const body = await beside({
      now: !again,
      keptS: await limit,
      onAt: (at) => (oldest = Math.min(oldest, at)),
    });
    if (body == null) throw new Error("No answer");
    return body;
  };
  const publication = publicationOf({ manifest, season });
  if (!publication.whole) return null;
  const calendarRead = take(
    readBeside(
      fetchJson,
      `/api/fixtures/season?${new URLSearchParams({ league: league.id, season, detail: "nav" })}`,
      CALENDAR_READ,
    ),
  );
  const unchanged = calendarRead.then(({ data }) =>
    Math.max(READ.keptS, unchangedS(data?.matches, now, UNCHANGED_S)),
  );
  const read = (path) => take(readBeside(fetchJson, path, READ), unchanged);
  const official =
    asked ??
    officialTable(fetchJson, league.id, season, {
      current: season === manifest.defaultSeason,
    });
  const [cohort, calendar, table, pool] = await Promise.all([
    readLeagueCohort(league, publication, () => {}, {
      fetcher: async (address) => {
        const { pathname, search } = new URL(address, "http://api");
        const body = await read(pathname + search);
        return { ok: true, status: 200, json: async () => body };
      },
    }),
    calendarRead,
    // Without the answer, a club short of points would have a place it has not.
    official && take(official, unchanged),
    take(europe, unchanged).then((body) => {
      if (!body.data) throw new Error("No answer");
      return buildEuropePoolFromSummary(body.data);
    }),
  ]);
  if (!sameMatches(data, league, id, cohort)) return null;
  const value = clubFirst({
    id,
    season,
    data,
    cohort: officialCohort(cohort, deductionsOf(table)),
    pool,
    now,
  });
  if (!value) return null;
  return {
    value,
    // Any match of the league can move the club's place.
    until: Math.min(
      shownUntil(calendar?.data?.matches, now),
      shownUntil(data.fixtures, now),
      oldest + SHOWN_MS,
    ),
  };
}

/**
 * Starts the read of Europe's clubs, beside the page's own reads. The function returned gives `{ value, until }`, or null
 * when it is late, refused, or not what the page would show: the page is then made without it, as it was. A late one
 * ends behind the page, and the next making has it. `leftMs`: the page's own time left; `again`: it was made before;
 * `table`: the read of its league's table (points-taken.js), when the page made one.
 */
export function clubFirstReader(fetchJson, season) {
  const early = readEurope(fetchJson, season);
  return async ({ leftMs = Infinity, again, ...asked }) => {
    const europe =
      asked.season === season ? early : readEurope(fetchJson, asked.season);
    return within(
      made({ ...asked, again, europe, fetchJson }),
      Math.min(WAIT_MS, leftMs),
    );
  };
}
