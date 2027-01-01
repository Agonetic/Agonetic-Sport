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
  s.gap::float8 AS gap,
  CASE WHEN s.fee IS NOT NULL AND NOT EXISTS (
    SELECT FROM core.disputed_transfermarkt_entities d WHERE d.entity_type = 'player' AND d.entity_id = s.player_id
  ) THEN s.fee::float8 END AS fee,
  s.loan AND NOT EXISTS (
    SELECT FROM core.disputed_transfermarkt_entities d WHERE d.entity_type = 'player' AND d.entity_id = s.player_id
  ) AS loan, s.share::float8 AS share, s.said::float8 AS said
FROM agg.signing_arrivals s
JOIN core.players p ON p.id = s.player_id
JOIN core.teams t ON t.id = s.team_id
JOIN core.teams f ON f.id = s.from_team_id
LEFT JOIN core.assets ph ON ph.id = p.photo_asset_id
LEFT JOIN core.assets ta ON ta.id = t.crest_asset_id
LEFT JOIN core.assets fa ON fa.id = f.crest_asset_id;

-- A saved absence can outlive the link behind its cause. The break in the
-- match record and the return date are independently observable.
CREATE OR REPLACE VIEW api.player_returns AS
SELECT r.player_id AS player_key, api.public_id('team', r.team_id) AS team_id, t.name AS team, r.absent_from::text AS absent_from,
  r.returned_on::text AS returned_on, r.days, r.matches_missed, r.matches_back, r.bucket,
  r.usual_minutes::numeric::float8 AS usual_minutes, r.minutes_back::numeric::float8 AS minutes_back,
  CASE WHEN r.absence_source <> 'lineup_gap' AND EXISTS (
    SELECT FROM core.disputed_transfermarkt_entities d WHERE d.entity_type = 'player' AND d.entity_id = r.player_id
  ) THEN 'lineup_gap' ELSE r.absence_source END AS absence_source, r.role_group
FROM agg.player_returns r
JOIN core.teams t ON t.id = r.team_id;

-- A decision follows both its recorded owner and the new owner of the
-- same key. Scope it to the provider, so an independent date remains usable.
-- The calculator and the published list share this private lookup.
CREATE VIEW agg.breakout_birth_dates AS
SELECT i.entity_id AS player_id, i.provider, pp.birth_date
FROM core.provider_ids i
JOIN core.provider_players pp USING (provider, provider_key)
WHERE i.entity_type = 'player' AND i.is_current AND i.provider IN ('transfermarkt', 'opta')
  AND pp.birth_date IS NOT NULL
  AND NOT EXISTS (SELECT FROM ops.provider_links d WHERE d.entity_type = 'player' AND d.provider = i.provider
                  AND d.quarantined_at IS NOT NULL AND d.entity_id = i.entity_id)
  AND NOT EXISTS (SELECT FROM ops.provider_links d WHERE d.entity_type = 'player' AND d.provider = i.provider
                  AND d.quarantined_at IS NOT NULL AND d.provider_key = i.provider_key)
  AND NOT EXISTS (SELECT FROM ops.reep_links d WHERE d.entity_type = 'player' AND d.target_provider = i.provider
                  AND d.status = 'quarantined' AND d.entity_id = i.entity_id)
  AND NOT EXISTS (SELECT FROM ops.reep_links d WHERE d.entity_type = 'player' AND d.target_provider = i.provider
                  AND d.status = 'quarantined' AND d.target_key = i.provider_key);
GRANT SELECT ON agg.breakout_birth_dates TO vega_calc;

-- Completed seasons need not run again. Recheck the small published set
-- using the calculator's order, preferred date and strict age cutoff.
-- Preserve old snapshots with no linked source at all, unless disputed.
CREATE VIEW agg.breakout_places AS
SELECT b.season_id, b.player_id,
  row_number() OVER (PARTITION BY b.season_id ORDER BY b.rank, b.player_id)::integer AS rank
FROM agg.player_breakouts b
JOIN core.players p ON p.id = b.player_id
WHERE coalesce(
  coalesce(p.birth_date, (SELECT d.birth_date FROM agg.breakout_birth_dates d WHERE d.player_id = b.player_id
                          ORDER BY (d.provider = 'transfermarkt') DESC LIMIT 1)) > make_date(b.season_id - 23, 8, 1),
  NOT EXISTS (SELECT FROM core.provider_ids i WHERE i.entity_type = 'player' AND i.entity_id = b.player_id
              AND i.provider IN ('transfermarkt', 'opta'))
  AND NOT EXISTS (SELECT FROM ops.provider_links d WHERE d.entity_type = 'player' AND d.entity_id = b.player_id
                  AND d.provider IN ('transfermarkt', 'opta') AND d.quarantined_at IS NOT NULL)
  AND NOT EXISTS (SELECT FROM ops.reep_links d WHERE d.entity_type = 'player' AND d.entity_id = b.player_id
                  AND d.target_provider IN ('transfermarkt', 'opta') AND d.status = 'quarantined')
);

CREATE OR REPLACE VIEW api.breakout_runs AS
SELECT r.season_id, r.version, r.computed_at, r.candidates,
  (SELECT count(*)::integer FROM agg.breakout_places v WHERE v.season_id = r.season_id) AS flagged
FROM agg.breakout_runs r;

CREATE OR REPLACE VIEW api.player_breakouts AS
SELECT b.season_id, b.player_id AS player_key, api.public_id('player', b.player_id) AS player_id, p.name, ph.source_url AS image_url,
  b.role, api.public_id('team', b.team_id) AS team_id, t.name AS team, cr.source_url AS team_image_url,
  b.minutes, b.rate::numeric::float8 AS rate, b.percentile::numeric::float8 AS percentile, b.regulars, v.rank,
  b.universe, b.exceedance_prob::numeric::float8 AS exceedance_prob
FROM agg.player_breakouts b
JOIN agg.breakout_places v USING (season_id, player_id)
JOIN core.players p ON p.id = b.player_id
LEFT JOIN core.assets ph ON ph.id = p.photo_asset_id
LEFT JOIN core.teams t ON t.id = b.team_id
LEFT JOIN core.assets cr ON cr.id = t.crest_asset_id;
