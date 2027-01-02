export const playerId = "p_123456";
export const appearance = (matchId, teamId, leagueId, extra = {}) => ({
  playerId,
  matchId,
  teamId,
  team: teamId,
  leagueId,
  minutes: 90,
  ...extra,
});
