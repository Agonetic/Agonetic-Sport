-- vega:brief-lock
-- The old reader recorded only a match id. Keep those rows intact, without
-- guessing which teams or kickoff they priced. The next verified quote for
-- that fixture starts its own opening line.
SET LOCAL lock_timeout = '3s';

ALTER TABLE core.match_odds
  ADD COLUMN quoted_edition_id integer,
  ADD COLUMN quoted_home_id integer,
  ADD COLUMN quoted_away_id integer,
  ADD COLUMN quoted_kickoff_at timestamptz,
  ADD COLUMN source_kickoff_at timestamptz,
  ADD COLUMN withdrawn_at timestamptz;
