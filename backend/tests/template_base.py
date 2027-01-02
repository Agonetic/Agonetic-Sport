"""A suite's base as `store.migrate` leaves a new one, cloned from a template instead of the migrations replayed.

  cls.db = fresh(DSN)                    # in setUpClass: in place of connect_local, DROP SCHEMA ... CASCADE and migrate
  type(self).db = fresh(DSN, self.db)    # in setUp, for a class that starts every test on a new base

The first call on a server migrates a template once (vega_v2_template_migrated_<key of backend/sql>, about 5 s); every
call then drops the suite's own database, sessions left on it included, and creates it again from the template
(CREATE DATABASE ... TEMPLATE: about 0.1 s against 4.8 s for the 189 files, PostgreSQL 16 on 28 Nov 2026), and returns
a new connection to it. The template lives as long as the files of backend/sql are the same: another key, another
template, and the older one is dropped. The role needs CREATEDB, as backend/ci/test_databases.py does.

Failure modes: backend/tests/test_template_base.py.
"""

import atexit
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import quote, urlparse

SQL = Path(__file__).resolve().parents[1] / "sql"
PREFIX = "vega_v2_template_"
# One builder at a time on a server, and no template dropped under a clone being made.
LOCK = "SELECT pg_advisory_lock(hashtextextended('vega_v2_template', 0))"
spent = {"built": 0.0, "clones": 0, "cloning": 0.0}

# Explicit disposable test-database prefixes accepted by destructive DROP/CREATE helpers (PR #361 Codex P1).
# Non-test local/dev names such as vega_v2_local (backend/README.md), vega_v2_dev, vega_v2_prod, vega_v2_staging
# are strictly rejected.
_DISPOSABLE_TEST_PREFIXES = (
    "vega_v2_panna_",
    "vega_v2_reep_",
    "vega_v2_p2b_",
    "vega_v2_p2c_",
    "vega_v2_hf_",
    "vega_v2_ta_",
    "vega_v2_tb_",
    "vega_v2_tc_",
    "vega_v2_td_",
)


def is_disposable_test_db_name(name: str) -> bool:
    """Return True only for explicit disposable test database names (never vega_v2_local / dev / prod / staging)."""
    if not name or not re.fullmatch(r"vega_v2_[a-z0-9_]+", name) or name.startswith(PREFIX):
        return False
    if name.endswith("_test") or "_test_" in name or name.endswith("_e2e") or "_e2e_" in name:
        return True
    return any(name == p or name.startswith(p) for p in _DISPOSABLE_TEST_PREFIXES)


def is_disposable_local_dsn(dsn: str, *, exact: tuple[str, ...] = (), prefixes: tuple[str, ...] = ()) -> bool:
    """Validate that `dsn` points to localhost and an allowed disposable test database name."""
    target = urlparse(dsn or "")
    if target.scheme not in ("postgres", "postgresql") or target.hostname not in ("localhost", "127.0.0.1", "::1"):
        return False
    name = target.path.lstrip("/")
    if not is_disposable_test_db_name(name):
        return False
    if not exact and not prefixes:
        return True
    return (name in exact) or any(name.startswith(p) for p in prefixes)


def role_dsn(dsn, role="vega_collect", *, dry_run=False):
    """libpq ignores PGOPTIONS when the role already sets options in the URL."""
    options = f"-c role={role}"
    if dry_run:
        options += " -c default_transaction_read_only=on"
    return dsn + ("&" if "?" in dsn else "?") + "options=" + quote(options)


def repair_env(dsn, *, dry_run):
    """A two-role repair opens the calculator separately from the collector."""
    return dict(os.environ, V2_DATABASE_URL=role_dsn(dsn, dry_run=dry_run),
                V2_CALC_DATABASE_URL=role_dsn(dsn, "vega_calc", dry_run=dry_run))


def other_connection(case, dsn):
    from vega.store import connect_local

    conn = connect_local(dsn)
    case.addCleanup(conn.close)
    return conn


def plan_nodes(plan):
    """Walk a JSON EXPLAIN plan in display order, visiting parents first."""
    yield plan
    for child in plan.get("Plans") or ():
        yield from plan_nodes(child)


def migrations_key(directory=SQL):
    """The files `store.migrate` applies, by name and bytes: another key as soon as one is added, renamed or edited."""
    seen = hashlib.sha256()
    for path in sorted(p for p in Path(directory).glob("*.sql") if "vector_optional" not in p.name):
        seen.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return seen.hexdigest()[:16]


def clone(dsn, kind, key, build, previous=None):
    """A new connection to the database of `dsn`, dropped and created again from the template `build` filled.

    `build(connection)` runs once for a `kind` and a `key`, on an empty database that becomes the template only if it
    returns; the templates of the same kind under another key are dropped. `previous`, the caller's connection to the
    database, is closed first.
    """
    import psycopg
    from vega.store import StoreError, connect_local

    target = urlparse(dsn)
    name = target.path[1:]
    if (
        target.scheme not in ("postgres", "postgresql")
        or target.hostname not in ("127.0.0.1", "localhost", "::1")
        or not is_disposable_test_db_name(name)
        or target.query
    ):
        raise StoreError("LOCAL_V2_DATABASE_REQUIRED")
    if not re.fullmatch(r"[a-z]+", kind) or not re.fullmatch(r"[0-9a-f]{16}", key):
        raise ValueError("a template is named by a kind in lower-case letters and a key of 16 hexadecimal digits")
    template, building = f"{PREFIX}{kind}_{key}", f"{PREFIX}{kind}_building"
    if previous is not None:
        previous.close()
    started = time.monotonic()
    with psycopg.connect(target._replace(path="/postgres").geturl(), autocommit=True) as admin:
        admin.execute(LOCK)
        if not admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (template,)).fetchone():
            stale = admin.execute(
                "SELECT datname FROM pg_database WHERE starts_with(datname, %s)", (f"{PREFIX}{kind}_",)).fetchall()
            for (other,) in stale:
                admin.execute(f'DROP DATABASE IF EXISTS "{other}" WITH (FORCE)')
            admin.execute(f'CREATE DATABASE "{building}"')
            try:
                with connect_local(target._replace(path="/" + building).geturl()) as db:
                    build(db)
            except BaseException:
                admin.execute(f'DROP DATABASE IF EXISTS "{building}" WITH (FORCE)')
                raise
            admin.execute(f'ALTER DATABASE "{building}" RENAME TO "{template}"')
            spent["built"] += time.monotonic() - started
            started = time.monotonic()
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    spent["clones"] += 1
    spent["cloning"] += time.monotonic() - started
    return connect_local(dsn)


def fresh(dsn, previous=None):
    """A new connection to the suite's database as `store.migrate` leaves a new one (every file but the optional one)."""
    from vega.store import migrate

    return clone(dsn, "migrated", migrations_key(), migrate, previous)


def require_local_database(dsn, path, error):
    target = urlparse(dsn)
    if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != path:
        raise RuntimeError(error)


def seed_seasons(db, *labels):
    from vega.store import Store

    with db.transaction():
        for label in labels:
            Store(db).season(label)


def _require_empty(db, error="test DB must be empty"):
    if db.execute(
        "SELECT to_regnamespace('core') IS NULL AND to_regnamespace('agg') IS NULL AND to_regnamespace('ops') IS NULL"
    ).fetchone()[0] is not True:
        raise RuntimeError(error)


def rollback_database(case, dsn, expected, error, *extra):
    """Run only the selected migrations, rolling the whole class back even if setup fails."""
    import psycopg

    require_local_database(dsn, "/" + expected, error)
    db = psycopg.connect(dsn)
    case.addClassCleanup(db.close)
    case.addClassCleanup(db.rollback)
    _require_empty(db)
    for name in ("001_core.sql", "002_aggregates.sql", "003_ops.sql", *extra):
        db.execute((SQL / name).read_text(encoding="utf-8"))
    return db


def aggregate_test_dsn(dsn):
    """Gate aggregate test discovery. fresh() separately enforces disposable database names."""
    if not dsn:
        return False
    u = urlparse(dsn)
    return u.hostname in ("127.0.0.1", "localhost", "::1") and u.path.startswith("/vega_v2_")


class FreshAggregate:
    @classmethod
    def setUpClass(cls):
        cls.db = fresh(cls.dsn)
        cls.x = cls.db.execute

    @classmethod
    def tearDownClass(cls):
        try:
            cls.db.execute("DROP SCHEMA IF EXISTS api, ops, agg, core CASCADE")
        finally:
            cls.db.close()


class DropSchemasSeparately:
    @classmethod
    def tearDownClass(cls):
        try:
            for schema in ("api", "ops", "agg", "core"):
                cls.db.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        finally:
            cls.db.close()


class DropSchemas:
    _drop = "DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE"

    @classmethod
    def tearDownClass(cls):
        cls.db.execute(cls._drop)
        cls.db.close()


class DropShadowSchemas(DropSchemas):
    _drop = "DROP SCHEMA IF EXISTS ml_shadow,api,ops,agg,core CASCADE"


class FreshEmpty(DropSchemas):
    _drop = "DROP SCHEMA IF EXISTS ops,agg,core CASCADE"

    @classmethod
    def fresh_empty(cls, dsn, error="test DB must be empty"):
        """Refuse to replace an occupied database. The caller checks its exact name first."""
        from vega.store import connect_local

        previous = connect_local(dsn)
        try:
            _require_empty(previous, error)
            cls.db = fresh(dsn, previous)
        finally:
            if not previous.closed:
                previous.close()


class ResetRoleAndDropSchemas:
    @classmethod
    def tearDownClass(cls):
        cls.db.execute("RESET ROLE")
        cls.db.execute("DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE")
        cls.db.close()


@atexit.register
def report():
    if spent["clones"]:
        built = f", template built in {spent['built']:.1f} s" if spent["built"] else ""
        print(f"template_base: {spent['clones']} bases cloned in {spent['cloning']:.1f} s{built}", file=sys.stderr)


def database_now(db):
    """The database's time in UTC, once this machine's clock has reached it.

    What a test stamps with it is then checked against datetime.now(). A database in a virtual machine can be some tens of
    milliseconds ahead: its stamps would be "in the future". In CI both read the same clock, and nothing is waited for.
    """
    now = db.execute("SELECT clock_timestamp()").fetchone()[0].astimezone(timezone.utc)
    ahead = (now - datetime.now(timezone.utc)).total_seconds()
    if ahead > 1:
        raise RuntimeError(f"the test database's clock is {ahead:.1f} s ahead of this machine's")
    if ahead > 0:
        time.sleep(ahead + 0.001)
    return now
