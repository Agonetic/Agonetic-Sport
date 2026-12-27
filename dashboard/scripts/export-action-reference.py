"""Freeze the review's pass xT and 10-action values, never the events.

uv run --with duckdb scripts/export-action-reference.py events_UCL.parquet
Inputs must contain the complete three UCL seasons preceding each edition.
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import duckdb


def location(x, y):
    return min(11, int(x * 0.12)) + 12 * min(7, int(y * 0.08))


def surface(connection, args):
    # Local pass-only expected threat. Freeze transitions before the season.
    # An incomplete pass ends the move. Direct goals are terminal rewards.
    rows = connection.execute(
        """
        SELECT x, y, end_x, end_y, type_id, outcome
          FROM read_parquet(?) WHERE season < ? AND season >= ?
          AND period_id BETWEEN 1 AND 4 AND type_id IN (1,13,14,15,16)
          AND x BETWEEN 0 AND 100 AND y BETWEEN 0 AND 100
    """,
        [args.events, args.season, str(int(args.season[:4]) - 3)],
    ).fetchall()
    counts, goals = [0] * 96, [0] * 96
    moves = [[0] * 96 for _ in counts]
    for x, y, ex, ey, kind, ok in rows:
        i = location(x, y)
        counts[i] += 1
        if kind == 16:
            goals[i] += 1
        if (
            kind == 1
            and ok
            and ex is not None
            and ey is not None
            and 0 <= ex <= 100
            and 0 <= ey <= 100
        ):
            moves[i][location(ex, ey)] += 1
    if not min(counts):
        return None
    values = [0.0] * 96
    for _ in range(250):
        update = [
            (goals[i] + sum(a * b for a, b in zip(row, values))) / counts[i]
            for i, row in enumerate(moves)
        ]
        if max(abs(a - b) for a, b in zip(values, update)) < 1e-8:
            break
        values = update
    return [round(v, 6) for v in update]


def action_values(connection, args):
    # Descriptive local VAEP approximation. The lookup is fixed before the
    # season. No score, time or label from a replayed game enters these bins.
    # After each non-goal action, find the next goal in the same period.
    result = connection.execute(
        """
        WITH actions AS (
          SELECT team_id, type_id, outcome, x, y,
            first_value(CASE WHEN type_id=16 THEN team_id END IGNORE NULLS) OVER (
              PARTITION BY match_id, period_id ORDER BY minute, second, file_row_number
              ROWS BETWEEN 1 FOLLOWING AND 10 FOLLOWING
            ) AS scorer
          FROM read_parquet(?,file_row_number=true)
          WHERE season < ? AND season >= ? AND period_id BETWEEN 1 AND 4
            AND team_id IS NOT NULL AND type_id IN (1,2,3,7,8,10,11,12,13,14,15,16,49,50)
            AND x BETWEEN 0 AND 100 AND y BETWEEN 0 AND 100
        )
        SELECT type_id, outcome, least(5,floor(x*.06))+6*least(3,floor(y*.04)),
          count(*), count(*) FILTER(WHERE scorer=team_id), count(*) FILTER(WHERE scorer<>team_id)
        FROM actions WHERE type_id<>16 GROUP BY 1,2,3
    """,
        [args.events, args.season, str(int(args.season[:4]) - 3)],
    ).fetchall()
    base = {}
    for kind, ok, _, n, scored, conceded in result:
        totals = base.setdefault((kind, bool(ok)), [0, 0])
        totals[0] += n
        totals[1] += scored - conceded
    values = {}
    for kind, ok, zone, n, scored, conceded in result:
        total, net = base[(kind, bool(ok))]
        values[(kind, bool(ok), zone)] = (scored - conceded + 40 * net / total) / (
            n + 40
        )
    return values


db = duckdb.connect()
events = sys.argv[1]
years = {
    int(s[:4]) for (s,) in db.execute(
        "SELECT DISTINCT season FROM read_parquet(?)", [events]
    ).fetchall()
}
reference = {}
for year in sorted(years):
    if not {year - 1, year - 2, year - 3} <= years:
        continue
    args = SimpleNamespace(events=events, season=f"{year}-{year + 1}")
    values = action_values(db, args)
    grid = {}
    for (code, outcome, zone), value in sorted(values.items()):
        grid.setdefault(f"{code}:{int(outcome)}", [None] * 24)[int(zone)] = value
    reference[year] = {"surface": surface(db, args), "values": grid}
if not reference:
    raise ValueError("No complete reference period")
output = Path(__file__).resolve().parents[2] / "backend/api/src/action-reference.json"
output.write_text(json.dumps(reference, separators=(",", ":")) + "\n")
