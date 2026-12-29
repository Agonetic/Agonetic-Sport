-- vega:online
-- Where each pass of a player's season started and ended (GET /api/players/{id}/passes, Pro), and who did each action of a match
-- (GET /api/matches/{id}/advanced/actions, Plus). Two views over core.match_actions, no table: a player's season is read by
-- match_actions_player_season (188). The source's marks (`flags`) go to the API, which publishes what they say and never them.
SET LOCAL lock_timeout = '3s';

CREATE VIEW api.player_passes AS
SELECT a.season_id, a.player_id AS player_key, a.match_id AS match_key, m.match_date AS day, a.ordinal,
       a.period_code, a.minute, a.x, a.y, a.end_x, a.end_y, a.outcome_code, a.qualifiers AS flags
FROM core.match_actions a
JOIN core.matches m ON m.id = a.match_id AND m.season_id = a.season_id
WHERE a.type_code = 1 AND m.status = 'finished' AND m.archive_key IS NULL;

-- 244's view with one column more, last: the read API in service keeps reading it.
CREATE OR REPLACE VIEW api.match_analysis_actions AS
SELECT a.season_id, a.match_id, a.ordinal, a.team_id, a.type_code, a.period_code,
       a.minute, a.second, a.x, a.y, a.end_x, a.end_y, a.outcome_code,
       CASE WHEN a.type_code BETWEEN 13 AND 16 THEN a.event_id::text END AS shot_id,
       coalesce(p.short_name, p.name, '') AS player_name,
       CASE WHEN a.type_code IN (1, 15, 17) THEN a.qualifiers END AS flags,
       a.player_id AS player_key
FROM core.match_actions a
LEFT JOIN core.players p ON p.id = a.player_id;

GRANT SELECT ON api.player_passes TO vega_read;
