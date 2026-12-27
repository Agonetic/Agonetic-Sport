"""Strict player-name matches, and the ordered, retried deletions of `agg.*` rows shared by the loaders and the merges."""

import json
import random
import sys
import time

import psycopg
from psycopg import sql

from .reconcile import (
    _is_abbreviated_player_name,
    _name_tokens,
    _player_names_compatible,
)


_AGG_TX_MAX_RETRIES = 6


def _given_name_prefix_match(name_a: str | None, name_b: str | None, *, allow_two_token: bool = False) -> bool:
    """True for non-abbreviated given-name prefix pairs sharing exact surname(s) (e.g. Alex <-> Alexander Timossi Andersson — PN-76)."""
    if not name_a or not name_b:
        return False
    if _is_abbreviated_player_name(name_a) or _is_abbreviated_player_name(name_b):
        return False
    ta = _name_tokens(name_a)
    tb = _name_tokens(name_b)
    if len(ta) != len(tb) or len(ta) < 2:
        return False
    if ta[1:] != tb[1:]:
        return False
    if len(ta) == 2 and not (allow_two_token and len(ta[1]) >= 4):
        return False
    g1, g2 = ta[0], tb[0]
    if min(len(g1), len(g2)) < 3:
        return False
    return g1.startswith(g2) or g2.startswith(g1)


def _names_match_strict(name_a: str | None, name_b: str | None, *, allow_two_token_prefix: bool = False) -> bool:
    """Strict order-aware player name compatibility with 3-token East Asian cyclic rotations & given-name prefix (PN-46 / PN-63 / PN-76)."""
    if not name_a or not name_b:
        return False
    if _player_names_compatible(name_a, name_b, same_shirt=False, allow_skeleton=True):
        return True
    return _given_name_prefix_match(name_a, name_b, allow_two_token=allow_two_token_prefix)


def _chunked(seq, size: int):
    step = max(1, int(size))
    for i in range(0, len(seq), step):
        yield seq[i:i + step]


def _load_agg_table_pks(agg_target) -> dict[str, list[str]]:
    """Inspect actual primary key column orders for all `agg.*` base tables (PN-71)."""
    out: dict[str, list[str]] = {}
    for tname, cols in agg_target.execute(
        """SELECT c.relname, array_agg(a.attname::text ORDER BY u.ord)
           FROM pg_index ix
           JOIN pg_class c ON c.oid = ix.indrelid
           JOIN pg_namespace n ON n.oid = c.relnamespace
           JOIN unnest(ix.indkey) WITH ORDINALITY u(attnum, ord) ON u.ord <= ix.indnkeyatts
           JOIN pg_attribute a ON a.attrelid = ix.indrelid AND a.attnum = u.attnum
           WHERE n.nspname = 'agg' AND ix.indisprimary
           GROUP BY c.relname"""
    ).fetchall():
        out[str(tname)] = [str(c) for c in cols]
    return out


def _pk_order_sql(pk_cols: list[str], alias: str = "t") -> sql.Composed:
    return sql.SQL(", ").join(
        sql.SQL("{a}.{c}").format(a=sql.Identifier(alias), c=sql.Identifier(c)) for c in pk_cols
    )


def _delete_agg_pk_ordered(
    agg_target,
    sch_id: sql.Identifier,
    tbl_id: sql.Identifier,
    alias: str,
    pk_cols: list[str],
    where_sql: sql.Composable,
    params: tuple,
    *,
    for_update_of: bool = False,
    returning_season: bool = False,
):
    """Execute a PK-ordered FOR UPDATE + DELETE on `agg.{tbl}` joining by actual PK columns
    (immune to PostgreSQL EPQ ctid movement under concurrent UPDATE / ON CONFLICT DO UPDATE — PN-71).
    Every `agg.*` table has a primary key.
    """
    a_id = sql.Identifier(alias)
    lock_clause = sql.SQL("FOR UPDATE OF {a}").format(a=a_id) if for_update_of else sql.SQL("FOR UPDATE")
    pk_sel = sql.SQL(", ").join(
        sql.SQL("{a}.{c}").format(a=a_id, c=sql.Identifier(c)) for c in pk_cols
    )
    pk_join = sql.SQL(" AND ").join(
        sql.SQL("tgt.{c} = d.{c}").format(c=sql.Identifier(c)) for c in pk_cols
    )
    ret_sql = sql.SQL(" RETURNING tgt.season_id") if returning_season else sql.SQL("")
    res = agg_target.execute(
        sql.SQL(
            """WITH doomed AS (
                 SELECT {pk_sel}
                 FROM {s}.{t} {a}
                 WHERE {w}
                 ORDER BY {pk_sel}
                 {lock}
               )
               DELETE FROM {s}.{t} tgt
               USING doomed d
               WHERE {pk_join}{ret}"""
        ).format(pk_sel=pk_sel, s=sch_id, t=tbl_id, a=a_id, w=where_sql, lock=lock_clause, pk_join=pk_join, ret=ret_sql),
        params,
    )
    if returning_season:
        rows = res.fetchall()
        return len(rows), [int(ds) for (ds,) in rows if ds is not None]
    return res.rowcount or 0


def _run_agg_tx_with_retry(agg_target, fn, *, label: str, max_attempts: int | None = None):
    """Run one per-table PK-sorted chunk transaction on `agg_target` with jittered exponential
    backoff retry on DeadlockDetected (40P01) and SerializationFailure (40001) (PN-71).
    Returns `(True, result)` on commit or `(False, None)` if retry budget is exhausted.
    """
    attempts = int(max_attempts if max_attempts is not None else _AGG_TX_MAX_RETRIES)
    for attempt in range(attempts):
        try:
            with agg_target.transaction():
                res = fn()
            return True, res
        except (psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure) as exc:
            if attempt + 1 < attempts:
                base = min(0.05 * (2 ** attempt), 1.0)
                time.sleep(base + random.uniform(0.0, base * 0.5))
                continue
            print(
                json.dumps({"event": "panna_agg_chunk", "step": "lock_retry_failed", "label": label, "attempts": attempts, "error": type(exc).__name__}),
                file=sys.stderr, flush=True,
            )
            return False, None
    return False, None

