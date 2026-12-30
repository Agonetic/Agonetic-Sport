-- vega:online
-- The leagues joined before the repair recorded it (28 December 2026: Iceland, Ireland, the United Arab Emirates). Their Opta record was
-- deleted and its key moved to the record that stays, with no trace: the import stops on such a key (identity_guard.require_preserved).
-- Only a key whose sealed league is gone and which a living league holds. A key moved away from a league still there is left to the check.
-- From now on the repair records it itself (reconcile.repair_duplicate_entities).
INSERT INTO ops.identity_corrections(entity_type,provider,provider_key,entity_id,is_current,actor)
SELECT b.entity_type,b.provider,b.provider_key,p.entity_id,p.is_current,'repair-entities, recorded by migration 284'
FROM ops.identity_baseline_keys b JOIN core.provider_ids p USING(entity_type,provider,provider_key)
WHERE b.entity_type='competition' AND p.entity_id<>b.entity_id
  AND NOT EXISTS (SELECT 1 FROM core.competitions c WHERE c.id=b.entity_id)
  AND EXISTS (SELECT 1 FROM core.competitions c WHERE c.id=p.entity_id)
  AND NOT EXISTS (SELECT 1 FROM ops.identity_corrections d
                  WHERE (d.entity_type,d.provider,d.provider_key)=(b.entity_type,b.provider,b.provider_key));
