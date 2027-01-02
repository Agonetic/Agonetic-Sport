"""Squads and disposable grading sessions shared by the three grade fixtures."""

from urllib.parse import urlparse

from template_base import fresh

SQUAD = (("G", 11), ("D", 32), ("D", 33), ("D", 34), ("D", 35), ("M", 62), ("M", 63), ("M", 64), ("M", 65), ("O", 92), ("O", 93))


def grade_database(case, dsn, seasons):
    target = urlparse(dsn)
    if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_grades_test":
        raise RuntimeError("dedicated local grades DB required")
    from vega.store import Store

    db = fresh(dsn)
    case.addClassCleanup(db.close)
    with db.transaction():
        for label in seasons:
            Store(db).season(label)
    return db


def squads(x, teams):
    for team in teams:
        x("INSERT INTO core.teams(id,name) VALUES(%s,%s)", (team, f"Club {team}"))
        for slot in range(len(SQUAD)):
            player = team * 100 + slot
            x("INSERT INTO core.players(id,name) VALUES(%s,%s)", (player, f"P{player}"))


def open_grade_roles(case, dsn):
    from vega.store import connect_local

    calc = case.calc = connect_local(dsn)
    case.addClassCleanup(calc.close)
    calc.execute("SET ROLE vega_calc")
    case.read = connect_local(dsn)
    case.addClassCleanup(case.read.close)
    case.read.execute("SET ROLE vega_read")
    return calc
