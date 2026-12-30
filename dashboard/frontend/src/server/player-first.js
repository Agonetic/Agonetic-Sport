/**
 * What a player's page shows first, for its HTML: his ranks among the players of his position, in the clubs of his club's
 * level (docs/audits/2026-12-29/FAILURE_MODES_PLAYER_FIRST.md). The browser works them out from the levels of Europe's
 * clubs, then from the profiles of these players, 0.5 MB asked for one after the other once all its code has started.
 */
import { EMPTY_ADVANCED } from "../services/advanced-filters.js";
import {
  buildEuropeLevels,
  isWomensClub,
  levelPeerClubs,
} from "../services/club-scout.js";
import { readCompactPages } from "../services/compact-reads.js";
import {
  percentileRanks,
  playerCohort,
  profilesOfLevel,
  profileTeam,
} from "../services/player-cohort.js";
import { playerDirectoryScope } from "../services/player-directory.js";
import { paywallMode } from "../services/plan-access.js";
import { publicProfile } from "../services/public-half.js";
import { buildCohorts } from "../services/scouting.js";
import {
  aggregateSeason,
  finishedAppearances,
  MIN_SEASON_MINUTES,
} from "../services/season-player.js";
import { readBeside, within } from "./page-read.js";
import { shownUntil, unchangedS } from "./shown-until.js";

// The API gives up a read after 8 s. The last answer kept replaces one later than `waitMs`: an hour old at most, and up to
// `UNCHANGED_S` while his club has not played (club-first.js).
const READ = Object.freeze({
  waitMs: 250,
  bareMs: 8000,
  budgetMs: 8000,
  keptS: 3600,
  revalidate: 300,
});
const UNCHANGED_S = 6 * 3600;
// What the page waits for all of it (club-first.js, WAIT_MS).
const WAIT_MS = 1200;
// His peers play without him: his ranks move a little without a match of his own.
const SHOWN_MS = 12 * 3600_000;
/** His page's filters when its address names none (hooks/FootballContext.jsx). A visitor with others has another key. */
const FILTERS = Object.freeze({
  query: "",
  league: "all",
  leagues: [],
  match: "all",
  minutes: 0,
  minTotalMinutes: 0,
  basis: "perMatch",
  ranking: "all",
  advanced: EMPTY_ADVANCED,
});

const readEurope = (fetchJson, season) =>
  readBeside(
    fetchJson,
    `/api/clubs/europe?${new URLSearchParams({ season })}`,
    READ,
  );

async function made({
  id,
  season,
  manifest,
  data,
  europe,
  fetchJson,
  now,
  again,
}) {
  const matches = new Map((data.matches || []).map((m) => [m.id, m]));
  const rows = playerDirectoryScope(
    data.appearances || [],
    season,
    FILTERS,
    matches,
  );
  // The page's HTML is the same for all plans: the ranks on the main figures.
  const whole = aggregateSeason(finishedAppearances(data, rows), id),
    subject = paywallMode() ? publicProfile(whole) : whole;
  // Under these minutes the page ranks nobody, and says so by itself.
  if (!(subject.minutes >= MIN_SEASON_MINUTES)) return null;
  let oldest = now;
  const kept = {
    now: !again,
    keptS: Math.max(READ.keptS, unchangedS(data.fixtures, now, UNCHANGED_S)),
    onAt: (at) => (oldest = Math.min(oldest, at)),
  };
  const head = await europe(kept);
  if (!head?.data) return null;
  const levels = buildEuropeLevels(head.data);
  const team = profileTeam(subject.rows, data.teams, season);
  const peers = team && levelPeerClubs(levels, team.id);
  const { params, eligible, key } = playerCohort(
    { manifest, season, focus: "europe", filters: FILTERS, compactMode: true },
    FILTERS,
    {
      id,
      subject,
      overview: true,
      hints: {
        minTotalMinutes: MIN_SEASON_MINUTES,
        teams: peers ? [...peers.ids].sort() : null,
        apart: isWomensClub(levels, team?.id),
      },
    },
  );
  if (!eligible) return null;
  const read = await readCompactPages("players", params, {
    parallelPages: true,
    fetcher: async (address) => {
      const { pathname, search } = new URL(address, "http://api");
      const body = await readBeside(fetchJson, pathname + search, READ)(kept);
      if (body == null) throw new Error("No answer");
      return { ok: true, status: 200, json: async () => body };
    },
  });
  const profiles = read.pages.flatMap((page) =>
    page.players.map((row) => row.profile),
  );
  const cohorts = buildCohorts(
    profilesOfLevel(profiles, peers, id),
    MIN_SEASON_MINUTES,
  );
  return {
    value: {
      key,
      outside: !peers,
      peers: cohorts.groups.get(subject.role?.group)?.profiles.length || 0,
      ranks: percentileRanks(subject, cohorts),
    },
    until: Math.min(shownUntil(data.fixtures, now), oldest + SHOWN_MS),
  };
}

/**
 * Starts the read of Europe's clubs, beside the page's own reads. The function returned gives `{ value, until }`, or null
 * when it is late, refused, or when nobody is ranked: the page is then made without it, as it was. A late one ends
 * behind the page, and the next making has it. `leftMs`: the page's own time left; `again`: it was made before.
 */
export function playerFirstReader(fetchJson, season) {
  const early = readEurope(fetchJson, season);
  return ({ leftMs = Infinity, ...asked }) =>
    within(
      made({
        ...asked,
        fetchJson,
        europe:
          asked.season === season ? early : readEurope(fetchJson, asked.season),
      }),
      Math.min(WAIT_MS, leftMs),
    );
}
