-- vega:brief-lock
-- A shot number is only the position in the latest list from the provider.
-- Stamp new attempts, including replacements at the same position. Changing a
-- spelling or resolving a player's name does not change the estimate.
SET LOCAL lock_timeout = '3s';

ALTER TABLE core.shots ADD COLUMN shot_version uuid;

-- The binary row keeps nulls and real precision. Replaying a file yields
-- the same version. The view checks shoot-out eligibility separately.
CREATE FUNCTION core.version_shot() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
  inputs record := ROW(NEW.season_id, NEW.match_id, NEW.shot_no, NEW.provider_shot_key,
                       NEW.team_id, NEW.x, NEW.y, NEW.situation, NEW.body_part, NEW.outcome,
                       NEW.is_own_goal IS TRUE);
BEGIN
  IF TG_OP = 'INSERT' OR inputs IS DISTINCT FROM
     ROW(OLD.season_id, OLD.match_id, OLD.shot_no, OLD.provider_shot_key,
         OLD.team_id, OLD.x, OLD.y, OLD.situation, OLD.body_part, OLD.outcome,
         OLD.is_own_goal IS TRUE) THEN
    NEW.shot_version := md5(record_send(inputs))::uuid;
  END IF;
  RETURN NEW;
END
$$;

CREATE TRIGGER version_shot BEFORE INSERT OR UPDATE OF season_id, match_id, shot_no,
  provider_shot_key, team_id, x, y, situation, body_part, outcome, is_own_goal ON core.shots
  FOR EACH ROW EXECUTE FUNCTION core.version_shot();
