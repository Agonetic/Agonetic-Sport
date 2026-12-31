"""Common evidence for reviewed archive results. No writing or score decisions here."""

from collections import Counter, defaultdict
from hashlib import sha256
from typing import NamedTuple

from . import archive_sides as sides
from .archive_beneficiaries import _RETIRED
from .archive_club_proof import _OTHER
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
    if not patch or patch.final != goals[-1][5:7]:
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


def plan(conn, *, lock, book, proof, propose):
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
    for sid, fixtures in sorted(seasons.items()):
        mids = [f[0] for f in fixtures]
        modern = {r[0] for r in conn.execute(_OTHER, {"sid": sid, "mids": mids})}
        goals = defaultdict(list)
        for event in conn.execute(sides._EVENTS + (" FOR SHARE" if lock else ""), (sid, mids)):
            goals[event[0]].append(event[1:])
        for row in fixtures:
            mid, key = row[0], row[4]
            facts.append([row, context.get(mid), goals[mid], mid in modern])
            result = "protected" if mid in modern else _check(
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
