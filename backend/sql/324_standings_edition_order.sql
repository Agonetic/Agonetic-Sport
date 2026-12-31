-- vega:online
-- Read the league key from the competition so a league filter can run
-- before loading its seasons. Preserve the existing columns and grants.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.edition_keys AS
SELECT cs.id AS competition_season_id, cs.season_id, se.label AS season,
  coalesce(cp.provider_key, 'l_v' || lpad(c.id::text, 7, '0')) AS league_id,
  c.name AS league, cs.native_label, cs.is_current AS edition_is_current
FROM core.competition_seasons cs
JOIN core.seasons se ON se.id = cs.season_id
JOIN core.competitions c ON c.id = cs.competition_id
LEFT JOIN core.provider_ids cp
  ON cp.entity_type = 'competition' AND cp.provider = 'pitchapi' AND cp.entity_id = c.id AND cp.is_current;
