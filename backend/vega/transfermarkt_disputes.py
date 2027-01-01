"""Read-side scope shared by calculations that cannot read the private view in migration 345."""

# A dispute follows its recorded owner even after their old key is retired.
# An active key can also point to a different person or club by the time we read it.
# Pending reviews without an actual quarantine affect writes only.
DISPUTED = """
WITH disputed_keys AS NOT MATERIALIZED (
  SELECT entity_type, provider_key, entity_id FROM ops.provider_links
  WHERE provider = 'transfermarkt' AND quarantined_at IS NOT NULL
  UNION ALL
  SELECT entity_type, target_key, entity_id FROM ops.reep_links
  WHERE target_provider = 'transfermarkt' AND status = 'quarantined'
), disputed AS (
  SELECT entity_type, entity_id FROM disputed_keys
  UNION ALL
  SELECT p.entity_type, p.entity_id FROM disputed_keys k
  JOIN core.provider_ids p ON p.entity_type = k.entity_type AND p.provider = 'transfermarkt'
    AND p.provider_key = k.provider_key AND p.is_current
)
"""
