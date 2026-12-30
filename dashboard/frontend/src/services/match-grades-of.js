/** The key and the shape of a match's grades (match-grades.js), without its hooks: the page's HTML brings them too. */
export const matchGradesKey = (matchId) => `match-grades:${matchId || "none"}`;

/** { playerId → { grade, rank, and the player's appearance } } from the route's body, the grades shown only; an empty map without one. */
export function gradesOf(body) {
  const out = new Map();
  for (const g of body?.grades || []) {
    if (g.grade == null) continue;
    out.set(g.playerId, {
      grade: g.grade,
      gradeExact: g.gradeExact,
      rank: g.rank,
      name: g.name ?? null,
      imageUrl: g.imageUrl ?? null,
      team: g.team ?? null,
      teamId: g.teamId ?? null,
      minutes: g.minutes,
      goals: g.goals ?? null,
      assists: g.assists ?? null,
    });
  }
  return out;
}
