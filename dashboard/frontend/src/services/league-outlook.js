import { leagueReview } from "./league-review.js";

const finite = Number.isFinite;
const rate = (total, played) =>
  played > 0 && finite(total) ? total / played : null;
const sum = (log, key) => log.reduce((total, game) => total + game[key], 0);

export function outlookRows(matches, official = [], venue = "all", last = 0) {
  const current = leagueReview(matches, official, venue, last);
  return current.map((row, i) => {
    const { played, points, log, deducted = 0 } = row;
    const complete = played > 0 && log.length === played;
    const covered = complete && log.every((game) => finite(game.xpts));
    // When the fixture feed lags the table, do not divide partial game
    // totals by the published number of matches.
    const totals = complete ? row : official[i];
    const xpts = covered ? sum(log, "xpts") : null;
    return {
      ...row,
      xpts,
      deducted,
      earned: finite(points) ? points + deducted : null,
      gap: xpts != null && finite(points) ? points + deducted - xpts : null,
      xg: covered ? sum(log, "xg") / played : null,
      xga: covered ? sum(log, "xga") / played : null,
      ppg: rate(points, played),
      gf: rate(totals?.goalsFor, played),
      ga: rate(totals?.goalsAgainst, played),
    };
  });
}
