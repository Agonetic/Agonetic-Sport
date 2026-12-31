/**
 * What an alert may watch, as the base keeps it (sql/014, `rule`): written by Agon's tool from names already read
 * (backend/assistant/src/tools/alerts.mjs), checked again by the store, read by the hourly check (alert-watch.mjs).
 *
 *   { kind: "rise",    leagues, ageMin?, ageMax?, line? }            his grade climbs over his last five matches
 *   { kind: "starter", leagues, ageMin?, ageMax?, line? }            from the bench to the eleven over his last five matches
 *   { kind: "stat", stat, min, leagues?, ageMin?, ageMax?, line?, minutes? }   a season's figure reaches `min`
 *   { kind: "player", player, on }                                   one player's matches: each, those he scores in, or scores or assists
 */
export const LEAGUES_MAX = 8;
export const AGES = [14, 50];
/** The player's line, as the read of the players takes it. */
export const LINES = ["G", "D", "M", "A"];
export const EVENTS = ["match", "goal", "involved"];
/** The season figures an alert may wait on: the read's own keys. */
export const STATS = ["goals", "assists", "xg", "npxg", "xa", "shots", "shotsOnTarget", "chancesCreated", "bigChancesCreated", "dribbles", "duelsWon", "tackles", "interceptions", "recoveries", "clearances", "saves", "goalsPrevented", "grade"];

const LEAGUE_ID = /^l_(?:[A-Za-z0-9]{6}|v\d{7})$/;
const PLAYER_ID = /^p_[A-Za-z0-9]{6,8}$/;
const isRecord = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const isNamed = (value, pattern) => isRecord(value) && Object.keys(value).sort().join() === "id,name" && pattern.test(value.id) && typeof value.name === "string" && value.name.length >= 1 && value.name.length <= 100 && value.name.isWellFormed() && !/\p{C}/u.test(value.name);
const isWithin = (value, [low, high]) => Number.isInteger(value) && value >= low && value <= high;
const isLeagues = (value) => Array.isArray(value) && value.length >= 1 && value.length <= LEAGUES_MAX && value.every((one) => isNamed(one, LEAGUE_ID)) && new Set(value.map(({ id }) => id)).size === value.length;

const PEOPLE = {
  ageMin: (value) => isWithin(value, AGES),
  ageMax: (value) => isWithin(value, AGES),
  line: (value) => LINES.includes(value),
};
/** The fields of each kind, and those it needs. */
const KINDS = {
  rise: [["leagues"], { leagues: isLeagues, ...PEOPLE }],
  starter: [["leagues"], { leagues: isLeagues, ...PEOPLE }],
  stat: [["stat", "min"], { stat: (value) => STATS.includes(value), min: (value) => Number.isFinite(value) && value > 0 && value <= 100_000, leagues: isLeagues, minutes: (value) => isWithin(value, [1, 6000]), ...PEOPLE }],
  player: [["player", "on"], { player: (value) => isNamed(value, PLAYER_ID), on: (value) => EVENTS.includes(value) }],
};

export function isRule(rule) {
  if (!isRecord(rule) || !Object.hasOwn(KINDS, rule.kind)) return false;
  const [needed, fields] = KINDS[rule.kind];
  const { kind: _, ...given } = rule;
  return (
    needed.every((key) => Object.hasOwn(given, key)) &&
    Object.entries(given).every(([key, value]) => Object.hasOwn(fields, key) && fields[key](value)) &&
    !(rule.ageMin > rule.ageMax)
  );
}
