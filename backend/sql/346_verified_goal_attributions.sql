-- vega:online
SET LOCAL lock_timeout = '3s';

-- A newspaper or league report is evidence for a goal, never a new identity.
-- Preserve the whole provider sheet. Only a reviewed observation can change
-- the presentation. A new fixture, different scoring line or new player on
-- any goal withdraws the whole annotation, without blocking the next import.
CREATE TABLE core.match_goal_reports (
  season_id smallint NOT NULL,
  match_id integer NOT NULL,
  source_url text NOT NULL CHECK (source_url LIKE 'https://%'),
  adjustments jsonb NOT NULL CHECK (jsonb_typeof(adjustments)='object' AND adjustments <> '{}'::jsonb),
  proof bytea NOT NULL CHECK (octet_length(proof)=32),
  PRIMARY KEY (season_id, match_id)
);
REVOKE ALL ON core.match_goal_reports FROM vega_collect;
GRANT SELECT, INSERT ON core.match_goal_reports TO vega_collect;
CREATE TRIGGER archive_removed_match_id BEFORE INSERT OR UPDATE OF match_id ON core.match_goal_reports
FOR EACH ROW EXECUTE FUNCTION ops.reject_removed_archive_reference('match', 'match_id');

CREATE FUNCTION core.goal_report_proof(sid smallint, mid integer, source_url text, adjustments jsonb)
RETURNS bytea LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
  SELECT sha256(convert_to(jsonb_build_array(
    source_url, adjustments, m.id, m.season_id, m.competition_season_id, p.provider_key,
    league.id, league.kind, competition.provider_key,
    to_char(m.match_date,'YYYY-MM-DD'), m.home_team_id, m.away_team_id, h.provider_key, a.provider_key,
    m.home_score, m.away_score, m.home_score_ht, m.away_score_ht,
    (SELECT jsonb_agg(jsonb_build_array(e.seq, e.team_id, e.minute, e.minute_added, e.period,
             e.player_id, scorer.provider_key, player.merged_into,
             e.player_name, e.related_player_id, e.score_home, e.score_away,
             e.is_own_goal, e.is_penalty, e.score_disagreement) ORDER BY e.seq)
     FROM core.match_events e
     LEFT JOIN core.players player ON player.id=e.player_id
     LEFT JOIN core.provider_ids scorer ON scorer.entity_type='player' AND scorer.provider='opta'
       AND scorer.is_current AND scorer.entity_id=e.player_id
     WHERE e.season_id=sid AND e.match_id=mid AND e.event_type='goal')
  )::text,'UTF8'))
  FROM core.matches m
  JOIN core.competition_seasons s ON s.id=m.competition_season_id AND s.season_id=sid
  JOIN core.competitions league ON league.id=s.competition_id AND league.kind='league'
  JOIN core.provider_ids competition ON competition.entity_type='competition' AND competition.provider='opta'
    AND competition.entity_id=league.id AND competition.is_current
  JOIN core.match_coverage c ON c.season_id=sid AND c.match_id=mid AND c.events='ok'
  JOIN ops.family_provenance f ON f.match_id=mid AND f.family='events' AND f.provider='opta'
  JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='opta' AND p.is_current AND p.entity_id=mid
  JOIN core.provider_ids h ON h.entity_type='team' AND h.provider='opta' AND h.is_current AND h.entity_id=m.home_team_id
  JOIN core.provider_ids a ON a.entity_type='team' AND a.provider='opta' AND a.is_current AND a.entity_id=m.away_team_id
  JOIN core.teams ht ON ht.id=m.home_team_id AND ht.merged_into IS NULL
  JOIN core.teams atc ON atc.id=m.away_team_id AND atc.merged_into IS NULL
  WHERE m.id=mid AND m.season_id=sid AND m.status='finished' AND m.source='opta'
    AND m.archive_key IS NULL AND m.has_playoff IS NOT TRUE AND m.date_unverified IS NOT TRUE
    AND m.home_score_et IS NULL AND m.away_score_et IS NULL
    AND m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL
    AND (m.home_score_90 IS NULL AND m.away_score_90 IS NULL OR
         m.home_score_90=m.home_score AND m.away_score_90=m.away_score)
    AND NOT EXISTS (SELECT 1 FROM core.match_score_selections z WHERE z.match_id=mid)
    AND NOT EXISTS (SELECT 1 FROM core.league_match_links z WHERE z.match_id=mid)
    AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=mid OR r.match_id=mid)
    AND NOT EXISTS (SELECT 1 FROM core.shots r WHERE r.season_id=sid AND r.match_id=mid
                    AND (r.is_own_goal OR r.outcome='goal'))
$$;
REVOKE ALL ON FUNCTION core.goal_report_proof(smallint,integer,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION core.goal_report_proof(smallint,integer,text,jsonb) TO vega_collect, vega_read;

-- Check the signature only where the season, match and a specific scoring
-- entry already match. Keep the keys of the partitioned source exposed.
CREATE VIEW core.published_match_events AS
SELECT season_id, match_id, seq, event_type, minute, minute_added, period,
       coalesce((note->>'team')::integer,team_id) AS team_id,
       CASE WHEN note ? 'name' THEN NULL ELSE player_id END AS player_id,
       coalesce(note->>'name',player_name) AS player_name, related_player_id,
       score_home, score_away, coalesce((note->>'own')::boolean,is_own_goal) AS is_own_goal,
       coalesce((note->>'penalty')::boolean,is_penalty) AS is_penalty, note ? 'name' AS reported_name
FROM (
  SELECT e.*, r.adjustments->e.seq::text AS note
  FROM core.match_events e
  LEFT JOIN core.match_goal_reports r ON e.season_id=r.season_id AND e.match_id=r.match_id
    AND e.event_type='goal' AND r.adjustments ? e.seq::text
    AND r.proof=core.goal_report_proof(e.season_id,e.match_id,r.source_url,r.adjustments)
) annotated
WHERE (note ? 'omit') IS NOT TRUE;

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
    CASE WHEN e.reported_name OR core.league_goal_sheet(e.season_id,e.match_id)
           OR core.reviewed_league_goals(e.season_id,e.match_id) THEN e.player_name END
    ELSE p.name END AS player_name, pa.source_url AS player_image_url,
  api.public_id('player', e.related_player_id) AS related_id, r.name AS related_name, ra.source_url AS related_image_url,
  e.score_home, e.score_away, e.is_own_goal, e.is_penalty
FROM core.published_match_events e
LEFT JOIN core.players p ON p.id = e.player_id LEFT JOIN core.assets pa ON pa.id = p.photo_asset_id
LEFT JOIN core.players r ON r.id = e.related_player_id LEFT JOIN core.assets ra ON ra.id = r.photo_asset_id
LEFT JOIN ops.family_provenance f ON f.match_id=e.match_id AND f.family='events' AND f.provider='vega'
WHERE f.match_id IS NULL OR core.reviewed_league_goals(e.season_id,e.match_id);

CREATE OR REPLACE VIEW api.match_goals AS
SELECT e.season_id, e.match_id, e.seq, e.minute, e.minute_added, e.period::text AS period, e.team_id,
  e.player_id, api.public_id('player', e.player_id) AS player_public_id, coalesce(p.name, e.player_name) AS scorer,
  e.is_own_goal, e.is_penalty, e.score_home, e.score_away
FROM core.published_match_events e
LEFT JOIN core.players p ON p.id = e.player_id
WHERE e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties';

CREATE OR REPLACE VIEW api.match_inplay_events AS
WITH raw AS (
  SELECT e.season_id, e.match_id AS match_key, e.seq,
    CASE e.event_type WHEN 'goal' THEN 'goal' ELSE 'red' END AS kind,
    e.minute, coalesce(e.minute_added, 0) AS minute_added,
    CASE WHEN e.team_id=m.home_team_id THEN 'home' WHEN e.team_id=m.away_team_id THEN 'away' END AS side,
    e.period::text AS period, e.team_id, e.player_id, e.event_type::text AS card,
    CASE WHEN e.period='first_half' AND e.minute>45 THEN 45
         WHEN e.period='second_half' AND e.minute>90 THEN 90
         WHEN e.period='second_half' AND e.minute=45 THEN 46
         WHEN e.period='extra_time' AND e.minute=90 THEN 91 ELSE e.minute END AS clock_minute,
    coalesce(e.minute_added,0) + CASE WHEN e.period='first_half' THEN greatest(e.minute-45,0)
                                    WHEN e.period='second_half' THEN greatest(e.minute-90,0) ELSE 0 END AS clock_added
  FROM core.published_match_events e
  JOIN core.matches m ON m.id=e.match_id AND m.season_id=e.season_id
  WHERE e.event_type IN ('goal','red_card','second_yellow') AND e.minute IS NOT NULL
    AND e.period IS DISTINCT FROM 'penalties'
), players AS (
  SELECT raw.*,
         row_number() OVER (player ORDER BY seq) AS player_event,
         min(card) OVER player = max(card) OVER player AS unpaired
  FROM raw
  WINDOW player AS (PARTITION BY season_id, match_key, kind, team_id, player_id)
), cards AS (
  SELECT players.*,
    count(*) FILTER (WHERE player_id IS NULL) OVER (slot ORDER BY seq) AS anonymous_event,
    count(*) FILTER (WHERE player_id IS NULL AND card='red_card') OVER slot
      - count(*) FILTER (WHERE player_id IS NOT NULL AND unpaired AND card='second_yellow') OVER slot AS reds,
    count(*) FILTER (WHERE player_id IS NULL AND card='second_yellow') OVER slot
      - count(*) FILTER (WHERE player_id IS NOT NULL AND unpaired AND card='red_card') OVER slot AS yellows
  FROM players
  WHERE kind='goal' OR player_id IS NULL OR player_event=1
  WINDOW slot AS (PARTITION BY season_id, match_key, kind, team_id, clock_minute, clock_added)
)
SELECT season_id, match_key, seq, kind, minute, minute_added, side, period
FROM cards
WHERE kind='goal' OR player_id IS NOT NULL OR anonymous_event <= greatest(reds,yellows);
