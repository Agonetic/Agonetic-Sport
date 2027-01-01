-- vega:online
-- All twelve families contribute to the backlog, including momentum and h2h.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW ops.v_coverage_gaps AS
SELECT m.id AS match_id, m.season_id, m.kickoff_at, m.first_finished_at, c.shots, c.events, c.lineups,
  c.momentum, c.team_stats, c.player_stats, c.player_halves, c.advanced, c.advanced_players, c.network, c.heatmaps, c.h2h
FROM core.matches m
JOIN core.match_coverage c ON c.season_id = m.season_id AND c.match_id = m.id
WHERE m.status = 'finished' AND m.first_finished_at < now() - interval '24 hours'
  AND ARRAY[c.shots, c.events, c.lineups, c.momentum, c.team_stats, c.player_stats, c.player_halves,
            c.advanced, c.advanced_players, c.network, c.heatmaps, c.h2h]
      && ARRAY['pending', 'error']::core.coverage_status[];
