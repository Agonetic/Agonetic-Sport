"""Publish complete reviewed groups on an empty season, without reusing production IDs."""
from collections import Counter
import hashlib

from . import archive_cup_legs, archive_goal_pairs, archive_repeated_goals, archive_sides as sides

# Exact ordered [edition, source match] pairs, including goal source coordinates.
# Index by the receiving result or return leg. Never authorize a member in isolation.
_INPUTS = {
    "r:deutschland/1976-77/de.1:17": "a3d59f33ec58623708c3505e0a06f125434e370f0f0a51b039061453cb80e543",
    "r:deutschland/1977-78/de.1:292": "f7d4078fa79d3ea69cf0f0c4393d6faaac9b29fe47f5472b0fcfc374957071fd",
    "r:deutschland/1978-79/de.1:38": "2495338b33eb1f726a5d5230bf7ce88fe402dd25fe26862b6b3a4c87fa1b6711",
    "r:england/2002-03/eng.1:259": "73fc6300144df34073f55886b6b98ab1a790c667308e3ee401b37cfd3df7c45c",
    "r:england/2004-05/eng.1:71": "0c4506beada08ab486a090421e63a2fe4606130555f76f9a25d8330cf706819e",
    "r:engsoccerdata/france/all/2012:375": "56347450bc1355d09c982779455882283d7372df0da2537cc1a1b89bbea1c63a",
    "r:2018-19/at.1:86": "f18a689e4d816cdd60a72e0d699a863e94fe7337478faa34a9b9d719c7edb40d",
    "r:2018-19/be.1:15": "186c7b49bf0a5cf3e2ecb565e330aaeda731428e6f59b2accf80703ec6867f34",
    "r:2019-20/de.1:172": "015072a084a30dd4abdbff6f5b589737f1b1093f4a6fd8c8d6b0b3f0c34180c6",
    "r:2020-21/at.1:144": "affdc782d81ca322590f0e9d197aa6b640fb9067b445f6d770e3698186d111c1",
    "r:2020-21/sco.1:145": "38b15ec0613fa07224e9b4eb10db1189683e3a5a1d9ef4e3b37a04c3c401b8bb",
    "g:dfb-pokal:1972-06-10:345": "85f255b33336f2b04dcb298e89ac66521160fe31d0bf07199cc09087256f6037",
    "g:esp-copa-del-rey:2020-01-11:1420": "2db0de6e467623129d4b909054a641b825b1ca492665c4c66119601d8fdc1896",
}
_PHASES = ("home_score_90", "away_score_90", "home_score_et", "away_score_et",
           "home_penalty_score", "away_penalty_score")


def _groups(season):
    """The books bind each key to its reviewed companion and decision."""
    for pair in archive_goal_pairs._book()["pairs"]:
        if pair["season"] == season:
            yield (pair["origin"]["key"], pair["target"]["key"]), pair
    sheets = archive_cup_legs.book()["sheets"]
    for key, leg in sheets.items():
        if leg.season == season and leg.kicks:
            yield ((leg.first, key) if leg.first else (key,)), None


def _aliases(keys, pair):
    if pair:
        clubs = archive_goal_pairs._book()["clubs"]
        return {sides._alias(game["country"], game[side]): (game[side], clubs[str(owner)][0])
                for game in (pair["origin"], pair["target"])
                for side, owner in zip(("home", "away"), game["ids"], strict=True)}
    book = archive_cup_legs.book()
    leg = book["sheets"][keys[-1]]
    return {k: (team, book["clubs"][k][2]) for team in leg.teams
            for k in [sides._alias(leg.country, team)]}


def _fixtures(keys, pair):
    """Match dates and clubs even when the file renumbers rows or reverses the sides."""
    if pair:
        for name in ("origin", "target"):
            game = pair[name]
            yield game["date"], game["country"], (game["home"], game["away"])
    else:
        for key in keys:
            leg = archive_cup_legs.book()["sheets"][key]
            yield leg.date, leg.country, leg.teams


def _sources(keys, pair):
    if pair:
        lines = {n for line, copies, *_ in pair["goals"] for n in [line, *copies]}
        yield pair["file"] + ".gz", pair["target"]["date"], hashlib.sha256(pair["label"].encode()).hexdigest(), lines
    else:
        for key in keys:
            leg = archive_cup_legs.book()["sheets"][key]
            yield leg.file, leg.date, leg.label_sha256, set(leg.lines)


def _other_keys(keys, pair, matches):
    """Catch detached copies, including a de-duplicated goal under another physical line."""
    fixtures = {(day, country, frozenset(map(sides.normalize, teams)))
                for day, country, teams in _fixtures(keys, pair)}
    sources = {(file, day): (label, lines) for file, day, label, lines in _sources(keys, pair)}
    days = {day for day, _, _ in fixtures}
    for match in matches:
        if match["key"] in keys:
            continue
        if match.get("date") in days:
            clubs = frozenset(sides.normalize(match.get(k)) for k in ("team1", "team2"))
            if (match["date"], match.get("country"), clubs) in fixtures:
                yield match["key"]
                continue
        for goal in match.get("goals") or ():
            proof = sources.get((goal.get("sourceFile"), goal.get("date")))
            if proof and (goal.get("sourceRow") in proof[1]
                          or hashlib.sha256((goal.get("match") or "").encode()).hexdigest() == proof[0]):
                yield match["key"]
                break


def _project(keys, pair, source):
    if pair:
        old, new = keys
        origin, first = source[old]
        target, second = source[new]
        goals = [goal | dict(side=review[4])
                 for goal, review in zip(origin["goals"], pair["goals"], strict=True)]
        return {old: (origin | dict(goals=[]), first), new: (target | dict(goals=goals), second)}
    sheets = archive_cup_legs.book()["sheets"]
    return {k: (source[k][0], source[k][1] | dict(zip(_PHASES, sheets[k].phases, strict=True))) for k in keys}


def prepare(loader, season, competitions, matches, rows, provider_of, empty, lock):
    """Decide whole groups before any normal team or round creation, in preview and write."""
    ready, held = {}, set()
    groups = list(_groups(season))
    if not groups:
        return ready, held
    counts = Counter(m["key"] for m in matches)
    editions = {c["id"]: c for c in competitions}
    source = {m["key"]: (m, r) for m, r in zip(matches, rows, strict=True)}
    for keys, pair in groups:
        others = set(_other_keys(keys, pair, matches))
        if others:
            held.update(others)
            held.update(keys)
    for keys, pair in groups:
        if not empty or any(k in held or counts[k] != 1 for k in keys):
            continue
        inputs = [[editions[source[k][0]["competitionId"]], source[k][0]] for k in keys]
        expected = [pair[t]["source"] for t in ("origin", "target")] if pair else ["worldclub"] * len(keys)
        if (sides._digest(inputs) != _INPUTS[keys[-1]]
                or [provider_of(m) for _, m in inputs] != expected):
            continue
        aliases = _aliases(keys, pair)
        if (len(aliases) == (4 if pair else 2)
                and archive_repeated_goals.clear_owners(loader, season, keys, aliases, lock)):
            ready.update(_project(keys, pair, source))
    return ready, held
