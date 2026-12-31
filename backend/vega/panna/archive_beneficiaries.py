"""Credit verified archive goals to a side of the existing fixture, never a new team."""

from collections import Counter, defaultdict
from functools import cache
import hashlib
import json
from pathlib import Path
from typing import NamedTuple

from . import archive_sides as sides
from .archive_regulation import _BY_ID, reviewed


BOOK = Path(__file__).resolve().parents[1] / "sources/data/reviewed_archive_beneficiaries.json"
_PROOF = "be706d08d818a9d46439642050db5297f03ea8d88cf60c3c251e28dbb7b1671a"


class Sheet(NamedTuple):
    mid: int
    revision: int
    header: str
    events: str
    before: str
    after: str
    regulation: list | None
    retirement: list | None
    file: str
    lines: list


@cache
def sheets():
    """Each entry cites exact lines of a frozen goal file. Names in those
    files are not identifiers. In particular a historical alias can now
    resolve to a different club with the same name.
    """
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed archive goal manifest")
    data = json.loads(raw)
    result = {}
    seen = set()
    for key, values in data["sheets"].items():
        sheet = Sheet(*values)
        if (sheet.mid in seen or sheet.file not in data["files"]
                or not len(sheet.lines) == len(sheet.before) == len(sheet.after)
                or set(sheet.before) - set("ha-") or set(sheet.after) - set("ha")
                or (sheet.regulation is not None and reviewed()[key]["regulation"] != sheet.regulation)):
            raise ValueError("inconsistent archive goal manifest")
        result[key] = sheet
        seen.add(sheet.mid)
    return result


# A goal-only sheet can share a name and a score with a much newer match.
# The receipt binds the surviving row and (where applicable) the *retired*
# goal sheet. Never move or duplicate events between those two rows.
_CONTEXT = """
SELECT m.id,cs.archive_country,r.name,m.is_neutral,
       m.note IS NOT NULL OR (m.round_id IS NOT NULL AND r.id IS NULL)
       OR EXISTS (SELECT 1 FROM core.team_side_corrections a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.league_match_links a WHERE a.match_id=m.id)
       OR EXISTS (SELECT 1 FROM ops.family_provenance f WHERE f.match_id=m.id)
       OR EXISTS (SELECT 1 FROM core.archive_match_attestations a
                  WHERE a.former_id=m.id OR (a.season_id=m.season_id AND a.former_key=m.archive_key))
       OR h.merged_into IS NOT NULL OR a.merged_into IS NOT NULL
FROM core.matches m
JOIN core.competition_seasons cs ON cs.id=m.competition_season_id AND cs.season_id=m.season_id
JOIN core.teams h ON h.id=m.home_team_id
JOIN core.teams a ON a.id=m.away_team_id
LEFT JOIN core.rounds r ON r.id=m.round_id AND r.competition_season_id=m.competition_season_id
WHERE m.id=ANY(%s::integer[]) ORDER BY m.id
"""
_RETIRED = """
SELECT v.id,v.archive_key,v.season_id
FROM ops.archive_removals v
WHERE v.kind='match' AND v.id=ANY(%s::integer[]) AND v.plan_sha256 IS NULL
  AND NOT EXISTS (SELECT 1 FROM core.matches m WHERE m.id=v.id)
  AND NOT EXISTS (SELECT 1 FROM core.matches m WHERE m.archive_key IS NOT NULL
                  AND m.season_id=v.season_id AND m.archive_key=v.archive_key)
"""
_EVENTS = """
SELECT match_id,seq,source_minute,minute,minute_added,score_home,score_away,team_id,score_disagreement,
       event_type::text,period::text,encode(sha256(convert_to(player_name,'UTF8')),'hex'),
       player_id IS NOT NULL,related_player_id IS NOT NULL,is_penalty,is_own_goal
FROM core.match_events WHERE season_id=%s AND match_id=ANY(%s::int[]) ORDER BY match_id,seq
"""


class Patch(NamedTuple):
    mid: int
    key: str
    edits: list
    regulation: list | None
    season: int
    revision: int


def _check(row, sheet, context, events, bindings, retired):
    mid, rev, sid, _, key, h, a = row[:7]
    if (sheet.mid != mid or rev not in (sheet.revision, sheet.revision + 1)
            or not context or context[-1] or row[-1] or not h or not a or h == a):
        return "fixture"
    if sheet.retirement and (*sheet.retirement, sid) not in retired:
        return "retirement"
    if [bindings.get(sides._alias(context[0], name)) for name in row[15:17]] != [h, a]:
        return "identity"
    known = rev == sheet.revision + 1
    # Compare both pre- and post-images with the same sealed source facts.
    header = list(row[2:])
    if known and sheet.regulation is not None:
        if list(row[9:11]) != sheet.regulation:
            return "regulation"
        header[7:9] = [None, None]
    if sides._digest([header, *context[:3]]) != sheet.header:
        return "fixture"
    if len(events) != len(sheet.after):
        return "events"
    sides_by_code = {"h": h, "a": a, "-": None}
    previous = (0, 0)
    original, edits = [], []
    for pos, event in enumerate(events):
        before = sides_by_code[sheet.before[pos]]
        after = sides_by_code[sheet.after[pos]]
        left, right = event[4:6]
        if (event[0] != pos or event[6] != (after if known else before) or None in (left, right)
                or (left-previous[0], right-previous[1]) != ((1, 0) if after == h else (0, 1))):
            return "events"
        previous = left, right
        original.append([*event[:6], before, *event[7:]])
        if before != after:
            edits.append((pos, before, after))
    if previous != tuple(row[17:19]) or sides._digest(original) != sheet.events:
        return "events"
    if known:
        return "known"
    return Patch(mid, key, edits, sheet.regulation, sid, rev)


def _plan(conn, *, lock):
    from .archive_club_proof import _OTHER

    book = sheets()
    ids = sorted(r.mid for r in book.values())
    rows = conn.execute(_BY_ID + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""), (ids,)).fetchall()
    context = {mid: data for mid, *data in conn.execute(
        _CONTEXT + (" FOR SHARE OF h,a" if lock else ""), (ids,))}
    retired = set(conn.execute(_RETIRED, ([r.retirement[0] for r in book.values() if r.retirement],)).fetchall())
    teams = sorted({t for row in rows for t in row[5:7] if t})
    links = conn.execute(sides._LINKS + (" FOR SHARE OF p,t" if lock else ""), (teams,)).fetchall()
    current = {r[1] for r in links if r[4] != "vega" and r[2] and not r[-1]}
    bindings = {r[0]: r[1] for r in links if r[4] == "vega" and not r[-1] and (r[2] or r[1] in current)}
    held, seasons, changes = Counter(), defaultdict(list), []
    for row in rows:
        seasons[row[2]].append(row)
    for sid, fixtures in sorted(seasons.items()):
        mids = [f[0] for f in fixtures]
        modern = {r[0] for r in conn.execute(_OTHER, {"sid": sid, "mids": mids})}
        goals = defaultdict(list)
        for mid, *event in conn.execute(_EVENTS + (" FOR UPDATE" if lock else ""), (sid, mids)):
            goals[mid].append(event)
        for row in fixtures:
            mid, key = row[0], row[4]
            if mid in modern or key not in book:
                held["protected"] += 1
                continue
            patch = _check(row, book[key], context.get(mid), goals[mid], bindings, retired)
            if isinstance(patch, str):
                held[patch] += 1
            else:
                changes.append(patch)
    changes.sort()
    report = dict(status="ok", matches=len(changes), known=held.pop("known", 0), held=dict(held),
                  absent=len(book)-len(rows), goals=sum(len(p.edits) for p in changes),
                  periods=sum(p.regulation is not None for p in changes),
                  targets_sha256=sides._digest([p[:4] for p in changes]),
                  plan_sha256=sides._digest([_PROOF, changes, links]))
    return report, changes


def _apply(conn, changes):
    seasons = defaultdict(list)
    for p in changes:
        seasons[p.season].extend((p.mid, seq, old, target) for seq, old, target in p.edits)
    for sid, edits in sorted(seasons.items()):
        if not edits:
            continue
        result = conn.execute("""
            UPDATE core.match_events e SET team_id=v.team
            FROM unnest(%s::int[],%s::smallint[],%s::int[],%s::int[]) v(mid,seq,old,team)
            WHERE e.season_id=%s AND e.match_id=ANY(%s::int[]) AND e.match_id=v.mid
              AND e.seq=v.seq AND e.team_id IS NOT DISTINCT FROM v.old AND e.event_type='goal'
              AND e.team_id IS DISTINCT FROM v.team
            RETURNING e.match_id,e.seq,e.team_id""", (*map(list, zip(*edits)), sid, sorted({x[0] for x in edits})))
        if sorted(result.fetchall()) != [(mid, seq, target) for mid, seq, _, target in edits]:
            raise RuntimeError("archive goal changed under lock")
    result = conn.execute("""
        UPDATE core.matches m SET home_score_90=coalesce(v.h,m.home_score_90),
            away_score_90=coalesce(v.a,m.away_score_90),revision=m.revision+1,updated_at=now()
        FROM unnest(%s::int[],%s::int[],%s::smallint[],%s::smallint[]) v(mid,rev,h,a)
        WHERE m.id=ANY(%s::int[]) AND m.id=v.mid AND m.revision=v.rev AND m.archive_key IS NOT NULL
        RETURNING m.id""", (*map(list, zip(*[(p.mid,p.revision,*(p.regulation or [None, None])) for p in changes])),
                           [p.mid for p in changes]))
    if sorted(r[0] for r in result) != [p.mid for p in changes]:
        raise RuntimeError("archive result changed under lock")
    conn.execute("""
        INSERT INTO ops.resource_versions(resource_kind, resource_id)
        SELECT 'archive_season',sid FROM unnest(%s::int[]) AS t(sid) ORDER BY sid
        ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
            version=ops.resource_versions.version+1, updated_at=now()""", (sorted(seasons),))


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return sides._repair(conn, _plan, len(sheets()), dry_run=dry_run, at_most=at_most,
                         plan_sha256=plan_sha256, apply=_apply)
