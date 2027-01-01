"""Publish complete reviewed groups on an empty season, without reusing production IDs."""
from collections import Counter
import hashlib

from . import archive_cup_legs, archive_goal_pairs, archive_repeated_goals, archive_sides as sides, archive_stage_proof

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


def _groups(season=None):
    """The books bind each key to its reviewed companion and decision."""
    for pair in archive_goal_pairs._book()["pairs"]:
        if season is None or pair["season"] == season:
            yield (pair["origin"]["key"], pair["target"]["key"]), pair
    sheets = archive_cup_legs.book()["sheets"]
    for key, leg in sheets.items():
        if leg.kicks and (season is None or leg.season == season):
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
    if pair:
        for name in ("origin", "target"):
            game = pair[name]
            yield game["date"], game["country"], (game["home"], game["away"])
    else:
        for key in keys:
            leg = archive_cup_legs.book()["sheets"][key]
            yield leg.date, leg.country, leg.teams


def _fixture_index(groups):
    from itertools import product

    index = {}
    for keys, pair in groups:
        aliases = _aliases(keys, pair)
        for day, country, teams in _fixtures(keys, pair):
            labels = [aliases[sides._alias(country, team)] for team in teams]
            for names in product(*labels):
                index[day, country, frozenset(map(sides.normalize, names))] = keys
    return index


def _displaced(matches, goal_rows):
    """A raw sheet can return under a changed date, row number or season.

    A name or minute alone cannot identify a goal. In particular Mainz and
    Bayern had the same final score and scorer in minute eight in different years.
    Compare the running score too, or the complete signed cup chronology.
    """
    # A results file's directory can disagree with the actual match date.
    # Cross-season lookup can only hold a copy. Publication stays season-local.
    fixtures = _fixture_index(_groups())
    days = {day for day, _, _ in fixtures}
    pairs, legs, physical = {}, {}, {}
    for pair in archive_goal_pairs._book()["pairs"]:
        keys = pair["origin"]["key"], pair["target"]["key"]
        for line, copies, clock, player, _, h, a, _ in pair["goals"]:
            for row in (line, *copies):
                physical[pair["file"] + ".gz", pair["target"]["date"], row] = keys
            pairs[pair["file"] + ".gz", clock, h, a, player] = (pair["label"], {line, *copies}, keys)
    for k, leg in archive_cup_legs.book()["sheets"].items():
        keys = next(keys for keys, pair in _groups(leg.season) if not pair and k in keys)
        for row in leg.lines:
            physical[leg.file, leg.date, row] = keys
        legs[leg.file, leg.label_sha256] = leg, keys
    files = {f for f, *_ in (*pairs, *legs)}
    held = set()
    for match in matches:
        key = match["key"]
        if match.get("date") in days:
            clubs = frozenset(sides.normalize(match.get(k)) for k in ("team1", "team2"))
            group = fixtures.get((match["date"], match.get("country"), clubs))
            if group and key not in group:
                held.update((*group, key))
        for goal in match.get("goals") or ():
            file = goal.get("sourceFile")
            if file not in files:
                continue
            group = physical.get((file, goal.get("date"), goal.get("sourceRow")))
            if group and key not in group:
                held.update((*group, key))
                continue
            score = goal.get("score") or ()
            label = goal.get("match") or ""
            actor = hashlib.sha256((goal.get("player") or "").encode()).hexdigest()
            proof = pairs.get((file, str(goal.get("minute")), *score, actor))
            if proof:
                name, lines, keys = proof
                if key not in keys and (label == name or goal.get("sourceRow") in lines):
                    held.update((*keys, key))
                continue
            cup = legs.get((file, hashlib.sha256(label.encode()).hexdigest()))
            if cup and key not in cup[1]:
                leg, keys = cup
                raw = goal_rows(match, *leg.owners)
                events = [(i, t, m, added, n, h, a, team, disputed, None)
                          for team, i, m, added, n, h, a, t, disputed in raw]
                if (goal.get("date") == leg.date or goal.get("sourceRow") in leg.lines
                        or archive_stage_proof._goals(leg, events, leg.owners)):
                    held.update((*keys, key))
                    break
    return held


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


def prepare(loader, season, competitions, matches, rows, provider_of, empty, lock, goal_rows):
    """Decide whole groups before any normal team or round creation, in preview and write."""
    ready = {}
    groups = list(_groups(season))
    held = _displaced(matches, goal_rows)
    if not groups:
        return ready, held
    counts = Counter(m["key"] for m in matches)
    editions = {c["id"]: c for c in competitions}
    source = {m["key"]: (m, r) for m, r in zip(matches, rows, strict=True)}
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
