/**
 * What « Avant-match » shows first, for the HTML of a match to come: its forecast, its insights, the two clubs' season,
 * their meetings, their absents and their places in the table. The browser asked for the same addresses once the page's
 * code had started, 4 s after the tap on a slow phone (docs/audits/2026-12-29/FAILURE_MODES_COMING_MATCH.md).
 */
import { matchResourceKey } from "../services/match-resources.js";
import { winProbabilityKey } from "../services/match-page-reads.js";
import {
  headToHeadFixtures,
  loadClubSeasonDetail,
  mergeSeasonData,
} from "../services/scouting-history.js";
import { normalizedFixture } from "../services/club-analysis.js";
import { readBeside, within } from "./page-read.js";

// The API gives up a read after 8 s. The last answer kept, ten minutes old at most, replaces one that is late.
const READ = Object.freeze({
  waitMs: 300,
  bareMs: 1200,
  budgetMs: 8000,
  keptS: 600,
  revalidate: 120,
});

/** Whether the page opens on « Avant-match », and until when: from the kick-off, the match has another page. */
export function comingUntil(match, now) {
  const kickoff = Date.parse(match?.timeUtc || "");
  return match?.status === "not_started" &&
    kickoff > now &&
    match.leagueId &&
    match.season &&
    match.home?.id &&
    match.away?.id
    ? kickoff
    : null;
}

// Another API pages the clubs' season otherwise: the page reads it as before.
export function canPreviewClubs(manifest) {
  return Boolean(
    manifest.capabilities?.clubPreview &&
    manifest.capabilities.versionedReads?.club,
  );
}

/**
 * The page's resources, under its hooks' keys. A read that is late or refused is left to them. `leftMs`: the page's own
 * time left, past which it would be given up whole.
 */
export async function comingMatchResources(
  fetchJson,
  manifest,
  match,
  leftMs = Infinity,
) {
  if (!canPreviewClubs(manifest)) return {};
  const { id, leagueId, season } = match,
    clubs = [match.home.id, match.away.id];
  const read = (path) => readBeside(fetchJson, path, READ)();
  const fetcher = async (address) => {
    const { pathname, search } = new URL(address, "http://api");
    const body = await read(pathname + search);
    if (!body) throw new Error("No answer");
    return { ok: true, status: 200, json: async () => body };
  };
  const query = (path, params) => `${path}?${new URLSearchParams(params)}`;
  const context = async () => {
    const [data, meetings] = await Promise.all([
      Promise.all(
        clubs.map((club) =>
          loadClubSeasonDetail(manifest, club, season, {
            fetcher,
            preview: true,
          }),
        ),
      ).then(mergeSeasonData),
      headToHeadFixtures(...clubs, { fetcher }),
    ]);
    return { data, season, fixtures: meetings.map(normalizedFixture) };
  };
  const data = async (path) => {
    const body = await read(path);
    return body === undefined ? undefined : (body?.data ?? null);
  };
  const asked = {
    [matchResourceKey(manifest, "context", match, leagueId, season)]: context(),
    [`match-forecast:${id}`]: read(
      query("/api/forecasts/match", { match: id }),
    ),
    [`preview-insights:${id}`]: data(`/api/matches/${id}/preview`),
    [winProbabilityKey(id)]: read(query("/api/forecasts/live", { match: id })),
    [`preview-table:${leagueId}`]: read(
      query("/api/standings", { competition: leagueId }),
    ),
    ...Object.fromEntries(
      clubs.map((club) => [
        `team-absences:${club}`,
        data(`/api/teams/${club}/absences`),
      ]),
    ),
  };
  // An answer can be null, a 404: it is told from a late one.
  const entries = await Promise.all(
    Object.entries(asked).map(([key, value]) =>
      within(
        value.then((held) => held !== undefined && [key, held]),
        leftMs,
      ),
    ),
  );
  return Object.fromEntries(entries.filter(Boolean));
}
