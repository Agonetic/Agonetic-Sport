"""Source-bound corrections for contradictory cup sheets.

A file key is an ordinal. Bind both clubs, all scores and the complete original
timeline before using it. Never silently revise an existing sheet on import.
"""

from datetime import date
from functools import cache
import json
from pathlib import Path
import re
from urllib.parse import urlparse

from ..archive_regulation import _distinct, _pair
from .archive_sides import _alias

BOOK = Path(__file__).resolve().parents[1] / "sources/data/reviewed_archive_decisions.json"


class DisputedOrder(ValueError):
    """Holding just the dated row would corrupt its neighbours' positions."""


def aliases(sheet):
    return [_alias(sheet["country"], sheet[side]) for side in ("home", "away")]


def _valid(sheet):
    target = sheet["verified"]
    day = date.fromisoformat(sheet["date"])
    corrected = date.fromisoformat(target["date"])
    if (day.year not in (sheet["season"], sheet["season"] + 1) or day.year != corrected.year
            or not sheet["home"] or not sheet["away"] or sheet["home"] == sheet["away"]
            or not sheet["sources"] or not all(re.fullmatch(r"[a-f0-9]{64}", s) for s in sheet["sources"].values())
            or len({urlparse(u).hostname for u in sheet["urls"] if u.startswith("https://")}) < 2):
        return False
    final, after, regular = target["final"], target["extra"], target["regulation"]
    if not all(map(_pair, (sheet["final"], regular, final))):
        return False
    if after is None:
        if regular != final or target["kicks"] is not None:
            return False
    else:
        first = sheet.get("first_leg", [0, 0])
        if (after != final or not _pair(first) or first[1] + regular[0] != first[0] + regular[1]
                or any(h > f for h, f in zip(regular, final))):
            return False
    for kicks in (sheet["kicks"], target["kicks"]):
        if kicks is not None and (not _pair(kicks) or kicks[0] == kicks[1]):
            return False
    if target["kicks"] and final[0] - final[1] != regular[0] - regular[1]:
        return False
    h = a = previous = 0
    for raw, player, side, home, away, minute in sheet["goals"]:
        h += side == "home"
        a += side == "away"
        if (not player or side not in ("home", "away") or [h, a] != [home, away]
                or not raw.isdigit() or not minute.isdigit() or not previous <= int(minute) <= 120
                or (int(minute) <= 90) != (h + a <= sum(regular))
                or (h + a == sum(regular) and [h, a] != regular)):
            return False
        previous = int(minute)
    return not sheet["goals"] or [h, a] == final == sheet["final"]


@cache
def reviewed():
    sheets = json.loads(BOOK.read_text(), object_pairs_hook=_distinct)
    if not sheets or not all(_valid(sheet) for sheet in sheets.values()):
        raise ValueError("invalid archive decision")
    return sheets


def fields(sheet):
    t = sheet["verified"]
    return dict(home_score=t["final"][0], away_score=t["final"][1],
                home_score_90=t["regulation"][0] if t["extra"] else None,
                away_score_90=t["regulation"][1] if t["extra"] else None,
                home_score_et=t["extra"] and t["extra"][0], away_score_et=t["extra"] and t["extra"][1],
                home_penalty_score=t["kicks"] and t["kicks"][0], away_penalty_score=t["kicks"] and t["kicks"][1])


def _matches(sheet, season, match, row, provider, *, corrected=False):
    if (season != sheet["season"] or provider != sheet["provider"] or match.get("competitionId") != sheet["edition"]
            or (match.get("date"), match.get("team1"), match.get("team2"), match.get("round") or "")
            != (sheet["date"], sheet["home"], sheet["away"], sheet["round"])
            or match.get("country") != sheet["country"] or row["status"] != "finished" or row["decided_on_penalties"] or row["is_neutral"]
            or match.get("dateNote") or match.get("held") or match.get("heldGoals") or match.get("unparsedLabel")
            or (match.get("source") or {}).get("ft") is not None
            or [row["home_score"], row["away_score"]] != sheet["final"]
            or [row["home_score_et"], row["away_score_et"]] != sheet["final"]
            or [row["home_penalty_score"], row["away_penalty_score"]] != (sheet["kicks"] or [None, None])):
        return False
    goals = match.get("goals") or []
    return len(goals) == len(sheet["goals"]) and all(
        (g.get("minute"), g.get("player"), g.get("side"), g.get("score"))
        == (verified if corrected else minute, player, side, [h, a])
        and not g.get("scoreDisagreement")
        for g, (minute, player, side, h, a, verified) in zip(goals, sheet["goals"]))


def reordered(records, key, new_date):
    """Move one record in the descending day, ascending key archive order."""
    days = dict(records)
    if len(days) != len(records) or key not in days or not all(days.values()):
        return None
    def order(k):
        return -date.fromisoformat(days[k]).toordinal(), k
    if list(days) != sorted(days, key=order):
        return None
    days[key] = new_date
    return sorted(days, key=order)


def project(conn, season, matches, rows, provider_of):
    book = reviewed()
    candidates = {m["key"]: i for i, m in enumerate(matches) if m["key"] in book}
    moved = {k for k, s in book.items() if s["season"] == season and s["date"] != s["verified"]["date"]}
    if not candidates and not moved:
        return matches, rows, set(), set()
    stored = dict(conn.execute("""SELECT archive_key, match_date::text FROM core.matches
                     WHERE season_id=%s AND archive_key=ANY(%s) AND archive_key IS NOT NULL""",
                               (season, sorted(moved | set(candidates)))).fetchall())
    held = set(stored)
    reported = set()
    matches = list(matches)
    for key, index in candidates.items():
        sheet = book[key]
        match, row = matches[index], rows[index]
        if not _matches(sheet, season, match, row, provider_of(match)):
            # A return leg can arrive with the corrected clock already in the
            # source. Keep that evidence separate from our own projection.
            if ("first_leg" not in sheet or sheet["verified"]["date"] != sheet["date"]
                    or not _matches(sheet, season, match, row, provider_of(match), corrected=True)):
                continue
            reported.add(key)
        day = sheet["verified"]["date"]
        if key in stored and stored[key] != day:
            # Until the dated record has been repaired, its neighbours keep
            # their old positions too.
            continue
        if day != sheet["date"]:
            low, high = sorted((sheet["date"], day))
            indices = [i for i, m in enumerate(matches) if low <= (m.get("date") or "") <= high]
            sequence = reordered([(matches[i]["key"], matches[i]["date"]) for i in indices], key, day)
            if sequence is None or indices[-1] - indices[0] + 1 != len(indices):
                continue
            segment = {matches[i]["key"]: (matches[i], rows[i]) for i in indices}
            for i, k in zip(indices, sequence):
                matches[i], rows[i] = segment[k]
                if k in candidates:
                    candidates[k] = i
            index = candidates[key]
        held.discard(key)
        rows[index] = dict(row, **fields(sheet))
        matches[index] = dict(match, date=day, goals=[
            dict(goal, minute=proof[-1]) for goal, proof in zip(match.get("goals") or [], sheet["goals"])])
    for key in moved & held:
        if (key not in candidates or stored[key] != book[key]["date"]
                or matches[candidates[key]].get("date") != stored[key]):
            raise DisputedOrder(f"{key}: the corrected archive order cannot be verified")
    return matches, rows, held, reported
