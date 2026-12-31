"""Reconcile Transfermarkt observations when a player correction joins two histories."""

from collections import defaultdict

from psycopg import sql


# Episode identity matches the collector. A correction can change the end of an injury.
_TABLES = {
    "player_market_values": ("valued_at", ("valued_at",), ("value_eur", "team_id", "provider_club")),
    "player_injuries": ("id", ("start_date", "label"), ("kind", "end_date", "days", "matches_missed", "season_year")),
    "player_suspensions": (
        "id", ("start_date", "competition_code", "label"),
        ("end_date", "days", "matches_missed", "matches_possible", "competition_id", "season_year"),
    ),
}


def _combine(left, right):
    """as_of dates the listed facts. absent_since dates the first subsequent omission."""
    old, new = sorted((left, right), key=lambda row: row[0])
    as_of, absent, *facts = new
    if old[0] == as_of:
        for i, value in enumerate(old[2:]):
            if facts[i] is None:
                facts[i] = value
            elif value is not None and value != facts[i]:
                return None
    if (old[1] == as_of and absent is None) or (absent == old[0] and old[1] is None):
        return None  # The source provides no ordering for a listing and an omission on the same day.
    missing = min((day for day in (old[1], absent) if day is not None and day >= as_of), default=None)
    return (as_of, missing, *facts)


def reconcile_dated_history(cur, pairs, *, apply=False, lock=False):
    """Fold matching source rows before moving the rest. Hold every row of a disputed pair."""
    pairs = sorted(pairs)
    if not pairs:
        return {}
    players = sorted({pid for pair in pairs for pid in pair})
    conflicts = {}
    updates = []
    for table, (locator, keys, fields) in _TABLES.items():
        rows = defaultdict(lambda: defaultdict(list))
        query = sql.SQL("""SELECT player_id, {}, {}, as_of, absent_since, {}
                          FROM core.{} WHERE source='transfermarkt' AND player_id=ANY(%s)
                          ORDER BY player_id, {}""").format(
            sql.Identifier(locator), sql.SQL(", ").join(map(sql.Identifier, keys)),
            sql.SQL(", ").join(map(sql.Identifier, fields)), sql.Identifier(table), sql.Identifier(locator),
        )
        if lock or apply:
            query += sql.SQL(" FOR UPDATE")
        for player, row_id, *values in cur.execute(query, (players,)).fetchall():
            key = tuple(values[:len(keys)])
            if key[0] is not None:
                rows[player][key].append((row_id, tuple(values[len(keys):])))
        for pair in pairs:
            donor, target = pair
            for key in rows[donor].keys() & rows[target].keys():
                a, b = rows[donor][key], rows[target][key]
                if len(a) != 1 or len(b) != 1:
                    conflicts[pair] = table
                    break
                combined = _combine(a[0][1], b[0][1])
                if combined is None:
                    conflicts[pair] = table
                    break
                if apply:
                    updates.append((pair, table, a[0][0], b[0][0], combined, combined != b[0][1]))

    if updates:
        cur.execute("SET LOCAL vega.allow_history_delete = 'on'")
    for pair, table, old_id, kept_id, values, changed in updates:
        if pair in conflicts:
            continue
        donor, target = pair
        locator, _, fields = _TABLES[table]
        row = sql.SQL("core.{}").format(sql.Identifier(table))
        where = sql.SQL("WHERE player_id=%s AND source='transfermarkt' AND {}=%s").format(sql.Identifier(locator))
        if changed:
            assignments = sql.SQL(", ").join(
                sql.SQL("{}=%s").format(sql.Identifier(field)) for field in ("as_of", "absent_since", *fields)
            )
            cur.execute(sql.SQL("UPDATE {} SET {}, updated_at=now() {}").format(row, assignments, where),
                        (*values, target, kept_id))
        cur.execute(sql.SQL("DELETE FROM {} {}").format(row, where), (donor, old_id))
    return conflicts
