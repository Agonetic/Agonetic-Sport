-- A fixture can move to its corrected edition before any post-match facts
-- arrive (Store._move). Keep both retained forecasts, their original clocks
-- and probabilities. Deleting their parent still removes them (091, 194).
SET LOCAL lock_timeout = '3s';

ALTER TABLE agg.match_lineup_forecasts
  DROP CONSTRAINT match_lineup_forecasts_match_id_season_id_fkey,
  ADD CONSTRAINT match_lineup_forecasts_match_id_season_id_fkey
    FOREIGN KEY (match_id, season_id) REFERENCES core.matches(id, season_id)
    ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE agg.match_forecast_log
  DROP CONSTRAINT match_forecast_log_match_id_season_id_fkey,
  ADD CONSTRAINT match_forecast_log_match_id_season_id_fkey
    FOREIGN KEY (match_id, season_id) REFERENCES core.matches(id, season_id)
    ON UPDATE CASCADE ON DELETE CASCADE;

-- Provisional forecasts and their terms have no parent FK by design. Only
-- forecast.refresh retires them after a withdrawal (076, 231). Move exactly
-- the old season's publication and its matching terms in the same transaction
-- without granting the collector write access to the calculator's tables.
CREATE FUNCTION ops.move_provisional_forecast() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
  moved_model integer;
BEGIN
  IF TG_RELID <> 'core.matches'::regclass THEN
    RAISE EXCEPTION 'a fixture season correction requires core.matches';
  END IF;
  UPDATE agg.match_forecasts SET season_id = NEW.season_id
  WHERE match_id = OLD.id AND season_id = OLD.season_id
  RETURNING model_id INTO moved_model;
  IF FOUND THEN
    UPDATE agg.match_forecast_terms SET season_id = NEW.season_id
    WHERE match_id = OLD.id AND season_id = OLD.season_id AND model_id = moved_model;
  END IF;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION ops.move_provisional_forecast() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.move_provisional_forecast() TO vega_collect;

CREATE TRIGGER move_provisional_forecast AFTER UPDATE OF season_id ON core.matches
  FOR EACH ROW WHEN (OLD.id = NEW.id AND OLD.season_id IS DISTINCT FROM NEW.season_id)
  EXECUTE FUNCTION ops.move_provisional_forecast();
