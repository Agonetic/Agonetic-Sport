/**
 * Goals and assists: in every match, even one it does not follow, the source names whoever has one, and gives nobody else any
 * number. Left empty, they are none: their rates divide by all a player has played, where another figure's divide by the matches
 * that gave it. Read by the lists of the read API and by the site's profiles (docs/audits/2026-12-30/FAILURE_MODES_GOALS_PER_90.md).
 */
export const isNamed = (key) => key === "goals" || key === "assists";
