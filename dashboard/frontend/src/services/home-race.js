import { normalizeText } from "../../../shared/archive-text.js";
import { EUROPE_FOCUS } from "../../../shared/competition-scope.js";

const compare = (a, b) => (a === b ? 0 : a < b ? -1 : 1);

/**
 * The home API sends the first six by earned points. In a partial table a
 * docked club can fall behind an unseen row, even on equal points. Publish
 * only the places we can prove. Deductions have no known match date, so
 * only the last point of a club's curve changes.
 */
export function officialRace({ rows, teamCount }, taken) {
  if (!taken.size) return rows;
  const ranked = rows
    .map((row) => {
      const lost = taken.get(row.id);
      if (!lost) return row;
      const points = row.points - lost;
      return {
        ...row,
        points,
        cumulative: row.cumulative.map((p, i, all) =>
          i === all.length - 1 ? points : p,
        ),
      };
    })
    .sort((a, b) => {
      if (a.points !== b.points) return b.points - a.points;
      if (taken.get(a.id) === taken.get(b.id)) return 0;
      // Re-create the home reader's tie order only for a newly level pair.
      return (
        b.difference - a.difference ||
        b.goalsFor - a.goalsFor ||
        compare(normalizeText(a.name), normalizeText(b.name)) ||
        compare(a.name, b.name) ||
        compare(a.id, b.id)
      );
    });
  if (teamCount > rows.length) {
    const floor = rows.at(-1)?.points;
    const uncertain = ranked.findIndex(
      (r) => taken.has(r.id) && r.points <= floor,
    );
    if (uncertain >= 0) return ranked.slice(0, uncertain);
  }
  return ranked;
}

/** A league's matchdays when each club meets every other at home and away, or null (a cup's league phase). */
export function seasonDays(leagueId, teamCount) {
  const league = EUROPE_FOCUS.find((c) => c.id === leagueId);
  return teamCount > 1 && league && league.country !== "UEFA"
    ? 2 * (teamCount - 1)
    : null;
}

/** Under this gap in projected points, neither club is said to finish ahead. */
const LEVEL = 2;
/**
 * The end of the season beside today's table: the points projected for each club, the one seen first, and the club it
 * is told with (the leader of the day, or the next best when the leader stays). Null with nothing ahead to tell.
 */
export function seasonEnd(top, projected, days) {
  const leader = top[0];
  if (
    !days ||
    !projected?.length ||
    !top.some((team) => team.played > 0) ||
    top.every((team) => team.played >= days)
  )
    return null;
  const points = new Map(projected.map((t) => [t.id, t.projectedPoints]));
  if (!top.every((team) => Number.isFinite(points.get(team.id)))) return null;
  const [first, second] = [...projected].sort(
    (a, b) => b.projectedPoints - a.projectedPoints,
  );
  const stays = first.id === leader.id;
  const other = stays ? second : leader;
  const gap = points.get(first.id) - points.get(other.id);
  return {
    points,
    first,
    other,
    kind: gap < LEVEL ? "level" : stays ? "stay" : "change",
  };
}
