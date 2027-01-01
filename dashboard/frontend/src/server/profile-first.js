import { readBeside, within } from "./page-read.js";

// The API gives up after 8 s. A slow read can use an answer up to an hour old,
// or up to six hours old when the club's league has not played.
export const READ = Object.freeze({
  waitMs: 250,
  bareMs: 8000,
  budgetMs: 8000,
  keptS: 3600,
  revalidate: 300,
});
export const UNCHANGED_S = 6 * 3600;
// Peers in other leagues can play and move the ranks even without a match of this club.
export const SHOWN_MS = 12 * 3600_000;
// Bound the first visit from the start of the page's own read (CP-16).
const WAIT_MS = 1200;

/** Start the Europe read beside the profile. Reuse it only for the season the page actually opens. */
export function firstReader(fetchJson, season, path, make) {
  const readEurope = (season) =>
    readBeside(fetchJson, `${path}?${new URLSearchParams({ season })}`, READ);
  const early = readEurope(season);
  return ({ leftMs = Infinity, ...asked }) => {
    const europe = asked.season === season ? early : readEurope(asked.season);
    return within(
      make({ ...asked, europe, fetchJson }),
      Math.min(WAIT_MS, leftMs),
    );
  };
}
