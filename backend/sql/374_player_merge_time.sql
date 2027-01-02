-- vega:brief-lock
-- A profile edit cannot date a redirect that predates this migration.
SET LOCAL lock_timeout = '3s';

ALTER TABLE core.players ADD COLUMN merged_at timestamptz;

CREATE FUNCTION core.record_player_merge_time() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.merged_into IS NULL THEN
        NEW.merged_at := NULL;
    ELSIF TG_OP = 'UPDATE' AND NEW.merged_into IS NOT DISTINCT FROM OLD.merged_into THEN
        NEW.merged_at := OLD.merged_at;
    ELSE
        NEW.merged_at := clock_timestamp();
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER player_merge_time
BEFORE INSERT OR UPDATE OF merged_into, merged_at ON core.players
FOR EACH ROW EXECUTE FUNCTION core.record_player_merge_time();
