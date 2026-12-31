-- vega:online
SET LOCAL lock_timeout = '3s';

-- The match remains Open Matchday's. Its original key, edition, day, sides
-- and all the published goals must still describe the reviewed observation.
-- Neither a free-text event nor a key alone proves a league report.
CREATE FUNCTION core.matchday_report_fingerprint(sid smallint, mid integer, report text) RETURNS bytea
LANGUAGE sql STABLE STRICT SET search_path = pg_catalog AS $$
  SELECT sha256(convert_to(jsonb_build_array(
    report, p.provider_key, m.competition_season_id, m.season_id, m.id, to_char(m.match_date,'YYYY-MM-DD'),
    m.home_team_id, m.away_team_id, h.provider_key, a.provider_key, m.home_score, m.away_score,
    (SELECT jsonb_agg(jsonb_build_array(e.seq, e.event_type, e.team_id, e.minute, e.minute_added, e.period,
             e.score_home, e.score_away, e.player_name, e.player_id, e.related_player_id, e.is_penalty, e.is_own_goal)
             ORDER BY e.seq)
     FROM core.match_events e WHERE e.season_id=sid AND e.match_id=mid)
  )::text,'UTF8'))
  FROM core.matches m JOIN core.provider_ids p ON p.entity_type='match' AND p.entity_id=m.id
    AND p.provider='open_matchday' AND p.is_current
  JOIN core.teams ht ON ht.id=m.home_team_id AND ht.merged_into IS NULL
  JOIN core.teams atc ON atc.id=m.away_team_id AND atc.merged_into IS NULL
  JOIN core.provider_ids h ON h.entity_type='team' AND h.entity_id=ht.id AND h.provider='opta' AND h.is_current
  JOIN core.provider_ids a ON a.entity_type='team' AND a.entity_id=atc.id AND a.provider='opta' AND a.is_current
  JOIN core.team_seasons th ON th.team_id=ht.id AND th.competition_season_id=m.competition_season_id
  JOIN core.team_seasons ta ON ta.team_id=atc.id AND ta.competition_season_id=m.competition_season_id
  WHERE m.id=mid AND m.season_id=sid AND m.source='open_matchday' AND m.has_playoff IS NOT TRUE
    AND m.home_score_et IS NULL AND m.away_score_et IS NULL
    AND m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL
    AND (m.home_score_90 IS NULL AND m.away_score_90 IS NULL OR
         m.home_score_90=m.home_score AND m.away_score_90=m.away_score)
$$;
REVOKE ALL ON FUNCTION core.matchday_report_fingerprint(smallint,integer,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core.matchday_report_fingerprint(smallint,integer,text) TO vega_collect;

-- Keep the sequence and coverage checks of 336 for both sorts of report.
CREATE OR REPLACE FUNCTION core.reviewed_league_goals(sid smallint, mid integer) RETURNS boolean
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT EXISTS (
    SELECT 1
    FROM core.matches l
    JOIN core.match_coverage c ON c.season_id=l.season_id AND c.match_id=l.id
    WHERE l.id=mid AND l.season_id=sid AND l.status='finished'
      AND l.archive_key IS NULL AND l.match_date IS NOT NULL AND l.date_unverified IS NOT TRUE
      AND c.events='ok'
      AND EXISTS (SELECT 1 FROM ops.family_provenance f
                  WHERE f.match_id=mid AND f.family='events' AND f.provider='vega')
      AND CASE l.source
            WHEN 'vega' THEN EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match'
                    AND p.entity_id=mid AND p.is_current AND p.provider='vega'
                    AND p.provider_key LIKE 'league-sheet:%')
            WHEN 'open_matchday' THEN EXISTS (
                SELECT 1 FROM ops.match_observations o
                WHERE o.match_id=mid AND o.provider='vega' AND o.family='events'
                  AND o.outcome='ok' AND o.good_at IS NOT NULL AND o.provider_key LIKE 'matchday-sheet:https://%'
                  AND o.fingerprint=core.matchday_report_fingerprint(sid,mid,o.provider_key))
            ELSE false
          END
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

-- Validate the whole report even if a later change cleared a name or
-- added an unreviewed player link to just one event.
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
LEFT JOIN ops.family_provenance f ON f.match_id=e.match_id AND f.family='events' AND f.provider='vega'
WHERE f.match_id IS NULL OR core.reviewed_league_goals(e.season_id,e.match_id);
