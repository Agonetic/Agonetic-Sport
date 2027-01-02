/** The sides of a club's game told in one line each, by the phase that names it; `way`: 1 when more is better. */
const LINES = [
  { key: "xg", phase: "attack", way: 1 },
  { key: "xga", phase: "defence", way: -1 },
  { key: "fieldTilt", phase: "control", way: 1 },
  { key: "xgSet", phase: "setpieces", way: 1 },
];

/**
 * A club beside its league on each of them: its figure, its rank among the clubs that have one, and every club's place
 * from the worst (0) to the best (1). A side of the game without the club's own figure has no line.
 */
export function clubLines(club, league) {
  return LINES.flatMap(({ key, phase, way }) => {
    const rows = league.filter((c) => Number.isFinite(c.values[key]));
    if (!rows.some((c) => c.id === club.id)) return [];
    const scores = rows.map((c) => way * c.values[key]),
      low = Math.min(...scores),
      span = Math.max(...scores) - low;
    const clubs = rows.map((c, i) => ({
      id: c.id,
      name: c.name,
      value: c.values[key],
      rank: 1 + scores.filter((score) => score > scores[i]).length,
      at: span ? (scores[i] - low) / span : 0.5,
    }));
    const { value, rank } = clubs.find((c) => c.id === club.id);
    return [{ key, phase, value, rank, total: rows.length, clubs }];
  });
}
