/**
 * Goals and assists: in every match, even one it does not follow, the source names whoever has one, and gives nobody else any
 * number. Left empty, they are none: their rates divide by all a player has played, where another figure's divide by the matches
 * that gave it. Read by the lists of the read API and by the site's profiles (docs/audits/2026-12-30/FAILURE_MODES_GOALS_PER_90.md).
 */
export const isNamed = (key) => key === "goals" || key === "assists";

/** The minutes of the longest match, extra time included. Three cup matches of July 2025 give their players 8,307 to 23,707. */
export const LONGEST_MATCH = 120;

/** Whether the rate is over all he has played, or over the matches that gave the figure, as where he cannot have played that long. */
export const overAll = (key, { matches, minutes }) =>
  isNamed(key) && minutes <= LONGEST_MATCH * matches;
