-- vega:online
-- Keep the last backfill snapshot for an empty edition without adding it
-- to current match counts. Calendar progress is independent of results.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE VIEW api.ops_collection_progress AS
SELECT p.source::text AS source, p.competition_season_id, cs.season_id, c.name AS competition,
  cs.native_label AS season, p.family::text AS family, p.expected, p.done, p.empty, p.failed,
  p.last_success_at, p.updated_at
FROM ops.collection_progress p
JOIN core.competition_seasons cs ON cs.id = p.competition_season_id
JOIN core.competitions c ON c.id = cs.competition_id
LEFT JOIN LATERAL (
  SELECT true AS present
  FROM core.matches m
  WHERE m.competition_season_id = p.competition_season_id AND m.status = 'finished'
  LIMIT 1
) result ON true
WHERE p.family = 'league_matches' OR result.present;
