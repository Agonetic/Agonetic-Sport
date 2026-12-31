-- vega:online
SET LOCAL lock_timeout = '3s';

-- Goal-only sheets have no collection record. Accept them only while the link
-- still holds and every running score, side and name agrees with the result.
-- An explicit collection state always wins, including errors and pending data.
CREATE FUNCTION core.league_goal_sheet(sid smallint, mid integer) RETURNS boolean
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT EXISTS (
    SELECT 1
    FROM core.league_match_links l
    WHERE l.match_id=mid AND l.season_id=sid AND l.status='finished'
      AND NOT EXISTS (SELECT 1 FROM core.match_coverage c WHERE c.season_id=sid AND c.match_id=mid)
      AND core.league_link_visible(mid)
      AND (SELECT count(*) > 0 AND count(*) = l.home_score + l.away_score
             AND max(home) = l.home_score AND max(away) = l.away_score
             AND bool_and(event_type IS NOT DISTINCT FROM 'goal'
                          AND period IS DISTINCT FROM 'penalties'
                          AND score_disagreement IS NOT TRUE
                          AND minute IS NOT NULL AND minute >= 0
                          AND nullif(btrim(player_name),'') IS NOT NULL
                          AND score_home IS NOT DISTINCT FROM home
                          AND score_away IS NOT DISTINCT FROM away)
           FROM (
             SELECT e.event_type,e.period,e.score_disagreement,e.minute,e.player_name,e.score_home,e.score_away,
                    count(*) FILTER (WHERE e.team_id=l.source_home) OVER (ORDER BY e.seq) AS home,
                    count(*) FILTER (WHERE e.team_id=l.source_away) OVER (ORDER BY e.seq) AS away
             FROM core.match_events e
             WHERE e.season_id=sid AND e.match_id=mid
           ) goals)
  )
$$;
REVOKE ALL ON FUNCTION core.league_goal_sheet(smallint,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core.league_goal_sheet(smallint,integer) TO vega_read, vega_collect, vega_calc;

CREATE OR REPLACE VIEW api.match_family_coverage AS
SELECT mc.season_id, mc.match_id, mc.lineups::text AS lineups, mc.player_stats::text AS player_stats, mc.team_stats::text AS team_stats,
  mc.shots::text AS shots, mc.events::text AS events, mc.momentum::text AS momentum, mc.player_halves::text AS player_halves,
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
  coalesce(mc.events = 'ok', false) AS events_ok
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
    CASE WHEN core.league_goal_sheet(e.season_id,e.match_id) THEN e.player_name END
    ELSE p.name END AS player_name, pa.source_url AS player_image_url,
  api.public_id('player', e.related_player_id) AS related_id, r.name AS related_name, ra.source_url AS related_image_url,
  e.score_home, e.score_away, e.is_own_goal, e.is_penalty
FROM core.match_events e
LEFT JOIN core.players p ON p.id = e.player_id LEFT JOIN core.assets pa ON pa.id = p.photo_asset_id
LEFT JOIN core.players r ON r.id = e.related_player_id LEFT JOIN core.assets ra ON ra.id = r.photo_asset_id;
