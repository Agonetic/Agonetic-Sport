-- vega:brief-lock
SET LOCAL lock_timeout = '3s';

-- The private identity ledger becomes a source of player and club responses in 345.
-- Install 182's standard triggers under the deployer's six-second transaction limit.
-- The later tracking sweep recognises their names and only has to rebuild the map.
CREATE TRIGGER vega_change_insert AFTER INSERT ON ops.reep_links FOR EACH ROW
  WHEN (coalesce(pg_catalog.current_setting('vega.changed_ops__reep_links', true), '') = ''
        AND ops.claim_data_change('vega.changed_ops__reep_links'))
  EXECUTE FUNCTION ops.mark_data_change('ops.reep_links', 'vega.changed_ops__reep_links');
CREATE TRIGGER vega_change_update AFTER UPDATE ON ops.reep_links FOR EACH ROW
  WHEN (coalesce(pg_catalog.current_setting('vega.changed_ops__reep_links', true), '') = ''
        AND OLD.* *<> NEW.* AND ops.claim_data_change('vega.changed_ops__reep_links'))
  EXECUTE FUNCTION ops.mark_data_change('ops.reep_links', 'vega.changed_ops__reep_links');
CREATE TRIGGER vega_change_delete AFTER DELETE ON ops.reep_links FOR EACH ROW
  WHEN (coalesce(pg_catalog.current_setting('vega.changed_ops__reep_links', true), '') = ''
        AND ops.claim_data_change('vega.changed_ops__reep_links'))
  EXECUTE FUNCTION ops.mark_data_change('ops.reep_links', 'vega.changed_ops__reep_links');
CREATE TRIGGER vega_change_truncate AFTER TRUNCATE ON ops.reep_links FOR EACH STATEMENT
  EXECUTE FUNCTION ops.mark_data_change('ops.reep_links', 'vega.changed_ops__reep_links');
