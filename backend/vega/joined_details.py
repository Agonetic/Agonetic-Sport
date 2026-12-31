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


def _compatible_point(old, row, axes):
    # When each supplier has just one different axis, there is no observed
    # position. If the two agree on one axis, it is safe to add the other.
    left = {col for col in axes if old.get(col) is not None}
    right = {col for col in axes if row.get(col) is not None}
    return not left or not right or (not left.isdisjoint(right) and all(
        abs(old[col] - row[col]) <= 0.00011 for col in left & right
    ))


def _same_shot(old, row):
    prior, current = old.get("provider_shot_key"), row.get("provider_shot_key")
    if prior and current and prior != current and (
        (str(prior).isdigit() and str(current).isdigit())
        or (str(prior).startswith("s_") and str(current).startswith("s_"))
    ):
        return False
    return all(_compatible_point(old, row, axes) for axes in (
        ("x", "y"), ("blocked_x", "blocked_y"), ("goal_crossed_y", "goal_crossed_z")
    ))


def _reused_ids(values):
    counts = Counter((mid, key) for mid, key in values if key)
    return {entry for entry, count in counts.items() if count > 1}


def joined_matches(conn, table, mids):
    """Only matches where multiple providers can contribute this family."""
    if not mids:
        return set()
    return {mid for mid, in conn.execute(
        """SELECT DISTINCT p.entity_id FROM core.provider_ids p
           WHERE p.entity_type='match' AND p.provider='opta' AND p.is_current AND p.entity_id=ANY(%s)
             AND EXISTS (SELECT 1 FROM core.provider_ids k WHERE k.entity_type='match'
                         AND k.entity_id=p.entity_id AND k.provider='pitchapi' AND k.is_current
                         AND (EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.match_id=p.entity_id)
                              OR EXISTS (SELECT 1 FROM ops.match_observations o WHERE o.match_id=p.entity_id
                                  AND o.provider='pitchapi' AND o.provider_key=k.provider_key
                                  AND o.family=%s AND o.good_at IS NOT NULL)))""",
        (sorted(mids), "shots" if table == "shots" else "events")).fetchall()}


def previous(conn, table, pairs, *, lock=True):
    """Joined matches, including later links with a verified weekly observation."""
    if table not in _FIELDS or not pairs:
        return {}
    joined = joined_matches(conn, table, {mid for _, mid in pairs})
    by_season = defaultdict(list)
    for sid, mid in pairs:
        if mid in joined:
            by_season[sid].append(mid)
    fields = (*_FIELDS[table], "is_own_goal")
    if table == "match_events":
        fields += ("related_player_id", "is_penalty", "score_home", "score_away")
    else:
        fields += ("provider_shot_key",)
    query = sql.SQL("""SELECT match_id, team_id, player_id, minute, {kind}, {details} FROM core.{table}
                       WHERE season_id=%s AND match_id=ANY(%s) ORDER BY match_id, {number}{lock}""").format(
        lock=sql.SQL(" FOR UPDATE" if lock else ""),
        table=sql.Identifier(table),
        kind=sql.Identifier("outcome" if table == "shots" else "event_type"),
        number=sql.Identifier("shot_no" if table == "shots" else "seq"),
        details=sql.SQL(", ").join(map(sql.Identifier, fields)))
    known = {}
    for sid, mids in sorted(by_season.items()):
        rows = conn.execute(query, (sid, sorted(mids))).fetchall()
        if table == "shots":
            at = 5 + fields.index("provider_shot_key")
            reused = _reused_ids((r[0], r[at]) for r in rows)
        for row in rows:
            key = row[:5]
            if None not in key or (table == "shots" and key[2] is None and key.count(None) == 1):
                ambiguous = key in known or (table == "shots" and (row[0], row[at]) in reused)
                known[key] = None if ambiguous else dict(zip(fields, row[5:]))
    return known


def _restore_goal_scores(conn, rows, candidates):
    """Keep a reported running score only when the new sequence and final agree."""
    goals = defaultdict(list)
    for row in rows:
        if row.get("event_type") == "goal" and row.get("period") != "penalties":
            goals[row["match_id"]].append(row)
    for mid, home, away, hs, aws in conn.execute(
        "SELECT id, home_team_id, away_team_id, home_score, away_score FROM core.matches WHERE id=ANY(%s)",
        (sorted(candidates),),
    ):
        sides = Counter(row.get("team_id") for row in goals[mid])
        if sides.keys() - {home, away} or (sides[home], sides[away]) != (hs, aws):
            continue
        tally = Counter()
        for row in sorted(goals[mid], key=lambda r: r["seq"]):
            tally[row["team_id"]] += 1
            score = candidates[mid].get(row["seq"])
            if score == (tally[home], tally[away]):
                row["score_home"], row["score_away"] = score


def enrich(conn, table, known, rows, *, rejects_joined_shot=None):
    """Fill omitted details only for a unique match. Never use a name or the clock alone."""
    keys = [_key(table, row) for row in rows]
    counts = Counter(keys)
    scores = defaultdict(dict)
    if table == "shots":
        reused = _reused_ids((r["match_id"], r.get("provider_shot_key")) for r in rows)
    for key, row in zip(keys, rows):
        old = known.get(key)
        if table == "shots" and key not in known and key[4] == "goal" and None not in key:
            # Both feeds can round a named goal to adjacent minutes. Neither
            # side may have another candidate in that window.
            adjacent = [(*key[:3], key[3] + offset, "goal") for offset in (-1, 1)]
            matches = [k for k in adjacent if k in known]
            if len(matches) == 1 and sum(counts[(*key[:3], matches[0][3] + d, "goal")] for d in (-1, 0, 1)) == 1:
                old = known[matches[0]]
        if not old or counts[key] != 1:
            continue
        if any(old.get(col) is not None and row.get(col) is not None and old[col] != row[col]
               for col in ("period", "minute_added", "second", "is_own_goal", "related_player_id", "is_penalty")):
            continue
        if table == "shots":
            if key[2] is None and any(r.get(c) is None for r in (old, row) for c in ("x", "y")):
                continue
            if (row["match_id"], row.get("provider_shot_key")) in reused or not _same_shot(old, row):
                continue
            # An explicit rejection by the raw action or the historical review
            # is different from a feed that never supplied the period.
            if rejects_joined_shot and rejects_joined_shot(row, old):
                continue
        elif row.get("event_type") == "goal" and all(
            old[c] is not None and row.get(c) is None for c in ("score_home", "score_away")
        ):
            scores[row["match_id"]][row["seq"]] = (old["score_home"], old["score_away"])
        for col in _FIELDS[table]:
            if col in ("blocked_x", "blocked_y") and row.get("is_blocked") is False:
                continue
            if old[col] is not None and row.get(col) is None:
                row[col] = old[col]
    if scores:
        _restore_goal_scores(conn, rows, scores)


def supplement(conn, table, columns, rows, *, rejects_joined_shot=None, lock=True):
    """Adapt the fixed-column batches the file loaders use. Leave ordinary files untouched."""
    known = previous(conn, table, {r[:2] for r in rows}, lock=lock)
    if not known:
        return columns, rows
    selected = {key[0] for key in known}
    enriched = {i: dict(zip(columns, row)) for i, row in enumerate(rows) if row[1] in selected}
    enrich(conn, table, known, enriched.values(), rejects_joined_shot=rejects_joined_shot)
    available = _FIELDS[table] + (("score_home", "score_away") if table == "match_events" else ())
    extra = [c for c in available if c not in columns and any(c in row for row in enriched.values())]
    fields = [*columns, *extra]
    empty = (None,) * len(extra)
    return fields, [tuple(enriched[i].get(c) for c in fields) if i in enriched else row + empty for i, row in enumerate(rows)]


def fill_verified(store, mid, sid, family, batch, clubs):
    """Fill holes in the same list only, under the parent lock.

    The providers' row numbers and shot ids have different meanings. Check
    cardinality and both directions before importing a detail. No new event,
    shot or player can be created through this path.
    """
    from .store import StoreError

    if family == "lineups":
        table, number = "lineup_players", "player_id"
        fields = ("pitch_x", "pitch_y", "shirt_number", "position_id")
        if any(side.invalid for side in batch.lineup_evidence.values()):
            return False, 1

        def identity(row):
            return row.get("team_id"), row.get("player_id"), row.get("is_starter")
    else:
        table, number = ("shots", "shot_no") if family == "shots" else ("match_events", "seq")
        fields = _FIELDS[table]

        def identity(row):
            return _key(table, row)[1:]

    incoming = batch.rows.get("core." + table, [])
    db = store.conn
    cur = db.execute(
        sql.SQL("SELECT * FROM core.{} WHERE season_id=%s AND match_id=%s FOR UPDATE").format(sql.Identifier(table)),
        (sid, mid),
    )
    names = [col.name for col in cur.description]
    before = [dict(zip(names, row)) for row in cur]
    if not incoming or len(before) != len(incoming):
        return False, 1
    try:
        # Never create a key, or guess a player's identity from a name.
        source = [store._row(r) for r in incoming]
    except StoreError:
        return False, 1
    published = {identity(r): r for r in before}
    if (
        len(published) != len(before)
        or set(map(identity, source)) != published.keys()
        or any(None in key or key[0] not in clubs for key in published)
    ):
        return False, 1
    if table == "shots":
        from .panna.halves import KeptHalves

        if any(_reused_ids((mid, r.get("provider_shot_key")) for r in rows) for rows in (before, source)):
            return False, 1
        # The published list carries the Opta action keys. Consult the same
        # independent evidence as a file replay, in this direction as well.
        evidence = KeptHalves(db, [(sid, mid)], table)
    changes = []
    for row in source:
        target = published[identity(row)]
        if table == "shots" and (not _same_shot(target, row) or evidence.rejects_joined_shot(target, row)):
            return False, 1
        if table == "lineup_players" and not _compatible_point(target, row, ("pitch_x", "pitch_y")):
            return False, 1
        if any(
            target.get(c) is not None and row.get(c) is not None and target[c] != row[c]
            for c in ("is_own_goal", "is_penalty", "related_player_id", "period", "minute_added", "second")
        ):
            return False, 1
        patch = {
            name: row[name] for name in fields if name in names and row.get(name) is not None and target[name] is None
        }
        limits = {"x": 105, "blocked_x": 105, "y": 68, "blocked_y": 68, "pitch_x": 1, "pitch_y": 1}
        if any(not 0 <= value <= limits[key] for key, value in patch.items() if key in limits):
            return False, 1
        if any(not 0 <= value <= 1 for key, value in patch.items() if key in {"xg", "xgot"}):
            return False, 1
        if patch:
            changes.append((target[number], patch))
    for locator, patch in changes:
        setters = sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(col)) for col in patch)
        db.execute(
            sql.SQL("UPDATE core.{} SET {},updated_at=now() WHERE season_id=%s AND match_id=%s AND {}=%s").format(
                sql.Identifier(table), setters, sql.Identifier(number)
            ),
            (*patch.values(), sid, mid, locator),
        )
    return bool(changes), 0


def preserve_played_lists(conn, family, rows, touched):
    """Check a new Opta file before transferring a published list's ownership.

    Both loaders hold the match lock here. Never infer the final result
    from a shoot-out or a partial list. The scoring team for own goals in
    the shot feed can still be awaiting independent event evidence.
    """
    if not rows:
        return rows
    grouped = defaultdict(list)
    for row in rows:
        grouped[row[0]].append(row)
    events = family == "events"
    table = "match_events" if events else "shots"
    period, kind, own = (6, 4, 9) if events else (5, 15, 19)
    held = set()
    for sid, entries in grouped.items():
        by_match = defaultdict(list)
        for row in entries:
            by_match[row[1]].append(row)
        shared = conn.execute(
            sql.SQL("""
            SELECT m.id, m.home_team_id, m.away_team_id, m.home_score, m.away_score, old.n, old.goals
            FROM core.matches m
            JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='pitchapi'
                AND p.entity_id=m.id AND p.is_current
            CROSS JOIN LATERAL (
                SELECT count(*) AS n,
                       count(*) FILTER (WHERE a.{}='goal' AND a.period IS DISTINCT FROM 'penalties') AS goals
                FROM core.{} a WHERE a.season_id=%s AND a.match_id=m.id
            ) old
            LEFT JOIN core.match_coverage c ON c.match_id=m.id AND c.season_id=m.season_id
            WHERE m.id=ANY(%s) AND m.season_id=%s AND m.status='finished' AND old.n>0
              -- Unconfirmed staging rows can be stale. Protect the published family, a
              -- recorded owner, and scoring evidence even before coverage catches up.
              AND (c.{}='ok' OR old.goals=m.home_score+m.away_score OR EXISTS (
                  SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id AND f.family=%s
              ))
        """).format(sql.Identifier("event_type" if events else "outcome"), sql.Identifier(table), sql.Identifier(family)),
            (sid, sorted(by_match), sid, family),
        )
        for mid, home, away, hs, aws, previous_count, previous_goals in shared:
            incoming = by_match[mid]
            if len(incoming) < previous_count or any(r[3] not in (home, away) for r in incoming):
                held.add(mid)
                continue
            if hs is None or aws is None:
                continue
            goals = [r for r in incoming if r[kind] == "goal" and r[period] != "penalties"]
            # A report with just cards or non-scoring shots cannot prove
            # the score. Do not freeze those rows when neither list carries
            # a goal: a correction can invalidate a previously inferred half.
            if not goals and not previous_goals:
                continue
            tally = Counter(r[3] for r in goals)
            if len(goals) != hs + aws or (
                (events or not any(r[own] for r in goals)) and (tally[home], tally[away]) != (hs, aws)
            ):
                held.add(mid)
    if not held:
        return rows
    # Keep both the previous fingerprint and its successful read date.
    conn.execute(
        """INSERT INTO ops.match_observations AS o
            (match_id,provider,family,provider_key,checked_at,outcome)
        SELECT p.entity_id,'opta',%s,p.provider_key,now(),'conflict'
        FROM core.provider_ids p WHERE p.entity_type='match' AND p.provider='opta'
          AND p.entity_id=ANY(%s) AND p.is_current
        ON CONFLICT(match_id,provider,family) DO UPDATE SET
          checked_at=excluded.checked_at,outcome=excluded.outcome""",
        (family, sorted(held)),
    )
    touched.difference_update((mid, sid) for mid, sid in list(touched) if mid in held)
    return [r for r in rows if r[1] not in held]
