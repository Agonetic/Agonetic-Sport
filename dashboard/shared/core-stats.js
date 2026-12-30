/**
 * The figures of a player that everyone reads, and those a plan opens (docs/COMPTES_SITE.md section 16). One list, two readers:
 *   - the read API leaves the others out of /api/read/players, /api/read/player and /api/read/club unless `depth=full` is
 *     asked, which the gate refuses without the plan (dashboard/shared/plan-access.js, `playerStats`);
 *   - the site, to put the lock where they would be.
 * A match's own page keeps every figure of that match: they are its facts.
 */
export const CORE_STATS = [
  "goals",
  "assists",
  "xg",
  "xa",
  "shots",
  "shotsOnTarget",
  "chancesCreated",
  "dribbles",
  "touches",
  "passesAccurate",
  "passesAttempted",
  "passAccuracy",
  "duelsWon",
  "duelsLost",
  "duelRate",
  "tackles",
  "interceptions",
  "saves",
  "goalsPrevented",
  "goalsConceded",
];
const CORE = new Set(CORE_STATS);
export const isCoreStat = (key) => CORE.has(key);
