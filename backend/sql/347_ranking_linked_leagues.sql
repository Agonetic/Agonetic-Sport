-- vega:brief-lock
-- NULL preserves an older ranking's unknown membership. An empty array records a known empty scale.
SET LOCAL lock_timeout = '3s';

ALTER TABLE agg.power_runs ADD COLUMN linked_league_ids integer[];
