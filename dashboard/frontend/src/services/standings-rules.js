/** League and cup tables start with the same counts, including teams still waiting to play. */
export const EMPTY_RECORD = Object.freeze({
  played: 0,
  wins: 0,
  draws: 0,
  losses: 0,
  goalsFor: 0,
  goalsAgainst: 0,
  points: 0,
});

export function recordResult(row, scored, conceded, winPoints = 3) {
  row.played++;
  row.goalsFor += scored;
  row.goalsAgainst += conceded;
  if (scored > conceded) {
    row.wins++;
    row.points += winPoints;
  } else if (scored < conceded) {
    row.losses++;
  } else {
    row.draws++;
    row.points++;
  }
}

const EUROPE = new Set(["cl", "cl-q", "el", "el-q", "ecl"]);
export const isEuropeanZone = (zone) => EUROPE.has(zone);

export function zoneFamily(zone) {
  if (zone === "cl" || zone === "cl-q") return "cl";
  if (isEuropeanZone(zone)) return "europe";
  return zone === "relegation-po" ? "relegation" : (zone ?? null);
}
