"""Shared database and model inputs for the breakout calculation and publication tests."""

import os

from template_base import fresh, is_disposable_local_dsn
from vega import breakout

DSN = os.getenv("VEGA_V2_SOURCES_TEST_DSN")
PARAMS = dict(season=2030, minutes=breakout.MIN_MINUTES, top=breakout.TOP_SHARE,
              regulars=breakout.MIN_REGULARS, age=breakout.MAX_AGE)


def breakout_database(case):
    if not is_disposable_local_dsn(DSN, exact=("vega_v2_sources_test",)):
        raise RuntimeError("local disposable database required")
    db = fresh(DSN)
    case.addClassCleanup(db.close)
    return db
