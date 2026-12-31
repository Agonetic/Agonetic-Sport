-- vega:online
-- Keep the existing columns and read grants, including the archive's own side names.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.archive_matches AS
SELECT m.season_id, m.id AS match_id, se.label AS season, m.archive_key AS key, m.archive_position AS position,
  cs.archive_key AS competition_id, cs.archive_name AS competition, cs.archive_country AS country,
  m.match_date AS date, m.date_unverified, r.name AS round, coalesce(m.home_team_name, ht.name) AS team1, coalesce(m.away_team_name, awt.name) AS team2,
  m.home_score, m.away_score, m.home_score_et, m.away_score_et, m.home_penalty_score, m.away_penalty_score,
  m.decided_on_penalties, m.status::text AS status, m.note, m.is_neutral,
  (SELECT count(*) FROM core.match_events e WHERE e.season_id = m.season_id AND e.match_id = m.id AND e.event_type = 'goal')::int AS goal_count,
  m.home_score_90, m.away_score_90
FROM core.matches m
JOIN core.seasons se ON se.id = m.season_id
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
LEFT JOIN core.rounds r ON r.id = m.round_id
LEFT JOIN core.teams ht ON ht.id = m.home_team_id
LEFT JOIN core.teams awt ON awt.id = m.away_team_id
WHERE m.archive_key IS NOT NULL;
