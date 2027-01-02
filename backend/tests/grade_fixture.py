"""Squads and disposable grading sessions shared by the three grade fixtures."""


from template_base import fresh, require_local_database, seed_seasons

SQUAD = (("G", 11), ("D", 32), ("D", 33), ("D", 34), ("D", 35), ("M", 62), ("M", 63), ("M", 64), ("M", 65), ("O", 92), ("O", 93))


def grade_database(case, dsn, seasons):
    require_local_database(dsn, "/vega_v2_grades_test", "dedicated local grades DB required")
    db = fresh(dsn)
    case.addClassCleanup(db.close)
    seed_seasons(db, *seasons)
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
