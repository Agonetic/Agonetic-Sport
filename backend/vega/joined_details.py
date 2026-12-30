"""Preserve independent evidence through later imports of a joined match.

Both importers replace whole families. Their event identifiers and row
numbers belong to different sources. Use a unique observation in both
copies, under the parent lock. A new measurement always supersedes the
old one. Never reinstate a withdrawn shot, player or goal.
"""

from collections import Counter, defaultdict

from psycopg import sql


_FIELDS = {
    "shots": ("minute_added", "period", "second", "keeper_id", "x", "y", "xg", "xgot", "is_on_target",
              "goal_crossed_y", "goal_crossed_z", "is_inside_box", "situation", "body_part",
              "is_blocked", "blocked_x", "blocked_y", "is_saved_off_line"),
    "match_events": ("minute_added", "period", "source_minute"),
}


def _key(table, row):
    kind = "outcome" if table == "shots" else "event_type"
    return tuple(row.get(col) for col in ("match_id", "team_id", "player_id", "minute", kind))


def previous(conn, table, pairs):
    """Read only redirected matches that both feeds still name, by season."""
    if table not in _FIELDS or not pairs:
        return {}
    joined = {mid for mid, in conn.execute(
        """SELECT DISTINCT r.match_id FROM core.match_redirects r
           WHERE r.match_id=ANY(%s)
             AND EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match'
                         AND p.entity_id=r.match_id AND p.provider='opta' AND p.is_current)
             AND EXISTS (SELECT 1 FROM core.provider_ids p WHERE p.entity_type='match'
                         AND p.entity_id=r.match_id AND p.provider='pitchapi' AND p.is_current)""",
        (sorted({mid for _, mid in pairs}),)).fetchall()}
    by_season = defaultdict(list)
    for sid, mid in pairs:
        if mid in joined:
            by_season[sid].append(mid)
    fields = (*_FIELDS[table], "is_own_goal")
    if table == "match_events":
        fields += ("related_player_id", "is_penalty")
    else:
        fields += ("provider_shot_key",)
    query = sql.SQL("""SELECT match_id, team_id, player_id, minute, {kind}, {details} FROM core.{table}
                       WHERE season_id=%s AND match_id=ANY(%s) ORDER BY match_id, {number} FOR UPDATE""").format(
        table=sql.Identifier(table),
        kind=sql.Identifier("outcome" if table == "shots" else "event_type"),
        number=sql.Identifier("shot_no" if table == "shots" else "seq"),
        details=sql.SQL(", ").join(map(sql.Identifier, fields)))
    known = {}
    for sid, mids in sorted(by_season.items()):
        for row in conn.execute(query, (sid, sorted(mids))).fetchall():
            key = row[:5]
            if None not in key:
                known[key] = dict(zip(fields, row[5:])) if key not in known else None
    return known


def enrich(table, known, rows, *, rejects_joined_shot=None):
    """Fill omitted details only for a unique match. Never use a name or the clock alone."""
    keys = [_key(table, row) for row in rows]
    counts = Counter(keys)
    for key, row in zip(keys, rows):
        old = known.get(key)
        if not old or counts[key] != 1:
            continue
        if any(old.get(col) is not None and row.get(col) is not None and old[col] != row[col]
               for col in ("period", "minute_added", "second", "is_own_goal", "related_player_id", "is_penalty")):
            continue
        if table == "shots":
            prior, current = old.get("provider_shot_key"), row.get("provider_shot_key")
            # Only compare Opta IDs and coordinates within their own feed.
            if str(prior).isdigit() and str(current).isdigit() and (
                    prior != current or any(old[c] is not None and row.get(c) is not None
                                            and abs(old[c] - row[c]) > 0.00011 for c in ("x", "y"))):
                continue
            # An explicit rejection by the raw action or the historical review
            # is different from a feed that never supplied the period.
            if row.get("period") is None and rejects_joined_shot and rejects_joined_shot(row, old):
                continue
        for col in _FIELDS[table]:
            if old[col] is not None and row.get(col) is None:
                row[col] = old[col]


def supplement(conn, table, columns, rows, *, rejects_joined_shot=None):
    """Adapt the fixed-column batches the file loaders use. Leave ordinary files untouched."""
    known = previous(conn, table, {r[:2] for r in rows})
    if not known:
        return columns, rows
    selected = {key[0] for key in known}
    enriched = {i: dict(zip(columns, row)) for i, row in enumerate(rows) if row[1] in selected}
    enrich(table, known, enriched.values(), rejects_joined_shot=rejects_joined_shot)
    extra = [c for c in _FIELDS[table] if c not in columns and any(c in row for row in enriched.values())]
    fields = [*columns, *extra]
    empty = (None,) * len(extra)
    return fields, [tuple(enriched[i].get(c) for c in fields) if i in enriched else row + empty for i, row in enumerate(rows)]
