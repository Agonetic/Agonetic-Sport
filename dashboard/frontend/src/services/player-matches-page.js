/**
 * The page of a player's matches (/joueurs/matchs) made by the server with its list: the part of the address its HTML is
 * made with, as one segment of the internal path, for the proxy that chooses the page and the route that makes it.
 */
const PLAYER = /^p_(?:[A-Za-z0-9]{6}|v\d{7})$/;
const TEAM = /^t_(?:[A-Za-z0-9]{6}|v\d{7})$/;
const LEAGUE = /^l_(?:[A-Za-z0-9]{6}|v\d{7})$/;
const SEASON = /^\d{4}\/\d{4}$/;
// What asks for another list than one season's: a career, a period, a publication of its own.
const OTHER_LIST = ["careerGroup", "careerKey", "from", "to", "v"];

/** The name of the season's read the page's HTML brings (server/player-matches-bootstrap.js). */
export const playerMatchesKey = (id, season) =>
  `player-matches:${id}:${season}`;

/** The value of a parameter the site writes in JSON (PlayerSeasonStats.jsx), null when it is not written its way. */
function written(value) {
  try {
    const parsed = JSON.parse(value);
    return JSON.stringify(parsed) === value ? parsed : null;
  } catch {
    return null;
  }
}

/** `<player>~<season>[~<team>[~<competition>]]`, or "" when the browser alone makes the page, as for a season not named. */
export function playerMatchesSegment(params) {
  const id = params.get("id") || "",
    group = params.get("matchGroup"),
    competition = params.get("matchCompetition");
  if (!PLAYER.test(id) || OTHER_LIST.some((name) => params.has(name)))
    return "";
  let season = params.get("season") || "";
  const parts = [];
  if (group !== null) {
    const parsed = written(group);
    if (!Array.isArray(parsed) || parsed.length !== 2 || !TEAM.test(parsed[1]))
      return "";
    [season] = parsed;
    parts.push(parsed[1]);
  }
  if (competition !== null) {
    const league = written(competition);
    if (!parts.length || !LEAGUE.test(league)) return "";
    parts.push(league);
  }
  if (!SEASON.test(season)) return "";
  return [id, season.replace("/", "-"), ...parts].join("~");
}

/** The address's query the page of `segment` is made with, null when it is none of playerMatchesSegment's. */
export function playerMatchesQuery(segment) {
  let decoded = "";
  try {
    decoded = decodeURIComponent(segment || "");
  } catch {}
  const [id, dashed = "", team, league] = decoded.split("~");
  const season = dashed.replace("-", "/");
  const params = new URLSearchParams({ id, season });
  if (team !== undefined)
    params.set("matchGroup", JSON.stringify([season, team]));
  if (league !== undefined)
    params.set("matchCompetition", JSON.stringify(league));
  return decoded && playerMatchesSegment(params) === decoded ? params : null;
}
