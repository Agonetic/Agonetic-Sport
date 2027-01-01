-- vega:brief-lock
-- Mark the list in the transaction changing the disputed owner or key.
-- Reuse the same queue and exhaustive fallback as other price corrections.
SET LOCAL lock_timeout = '3s';

CREATE TRIGGER signing_link_held AFTER INSERT ON ops.reep_links
  FOR EACH ROW WHEN (NEW.target_provider='transfermarkt' AND NEW.entity_type='player' AND NEW.status='quarantined')
  EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_link_removed AFTER DELETE ON ops.reep_links
  FOR EACH ROW WHEN (OLD.target_provider='transfermarkt' AND OLD.entity_type='player' AND OLD.status='quarantined')
  EXECUTE FUNCTION ops.mark_signing_ideas();
CREATE TRIGGER signing_link_decision AFTER UPDATE ON ops.reep_links
  FOR EACH ROW WHEN (
    ((OLD.target_provider='transfermarkt' AND OLD.entity_type='player' AND OLD.status='quarantined')
     OR (NEW.target_provider='transfermarkt' AND NEW.entity_type='player' AND NEW.status='quarantined'))
    AND (OLD.target_provider,OLD.entity_type,OLD.target_key,OLD.entity_id,OLD.status)
        IS DISTINCT FROM (NEW.target_provider,NEW.entity_type,NEW.target_key,NEW.entity_id,NEW.status))
  EXECUTE FUNCTION ops.mark_signing_ideas();
