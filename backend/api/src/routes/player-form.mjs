/**
 * GET /api/player-form?season=[&leagues=][&limit=][&list=] — the « En forme » tab of /joueurs (VI-39),
 * computed on read on the page's scope (its season and competitions), finished matches only:
 *
 * - `up` / `down`: a player's last ten graded matches (20 minutes or more) in two windows of five.
 *   A window's grade is the season grade's definition on its matches, the grade of the
 *   minutes-weighted mean z: 100 / (1 + 10^(−z/4)); delta = last − before. Eligible with ten such
 *   matches, FORM_WINDOW_MINUTES in each window and the last within FORM_RECENT_DAYS of the
 *   scope's latest finished match (`as_of`). Rises the largest first, falls the largest first; a
 *   player at 0 is in neither. `grades`: the ten match grades, oldest first.
 * - `minutes`: the last ten finished matches of the scope played by the player's latest club (a
 *   national team never counts), an absence at 0 minutes; the last five against the five before.
 *   Kept from MINUTES_LAST minutes in the last five and a gap of MINUTES_GAP; never a player who
 *   played for another club within those ten matches' span (a transfer is no rise).
 * Only matches within FORM_SPAN_DAYS of `as_of` are read.
 *
 * `list`: one of the two statements alone, `grades` for `up` and `down`, `minutes` for `minutes`; both without it. The page
 * shows one list at a time (docs/audits/2026-12-26/FAILURE_MODES_PLAYER_FORM.md).
 */
import { reject, validateParams } from "../http.mjs";
import { createDataVersions } from "../data-versions.mjs";
import { bindValue, idScopeWhere, parseReadScope, resolveEditions, seasonPlan } from "../publication.mjs";
import { ROLE_LABEL } from "./rankings.mjs";

export const FORM_LIMIT = 50, FORM_DEFAULT = 20, FORM_WINDOW_MINUTES = 225, FORM_RECENT_DAYS = 30,
  FORM_SPAN_DAYS = 150, MINUTES_LAST = 180, MINUTES_GAP = 90;
/** What each value of `list` answers. */
const LISTS = { grades: ["up", "down"], minutes: ["minutes"] };

const grade = (z) => 100 / (1 + 10 ** (-z / 4));
const tenth = (v) => Math.round(v * 10) / 10;
const put = (o, k, v) => (v === null || v === undefined ? o : ((o[k] = v), o));

function identity(r) {
  const row = { id: r.player_id, name: r.name };
  put(row, "image_url", r.image_url);
  put(row, "position", r.role ? (ROLE_LABEL[r.role] ?? r.role) : null);
  if (r.team_id) row.team = { id: r.team_id, name: r.team };
  return row;
}

// The statements' relations (FAILURE_MODES_OPTIMISATIONS.md GH137A); the body ({ data }) and former tag unchanged.
export const FORM_SPEC = { family: "player-form", data: true, ttl: 300, maxBytes: 512 * 1024,
  reads: ["api.season_keys", "api.edition_keys", "api.team_finished_matches", "api.player_identities", "api.player_season_roles",
    "api.team_identities", "api.player_form_grades", "api.player_form_minutes", "api.player_returns"] };

export function createPlayerFormRoute(read, { versioned = createDataVersions(read) } = {}) {
  return async (req, path, params) => (path === "/api/player-form" ? versioned(req, params, FORM_SPEC, (guarded) => form(guarded, params)) : undefined);
}

/** The « En forme » answer, read with `read`. */
async function form(read, params) {
  validateParams(params, ["season", "leagues", "limit", "list"]);
  const scope = parseReadScope(params);
  const rawLimit = params.get("limit");
  if (rawLimit !== null && (!/^\d{1,2}$/.test(rawLimit) || +rawLimit < 1 || +rawLimit > FORM_LIMIT)) reject(400, "Paramètre invalide.");
  const limit = rawLimit === null ? FORM_DEFAULT : Number(rawLimit);
  const list = params.get("list");
  if (list !== null && !Object.hasOwn(LISTS, list)) reject(400, "Paramètre invalide.");
  const asked = (name) => list === null || list === name;
  const editions = await resolveEditions(read, scope);
  const empty = { season: scope.season, ...Object.fromEntries(Object.keys(LISTS).filter(asked).flatMap((name) => LISTS[name]).map((key) => [key, []])) };
  if (editions.seasonId === null || (scope.leagueIds !== null && !editions.ids.length)) return empty;

  // Each statement binds its own values: a value one of them leaves unread has no type.
  const statement = (build) => {
    const values = [];
    const bind = (value) => bindValue(values, value);
    const inScope = (alias) => idScopeWhere(alias, scope, editions, values);
    const asOf = `(SELECT max(t.match_date) FROM api.team_finished_matches t WHERE ${inScope("t")})`;
    const season = bind(editions.seasonId);
    const card = (alias, from = alias) => `c.player_id, c.name, c.image_url, r.role, tc.team_id, tc.name AS team
      FROM ${from} JOIN api.player_identities c ON c.player_key=${alias}.player_key
      LEFT JOIN api.player_season_roles r ON r.season_id=${season}::smallint AND r.player_key=${alias}.player_key
      LEFT JOIN api.team_identities tc ON tc.team_key=${alias}.team_key`;
    return read(build({ bind, inScope, asOf, season, card }), values, seasonPlan(scope));
  };
  const [rows, minutes] = await Promise.all([
    asked("grades") && statement(({ bind, inScope, asOf, card }) =>
      `WITH a AS (SELECT ${asOf} AS d),
            g AS (SELECT f.player_key, f.team_key, f.minutes, f.z, f.match_date, f.kickoff_at, f.match_key
                  FROM api.player_form_grades f, a
                  WHERE ${inScope("f")} AND f.minutes >= 20 AND f.match_date >= a.d - ${bind(FORM_SPAN_DAYS)}::int
                    AND f.team_is_national IS NOT TRUE),
            r AS (SELECT g.*, row_number() OVER (PARTITION BY player_key ORDER BY match_date DESC, kickoff_at DESC NULLS LAST, match_key DESC) AS n FROM g),
            -- The order of the window for the ten marks too: the rows already come in it, and are not sorted again.
            e AS MATERIALIZED (
              SELECT w.*, (z_last - z_before) AS z_delta
              FROM (
                SELECT player_key,
                  sum(z * minutes) FILTER (WHERE n <= 5) / nullif(sum(minutes) FILTER (WHERE n <= 5), 0) AS z_last,
                  sum(z * minutes) FILTER (WHERE n > 5) / nullif(sum(minutes) FILTER (WHERE n > 5), 0) AS z_before,
                  array_agg(z ORDER BY match_date DESC, kickoff_at DESC NULLS LAST, match_key DESC) AS zs, max(team_key) FILTER (WHERE n = 1) AS team_key
                FROM r WHERE n <= 10 GROUP BY player_key
                HAVING count(*) = 10 AND min(team_key) = max(team_key)
                  AND sum(minutes) FILTER (WHERE n <= 5) >= ${bind(FORM_WINDOW_MINUTES)} AND sum(minutes) FILTER (WHERE n > 5) >= ${bind(FORM_WINDOW_MINUTES)}
                  AND max(match_date) >= (SELECT d FROM a) - ${bind(FORM_RECENT_DAYS)}::int) w),
            pick AS ((SELECT 'up' AS list, e.* FROM e WHERE z_delta > 0 ORDER BY z_delta DESC, player_key LIMIT ${bind(limit)})
                     UNION ALL (SELECT 'down', e.* FROM e WHERE z_delta < 0 ORDER BY z_delta ASC, player_key LIMIT ${bind(limit)}))
       SELECT pick.list, pick.z_last, pick.z_before, pick.z_delta, pick.zs,
         EXISTS (SELECT 1 FROM api.player_returns pr WHERE pr.player_key = pick.player_key AND pr.absence_source = 'injury') AS injury_return,
         (SELECT d FROM a)::text AS as_of, ${card("pick")}
       ORDER BY pick.list, CASE WHEN pick.list = 'up' THEN -pick.z_delta ELSE pick.z_delta END, pick.player_key`,
    ),
    // One reading of the appearances, added up by player and club as they come, each with its match's place among the club's last
    // ten (`n`, null for an older match). The matches a player missed are written out for the players of the page alone (`played`).
    // Whoever played for another club since the first of the ten is left out: the club of a player kept is thus his latest.
    asked("minutes") && statement(({ bind, inScope, asOf, season, card }) =>
      `WITH a AS (SELECT ${asOf} AS d),
            tm AS (SELECT t.team_key, t.match_key, t.match_date,
                     row_number() OVER (PARTITION BY t.team_key ORDER BY t.match_date DESC, t.kickoff_at DESC NULLS LAST, t.match_key DESC) AS n
                   FROM api.team_finished_matches t, a WHERE ${inScope("t")} AND t.match_date >= a.d - ${bind(FORM_SPAN_DAYS)}::int),
            last10 AS (SELECT * FROM tm WHERE n <= 10),
            clubs AS MATERIALIZED (SELECT team_key, min(match_date) AS start FROM last10 GROUP BY team_key HAVING count(*) = 10),
            sums AS MATERIALIZED (
              SELECT s.player_key, s.team_key, coalesce(sum(s.minutes) FILTER (WHERE t.n <= 5), 0)::int AS m_last,
                coalesce(sum(s.minutes) FILTER (WHERE t.n > 5), 0)::int AS m_before, max(s.match_date) AS played
              FROM a CROSS JOIN api.player_form_minutes s LEFT JOIN last10 t ON t.team_key = s.team_key AND t.match_key = s.match_key
              WHERE ${inScope("s")} AND s.minutes > 0 AND s.match_date >= a.d - ${bind(FORM_SPAN_DAYS)}::int AND s.team_is_national IS NOT TRUE
              GROUP BY s.player_key, s.team_key),
            pick AS MATERIALIZED (
              SELECT u.player_key, u.team_key, u.m_last, u.m_before FROM sums u JOIN clubs USING (team_key)
              WHERE u.m_last >= ${bind(MINUTES_LAST)} AND u.m_last - u.m_before >= ${bind(MINUTES_GAP)}
                AND NOT EXISTS (SELECT 1 FROM sums o WHERE o.player_key = u.player_key AND o.team_key <> u.team_key AND o.played >= clubs.start)
              ORDER BY u.m_last - u.m_before DESC, u.player_key LIMIT ${bind(limit)}),
            played AS (SELECT p.*, (SELECT array_agg(coalesce((SELECT s.minutes FROM api.player_form_minutes s
                         WHERE s.season_id = ${season}::smallint AND s.match_key = t.match_key AND s.player_key = p.player_key AND s.team_key = p.team_key), 0)::int
                         ORDER BY t.n DESC) FROM last10 t WHERE t.team_key = p.team_key) AS ms FROM pick p)
       SELECT pick.m_last, pick.m_before, pick.ms, (SELECT d FROM a)::text AS as_of, ${card("pick", "played pick")}
       ORDER BY pick.m_last - pick.m_before DESC, pick.player_key`,
    ),
  ]);
  const data = { season: scope.season };
  put(data, "as_of", (rows && rows[0]?.as_of) || (minutes && minutes[0]?.as_of));
  const trend = (list) =>
    rows.filter((r) => r.list === list).map((r) => {
      const last = grade(r.z_last), before = grade(r.z_before);
      return {
        ...identity(r),
        grade_last: tenth(last),
        grade_before: tenth(before),
        delta: tenth(last - before),
        z_delta: Math.round(Number(r.z_delta) * 100) / 100,
        injury_return: Boolean(r.injury_return),
        grades: r.zs.map((z) => tenth(grade(z))).reverse(),
      };
    });
  if (rows) {
    data.up = trend("up");
    data.down = trend("down");
  }
  if (minutes) data.minutes = minutes.map((r) => ({ ...identity(r), minutes_last: r.m_last, minutes_before: r.m_before, delta: r.m_last - r.m_before, minutes: r.ms }));
  return data;
}
