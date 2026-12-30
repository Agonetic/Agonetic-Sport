-- vega:online
SET LOCAL lock_timeout = '3s';

-- Do not keep showing a link after a result, a side or an edition changes.
-- A newly collected game on that date also wins, even with reversed sides.
CREATE VIEW core.current_league_links AS
SELECT l.*
FROM core.league_match_links l
JOIN core.matches m ON m.id=l.match_id AND m.season_id=l.season_id
JOIN core.competition_seasons a ON a.id=l.archive_season_id AND a.archive_key IS NOT NULL
JOIN core.competition_seasons e ON e.id=l.competition_season_id
WHERE e.archive_key IS NULL AND e.cup_key IS NULL AND e.is_current IS NOT TRUE
  AND m.archive_key IS NOT NULL AND m.competition_season_id=l.archive_season_id
  AND m.date_unverified IS NOT TRUE AND m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL
  AND (m.home_team_id,m.away_team_id,m.match_date,m.home_score,m.away_score,m.status)
    = (l.source_home,l.source_away,l.match_date,l.home_score,l.away_score,l.status)
  AND NOT EXISTS (
    SELECT 1 FROM core.matches other
    WHERE other.competition_season_id=l.competition_season_id AND other.season_id=l.season_id
      AND other.match_date=l.match_date AND other.status IS DISTINCT FROM 'canceled'
      AND (other.home_team_id IN (l.home_team_id,l.away_team_id)
        OR other.away_team_id IN (l.home_team_id,l.away_team_id))
  );

-- Publish the league title and canonical clubs with the original match id,
-- coverage and score. Neither the archive reader nor the match facts change.

CREATE OR REPLACE VIEW api.league_archive_fixtures AS
SELECT m.id AS match_id, m.season_id, l.competition_season_id, m.revision,
  coalesce(mk.provider_key, 'm_v' || lpad(m.id::text, 7, '0')) AS id,
  se.label AS season, cs.native_label AS native_season, m.match_date AS day, m.kickoff_at,
  to_char(m.kickoff_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS time_utc,
  m.status::text AS status, NULL::text AS round_name, false AS has_playoff,
  l.home_team_id AS home_internal_id,
  coalesce(hk.provider_key, 't_v' || lpad(l.home_team_id::text, 7, '0')) AS home_team_id,
  ht.name AS home_name, hc.source_url AS home_image_url,
  l.away_team_id AS away_internal_id,
  coalesce(ak.provider_key, 't_v' || lpad(l.away_team_id::text, 7, '0')) AS away_team_id,
  awt.name AS away_name, ac.source_url AS away_image_url,
  coalesce(ck.provider_key, 'l_v' || lpad(cs.competition_id::text, 7, '0')) AS league_id,
  c.name AS league_name, lg.source_url AS league_image_url, c.country_code AS country,
  m.home_score::float8 AS score_home, m.away_score::float8 AS score_away,
  m.home_penalty_score::float8 AS score_penalty_home, m.away_penalty_score::float8 AS score_penalty_away,
  ref.id AS referee_internal_id, ref.name AS referee, v.id AS venue_internal_id, v.name AS stadium,
  emblem.source_url AS edition_emblem_url
FROM core.current_league_links l
JOIN core.matches m ON m.id=l.match_id AND m.season_id=l.season_id
JOIN core.seasons se ON se.id = m.season_id
JOIN core.competition_seasons cs ON cs.id = l.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
JOIN core.competitions c ON c.id = cs.competition_id
LEFT JOIN core.teams ht ON ht.id = l.home_team_id
LEFT JOIN core.teams awt ON awt.id = l.away_team_id
LEFT JOIN core.assets hc ON hc.id = ht.crest_asset_id
LEFT JOIN core.assets ac ON ac.id = awt.crest_asset_id
LEFT JOIN core.assets lg ON lg.id = c.logo_asset_id
LEFT JOIN core.assets emblem ON emblem.id = cs.emblem_asset_id
LEFT JOIN core.referees ref ON ref.id = m.referee_id
LEFT JOIN core.venues v ON v.id = m.venue_id
LEFT JOIN core.provider_ids mk ON mk.entity_type = 'match' AND mk.entity_id = m.id AND mk.provider = 'pitchapi' AND mk.is_current
LEFT JOIN core.provider_ids hk ON hk.entity_type = 'team' AND hk.entity_id = l.home_team_id AND hk.provider = 'pitchapi' AND hk.is_current
LEFT JOIN core.provider_ids ak ON ak.entity_type = 'team' AND ak.entity_id = l.away_team_id AND ak.provider = 'pitchapi' AND ak.is_current
LEFT JOIN core.provider_ids ck ON ck.entity_type = 'competition' AND ck.entity_id = cs.competition_id AND ck.provider = 'pitchapi' AND ck.is_current;
GRANT SELECT ON api.league_archive_fixtures TO vega_read;

-- Keep the native and cup reads of 144 and 200 unchanged.
CREATE OR REPLACE VIEW api.fixtures AS
SELECT m.id AS match_id, m.season_id, m.competition_season_id, m.revision,
  coalesce(mk.provider_key, 'm_v' || lpad(m.id::text, 7, '0')) AS id,
  se.label AS season, cs.native_label AS native_season, m.match_date AS day, m.kickoff_at,
  to_char(m.kickoff_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS time_utc,
  m.status::text AS status, r.name AS round_name, m.has_playoff,
  m.home_team_id AS home_internal_id,
  coalesce(hk.provider_key, 't_v' || lpad(m.home_team_id::text, 7, '0')) AS home_team_id,
  ht.name AS home_name, hc.source_url AS home_image_url,
  m.away_team_id AS away_internal_id,
  coalesce(ak.provider_key, 't_v' || lpad(m.away_team_id::text, 7, '0')) AS away_team_id,
  awt.name AS away_name, ac.source_url AS away_image_url,
  coalesce(ck.provider_key, 'l_v' || lpad(cs.competition_id::text, 7, '0')) AS league_id,
  c.name AS league_name, lg.source_url AS league_image_url, c.country_code AS country,
  m.home_score::float8 AS score_home, m.away_score::float8 AS score_away,
  m.home_penalty_score::float8 AS score_penalty_home, m.away_penalty_score::float8 AS score_penalty_away,
  ref.id AS referee_internal_id, ref.name AS referee, v.id AS venue_internal_id, v.name AS stadium,
  emblem.source_url AS edition_emblem_url
FROM core.matches m
JOIN core.seasons se ON se.id = m.season_id
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
JOIN core.competitions c ON c.id = cs.competition_id
LEFT JOIN core.rounds r ON r.id = m.round_id
LEFT JOIN core.teams ht ON ht.id = m.home_team_id
LEFT JOIN core.teams awt ON awt.id = m.away_team_id
LEFT JOIN core.assets hc ON hc.id = ht.crest_asset_id
LEFT JOIN core.assets ac ON ac.id = awt.crest_asset_id
LEFT JOIN core.assets lg ON lg.id = c.logo_asset_id
LEFT JOIN core.assets emblem ON emblem.id = cs.emblem_asset_id
LEFT JOIN core.referees ref ON ref.id = m.referee_id
LEFT JOIN core.venues v ON v.id = m.venue_id
LEFT JOIN core.provider_ids mk ON mk.entity_type = 'match' AND mk.entity_id = m.id AND mk.provider = 'pitchapi' AND mk.is_current
LEFT JOIN core.provider_ids hk ON hk.entity_type = 'team' AND hk.entity_id = m.home_team_id AND hk.provider = 'pitchapi' AND hk.is_current
LEFT JOIN core.provider_ids ak ON ak.entity_type = 'team' AND ak.entity_id = m.away_team_id AND ak.provider = 'pitchapi' AND ak.is_current
LEFT JOIN core.provider_ids ck ON ck.entity_type = 'competition' AND ck.entity_id = cs.competition_id AND ck.provider = 'pitchapi' AND ck.is_current
UNION ALL
SELECT * FROM api.league_archive_fixtures;

CREATE OR REPLACE VIEW api.match_detail_fixtures AS
SELECT m.id AS match_id, m.season_id, m.competition_season_id, m.revision,
  coalesce(mk.provider_key, 'm_v' || lpad(m.id::text, 7, '0')) AS id,
  se.label AS season, cs.native_label AS native_season, m.match_date AS day, m.kickoff_at,
  to_char(m.kickoff_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"') AS time_utc,
  m.status::text AS status, r.name AS round_name, m.has_playoff,
  m.home_team_id AS home_internal_id,
  coalesce(hk.provider_key, 't_v' || lpad(home_kept.id::text, 7, '0')) AS home_team_id,
  coalesce(home_kept.name, m.home_team_name) AS home_name, hc.source_url AS home_image_url,
  m.away_team_id AS away_internal_id,
  coalesce(ak.provider_key, 't_v' || lpad(away_kept.id::text, 7, '0')) AS away_team_id,
  coalesce(away_kept.name, m.away_team_name) AS away_name, ac.source_url AS away_image_url,
  coalesce(ck.provider_key, 'l_v' || lpad(cs.competition_id::text, 7, '0')) AS league_id,
  coalesce(
    CASE WHEN cs.cup_key IS NOT NULL AND cs.cup_name IS NOT NULL AND btrim(cs.cup_name) <> '' AND cs.cup_name <> split_part(cs.cup_key, ':', 2)
         THEN cs.cup_name END,
    c.name
  ) AS league_name,
  lg.source_url AS league_image_url, c.country_code AS country,
  m.home_score::float8 AS score_home, m.away_score::float8 AS score_away,
  m.home_penalty_score::float8 AS score_penalty_home, m.away_penalty_score::float8 AS score_penalty_away,
  ref.id AS referee_internal_id, ref.name AS referee, v.id AS venue_internal_id, v.name AS stadium,
  emblem.source_url AS edition_emblem_url,
  CASE WHEN ht.merged_into IS NULL
       THEN coalesce(hk.provider_key, 't_v' || lpad(home_kept.id::text, 7, '0'))
       ELSE api.public_id('team', m.home_team_id) END AS home_raw_team_id,
  CASE WHEN awt.merged_into IS NULL
       THEN coalesce(ak.provider_key, 't_v' || lpad(away_kept.id::text, 7, '0'))
       ELSE api.public_id('team', m.away_team_id) END AS away_raw_team_id
FROM core.matches m
JOIN core.seasons se ON se.id = m.season_id
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
  AND cs.archive_key IS NULL
  AND (
    cs.cup_key IS NULL
    OR EXISTS (
      SELECT 1 FROM core.match_coverage mc
      WHERE mc.season_id = m.season_id AND mc.match_id = m.id
        AND 'ok' IN (mc.player_stats::text, mc.team_stats::text, mc.events::text, mc.shots::text, mc.lineups::text)
    )
  )
JOIN core.competitions c ON c.id = cs.competition_id
LEFT JOIN core.rounds r ON r.id = m.round_id
LEFT JOIN core.teams ht ON ht.id = m.home_team_id
LEFT JOIN core.teams home_kept ON home_kept.id = coalesce(ht.merged_into, ht.id)
LEFT JOIN core.teams awt ON awt.id = m.away_team_id
LEFT JOIN core.teams away_kept ON away_kept.id = coalesce(awt.merged_into, awt.id)
LEFT JOIN core.assets hc ON hc.id = home_kept.crest_asset_id
LEFT JOIN core.assets ac ON ac.id = away_kept.crest_asset_id
LEFT JOIN core.assets lg ON lg.id = c.logo_asset_id
LEFT JOIN core.assets emblem ON emblem.id = cs.emblem_asset_id
LEFT JOIN core.referees ref ON ref.id = m.referee_id
LEFT JOIN core.venues v ON v.id = m.venue_id
LEFT JOIN core.provider_ids mk ON mk.entity_type = 'match' AND mk.entity_id = m.id AND mk.provider = 'pitchapi' AND mk.is_current
LEFT JOIN core.provider_ids hk ON hk.entity_type = 'team' AND hk.entity_id = home_kept.id AND hk.provider = 'pitchapi' AND hk.is_current
LEFT JOIN core.provider_ids ak ON ak.entity_type = 'team' AND ak.entity_id = away_kept.id AND ak.provider = 'pitchapi' AND ak.is_current
LEFT JOIN core.provider_ids ck ON ck.entity_type = 'competition' AND ck.entity_id = cs.competition_id AND ck.provider = 'pitchapi' AND ck.is_current
UNION ALL
-- The presentation uses the reviewed clubs, but the lineups and events
-- still belong to the original sides (including a historical spelling).
SELECT f.match_id, f.season_id, f.competition_season_id, f.revision, f.id, f.season, f.native_season,
  f.day, f.kickoff_at, f.time_utc, f.status, f.round_name, f.has_playoff,
  l.source_home, f.home_team_id, f.home_name, f.home_image_url,
  l.source_away, f.away_team_id, f.away_name, f.away_image_url,
  f.league_id, f.league_name, f.league_image_url, f.country,
  f.score_home, f.score_away, f.score_penalty_home, f.score_penalty_away,
  f.referee_internal_id, f.referee, f.venue_internal_id, f.stadium, f.edition_emblem_url,
  CASE WHEN l.source_home = l.home_team_id THEN f.home_team_id ELSE api.public_id('team', l.source_home) END,
  CASE WHEN l.source_away = l.away_team_id THEN f.away_team_id ELSE api.public_id('team', l.source_away) END
FROM api.league_archive_fixtures f
JOIN core.league_match_links l ON l.match_id = f.match_id;

CREATE OR REPLACE VIEW api.editions AS
SELECT cs.id AS competition_season_id, s.label AS season, cs.native_label, cs.is_current,
  coalesce(cp.provider_key, 'l_v' || lpad(c.id::text, 7, '0')) AS league_id,
  c.name AS league_name, c.country_code AS country,
  c.kind::text AS kind, lg.source_url AS league_image_url,
  x.start_date, x.end_date, x.match_count, x.finished_count, x.collected_count, x.team_count, x.retrieved_at,
  EXISTS (SELECT 1 FROM core.league_match_links l WHERE l.competition_season_id=cs.id) AS has_archive_matches
FROM core.competition_seasons cs
JOIN core.seasons s ON s.id = cs.season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
JOIN core.competitions c ON c.id = cs.competition_id
LEFT JOIN core.provider_ids cp
  ON cp.entity_type = 'competition' AND cp.provider = 'pitchapi' AND cp.entity_id = c.id AND cp.is_current
LEFT JOIN core.assets lg ON lg.id = c.logo_asset_id
JOIN agg.editions x ON x.competition_season_id = cs.id AND x.match_count > 0;

CREATE OR REPLACE VIEW api.home_window_matches AS
SELECT m.id AS match_id,
  m.season_id,
  m.competition_season_id,
  coalesce(ck.provider_key, 'l_v' || lpad(cs.competition_id::text, 7, '0')) AS league_id,
  m.match_date AS day,
  m.kickoff_at,
  m.status::text AS status,
  m.has_playoff,
  r.name AS round_name,
  m.home_team_id AS home_internal_id,
  m.away_team_id AS away_internal_id,
  m.home_score::float8 AS score_home,
  m.away_score::float8 AS score_away
FROM core.matches m
JOIN core.competition_seasons cs
  ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
LEFT JOIN core.rounds r ON r.id = m.round_id
LEFT JOIN core.provider_ids ck
  ON ck.entity_type = 'competition' AND ck.provider = 'pitchapi'
 AND ck.entity_id = cs.competition_id AND ck.is_current
UNION ALL
SELECT match_id, season_id, competition_season_id, league_id, day, kickoff_at, status, has_playoff, round_name,
  home_internal_id, away_internal_id, score_home, score_away
FROM api.league_archive_fixtures;

CREATE OR REPLACE VIEW api.home_match_dates AS
SELECT m.id AS match_id,
  m.season_id,
  m.competition_season_id,
  m.match_date AS day,
  m.kickoff_at,
  m.status::text AS status,
  m.home_team_id AS home_internal_id,
  m.away_team_id AS away_internal_id,
  m.home_score::float8 AS score_home,
  m.away_score::float8 AS score_away
FROM core.matches m
JOIN core.competition_seasons cs
  ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
UNION ALL
SELECT match_id, season_id, competition_season_id, day, kickoff_at, status,
  home_internal_id, away_internal_id, score_home, score_away
FROM api.league_archive_fixtures;

-- A compact source for the three season summaries and the club calendar.
-- The caller still joins competition_seasons to exclude source-only editions.
CREATE VIEW core.league_calendar_matches AS
SELECT m.id, m.season_id, m.competition_season_id, m.match_date, m.kickoff_at,
  m.home_team_id, m.away_team_id, m.home_score, m.away_score, m.status,
  m.round_id, m.has_playoff, m.home_team_id AS source_home, m.away_team_id AS source_away
FROM core.matches m
UNION ALL
SELECT l.match_id, l.season_id, l.competition_season_id, l.match_date, m.kickoff_at,
  l.home_team_id, l.away_team_id, l.home_score, l.away_score, l.status,
  NULL, false, l.source_home, l.source_away
FROM core.current_league_links l
JOIN core.matches m ON m.id=l.match_id AND m.season_id=l.season_id;

CREATE OR REPLACE VIEW api.season_finished_matches AS
SELECT m.id AS match_id,
  m.season_id,
  m.competition_season_id,
  m.match_date AS day,
  m.kickoff_at,
  coalesce(m.kickoff_at, (m.match_date + time '12:00') AT TIME ZONE 'UTC') AS kickoff,
  coalesce((m.kickoff_at AT TIME ZONE 'Europe/Paris')::date, m.match_date) AS local_day
FROM core.league_calendar_matches m
JOIN core.competition_seasons cs
  ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
WHERE m.status = 'finished'
  AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
  AND m.home_score >= 0 AND m.away_score >= 0;

CREATE OR REPLACE VIEW api.club_match_sides AS
SELECT m.id AS match_id,
  coalesce((SELECT k.provider_key FROM core.provider_ids k WHERE k.entity_type = 'match' AND k.entity_id = m.id
    AND k.provider = 'pitchapi' AND k.is_current), 'm_v' || lpad(m.id::text, 7, '0')) AS public_id,
  se.label AS season, m.season_id, m.competition_season_id,
  coalesce(ck.provider_key, 'l_v' || lpad(cs.competition_id::text, 7, '0')) AS league_id,
  c.name AS league, c.country_code AS league_country,
  m.match_date AS date, m.kickoff_at AS time_utc, m.status::text AS status, mc.team_stats::text AS team_stats_coverage,
  x.side, x.team_id, coalesce(tk.provider_key, 't_v' || lpad(x.team_id::text, 7, '0')) AS team_public_id,
  t.name, ti.source_url AS image_url, t.country_code AS country, l.formation, x.own, x.against,
  (m.status = 'finished' AND x.own IS NOT NULL AND x.against IS NOT NULL) AS scored,
  coalesce((SELECT k.provider_key FROM core.provider_ids k WHERE k.entity_type = 'team' AND k.entity_id = m.home_team_id
    AND k.provider = 'pitchapi' AND k.is_current), 't_v' || lpad(m.home_team_id::text, 7, '0')) AS home_public_id,
  ht.name AS home_name, m.home_score, hl.formation AS home_formation,
  coalesce((SELECT k.provider_key FROM core.provider_ids k WHERE k.entity_type = 'team' AND k.entity_id = m.away_team_id
    AND k.provider = 'pitchapi' AND k.is_current), 't_v' || lpad(m.away_team_id::text, 7, '0')) AS away_public_id,
  awt.name AS away_name, m.away_score, al.formation AS away_formation,
  o.xg, o.total_shots, o.shots_on_target, o.possession_pct, o.passes, o.accurate_passes,
  o.touches_opp_box, o.corners, o.duels_won, o.aerials_won, o.tackles, o.interceptions,
  o.clearances, o.keeper_saves, p.xg AS xg_against, p.total_shots AS shots_against
FROM core.league_calendar_matches m
-- An archive or cup-source edition is not in the directory.
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
JOIN core.competitions c ON c.id = cs.competition_id
JOIN core.seasons se ON se.id = m.season_id
CROSS JOIN LATERAL (VALUES
  ('home', m.home_team_id, m.source_home, m.source_away, m.home_score, m.away_score),
  ('away', m.away_team_id, m.source_away, m.source_home, m.away_score, m.home_score)
) AS x(side, team_id, source_id, opponent_id, own, against)
LEFT JOIN core.teams t ON t.id = x.team_id
LEFT JOIN core.assets ti ON ti.id = t.crest_asset_id
LEFT JOIN core.provider_ids tk ON tk.entity_type = 'team' AND tk.entity_id = x.team_id
  AND tk.provider = 'pitchapi' AND tk.is_current
LEFT JOIN core.lineups l ON l.season_id = m.season_id AND l.match_id = m.id AND l.team_id = x.source_id
LEFT JOIN core.provider_ids ck ON ck.entity_type = 'competition' AND ck.entity_id = cs.competition_id
  AND ck.provider = 'pitchapi' AND ck.is_current
LEFT JOIN core.match_coverage mc ON mc.season_id = m.season_id AND mc.match_id = m.id
LEFT JOIN core.teams ht ON ht.id = m.home_team_id
LEFT JOIN core.teams awt ON awt.id = m.away_team_id
LEFT JOIN core.lineups hl ON hl.season_id = m.season_id AND hl.match_id = m.id AND hl.team_id = m.source_home
LEFT JOIN core.lineups al ON al.season_id = m.season_id AND al.match_id = m.id AND al.team_id = m.source_away
LEFT JOIN core.team_match_stats o ON o.season_id = m.season_id AND o.match_id = m.id AND o.team_id = x.source_id AND o.period = 'all'
LEFT JOIN core.team_match_stats p ON p.season_id = m.season_id AND p.match_id = m.id AND p.team_id = x.opponent_id AND p.period = 'all'
WHERE m.home_team_id IS NOT NULL AND m.away_team_id IS NOT NULL AND m.home_team_id <> m.away_team_id;

-- Dirty the league as well if a future correction suspends the original result.
CREATE OR REPLACE FUNCTION ops.matches_dirty_editions_upd() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
  INSERT INTO ops.dirty_editions (competition_season_id)
  SELECT DISTINCT x.competition_season_id
  FROM (
    SELECT n.competition_season_id
    FROM new_rows n
    JOIN old_rows o ON o.id = n.id
    WHERE (o.competition_season_id, o.status, o.home_team_id, o.away_team_id, o.home_score, o.away_score,
           o.match_date, o.kickoff_at, o.round_id, o.has_playoff)
      IS DISTINCT FROM
          (n.competition_season_id, n.status, n.home_team_id, n.away_team_id, n.home_score, n.away_score,
           n.match_date, n.kickoff_at, n.round_id, n.has_playoff)
    UNION
    SELECT o.competition_season_id
    FROM new_rows n
    JOIN old_rows o ON o.id = n.id
    WHERE o.competition_season_id IS DISTINCT FROM n.competition_season_id
    UNION
    SELECT l.competition_season_id
    FROM new_rows n
    JOIN core.league_match_links l ON l.match_id = n.id
    JOIN old_rows o ON o.id = n.id
    WHERE (o.competition_season_id, o.status, o.home_team_id, o.away_team_id, o.home_score, o.away_score,
           o.match_date, o.kickoff_at, o.date_unverified, o.home_penalty_score, o.away_penalty_score, o.archive_key)
      IS DISTINCT FROM
          (n.competition_season_id, n.status, n.home_team_id, n.away_team_id, n.home_score, n.away_score,
           n.match_date, n.kickoff_at, n.date_unverified, n.home_penalty_score, n.away_penalty_score, n.archive_key)
  ) x
  JOIN core.competition_seasons cs
    ON cs.id = x.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
  ON CONFLICT DO NOTHING;
  RETURN NULL;
END $$;

REVOKE ALL ON FUNCTION ops.matches_dirty_editions_upd() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.matches_dirty_editions_upd() TO vega_collect;

-- Preserve the form and directory calculations from 191 over the same calendar.
CREATE OR REPLACE FUNCTION ops.refresh_edition_table_form(only_editions integer[]) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  changed integer;
BEGIN
  IF only_editions IS NOT NULL AND cardinality(only_editions) = 0 THEN
    RETURN 0;
  END IF;
  WITH scoped_matches AS (
    SELECT m.id,
      m.season_id,
      m.competition_season_id,
      coalesce(mk.provider_key, 'm_v' || lpad(m.id::text, 7, '0')) AS match_public_id,
      coalesce(m.kickoff_at, (m.match_date + time '12:00') AT TIME ZONE 'UTC') AS kickoff,
      m.home_team_id,
      m.away_team_id,
      m.home_score,
      m.away_score,
      (m.status = 'finished' AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
        AND m.home_score >= 0 AND m.away_score >= 0) AS scored
    FROM core.league_calendar_matches m
    JOIN core.competition_seasons cs
      ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
    LEFT JOIN core.provider_ids ck
      ON ck.entity_type = 'competition' AND ck.provider = 'pitchapi' AND ck.entity_id = cs.competition_id AND ck.is_current
    LEFT JOIN core.rounds r ON r.id = m.round_id
    LEFT JOIN core.provider_ids mk
      ON mk.entity_type = 'match' AND mk.provider = 'pitchapi' AND mk.entity_id = m.id AND mk.is_current
    WHERE (only_editions IS NULL OR m.competition_season_id = ANY(only_editions))
      AND m.home_team_id IS NOT NULL AND m.away_team_id IS NOT NULL AND m.home_team_id <> m.away_team_id
      AND (
        coalesce(ck.provider_key, 'l_v' || lpad(cs.competition_id::text, 7, '0')) <> ALL(ARRAY['l_0bfbkO','l_38d9HA','l_2WZ2tt']::text[])
        OR (NOT coalesce(m.has_playoff, false) AND r.name ~* '^(league stage - round )?[0-9]+$')
      )
  ), sides AS (
    SELECT m.season_id, m.competition_season_id, m.match_public_id, m.kickoff, m.scored,
      s.team_id, s.gf, s.ga
    FROM scoped_matches m
    CROSS JOIN LATERAL (VALUES
      (m.home_team_id, m.home_score, m.away_score),
      (m.away_team_id, m.away_score, m.home_score)
    ) AS s(team_id, gf, ga)
  ), edition_teams AS (
    SELECT season_id, competition_season_id, team_id, count(*)::int AS scheduled
    FROM sides
    GROUP BY season_id, competition_season_id, team_id
  ), game_points AS (
    SELECT s.competition_season_id, s.team_id, s.gf, s.ga,
      CASE WHEN s.gf > s.ga THEN 3 WHEN s.gf = s.ga THEN 1 ELSE 0 END AS points,
      CASE WHEN s.gf > s.ga THEN 'W' WHEN s.gf = s.ga THEN 'D' ELSE 'L' END AS outcome,
      row_number() OVER (PARTITION BY s.competition_season_id, s.team_id ORDER BY s.kickoff NULLS LAST, s.match_public_id) AS game_number
    FROM sides s
    WHERE s.scored
  ), game_history AS (
    SELECT g.*,
      sum(g.points) OVER (PARTITION BY g.competition_season_id, g.team_id ORDER BY g.game_number) AS cumulative
    FROM game_points g
  ), records AS (
    SELECT competition_season_id, team_id,
      count(*)::int AS played,
      sum(points)::int AS points,
      sum(gf)::int AS goals_for,
      sum(ga)::int AS goals_against,
      count(*) FILTER (WHERE ga = 0)::int AS clean_sheets,
      array_agg(outcome ORDER BY game_number) AS results,
      array_agg(cumulative ORDER BY game_number) AS cumulative,
      (count(*) - coalesce(max(game_number) FILTER (WHERE outcome <> 'W'), 0))::int AS streak
    FROM game_history
    GROUP BY competition_season_id, team_id
  ), joined AS (
    SELECT et.season_id, et.competition_season_id, et.team_id, et.scheduled,
      coalesce(r.played, 0) AS played,
      coalesce(r.points, 0) AS points,
      coalesce(r.goals_for, 0) AS goals_for,
      coalesce(r.goals_against, 0) AS goals_against,
      coalesce(r.clean_sheets, 0) AS clean_sheets,
      coalesce(r.streak, 0) AS streak,
      coalesce(r.results, ARRAY[]::text[]) AS results,
      coalesce(r.cumulative, ARRAY[]::bigint[]) AS cumulative,
      coalesce(r.goals_for - r.goals_against, 0) AS difference,
      coalesce(r.results[greatest(1, r.played - 4):r.played], ARRAY[]::text[]) AS form,
      t.name AS team_name,
      coalesce(tk.provider_key, 't_v' || lpad(et.team_id::text, 7, '0')) AS team_public_id
    FROM edition_teams et
    LEFT JOIN records r USING (competition_season_id, team_id)
    JOIN core.teams t ON t.id = et.team_id
    LEFT JOIN core.provider_ids tk
      ON tk.entity_type = 'team' AND tk.provider = 'pitchapi' AND tk.entity_id = et.team_id AND tk.is_current
  ), fresh AS (
    SELECT season_id, competition_season_id, team_id, scheduled, played, points, goals_for, goals_against,
      clean_sheets, streak, results, cumulative, difference, form,
      row_number() OVER (
        PARTITION BY competition_season_id
        ORDER BY points DESC, difference DESC, goals_for DESC,
          regexp_replace(normalize(lower(coalesce(team_name, '')), NFD), U&'[\0300-\036F]', '', 'g'),
          team_name COLLATE "C",
          team_public_id
      )::int AS rank
    FROM joined
  ), gone AS (
    DELETE FROM agg.edition_table_form e
    WHERE (only_editions IS NULL OR e.competition_season_id = ANY(only_editions))
      AND NOT EXISTS (
        SELECT 1 FROM fresh f
        WHERE f.competition_season_id = e.competition_season_id AND f.team_id = e.team_id
      )
    RETURNING 1
  ), written AS (
    INSERT INTO agg.edition_table_form AS e (
      season_id, competition_season_id, team_id, scheduled, played, points, goals_for, goals_against,
      clean_sheets, streak, results, cumulative, difference, form, rank
    )
    SELECT season_id, competition_season_id, team_id, scheduled, played, points, goals_for, goals_against,
      clean_sheets, streak, results, cumulative, difference, form, rank
    FROM fresh
    ON CONFLICT (competition_season_id, team_id) DO UPDATE SET
      season_id = EXCLUDED.season_id,
      scheduled = EXCLUDED.scheduled,
      played = EXCLUDED.played,
      points = EXCLUDED.points,
      goals_for = EXCLUDED.goals_for,
      goals_against = EXCLUDED.goals_against,
      clean_sheets = EXCLUDED.clean_sheets,
      streak = EXCLUDED.streak,
      results = EXCLUDED.results,
      cumulative = EXCLUDED.cumulative,
      difference = EXCLUDED.difference,
      form = EXCLUDED.form,
      rank = EXCLUDED.rank,
      updated_at = now()
    WHERE (e.season_id, e.scheduled, e.played, e.points, e.goals_for, e.goals_against,
           e.clean_sheets, e.streak, e.results, e.cumulative, e.difference, e.form, e.rank)
      IS DISTINCT FROM
          (EXCLUDED.season_id, EXCLUDED.scheduled, EXCLUDED.played, EXCLUDED.points, EXCLUDED.goals_for, EXCLUDED.goals_against,
           EXCLUDED.clean_sheets, EXCLUDED.streak, EXCLUDED.results, EXCLUDED.cumulative, EXCLUDED.difference, EXCLUDED.form, EXCLUDED.rank)
    RETURNING 1
  )
  SELECT (SELECT count(*) FROM gone) + (SELECT count(*) FROM written) INTO changed;
  RETURN changed;
END
$$;

CREATE OR REPLACE FUNCTION ops.refresh_club_season_directory(only_editions integer[]) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  changed integer;
BEGIN
  IF only_editions IS NOT NULL AND cardinality(only_editions) = 0 THEN
    RETURN 0;
  END IF;
  WITH sides AS (
    SELECT m.season_id,
      m.competition_season_id,
      m.id AS order_seq,
      coalesce(m.kickoff_at, (m.match_date::timestamp AT TIME ZONE 'UTC')) AS chronology,
      x.side,
      x.team_id,
      x.own,
      x.against,
      (m.status = 'finished' AND x.own IS NOT NULL AND x.against IS NOT NULL) AS scored
    FROM core.league_calendar_matches m
    JOIN core.competition_seasons cs
      ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
    CROSS JOIN LATERAL (VALUES
      ('home', m.home_team_id, m.home_score, m.away_score),
      ('away', m.away_team_id, m.away_score, m.home_score)
    ) AS x(side, team_id, own, against)
    WHERE (only_editions IS NULL OR m.competition_season_id = ANY(only_editions))
      AND m.home_team_id IS NOT NULL AND m.away_team_id IS NOT NULL AND m.home_team_id <> m.away_team_id
  ), first_seen AS (
    SELECT DISTINCT ON (competition_season_id, team_id)
      competition_season_id, team_id, chronology AS first_chronology, order_seq AS first_order_seq
    FROM sides
    ORDER BY competition_season_id, team_id, chronology ASC NULLS LAST, order_seq ASC
  ), last_seen AS (
    SELECT DISTINCT ON (competition_season_id, team_id)
      competition_season_id, team_id, chronology AS last_chronology, order_seq AS last_order_seq
    FROM sides
    ORDER BY competition_season_id, team_id, chronology DESC NULLS LAST, order_seq ASC
  ), agg_rows AS (
    SELECT season_id, competition_season_id, team_id,
      count(*)::int AS match_count,
      max(order_seq)::int AS max_order_seq,
      count(*) FILTER (WHERE scored)::int AS rec_played,
      count(*) FILTER (WHERE scored AND own > against)::int AS rec_won,
      count(*) FILTER (WHERE scored AND own = against)::int AS rec_drawn,
      count(*) FILTER (WHERE scored AND own < against)::int AS rec_lost,
      coalesce(sum(CASE WHEN own > against THEN 3 WHEN own = against THEN 1 ELSE 0 END) FILTER (WHERE scored), 0)::int AS rec_points,
      coalesce(sum(own) FILTER (WHERE scored), 0)::int AS rec_gf,
      coalesce(sum(against) FILTER (WHERE scored), 0)::int AS rec_ga,
      count(*) FILTER (WHERE scored AND against = 0)::int AS rec_cs,
      count(*) FILTER (WHERE scored AND side = 'home')::int AS home_played,
      count(*) FILTER (WHERE scored AND side = 'home' AND own > against)::int AS home_won,
      count(*) FILTER (WHERE scored AND side = 'home' AND own = against)::int AS home_drawn,
      count(*) FILTER (WHERE scored AND side = 'home' AND own < against)::int AS home_lost,
      coalesce(sum(CASE WHEN own > against THEN 3 WHEN own = against THEN 1 ELSE 0 END) FILTER (WHERE scored AND side = 'home'), 0)::int AS home_points,
      coalesce(sum(own) FILTER (WHERE scored AND side = 'home'), 0)::int AS home_gf,
      coalesce(sum(against) FILTER (WHERE scored AND side = 'home'), 0)::int AS home_ga,
      count(*) FILTER (WHERE scored AND side = 'home' AND against = 0)::int AS home_cs,
      count(*) FILTER (WHERE scored AND side = 'away')::int AS away_played,
      count(*) FILTER (WHERE scored AND side = 'away' AND own > against)::int AS away_won,
      count(*) FILTER (WHERE scored AND side = 'away' AND own = against)::int AS away_drawn,
      count(*) FILTER (WHERE scored AND side = 'away' AND own < against)::int AS away_lost,
      coalesce(sum(CASE WHEN own > against THEN 3 WHEN own = against THEN 1 ELSE 0 END) FILTER (WHERE scored AND side = 'away'), 0)::int AS away_points,
      coalesce(sum(own) FILTER (WHERE scored AND side = 'away'), 0)::int AS away_gf,
      coalesce(sum(against) FILTER (WHERE scored AND side = 'away'), 0)::int AS away_ga,
      count(*) FILTER (WHERE scored AND side = 'away' AND against = 0)::int AS away_cs
    FROM sides
    GROUP BY season_id, competition_season_id, team_id
  ), fresh AS (
    SELECT a.*, f.first_chronology, f.first_order_seq, l.last_chronology, l.last_order_seq
    FROM agg_rows a
    JOIN first_seen f USING (competition_season_id, team_id)
    JOIN last_seen l USING (competition_season_id, team_id)
  ), gone AS (
    DELETE FROM agg.club_season_directory d
    WHERE (only_editions IS NULL OR d.competition_season_id = ANY(only_editions))
      AND NOT EXISTS (
        SELECT 1 FROM fresh f
        WHERE f.competition_season_id = d.competition_season_id AND f.team_id = d.team_id
      )
    RETURNING 1
  ), written AS (
    INSERT INTO agg.club_season_directory AS d (
      season_id, competition_season_id, team_id, match_count,
      first_chronology, first_order_seq, last_chronology, last_order_seq, max_order_seq,
      rec_played, rec_won, rec_drawn, rec_lost, rec_points, rec_gf, rec_ga, rec_cs,
      home_played, home_won, home_drawn, home_lost, home_points, home_gf, home_ga, home_cs,
      away_played, away_won, away_drawn, away_lost, away_points, away_gf, away_ga, away_cs
    )
    SELECT season_id, competition_season_id, team_id, match_count,
      first_chronology, first_order_seq, last_chronology, last_order_seq, max_order_seq,
      rec_played, rec_won, rec_drawn, rec_lost, rec_points, rec_gf, rec_ga, rec_cs,
      home_played, home_won, home_drawn, home_lost, home_points, home_gf, home_ga, home_cs,
      away_played, away_won, away_drawn, away_lost, away_points, away_gf, away_ga, away_cs
    FROM fresh
    ON CONFLICT (competition_season_id, team_id) DO UPDATE SET
      season_id = EXCLUDED.season_id,
      match_count = EXCLUDED.match_count,
      first_chronology = EXCLUDED.first_chronology,
      first_order_seq = EXCLUDED.first_order_seq,
      last_chronology = EXCLUDED.last_chronology,
      last_order_seq = EXCLUDED.last_order_seq,
      max_order_seq = EXCLUDED.max_order_seq,
      rec_played = EXCLUDED.rec_played, rec_won = EXCLUDED.rec_won, rec_drawn = EXCLUDED.rec_drawn,
      rec_lost = EXCLUDED.rec_lost, rec_points = EXCLUDED.rec_points, rec_gf = EXCLUDED.rec_gf,
      rec_ga = EXCLUDED.rec_ga, rec_cs = EXCLUDED.rec_cs,
      home_played = EXCLUDED.home_played, home_won = EXCLUDED.home_won, home_drawn = EXCLUDED.home_drawn,
      home_lost = EXCLUDED.home_lost, home_points = EXCLUDED.home_points, home_gf = EXCLUDED.home_gf,
      home_ga = EXCLUDED.home_ga, home_cs = EXCLUDED.home_cs,
      away_played = EXCLUDED.away_played, away_won = EXCLUDED.away_won, away_drawn = EXCLUDED.away_drawn,
      away_lost = EXCLUDED.away_lost, away_points = EXCLUDED.away_points, away_gf = EXCLUDED.away_gf,
      away_ga = EXCLUDED.away_ga, away_cs = EXCLUDED.away_cs,
      updated_at = now()
    WHERE (d.season_id, d.match_count, d.first_chronology, d.first_order_seq, d.last_chronology, d.last_order_seq, d.max_order_seq,
           d.rec_played, d.rec_won, d.rec_drawn, d.rec_lost, d.rec_points, d.rec_gf, d.rec_ga, d.rec_cs,
           d.home_played, d.home_won, d.home_drawn, d.home_lost, d.home_points, d.home_gf, d.home_ga, d.home_cs,
           d.away_played, d.away_won, d.away_drawn, d.away_lost, d.away_points, d.away_gf, d.away_ga, d.away_cs)
      IS DISTINCT FROM
          (EXCLUDED.season_id, EXCLUDED.match_count, EXCLUDED.first_chronology, EXCLUDED.first_order_seq, EXCLUDED.last_chronology, EXCLUDED.last_order_seq, EXCLUDED.max_order_seq,
           EXCLUDED.rec_played, EXCLUDED.rec_won, EXCLUDED.rec_drawn, EXCLUDED.rec_lost, EXCLUDED.rec_points, EXCLUDED.rec_gf, EXCLUDED.rec_ga, EXCLUDED.rec_cs,
           EXCLUDED.home_played, EXCLUDED.home_won, EXCLUDED.home_drawn, EXCLUDED.home_lost, EXCLUDED.home_points, EXCLUDED.home_gf, EXCLUDED.home_ga, EXCLUDED.home_cs,
           EXCLUDED.away_played, EXCLUDED.away_won, EXCLUDED.away_drawn, EXCLUDED.away_lost, EXCLUDED.away_points, EXCLUDED.away_gf, EXCLUDED.away_ga, EXCLUDED.away_cs)
    RETURNING 1
  )
  SELECT (SELECT count(*) FROM gone) + (SELECT count(*) FROM written) INTO changed;
  RETURN changed;
END
$$;

REVOKE ALL ON FUNCTION ops.refresh_edition_table_form(integer[]), ops.refresh_club_season_directory(integer[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.refresh_edition_table_form(integer[]), ops.refresh_club_season_directory(integer[]) TO vega_collect, vega_calc;

-- Keep the hot season summary precomputed. Only its set of matches changes (191).
CREATE OR REPLACE FUNCTION ops.refresh_editions(only_editions integer[]) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  changed integer;
BEGIN
  IF only_editions IS NOT NULL AND cardinality(only_editions) = 0 THEN
    RETURN 0;
  END IF;
  IF only_editions IS NULL THEN
    DELETE FROM ops.dirty_editions;
  ELSE
    DELETE FROM ops.dirty_editions WHERE competition_season_id = ANY(only_editions);
  END IF;
  WITH scoped_matches AS (
    SELECT m.id, m.competition_season_id, m.season_id, m.status, m.match_date
    FROM core.matches m
    JOIN core.competition_seasons cs
      ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
    WHERE only_editions IS NULL OR m.competition_season_id = ANY(only_editions)
    UNION ALL
    SELECT l.match_id, l.competition_season_id, l.season_id, l.status, l.match_date
    FROM core.current_league_links l
    WHERE only_editions IS NULL OR l.competition_season_id = ANY(only_editions)
  ), fresh AS (
    SELECT m.competition_season_id,
      min(m.match_date) AS start_date,
      max(m.match_date) AS end_date,
      count(*) AS match_count,
      count(*) FILTER (WHERE m.status = 'finished') AS finished_count,
      count(*) FILTER (WHERE mc.player_stats = 'ok') AS collected_count,
      max(f.last_success_at) AS retrieved_at
    FROM scoped_matches m
    LEFT JOIN LATERAL (
      SELECT max(fs.last_success_at) AS last_success_at
      FROM ops.family_state fs
      WHERE fs.match_id = m.id
    ) f ON true
    LEFT JOIN core.match_coverage mc ON mc.season_id = m.season_id AND mc.match_id = m.id
    GROUP BY m.competition_season_id
  ), teams AS (
    SELECT ts.competition_season_id, count(*) AS team_count
    FROM core.team_seasons ts
    WHERE only_editions IS NULL OR ts.competition_season_id = ANY(only_editions)
    GROUP BY ts.competition_season_id
  ), next AS (
    SELECT fr.*, coalesce(t.team_count, 0) AS team_count
    FROM fresh fr LEFT JOIN teams t USING (competition_season_id)
  ), gone AS (
    DELETE FROM agg.editions e
    WHERE (only_editions IS NULL OR e.competition_season_id = ANY(only_editions))
      AND NOT EXISTS (SELECT 1 FROM next n WHERE n.competition_season_id = e.competition_season_id)
    RETURNING 1
  ), written AS (
    INSERT INTO agg.editions AS e (competition_season_id, start_date, end_date, match_count, finished_count, collected_count, team_count, retrieved_at)
    SELECT competition_season_id, start_date, end_date, match_count, finished_count, collected_count, team_count, retrieved_at FROM next
    ON CONFLICT (competition_season_id) DO UPDATE SET
      start_date = EXCLUDED.start_date, end_date = EXCLUDED.end_date, match_count = EXCLUDED.match_count,
      finished_count = EXCLUDED.finished_count, collected_count = EXCLUDED.collected_count,
      team_count = EXCLUDED.team_count, retrieved_at = EXCLUDED.retrieved_at, updated_at = now()
    WHERE (e.start_date, e.end_date, e.match_count, e.finished_count, e.collected_count, e.team_count, e.retrieved_at)
      IS DISTINCT FROM (EXCLUDED.start_date, EXCLUDED.end_date, EXCLUDED.match_count, EXCLUDED.finished_count,
                        EXCLUDED.collected_count, EXCLUDED.team_count, EXCLUDED.retrieved_at)
    RETURNING 1
  )
  SELECT (SELECT count(*) FROM gone) + (SELECT count(*) FROM written) INTO changed;
  PERFORM ops.refresh_edition_table_form(only_editions);
  PERFORM ops.refresh_club_season_directory(only_editions);
  RETURN changed;
END
$$;
REVOKE ALL ON FUNCTION ops.refresh_editions(integer[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.refresh_editions(integer[]) TO vega_collect, vega_calc;
