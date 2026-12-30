"""Combine measurements at identical club, player and period, under the parent lock."""

from collections import defaultdict
import math
from psycopg import sql

from .schema_contract import TEAM_STATS_COLUMNS, PLAYER_STATS_COLUMNS, TEAM_ADVANCED_COLUMNS, PLAYER_ADVANCED_COLUMNS

TYPES = {
    "team_stats": ("team_match_stats", TEAM_STATS_COLUMNS),
    "player_stats": ("player_match_stats", PLAYER_STATS_COLUMNS),
    "advanced": ("team_match_advanced", TEAM_ADVANCED_COLUMNS),
    "advanced_players": ("player_match_advanced", PLAYER_ADVANCED_COLUMNS),
}


def _key(row):
    return row.get("team_id"), row.get("player_id") or 0, row.get("period", "all")


def _values(row, columns):
    return {
        k: float(v)
        for k, v in row.items()
        if k in columns
        and v is not None
        and math.isfinite(float(v))
        and (not k.endswith("_pct") or 0 <= v <= 100)
        and (columns[k] != "smallint" or v >= 0)
    }


def _put(db, mid, family, provider, key, values, now):
    if not values:
        return
    db.execute(
        """INSERT INTO ops.stat_observations AS o
        (match_id,family,team_id,player_id,period,provider,fields,measurements,observed_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(match_id,family,team_id,player_id,period,provider) DO UPDATE SET
          fields=excluded.fields,measurements=excluded.measurements,observed_at=excluded.observed_at
        WHERE (o.fields,o.measurements) IS DISTINCT FROM (excluded.fields,excluded.measurements)""",
        (mid, family, *key, provider, sorted(values), [values[k] for k in sorted(values)], now),
    )


def _known(db, mid, family):
    out = defaultdict(dict)
    for team, player, period, provider, names, values in db.execute(
        """SELECT team_id,player_id,period::text,
        provider::text,fields,measurements FROM ops.stat_observations
        WHERE match_id=%s AND family=%s""",
        (mid, family),
    ):
        out[team, player, period][provider] = dict(zip(names, values))
    return out


def _current(db, mid, sid, table):
    cur = db.execute(
        sql.SQL("SELECT * FROM core.{} WHERE season_id=%s AND match_id=%s FOR UPDATE").format(sql.Identifier(table)),
        (sid, mid),
    )
    names = [c.name for c in cur.description]
    rows = [dict(zip(names, r)) for r in cur]
    return {_key(r): r for r in rows}


def _update(db, mid, sid, table, key, values):
    if not values:
        return False
    team, player, period = key
    ids = {"season_id": sid, "match_id": mid, "team_id": team}
    if player:
        ids["player_id"] = player
    if table == "team_match_stats":
        ids["period"] = period
    query = sql.SQL("UPDATE core.{} SET {} WHERE {} AND ROW({}) IS DISTINCT FROM ROW({})").format(
        sql.Identifier(table),
        sql.SQL(",").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in values),
        sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in ids),
        sql.SQL(",").join(map(sql.Identifier, values)),
        sql.SQL(",").join(sql.Placeholder() for _ in values),
    )
    return bool(db.execute(query, (*values.values(), *ids.values(), *values.values())).rowcount)


def observe(store, mid, sid, family, batch, now, owned, clubs):
    """Preserve both measurements. A disagreement with validated data stays visible for review."""
    db = store.conn
    table, columns = TYPES[family]
    columns = columns.keys() & store.columns[table]
    # Some metrics are introduced by later schema contracts.
    columns = {name: TYPES[family][1][name] for name in columns}
    previous = _known(db, mid, family)
    existing = _current(db, mid, sid, table)
    incoming = {}
    conflicts = 0
    for raw in batch.rows.get("core." + table, []):
        if not raw.get("team_id") or not store.has("team", raw["team_id"]):
            conflicts += 1
            continue
        if raw.get("player_id") and not store.has("player", raw["player_id"]):
            conflicts += 1
            continue
        r = store._row(raw)
        key = _key(r)
        if key[0] not in clubs or key in incoming or key[2] not in ("all", "first_half", "second_half"):
            conflicts += 1
            continue
        incoming[key] = _values(r, columns)
    changed = False
    for key, measure in incoming.items():
        old = _values(existing.get(key, {}), columns)
        former = previous[key].get("pitchapi", {})
        validated = previous[key].get("opta", {})
        if owned:
            validated.update(
                {k: v for k, v in old.items() if k not in former or not math.isclose(former[k], v, rel_tol=1e-6)}
            )
            _put(db, mid, family, "opta", key, validated, now)
        preferred = former | measure
        _put(db, mid, family, "pitchapi", key, preferred, now)
        if not owned:
            continue
        patch = {}
        for k, v in preferred.items():
            if k in validated and not math.isclose(validated[k], v, rel_tol=1e-6):
                conflicts += 1
            elif k not in old or not math.isclose(old[k], v, rel_tol=1e-6):
                patch[k] = v
        if key in existing:
            changed |= _update(db, mid, sid, table, key, patch)
        elif family == "team_stats" and patch and {t for t, _, p in incoming if p == key[2]} == set(clubs):
            row = dict(season_id=sid, match_id=mid, team_id=key[0], period=key[2], **patch)
            db.execute(
                sql.SQL("INSERT INTO core.team_match_stats ({}) VALUES ({})").format(
                    sql.SQL(",").join(map(sql.Identifier, row)), sql.SQL(",").join(sql.Placeholder() for _ in row)
                ),
                tuple(row.values()),
            )
            changed = True
        else:
            conflicts += 1
    return changed, conflicts


def record_opta(db, family, pairs):
    """Fingerprint the incoming normalized rows, never the later combined values.

    One write per match and family in the transaction publishing the rows.
    Names, transport metadata and the order of the file are immaterial.
    """
    import hashlib

    grouped = defaultdict(list)
    for mid, values in pairs:
        grouped[mid].append(repr(values))
    if not grouped:
        return
    ids = sorted(grouped)
    hashes = [hashlib.sha256(repr(sorted(grouped[mid])).encode()).digest() for mid in ids]
    db.execute(
        """INSERT INTO ops.match_observations AS o
         (match_id,provider,family,provider_key,checked_at,fingerprint,outcome,good_at)
        SELECT r.mid,'opta',%s,p.provider_key,now(),r.fingerprint,'ok',now()
        FROM unnest(%s::integer[],%s::bytea[]) AS r(mid,fingerprint)
        JOIN core.provider_ids p ON p.entity_type='match' AND p.provider='opta'
          AND p.entity_id=r.mid AND p.is_current
        ON CONFLICT(match_id,provider,family) DO UPDATE SET
          provider_key=excluded.provider_key,checked_at=excluded.checked_at,
          fingerprint=excluded.fingerprint,good_at=excluded.good_at,outcome='ok'
        WHERE (o.provider_key,o.fingerprint,o.checked_at) IS DISTINCT FROM
          (excluded.provider_key,excluded.fingerprint,excluded.checked_at)""",
        (family, ids, hashes),
    )


def supplement(db, season_of, family, observations=None):
    """Called after the other source has been written, within its transaction."""
    if family not in TYPES or not season_of:
        return set()
    table, columns = TYPES[family]
    if observations:
        keys, rows = observations
        idx = keys.index("match_id")
        record_opta(db, family, ((r[idx], tuple(sorted(zip(keys, r)))) for r in rows if r[idx] in season_of))
    touched = set()
    ids = [
        m
        for (m,) in db.execute(
            """SELECT DISTINCT match_id FROM ops.stat_observations
          WHERE match_id=ANY(%s) AND family=%s AND provider='pitchapi'""",
            (sorted(season_of), family),
        )
    ]
    if not ids:
        return touched
    supplied = defaultdict(dict)
    if observations:
        keys, rows = observations
        wanted = set(ids)
        idx = keys.index("match_id")
        for raw in rows:
            if raw[idx] in wanted:
                row = dict(zip(keys, raw))
                supplied[raw[idx]][_key(row)] = _values(row, columns)
    now = db.execute("SELECT now()").fetchone()[0]
    for mid in ids:
        sid = season_of[mid]
        known = _known(db, mid, family)
        for key, row in _current(db, mid, sid, table).items():
            if not key[0] or not known[key].get("pitchapi"):
                continue
            values = _values(row, columns)
            pitch = known[key]["pitchapi"]
            native = known[key].get("opta", {})
            native.update(
                {k: v for k, v in values.items() if k not in pitch or not math.isclose(v, pitch[k], rel_tol=1e-6)}
            )
            # Equal figures also constitute evidence when they came from the
            # actual file. A coalesced row alone cannot establish that fact.
            native.update(supplied[mid].get(key, {}))
            _put(db, mid, family, "opta", key, native, now)
            patch = {k: v for k, v in pitch.items() if k in row and row[k] is None}
            if _update(db, mid, sid, table, key, patch):
                touched.add((sid, mid))
    return touched


def complete_stats(store, mid, sid, family, data, clubs):
    """Preserve prior fields when the provider publishes a sparse correction."""
    from copy import deepcopy
    from .store import StoreError

    table, columns = TYPES[family]
    existing = _current(store.conn, mid, sid, table)
    merged = deepcopy(data)
    store.references(merged)
    seen = set()
    for raw in merged.rows.get("core." + table, ()):
        key = _key(store._row(raw))
        if key in seen or key[0] not in clubs:
            raise StoreError("STAT_IDENTITY")
        seen.add(key)
        supplied = _values(raw, columns)
        if not supplied:
            raise StoreError("EMPTY_STAT_ROW")
        for name, value in existing.get(key, {}).items():
            if name in columns and value is not None and name not in supplied:
                raw[name] = value
        if any(
            raw.get(name) is not None and name not in supplied and existing.get(key, {}).get(name) is None
            for name in columns
        ):
            raise StoreError("INVALID_STAT")
    if existing.keys() - seen:
        raise StoreError("PARTIAL_LIST")
    return merged
