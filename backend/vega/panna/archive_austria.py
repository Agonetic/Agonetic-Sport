"""One reviewed World Club Ratings season that inherited a foreign edition.

The original team links must never be renamed or moved. Use the already
registered Austrian clubs and the native goal-group keys. The only new
fixture is the one the original partial name match had consumed.
"""

from collections import defaultdict
from functools import cache
import hashlib
import json
from typing import NamedTuple

from . import archive_sides as sides


BOOK = sides.BOOK.with_name("reviewed_archive_austria.json")
_PROOF = "5622d4069fb91163305970e2812350b7da8db3a304e23a1960193704f05fec95"
_SEASON = "2003/2004"
_GERMAN = "engsoccerdata/germany2/2/2003"
_ORIGIN = "r:" + _GERMAN + ":37"
_EDITION = "g:aut-bundesliga"
_NEW = _EDITION + ":2003-09-13:881"
_FEED = "aut-bundesliga.csv.gz"
_DE = dict(id=_GERMAN, name="Allemagne · Division 2 · 2", country="Allemagne")
_AT = dict(id=_EDITION, name="Bundesliga", country="Autriche")


class Unverified(ValueError):
    """The reviewed source, calendar, owners or stored facts changed."""


class Fixture(NamedTuple):
    mid: int | None
    key: str
    home: str
    away: str
    goals: list

    @property
    def date(self):
        return self.key.split(":")[2]

    @property
    def score(self):
        away = sum(g[-1] for g in self.goals)
        return [len(self.goals) - away, away]

    def timeline(self):
        score = [0, 0]
        for line, minute, player, side in self.goals:
            score[side] += 1
            yield dict(date=self.date, match=f"{self.home} vs. {self.away} {self.score[0]}:{self.score[1]}",
                       team=(self.home, self.away)[side], minute=minute, player=player, score=list(score),
                       sourceSeason="2003-2004", sourceFile=_FEED, sourceRow=line, side=("home", "away")[side])


@cache
def _book():
    raw = BOOK.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _PROOF:
        raise Unverified("unreviewed archive season")
    data = json.loads(raw)
    fixtures = {item[1]: Fixture(*item) for item in data["fixtures"]}
    if (len(fixtures) != 163 or {f.key for f in fixtures.values() if f.mid is None} != {_NEW}
            or len({f.mid for f in fixtures.values()}) != len(fixtures)
            or len({g[0] for f in fixtures.values() for g in f.goals}) != 481):
        raise Unverified("incomplete archive proof")
    return fixtures, data["clubs"]


def _appearance(m):
    return (m["key"] == _ORIGIN or m["key"].startswith(_EDITION + ":") or m["competitionId"] == _EDITION
            or any(g.get("sourceFile") == _FEED for g in m.get("goals") or ()))


def _records(matches, original):
    fixtures, _ = _book()
    records = [m for m in matches if _appearance(m)]
    rows = {m["key"]: m for m in records}
    expected = {_ORIGIN, *fixtures}
    if original:
        expected.remove(_NEW)
    if len(records) != len(expected) or rows.keys() != expected:
        raise Unverified("incomplete Austrian archive season")
    for key, row in rows.items():
        german = key == _ORIGIN
        competition = _DE if german or original else _AT
        if german:
            day, home, away, score = "2003-09-12", "Wacker Burghausen", "Rot Weiss Ahlen", [0, 1]
            goals = list(fixtures[_NEW].timeline()) if original else None
            source = dict(status=None, ft=score, et=None, p=None, neutral=False, nonmatch=None)
        else:
            f = fixtures[key]
            day, home, away, score = f.date, f.home, f.away, f.score
            goals, source = list(f.timeline()), None
        if row != dict(key=key, competitionId=competition["id"], competition=competition["name"],
                       country=competition["country"], date=day, dateNote=False, round="", team1=home,
                       team2=away, score=score, notes=[], goals=goals, source=source):
            raise Unverified("archive evidence changed for " + key)
    return rows


def project(data):
    """Fail closed for any country transfer. Only the complete reviewed
    cohort can be detached, using the goal reader's own keys and order."""
    native = data.get("detached")
    if not native:
        if data.get("season") == _SEASON and any(_appearance(m) for m in data["matches"]):
            _records(data["matches"], False)
        return data
    fixtures, _ = _book()
    groups = sorted([k, [g[0] for g in f.goals]] for k, f in fixtures.items())
    if (data["season"] != _SEASON or native["competitions"] != [_AT]
            or sorted(native["groups"]) != groups or _DE not in data["competitions"]
            or any(c["id"] == _EDITION for c in data["competitions"])):
        raise Unverified("goal-only archive groups inherited a different country")
    rows = _records(data["matches"], True)
    source = rows[_ORIGIN]
    restored = fixtures[_NEW]
    new = dict(source, key=_NEW, date=restored.date, team1=restored.home, team2=restored.away, source=None)
    source["goals"] = None
    for m in [new, *(rows[key] for key in fixtures if key != _NEW)]:
        m.update(competitionId=_EDITION, competition=_AT["name"], country=_AT["country"])
    # The legacy ordering is descending date, then archive key. Insert
    # immediately after the preceding native group; never resort unrelated rows.
    anchor = _EDITION + ":2003-09-13:880"
    pos = next(i for i, m in enumerate(data["matches"]) if m["key"] == anchor)
    data["matches"].insert(pos + 1, new)
    data["competitions"].append(dict(_AT))
    del data["detached"]
    return data
