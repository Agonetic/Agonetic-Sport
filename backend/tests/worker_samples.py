"""Offline inputs shared by worker CLI, dispatcher and regional schedule tests."""

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import patch


class EmptyCursor:
    def __init__(self, value=0):
        self.value = value

    def fetchone(self):
        return (self.value,)

    def fetchall(self):
        return []

    def __iter__(self):
        return iter(())


class EmptyConnection:
    closed = False

    def execute(self, sql, params=None):
        return EmptyCursor()

    def close(self):
        self.closed = True


class LockConnection(EmptyConnection):
    """The CLI can read its advisory lock, but no other scalar results."""

    def __init__(self, *, acquired=False):
        self.acquired = acquired

    def execute(self, sql, params=None):
        return EmptyCursor(self.acquired if "pg_try_advisory_lock" in str(sql) else None)


class SeasonConnection(EmptyConnection):
    """The 2026 season, with optional country rows for regional scheduling."""

    def __init__(self, editions=()):
        self.editions = editions

    def execute(self, sql, params=None):
        if "SELECT DISTINCT season_id FROM core.matches" in str(sql):
            return SimpleNamespace(fetchall=lambda: [(2026,)])
        if "SELECT cs.id, c.country_code" in str(sql):
            return SimpleNamespace(fetchall=lambda: list(self.editions))
        return super().execute(sql, params)

    def transaction(self):
        return nullcontext()


def idle_client():
    return SimpleNamespace(wait_seconds=lambda: 0.0, cooldown_seconds=lambda: 0.0)


@contextmanager
def readiness(*, seasons=(), stale=(), elo=False):
    """Control the daily work queues independently of rounds and projections."""
    with (
        patch("vega.worker.due_seasons", return_value=list(seasons)),
        patch("vega.worker.elo_due", return_value=elo),
        patch("vega.actions.pending", return_value=[]),
        patch("vega.lineup.usuals_due", return_value=[]),
        patch("vega.power.stale_rankings", return_value=list(stale)),
    ):
        yield
