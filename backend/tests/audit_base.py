"""Disposable databases for the calculation audits."""

from template_base import fresh, is_disposable_local_dsn


def open_audit_database(dsn, kind, add_cleanup):
    if not is_disposable_local_dsn(dsn, exact=(f"vega_v2_{kind}_test",)):
        raise RuntimeError(f"dedicated local {kind} DB required")
    db = fresh(dsn)
    # A fixture failure must still close the connection and leave the schemas empty.
    add_cleanup(db.close)
    add_cleanup(db.execute, "DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE")
    return db
