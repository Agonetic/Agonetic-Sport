-- vega:online
SET LOCAL lock_timeout = '3s';

-- A reviewed domestic result is a publication in its own right. Its coverage
-- stays pending so that a later feed can still supply the missing statistics.
-- Do not infer this from a blank collection row, a public id or the date.
CREATE VIEW api.league_score_sheets AS
SELECT m.season_id, m.id AS match_id
FROM core.matches m
JOIN core.provider_ids p ON p.entity_type='match' AND p.entity_id=m.id
  AND p.provider='vega' AND p.is_current AND p.provider_key LIKE 'league-sheet:%'
WHERE m.source='vega' AND m.status='finished' AND m.match_date IS NOT NULL AND m.date_unverified IS NOT TRUE
  AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
  AND (SELECT true FROM core.match_coverage c
       WHERE c.season_id=m.season_id AND c.match_id=m.id
         AND ARRAY[c.lineups,c.player_stats,c.team_stats,c.shots,c.events,c.momentum,
                   c.player_halves,c.advanced,c.advanced_players,c.network,c.heatmaps]
             && ARRAY['error','ok']::core.coverage_status[] LIMIT 1) IS NULL
  -- A detail can arrive before the corresponding coverage flag. Probe the
  -- exact match, not its season, and stop at the first piece of evidence.
  AND (SELECT true FROM (
    SELECT 1 FROM core.match_events d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.match_actions d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.lineups d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.lineup_players d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.team_match_stats d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.player_match_stats d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.shots d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.match_momentum d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.player_match_half_stats d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.team_match_advanced d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.player_match_advanced d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.team_heatmaps d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.player_heatmaps d WHERE d.season_id=m.season_id AND d.match_id=m.id
    UNION ALL
    SELECT 1 FROM core.pass_network_edges d WHERE d.season_id=m.season_id AND d.match_id=m.id
  ) detail LIMIT 1) IS NULL;

GRANT SELECT ON api.league_score_sheets TO vega_read;
