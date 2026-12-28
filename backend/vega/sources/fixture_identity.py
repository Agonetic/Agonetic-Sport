"""Keep a stable Open Matchday fixture key while the source changes the scheduled day.

The date is part of a file locator. Each later locator keeps the same owner.
Only aliases with an explicit schedule decision can be used to read that file.
"""
from . import SourceError


def _conflict():
    raise SourceError("SNAPSHOT_CHANGED", "fixture date conflicts with an existing identity")


def by_observed_date(conn, before, incoming):
    """Present the file's actual locator to the snapshot guards without rotating any identity."""
    possible = [key for m in before.values() for provider, key, current in m["keys"]
                if provider == "open_matchday" and not current]
    if not possible:
        return before
    approved = set(conn.execute(
        """SELECT p.entity_id,p.provider_key FROM ops.provider_links p
           WHERE p.entity_type='match' AND p.provider='open_matchday' AND p.provider_key=ANY(%s)
             AND p.rule='fixture_reschedule' AND p.quarantined_at IS NULL
             AND NOT EXISTS (SELECT 1 FROM ops.identity_guard_blocks g WHERE g.entity_type='match'
                 AND g.provider='open_matchday' AND g.provider_key=p.provider_key)
             AND NOT EXISTS (SELECT 1 FROM ops.identity_review r WHERE r.entity_type='match'
                 AND r.provider='open_matchday' AND r.provider_key=p.provider_key)
           FOR SHARE OF p""", (possible,)).fetchall())
    observed = {}
    for canonical, m in before.items():
        aliases = {key for provider, key, current in m["keys"] if provider == "open_matchday" and not current}
        chosen = canonical
        if aliases:
            prefix = canonical.split(":", 2)[:2]
            def locator(day):
                return ":".join([*prefix, str(day)]) + "|" + m["home_team_name"] + "|" + m["away_team_name"]

            keys = {key for key in aliases if (m["id"], key) in approved} | {canonical}
            chosen = locator(m["match_date"])
            if chosen not in keys or any(key != locator(key.split(":", 2)[-1].split("|")[0]) for key in keys):
                _conflict()
            present = keys.intersection(incoming)
            if len(present) > 1 or (present and m["status"] != "not_started" and chosen not in present):
                _conflict()
            # A fixture can move back to an observed date. A finished result
            # cannot move or be downgraded by mentioning another locator.
            if present and m["status"] == "not_started":
                chosen, = present
            if chosen != canonical:
                m = dict(m, schedule_alias=chosen)
        if chosen in observed:
            _conflict()
        observed[chosen] = m
    return observed


def _record(conn, mid, key):
    if conn.execute(
        """SELECT 1 FROM ops.identity_guard_blocks WHERE entity_type='match'
           AND provider='open_matchday' AND provider_key=%s
           UNION ALL SELECT 1 FROM ops.identity_review WHERE entity_type='match'
           AND provider='open_matchday' AND provider_key=%s
           UNION ALL SELECT 1 FROM ops.identity_baseline_keys WHERE entity_type='match'
           AND provider='open_matchday' AND provider_key=%s LIMIT 1""", (key, key, key)
    ).fetchone():
        _conflict()
    if not conn.execute(
        """INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule)
           VALUES ('match','open_matchday',%s,%s,'fixture_reschedule') ON CONFLICT DO NOTHING""",
        (key, mid)
    ).rowcount:
        _conflict()


def add_date(conn, found, key):
    """Called after snapshot._claim locks the observed owner and keys."""
    mid = found["id"]
    _record(conn, mid, key)
    if not conn.execute(
        """INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
           VALUES ('match','open_matchday',%s,%s,false) ON CONFLICT DO NOTHING""", (key, mid)
    ).rowcount:
        _conflict()
    return dict(found, keys=[*found["keys"], ["open_matchday", key, False]])
