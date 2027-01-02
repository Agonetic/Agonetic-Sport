"""The session lock shared by the native sync and its repair commands."""

from contextlib import contextmanager

LOCK = "hashtextextended('vega_v2_panna_sync', 0)"


@contextmanager
def repair_lock(conn, lock=LOCK):
    acquired = conn.execute(f"SELECT pg_try_advisory_lock({lock})").fetchone()[0]
    try:
        yield acquired
    finally:
        if acquired and not conn.closed:
            conn.execute(f"SELECT pg_advisory_unlock({lock})")
