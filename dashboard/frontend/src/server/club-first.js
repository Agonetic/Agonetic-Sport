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
} from "../services/club-scout.js";
import { buildEuropePoolFromSummary } from "../../../shared/europe-pool.js";
import { readBeside } from "./page-read.js";
import { firstReader, READ, SHOWN_MS, UNCHANGED_S } from "./profile-first.js";
import { officialTable } from "./points-taken.js";
import { shownUntil, unchangedS } from "./shown-until.js";

// When the league's next match ends does not change within these hours.
const CALENDAR_READ = Object.freeze({
  ...READ,
  revalidate: 3600,
  keptS: UNCHANGED_S,
});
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
  const take = async (beside, limit, sure = false) => {
    const body = await beside({
      now: !again,
      keptS: await limit,
      sure,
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
    official && take(official, unchanged, true),
    take(europe, unchanged).then((body) => {
      if (!body.data) throw new Error("No answer");
      return buildEuropePoolFromSummary(body.data);
    }),
  ]);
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
  const read = firstReader(
    fetchJson,
    season,
    "/api/clubs/europe/summary",
    made,
  );
  return async (options) => read(options);
}
