"""Keep a stable Open Matchday fixture key while the source changes the scheduled day.

The date is part of a file locator. Each later locator keeps the same owner.
Only aliases with an explicit schedule decision can be used to read that file.
"""
from datetime import date

from psycopg.errors import LockNotAvailable

from . import SourceError


def _conflict():
    raise SourceError("SNAPSHOT_CHANGED", "fixture date conflicts with an existing identity")


def _locator(canonical, match, day):
    prefix = canonical.split(":", 2)[:2]
    return ":".join([*prefix, str(day)]) + "|" + match["home_team_name"] + "|" + match["away_team_name"]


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
            keys = {key for key in aliases if (m["id"], key) in approved} | {canonical}
            chosen = _locator(canonical, m, m["match_date"])
            if chosen not in keys or any(key != _locator(canonical, m, key.split(":", 2)[-1].split("|")[0]) for key in keys):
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


def withdrawn_dates(conn, gone, redirects, dry_run):
    """Match IDs whose only links are their own approved schedule aliases.

    snapshot._claim locks the observed owner and keys before a withdrawal.
    A redirect may also retire a completed duplicate with its earlier dates.
    """
    aliases, keys = {}, {}
    for mid, (m, _) in gone.items():
        if m["status"] != "not_started" and not (redirects and mid in redirects):
            continue
        active = [k for _, k, current in m["keys"] if current]
        if len(active) != 1 or len(m["keys"]) < 2 or not (m["home_team_name"] and m["away_team_name"]):
            continue
        canonical, = active
        owned = {k for _, k, _ in m["keys"]}
        if _locator(canonical, m, m["match_date"]) not in owned:
            continue
        try:
            days = {date.fromisoformat(k.split(":", 2)[-1].split("|")[0]) for k in owned}
        except ValueError:
            continue
        if owned == {_locator(canonical, m, day) for day in days}:
            aliases[mid] = owned - {canonical}
            keys.update(dict.fromkeys(owned, mid))
    if not aliases:
        return {}

    # Every link of this owner must match an inactive date key. One unrelated
    # claim, including a manual decision or quarantine, holds the whole row.
    ids = sorted(aliases)
    linked = {}
    try:
        rows = conn.execute(
            """SELECT entity_id, provider_key, provider='open_matchday' AND rule='fixture_reschedule' AND quarantined_at IS NULL
               FROM ops.provider_links WHERE entity_type='match' AND entity_id=ANY(%s)
               ORDER BY entity_id,provider,provider_key""" + ("" if dry_run else " FOR UPDATE NOWAIT"), (ids,)
        ).fetchall()
    except LockNotAvailable as error:
        raise SourceError("SNAPSHOT_CHANGED", "fixture date links are being changed") from error
    for mid, key, approved in rows:
        if approved:
            linked.setdefault(mid, set()).add(key)
        else:
            aliases.pop(mid, None)

    # Reviews can block just the key, even when they name a different parent.
    for mid, key in conn.execute(
        """SELECT entity_id,CASE WHEN provider='open_matchday' THEN provider_key END
           FROM ops.identity_guard_blocks WHERE entity_type='match'
             AND (entity_id=ANY(%s) OR (provider='open_matchday' AND provider_key=ANY(%s)))
           UNION ALL SELECT NULL, provider_key FROM ops.identity_review
             WHERE entity_type='match' AND provider='open_matchday' AND provider_key=ANY(%s)
           UNION ALL SELECT NULL, provider_key FROM ops.identity_baseline_keys
             WHERE entity_type='match' AND provider='open_matchday' AND provider_key=ANY(%s)""",
        (ids, list(keys), list(keys), [k for dates in aliases.values() for k in dates])
    ):
        aliases.pop(mid, None)
        aliases.pop(keys.get(key), None)
    return {mid: dates for mid, dates in aliases.items() if linked.get(mid) == dates}


def retire_dates(conn, aliases, gone):
    pairs = [(mid, key) for mid in sorted(gone) for key in aliases.get(mid, ())]
    if not pairs:
        return
    ids, keys = zip(*pairs)
    if conn.execute(
        """DELETE FROM ops.provider_links p USING unnest(%s::integer[],%s::text[]) d(mid,key)
           WHERE p.entity_type='match' AND p.provider='open_matchday' AND p.rule='fixture_reschedule'
             AND p.quarantined_at IS NULL AND (p.entity_id,p.provider_key)=(d.mid,d.key)""",
        (list(ids), list(keys))
    ).rowcount != len(pairs):
        _conflict()
