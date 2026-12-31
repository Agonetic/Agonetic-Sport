"""Restore reviewed League Cup totals where the results CSV stops after 90 minutes.

Only single-leg results in the signed-off file qualify. The goal sheet supplies
the cumulative score, not the shoot-out total in an i.E. title. Each sheet also
cites an independent review of the format, decision and scores.
"""

from functools import cache
from hashlib import sha256
import json
from typing import NamedTuple

from . import archive_knockouts, archive_sides, archive_stage_proof


BOOK = archive_knockouts.BOOK.with_name("reviewed_archive_cup_finals.json")
_PROOF = "1b5918d408257f443c4ea6ace20a0674b9d7a8c69b075a4585e05bcff4d7c147"


class Sheet(NamedTuple):
    mid: int
    revision: int
    header: str
    events: str
    lines: list
    result_line: int
    label_sha256: str
    marker: str
    printed: list
    regulation: list
    final: list
    kicks: list | None
    urls: list
    retirement: None = None

    @property
    def phases(self):
        return (*self.regulation, *self.final, *(self.kicks or (None, None)))


def _consistent(sheet):
    if (not sheet.urls or sheet.lines != sorted(set(sheet.lines))
            or len(sheet.lines) != sum(sheet.final)
            or sheet.regulation[0] != sheet.regulation[1] or sheet.regulation == sheet.final
            or any(r < 0 or r > f for r, f in zip(sheet.regulation, sheet.final, strict=True))):
        return False
    if sheet.final[0] == sheet.final[1]:
        return (sheet.marker == "i.E." and sheet.kicks is not None and sheet.printed == sheet.kicks
                and len(sheet.kicks) == 2 and min(sheet.kicks) >= 0 and sheet.kicks[0] != sheet.kicks[1])
    return sheet.marker == "n.V." and sheet.printed == sheet.final and sheet.kicks is None


@cache
def book():
    raw = BOOK.read_bytes()
    if sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed archive cup totals")
    data = json.loads(raw)
    sheets = {key: Sheet(*entry) for key, entry in data["sheets"].items()}
    ids, results, lines = set(), set(), set()
    for key, sheet in sheets.items():
        if (not key.startswith("r:engsoccerdata/leaguecup/all/") or not _consistent(sheet)
                or sheet.mid in ids or sheet.result_line in results or lines.intersection(sheet.lines)):
            raise ValueError(f"inconsistent archive cup sheet {key}")
        ids.add(sheet.mid)
        results.add(sheet.result_line)
        lines.update(sheet.lines)
    return data | {"sheets": sheets}


def _propose(row, sheet, goals):
    # The common proof has checked each event and each score increment.
    # This file has only plain minute clocks and at least one extra-time goal.
    clocks = []
    for _, raw, minute, added, *_ in goals:
        if minute is None or not 1 <= minute <= 120 or added is not None or raw != str(minute):
            return None
        clocks.append(minute)
    cut = sum(t <= 90 for t in clocks)
    regular = goals[cut - 1][5:7] if cut else (0, 0)
    if (cut == len(goals) or clocks != sorted(clocks)
            or regular != tuple(sheet.regulation) or goals[-1][5:7] != tuple(sheet.final)):
        return None
    return archive_stage_proof.Patch(row[0], row[2], row[4], sheet.phases, sheet.revision,
                                     regular, tuple(sheet.final))


def _plan(conn, *, lock):
    return archive_stage_proof.plan(conn, lock=lock, book=book(), proof=_PROOF, propose=_propose)


def _apply(conn, changes):
    params = list(zip(*[(p.mid, p.season, p.key, p.revision, *p.phases) for p in changes]))
    result = conn.execute("""
        UPDATE core.matches m SET home_score=v.het,away_score=v.aet,
               home_score_90=v.h90,away_score_90=v.a90,home_score_et=v.het,away_score_et=v.aet,
               home_penalty_score=v.hp,away_penalty_score=v.ap,revision=m.revision+1,updated_at=now()
        FROM unnest(%s::integer[],%s::smallint[],%s::text[],%s::integer[],%s::smallint[],%s::smallint[],
                    %s::smallint[],%s::smallint[],%s::smallint[],%s::smallint[]) v(mid,sid,key,rev,h90,a90,het,aet,hp,ap)
        WHERE m.id=ANY(%s::integer[]) AND m.id=v.mid AND m.season_id=v.sid AND m.archive_key=v.key
          AND m.status='finished' AND m.revision=v.rev AND (m.home_score,m.away_score)=(v.h90,v.a90)
          AND m.home_score_90 IS NULL AND m.away_score_90 IS NULL
          AND m.home_score_et IS NULL AND m.away_score_et IS NULL
          AND m.home_penalty_score IS NULL AND m.away_penalty_score IS NULL
        RETURNING m.id,m.home_score,m.away_score,m.home_score_90,m.away_score_90,m.home_score_et,m.away_score_et,
                  m.home_penalty_score,m.away_penalty_score,m.revision""", (*map(list, params), list(params[0])))
    if sorted(result.fetchall()) != [(p.mid, *p.final, *p.phases, p.revision + 1) for p in changes]:
        raise archive_knockouts._PlanChanged
    archive_knockouts._publish(conn, changes)


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return archive_knockouts._repair(conn, _plan, len(book()["sheets"]), dry_run=dry_run,
                                     at_most=at_most, plan_sha256=plan_sha256, apply=_apply)


def same_replay(sheet, known, before, candidate, goals, country):
    """Match the original source without undoing a reviewed decision or moving the archive row."""
    mid, _, rev, home, away = known
    if (mid != sheet.mid or rev not in (sheet.revision, sheet.revision + 1)
            or not home or not away or home == away or len(goals) != len(sheet.lines)
            or goals != before["goals"] or len(goals) != len(before["events"])):
        return False
    stored = before["row"]
    for side, owner in (("home", home), ("away", away)):
        alias = archive_sides._alias(country, stored[side + "_team_name"])
        binding = book()["clubs"].get(alias)
        if not binding or binding[0] != owner:
            return False
    # Compare against a copy of the input with just the approved cells
    # restored. Never transfer an approval to a new source or new spelling.
    columns = ("home_score", "away_score", *archive_knockouts._COLUMNS)
    original = tuple(sheet.regulation) + (None,) * 6
    reviewed = (*sheet.final, *sheet.phases) if rev == sheet.revision + 1 else original
    for name, old, target in zip(columns, original, reviewed, strict=True):
        if candidate[name] != (None if old is None else str(old)):
            return False
        candidate[name] = None if target is None else str(target)
    return candidate == stored
