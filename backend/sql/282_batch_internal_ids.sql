-- vega:online
SET LOCAL lock_timeout = '3s';

-- Resolve a list in one statement, keeping one row per input (even unknown or repeated keys).
-- The provider_ids primary key identifies a single candidate. Only take an existing current
-- match or an unmerged player/club directly. The scalar resolver (197) owns all other cases,
-- including former keys, native IDs, redirects, merges and missing targets.
-- The plan setting is local to this function. It also avoids planning the scalar lookup
-- once per key in a list of old links.
CREATE FUNCTION api.batch_internal_ids(kind core.entity_type, keys text[])
RETURNS TABLE(public_id text, id integer)
LANGUAGE sql STABLE SECURITY DEFINER ROWS 100
SET search_path = pg_catalog
SET plan_cache_mode = force_generic_plan AS $$
  SELECT k, coalesce(
    (SELECT CASE kind
       WHEN 'match' THEN (SELECT m.id FROM core.matches m WHERE m.id = p.entity_id)
       WHEN 'player' THEN (SELECT a.id FROM core.players a WHERE a.id = p.entity_id AND a.merged_into IS NULL)
       WHEN 'team' THEN (SELECT t.id FROM core.teams t WHERE t.id = p.entity_id AND t.merged_into IS NULL)
     END
     FROM core.provider_ids p
     WHERE p.entity_type = kind AND p.provider = 'pitchapi' AND p.provider_key = k AND p.is_current),
    api.internal_id(kind, k)
  )
  FROM unnest(keys) k
$$;
REVOKE ALL ON FUNCTION api.batch_internal_ids(core.entity_type, text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.batch_internal_ids(core.entity_type, text[]) TO vega_read;
