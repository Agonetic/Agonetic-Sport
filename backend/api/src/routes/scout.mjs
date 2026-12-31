/**
 * GET /api/read/players/scout?depth=full&season=&metrics= — a search for players on several statistics at once, by
 * position, age and level. Reserved like every figure of /api/read/players (`depth`, dashboard/shared/plan-access.js).
 *
 *   leagues, minutes   the matches counted, and the fewest minutes in them (450 by default, 90 at least)
 *   universe           men (by default) or women: never compared with one another
 *   metrics            one to eight of SCOUT_KEYS
 *   positions          of the nine of the Score Agonetic
 *   minAge, maxAge     on the season's last day, or today when sooner; a player of unknown age fits neither, and
 *                      `unknownAges` says how many were left out for it
 *   minScore, without  the Score Agonetic at least, and a club whose players of the season are left out
 *   among              up to 50 players, measured whatever the filters above, in this order: a comparison
 *
 * `values`: by 90 minutes, in % for a ratio. `ranks`: the place among the `peers` of his position with the same
 * matches and minutes, 0 to 100, as the site's profiles count it (mid-rank, player-profile.js percentile). A statistic known on
 * fewer minutes than `minutes` is not measured: null, and a search leaves that player out (`unmeasured`). `mean`: that
 * of the ranks, the order of a search. The filters narrow the answer, never the group a rank is counted in.
 *
 * Tests: test/scout.test.mjs.
 */
import { reject, validateParams } from "../http.mjs";
import { createDataVersions } from "../data-versions.mjs";
import { bindValue, idScopeWhere, parseReadScope, resolveEditions, seasonPlan } from "../publication.mjs";
import { fullDepth, ROLE_LABEL } from "./rankings.mjs";

const LIMIT = 10,
  LIMIT_MAX = 50,
  METRICS_MAX = 8,
  /** Under it, a season has no profile (vega/embedding.py, MIN_MINUTES), which says who are men and women. */
  MINUTES = 450,
  MINUTES_MIN = 90;

const PER_90 = {
  goals: "goals", assists: "assists", xg: "xg", npxg: "npxg", xgot: "xgot", xa: "xa", shots: "shots", shotsOnTarget: "shots_on_target", touchesBox: "touches_box",
  chancesCreated: "chances_created", bigChancesCreated: "big_chances_created", passesFinalThird: "passes_final_third", dribbles: "dribbles", touches: "touches",
  passesAccurate: "passes_accurate", duelsWon: "duels_won", tackles: "tackles", interceptions: "interceptions", recoveries: "recoveries",
  clearances: "clearances", blocks: "blocks", saves: "saves", goalsPrevented: "goals_prevented", finishingDelta: "finishing",
};
const RATIOS = { passAccuracy: "pass_accuracy", duelRate: "duel_rate" };
/** The statistics a search takes: those where more is better. */
export const SCOUT_KEYS = Object.freeze([...Object.keys(PER_90), ...Object.keys(RATIOS)]);
const POSITIONS = Object.keys(ROLE_LABEL);

const PLAYER = /^p_(?:[A-Za-z0-9]{6}|v\d{7})$/;
const TEAM = /^t_(?:[A-Za-z0-9]{6}|v\d{7})$/;

export const SCOUT_SPEC = {
  family: "scout",
  data: true,
  ttl: 600,
  maxBytes: 128 * 1024,
  // An age is said on the day.
  clock: "day",
  reads: [
    "api.season_keys", "api.edition_keys", "api.player_list_editions", "api.player_list_teams", "api.player_levels_keys", "api.player_replacement_ages",
    "api.player_levels", "api.player_identities", "api.internal_id",
  ],
};

export function createScoutRoute(read, { versioned = createDataVersions(read) } = {}) {
  return async (req, path, params) => (path === "/api/read/players/scout" ? versioned(req, params, SCOUT_SPEC, (guarded) => scout(guarded, params)) : undefined);
}

function numberOf(params, name, low, high, fallback = null) {
  const raw = params.get(name);
  if (raw === null) return fallback;
  if (!/^\d{1,4}(?:\.\d)?$/.test(raw) || Number(raw) < low || Number(raw) > high) reject(400, "Paramètre invalide.");
  return Number(raw);
}
const wholeOf = (...asked) => {
  const value = numberOf(...asked);
  if (value !== null && !Number.isInteger(value)) reject(400, "Paramètre invalide.");
  return value;
};
/** A list of distinct words, each one valid; null when it was not asked. */
function listOf(params, name, isValid, most) {
  const raw = params.get(name);
  if (raw === null) return null;
  const words = raw.split(",");
  if (words.length > most || new Set(words).size !== words.length || !words.every(isValid)) reject(400, "Paramètre invalide.");
  return words;
}

function askedOf(params) {
  validateParams(params, ["season", "leagues", "depth", "minutes", "universe", "metrics", "positions", "minAge", "maxAge", "minScore", "without", "among", "limit"]);
  if (!fullDepth(params)) reject(400, "Filtre réservé.");
  const asked = {
    scope: parseReadScope(params),
    metrics: listOf(params, "metrics", (key) => SCOUT_KEYS.includes(key), METRICS_MAX),
    positions: listOf(params, "positions", (key) => POSITIONS.includes(key), POSITIONS.length),
    among: listOf(params, "among", (id) => PLAYER.test(id), LIMIT_MAX),
    minutes: wholeOf(params, "minutes", MINUTES_MIN, 6000, MINUTES),
    minAge: wholeOf(params, "minAge", 15, 45),
    maxAge: wholeOf(params, "maxAge", 15, 45),
    minScore: numberOf(params, "minScore", 0, 100),
    limit: wholeOf(params, "limit", 1, LIMIT_MAX, LIMIT),
    universe: params.get("universe") ?? "men",
    without: params.get("without"),
  };
  if (!asked.metrics || !["men", "women"].includes(asked.universe)) reject(400, "Paramètre invalide.");
  if (asked.without !== null && !TEAM.test(asked.without)) reject(400, "Paramètre invalide.");
  if (asked.minAge !== null && asked.maxAge !== null && asked.minAge > asked.maxAge) reject(400, "Paramètre invalide.");
  return asked;
}

/** A statistic of the pool, by 90 minutes or in %, null when it is known on too few minutes. */
function valueSql(key, least) {
  const column = RATIOS[key];
  if (column) return `CASE WHEN sum(r.${column}_minutes) >= ${least} THEN 100::float8 * sum(r.${column}_numerator) / nullif(sum(r.${column}_denominator), 0) END`;
  return `CASE WHEN sum(r.${PER_90[key]}_minutes) >= ${least} THEN 90::float8 * sum(r.${PER_90[key]}_sum) / nullif(sum(r.${PER_90[key]}_minutes), 0) END`;
}

function statementOf(asked, editions) {
  const values = [];
  const bind = (value) => bindValue(values, value);
  const inScope = idScopeWhere("r", asked.scope, editions, values);
  const season = `${bind(editions.seasonId)}::smallint`;
  const least = `${bind(asked.minutes)}::int`;
  const each = (build) => asked.metrics.map((_, i) => build(i));
  const isMeasured = each((i) => `v${i} IS NOT NULL`).join(" AND ");
  const isAged = asked.minAge !== null || asked.maxAge !== null;
  const amongKeys = asked.among && `ARRAY(SELECT api.internal_id('player', k) FROM unnest(${bind(asked.among)}::text[]) k)`;
  // The positions the answer can hold: the others are not ranked at all.
  const positions = asked.among
    ? ` AND l.position = ANY(ARRAY(SELECT o.position FROM api.player_levels_keys o WHERE o.season_id = ${season} AND o.player_key = ANY(${amongKeys})))`
    : asked.positions
      ? ` AND l.position = ANY(${bind(asked.positions)}::text[])`
      : "";
  const filters = asked.among
    ? [`p.player_key = ANY(${amongKeys})`]
    : [
        asked.minScore !== null && `p.score >= ${bind(asked.minScore)}::float8`,
        asked.without && `p.player_key <> ALL(ARRAY(SELECT t.player_id FROM api.player_list_teams t WHERE t.season_id = ${season} AND t.team_id = api.internal_id('team', ${bind(asked.without)})))`,
      ].filter(Boolean);
  const ages = [asked.minAge !== null && `age >= ${bind(asked.minAge)}::int`, asked.maxAge !== null && `age <= ${bind(asked.maxAge)}::int`].filter(Boolean);
  const order = asked.among ? `array_position(${bind(asked.among)}::text[], c.player_id)` : "k.mean DESC, k.score DESC NULLS LAST, k.player_key";
  // The place is counted once for each statistic: one sort of the pool, a few thousand rows.
  const text = `WITH pool AS MATERIALIZED (
      SELECT r.player_id AS player_key, sum(r.matches)::int AS matches, sum(r.total_minutes)::int AS minutes, ${each((i) => `${valueSql(asked.metrics[i], least)} AS v${i}`).join(", ")}
      FROM api.player_list_editions r WHERE ${inScope} GROUP BY r.player_id HAVING sum(r.total_minutes) >= ${least}
    ), placed AS MATERIALIZED (
      SELECT q.*, l.position AS role, l.score, count(*) OVER (PARTITION BY l.position)::int AS peers,
        ${each((i) => `CASE WHEN q.v${i} IS NOT NULL THEN 50 * ((rank() OVER w${i} - 1)::float8 / count(*) OVER (PARTITION BY l.position, q.v${i} IS NULL) + cume_dist() OVER w${i}) END AS r${i}`).join(",\n        ")}
      FROM pool q JOIN api.player_levels_keys l ON l.season_id = ${season} AND l.player_key = q.player_key AND l.universe = ${bind(asked.universe)}${positions}
      WINDOW ${each((i) => `w${i} AS (PARTITION BY l.position, q.v${i} IS NULL ORDER BY q.v${i})`).join(", ")}
    ), chosen AS MATERIALIZED (
      SELECT p.*, (${each((i) => `p.r${i}`).join(" + ")}) / ${asked.metrics.length} AS mean FROM placed p${filters.length ? ` WHERE ${filters.join(" AND ")}` : ""}
    ), aged AS MATERIALIZED (
      SELECT h.*, a.age FROM chosen h LEFT JOIN api.player_replacement_ages a ON a.season_id = ${season} AND a.player_key = h.player_key
    ), kept AS MATERIALIZED (
      SELECT * FROM aged${asked.among ? "" : ` WHERE ${[isMeasured, ...ages].join(" AND ")}`}
    ), named AS (
      SELECT k.*, c.player_id, c.name, t.team_id, t.team, row_number() OVER (ORDER BY ${order}) AS place
      FROM (SELECT * FROM kept k ${asked.among ? "" : `ORDER BY ${order} LIMIT ${bind(asked.limit)}`}) k
      JOIN api.player_identities c ON c.player_key = k.player_key
      LEFT JOIN api.player_levels t ON t.season_id = ${season} AND t.player_key = k.player_key
    )
    SELECT (SELECT count(*)::int FROM kept) AS total,
      (SELECT count(*)::int FROM aged WHERE NOT (${isMeasured})) AS unmeasured,
      ${isAged ? `(SELECT count(*)::int FROM aged WHERE age IS NULL AND ${isMeasured})` : "NULL::int"} AS unknown_ages,
      coalesce((SELECT json_agg(to_json(n) ORDER BY n.place) FROM named n), '[]'::json) AS players`;
  return { text, values };
}

const round = (value, digits) => (value === null ? null : Math.round(value * 10 ** digits) / 10 ** digits);

async function scout(read, params) {
  const asked = askedOf(params);
  const { scope, metrics, minutes, among } = asked;
  const answer = { season: scope.season, minutes, metrics };
  const editions = await resolveEditions(read, scope);
  if (editions.seasonId === null || (scope.leagueIds !== null && !editions.ids.length)) return { ...answer, total: 0, players: [] };
  const { text, values } = statementOf(asked, editions);
  const [found] = await read(text, values, seasonPlan(scope));
  const of = (row, letter, digits) => Object.fromEntries(metrics.map((key, i) => [key, round(row[`${letter}${i}`], digits)]));
  return {
    ...answer,
    total: found.total,
    ...(!among && found.unmeasured && { unmeasured: found.unmeasured }),
    ...(!among && found.unknown_ages && { unknownAges: found.unknown_ages }),
    players: found.players.map((r) => ({
      id: r.player_id,
      name: r.name,
      ...(r.age !== null && { age: r.age }),
      role: r.role,
      position: ROLE_LABEL[r.role] ?? r.role,
      ...(r.team_id && { team: { id: r.team_id, name: r.team } }),
      score: round(r.score, 1),
      matches: r.matches,
      minutes: r.minutes,
      peers: r.peers,
      values: of(r, "v", 2),
      ranks: of(r, "r", 0),
      mean: round(r.mean, 0),
    })),
  };
}
