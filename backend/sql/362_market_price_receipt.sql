-- vega:brief-lock
-- The private trial needs the oldest receipt and the latest prices. Earlier
-- receipts overwritten before this migration are unknown. Leave old rows alone.
SET LOCAL lock_timeout = '3s';

ALTER TABLE core.market_odds ADD COLUMN earliest_retained_at timestamptz;

-- A rolling deploy may still have the old collector writing only fetched_at.
-- The quoted fixture stays the same through a canonical match-id correction.
CREATE FUNCTION core.keep_market_receipt() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
  IF num_nulls(NEW.quoted_edition_id, NEW.quoted_home_id, NEW.quoted_away_id, NEW.quoted_kickoff_at) > 0
     OR NEW.fetched_at >= NEW.quoted_kickoff_at THEN
    NEW.earliest_retained_at := NULL;
  ELSIF TG_OP = 'UPDATE' AND OLD.fetched_at < OLD.quoted_kickoff_at
    AND (OLD.season_id, OLD.quoted_edition_id, OLD.quoted_home_id, OLD.quoted_away_id, OLD.quoted_kickoff_at)
      = (NEW.season_id, NEW.quoted_edition_id, NEW.quoted_home_id, NEW.quoted_away_id, NEW.quoted_kickoff_at) THEN
    NEW.earliest_retained_at := least(OLD.earliest_retained_at, OLD.fetched_at, NEW.fetched_at);
  ELSE
    NEW.earliest_retained_at := NEW.fetched_at;
  END IF;
  RETURN NEW;
END
$$;

CREATE TRIGGER keep_market_receipt BEFORE INSERT OR UPDATE ON core.market_odds
  FOR EACH ROW EXECUTE FUNCTION core.keep_market_receipt();
