"""Canonical plans and verified receipts shared by archive import and reviewed goal repairs."""
import hashlib
import json


class ArchiveError(RuntimeError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def store_plan(conn, approved):
    """Keep a plan's exact canonical bytes in ops.archive_plans under their SHA-256 (migration 134); returns it."""
    body = canonical(approved) + "\n"
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    with conn.transaction():
        conn.execute("INSERT INTO ops.archive_plans(sha256, plan) VALUES (%s, %s) ON CONFLICT (sha256) DO NOTHING", (digest, body))
    return digest


def _stored(conn, digest):
    row = conn.execute("SELECT plan, applied_at FROM ops.archive_plans WHERE sha256 = %s", (digest,)).fetchone()
    if row is None or hashlib.sha256(row[0].encode("utf-8")).hexdigest() != digest:
        raise ArchiveError(f"no stored plan {digest}")
    return json.loads(row[0]), row[1]
