-- vega:online
SET LOCAL lock_timeout = '3s';

-- Like nation_matches (263), collect a fixture under any of the nation's keys
-- only once. The appearances can still have a different key from the match.
CREATE OR REPLACE FUNCTION api.nation_squad(team_key integer)
RETURNS TABLE(competition_season_id integer, last_date date, player_key integer, matches integer, minutes integer, goals integer,
  assists integer, xg double precision)
LANGUAGE sql STABLE STRICT SECURITY DEFINER ROWS 40 SET search_path = pg_catalog AS $$
  WITH aliases AS MATERIALIZED (
    SELECT team_key AS id
    UNION ALL
    SELECT t.id FROM core.teams t WHERE t.merged_into = team_key
  ), games AS MATERIALIZED (
    SELECT m.id, m.season_id, m.competition_season_id, coalesce(m.match_date, m.kickoff_at::date) AS d
    FROM aliases al JOIN core.matches m ON m.home_team_id = al.id
    UNION ALL
    SELECT m.id, m.season_id, m.competition_season_id, coalesce(m.match_date, m.kickoff_at::date)
    FROM aliases al JOIN core.matches m ON m.away_team_id = al.id
    WHERE m.home_team_id NOT IN (SELECT id FROM aliases)
  ), edition AS MATERIALIZED (
    -- The newest match someone played names the edition: the older ones are not read. Two editions that end the same day
    -- (a match held twice) had no order: the lower key now.
    SELECT g.competition_season_id, g.d AS last_date
    FROM (SELECT * FROM games ORDER BY d DESC NULLS LAST, competition_season_id) g
    CROSS JOIN LATERAL (
      SELECT 1 FROM core.player_match_stats s
      WHERE s.season_id = g.season_id AND s.match_id = g.id AND s.team_id IN (SELECT id FROM aliases) AND s.minutes_played > 0 LIMIT 1) played
    ORDER BY g.d DESC NULLS LAST, g.competition_season_id LIMIT 1
  )
  SELECT e.competition_season_id, e.last_date, s.player_id, count(*)::integer, sum(s.minutes_played)::integer,
    coalesce(sum(s.goals), 0)::integer, coalesce(sum(s.assists), 0)::integer, sum(s.xg)::numeric::float8
  FROM edition e
  JOIN games g ON g.competition_season_id = e.competition_season_id
  JOIN core.player_match_stats s ON s.season_id = g.season_id AND s.match_id = g.id AND s.team_id IN (SELECT id FROM aliases)
  WHERE s.minutes_played > 0
  GROUP BY e.competition_season_id, e.last_date, s.player_id
$$;
REVOKE ALL ON FUNCTION api.nation_squad(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.nation_squad(integer) TO vega_read;

-- Keep the published match_index and its ties (107). Like player_appearances
-- (196), test the stored score before numeric conversion can round it to ±1.
-- PostgreSQL sorts NaN above 1. It cannot qualify a short appearance.
CREATE OR REPLACE VIEW api.match_grades AS
SELECT g.award_season AS season_id, g.match_id AS match_key, api.public_id('match', g.match_id) AS match_id,
  api.public_id('player', g.player_id) AS player_id, api.public_id('team', g.team_id) AS team_id,
  g.role, g.minutes, g.z::numeric::float8 AS match_index,
  (100 / (1 + power(10, -g.z / 4.0)))::numeric::float8 AS grade, g.season_id AS edition_season,
  g.minutes >= 20 OR (g.z <> 'NaN'::real AND abs(g.z) >= 1) AS grade_visible
FROM agg.player_match_grades g;

-- Cap known first-half stoppage minutes at 45 (259). An untimed first
-- change still has a place in the sequence and a score, but no clock.
CREATE OR REPLACE VIEW api.team_change_matches AS
SELECT m.season_id, m.home_team_id AS team_key, m.id AS match_key, m.competition_season_id,
  ev.change_minute,
  ev.scored_then::smallint AS goals_for_then, ev.conceded_then::smallint AS goals_against_then,
  m.home_score AS goals_for, m.away_score AS goals_against,
  ev.scored_total = m.home_score AND ev.conceded_total = m.away_score AS complete
FROM core.matches m
JOIN LATERAL (
  WITH e AS (
    SELECT seq, team_id, event_type, minute, period
    FROM core.match_events
    WHERE season_id = m.season_id AND match_id = m.id
      AND event_type IN ('goal', 'substitution')
      AND (event_type = 'goal' OR team_id = m.home_team_id)
  ), f AS (
    SELECT seq, CASE WHEN period = 'first_half' AND minute > 45 THEN 45::smallint ELSE minute END AS minute
    FROM e WHERE event_type = 'substitution' ORDER BY seq LIMIT 1
  )
  SELECT f.minute AS change_minute,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.seq < f.seq AND e.team_id = m.home_team_id) AS scored_then,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.seq < f.seq AND e.team_id = m.away_team_id) AS conceded_then,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.team_id = m.home_team_id) AS scored_total,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.team_id = m.away_team_id) AS conceded_total
  FROM f LEFT JOIN e ON true
  GROUP BY f.seq, f.minute
) ev ON true
WHERE m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
UNION ALL
SELECT m.season_id, m.away_team_id AS team_key, m.id AS match_key, m.competition_season_id,
  ev.change_minute,
  ev.scored_then::smallint AS goals_for_then, ev.conceded_then::smallint AS goals_against_then,
  m.away_score AS goals_for, m.home_score AS goals_against,
  ev.scored_total = m.away_score AND ev.conceded_total = m.home_score AS complete
FROM core.matches m
JOIN LATERAL (
  WITH e AS (
    SELECT seq, team_id, event_type, minute, period
    FROM core.match_events
    WHERE season_id = m.season_id AND match_id = m.id
      AND event_type IN ('goal', 'substitution')
      AND (event_type = 'goal' OR team_id = m.away_team_id)
  ), f AS (
    SELECT seq, CASE WHEN period = 'first_half' AND minute > 45 THEN 45::smallint ELSE minute END AS minute
    FROM e WHERE event_type = 'substitution' ORDER BY seq LIMIT 1
  )
  SELECT f.minute AS change_minute,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.seq < f.seq AND e.team_id = m.away_team_id) AS scored_then,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.seq < f.seq AND e.team_id = m.home_team_id) AS conceded_then,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.team_id = m.away_team_id) AS scored_total,
    count(*) FILTER (WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties' AND e.team_id = m.home_team_id) AS conceded_total
  FROM f LEFT JOIN e ON true
  GROUP BY f.seq, f.minute
) ev ON true
WHERE m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL;
