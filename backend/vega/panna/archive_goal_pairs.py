"""Move whole, reviewed archive goal sequences between two distinct results.

The historical matcher's first partial name match could consume a later
fixture's scorers. Both results stay in place. Only the match and beneficiary
of each original event can change, and only with a complete preview.
"""

from collections import Counter, defaultdict
from functools import cache
import hashlib
import json
import re
from typing import NamedTuple

from . import archive_sides as sides


BOOK = sides.BOOK.with_name("reviewed_archive_goal_pairs.json")
_PROOF = "4b5c2bc095106f2a54ae2c4547fefa2cb45972680133587f8dbef6dcb5969e1a"


@cache
def _book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed archive goal pairs")
    book = json.loads(raw)
    for pair in book["pairs"]:
        origin, target = pair["origin"], pair["target"]
        if len(set(origin["ids"] + target["ids"])) != 4:
            raise ValueError("overlapping archive clubs")
        score = [0, 0]
        for _, _, _, _, side, h, a, old in pair["goals"]:
            idx = ("home", "away").index(side)
            score[idx] += 1
            if score != [h, a] or old not in (None, origin["ids"][idx]):
                raise ValueError("inconsistent archive goal")
        if not pair["goals"] or score != target["score"]:
            raise ValueError("incomplete archive goal sequence")
    return book


@cache
def protected_keys():
    """Neither half may be created, updated, removed or merged on its own."""
    return frozenset(pair[k]["key"] for pair in _book()["pairs"] for k in ("origin", "target"))


def _owners(sheet, links):
    for tid, label in zip(sheet["ids"], (sheet["home"], sheet["away"])):
        name, opta = _book()["clubs"][str(tid)]
        alias = sides._alias(sheet["country"], label)
        if (alias, tid, opta is None, name, "vega") not in links:
            return False
        # A retired archive spelling cannot stand for an owner by itself.
        if opta and (opta, tid, True, name, "opta") not in links:
            return False
    return True


def _fixture(sheet, season, row, context):
    mid, sid, key, _, eid, _, hi, ai, home, away, h, a, source, edition, country, day, protected = row
    return (not protected and context and not context[-1]
            and (mid, sid, key, eid, source) == (sheet["mid"], season, sheet["key"], sheet["edition_id"], sheet["source"])
            and (edition, country, day) == (sheet["edition"], sheet["country"], sheet["date"])
            and context[:2] == [country, sheet["round"]] and context[2] is not None
            and [hi, ai] == sheet["ids"] and (home, away) == (sheet["home"], sheet["away"]) and [h, a] == sheet["score"])


def _events(pair, moved):
    for seq, (_, _, clock, player, side, h, a, old) in enumerate(pair["goals"]):
        team = pair["target"]["ids"][side == "away"] if moved else old
        yield [seq, clock, int(clock), None, player, h, a, team, False]


class Move(NamedTuple):
    season: int
    origin: int
    target: int
    teams: list[int]


# These can exist without a current provider id, a player row or a lineup.
_EXTRA = """
SELECT m.mid FROM unnest(%(mids)s::int[]) m(mid)
WHERE (SELECT true FROM core.match_h2h_meetings WHERE season_id=%(sid)s::smallint AND match_id=m.mid LIMIT 1)
   OR (SELECT true FROM core.understat_match_stats WHERE season_id=%(sid)s::smallint AND match_id=m.mid LIMIT 1)
   OR (SELECT true FROM core.international_goals WHERE match_id=m.mid LIMIT 1)
   OR (SELECT true FROM core.match_ties WHERE match_id=m.mid LIMIT 1)
"""


def _plan(conn, *, lock):
    from .archive_club_proof import _OTHER
    from .archive_decisions import _CONTEXT

    pairs = _book()["pairs"]
    mids = sorted(pair[k]["mid"] for pair in pairs for k in ("origin", "target"))
    rows = {r[0]: r for r in conn.execute(
        sides._SHEETS + (" FOR UPDATE OF m FOR SHARE OF cs" if lock else ""), (mids,))}
    context = {mid: facts for mid, *facts in conn.execute(
        _CONTEXT + (" FOR SHARE OF h,a" if lock else ""), (mids,))}
    teams = sorted({tid for row in rows.values() for tid in row[6:8] if tid is not None})
    links = conn.execute(sides._LINKS + (" FOR SHARE OF p,t" if lock else ""), (teams,)).fetchall()
    valid = {link[:5] for link in links if not link[-1]}
    protected = {mid for mid, in conn.execute("""
        SELECT entity_id FROM ops.identity_blocked_entities WHERE entity_type='match' AND entity_id=ANY(%s::integer[])
        UNION ALL SELECT id FROM ops.archive_removals WHERE kind='match' AND id=ANY(%s::integer[])""", (mids, mids))}
    seasons = defaultdict(list)
    for row in rows.values():
        seasons[row[1]].append(row[0])
    events = defaultdict(list)
    for sid, ids in sorted(seasons.items()):
        for check in (_OTHER, _EXTRA):
            protected.update(r[0] for r in conn.execute(check, {"sid": sid, "mids": ids}))
        for mid, *event in conn.execute(sides._EVENTS + (" FOR UPDATE" if lock else ""), (sid, ids)):
            event[4] = hashlib.sha256(event[4].encode()).hexdigest() if event[4] else None
            events[mid].append(event)

    changes, known, held = [], set(), Counter()
    for pair in pairs:
        origin, target, season = pair["origin"], pair["target"], pair["season"]
        src, dst = origin["mid"], target["mid"]
        if src not in rows or dst not in rows:
            held["absent" if src not in rows and dst not in rows else "incomplete"] += 1
        elif (src in protected or dst in protected
              or not _fixture(origin, season, rows[src], context.get(src))
              or not _fixture(target, season, rows[dst], context.get(dst))):
            held["fixture"] += 1
        elif not _owners(origin, valid) or not _owners(target, valid):
            held["identity"] += 1
        elif not events[src] and [e[:-1] for e in events[dst]] == list(_events(pair, True)):
            known.add(src)
        elif events[dst] or [e[:-1] for e in events[src]] != list(_events(pair, False)):
            held["events"] += 1
        else:
            changes.append(Move(season, src, dst, [e[7] for e in _events(pair, True)]))
    report = dict(status="ok", pairs=len(changes), matches=len(changes)*2, goals=sum(len(m.teams) for m in changes),
                  known=len(known), absent=held.pop("absent", 0), held=dict(held), targets_sha256=sides._digest(changes),
                  plan_sha256=sides._digest([_PROOF, rows, context, links, sorted(protected), events, changes]))
    return report, changes, known


def _apply(conn, changes):
    for season, src, dst, teams in changes:
        goals = conn.execute("""
            UPDATE core.match_events e SET match_id=%s, team_id=g.team
            FROM unnest(%s::integer[]) WITH ORDINALITY AS g(team, n)
            WHERE e.season_id=%s AND e.match_id=%s AND e.event_type='goal' AND e.seq=g.n-1
            RETURNING e.seq,e.match_id,e.team_id""", (dst, teams, season, src))
        if sorted(goals.fetchall()) != [(i, dst, tid) for i, tid in enumerate(teams)]:
            raise RuntimeError("archive goals changed under lock")
        rows = conn.execute("""
            UPDATE core.matches SET revision=revision+1,updated_at=now()
            WHERE season_id=%s AND id=ANY(%s::integer[]) AND archive_key IS NOT NULL
            RETURNING id""", (season, [src, dst]))
        if {r[0] for r in rows} != {src, dst}:
            raise RuntimeError("archive pair changed under lock")
    conn.execute("""
        INSERT INTO ops.resource_versions(resource_kind, resource_id)
        SELECT 'archive_season',sid FROM unnest(%s::int[]) AS t(sid) ORDER BY sid
        ON CONFLICT (resource_kind,resource_id) DO UPDATE SET
            version=ops.resource_versions.version+1, updated_at=now()""",
        (sorted({move.season for move in changes}),))


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    import psycopg
    from .missing_shot_periods import _LOCK

    if (dry_run and (at_most is not None or plan_sha256 is not None)) or (not dry_run and (
            type(at_most) is not int or not 1 <= at_most <= len(protected_keys())
            or not isinstance(plan_sha256, str) or not re.fullmatch("[0-9a-f]{64}", plan_sha256))):
        return {"status": "invalid_scope"}
    try:
        with conn.transaction():
            conn.execute("SET LOCAL lock_timeout='2s'")
            if dry_run:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            elif not conn.execute(f"""SELECT pg_try_advisory_xact_lock({_LOCK})
                                    AND pg_try_advisory_xact_lock(hashtext('vega.archives.apply'))""").fetchone()[0]:
                return {"status": "locked"}
            report, changes, known = _plan(conn, lock=not dry_run)
            report.update(dry_run=dry_run, updated=0)
            if dry_run:
                return report
            if report["plan_sha256"] != plan_sha256 or report["matches"] > at_most:
                return report | {"status": "plan_changed"}
            if changes:
                # Check once more after acquiring all locks. A claim without
                # a foreign key may have arrived while waiting on another row.
                checked, _, _ = _plan(conn, lock=False)
                if checked["plan_sha256"] != plan_sha256:
                    return checked | {"status": "plan_changed", "dry_run": False, "updated": 0}
                _apply(conn, changes)
                _, _, complete = _plan(conn, lock=False)
                if complete != known | {move.origin for move in changes}:
                    raise RuntimeError("archive pair verification failed")
            return report | {"updated": report["matches"]}
    except psycopg.errors.LockNotAvailable:
        return {"status": "locked"}
