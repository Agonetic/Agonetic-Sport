"""Observe queries sent through a real test connection without intercepting its transactions."""


class SqlRecorder:
    def __init__(self, conn):
        self.conn = conn
        self.queries = []

    def execute(self, query, *args, **kwargs):
        self.queries.append(str(query))
        return self.conn.execute(query, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.conn, name)
