-- vega:online
-- One score per stored match, even when the source has changed its date key.
-- Use the current key first and preserve a lone historical key for older imports.
-- Distinct match IDs remain distinct, including repeat fixtures with identical scores.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.cup_matches AS
SELECT m.competition_season_id, m.id AS match_id, m.archive_position AS position, k.provider_key AS key, m.source::text AS provider,
  m.match_date AS date, m.status::text AS status, r.name AS round, m.group_name, m.match_number,
  coalesce(m.home_team_name, ht.name) AS home, hk.provider_key AS home_key,
  coalesce(m.away_team_name, awt.name) AS away, ak.provider_key AS away_key,
  m.home_score, m.away_score, m.home_score_90, m.away_score_90, m.home_score_ht, m.away_score_ht,
  m.home_score_et, m.away_score_et, m.home_penalty_score, m.away_penalty_score,
  m.is_neutral,
  api.public_id('team', home_kept.id) AS home_team_public_id, home_crest.source_url AS home_image_url,
  api.public_id('team', away_kept.id) AS away_team_public_id, away_crest.source_url AS away_image_url,
  coalesce(mk.provider_key, 'm_v' || lpad(m.id::text, 7, '0')) AS match_public_id,
  coalesce('ok' IN (mc.player_stats::text, mc.team_stats::text, mc.events::text, mc.shots::text, mc.lineups::text), false) AS detail_collected
FROM core.matches m
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.cup_key IS NOT NULL
LEFT JOIN LATERAL (
  SELECT p.provider_key FROM core.provider_ids p
  WHERE p.entity_type = 'match' AND p.entity_id = m.id AND p.provider = m.source
  ORDER BY p.is_current DESC, p.provider_key LIMIT 1
) k ON true
LEFT JOIN core.provider_ids mk ON mk.entity_type = 'match' AND mk.entity_id = m.id AND mk.provider = 'pitchapi' AND mk.is_current
LEFT JOIN core.match_coverage mc ON mc.season_id = m.season_id AND mc.match_id = m.id
LEFT JOIN core.rounds r ON r.id = m.round_id
LEFT JOIN core.teams ht ON ht.id = m.home_team_id
LEFT JOIN core.teams awt ON awt.id = m.away_team_id
LEFT JOIN core.teams home_kept ON home_kept.id = coalesce(ht.merged_into, ht.id)
LEFT JOIN core.assets home_crest ON home_crest.id = home_kept.crest_asset_id
LEFT JOIN core.teams away_kept ON away_kept.id = coalesce(awt.merged_into, awt.id)
LEFT JOIN core.assets away_crest ON away_crest.id = away_kept.crest_asset_id
LEFT JOIN LATERAL (
  SELECT p.provider_key FROM core.provider_ids p
  WHERE p.entity_type = 'team' AND p.entity_id = m.home_team_id AND p.provider = m.source
  ORDER BY (p.provider_key = 'name:' || m.home_team_name) DESC NULLS LAST, p.is_current DESC, p.provider_key LIMIT 1
) hk ON true
LEFT JOIN LATERAL (
  SELECT p.provider_key FROM core.provider_ids p
  WHERE p.entity_type = 'team' AND p.entity_id = m.away_team_id AND p.provider = m.source
  ORDER BY (p.provider_key = 'name:' || m.away_team_name) DESC NULLS LAST, p.is_current DESC, p.provider_key LIMIT 1
) ak ON true;
