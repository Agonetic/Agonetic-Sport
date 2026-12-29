-- vega:brief-lock
-- Never update the fitted model or wait for a calculator in a market import.
-- One mark per writing transaction. A reader sees the mark with the change,
-- and a refresh cannot clear a change that has yet to commit (as in 264).
SET LOCAL lock_timeout = '3s';

CREATE TABLE ops.signing_idea_changes (writer xid8 PRIMARY KEY DEFAULT pg_current_xact_id());
REVOKE ALL ON ops.signing_idea_changes FROM vega_collect;
GRANT SELECT, DELETE ON ops.signing_idea_changes TO vega_calc;

CREATE FUNCTION ops.mark_signing_ideas() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
  IF TG_TABLE_NAME = 'player_market_values' THEN
    -- The daily job may be adding the player in a concurrent transaction.
    -- Looking for a committed roster row here would lose that price change.
    IF NOT ((TG_OP <> 'INSERT' AND OLD.source = 'transfermarkt')
         OR (TG_OP <> 'DELETE' AND NEW.source = 'transfermarkt')) THEN RETURN NULL; END IF;
  ELSIF TG_TABLE_NAME = 'provider_links' THEN
    -- A dispute can affect both the recorded player and the current owner.
    IF NOT ((TG_OP <> 'INSERT' AND OLD.provider = 'transfermarkt' AND OLD.entity_type = 'player' AND OLD.quarantined_at IS NOT NULL)
         OR (TG_OP <> 'DELETE' AND NEW.provider = 'transfermarkt' AND NEW.entity_type = 'player' AND NEW.quarantined_at IS NOT NULL))
      THEN RETURN NULL; END IF;
  ELSIF TG_TABLE_NAME = 'provider_ids' THEN
    IF NOT ((TG_OP <> 'INSERT' AND OLD.provider = 'transfermarkt' AND OLD.entity_type = 'player' AND OLD.is_current)
         OR (TG_OP <> 'DELETE' AND NEW.provider = 'transfermarkt' AND NEW.entity_type = 'player' AND NEW.is_current))
      THEN RETURN NULL; END IF;
    IF NOT EXISTS (SELECT FROM ops.provider_links d WHERE d.provider = 'transfermarkt' AND d.entity_type = 'player'
        AND d.quarantined_at IS NOT NULL AND d.provider_key IN (OLD.provider_key, NEW.provider_key)) THEN RETURN NULL; END IF;
  ELSIF TG_TABLE_NAME = 'players' THEN
    IF TG_OP='UPDATE' AND NEW.merged_into IS NOT DISTINCT FROM OLD.merged_into THEN RETURN NULL; END IF;
    IF NOT EXISTS (SELECT FROM agg.signing_players WHERE player_id IN (OLD.id, NEW.id)) THEN RETURN NULL; END IF;
  ELSIF TG_TABLE_NAME = 'teams' THEN
    IF TG_OP='UPDATE' AND NEW.merged_into IS NOT DISTINCT FROM OLD.merged_into THEN RETURN NULL; END IF;
    IF NOT EXISTS (SELECT FROM agg.signing_clubs WHERE team_id IN (OLD.id, NEW.id))
       AND (TG_OP = 'UPDATE' OR NOT EXISTS (SELECT FROM agg.signing_players WHERE (data->>'club')::integer IN (OLD.id, NEW.id)))
      THEN RETURN NULL; END IF;
  ELSIF TG_OP='UPDATE' AND OLD IS NOT DISTINCT FROM NEW THEN
    RETURN NULL;
  END IF;
  INSERT INTO ops.signing_idea_changes
    SELECT pg_current_xact_id() WHERE NOT EXISTS (
      SELECT FROM ops.signing_idea_changes WHERE writer=pg_current_xact_id())
    ON CONFLICT DO NOTHING;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION ops.mark_signing_ideas() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.mark_signing_ideas() TO vega_collect, vega_calc;

CREATE TRIGGER signing_price AFTER INSERT OR DELETE ON core.player_market_values
  FOR EACH ROW EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_price_change AFTER UPDATE ON core.player_market_values
  FOR EACH ROW WHEN ((OLD.player_id,OLD.source,OLD.valued_at,OLD.value_eur) IS DISTINCT FROM
                    (NEW.player_id,NEW.source,NEW.valued_at,NEW.value_eur)) EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_dispute AFTER INSERT OR DELETE ON ops.provider_links
  FOR EACH ROW EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_dispute_change AFTER UPDATE ON ops.provider_links
  FOR EACH ROW WHEN ((OLD.provider,OLD.entity_type,OLD.entity_id,OLD.provider_key,OLD.quarantined_at IS NULL) IS DISTINCT FROM
                    (NEW.provider,NEW.entity_type,NEW.entity_id,NEW.provider_key,NEW.quarantined_at IS NULL)) EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_owner AFTER INSERT OR DELETE ON core.provider_ids
  FOR EACH ROW EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_owner_change AFTER UPDATE ON core.provider_ids
  FOR EACH ROW WHEN ((OLD.provider,OLD.entity_type,OLD.entity_id,OLD.provider_key,OLD.is_current) IS DISTINCT FROM
                    (NEW.provider,NEW.entity_type,NEW.entity_id,NEW.provider_key,NEW.is_current)) EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_roster AFTER INSERT OR DELETE OR UPDATE OF data,player_id ON agg.signing_players
  FOR EACH ROW EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_leagues AFTER INSERT OR DELETE OR UPDATE OF data,team_id ON agg.signing_clubs
  FOR EACH ROW EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_player AFTER INSERT OR DELETE OR UPDATE OF merged_into ON core.players
  FOR EACH ROW EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_team AFTER INSERT OR DELETE OR UPDATE OF merged_into ON core.teams
  FOR EACH ROW EXECUTE FUNCTION ops.mark_signing_ideas();

-- A previously stored list may already be stale.
INSERT INTO ops.signing_idea_changes SELECT pg_current_xact_id() WHERE EXISTS (SELECT FROM agg.signing_models);
