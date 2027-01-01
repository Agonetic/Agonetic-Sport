import { normalizeText } from "../../../shared/archive-text.js";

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
