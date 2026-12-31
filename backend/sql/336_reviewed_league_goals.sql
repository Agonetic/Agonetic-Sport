-- vega:online
SET LOCAL lock_timeout = '3s';

-- Accept free-text names only on a reviewed score sheet with its own
-- event provenance. Validate the entire scoring sequence, not one row.
CREATE FUNCTION core.reviewed_league_goals(sid smallint, mid integer) RETURNS boolean
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT EXISTS (
    SELECT 1
    FROM core.matches l
    JOIN core.match_coverage c ON c.season_id=l.season_id AND c.match_id=l.id
    WHERE l.id=mid AND l.season_id=sid AND l.status='finished' AND l.source='vega'
      AND l.archive_key IS NULL AND l.match_date IS NOT NULL AND l.date_unverified IS NOT TRUE
      AND c.events='ok'
      AND EXISTS (SELECT 1 FROM ops.family_provenance f
                  WHERE f.match_id=mid AND f.family='events' AND f.provider='vega')
      AND EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match'
                  AND p.entity_id=mid AND p.is_current AND p.provider='vega'
                  AND p.provider_key LIKE 'league-sheet:%')
      AND (SELECT count(*) > 0 AND count(*) = l.home_score + l.away_score
             AND max(home) = l.home_score AND max(away) = l.away_score
             AND (l.home_score_ht IS NULL OR l.home_score_ht=coalesce(max(home) FILTER (WHERE minute<=45),0))
             AND (l.away_score_ht IS NULL OR l.away_score_ht=coalesce(max(away) FILTER (WHERE minute<=45),0))
             AND bool_and(event_type IS NOT DISTINCT FROM 'goal'
                          AND ((minute<=45 AND period IS NOT DISTINCT FROM 'first_half')
                            OR (minute>45 AND period IS NOT DISTINCT FROM 'second_half'))
                          AND (minute IN (45,90) OR coalesce(minute_added,0)=0)
                          AND coalesce(minute_added,0) BETWEEN 0 AND 30
                          AND (prior IS NULL OR prior < 100*minute + coalesce(minute_added,0))
                          AND score_disagreement IS NOT TRUE
                          AND minute IS NOT NULL AND minute BETWEEN 1 AND 90
                          AND nullif(btrim(player_name),'') IS NOT NULL
                          AND score_home IS NOT DISTINCT FROM home
                          AND score_away IS NOT DISTINCT FROM away)
           FROM (
             SELECT e.event_type,e.period,e.score_disagreement,e.minute,e.minute_added,e.player_name,e.score_home,e.score_away,
                    lag(100*e.minute+coalesce(e.minute_added,0)) OVER (ORDER BY e.seq) AS prior,
                    count(*) FILTER (WHERE e.team_id=l.home_team_id) OVER (ORDER BY e.seq) AS home,
                    count(*) FILTER (WHERE e.team_id=l.away_team_id) OVER (ORDER BY e.seq) AS away
             FROM core.match_events e
             WHERE e.season_id=sid AND e.match_id=mid
           ) goals)
  )
$$;
REVOKE ALL ON FUNCTION core.reviewed_league_goals(smallint,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core.reviewed_league_goals(smallint,integer) TO vega_read, vega_collect, vega_calc;

CREATE OR REPLACE VIEW api.match_family_coverage AS
SELECT mc.season_id, mc.match_id, mc.lineups::text AS lineups, mc.player_stats::text AS player_stats, mc.team_stats::text AS team_stats,
  mc.shots::text AS shots, CASE WHEN mc.events='ok' AND
    (SELECT f.provider FROM ops.family_provenance f WHERE f.match_id=mc.match_id AND f.family='events')='vega'
    THEN CASE WHEN core.reviewed_league_goals(mc.season_id,mc.match_id) THEN 'ok' ELSE 'unavailable' END
    ELSE mc.events::text END AS events, mc.momentum::text AS momentum, mc.player_halves::text AS player_halves,
  mc.advanced::text AS advanced, mc.advanced_players::text AS advanced_players, mc.network::text AS network,
  mc.heatmaps::text AS heatmaps, mc.h2h::text AS h2h
FROM core.match_coverage mc
UNION ALL
SELECT l.season_id, l.match_id, 'unavailable','unavailable','unavailable',
  'unavailable','ok','unavailable','unavailable','unavailable','unavailable','unavailable','unavailable','unavailable'
FROM core.league_match_links l WHERE core.league_goal_sheet(l.season_id,l.match_id);

CREATE OR REPLACE VIEW api.match_detail_state AS
SELECT m.season_id, m.id AS match_id,
  CASE WHEN mc.match_id IS NULL AND m.archive_key IS NOT NULL THEN core.league_goal_sheet(m.season_id,m.id)
       ELSE coalesce('ok' IN (mc.player_stats::text, mc.team_stats::text, mc.events::text, mc.shots::text, mc.lineups::text), false)
  END AS detail_collected,
  coalesce(mc.shots = 'ok', false) AS shots_ok, coalesce(mc.team_stats = 'ok', false) AS team_stats_ok,
  coalesce(mc.player_stats = 'ok', false) AS player_stats_ok,
  -- The goal list is usable. It says nothing about cards or substitutions.
  CASE WHEN mc.events='ok' THEN
    (SELECT f.provider FROM ops.family_provenance f WHERE f.match_id=m.id AND f.family='events')
      IS DISTINCT FROM 'vega'
    ELSE false END AS events_ok
FROM core.matches m
LEFT JOIN core.match_coverage mc ON mc.season_id = m.season_id AND mc.match_id = m.id;

CREATE OR REPLACE VIEW api.match_event_rows AS
SELECT e.season_id, e.match_id, e.seq, e.event_type::text AS event_type, e.minute, e.minute_added, e.period::text AS period,
  -- Consumers of the club calendar do not have the archive aliases.
  -- Resolve them for credited goals at the same boundary as the calendar.
  api.public_id('team', coalesce(CASE WHEN e.event_type='goal' THEN (
    SELECT CASE e.team_id WHEN l.source_home THEN l.home_team_id WHEN l.source_away THEN l.away_team_id END
    FROM core.league_match_links l WHERE l.match_id=e.match_id AND l.season_id=e.season_id
      AND (l.source_home<>l.home_team_id OR l.source_away<>l.away_team_id)
      AND core.league_link_visible(l.match_id)
  ) END,e.team_id)) AS team_id,
  api.public_id('player', e.player_id) AS player_id,
  CASE WHEN e.player_id IS NULL AND e.player_name IS NOT NULL THEN
    CASE WHEN core.league_goal_sheet(e.season_id,e.match_id)
           OR core.reviewed_league_goals(e.season_id,e.match_id) THEN e.player_name END
    ELSE p.name END AS player_name, pa.source_url AS player_image_url,
  api.public_id('player', e.related_player_id) AS related_id, r.name AS related_name, ra.source_url AS related_image_url,
  e.score_home, e.score_away, e.is_own_goal, e.is_penalty
FROM core.match_events e
LEFT JOIN core.players p ON p.id = e.player_id LEFT JOIN core.assets pa ON pa.id = p.photo_asset_id
LEFT JOIN core.players r ON r.id = e.related_player_id LEFT JOIN core.assets ra ON ra.id = r.photo_asset_id
WHERE e.player_name IS NULL OR e.player_id IS NOT NULL OR
      (SELECT f.provider FROM ops.family_provenance f WHERE f.match_id=e.match_id AND f.family='events')
      IS DISTINCT FROM 'vega' OR core.reviewed_league_goals(e.season_id,e.match_id);
