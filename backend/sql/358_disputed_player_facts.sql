-- vega:online
-- The directory asks for a small group of players at a time. Use the same
-- current and undisputed keys as squad lookups, keeping other spellings.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.player_full_names AS
SELECT n.player_id, n.name FROM (
  SELECT e.entity_id AS player_id, e.name FROM core.entity_names e WHERE e.entity_type = 'player'
  UNION ALL
  SELECT i.entity_id, pp.name
  FROM core.absence_squad_links i
  JOIN core.provider_players pp ON pp.provider = 'transfermarkt' AND pp.provider_key = i.provider_key
  WHERE i.entity_type = 'player'
) n
WHERE n.name ~ '^[^[:space:].]{2,}[[:space:]]+[^[:space:]]';

-- A club appearance still proves the arrival. Hide disputed fee and loan
-- evidence immediately, including for arrivals saved before the decision.
CREATE OR REPLACE VIEW api.signing_arrivals AS
SELECT s.model_id, s.player_id AS player_key, api.public_id('player', s.player_id) AS player_id, p.name, p.short_name, ph.source_url AS image_url,
  api.public_id('team', s.from_team_id) AS from_id, f.name AS from_name, fa.source_url AS from_image_url,
  s.team_id AS team_key, api.public_id('team', s.team_id) AS team_id, t.name AS team, ta.source_url AS team_image_url,
  s.opened_on::text AS opened_on, s.line, s.logit::float8 AS logit, s.before_share::float8 AS before_share, s.age::float8 AS age,
  s.gap::float8 AS gap, CASE WHEN d.entity_id IS NULL THEN s.fee::float8 END AS fee,
  d.entity_id IS NULL AND s.loan AS loan, s.share::float8 AS share, s.said::float8 AS said
FROM agg.signing_arrivals s
JOIN core.players p ON p.id = s.player_id
JOIN core.teams t ON t.id = s.team_id
JOIN core.teams f ON f.id = s.from_team_id
LEFT JOIN core.assets ph ON ph.id = p.photo_asset_id
LEFT JOIN core.assets ta ON ta.id = t.crest_asset_id
LEFT JOIN core.assets fa ON fa.id = f.crest_asset_id
LEFT JOIN (SELECT DISTINCT entity_id FROM core.disputed_transfermarkt_entities WHERE entity_type = 'player') d
  ON d.entity_id = s.player_id;
