"""Reviewed scores at the end of regulation in historical archive editions.

Each key is a source row, not a team-name lookup. Some sources use "FT" for
the final including extra time, or have the sides reversed in that cell.
Keep the original cell as an anchor even when it was demonstrably wrong.
"""

from datetime import date
from functools import cache
import json
from pathlib import Path
import re


BOOK = Path(__file__).parent / "sources/data/reviewed_archive_regulation.json"


def _pair(value):
    return isinstance(value, list) and len(value) == 2 and all(type(n) is int and 0 <= n < 100 for n in value)


def _distinct(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate archive evidence")
        out[key] = value
    return out


def _validate(key, sheet, files):
    if (sheet["provider"] not in ("openfootball", "footballcsv", "worldclub", "engsoccerdata")
            or not key.startswith(("r:", "g:")) or not sheet["edition"]
            or not sheet["home"] or not sheet["away"] or sheet["home"] == sheet["away"]
            or date.fromisoformat(sheet["date"]).year not in (sheet["season"], sheet["season"] + 1)):
        raise ValueError("invalid archive identity")
    final, regular, kicks = sheet["final"], sheet["regulation"], sheet["kicks"]
    if not _pair(final) or not _pair(regular) or any(x > y for x, y in zip(regular, final)):
        raise ValueError("invalid regulation score")
    if kicks is not None and (not _pair(kicks) or kicks[0] == kicks[1]
                              or final[0] - final[1] != regular[0] - regular[1]):
        raise ValueError("invalid shoot-out")
    proof = sheet["evidence"]
    method = proof["method"]
    if not any(proof.get(name) for name in ("result", "goals", "report")):
        raise ValueError("missing source row")
    for name in ("result", "goals", "report"):
        if name in proof and not re.fullmatch("[0-9a-f]{64}", files[proof[name]["file"]]):
            raise ValueError("missing pinned source")
    # A public score can be better documented than the local goal list.
    # Still bind that list exactly, including an empty or incomplete one.
    timeline = proof["timeline"]
    previous = [0, 0]
    for minute, *score in timeline:
        if (not minute or not _pair(score) or [a - b for a, b in zip(score, previous)] not in ([1, 0], [0, 1])
                or any(x > y for x, y in zip(score, final))):
            raise ValueError("invalid goal sequence")
        previous = score
    if method == "explicit_ft_et":
        if regular != sheet["reported"] or "result" not in proof:
            raise ValueError("different source score")
    elif method == "zero_after_extra_time":
        if final != [0, 0]:
            raise ValueError("nonzero result")
    elif method in ("complete_sequence", "complete_sequence_with_return", "public_record"):
        if not proof.get("urls") or not all(url.startswith(("https://", "http://")) for url in proof["urls"]):
            raise ValueError("missing independent result")
        if method != "public_record":
            if len(timeline) != sum(final) or len(timeline) != len(proof["goals"]["lines"]):
                raise ValueError("incomplete goal sequence")
            if previous != final or (sum(regular) and timeline[sum(regular) - 1][1:] != regular):
                raise ValueError("unreachable score")
    else:
        raise ValueError("unknown archive evidence")


@cache
def reviewed():
    data = json.loads(BOOK.read_text(encoding="utf-8"), object_pairs_hook=_distinct)
    for key, sheet in data["matches"].items():
        _validate(key, sheet, data["sources"])
    return data["matches"]


def regulation(match, row, provider):
    """Match the original edition, both sides, the played total and its evidence."""
    sheet = reviewed().get(match.get("key"))
    if not sheet or row["status"] != "finished" or match.get("held") or match.get("dateNote"):
        return None
    if (provider != sheet["provider"] or match.get("competitionId") != sheet["edition"]
            or match.get("date") != sheet["date"] or match.get("team1") != sheet["home"]
            or match.get("team2") != sheet["away"] or list(match["score"]) != sheet["final"]
            or [row["home_score_et"], row["away_score_et"]] != sheet["final"]
            or [row["home_penalty_score"], row["away_penalty_score"]] != (sheet["kicks"] or [None, None])
            or row["decided_on_penalties"] or (match.get("source") or {}).get("ft") != sheet["reported"]):
        return None
    timeline = sheet["evidence"]["timeline"]
    goals = match.get("goals") or []
    if len(goals) != len(timeline):
        return None
    home = 0
    for goal, (minute, h, a) in zip(goals, timeline):
        side = "home" if h > home else "away"
        if (goal.get("side") != side or str(goal.get("minute")) != minute
                or goal.get("score") != [h, a] or goal.get("scoreDisagreement")):
            return None
        home = h
    return sheet["regulation"]
