-- vega:online
-- Match the half totals (294) for both JSON and delimited goal qualifiers.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.match_analysis_actions AS
SELECT a.season_id, a.match_id, a.ordinal, a.team_id, a.type_code, a.period_code,
       a.minute, a.second, a.x, a.y, a.end_x, a.end_y, a.outcome_code,
       CASE WHEN a.type_code BETWEEN 13 AND 16 THEN a.event_id::text END AS shot_id,
       coalesce(p.short_name, p.name, '') AS player_name,
       CASE WHEN a.type_code IN (1, 15, 17) THEN a.qualifiers END AS flags,
       a.player_id AS player_key,
       CASE WHEN a.type_code = 16 THEN core.opta_own_goal(a.qualifiers) END AS own_goal
FROM core.match_actions a
LEFT JOIN core.players p ON p.id = a.player_id;
