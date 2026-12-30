"""PitchAPI calendar results and earlier head-to-head meetings.

The day, sides, goals and any additional names must come from finished
PitchAPI observations. No Opta match-to-team lookup, canonical score or
current team spelling supplies a vote.
"""

from datetime import timedelta

from .native_identity import _identity_holds, seasons_played

HISTORY_DAYS = 540
PARENTS_PER_SEASON = 4096
CALENDAR_LIMIT = 32_768
_CHUNK = 256

# The calendar index (season_id, match_date, id) bounds the parent sample.
# H2H is usually collected before the parent game and may survive an Opta
# takeover of the summary. Only explicit PitchAPI family provenance qualifies.
PARENT_SQL = """
    SELECT m.id, p.provider_key, o.provider_key
    FROM core.matches m
    JOIN ops.family_state f ON f.match_id=m.id AND f.family='h2h' AND f.status='ok'
    JOIN ops.family_provenance fp ON fp.match_id=m.id AND fp.family='h2h' AND fp.provider='pitchapi'
    JOIN core.provider_ids p ON p.entity_type='match' AND p.entity_id=m.id
        AND p.provider='pitchapi' AND p.is_current
    LEFT JOIN core.provider_ids o ON o.entity_type='match' AND o.entity_id=m.id
        AND o.provider='opta' AND o.is_current
    WHERE m.season_id=%s::smallint AND m.match_date BETWEEN %s AND %s
      AND NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id)
    ORDER BY m.match_date DESC,m.id DESC LIMIT %s
"""

MEETING_SQL = """
    SELECT (h.kickoff_at AT TIME ZONE 'UTC')::date, h.home_team_id, h.away_team_id,
           h.home_score, h.away_score
    FROM core.match_h2h_meetings h
    WHERE h.season_id=%s::smallint AND h.match_id=ANY(%s::integer[]) AND h.finished
      AND (h.kickoff_at AT TIME ZONE 'UTC')::date BETWEEN %s AND %s
      AND h.home_team_id<>h.away_team_id AND h.home_score>=0 AND h.away_score>=0
"""

SIDE_SQL = """
    SELECT t.id,p.provider_key
    FROM core.teams t
    JOIN core.provider_ids p ON p.entity_type='team' AND p.entity_id=t.id
        AND p.provider='pitchapi' AND p.is_current
    WHERE t.id=ANY(%s::int[]) AND t.merged_into IS NULL AND t.is_national IS NOT TRUE
      AND NOT EXISTS (SELECT 1 FROM ops.provider_links l WHERE l.entity_type='team'
                      AND l.entity_id=t.id AND l.rule='reep_bridge')
      AND NOT EXISTS (SELECT 1 FROM ops.reep_links r WHERE r.entity_type='team' AND r.entity_id=t.id)
"""


# The collector stores the UTC fixture date separately from the receipt
# timestamp. Restrict reads to whole days, ordered by the partial day index.
CALENDAR_SQL = """
    SELECT match_date, match_key, home_key, away_key, home_score, away_score, home_name, away_name
    FROM ops.independent_fixture_results
    WHERE status='finished' AND match_date BETWEEN %s AND %s
    ORDER BY match_date DESC, match_key DESC LIMIT %s
"""

# Resolve only the bounded keys in the provider response. The parent match
# proves that its key is live, never which teams played or what they scored.
CALENDAR_KEYS_SQL = """
    SELECT raw.match_key, m.id, o.provider_key, h.entity_id, a.entity_id
    FROM unnest(%s::text[], %s::text[], %s::text[]) raw(match_key,home_key,away_key)
    JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='pitchapi'
        AND p.provider_key=raw.match_key AND p.is_current
    JOIN core.matches m ON m.id=p.entity_id
    LEFT JOIN core.provider_ids o ON o.entity_type='match' AND o.provider='opta'
        AND o.entity_id=m.id AND o.is_current
    LEFT JOIN core.provider_ids h ON h.entity_type='team' AND h.provider='pitchapi'
        AND h.provider_key=raw.home_key AND h.is_current
    LEFT JOIN core.provider_ids a ON a.entity_type='team' AND a.provider='pitchapi'
        AND a.provider_key=raw.away_key AND a.is_current
    WHERE NOT EXISTS (SELECT 1 FROM core.match_redirects r WHERE r.old_match_id=m.id)
"""


def _chunks(items):
    for pos in range(0, len(items), _CHUNK):
        yield items[pos:pos + _CHUNK]


def _calendar(conn, start, end, matches, counts):
    """Keep the original H2H fallback available during migration rollout."""
    counts["calendar_available"] = conn.execute(
        "SELECT to_regclass('ops.independent_fixture_results') IS NOT NULL"
    ).fetchone()[0]
    if not counts["calendar_available"]:
        return
    records = conn.execute(CALENDAR_SQL, (start, end, CALENDAR_LIMIT + 1)).fetchall()
    if len(records) > CALENDAR_LIMIT:
        # Never cut through a day's conflicting reports at the row limit.
        counts["calendar_truncated"] = True
        boundary = records[-1][0]
        records = [r for r in records if r[0] > boundary]
    counts["calendar_rows"] = len(records)
    for group in _chunks(records):
        keys = tuple(map(list, zip(*(r[1:4] for r in group))))
        owners = {key: (mid, opta, home, away)
                  for key, mid, opta, home, away in conn.execute(CALENDAR_KEYS_SQL, keys)}
        for day, pitch, home_key, away_key, hs, vs, home_name, away_name in group:
            if pitch not in owners:
                counts["calendar_unbound_matches"] += 1
                continue
            mid, opta, home, away = owners[pitch]
            if matches.blocked(opta, mid) or ("pitchapi", pitch) in matches.provider_keys:
                counts["calendar_held_matches"] += 1
                continue
            if not home or not away or home == away:
                counts["calendar_untrusted_sides"] += 1
                continue
            yield (day, home, away, hs, vs), (home_key, away_key, home_name, away_name)


def meeting_key(day, home, away):
    return day, min(home, away), max(home, away)


def add_result(results, row):
    """Keep one exact result or a permanent veto, regardless of report order."""
    key = meeting_key(*row[:3])
    results[key] = row if results.get(key, row) == row else None


def confirmed_schedule(conn, end, *, spellings, metrics=None, direct=(), vote_days=()):
    """Settle all independent reports before using a result or its calendar spellings."""
    from .reconcile import direct_pitch_results

    results = {}
    aliases = {}
    for row in direct:
        add_result(results, row)
    for row in historical_schedule(conn, end, metrics=metrics, spellings=spellings,
                                   disputes=results, names_by_result=aliases):
        add_result(results, row)
    # A name can come from a different day than the deciding fixtures.
    # Check those days too, without turning unrelated direct matches into votes.
    days = set(vote_days) | {row[0] for row in aliases}
    if days:
        held = _identity_holds(conn, "match")
        for season in sorted({s for day in days for s in (day.year - 1, day.year) if s >= 2021}):
            selected = {day for day in days if day.year in (season, season + 1)}
            for _, day, home, away, hs, vs in direct_pitch_results(conn, season, days=selected, holds=held):
                if day in vote_days or meeting_key(day, home, away) in results:
                    add_result(results, (day, home, away, hs, vs))
    allowed = [r for r in results.values() if r is not None]
    named = set()
    for row in allowed:
        for tid, name in aliases.get(row, ()):
            if name:
                spellings.setdefault(tid, set()).add(name)
                named.add(tid)
    if metrics is not None:
        metrics.update(schedule_conflicts=len(results) - len(allowed), independent_results=len(allowed),
                       calendar_named_clubs=len(named))
    return allowed


def historical_schedule(conn, end, *, metrics=None, spellings=None, disputes=None, names_by_result=None):
    """Return one uncontroversial (UTC day, home, away, home goals, away goals) per pair.

    Consumers count distinct anchored opponents, never meetings. A second
    copy of a result cannot break a tie or override a contradictory score.
    """
    start = end - timedelta(days=HISTORY_DAYS - 1)
    matches = _identity_holds(conn, "match")
    counts = dict(h2h_parents=0, h2h_held_parents=0, h2h_rows=0, h2h_duplicates=0,
                  h2h_conflicts=0, h2h_untrusted_sides=0, h2h_eligible=0,
                  calendar_rows=0, calendar_truncated=False, calendar_unbound_matches=0,
                  calendar_held_matches=0, calendar_untrusted_sides=0, calendar_duplicates=0,
                  calendar_conflicts=0, calendar_eligible=0, calendar_named_clubs=0)
    pairs, sides = {}, set()
    for season in reversed(seasons_played(start, end)):
        parents = []
        for mid, pitch, opta in conn.execute(PARENT_SQL, (season, start, end, PARENTS_PER_SEASON)):
            if matches.blocked(opta, mid) or ("pitchapi", pitch) in matches.provider_keys:
                counts["h2h_held_parents"] += 1
                continue
            parents.append(mid)
        counts["h2h_parents"] += len(parents)
        for group in _chunks(parents):
            for row in conn.execute(MEETING_SQL, (season, group, start, end)):
                day, home, away, _, _ = row
                counts["h2h_rows"] += 1
                key = meeting_key(day, home, away)
                if key not in pairs:
                    pairs[key] = row
                    sides.update((home,away))
                elif pairs[key] == row:
                    counts["h2h_duplicates"] += 1
                elif pairs[key] is not None:
                    counts["h2h_conflicts"] += 1
                    pairs[key] = None

    calendar = list(_calendar(conn, start, end, matches, counts))
    for row, _ in calendar:
        sides.update(row[1:3])
    trusted = {}
    if sides:
        teams = _identity_holds(conn, "team")
        # Only consult the Opta deny list. The positive candidate set must
        # remain independent of which Agonetic team has the masked Opta key.
        withheld = set(teams.blocked_entities)
        for keys in _chunks(sorted(teams.blocked_keys)):
            withheld.update(tid for tid, in conn.execute("""
                SELECT entity_id FROM core.provider_ids WHERE entity_type='team'
                    AND provider='opta' AND is_current AND provider_key=ANY(%s::text[])
            """, (keys,)))
        for group in _chunks(sorted(sides)):
            for tid, pitch in conn.execute(SIDE_SQL, (group,)):
                if tid not in withheld and ("pitchapi", pitch) not in teams.provider_keys:
                    trusted[tid] = pitch
    h2h = {row for row in pairs.values() if row and row[1] in trusted and row[2] in trusted}
    counts["h2h_untrusted_sides"] = len(pairs) - counts["h2h_conflicts"] - len(h2h)
    aliases = {}
    for row, (home_key, away_key, home_name, away_name) in calendar:
        day, home, away, _, _ = row
        if trusted.get(home) != home_key or trusted.get(away) != away_key:
            counts["calendar_untrusted_sides"] += 1
            continue
        key = meeting_key(day, home, away)
        if key in pairs and pairs[key] != row:
            if pairs[key] is not None:
                counts["calendar_conflicts"] += 1
            pairs[key] = None
            continue
        if key in pairs:
            counts["calendar_duplicates"] += 1
        pairs[key] = row
        aliases.setdefault(row, set()).update(((home, home_name.strip()), (away, away_name.strip())))

    # Defer every name until the full schedule is known. A contradicted
    # result cannot lend its spelling to a different successful proposal.
    rows = tuple(row for row in pairs.values() if row and row[1] in trusted and row[2] in trusted)
    if disputes is not None:
        for key, row in pairs.items():
            if row is None:
                disputes[key] = None
    named = set()
    for row in rows:
        counts["h2h_eligible"] += int(row in h2h)
        if row not in aliases:
            continue
        counts["calendar_eligible"] += 1
        if names_by_result is not None:
            names_by_result[row] = aliases[row]
            continue
        for tid, name in aliases[row]:
            if name:
                named.add(tid)
                if spellings is not None:
                    spellings.setdefault(tid, set()).add(name)
    counts["calendar_named_clubs"] = len(named)
    if metrics is not None:
        metrics.update(counts)
    return rows
