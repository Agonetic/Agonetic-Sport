-- vega:brief-lock
-- kickoff_at is the source's advertised time. The fixture we priced has
-- its own, possibly different, kickoff. Both must still qualify.
SET LOCAL lock_timeout = '3s';

ALTER TABLE core.market_odds
  ADD COLUMN quoted_edition_id integer,
  ADD COLUMN quoted_home_id integer,
  ADD COLUMN quoted_away_id integer,
  ADD COLUMN quoted_kickoff_at timestamptz,
  ADD COLUMN updated_at timestamptz;
