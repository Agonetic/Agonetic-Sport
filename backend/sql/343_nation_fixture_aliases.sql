-- vega:online
SET LOCAL lock_timeout = '3s';

-- The list and the single-nation summary use the same fixture identities as nation_matches
-- (263). Resolve both opponents before finding same-day and adjacent-day copies. Passing a team
-- restricts both fixture scans to that team's current and former identifiers.
CREATE FUNCTION core.nation_fixture_counts(target integer)
RETURNS TABLE(team integer, matches integer, last_match date)
LANGUAGE sql STABLE AS $$
  WITH nations AS MATERIALIZED (
    SELECT t.id FROM core.teams t
    WHERE t.is_national AND t.merged_into IS NULL AND (target IS NULL OR t.id = target)
  ), aliases AS MATERIALIZED (
    SELECT id, id AS team FROM nations
    UNION ALL
    SELECT t.id, n.id FROM nations n JOIN core.teams t ON t.merged_into = n.id
  ), unique_games AS MATERIALIZED (
    SELECT g.match, g.d, g.h, g.v, least(g.h, g.v) AS a, greatest(g.h, g.v) AS b, g.edition,
      coalesce(cs.cup_key IS NULL AND cs.archive_key IS NULL, true) AS native,
      coalesce(CASE WHEN g.h <= g.v THEN g.hs ELSE g.vs END, -1) AS score_a,
      coalesce(CASE WHEN g.h <= g.v THEN g.vs ELSE g.hs END, -1) AS score_b,
      g.played, g.home_is_nat, g.away_is_nat
    FROM (
      SELECT m.id AS match, coalesce(m.match_date, m.kickoff_at::date) AS d, home.team AS h,
        coalesce(o.merged_into, m.away_team_id) AS v, m.home_score AS hs, m.away_score AS vs, m.competition_season_id AS edition,
        (m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL) AS played,
        true AS home_is_nat, away.id IS NOT NULL AS away_is_nat
      FROM aliases home
      JOIN core.matches m ON m.home_team_id = home.id
      LEFT JOIN core.teams o ON o.id = m.away_team_id
      LEFT JOIN aliases away ON away.id = m.away_team_id
      UNION ALL
      SELECT m.id, coalesce(m.match_date, m.kickoff_at::date), coalesce(o.merged_into, m.home_team_id),
        away.team, m.home_score, m.away_score, m.competition_season_id,
        (m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL),
        false, true
      FROM aliases away
      JOIN core.matches m ON m.away_team_id = away.id
      LEFT JOIN core.teams o ON o.id = m.home_team_id
      WHERE NOT EXISTS (SELECT 1 FROM aliases home WHERE home.id = m.home_team_id)
    ) g
    LEFT JOIN core.competition_seasons cs ON cs.id = g.edition
  ), adjacent AS MATERIALIZED (
    SELECT x.a, x.b, x.score_a, x.score_b, x.w
    FROM (
      SELECT g.a, g.b, g.score_a, g.score_b, g.d AS w, g.d, g.edition FROM unique_games g WHERE g.d IS NOT NULL AND g.edition IS NOT NULL
      UNION ALL
      SELECT g.a, g.b, g.score_a, g.score_b, g.d - 1, g.d, g.edition FROM unique_games g WHERE g.d IS NOT NULL AND g.edition IS NOT NULL
    ) x
    GROUP BY x.a, x.b, x.score_a, x.score_b, x.w
    HAVING min(x.d) <> max(x.d) AND min(x.edition) <> max(x.edition)
  ), candidates AS MATERIALIZED (
    SELECT g.* FROM unique_games g WHERE EXISTS (
      SELECT 1 FROM adjacent j WHERE j.a = g.a AND j.b = g.b AND j.score_a = g.score_a AND j.score_b = g.score_b
        AND (g.d = j.w OR g.d = j.w + 1))
  ), absorbed AS MATERIALIZED (
    SELECT g.match FROM candidates g JOIN candidates k
      ON k.a = g.a AND k.b = g.b AND k.d = g.d + 1 AND k.score_a = g.score_a AND k.score_b = g.score_b
     AND k.edition <> g.edition AND (k.native > g.native OR (k.native = g.native AND k.match < g.match))
    UNION
    SELECT g.match FROM candidates g JOIN candidates k
      ON k.a = g.a AND k.b = g.b AND k.d = g.d - 1 AND k.score_a = g.score_a AND k.score_b = g.score_b
     AND k.edition <> g.edition AND (k.native > g.native OR (k.native = g.native AND k.match < g.match))
  ), surviving_sides AS (
    SELECT g.h AS team, g.d, g.a, g.b,
      CASE WHEN g.d IS NULL OR g.a IS NULL OR g.b IS NULL THEN g.match END AS solo,
      g.played
    FROM unique_games g
    WHERE g.home_is_nat AND NOT EXISTS (SELECT 1 FROM absorbed x WHERE x.match = g.match)
    UNION ALL
    SELECT g.v AS team, g.d, g.a, g.b,
      CASE WHEN g.d IS NULL OR g.a IS NULL OR g.b IS NULL THEN g.match END AS solo,
      g.played
    FROM unique_games g
    WHERE g.away_is_nat AND (NOT g.home_is_nat OR g.v IS DISTINCT FROM g.h)
      AND NOT EXISTS (SELECT 1 FROM absorbed x WHERE x.match = g.match)
  )
  SELECT k.team, count(*)::integer AS matches, max(k.d) FILTER (WHERE k.played) AS last_match
  FROM (
    SELECT s.team, s.d, s.a, s.b, s.solo, bool_or(s.played) AS played
    FROM surviving_sides s
    GROUP BY 1, 2, 3, 4, 5
  ) k
  GROUP BY k.team
$$;
REVOKE ALL ON FUNCTION core.nation_fixture_counts(integer) FROM PUBLIC;

CREATE OR REPLACE FUNCTION api.nation_list(season_key smallint)
RETURNS TABLE(team_id text, team_key integer, name text, image_url text, matches integer, last_match date,
  elo float8, elo_at date, rank integer, season_elo float8, elo_change float8, season_matches integer,
  wins integer, draws integer, losses integer, result_sum float8, expected_sum float8)
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT coalesce(tk.provider_key, 't_v' || lpad(n.id::text, 7, '0')), n.id, n.name, cr.source_url, p.matches, p.last_match,
    e.elo_after::numeric::float8, e.kickoff_at::date,
    tp.rank, tp.elo::numeric::float8, tp.elo_change::numeric::float8, tp.matches, tp.wins, tp.draws, tp.losses,
    tp.result_sum::numeric::float8, tp.expected_sum::numeric::float8
  FROM core.nation_fixture_counts(NULL::integer) p
  JOIN core.teams n ON n.id = p.team
  LEFT JOIN core.provider_ids tk ON tk.entity_type = 'team' AND tk.provider = 'pitchapi' AND tk.entity_id = n.id AND tk.is_current
  LEFT JOIN core.assets cr ON cr.id = n.crest_asset_id
  LEFT JOIN LATERAL (
    SELECT x.elo_after, x.kickoff_at FROM agg.team_elo x WHERE x.team_id = n.id ORDER BY x.kickoff_at DESC NULLS LAST LIMIT 1
  ) e ON true
  LEFT JOIN agg.team_power tp ON tp.season_id = season_key AND tp.team_id = n.id AND tp.scope = 'nations'
$$;
REVOKE ALL ON FUNCTION api.nation_list(smallint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.nation_list(smallint) TO vega_read;

CREATE OR REPLACE FUNCTION api.nation_summary(season_key smallint, target_team_id integer)
RETURNS TABLE(team_id text, team_key integer, name text, image_url text, matches integer, last_match date,
  elo float8, elo_at date, rank integer, season_elo float8, elo_change float8, season_matches integer,
  wins integer, draws integer, losses integer, result_sum float8, expected_sum float8, provisional boolean)
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT coalesce(tk.provider_key, 't_v' || lpad(n.id::text, 7, '0')), n.id, n.name, cr.source_url, p.matches, p.last_match,
    e.elo_after::numeric::float8, e.kickoff_at::date,
    tp.rank, tp.elo::numeric::float8, tp.elo_change::numeric::float8, tp.matches, tp.wins, tp.draws, tp.losses,
    tp.result_sum::numeric::float8, tp.expected_sum::numeric::float8, coalesce(tp.provisional, false)
  FROM core.nation_fixture_counts(target_team_id) p
  JOIN core.teams n ON n.id = p.team
  LEFT JOIN core.provider_ids tk ON tk.entity_type = 'team' AND tk.provider = 'pitchapi' AND tk.entity_id = n.id AND tk.is_current
  LEFT JOIN core.assets cr ON cr.id = n.crest_asset_id
  LEFT JOIN LATERAL (
    SELECT x.elo_after, x.kickoff_at FROM agg.team_elo x WHERE x.team_id = n.id ORDER BY x.kickoff_at DESC NULLS LAST LIMIT 1
  ) e ON true
  LEFT JOIN agg.team_power tp ON tp.season_id = season_key AND tp.team_id = n.id AND tp.scope = 'nations'
$$;
REVOKE ALL ON FUNCTION api.nation_summary(smallint, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.nation_summary(smallint, integer) TO vega_read;
