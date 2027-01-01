"""In-memory query responses and writes for the forecast tests."""

from contextlib import contextmanager

from vega import forecast


class Rows:
    def __init__(self, rows=(), copies=None):
        self.rows, self.copies = list(rows), copies

    def fetchall(self):
        return list(self.rows)

    def fetchone(self):
        return self.rows[0] if self.rows else None

    @contextmanager
    def copy(self, sql):
        written = self.copies.setdefault(" ".join(sql.split()), [])
        yield type("Copy", (), {"write_row": staticmethod(written.append)})


class Base:
    """Answer the first matching query fragment or predicate. A callable answer reads the bound parameters."""

    def __init__(self, reads):
        self.reads, self.statements, self.copies = reads, [], {}

    @contextmanager
    def transaction(self):
        yield

    def cursor(self):
        return Rows(copies=self.copies)

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        self.statements.append((text, params))
        for key, answer in self.reads.items():
            matches = key(sql, text) if callable(key) else key in text
            if matches:
                return Rows(answer(params) if callable(answer) else answer)
        return Rows()


def lineup_base(observed, fixtures, ratings, now, model_id, *, enabled, usuals, starters, measured=(), players=()):
    return Base({
        "FROM core.matches m JOIN agg.team_elo eh": observed,
        "th.is_national IS TRUE": (),
        (lambda sql, _: sql is forecast.SEASON): fixtures,
        "FROM agg.team_power": ratings,
        (lambda _, text: text == "SELECT now()"): [(now,)],
        "FROM agg.lineup_models": [(45.0,)] if enabled else (),
        "FROM agg.lineup_usuals": usuals,
        "FROM agg.match_probable_lineup_players": starters,
        "FROM agg.player_level": measured,
        "FROM agg.player_power": players,
        "INSERT INTO agg.forecast_models": [(model_id,)],
    })
