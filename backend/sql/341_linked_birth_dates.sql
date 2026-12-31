-- vega:online
-- 31 Dec 2026: a player's page without a birth date, while the profile he is linked to has one: 7 of 30 regulars of Ligue 2,
-- 8 of 30 of 2. Bundesliga, so « under 23 » silently left them out. The date of the linked profile stands in when ours is missing, as
-- it does for replacements (293) and breakouts; a doubted link gives nothing, as for the contract. The rest is 193's.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.player_profiles AS
SELECT p.id AS player_id, api.public_id('player', p.id) AS public_id, p.name, p.short_name, p.position_id, p.country_code,
  p.shirt_number, ph.source_url AS image_url, coalesce(p.birth_date, linked.birth_date)::text AS birth_date, p.height_cm,
  p.preferred_foot::text AS preferred_foot, contract.end_date::text AS contract_until,
  t.name AS contract_team,
  coalesce(live.contract_until, observed.contract_until)::text AS observed_contract_until,
  CASE WHEN live.contract_until IS NOT NULL THEN coalesce(live_team.name, live_club.name) ELSE observed.club_name END AS observed_contract_team,
  CASE WHEN live.contract_until IS NOT NULL THEN live.read_on ELSE observed.observed_on END::text AS observed_contract_on,
  contract.end_season_year AS contract_until_season,
  contract.end_season_competition AS contract_season_competition,
  market.value_eur AS market_value_eur, market.valued_at::text AS market_value_updated_at
FROM core.players p
LEFT JOIN core.assets ph ON ph.id = p.photo_asset_id
LEFT JOIN api.confirmed_player_contracts contract ON contract.player_id = p.id
LEFT JOIN core.teams t ON t.id = contract.team_id
LEFT JOIN LATERAL (
  SELECT true AS doubted FROM ops.provider_links d WHERE d.entity_type = 'player' AND d.provider = 'transfermarkt'
    AND d.quarantined_at IS NOT NULL
    AND (d.entity_id = p.id OR d.provider_key IN (
      SELECT i.provider_key FROM core.provider_ids i
      WHERE i.entity_type = 'player' AND i.provider = 'transfermarkt' AND i.entity_id = p.id AND i.is_current))
  LIMIT 1
) doubt ON true
LEFT JOIN core.player_fact_observations observed
  ON observed.player_id = p.id AND observed.source = 'transfermarkt_snapshot' AND doubt.doubted IS NULL
  AND observed.contract_until IS NOT NULL AND observed.club_name IS NOT NULL
  AND (observed.birth_date IS NULL OR observed.birth_date = p.birth_date)
LEFT JOIN core.provider_ids link ON link.entity_type = 'player' AND link.provider = 'transfermarkt'
  AND link.entity_id = p.id AND link.is_current AND doubt.doubted IS NULL
LEFT JOIN core.provider_players linked ON linked.provider = 'transfermarkt' AND linked.provider_key = link.provider_key
LEFT JOIN core.provider_players live ON live.provider = 'transfermarkt' AND live.provider_key = link.provider_key
  AND live.contract_until >= current_date
LEFT JOIN core.provider_ids club_link ON club_link.entity_type = 'team' AND club_link.provider = 'transfermarkt'
  AND club_link.provider_key = live.provider_club AND club_link.is_current
LEFT JOIN core.teams live_team ON live_team.id = club_link.entity_id
LEFT JOIN core.provider_clubs live_club ON live_club.provider = 'transfermarkt' AND live_club.provider_key = live.provider_club
LEFT JOIN LATERAL (
  SELECT v.value_eur, v.valued_at FROM api.player_market_values v
  WHERE v.player_id = p.id ORDER BY v.valued_at DESC LIMIT 1
) market ON true
WHERE p.merged_into IS NULL;
