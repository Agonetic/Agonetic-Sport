"""Shared database setup for the scoring and publication tests in Lots 3 and 4."""

from contextlib import contextmanager
import os

MODELS_DSN = os.environ.get("VEGA_V2_MODELS_TEST_DSN")
DSN = MODELS_DSN or os.environ.get("VEGA_V2_LOT0_TEST_DSN")


@contextmanager
def scoring_fixture():
    """Clone the CI schema or use the existing Lot 0 schema. Roll back either way."""
    import psycopg
    from template_base import fresh

    with (fresh(MODELS_DSN) if MODELS_DSN else psycopg.connect(DSN)) as conn:
        conn.autocommit = False
        try:
            cur = conn.cursor()
            cur.execute("INSERT INTO core.countries(code, name_fr) VALUES ('FRA', 'France') ON CONFLICT DO NOTHING")
            yield conn, cur
        finally:
            conn.rollback()
