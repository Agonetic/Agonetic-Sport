-- vega:brief-lock
-- Rows from the older worker have no input lists and must be recomputed on the next ranking.
SET LOCAL lock_timeout = '3s';

ALTER TABLE agg.league_move_sets
  ADD COLUMN source_runs integer[],
  ADD COLUMN competition_ids integer[];
