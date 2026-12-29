/**
 * What a club's page shows first, for its HTML: its place in its league, and its profile among the clubs of its level
 * (docs/audits/2026-12-26/FAILURE_MODES_CLUB_PROFILE.md). The browser works both out from the matches of the whole
 * league and the clubs of Europe, 1.4 MB it asks for once all its code has started.
 */
import { SPORTSCORE_LEAGUES } from "../services/sportscore-standings.js";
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
import { finishAfterPage, readBeside } from "./page-read.js";
import { shownUntil } from "./shown-until.js";

// The API gives up a read after 8 s. The last answer kept replaces one later than `waitMs`, an hour old at most: a match
// may have ended since.
const READ = Object.freeze({
  waitMs: 250,
  bareMs: 8000,
  budgetMs: 8000,
  keptS: 3600,
  revalidate: 300,
});
// When the league's next match ends does not change within the hour.
const CALENDAR_READ = Object.freeze({ ...READ, revalidate: 3600 });
// What the page waits for all of it, counted from its own read of the club. A visitor is there when the page is made for
// the first time (madeBefore): what is kept is used at once, and the page goes without the rest as soon as something is
// not. None when it is made again.
const WAIT_MS = 300,
  AGAIN_MS = 1200;
// The clubs of its level play in other leagues: their centiles move a little without a match of its own.
const SHOWN_MS = 12 * 3600_000;

const readEurope = (fetchJson, season, onBare) =>
  readBeside(
    fetchJson,
    `/api/clubs/europe/summary?${new URLSearchParams({ season })}`,
    { ...READ, onBare },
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
  fetchJson,
  now,
  again,
  onBare,
}) {
  const { league } = clubLeagues(data, id);
  if (!league || !isClubRead(data, id)) return null;
  const read = async (path, options = READ) => {
    const beside = readBeside(fetchJson, path, { ...options, onBare });
    const body = await beside({ now: !again });
    if (body == null) throw new Error("No answer");
    return body;
  };
  const publication = publicationOf({ manifest, season });
  if (!publication.whole) return null;
  const [cohort, calendar, table, pool] = await Promise.all([
    readLeagueCohort(league, publication, () => {}, {
      fetcher: async (address) => {
        const { pathname, search } = new URL(address, "http://api");
        const body = await read(pathname + search);
        return { ok: true, status: 200, json: async () => body };
      },
    }),
    read(
      `/api/fixtures/season?${new URLSearchParams({ league: league.id, season, detail: "nav" })}`,
      CALENDAR_READ,
    ),
    // Without the answer, a club short of points would have a place it has not.
    SPORTSCORE_LEAGUES[league.id]
      ? read(
          `/api/standings?${new URLSearchParams({ competition: league.id, season })}`,
        )
      : null,
    europe({ now: !again }).then((body) => {
      if (!body?.data) throw new Error("No answer");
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
      now + SHOWN_MS,
    ),
  };
}

/**
 * Starts the read of Europe's clubs, beside the page's own reads. The function returned gives `{ value, until }`, or null
 * when it is late, refused, or not what the page would show: the page is then made without it, as it was. A late one
 * ends behind the page, and the next making has it. `leftMs`: the page's own time left; `again`: it was made before.
 */
export function clubFirstReader(fetchJson, season) {
  let onBare;
  const bare = new Promise((resolve) => {
    onBare = () => resolve(null);
  });
  const early = readEurope(fetchJson, season, onBare);
  return async ({ leftMs = Infinity, again, ...asked }) => {
    const europe =
      asked.season === season
        ? early
        : readEurope(fetchJson, asked.season, onBare);
    const work = made({ ...asked, again, europe, fetchJson, onBare }).catch(
      () => null,
    );
    let timer;
    const late = new Promise((resolve) => {
      const waitMs = Math.min(again ? AGAIN_MS : WAIT_MS, leftMs);
      timer = setTimeout(resolve, Math.max(0, waitMs), null);
    });
    const first = await Promise.race([work, late, ...(again ? [] : [bare])]);
    clearTimeout(timer);
    if (!first) finishAfterPage(work);
    return first;
  };
}
