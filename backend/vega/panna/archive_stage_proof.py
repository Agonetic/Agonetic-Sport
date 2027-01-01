"""Common evidence for reviewed archive results. No writing or score decisions here."""

from collections import Counter, defaultdict
from hashlib import sha256
from typing import NamedTuple

from . import archive_sides as sides
from .archive_beneficiaries import _RETIRED
from .archive_club_proof import _DEPENDENTS, _OTHER
from .archive_decisions import _CONTEXT
from .archive_regulation import _BY_ID


class Patch(NamedTuple):
    mid: int
    season: int
    key: str
    phases: tuple
    revision: int
    before: tuple
    final: tuple


_VERSIONS = """
SELECT m.id,m.xmin::text,cs.xmin::text,r.xmin::text
FROM core.matches m JOIN core.competition_seasons cs ON cs.id=m.competition_season_id
LEFT JOIN core.rounds r ON r.id=m.round_id AND r.competition_season_id=cs.id
WHERE m.id=ANY(%s::int[]) ORDER BY m.id
"""


def _goals(sheet, goals, clubs):
    """Match the sealed chronology, including the scorer spelling and the complete clock."""
    if len(goals) != len(sheet.lines):
        return False
    previous = (0, 0)
    observed = []
    for pos, event in enumerate(goals):
        seq, raw, minute, added, name, h, a, team, foreign, _ = event
        if foreign or not name or pos != seq or None in (h, a) or team not in clubs:
            return False
        if (h - previous[0], a - previous[1]) != ((1, 0) if team == clubs[0] else (0, 1)):
            return False
        previous = h, a
        # The archive side reader excludes non-goal types, other periods,
        # linked players, disputed scores, own-goal and penalty annotations.
        observed.append([seq, raw, minute, added, h, a, team, None, "goal", None,
                         sha256(name.encode()).hexdigest(), False, False, None, None])
    return sides._digest(observed) == sheet.events


def _check(row, sheet, context, goals, bindings, retired, propose):
    # All ordinary stage repairs require a real last goal.
    return _check_total(row, sheet, context, goals, bindings, retired, propose,
                        total=goals[-1][5:7] if goals else None)


def _check_total(row, sheet, context, goals, bindings, retired, propose, *, total):
    """Verify the complete sealed preimage against an independently established total."""
    mid, rev, sid, _, key, h, a = row[:7]
    if (not sheet or mid != sheet.mid or rev not in (sheet.revision, sheet.revision + 1)
            or not h or not a or h == a or not context or context[-1] or row[-1]):
        return "fixture"
    if sheet.retirement and (*sheet.retirement, sid) not in retired:
        return "retirement"
    if [bindings.get(sides._alias(context[0], name)) for name in row[15:17]] != [h, a]:
        return "identity"
    if not _goals(sheet, goals, (h, a)):
        return "events"
    patch = propose(row, sheet, goals)
    if not patch or patch.final != total:
        return "score"
    known = rev == sheet.revision + 1
    if row[9:11] + row[19:23] != (patch.phases if known else (None,) * 6):
        return "phases"
    if row[17:19] != (patch.final if known else patch.before):
        return "total"
    # Restore just the allowed changes in memory. All other fields, including
    # the old decision flag, the edition, position and both ids, must agree.
    original = list(row)
    original[1] = sheet.revision
    original[9:11] = (None, None)
    original[17:19] = patch.before
    original[19:23] = (None,) * 4
    # _CONTEXT rejects neutrality, notes, merged owners and other claims.
    evidence = [*context[:3], None, None, False, None, None]
    if sides._digest([original, evidence]) != sheet.header:
        return "header"
    return "known" if known else patch


# Supplement the shared archive checks for modern ownership and derived scores.
_CLAIMS = """
SELECT m.id FROM core.matches m
JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
WHERE m.id=ANY(%s::int[]) AND (
       m.computed_extra_time IS NOT NULL OR m.kickoff_at IS NOT NULL
       OR m.referee_id IS NOT NULL OR m.venue_id IS NOT NULL OR cs.cup_key IS NOT NULL
       OR EXISTS (SELECT 1 FROM ops.identity_blocked_entities b WHERE b.entity_type='match' AND b.entity_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.archive_removals a WHERE a.kind='match'
                  AND (a.id=m.id OR (a.season_id=m.season_id AND a.archive_key=m.archive_key)))
       OR EXISTS (SELECT 1 FROM ops.match_observations a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.stat_observations a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.match_reports a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.provider_games a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.match_highlights a WHERE a.match_id=m.id))
"""
_ACTIONS = """
SELECT match_id FROM core.match_actions WHERE season_id=%(sid)s::smallint AND match_id=ANY(%(mids)s::int[])
UNION ALL
SELECT match_id FROM ops.match_report_actions WHERE season_id=%(sid)s::smallint AND match_id=ANY(%(mids)s::int[])
UNION ALL
SELECT match_id FROM core.match_goal_reports WHERE season_id=%(sid)s::smallint AND match_id=ANY(%(mids)s::int[])
UNION ALL
SELECT match_id FROM ops.opta_goal_figures WHERE season_id=%(sid)s::smallint AND match_id=ANY(%(mids)s::int[])
"""


def _registered(conn, rows, reviewed, lock):
    """A provider reference on its own is neither a result nor a clock.

    Permit only the sealed fixture and both clubs in their original order.
    No other binding (even inactive), modern report or statistic may coexist.
    The command never writes an identity or reads provider playing minutes.
    """
    from .archive_goal_pairs import _EXTRA
    from .reviewed_own_goals import confirmed_owners

    linked = {r[0]: r for r in rows if r[4] in reviewed}
    if not linked:
        return {}, []
    ids = sorted(linked)
    held = {mid for mid, in conn.execute(_CLAIMS, (ids,))}
    for sid in sorted({r[2] for r in linked.values()}):
        params = dict(sid=sid, mids=[mid for mid in ids if linked[mid][2] == sid])
        for check in (_DEPENDENTS, _EXTRA, _ACTIONS):
            held.update(mid for mid, in conn.execute(check, params))
    expected = {}
    for mid, row in linked.items():
        match, home, away = reviewed[row[4]]
        expected[mid] = {("match", match): mid, ("team", home): row[5], ("team", away): row[6]}
    keys = sorted(set().union(*(set(d) for d in expected.values())))
    actual = confirmed_owners(conn, keys, provider="fbref")
    # Lock both club and match rows. A new approval must bind the physical
    # versions, even for an identical rewrite of a match key.
    receipts = conn.execute("""
        SELECT p.entity_type::text,p.provider::text,p.provider_key,p.entity_id,p.is_current,p.xmin::text,
               b.entity_id,b.is_current,b.withheld,b.redirected,b.xmin::text
        FROM core.provider_ids p LEFT JOIN ops.identity_baseline_keys b USING(entity_type,provider,provider_key)
        WHERE (p.entity_type='match' AND p.entity_id=ANY(%s::integer[]))
           OR (p.entity_type='team' AND p.provider='fbref' AND p.entity_id=ANY(%s::integer[]))
        ORDER BY p.entity_type,p.entity_id,p.provider,p.provider_key""" + (" FOR SHARE OF p" if lock else ""),
        (ids, sorted({team for r in linked.values() for team in r[5:7]}))).fetchall()
    seen = defaultdict(list)
    for kind, provider, key, owner, live, _, original, active, withheld, redirected, _ in receipts:
        valid = (provider == "fbref" and live and active and original == owner and not withheld
                 and not redirected and actual.get((kind, key)) == owner)
        seen[kind, owner].append(key if valid else None)
    allowed = {mid: mid not in held and len(group) == 3 and
               all(seen[kind, owner] == [key] for (kind, key), owner in group.items())
               for mid, group in expected.items()}
    return allowed, receipts


def plan(conn, *, lock, book, proof, propose, check=_check, reordered=()):
    """Bind all preimages to the preview. Only propose() chooses the permitted score pairs."""
    sheets = book["sheets"]
    ids = sorted(r.mid for r in sheets.values())
    # One large ordered ANY can read the entire id index, filtering most
    # entries after the read. Keep these probes small and lock in id order.
    rows, context, versions = [], {}, []
    for pos in range(0, len(ids), 64):
        batch = ids[pos:pos + 64]
        rows.extend(conn.execute(_BY_ID + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""), (batch,)))
        context.update({mid: data for mid, *data in conn.execute(
            _CONTEXT + (" FOR SHARE OF h,a" if lock else ""), (batch,))})
        versions.extend(conn.execute(_VERSIONS, (batch,)))
    receipts = [r.retirement[0] for r in sheets.values() if r.retirement]
    retired = sorted(conn.execute(_RETIRED, (receipts,)).fetchall())
    owners = sorted({t for r in rows for t in r[5:7] if t})
    links = conn.execute(sides._LINKS + (" FOR SHARE OF p,t" if lock else ""), (owners,)).fetchall()
    current = {r[1] for r in links if r[4] != "vega" and r[2] and not r[-1]}
    bindings = {r[0]: r[1] for r in links if r[4] == "vega" and not r[-1]
                and (r[2] or r[1] in current) and list(r[1:4]) == book["clubs"].get(r[0])}
    held, seasons, changes, known = Counter(), defaultdict(list), [], set()
    for row in rows:
        seasons[row[2]].append(row)
    facts = []
    registered, receipts = _registered(conn, rows, book.get("fbref", {}), lock)
    if receipts:
        facts.append(receipts)
    for sid, fixtures in sorted(seasons.items()):
        mids = [f[0] for f in fixtures]
        ordinary = [mid for mid in mids if mid not in registered]
        modern = {mid for mid in mids if not registered.get(mid, True)}
        if ordinary:
            modern.update(r[0] for r in conn.execute(_OTHER, {"sid": sid, "mids": ordinary}))
        ordered_ids = [r[0] for r in fixtures if r[4] in reordered]
        if ordered_ids:
            # Even an unlinked archive event must stay in place if a report
            # or a modern data source could depend on its position.
            from .archive_goal_pairs import _EXTRA
            modern.update(mid for mid, in conn.execute(_CLAIMS, (ordered_ids,)))
            for query in (_EXTRA, _ACTIONS):
                modern.update(mid for mid, in conn.execute(query, {"sid": sid, "mids": ordered_ids}))
        goals = defaultdict(list)
        for event in conn.execute(sides._EVENTS + (" FOR SHARE" if lock else ""), (sid, mids)):
            goals[event[0]].append(event[1:])
        for row in fixtures:
            mid, key = row[0], row[4]
            facts.append([row, context.get(mid), goals[mid], mid in modern])
            result = "protected" if mid in modern else check(
                row, sheets.get(key), context.get(mid), goals[mid], bindings, retired, propose)
            if result == "known":
                known.add(mid)
            elif isinstance(result, str):
                held[result] += 1
            else:
                changes.append(result)
    changes.sort()
    report = dict(status="ok", matches=len(changes), known=len(known), held=dict(held), absent=len(sheets)-len(rows),
                  shootouts=sum(p.phases[4] is not None for p in changes),
                  extra_time=sum(p.phases[2] is not None for p in changes),
                  regulation=sum(p.phases[0] is not None for p in changes),
                  targets_sha256=sides._digest([[p.mid, p.key, *p.phases] for p in changes]),
                  plan_sha256=sides._digest([proof, changes, versions, links, retired, facts]))
    return report, changes, known
