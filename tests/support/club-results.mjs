export const CLUB = "t_club", OTHER = "t_other";
export const goal = (minute, mine, extra = {}) => ({ isGoal: true, minute, teamId: mine ? CLUB : OTHER, ...extra });
export const row = (gf, ga, shots) => ({ gf, ga, points: gf > ga ? 3 : gf === ga ? 1 : 0, result: gf > ga ? "V" : gf === ga ? "N" : "D", match: { shots } });
