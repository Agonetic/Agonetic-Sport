"""Which matches the Opta files count in minutes gone by (docs/audits/2026-12-30/FAILURE_MODES_GOAL_MINUTES.md), kept in
ops.elapsed_minutes for the views of the read API.

A match whose rows have seconds is timed by the clock: a goal at 16:27 has the minute 16, where the press, PitchAPI and the
site write 17. A match without seconds has 17 already. The base keeps the file's minute, as its calculations read it, and no
second: only the file says which."""

from collections import Counter, defaultdict
from contextlib import contextmanager

# The rows of the base the views move, as migration 305 chooses them.
_ROWS = {"events": ("match_events", "r.minute_added IS NULL"),
         "shots": ("shots", "r.minute_added IS NULL AND r.provider_shot_key ~ '^[0-9]'")}
_BATCH = 2000
_READ = 131_072


def _rows(path, columns):
    """These columns of the file, some rows at a time: whole, they would take half a gigabyte of the task's four."""
    import pyarrow.parquet as pq

    with pq.ParquetFile(path) as file:
        yield from file.iter_batches(batch_size=_READ, columns=columns)


def read_clocks(path) -> dict[str, bool]:
    """Of each match of the file, whether its minutes are those gone by. Nothing when no row of the whole file has a second:
    such a file has lost them, and says it of no match."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    names = pq.read_schema(path).names
    if not {"match_id", "minute", "second"} <= set(names):
        return {}
    votes, seconds = Counter(), False
    for rows in _rows(path, ["match_id", "minute", "second"] + [name for name in ("event_type",) if name in names]):
        # As numbers: an empty column is read as booleans, or holds NaN.
        second = pc.cast(rows["second"], pa.float64())
        timed = pc.fill_null(pc.and_(pc.is_finite(second), pc.not_equal(second, 0)), False)
        seconds = seconds or bool(pc.any(timed).as_py())
        # What a clock too writes without a second: the first instant of a half, where the changes of the break stand.
        start = pc.equal(rows["minute"], 0)
        if "event_type" in names:
            start = pc.or_kleene(start, pc.and_kleene(pc.equal(rows["minute"], 45), pc.equal(rows["event_type"], "substitution")))
        plain = pc.and_not(pc.invert(timed), pc.fill_null(start, True))
        said = pa.table({"match": rows["match_id"], "votes": pc.subtract(pc.cast(timed, pa.int32()), pc.cast(plain, pa.int32()))}) \
            .group_by("match").aggregate([("votes", "sum")])
        for key, n in zip(said["match"].to_pylist(), said["votes_sum"].to_pylist()):
            votes[key] += n
    return {key: n > 0 for key, n in votes.items()} if seconds else {}


def _file_minutes(path, keys) -> dict[str, list[int]]:
    import pyarrow as pa
    import pyarrow.compute as pc

    found = defaultdict(list)
    for rows in _rows(path, ["match_id", "minute"]):
        rows = rows.filter(pc.and_(pc.is_in(rows["match_id"], value_set=pa.array(keys, rows.schema.field("match_id").type)), pc.is_valid(rows["minute"])))
        for key, minute in zip(rows["match_id"].to_pylist(), rows["minute"].to_pylist()):
            found[key].append(minute)
    return found


def _same_clock(stored, filed) -> bool:
    """The rows of the base are at the file's minutes, rather than one away: they were read from a file that counted alike."""
    rows, have = Counter(stored), Counter(filed)
    same, later, sooner = (sum(min(n, have[minute + shift]) for minute, n in rows.items()) for shift in (0, 1, -1))
    return same == len(stored) or same > max(later, sooner)


def settle_clocks(conn, family: str, path, clocks: dict[str, bool]) -> tuple[dict[str, int], list[int]]:
    """Make ops.elapsed_minutes say of each match what the file says, where its rows in the base count as the file does. An old
    match is not read again when its file changes: it keeps the clock of the rows it has ("left"). Gives the counts, and the
    matches whose minutes moved."""
    from .ingest import _opta_effective_match_map

    relation, moved = _ROWS[family]
    attested = {mid for mid, in conn.execute("SELECT match_id FROM core.archive_match_attestations")}
    pairs = {key: pair for key, pair in _opta_effective_match_map(conn).items() if key in clocks and pair[0] not in attested}
    known = {mid for mid, in conn.execute("SELECT match_id FROM ops.elapsed_minutes WHERE family = %s::ops.fetch_family", (family,))}
    seasons = defaultdict(list)
    for key, (mid, season) in pairs.items():
        if clocks[key] != (mid in known):
            seasons[season].append((mid, key))
    filed = _file_minutes(path, [key for some in seasons.values() for _mid, key in some]) if seasons else {}
    added, removed, left = [], [], 0
    for season, some in sorted(seasons.items()):
        some.sort()
        for at in range(0, len(some), _BATCH):
            batch = some[at:at + _BATCH]
            stored = dict(conn.execute(
                f"""SELECT r.match_id, array_agg(r.minute) FROM core.{relation} r
                    WHERE r.season_id = %s::smallint AND r.match_id = ANY(%s) AND r.minute IS NOT NULL AND {moved} GROUP BY r.match_id""",
                (season, [mid for mid, _key in batch])).fetchall())
            for mid, key in batch:
                if not _same_clock(stored.get(mid, ()), filed.get(key, ())):
                    left += 1
                else:
                    (added if clocks[key] else removed).append(mid)
    if added or removed:
        with conn.transaction():
            conn.execute("DELETE FROM ops.elapsed_minutes WHERE family = %s::ops.fetch_family AND match_id = ANY(%s)", (family, removed))
            conn.execute("""INSERT INTO ops.elapsed_minutes(match_id, family) SELECT m.id, %s::ops.fetch_family FROM core.matches m WHERE m.id = ANY(%s)
                            ON CONFLICT (match_id, family) DO NOTHING""", (family, added))
    elapsed = sum(clocks[key] for key in pairs)
    return {"elapsed": elapsed, "played": len(pairs) - elapsed, "added": len(added), "removed": len(removed), "left": left}, added + removed


def _release_pages(conn, ids) -> int:
    """The kept page of a match whose minutes moved is no longer its own: at no version, the read API reads the match live and the
    calculator makes the page again, the latest first (match_pages.py). Its turn of all the pages would take hours to come to it.
    The answer it may be reading just now is older than the row, which refuses it. Without the calculator's rights, the page is
    left to that turn."""
    from .reconcile import _can_delete_agg

    if not ids or not _can_delete_agg(conn):
        return 0
    return conn.execute("UPDATE agg.match_pages SET version = -1, read_at = clock_timestamp() WHERE match_id = ANY(%s)", (ids,)).rowcount


@contextmanager
def settled_clocks(conn, family: str, path, calc_conn=None):
    """Around the load of a file. Before it: a match gets its clock no later than its rows, so that no goal loses a minute in
    between. After it: a match whose file changed its clock has the rows of the new one, and what failed before is done. Gives
    the counts. A clock that fails both times ("error") never keeps the rows from being loaded."""
    counts, clocks, waiting = {"added": 0, "removed": 0, "pages": 0}, None, []

    def settle():
        nonlocal clocks
        try:
            clocks = read_clocks(path) if clocks is None else clocks
            now, moved = settle_clocks(conn, family, path, clocks)
            counts.update({name: n + counts[name] if name in ("added", "removed") else n for name, n in now.items()})
            waiting.extend(moved)
            counts["pages"] += _release_pages(calc_conn or conn, waiting)
            waiting.clear()
        except Exception as exc:
            counts["error"] = f"{type(exc).__name__}: {exc}"[:300]
        else:
            counts.pop("error", None)

    settle()
    yield counts
    settle()
