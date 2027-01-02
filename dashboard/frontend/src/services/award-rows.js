// Keep the shared array contract for the home page and the server-side seed.
// The publication timestamp and model version belong to this particular score.
export function awardRows({ rows, method }) {
  return Array.isArray(rows)
    ? rows.map((row) => ({
        ...row,
        rankingSource: "award",
        awardMethod: method,
      }))
    : null;
}

export function breakoutEntries(body) {
  return (body?.rows || []).map((row) => ({ ...row, score: row.percentile }));
}

export const normalizeLevelBody = (body) =>
  body
    ? {
        ...body,
        role: body.position ?? body.role ?? null,
        rows: (body.rows || []).map((r) => ({
          ...r,
          role: r.positionKey ?? r.role ?? null,
          roleRank: r.positionRank ?? r.roleRank ?? null,
        })),
      }
    : null;
