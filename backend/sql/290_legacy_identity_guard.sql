-- Only legacy correction commands opt in. Check at commit, when the recorded
-- player/team merge or match redirect is visible. Ordinary writes, new IDs
-- and explicit approvals (251) keep their own rules.
SET LOCAL lock_timeout = '3s';

CREATE FUNCTION ops.keep_legacy_identity() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    k record;
    expected integer;
    active boolean;
    actual integer;
    live boolean;
    successor integer;
BEGIN
    FOR k IN
        SELECT OLD.entity_type AS kind, OLD.provider_key AS key
        WHERE TG_OP <> 'INSERT' AND OLD.provider = 'opta'
        UNION
        SELECT NEW.entity_type, NEW.provider_key
        WHERE TG_OP <> 'DELETE' AND NEW.provider = 'opta'
    LOOP
        -- A supported command may have superseded the seal, including with
        -- an approved removal. Probe only the one changed key in each index.
        SELECT entity_id, is_current INTO expected, active FROM ops.identity_corrections
        WHERE entity_type=k.kind AND provider='opta' AND provider_key=k.key ORDER BY id DESC LIMIT 1;
        IF NOT FOUND THEN
            SELECT entity_id, is_current INTO expected, active FROM ops.identity_baseline_keys
            WHERE entity_type=k.kind AND provider='opta' AND provider_key=k.key;
        END IF;
        IF NOT FOUND THEN
            SELECT entity_id, retired_at IS NULL INTO expected, active FROM ops.native_identity_additions
            WHERE entity_type=k.kind AND provider='opta' AND provider_key=k.key;
        END IF;
        IF NOT FOUND THEN CONTINUE; END IF;

        SELECT entity_id, is_current INTO actual, live FROM core.provider_ids
        WHERE entity_type=k.kind AND provider='opta' AND provider_key=k.key;
        IF (expected, active) IS NOT DISTINCT FROM (actual, live) THEN CONTINUE; END IF;
        IF expected IS NOT NULL AND active = live THEN
            successor := CASE k.kind
                WHEN 'player' THEN (SELECT merged_into FROM core.players WHERE id=expected)
                WHEN 'team' THEN (SELECT merged_into FROM core.teams WHERE id=expected)
                WHEN 'match' THEN (SELECT match_id FROM core.match_redirects WHERE old_match_id=expected)
            END;
            IF successor = actual THEN CONTINUE; END IF;
        END IF;
        RAISE EXCEPTION 'legacy correction requires identity review'
            USING ERRCODE='23514', CONSTRAINT='legacy_identity_preservation';
    END LOOP;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION ops.keep_legacy_identity() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.keep_legacy_identity() TO vega_collect;
CREATE CONSTRAINT TRIGGER legacy_identity_preservation
    AFTER INSERT OR DELETE OR UPDATE OF entity_type, provider, provider_key, entity_id, is_current
    ON core.provider_ids DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (current_setting('vega.guard_legacy_repairs',true) = 'on')
    EXECUTE FUNCTION ops.keep_legacy_identity();
