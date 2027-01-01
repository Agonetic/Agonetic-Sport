/**
 * The points a league took from its clubs, for the pages the server draws: a club's text and first view
 * (entity-bootstrap.js, club-first.js), the home's cards (home-bootstrap.js). The league's official table alone has them.
 */
import { deductionsOf } from "../services/points-deducted.js";
import { SPORTSCORE_LEAGUES } from "../services/sportscore-standings.js";
import { readBeside, within } from "./page-read.js";

// As the other reads of a club's first view (club-first.js).
const TABLE_READ = Object.freeze({
  waitMs: 250,
  bareMs: 2000,
  budgetMs: 8000,
  keptS: 3600,
  revalidate: 300,
});
/** They hold for weeks: the last table that says them serves a day, and what is kept is looked at in any case. */
const TAKEN_S = 24 * 3600;
const LOOK_MS = 100;

/**
 * The read of a league's table (readBeside), null where the league has no official one. From the end of a match to the
 * next read of the official table, the API gives its own for the season in progress (`current`), worked out from the
 * matches: it says nothing of what was taken. In an ended season that table is the site's, with what it could confirm.
 */
export function officialTable(
  fetchJson,
  league,
  season,
  {
    current,
    revalidate = TABLE_READ.revalidate,
    onHeaders,
    waitMs = TABLE_READ.waitMs,
  },
) {
  if (!SPORTSCORE_LEAGUES[league]) return null;
  return readBeside(
    fetchJson,
    `/api/standings?${new URLSearchParams({ competition: league, season })}`,
    {
      ...TABLE_READ,
      waitMs,
      revalidate,
      onHeaders,
      says: (body) => !(current && body?.source === "Vega"),
    },
  );
}

/** By club, the points taken by `table` (officialTable). Null when no answer says it within `ms`. */
export async function pointsTaken(table, ms, onFresh) {
  if (!table) return new Map();
  // A kept answer may carry deductions for a day, but not the current positions.
  let kept = false;
  return within(
    table({
      // Only a page displaying positions needs the immediate renewal. The
      // fallback still supplies deductions if the renewal misses its window.
      now: !onFresh || ms <= 0,
      sure: true,
      keptS: TAKEN_S,
      onAt: (_, fallback) => {
        kept = fallback;
      },
    }).then((body) => {
      if (body === undefined) return null;
      if (!kept && body) onFresh?.(body);
      return deductionsOf(body);
    }),
    Math.max(LOOK_MS, ms),
  );
}
