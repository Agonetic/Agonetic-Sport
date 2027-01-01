"""Run an archived eval route on the CI runner's disposable PostgreSQL 18 instance."""

import json
from pathlib import Path
import subprocess
import sys
import threading

import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend/ci"))
import run_suites  # noqa: E402

ROUTE = """
import { readdirSync } from 'node:fs';
const path = './backend/api/src/routes/';
const found = [];
for (const file of readdirSync(path).filter(f => f.endsWith('.mjs'))) {
  const routes = await import(path + file);
  for (const route of Object.values(routes))
    if (route?.path === process.argv[1] && typeof route.sql === 'string') found.push(route.sql);
}
if (found.length !== 1) process.exit(1);
console.log(JSON.stringify(found[0]));
"""

FIXTURE = """
SET LOCAL statement_timeout = '4s';
CREATE ROLE vega_read;
CREATE SCHEMA api;
GRANT USAGE ON SCHEMA api TO vega_read;
CREATE SCHEMA core;
CREATE TABLE core.matches(season_id smallint, match_id text, kickoff_at timestamptz, home_goals smallint, away_goals smallint);
CREATE TABLE core.match_reports(season_id smallint, match_id text, headline text, body text);
CREATE TABLE core.match_details(season_id smallint, match_id text, attendance integer, referee text);
INSERT INTO core.matches VALUES (2026, 'm1', '2026-03-01', 3, 1), (2026, 'm2', '2026-03-02', 0, 2);
INSERT INTO core.match_reports VALUES (2026, 'm1', 'retourne', 'A'), (2026, 'm2', 'retourne', 'B');
INSERT INTO core.match_details VALUES (2026, 'm1', 0, 'Jones'), (2026, 'm2', 17892, 'Roux'), (2025, 'm2', 777, 'Lee');
"""


def probe(endpoint, migration):
    route = subprocess.run(
        ["node", "--input-type=module", "-e", ROUTE, endpoint], capture_output=True, text=True, timeout=15
    )
    if route.returncode:
        return False, False, f"missing or invalid route {endpoint}"
    query = json.loads(route.stdout)
    with run_suites.place("eval " + endpoint, threading.Event()), run_suites.workspace() as folder:
        address, _ = run_suites.server(folder)
        with psycopg.connect(address, cursor_factory=psycopg.RawCursor, row_factory=dict_row) as db:
            db.execute(FIXTURE)
            db.execute(migration)
            db.execute("SET LOCAL ROLE vega_read")
            if endpoint == "/api/reports":
                rows = db.execute(query, (2026, "retourne", 0)).fetchall()
                expected = {"m1": (3, 1), "m2": (0, 2)}
                actual = {r["match_id"]: (r["home_goals"], r["away_goals"]) for r in rows}
                return True, len(rows) == 2 and actual == expected, str(actual)
            db.execute("SELECT match_id, season_id, attendance, referee FROM api.match_attendance LIMIT 0")
            rows = [db.execute(query, (2026, match)).fetchall() for match in ("m1", "m2")]
            actual = [(r["attendance"], r["referee"]) for batch in rows for r in batch]
            return (
                True,
                all(len(batch) == 1 for batch in rows) and actual == [(None, "Jones"), (17892, "Roux")],
                str(actual),
            )


if __name__ == "__main__":
    try:
        result = probe(sys.argv[1], sys.stdin.read())
    except (psycopg.Error, KeyError, ValueError, subprocess.TimeoutExpired) as error:
        result = False, False, str(error)[:250]
    print(json.dumps(result))
