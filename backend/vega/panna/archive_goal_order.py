"""Complete a reviewed extra-time sheet using a separately documented goal order."""

from functools import cache
from hashlib import sha256
import json
from typing import NamedTuple

from . import archive_knockouts as batch, archive_stage_proof as proof, archive_stages as stages

BOOK = stages.BOOK.with_name("reviewed_archive_goal_order.json")
_PROOF = "a1b99a79cc18f2380a3c7668fc91fb50ab37a55834bc9ca8902390eec6e04f03"


class Change(NamedTuple):
    mid: int
    season: int
    key: str
    phases: tuple
    revision: int
    moves: tuple


@cache
def decisions():
    raw = BOOK.read_bytes()
    if sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed archive goal order")
    data = json.loads(raw)
    for key, item in data.items():
        sheet = stages.book()["sheets"][key]
        regular = item["regulation"]
        first = sheet.first[:2] if sheet.first else (0, 0)
        if (sheet.marker != "n.V." or not sheet.periods or sheet.periods.regulation is not None
                or not item["urls"] or not item["report"] or sorted(item["order"]) != list(range(len(sheet.lines)))
                or len(regular) != 2 or any(type(n) is not int or n < 0 for n in regular)
                or first[0] + regular[0] != first[1] + regular[1]):
            raise ValueError("inconsistent archive goal order")
    return data


def _sequence(goals, order, clubs):
    """Keep the original event intact apart from its rank and the two running totals."""
    score = [0, 0]
    result = []
    for seq, source in enumerate(order):
        goal = goals[source]
        score[clubs.index(goal[7])] += 1
        result.append((seq, *goal[1:5], *score, *goal[7:]))
    return result


def _check(row, sheet, context, goals, bindings, retired, propose):
    mid, rev, sid, _, key, h, a = row[:7]
    if not sheet or rev not in (sheet.revision + 1, sheet.revision + 2):
        return "fixture"
    item = decisions()[key]
    order, regular = item["order"], tuple(item["regulation"])
    if len(goals) != len(order) or any(g[7] not in (h, a) or g[1:4] != ("0", 0, None) for g in goals):
        return "events"
    known = rev == sheet.revision + 2
    if row[9:11] != (regular if known else (None, None)):
        return "regulation"
    # Undo exactly the allowed changes in memory. The original signed sheet
    # still proves the owners, retirement, raw scorer list and every clock.
    original = _sequence(goals, sorted(range(len(order)), key=order.__getitem__), (h, a)) if known else goals
    header = (mid, sheet.revision + 1, *row[2:9], None, None, *row[11:])
    reason = proof._check(header, sheet, context, original, bindings, retired, propose)
    if reason != "known":
        return reason
    corrected = _sequence(original, order, (h, a))
    scores = [(0, 0)] + [g[5:7] for g in corrected]
    if sum(regular) >= len(scores) or scores[sum(regular)] != regular or scores[-1] != row[17:19]:
        return "score"
    if known:
        return "known" if goals == corrected else "chronology"
    moves = tuple((source, seq, *corrected[seq][5:7]) for seq, source in enumerate(order)
                  if source != seq or original[source][5:7] != corrected[seq][5:7])
    return Change(mid, sid, key, regular + row[19:23], rev, moves)


def _plan(conn, *, lock, keys=None):
    original = stages.book()
    keys = decisions() if keys is None else keys
    book = dict(clubs=original["clubs"], sheets={k: original["sheets"][k] for k in keys})
    return proof.plan(conn, lock=lock, book=book, proof=[stages._PROOF, _PROOF],
                      propose=stages._propose, check=_check, reordered=decisions())


def verified_replays(conn, keys):
    """Only a still-owned original or final sheet can be a quiet no-op."""
    _, pending, known = _plan(conn, lock=False, keys=decisions().keys() & keys)
    return known | {p.mid for p in pending}


def stage_check(row, sheet, *args):
    # The earlier operator can recognize a completed review but cannot
    # initiate one or undo it by applying the original sheet again.
    if sheet and row[1] == sheet.revision + 2 and row[4] in decisions():
        return _check(row, sheet, *args)
    return proof._check(row, sheet, *args)


def replay(sheet, before, goals, home, away):
    """Compare both known input orders against the corrected stored goals."""
    review = decisions().get(before["row"]["archive_key"])
    if not review or len(goals) != len(sheet.lines) or not home or not away or home == away:
        return sheet, goals
    if goals != before["goals"]:
        # The loader uses the textual GOAL_COLUMNS layout. Only a
        # byte-identical original list can be translated to the new order.
        original = []
        for owner, seq, minute, added, name, left, right, raw, disputed in goals:
            if owner not in (str(home), str(away)) or minute != "0" or not left or not right:
                return sheet, goals
            original.append((int(seq), raw, 0, added, name, int(left), int(right), int(owner), disputed, None))
        if not proof._goals(sheet, original, (home, away)):
            return sheet, goals
        goals = [[str(team), str(seq), "0", added, name, str(left), str(right), raw, flag]
                 for seq, raw, _, added, name, left, right, team, flag, _
                 in _sequence(original, review["order"], (home, away))]
    periods = sheet.periods._replace(regulation=review["regulation"])
    return sheet._replace(revision=sheet.revision+1, periods=periods), goals


def _apply(conn, changes):
    for change in changes:
        if change.moves:
            # Move only changed positions past the end of this exact, dense
            # sheet. The primary key is immediate. No row is deleted or copied.
            shift = len(decisions()[change.key]["order"])
            old, new, left, right = map(list, zip(*change.moves))
            moved = conn.execute("""
                UPDATE core.match_events SET seq=seq+%s
                WHERE season_id=%s AND match_id=%s AND seq=ANY(%s::smallint[])""",
                (shift, change.season, change.mid, old))
            if moved.rowcount != len(old):
                raise batch._PlanChanged
            written = conn.execute("""
                UPDATE core.match_events e SET seq=v.pos,score_home=v.h,score_away=v.a,updated_at=now()
                FROM unnest(%s::smallint[],%s::smallint[],%s::smallint[],%s::smallint[]) v(src,pos,h,a)
                WHERE e.season_id=%s AND e.match_id=%s AND e.seq=v.src""",
                ([i + shift for i in old], new, left, right, change.season, change.mid))
            if written.rowcount != len(old):
                raise batch._PlanChanged
        result = conn.execute("""
            UPDATE core.matches SET home_score_90=%s,away_score_90=%s,revision=revision+1,updated_at=now()
            WHERE id=%s AND season_id=%s AND archive_key=%s AND revision=%s
              AND home_score_90 IS NULL AND away_score_90 IS NULL""",
            (*change.phases[:2], change.mid, change.season, change.key, change.revision))
        if result.rowcount != 1:
            raise batch._PlanChanged
    batch._publish(conn, changes)


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    return batch._repair(conn, _plan, len(decisions()), dry_run=dry_run, at_most=at_most,
                         plan_sha256=plan_sha256, apply=_apply)
