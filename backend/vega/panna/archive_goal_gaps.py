"""Restore a corroborated missing equaliser on a provider-linked archive sheet.

The provider registration is evidence of identity only. Two goal logs must
also agree on the scorer sequence and match clocks. Never build a missing
link, add a player, infer extra time or choose a result from elapsed time.
"""
from functools import cache
import hashlib
import json

from . import archive_repeated_goals as reviewed

BOOK = reviewed.BOOK.with_name("reviewed_archive_goal_gaps.json")
_PROOF = "032ad6d8896357de0ea09837d651c34a08a8aea127b430d33186a62d1a71143f"


@cache
def book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise ValueError("unreviewed archive goal gap")
    sheets = json.loads(raw)
    for sheet in sheets.values():
        events, original = sheet["corrected"], sheet["goals"]
        if (len(events) != 3 or len(original) != 2 or sheet["score"] != sheet["final"]
                or [event["side"] for event in events] != ["home", "away", "home"]
                or [event["score"] for event in events] != [[1, 0], [1, 1], sheet["score"]]
                or [event["minute"] + (event["added"] or 0) for event in events] != sheet["opta_minutes"]
                or len(set(sheet["registered"])) != 3 or not sheet["opta_report"]):
            raise ValueError("inconsistent equaliser evidence")
        for (_, minute, name, side, *_), event in zip(original, events[::2], strict=True):
            if (side != "h" or int(minute) != event["minute"]
                    or name != hashlib.sha256(event["player"].encode()).hexdigest()):
                raise ValueError("unverified scorer or clock")
    return sheets


def _fields(sheet, seq):
    goal = sheet["corrected"][seq]
    minute, added = goal["minute"], goal["added"]
    return dict(seq=seq, minute=minute, minute_added=added,
                source_minute=str(minute) + (f"+{added}" if added else ""),
                player_name=goal["player"], team_id=sheet["clubs"][int(goal["side"] == "away")][0],
                score_home=goal["score"][0], score_away=goal["score"][1], is_penalty=goal["penalty"] or None,
                score_disagreement=None, player_id=None, related_player_id=None, period=None,
                event_type="goal", is_own_goal=None)


def _events(sheet, rows, known):
    if not known:
        return reviewed._events(sheet | dict(keep=[], disagreement=True), rows, False)
    return len(rows) == 3 and all(_fields(sheet, i).items() <= row.items() for i, row in enumerate(rows))


def _target(sheet, before):
    opening, winner = before["events"]
    new = dict(season_id=sheet["season"], match_id=sheet["mid"], updated_at=None)
    events = [row | _fields(sheet, i) for i, row in enumerate((opening, new, winner))]
    return dict(before=before, fields=dict(revision=sheet["revision"]+1), events=events)


def _apply(conn, key, change):
    match = change["before"]["match"]
    sid, mid = match["season_id"], match["id"]
    opening, equaliser, winner = change["events"]
    # Free the middle slot first. Keep both original rows, including their timestamps.
    edits = [
        conn.execute("""UPDATE core.match_events SET seq=2, source_minute=%s, minute_added=%s,
                     score_away=%s, score_disagreement=NULL
                     WHERE season_id=%s AND match_id=%s AND seq=1 AND event_type='goal'""",
                     (winner["source_minute"], winner["minute_added"], winner["score_away"], sid, mid)),
        conn.execute("""UPDATE core.match_events SET is_penalty=%s, score_disagreement=NULL
                     WHERE season_id=%s AND match_id=%s AND seq=0 AND event_type='goal'""",
                     (opening["is_penalty"], sid, mid)),
        conn.execute("""UPDATE core.matches SET revision=revision+1, updated_at=now()
                     WHERE season_id=%s AND id=%s AND archive_key=%s AND revision=%s""",
                     (sid, mid, key, match["revision"])),
    ]
    if any(edit.rowcount != 1 for edit in edits):
        raise RuntimeError("archive equaliser preimage changed")
    stamp, = conn.execute("""INSERT INTO core.match_events
             (season_id,match_id,seq,team_id,event_type,player_name,source_minute,minute,score_home,score_away)
             VALUES (%(season_id)s,%(match_id)s,%(seq)s,%(team_id)s,'goal',%(player_name)s,
                     %(source_minute)s,%(minute)s,%(score_home)s,%(score_away)s)
             RETURNING to_jsonb(now())""", equaliser).fetchone()
    return [opening, equaliser | dict(updated_at=stamp), winner]


def repair(conn, *, dry_run=False, at_most=None, plan_sha256=None):
    def plan(lock):
        return reviewed.review(conn, lock, book(), "archive_goal_gaps", _PROOF, _events, _target, linked=True)

    return reviewed.execute(conn, len(book()), plan, _apply, dry_run, at_most, plan_sha256)
