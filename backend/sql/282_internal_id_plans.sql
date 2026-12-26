-- vega:online
-- A presence read resolves up to 200 match keys in one statement. With 197's
-- single SQL CASE, PostgreSQL 18 can plan the lookup again for every key.
-- Keep each branch's expression intact and prepare only the branch in use.
-- These are point lookups. Even a small change in redirect statistics can
-- favour custom plans, so reuse the plan within this function only. Every
-- call still reads the current statement's snapshot, including recent merges.
SET LOCAL lock_timeout = '3s';

CREATE OR REPLACE FUNCTION api.internal_id(kind core.entity_type, key text)
RETURNS integer LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog
SET plan_cache_mode = force_generic_plan AS $$
BEGIN
  CASE kind
    WHEN 'match' THEN RETURN coalesce(
      (SELECT m.id
         FROM core.provider_ids p
         JOIN core.matches m ON m.id = p.entity_id
        WHERE p.entity_type = 'match' AND p.provider = 'pitchapi' AND p.provider_key = key
        ORDER BY p.is_current DESC, m.id
        LIMIT 1),
      CASE WHEN key ~ '^m_v[0-9]{7}$' THEN coalesce(
        (SELECT r.match_id
           FROM core.match_redirects r
           JOIN core.matches m ON m.id = r.match_id
          WHERE r.old_match_id = substr(key, 4)::integer),
        (SELECT m.id
           FROM core.matches m
          WHERE m.id = substr(key, 4)::integer)
      ) END
    );
    WHEN 'player' THEN RETURN (
      WITH src AS (
        SELECT coalesce(
          (SELECT i.entity_id
             FROM core.provider_ids AS i
            WHERE i.entity_type = 'player'
              AND i.provider = 'pitchapi'
              AND i.provider_key = key
            ORDER BY i.is_current DESC, i.entity_id
            LIMIT 1),
          (SELECT n.id
             FROM core.players AS n
            WHERE n.id = CASE WHEN key ~ '^p_v[0-9]{7}$' THEN substr(key, 4)::integer END
              AND ((n.merged_into IS NULL AND api.public_id('player', n.id) = key)
                   OR EXISTS (SELECT 1 FROM core.player_native_aliases a WHERE a.player_id = n.id)))
        ) AS id
      )
      SELECT r.id
        FROM src
        JOIN core.players p ON p.id = src.id
        JOIN core.players r ON r.id = coalesce(p.merged_into, p.id) AND r.merged_into IS NULL
    );
    WHEN 'team' THEN RETURN (
      WITH src AS (
        SELECT coalesce(
          (SELECT i.entity_id
             FROM core.provider_ids AS i
            WHERE i.entity_type = 'team'
              AND i.provider = 'pitchapi'
              AND i.provider_key = key
            ORDER BY i.is_current DESC, i.entity_id
            LIMIT 1),
          (SELECT n.id
             FROM core.teams AS n
            WHERE n.id = CASE WHEN key ~ '^t_v[0-9]{7}$' THEN substr(key, 4)::integer END
              AND api.public_id('team', n.id) = key)
        ) AS id
      )
      SELECT r.id
        FROM src
        JOIN core.teams t ON t.id = src.id
        JOIN core.teams r ON r.id = coalesce(t.merged_into, t.id) AND r.merged_into IS NULL
    );
    ELSE RETURN (
      SELECT x.id
        FROM (
          SELECT coalesce(
            (SELECT p.entity_id FROM core.provider_ids p
              WHERE p.entity_type = kind AND p.provider = 'pitchapi' AND p.provider_key = key AND p.is_current),
            CASE WHEN key ~ '^[a-z]_v[0-9]{7}$' THEN substr(key, 4)::integer END) AS id
        ) x
       WHERE x.id IS NOT NULL AND api.public_id(kind, x.id) = key
    );
  END CASE;
END;
$$;

REVOKE ALL ON FUNCTION api.internal_id(core.entity_type, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION api.internal_id(core.entity_type, text) TO vega_read, vega_calc, vega_collect;
