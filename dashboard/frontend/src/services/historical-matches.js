import { cleanLivePlayerName } from "./live-player-name.js";

// Each goal belongs to the beneficiary of the score. Only an explicitly
// incomplete list may account for fewer goals, never more on either side.
export function validScorers({ goals, score, partialGoals }) {
  if (goals == null) return !partialGoals;
  if (!Array.isArray(goals) || !goals.length) return false;
  let [home, away] = score;
  for (const goal of goals) {
    if (!cleanLivePlayerName(goal?.name)) return false;
    if (goal.side === "home") home--;
    else if (goal.side === "away") away--;
    else return false;
  }
  return home >= 0 && away >= 0 && home + away > 0 === (partialGoals === true);
}

// The old NZ National League feed assigns Christchurch United's domestic
// fixtures to the ID now used for South Island United. The two clubs still
// play separately. Keep the fixture ID for results, events and table joins,
// and use Christchurch's own profile for the link.
// https://cufc.co.nz/CUFC-2026-Club-Handbook.pdf#page=15
// https://cufc.co.nz/first-team
const domestic = (league, season) =>
  league === "l_v0000314" && /^202[1-5](?:[-/]\d{4})?$/.test(String(season));

function historicalTeam(team) {
  if (
    team?.id !== "t_v0016581" ||
    team.profileId ||
    !["South Island United FC", "Christchurch United FC"].includes(team.name)
  )
    return team;
  return {
    ...team,
    name: "Christchurch United FC",
    profileId: "t_v0015410",
    imageUrl: null,
    image_url: null,
  };
}

export function historicalFixture(match, league, season) {
  if (
    !domestic(
      match?.leagueId ?? match?.league?.id ?? league,
      match?.season ?? season,
    )
  )
    return match;
  const [left, right] = match.home_team
    ? ["home_team", "away_team"]
    : ["home", "away"];
  const home = historicalTeam(match[left]);
  const away = historicalTeam(match[right]);
  return home === match[left] && away === match[right]
    ? match
    : { ...match, [left]: home, [right]: away };
}

export function historicalTables(tables, league, season) {
  if (!tables?.length || !domestic(league, season)) return tables;
  return tables.map((table) => ({
    ...table,
    rows: table.rows.map(historicalTeam),
  }));
}
