/**
 * The points a league took from its clubs, off its official table: what the
 * wins and draws are worth less what the table gives, whatever the matches it
 * counts. Where half the clubs or more lack points, the league counts them by
 * another rule (halved before a play-off): nothing was taken. The projection
 * starts from the same rule (backend/vega/forecast.py, DEDUCTIONS).
 */
export function pointsDeducted(rows = []) {
  const taken = new Map();
  for (const r of rows) {
    if (r.wins + r.draws + r.losses !== r.played) return new Map();
    const count = 3 * r.wins + r.draws - r.points;
    if (count > 0) taken.set(r.id, count);
  }
  return 2 * taken.size < rows.length ? taken : new Map();
}

/**
 * A race's clubs (`points`, and `cumulative` after each match) at their official points, `taken` by club. The table
 * does not say when the league took them: they leave the last match, what a club had before it stays.
 */
export function officialRace(rows, taken = new Map()) {
  if (!rows.some((row) => taken.get(row.id))) return rows;
  return rows
    .map((row) => {
      const points = row.points - (taken.get(row.id) ?? 0);
      return points === row.points
        ? row
        : {
            ...row,
            points,
            cumulative: row.cumulative.map((before, i, all) =>
              i === all.length - 1 ? points : before,
            ),
          };
    })
    .sort((a, b) => b.points - a.points);
}

/** The points taken from each club, by the answer of the league's official table (null: none known). */
export function deductionsOf(body) {
  const { source, tables } = body || {};
  if (tables?.length !== 1 || tables[0].incomplete) return new Map();
  const rows = tables[0].rows || [];
  if (source !== "Vega") return pointsDeducted(rows);
  // Only sanctions the API explicitly confirmed against a published table.
  return new Map(
    rows
      .filter(
        (r) =>
          Number.isInteger(r.deducted) &&
          r.deducted > 0 &&
          r.wins + r.draws + r.losses === r.played &&
          3 * r.wins + r.draws - r.points === r.deducted,
      )
      .map((r) => [r.id, r.deducted]),
  );
}
