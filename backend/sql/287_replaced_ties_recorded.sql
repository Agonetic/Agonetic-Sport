-- vega:online
-- Two cup ties that a new draw replaced were removed on 28 December 2026 at 15:23 UTC, and nothing recorded that their Opta keys left
-- on purpose: the import stops on them (identity_guard.require_preserved). These two only: any other key gone still stops it.
-- From now on the removal records it itself (replaced_ties.settle_replaced_ties).
INSERT INTO ops.identity_corrections(entity_type,provider,provider_key,actor)
SELECT b.entity_type,b.provider,b.provider_key,'replaced-ties, recorded by migration 287'
FROM ops.identity_baseline_keys b
WHERE b.entity_type='match' AND b.provider='opta' AND b.entity_id IN (792175,792187)
  AND NOT EXISTS (SELECT 1 FROM core.matches m WHERE m.id=b.entity_id)
  AND NOT EXISTS (SELECT 1 FROM core.provider_ids p
                  WHERE (p.entity_type,p.provider,p.provider_key)=(b.entity_type,b.provider,b.provider_key))
  AND NOT EXISTS (SELECT 1 FROM ops.identity_corrections d
                  WHERE (d.entity_type,d.provider,d.provider_key)=(b.entity_type,b.provider,b.provider_key));
