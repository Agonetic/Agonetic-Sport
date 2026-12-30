/**
 * An xG the source never measured is missing, not 0 (docs/FAILURE_MODES_MATCH_XG.md, XG-10). For some matches, a third of
 * the European ones of a season, it writes 0 for both teams and every player, whatever the score: averaged with the
 * others, those zeros made a club or a player worse than they are. Failure modes: tests/unmeasured-xg.test.mjs.
 */
const list = (value) => (Array.isArray(value) ? value : []);
const zero = (value) => Number.parseFloat(value) === 0;

/**
 * Whether these are such zeros: each `xg` at 0 or missing, unless the `shots` of those they are of were all counted, at
 * none. A zero beside another figure is a measure: a team, or a player, without a shot. The result the model makes of two
 * zeros, always a draw (`outcome`), proves nothing, nor do shots counted beside them: the source has one for each goal,
 * and no other.
 */
export const neverMeasured = (xg, shots = []) =>
  xg.some(zero) &&
  xg.every((value) => value == null || zero(value)) &&
  !(shots.length > 0 && shots.every(zero));

/**
 * An answer of the API, just read, without the xG the source never measured: its matches and their players then have the
 * shape of those it sends no xG for, which every page knows. The one place where such a zero becomes a missing figure:
 * every reader of the API passes its answers through it, and an answer read twice is the same. It is on every page, so
 * the statistics of one match, by period and by player, have theirs beside its page (measuredFamily, match-xg.js).
 */
export function measured(body) {
  const data = body?.data;
  if (!data) return body;
  const cleared = new Set();
  for (const match of [
    data.match,
    data.featured,
    data.potwMatch,
    data.win?.match,
    ...list(data.matches),
    ...list(data.results),
    ...list(data.otherMatches),
  ]) {
    const { home, away } = match || {};
    if (
      !neverMeasured(
        [match?.xg_home ?? home?.xg, match?.xg_away ?? away?.xg],
        [home?.shots, away?.shots],
      )
    )
      continue;
    cleared.add(match.id);
    delete match.xg_home;
    delete match.xg_away;
    delete match.outcome;
    if (home) home.xg = null;
    if (away) away.xg = null;
    if (match.stats)
      match.stats = match.stats.filter(({ key }) => !/^expected_/.test(key));
  }
  for (const row of [data.row, ...list(data.appearances)])
    if (cleared.has(row?.matchId))
      for (const key of ["xg", "xa", "npxg", "xgot", "xgPlusXa"])
        delete row[key];
  return body;
}
