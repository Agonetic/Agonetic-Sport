"""Cup and open-matchday snapshots (VI-27), written before the code: FAILURE_MODES.md §19.

The OpenFootball bodies are the frozen upstream files of fixtures/openfootball (CC0). The real
bridge (backend/sources/bridge.mjs) runs the real projection, with fake_openfootball_fetch.mjs in
place of the network; the real writers store them in a disposable local PostgreSQL
(VEGA_V2_SNAPSHOTS_TEST_DSN, database vega_v2_snapshots_test), through sources.run_due's own
transaction and status record. Every step commits, as in production: a write is told from a
re-read by its revision, updated_at and row version.
"""

from contextlib import contextmanager
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
from vega import sources
from vega.sources import SourceError, cups, curated, open_matchday, open_matchday_history, snapshot
from template_base import fresh

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_SNAPSHOTS_TEST_DSN")
NODE = shutil.which("node")
FIXTURE = ROOT / "tests/fixtures/openfootball/editions.json"
PRELOAD = ROOT / "tests/fake_openfootball_fetch.mjs"
EDITIONS = json.loads(FIXTURE.read_text())["editions"]
NOW = datetime(2026, 11, 17, 19, tzinfo=timezone.utc)
SCORES = ("status", "home_score", "away_score", "home_score_90", "away_score_90", "home_score_ht", "away_score_ht",
          "home_score_et", "away_score_et", "home_penalty_score", "away_penalty_score")
# Played matches of each frozen edition (sources/upstream/reconciliation.csv, upstream_finished).
UPSTREAM_FINISHED = {
    "world-cup-history:1930": 18, "world-cup-history:1934": 17, "world-cup-history:1938": 18, "world-cup-history:1950": 22,
    "world-cup-history:1954": 26, "world-cup-history:1958": 35, "world-cup-history:1962": 32, "world-cup-history:1966": 32,
    "world-cup-history:1970": 32, "world-cup-history:1974": 38, "world-cup-history:1978": 38, "world-cup-history:1982": 52,
    "world-cup-history:1986": 52, "world-cup-history:1990": 52, "world-cup-history:1994": 52, "world-cup-history:1998": 64,
    "world-cup-history:2002": 64, "world-cup-history:2006": 64, "world-cup-history:2010": 64, "world-cup-history:2014": 64,
    "world-cup-history:2018": 64, "world-cup-history:2022": 64, "world-cup-history:2026": 104,
    "euro:2020": 51, "euro:2024": 51, "euro:2028": 0,
}

# Every frozen edition through the real projection in one node process, with the display helper's
# final score of each source match (shared/openfootball-history.js historicalScore).
CENSUS = r"""
import { readFileSync } from "node:fs";
const [fixture, projection, history] = process.argv.slice(1);
const { editions } = JSON.parse(readFileSync(fixture, "utf8"));
const { historicalScore } = await import(history);
const { GET } = await import(projection);
const out = {};
for (const [key, body] of Object.entries(editions)) {
  globalThis.fetch = async () => Response.json(body);
  const [competition, season] = key.split(":");
  const r = await GET(new Request(`http://bridge/api/open-cups?competition=${competition}&season=${season}`));
  out[key] = { status: r.status, body: await r.json(), display: body.matches.map((m) => historicalScore(m)) };
}
process.stdout.write(JSON.stringify(out));
"""


def rows_of(*matches, season="1954"):
    return cups.match_rows("open-cups", "world-cup-history", season, {"name": f"World Cup {season}", "matches": list(matches)})


def scores_of(row):
    return tuple(row[k] for k in SCORES)


def expected_row(m):
    """A source match's stored score columns, read from the table of §19.2 (independent of the writer)."""
    score, status = m.get("score"), m.get("status")
    if status in ("canceled", "cancelled"):
        return ("canceled",) + (None,) * 10
    if not score:
        return ("not_started",) + (None,) * 10
    parts = {"ft": score} if isinstance(score, list) else score
    ft, ht, et, p = (tuple(parts[k]) if k in parts else (None, None) for k in ("ft", "ht", "et", "p"))
    final = et if "et" in parts else ft
    return ("finished", *final, *(ft if "et" in parts else (None, None)), *ht, *et, *p)


class ScoreRulesTest(unittest.TestCase):
    """19a–19i: one rule for every OpenFootball score encoding (no database)."""

    @unittest.skipUnless(NODE, "requires node")
    def test_preload_requires_the_competitions_own_json_filename(self):
        probe = """
globalThis.fetch = undefined;
await import(process.argv[1]);
for (const [repo, year] of [["worldcup", 1962], ["euro", 2024]]) {
  for (const file of ["worldcup", "euro"]) {
    const url = `https://raw.githubusercontent.com/openfootball/${repo}.json/master/${year}/${file}.json`;
    console.log((await fetch(url)).status);
  }
}
"""
        done = subprocess.run(
            [NODE, "--input-type=module", "-e", probe, PRELOAD.as_uri()],
            env={"VEGA_TEST_OPENFOOTBALL": str(FIXTURE)}, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["200", "404", "404", "200"])

    def test_19a_to_19f_each_encoding_is_stored_as_the_source_says(self):
        none = (None,) * 10
        cases = {
            # 19a: worldcup.json's full-time array (England–USA 2022, Uruguay–Colombia 1962).
            "array 0-0": ({"score": [0, 0]}, ("finished", 0, 0) + (None,) * 8),
            "array 2-1": ({"score": [2, 1]}, ("finished", 2, 1) + (None,) * 8),
            # 19b: England–Belgium 1954, decided after extra time.
            "after extra time": ({"score": {"ft": [3, 3], "et": [4, 4]}}, ("finished", 4, 4, 3, 3, None, None, 4, 4, None, None)),
            # 19c: extra time without the 90-minute score: never inferred.
            "extra time only": ({"score": {"et": [2, 1]}}, ("finished", 2, 1, None, None, None, None, 2, 1, None, None)),
            # 19d: a shoot-out beside the score after extra time.
            "shoot-out": ({"score": {"ft": [1, 1], "et": [1, 1], "p": [4, 3]}}, ("finished", 1, 1, 1, 1, None, None, 1, 1, 4, 3)),
            "full time and half time": ({"score": {"ft": [3, 1], "ht": [2, 1]}}, ("finished", 3, 1, None, None, 2, 1, None, None, None, None)),
            # 19e: no result yet.
            "no score": ({}, ("not_started",) + none),
            "empty score": ({"score": {}}, ("not_started",) + none),
            "null score": ({"score": None}, ("not_started",) + none),
            # 19f: Sweden–Austria 1938, canceled by the source.
            "canceled": ({"status": "canceled"}, ("canceled",) + none),
            "cancelled": ({"status": "cancelled"}, ("canceled",) + none),
        }
        for name, (extra, expected) in cases.items():
            with self.subTest(name):
                [(_, row)] = rows_of({"round": "Matchday 1", "date": "1954-06-16", "team1": "A", "team2": "B", **extra})
                self.assertEqual(scores_of(row), expected)

    def test_19g_19h_a_malformed_score_or_status_makes_the_edition_invalid(self):
        for score in ([2], [2, -1], [2, 1.5], [True, 0], [2, "1"], "2-1", 3, {"ft": [1, None]}, {"ht": [1, 0]}, {"p": [4, 3]},
                      {"ft": [1, 0], "x": [0, 0]}, {"ft": [1, 0, 0]}):
            with self.subTest(score=score):
                with self.assertRaises(SourceError) as caught:
                    rows_of({"date": "1954-06-16", "team1": "A", "team2": "B", "score": score})
                self.assertEqual(caught.exception.code, "INVALID_SCORE")
        for extra in ({"status": "canceled", "score": [1, 0]}, {"status": "postponed"}, {"status": 3}):
            with self.subTest(extra=extra):
                with self.assertRaises(SourceError) as caught:
                    rows_of({"date": "1954-06-16", "team1": "A", "team2": "B", **extra})
                self.assertEqual(caught.exception.code, "INVALID_STATUS")

    @unittest.skipUnless(NODE, "requires node")
    def test_19i_the_frozen_editions_through_the_projection(self):
        done = subprocess.run(
            [NODE, "--input-type=module", "-e", CENSUS, str(FIXTURE), (REPO / "backend/sources/projections/open-cups.mjs").as_uri(),
             (REPO / "dashboard/shared/openfootball-history.js").as_uri()],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        projected = json.loads(done.stdout)
        finished, arrays, array_editions, canceled, unplayed = 0, 0, set(), 0, 0
        for key, body in EDITIONS.items():
            answer = projected[key]
            self.assertEqual(answer["status"], 200, key)
            competition, season = key.split(":")
            rows = cups.match_rows("open-cups", competition, season, answer["body"])
            self.assertEqual(len(rows), len(body["matches"]), key)
            played = 0
            for (_, row), source, display in zip(rows, body["matches"], answer["display"]):
                self.assertEqual(scores_of(row), expected_row(source), (key, source))
                if row["status"] == "finished":
                    played += 1
                    if isinstance(source.get("score"), list):
                        arrays += 1
                        array_editions.add(key)
                elif row["status"] == "canceled":
                    canceled += 1
                else:
                    unplayed += 1
                # The site's display helper and the stored row give the match the same score.
                final = [row["home_score"], row["away_score"]] if row["status"] == "finished" else [None, None]
                self.assertEqual(display, final, (key, source))
            self.assertEqual(played, UPSTREAM_FINISHED[key], key)
            finished += played
        self.assertEqual((finished, arrays, len(array_editions), canceled, unplayed), (1170, 665, 18, 1, 51))


def pair(m, home, away):
    return (m.get("team1"), m.get("team2")) == (home, away)


def baseline_digest(body):
    """The digest the baseline writer stored: its projection's raw body (array scores kept, status dropped)."""
    matches = [{k: m[k] for k in ("round", "group", "num", "date", "team1", "team2", "score") if k in m} for m in body["matches"]]
    return hashlib.sha256(json.dumps([body["name"], matches], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@contextmanager
def serve_editions(folder, editions):
    """Serve the specified cup files through the real Node bridge."""
    path = folder / f"editions-{len(list(folder.iterdir()))}.json"
    path.write_text(json.dumps({"editions": editions}))
    with patch.dict(os.environ, {"NODE_OPTIONS": f"--import={PRELOAD.as_uri()}", "VEGA_TEST_OPENFOOTBALL": str(path)}):
        yield


def blocked(observer, waiter, timeout=5):
    """Observe a lock wait on the other connection within the caller's deadline."""
    limit = monotonic() + timeout
    while monotonic() < limit:
        if observer.execute("SELECT cardinality(pg_blocking_pids(%s)) > 0", (waiter.info.backend_pid,)).fetchone()[0]:
            return True
        sleep(0.02)
    return False


@unittest.skipUnless(DSN and psycopg and NODE, "requires a disposable local snapshots DB (VEGA_V2_SNAPSHOTS_TEST_DSN), psycopg and node")
class SnapshotDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_snapshots_test":
            raise RuntimeError("dedicated local snapshots DB required")
        cls.db = fresh(DSN)

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE")
        cls.db.close()

    def setUp(self):
        self.x = self.db.execute
        self.x("""TRUNCATE core.matches, core.rounds, core.competition_seasons, core.competitions, core.provider_ids,
                  core.entity_names, core.teams, core.source_revisions, core.assets, ops.source_runs, ops.parse_failures
                  RESTART IDENTITY CASCADE""")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def api(self, path):
        js = """import {createReader} from './src/db.mjs';import {createHandler} from './src/handler.mjs';
const [dsn,path]=process.argv.slice(1);const r=createReader(dsn,{role:'vega_read'});const h=createHandler({read:r.read});
const res=await h(new Request('https://local'+path));console.log(JSON.stringify({status:res.status,body:await res.json()}));await r.end();"""
        done = subprocess.run([NODE, "--input-type=module", "-e", js, DSN, path], cwd=ROOT / "api", capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout.strip().splitlines()[-1])

    # -- cups: the real bridge and projection, run_due's own transaction and status --
    def read_cup(self, key, body, at):
        """One due read of the edition `key` ("world-cup-history:1962") answering `body`: its outcome."""
        scope = f"open-cups:{key}"
        with serve_editions(self.tmp, {key: body}), patch.object(cups, "scopes", lambda now: {scope: timedelta(seconds=1)}):
            return sources.run_due(self.db, None, at, names={"openfootball"})[("openfootball", scope)]

    def edition(self, key):
        return self.x("""SELECT id, cup_digest, cup_checked_at, cup_updated_at, cup_name FROM core.competition_seasons
                         WHERE cup_key = %s""", (f"open-cups:{key}",)).fetchone()

    def matches(self, key):
        """Per provider key: id, position, the score columns, revision, updated_at and row version."""
        return {r[0]: r[1:] for r in self.x(
            f"""SELECT p.provider_key, m.id, m.archive_position, {', '.join('m.' + c + ('::text' if c == 'status' else '') for c in SCORES)},
                       m.revision, m.updated_at, m.xmin::text
                FROM core.matches m JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                JOIN core.provider_ids p ON p.entity_type = 'match' AND p.entity_id = m.id
                WHERE cs.cup_key = %s ORDER BY m.archive_position""", (f"open-cups:{key}",)).fetchall()}

    def run_record(self, provider, scope):
        return self.x("SELECT status, error_code, rows_written, unmatched FROM ops.source_runs WHERE source = %s AND scope = %s",
                      (provider, scope)).fetchone()


class CupReplayTest(SnapshotDatabase):
    def store_as_baseline(self, key, body):
        """The edition as the baseline writer left it: array scores and canceled matches not started, its raw digest."""
        edition = self.edition(key)[0]
        for position, m in enumerate(body["matches"]):
            if isinstance(m.get("score"), list) or m.get("status"):
                self.x(f"""UPDATE core.matches SET status = 'not_started', {', '.join(c + ' = NULL' for c in SCORES[1:])}
                           WHERE competition_season_id = %s AND archive_position = %s""", (edition, position))
        self.x("UPDATE core.competition_seasons SET cup_digest = %s WHERE id = %s", (baseline_digest(body), edition))

    def test_19j_a_stored_edition_is_corrected_once_after_the_parser_upgrade(self):
        for key, corrected in (("world-cup-history:1962", 32), ("world-cup-history:2022", 7), ("world-cup-history:1938", 1)):
            with self.subTest(key):
                body = EDITIONS[key]
                self.assertEqual(self.read_cup(key, body, NOW), "ok")
                self.store_as_baseline(key, body)
                before, edition = self.matches(key), self.edition(key)
                # The same upstream body, read by the new code.
                self.assertEqual(self.read_cup(key, body, NOW + timedelta(days=8)), "ok")
                after = self.matches(key)
                self.assertEqual(self.run_record("openfootball", f"open-cups:{key}")[2], corrected)
                self.assertEqual({k: v[0] for k, v in after.items()}, {k: v[0] for k, v in before.items()})  # same match ids
                self.assertEqual([v[2:13] for v in after.values()], [expected_row(m) for m in body["matches"]])
                changed = [k for k in after if before[k][2:13] != after[k][2:13]]
                self.assertEqual(len(changed), corrected)
                for k in after:
                    self.assertEqual(after[k][13], before[k][13] + (1 if k in changed else 0), k)  # revision
                    if k not in changed:
                        self.assertEqual(after[k][14:], before[k][14:], k)  # untouched: updated_at and row version
                now_edition = self.edition(key)
                self.assertNotEqual(now_edition[1], edition[1])
                self.assertGreater(now_edition[3], edition[3])
                # A third read of the same body changes nothing; only the read time moves.
                self.assertEqual(self.read_cup(key, body, NOW + timedelta(days=16)), "ok")
                self.assertEqual(self.matches(key), after)
                self.assertEqual(self.run_record("openfootball", f"open-cups:{key}")[2], 0)
                last = self.edition(key)
                self.assertEqual((last[1], last[3]), (now_edition[1], now_edition[3]))
                self.assertGreater(last[2], now_edition[2])
        canceled = self.x("""SELECT m.status::text, m.home_score, m.away_score FROM core.matches m
                             WHERE m.home_team_name = 'Sweden' AND m.away_team_name = 'Austria'""").fetchone()
        self.assertEqual(canceled, ("canceled", None, None))
        england = self.x("""SELECT m.status::text, m.home_score, m.away_score FROM core.matches m
                            WHERE m.home_team_name = 'England' AND m.away_team_name = 'USA'""").fetchone()
        self.assertEqual(england, ("finished", 0, 0))

    def test_19k_another_order_moves_positions_only(self):
        key, body = "world-cup-history:1962", EDITIONS["world-cup-history:1962"]
        self.assertEqual(self.read_cup(key, body, NOW), "ok")
        before, edition = self.matches(key), self.edition(key)
        reordered = dict(body, matches=list(reversed(body["matches"])))
        self.assertEqual(self.read_cup(key, reordered, NOW + timedelta(days=8)), "ok")
        after = self.matches(key)
        self.assertEqual(list(after), list(reversed(list(before))))  # positions follow the source
        for k in before:
            self.assertEqual(after[k][0], before[k][0])
            self.assertEqual(after[k][2:15], before[k][2:15], k)  # scores, revision and updated_at
        self.assertEqual(self.edition(key)[3], edition[3])  # cup_updated_at
        self.assertEqual(self.run_record("openfootball", f"open-cups:{key}")[2], 0)


class CupGuardTest(SnapshotDatabase):
    KEY = "world-cup-history:1938"

    def setUp(self):
        super().setUp()
        self.body = copy.deepcopy(EDITIONS[self.KEY])
        self.assertEqual(self.read_cup(self.KEY, self.body, NOW), "ok")
        self.before, self.stored = self.matches(self.KEY), self.edition(self.KEY)

    def assertKept(self, outcome, code):
        self.assertEqual(outcome, code)
        self.assertEqual(self.matches(self.KEY), self.before)  # ids, scores, revisions, row versions
        self.assertEqual(self.edition(self.KEY), self.stored)  # digest, cup_checked_at, cup_updated_at
        record = self.run_record("openfootball", f"open-cups:{self.KEY}")
        self.assertEqual(record[:2], ("error", code))

    def test_19l_a_200_without_matches_keeps_the_edition(self):
        self.assertKept(self.read_cup(self.KEY, dict(self.body, matches=[]), NOW + timedelta(days=8)), "SNAPSHOT_DROPS_RESULT")
        detail = self.x("SELECT error_code, message FROM ops.parse_failures").fetchall()
        self.assertEqual([d[0] for d in detail], ["SNAPSHOT_DROPS_RESULT"])
        self.assertIn("open-cups:world-cup-history:1938", detail[0][1])

    def test_19m_a_result_dropped_or_unplayed_keeps_the_edition(self):
        dropped = dict(self.body, matches=[m for m in self.body["matches"] if not pair(m, "France", "Belgium")])
        self.assertKept(self.read_cup(self.KEY, dropped, NOW + timedelta(days=8)), "SNAPSHOT_DROPS_RESULT")
        unplayed = copy.deepcopy(self.body)
        for m in unplayed["matches"]:
            if pair(m, "France", "Belgium"):
                del m["score"]
        self.assertKept(self.read_cup(self.KEY, unplayed, NOW + timedelta(days=16)), "RESULT_DOWNGRADED")

    def test_19g_a_malformed_score_keeps_the_edition(self):
        broken = copy.deepcopy(self.body)
        broken["matches"][1]["score"] = {"ft": [6, None]}
        self.assertKept(self.read_cup(self.KEY, broken, NOW + timedelta(days=8)), "INVALID_SCORE")

    def test_19n_a_complete_correction_is_accepted(self):
        # Synthetic changes of the 1938 body: Hungary–Dutch East Indies corrected from 6–0 to 6–1, a
        # match of two synthetic teams added, the canceled (never played) Sweden–Austria withdrawn.
        corrected = copy.deepcopy(self.body)
        for m in corrected["matches"]:
            if pair(m, "Hungary", "Dutch East Indies"):
                m["score"] = {"ft": [6, 1], "ht": [4, 0]}
        corrected["matches"] = [m for m in corrected["matches"] if m.get("status") != "canceled"]
        corrected["matches"].append({"round": "Synthetic", "date": "1938-06-20", "team1": "Synthetic A", "team2": "Synthetic B", "score": {"ft": [1, 0]}})
        self.assertEqual(self.read_cup(self.KEY, corrected, NOW + timedelta(days=8)), "ok")
        after = self.matches(self.KEY)
        hungary = next(k for k in after if "|Hungary|Dutch East Indies|" in k)
        self.assertEqual((after[hungary][3], after[hungary][4], after[hungary][13]), (6, 1, self.before[hungary][13] + 1))
        self.assertFalse([k for k in after if "|Sweden|Austria|" in k])
        self.assertTrue([k for k in after if "|Synthetic A|Synthetic B|" in k])
        unchanged = [k for k in self.before if k in after and k != hungary]
        self.assertEqual(len(unchanged), len(self.before) - 2)
        for k in unchanged:
            self.assertEqual(after[k][2:15], self.before[k][2:15], k)  # scores, revision, updated_at (positions may move)
        self.assertEqual(self.run_record("openfootball", f"open-cups:{self.KEY}")[:3], ("ok", None, 3))

    def test_19o_a_reviewed_retraction_alone_may_go(self):
        france = next(k for k in self.before if "|France|Belgium|" in k)
        without = dict(self.body, matches=[m for m in self.body["matches"] if not pair(m, "France", "Belgium") and not pair(m, "Sweden", "Cuba")])
        with patch.dict(snapshot.RETRACTIONS, {("openfootball", france): "test: reviewed retraction"}):
            # The unreviewed Sweden–Cuba keeps the edition whole.
            self.assertKept(self.read_cup(self.KEY, without, NOW + timedelta(days=8)), "SNAPSHOT_DROPS_RESULT")
            alone = dict(self.body, matches=[m for m in self.body["matches"] if not pair(m, "France", "Belgium")])
            self.assertEqual(self.read_cup(self.KEY, alone, NOW + timedelta(days=16)), "ok")
        after = self.matches(self.KEY)
        self.assertEqual(set(after), set(self.before) - {france})


# -- open-matchday --
# OTHER: another folder only open-matchday gives and Agonetic still reads (SCO_3_league-one left the scope on 18 Nov 2026).
FOLDER, OTHER = "ENG_5_national-league", "WAL_1_cymru-premier"
RESULTS = ("date,home,away,ft_home,ft_away,ht_home,ht_away,home_shots,away_shots,home_corners,away_corners\n"
           "2026-11-01,North FC,South FC,2,1,1,0,11,7,6,3\n")
FIXTURES = "date,home,away,gw\n2026-11-29,South FC,North FC,16\n"
ROUND_RESULTS = "\n".join((RESULTS.splitlines()[0] + ",gw", RESULTS.splitlines()[1] + ",15", ""))


def league(folder=FOLDER, **over):
    return {"league": "National League", "folder": "data/" + folder, "results": 1, "fixtures": 1, "errors": [], **over}


def matchday_source(leagues, files):
    def get(url, *, as_text=False):
        if url.endswith("build_summary.json"):
            return {"season": "2627", "generated_utc": "2026-11-17T07:19:26Z", "leagues": leagues}
        name = url.removeprefix(open_matchday.RAW + "data/")
        if name not in files:
            raise SourceError("HTTP_404")
        return files[name]

    return get


class OpenMatchdayGuardTest(SnapshotDatabase):
    def read(self, leagues, files, at, db=None):
        """One due read of the europe scope: its outcome, rows written and unmatched."""
        get = matchday_source(leagues, files)
        outcome = sources.run_due(db or self.db, get, at, names={"open_matchday"})[("open_matchday", "europe")]
        return (outcome, *self.run_record("open_matchday", "europe")[2:])

    @staticmethod
    def files(folder=FOLDER, results=RESULTS, fixtures=FIXTURES):
        out = {}
        if results is not None:
            out[f"{folder}/results_2627.csv"] = results
        if fixtures is not None:
            out[f"{folder}/fixtures_2627.csv"] = fixtures
        return out

    def state(self, folder=FOLDER):
        return self.x(
            """SELECT p.provider_key, m.id, m.status::text, m.home_score, m.away_score, m.home_score_ht, m.away_score_ht,
                      m.revision, m.updated_at, m.xmin::text,
                      (SELECT json_agg(json_build_array(s.team_id, s.period::text, s.total_shots, s.corners, s.xmin::text)
                                       ORDER BY s.team_id, s.period) FROM core.team_match_stats s
                       WHERE s.season_id = m.season_id AND s.match_id = m.id)
               FROM core.matches m JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
               JOIN core.provider_ids p ON p.entity_type = 'match' AND p.entity_id = m.id
               WHERE cs.cup_key = %s ORDER BY 1""", (f"open-matchday:{folder}:2026/2027",)).fetchall()

    def stamps(self, folder=FOLDER):
        return self.x("SELECT cup_checked_at, cup_updated_at FROM core.competition_seasons WHERE cup_key = %s",
                      (f"open-matchday:{folder}:2026/2027",)).fetchone()

    def failures(self):
        return self.x("SELECT error_code, message FROM ops.parse_failures ORDER BY id").fetchall()

    def setUp(self):
        super().setUp()
        # These cases name real folders with built rows: the attested results of the 35-result ledger only, not the
        # ones the source published then dropped (FAILURE_MODES.md §41, created in any read of their edition).
        ledger = {k: r for k, r in open_matchday_history.RESULTS.items() if r.get("id_at_incident")}
        self.enterContext(patch.object(open_matchday_history, "RESULTS", ledger))
        self.assertEqual(self.read([league()], self.files(), NOW), ("ok", 2, 0))
        self.before = self.state()
        self.assertEqual([r[2:7] for r in self.before], [
            ("finished", 2, 1, 1, 0),  # North FC–South FC, 1 November
            ("not_started", None, None, None, None),  # South FC–North FC, 29 November
        ])
        self.assertEqual(len(self.before[0][10]), 2)  # the result's statistics, one row per side

    def assertKept(self, outcome, code, folder=FOLDER):
        self.assertEqual(outcome[0], "ok")
        self.assertGreaterEqual(outcome[2], 1)  # unmatched
        self.assertEqual(self.state(folder), self.before)
        found = [f for f in self.failures() if f[0] == code]
        self.assertTrue(found, self.failures())
        self.assertIn(f"open-matchday:{folder}:2026/2027", found[-1][1])

    def test_19p_a_fixture_with_the_key_of_a_result_is_that_result(self):
        stale = FIXTURES + "2026-11-01,North FC,South FC,15\n"
        outcome = self.read([league(fixtures=2)], self.files(fixtures=stale), NOW + timedelta(days=1))
        self.assertEqual(outcome, ("ok", 2, 0))
        self.assertEqual(self.state(), self.before)

    def test_19q_an_incomplete_folder_keeps_its_edition(self):
        header = RESULTS.splitlines()[0] + "\n"
        cases = (
            ("a header-only file", "ROW_COUNT_MISMATCH", [league()], self.files(results=header)),
            ("fewer rows than declared", "ROW_COUNT_MISMATCH", [league(results=2)], self.files()),
            ("errors reported", "SOURCE_REPORTED_ERRORS", [league(errors=["football-data: timeout"])], self.files()),
            ("boolean counts", "MANIFEST_INVALID", [league(results=True, fixtures=True)], self.files()),
            # sources/repro/probe.py missing_manifest_parts: a manifest describing neither file.
            ("neither file", "MANIFEST_INVALID", [league(results=False, fixtures=False)], self.files()),
        )
        for days, (name, code, leagues, files) in enumerate(cases, 1):
            with self.subTest(name):
                self.assertKept(self.read(leagues, files, NOW + timedelta(days=days)), code)

    def test_19r_a_result_row_without_its_goals_keeps_the_edition(self):
        for days, goals in enumerate((",", "2,", "2,x", "2,-1"), 1):
            with self.subTest(goals=goals):
                row = f"2026-11-01,North FC,South FC,{goals},1,0,11,7,6,3\n"
                self.assertKept(self.read([league()], self.files(results=RESULTS.splitlines()[0] + "\n" + row), NOW + timedelta(days=days)),
                                "INVALID_RESULT_ROW")

    def test_19s_a_result_dropped_or_listed_as_a_fixture_keeps_the_edition(self):
        other = RESULTS.splitlines()[0] + "\n2026-11-08,North FC,East FC,0,0,0,0,5,5,2,2\n"
        self.assertKept(self.read([league()], self.files(results=other), NOW + timedelta(days=1)), "SNAPSHOT_DROPS_RESULT")
        as_fixture = "date,home,away,gw\n2026-11-01,North FC,South FC,15\n2026-11-29,South FC,North FC,16\n"
        self.assertKept(self.read([league(results=0, fixtures=2)], self.files(results=None, fixtures=as_fixture), NOW + timedelta(days=2)),
                        "RESULT_DOWNGRADED")
        # The exact key can go only once it has been reviewed.
        key = self.before[0][0]
        with patch.dict(snapshot.RETRACTIONS, {("open_matchday", key): "test review"}):
            self.assertEqual(self.read([league(results=0)], self.files(results=None), NOW + timedelta(days=3)), ("ok", 1, 0))
        after, = self.state()
        self.assertEqual(after[:9], self.before[1][:9])  # the remaining fixture moves to position 0

    def test_19t_one_rejected_folder_does_not_hold_back_another(self):
        files = {**self.files(results="kickoff,home_team,away_team,home_score,away_score\n2026-11-01,North FC,South FC,2,1\n"), **self.files(OTHER, results=RESULTS.replace("North FC", "Elgin"))}
        outcome = self.read([league(), league(OTHER, league="Cymru Premier", fixtures=0)], files, NOW + timedelta(days=1))
        self.assertEqual(outcome, ("ok", 1, 1))
        self.assertKept(outcome, "INVALID_HEADER")
        self.assertEqual([r[2:5] for r in self.state(OTHER)], [("finished", 2, 1)])

    def test_19v_a_corrected_score_or_statistic_is_a_change_of_its_match(self):
        _, updated = self.stamps()
        corrected = RESULTS.replace(",2,1,1,0,11,", ",2,2,1,0,11,")
        self.assertEqual(self.read([league()], self.files(results=corrected), NOW + timedelta(days=1)), ("ok", 2, 0))
        result, fixture = self.state()
        self.assertEqual((result[2:5], result[7]), (("finished", 2, 2), self.before[0][7] + 1))
        self.assertEqual(fixture, self.before[1])
        self.assertGreater(self.stamps()[1], updated)
        shots = corrected.replace(",11,7,", ",0,7,")
        self.assertEqual(self.read([league()], self.files(results=shots), NOW + timedelta(days=2)), ("ok", 2, 0))
        again = self.state()[0]
        home = again[10][0]  # North FC (the first team written), the whole match
        self.assertEqual((again[7], home[1], home[2]), (result[7] + 1, "all", 0))
        self.assertEqual(again[10][1][2], 7)
        self.assertEqual(self.read([league()], self.files(results=shots), NOW + timedelta(days=3)), ("ok", 2, 0))
        self.assertEqual(self.state(), [again, fixture])

    def public_matches(self):
        return self.x("""SELECT r.match_id, r.gw, r.status, r.home_score, r.away_score, m.revision, m.xmin::text
                         FROM api.cup_table_rows r JOIN core.matches m ON m.id=r.match_id
                         WHERE r.competition=%s ORDER BY r.home""", (FOLDER,)).fetchall()

    def test_round_is_an_optional_observation_in_the_same_edition(self):
        self.read([league()], self.files(results=ROUND_RESULTS), NOW + timedelta(hours=6))
        original, fixture = self.public_matches()
        self.assertEqual(original[1], "15")
        for day, results in enumerate((RESULTS, ROUND_RESULTS.replace(",15\n", ",\n")), 1):
            with self.subTest(input=results):
                self.assertEqual(self.read([league()], self.files(results=results), NOW + timedelta(days=day)), ("ok", 2, 0))
                self.assertEqual(self.public_matches(), [original, fixture])

        changed = self.files(results=ROUND_RESULTS.replace(",15\n", ",17\n"),
                             fixtures=FIXTURES + "2026-12-06,Third FC,North FC,\n")
        self.assertEqual(self.read([league(fixtures=2)], changed, NOW + timedelta(days=3)), ("ok", 3, 0))
        corrected, old_fixture, new_fixture = self.public_matches()
        self.assertEqual(corrected[:6], (original[0], "17", *original[2:5], original[5] + 1))
        self.assertEqual(old_fixture, fixture)
        self.assertIsNone(new_fixture[1])
        self.assertEqual(self.read([league(fixtures=2)], changed, NOW + timedelta(days=4)), ("ok", 3, 0))
        self.assertEqual(self.public_matches(), [corrected, old_fixture, new_fixture])

    def test_a_match_moved_from_another_edition_keeps_no_foreign_round(self):
        _, fixture = self.public_matches()
        self.read([league(OTHER)], self.files(OTHER), NOW + timedelta(days=1))
        self.x("""UPDATE core.matches m SET competition_season_id=r.competition_season_id, round_id=r.id
                  FROM core.rounds r JOIN core.competition_seasons e ON e.id=r.competition_season_id
                  WHERE e.cup_key=%s AND r.name='16' AND m.id=%s""", (f"open-matchday:{OTHER}:2026/2027", fixture[0]))
        files = self.files(fixtures=FIXTURES.replace(",16", ","))
        self.assertEqual(self.read([league()], files, NOW + timedelta(days=2)), ("ok", 2, 0))
        current = self.public_matches()[1]
        self.assertEqual(current[:6], (fixture[0], None, *fixture[2:5], fixture[5] + 1))

    def test_a_published_result_in_another_edition_cannot_be_imported_as_a_fixture(self):
        _, fixture = self.public_matches()
        self.read([league(OTHER)], self.files(OTHER), NOW + timedelta(days=1))
        self.x("""UPDATE core.matches m SET competition_season_id=r.competition_season_id, round_id=r.id,
                    status='finished', home_score=2, away_score=1
                  FROM core.rounds r JOIN core.competition_seasons e ON e.id=r.competition_season_id
                  WHERE e.cup_key=%s AND r.name='16' AND m.id=%s""", (f"open-matchday:{OTHER}:2026/2027", fixture[0]))
        own, other = self.state(), self.state(OTHER)
        outcome = self.read([league()], self.files(), NOW + timedelta(days=2))
        self.assertEqual((self.state(), self.state(OTHER)), (own, other))
        self.assertEqual(outcome, ("ok", 0, 1))
        self.assertIn("RESULT_DOWNGRADED", {code for code, _ in self.failures()})

    def test_a_snapshot_cannot_remove_or_downgrade_a_result_published_since_its_read(self):
        # Since FAILURE_MODES.md §35 an import holds its edition's lock from its first read: a second open-matchday
        # import of the edition waits for it (checked here) and cannot publish inside its read any more. The result is
        # published there by a writer that does not take that lock (the match rows themselves, the second import's
        # values); the snapshot must still refuse to remove, downgrade or change it.
        from vega.store import connect_local

        for action in ("remove", "downgrade", "change"):
            with self.subTest(action=action):
                if action != "remove":
                    self.setUp()
                result, fixture = self.public_matches()
                keep = action != "remove"
                former = self.files(fixtures=FIXTURES.replace(",16", ",17") if keep else None)
                if action == "change":
                    former = self.files(results=ROUND_RESULTS.replace(",2,1,1,0,", ",3,1,1,0,"))
                finish = ROUND_RESULTS.replace(",15\n", ",18\n") + "2026-11-29,South FC,North FC,2,1,1,1,10,9,3,4,17\n"
                base_read = snapshot.stored
                published, waited, later, workers = [], [], [], []
                with connect_local(DSN) as writer, connect_local(DSN) as importer:
                    def stored(conn, provider, edition):
                        before = base_read(conn, provider, edition)
                        if conn is self.db and not published:
                            worker = Thread(target=lambda: later.append(self.read(
                                [league(results=2, fixtures=0)], self.files(results=finish, fixtures=None), NOW + timedelta(days=1, minutes=1), importer)))
                            worker.start()
                            workers.append(worker)
                            waited.append(blocked(self.db, importer))
                            with writer.transaction():
                                rounds = {name: writer.execute(
                                    """INSERT INTO core.rounds(competition_season_id, name) SELECT competition_season_id, %s FROM core.matches WHERE id=%s
                                       ON CONFLICT (competition_season_id, name) DO UPDATE SET name=EXCLUDED.name RETURNING id""",
                                    (name, fixture[0])).fetchone()[0] for name in ("17", "18")}
                                writer.execute("""UPDATE core.matches SET status='finished', home_score=2, away_score=1, home_score_ht=1, away_score_ht=1,
                                                  round_id=%s, revision=revision+1, updated_at=now() WHERE id=%s""", (rounds["17"], fixture[0]))
                                writer.execute("UPDATE core.matches SET round_id=%s, revision=revision+1, updated_at=now() WHERE id=%s",
                                               (rounds["18"], result[0]))
                            published.extend(self.public_matches())
                        return before

                    with patch.object(snapshot, "stored", stored):
                        outcome = self.read([league(fixtures=int(keep))], former, NOW + timedelta(days=1))
                    workers[0].join(20)
                    self.assertFalse(workers[0].is_alive())
                self.assertEqual(waited, [True])
                self.assertEqual(published[1][:6], (fixture[0], "17", "finished", 2, 1, fixture[5] + 1))
                with self.subTest(check="observable refusal"):
                    self.assertEqual(outcome, ("ok", 0, 1))
                    self.assertIn("SNAPSHOT_CHANGED", {code for code, _ in self.failures()})
                with self.subTest(check="published state"):
                    self.assertEqual(later, [("ok", 2, 0)])  # the second import, once the first has finished
                    self.assertEqual(self.public_matches()[1][:5], published[1][:5])
                    self.assertEqual(self.state()[1][0:5], (self.before[1][0], fixture[0], "finished", 2, 1))

    def test_only_the_current_provider_key_drives_a_snapshot(self):
        initial = self.public_matches()
        retired = (self.before[0][0].replace("2026-11-01", "2026-11-02"),
                   self.before[1][0].replace("2026-11-29", "2026-11-30"))
        for (mid, *_), key in zip(initial, retired):
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                      VALUES ('match','open_matchday',%s,%s,false)""", (key, mid))
        before = self.state()
        self.assertEqual(len(before), 4)
        with self.subTest(check="unchanged source"):
            checked, updated = self.stamps()
            self.assertEqual(self.read([league()], self.files(), NOW + timedelta(days=1)), ("ok", 2, 0))
            self.assertEqual(self.public_matches(), initial)
            self.assertEqual(self.state(), before)
            self.assertEqual(self.failures(), [])
            checked_again, updated_again = self.stamps()
            self.assertGreater(checked_again, checked)
            self.assertEqual(updated_again, updated)

        older = FIXTURES + "2026-11-02,North FC,South FC,15\n2026-11-30,South FC,North FC,16\n"
        with self.subTest(check="inactive keys supplied"):
            self.assertEqual(self.read([league(fixtures=3)], self.files(fixtures=older), NOW + timedelta(days=2)), ("ok", 0, 1))
            self.assertEqual(self.state(), before)
            failure = next(message for code, message in self.failures() if code == "INACTIVE_MATCH_KEY")
            self.assertTrue(all(key in failure for key in retired))

        with self.subTest(check="ordinary fixture withdrawal"):
            self.assertEqual(self.read([league(fixtures=0)], self.files(fixtures=None), NOW + timedelta(days=3)), ("ok", 1, 0))
            self.assertEqual(self.public_matches(), initial[:1])
            self.assertEqual(self.state(), [r for r in before if r[1] == initial[0][0]])
            self.assertIsNone(self.x("SELECT entity_id FROM core.provider_ids WHERE provider='open_matchday' AND provider_key=%s",
                                     (retired[1],)).fetchone())

    def fixture_dependents(self):
        match = self.public_matches()[1][0]
        self.x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,total_shots)
                  SELECT season_id,id,away_team_id,'all',9 FROM core.matches WHERE id=%s""", (match,))
        return match

    def test_shared_match_and_its_statistics_survive_a_withdrawal(self):
        match = self.fixture_dependents()
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('match','pitchapi','m_shared',%s)""", (match,))
        before = self.state()
        outcome = self.read([league(fixtures=0)], self.files(fixtures=None), NOW+timedelta(days=1))
        self.assertEqual(self.state(), before)
        self.assertEqual(outcome, ("ok", 1, 1))  # §35: the edition is written, the shared fixture kept and named
        self.assertIn("SHARED_MATCH", {code for code, _ in self.failures()})

    def test_third_party_odds_and_unattributed_events_survive_withdrawal(self):
        for index, dependent in enumerate(("odds", "goal", "possession", "half_shots")):
            with self.subTest(dependent=dependent):
                if index:
                    self.setUp()
                match = self.public_matches()[1][0]
                if dependent == "odds":
                    self.x("""INSERT INTO core.match_odds(season_id,match_id,bookmaker,title,home,draw,away,
                                  first_home,first_draw,first_away,fetched_at)
                              SELECT season_id,id,'book','Book',2.5,3,3.5,2.5,3,3.5,now() FROM core.matches WHERE id=%s""",
                           (match,))
                    # The foreign key must still protect even a legacy, unverified
                    # price. It survives in storage but cannot be shown publicly.
                    self.assertFalse(self.x("SELECT 1 FROM api.match_odds WHERE match_key=%s", (match,)).fetchall())
                    query = "SELECT home,draw,away FROM core.match_odds WHERE match_id=%s"
                elif dependent == "goal":
                    self.x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,team_id)
                              SELECT season_id,id,1,'goal',home_team_id FROM core.matches WHERE id=%s""", (match,))
                    query = "SELECT event_type,team_id FROM core.match_events WHERE match_id=%s"
                else:
                    self.x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,possession_pct,total_shots)
                              SELECT season_id,id,home_team_id,%s,%s,%s FROM core.matches WHERE id=%s""",
                           (("all", 60, None, match) if dependent == "possession" else ("first_half", None, 0, match)))
                    query = "SELECT period,possession_pct,total_shots FROM core.team_match_stats WHERE match_id=%s"
                data = self.x(query, (match,)).fetchall()
                self.assertTrue(data)
                before = self.public_matches()
                # §35: the edition is written, the fixture kept as stored and named.
                self.assertEqual(self.read([league(fixtures=0)], self.files(fixtures=None), NOW+timedelta(days=1)), ("ok", 1, 1))
                self.assertEqual(self.public_matches(), before)
                self.assertEqual(self.x(query, (match,)).fetchall(), data)
                messages = [m for code, m in self.failures() if code == "MATCH_HAS_DEPENDENTS"]
                self.assertTrue(any(self.before[1][0] in m or str(match) in m for m in messages), messages)

    def test_withdrawal_preserves_an_enrichment_of_an_existing_statistics_row(self):
        from vega.store import connect_local

        match = self.fixture_dependents()
        outcomes, complete = [], Event()

        def withdraw():
            outcomes.append(self.read([league(fixtures=0)], self.files(fixtures=None), NOW+timedelta(days=1)))
            complete.set()

        with connect_local(DSN) as writer, writer.transaction():
            writer.execute("UPDATE core.team_match_stats SET possession_pct=60 WHERE match_id=%s", (match,))
            worker = Thread(target=withdraw)
            worker.start()
            complete.wait(2)
        worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes, [("ok", 0, 1)])
        self.assertEqual(self.x("SELECT total_shots,possession_pct FROM core.team_match_stats WHERE match_id=%s",
                                (match,)).fetchall(), [(9, 60.0)])

    def test_a_concurrent_rotation_protects_withdrawal_update_and_reorder(self):
        from vega.store import connect_local

        actions = (
            ("withdraw", self.files(fixtures=None), 0),
            ("historical alias", self.files(fixtures=None), 0),
            ("update", self.files(fixtures=FIXTURES.replace(",16", ",17")), 1),
            ("reorder", self.files(), 1),
        )
        for index, (action, files, fixtures) in enumerate(actions):
            with self.subTest(action=action), connect_local(DSN) as writer:
                if index:
                    self.setUp()
                match = self.fixture_dependents()
                if action == "reorder":
                    self.x("UPDATE core.matches SET archive_position=12 WHERE id=%s", (match,))
                original = self.public_matches()
                outcomes = []
                with writer.transaction():
                    writer.execute("SELECT id FROM core.matches WHERE id=%s FOR UPDATE", (match,))
                    rotates = action != "historical alias"
                    if rotates:
                        writer.execute("""UPDATE core.provider_ids SET is_current=false WHERE entity_type='match'
                                          AND provider='open_matchday' AND entity_id=%s AND is_current""", (match,))
                    writer.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                                      VALUES ('match','open_matchday','next:alias',%s,%s)""",
                                   (match, rotates))
                    worker = Thread(target=lambda: outcomes.append(self.read([league(fixtures=fixtures)], files, NOW+timedelta(days=1))))
                    worker.start()
                    waiting = blocked(writer, self.db)
                worker.join(10)
                self.assertFalse(worker.is_alive())
                self.assertTrue(waiting)
                self.assertEqual(self.public_matches(), original)
                self.assertEqual(outcomes, [("ok", 0, 1)])
                self.assertIn("SNAPSHOT_CHANGED", {code for code, _ in self.failures()})
                self.assertEqual(self.x("SELECT total_shots FROM core.team_match_stats WHERE match_id=%s", (match,)).fetchall(), [(9,)])
                self.assertEqual(self.x("""SELECT is_current FROM core.provider_ids WHERE entity_type='match'
                                          AND entity_id=%s ORDER BY 1""", (match,)).fetchall(), [(False,), (True,)])

    def test_key_added_while_a_withdrawal_commits_cannot_become_orphaned(self):
        from vega.store import connect_local

        match = self.fixture_dependents()
        ready = Event()
        added = []
        remove = snapshot.remove
        with connect_local(DSN) as writer:
            def attach():
                ready.set()
                try:
                    writer.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                                      VALUES ('match','pitchapi','m_late',%s)""", (match,))
                except psycopg.errors.ForeignKeyViolation:
                    added.append("missing parent")
                else:
                    added.append("inserted")

            worker = Thread(target=attach)
            waited = []

            def pause(conn, *args):
                count = remove(conn, *args)
                worker.start()
                self.assertTrue(ready.wait(5))
                waited.append(blocked(conn, writer, timeout=1))
                return count

            with patch.object(snapshot, "remove", pause):
                outcome = self.read([league(fixtures=0)], self.files(fixtures=None), NOW+timedelta(days=1))
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcome, ("ok", 1, 0))
        self.assertEqual(added, ["missing parent"])
        self.assertEqual(waited, [True])
        self.assertIsNone(self.x("SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND entity_id=%s", (match,)).fetchone())
        self.assertIsNone(self.x("SELECT 1 FROM core.team_match_stats WHERE match_id=%s", (match,)).fetchone())


    # 22a, 22b (FAILURE_MODES.md §22, written before the code): a later file without a statistic keeps it; a
    # stated value, 0 included, replaces it once.
    def test_22a_missing_statistic_columns_or_cells_keep_the_stored_values(self):
        _, updated = self.stamps()
        without_columns = "date,home,away,ft_home,ft_away,ht_home,ht_away\n2026-11-01,North FC,South FC,2,1,1,0\n"
        empty_cells = RESULTS.splitlines()[0] + "\n2026-11-01,North FC,South FC,2,1,1,0,,,,\n"
        for days, (name, results) in enumerate((("no statistic columns", without_columns), ("empty cells", empty_cells)), 1):
            with self.subTest(name):
                self.assertEqual(self.read([league()], self.files(results=results), NOW + timedelta(days=days)), ("ok", 2, 0))
                self.assertEqual(self.state(), self.before)  # ids, revision, updated_at, statistics and their row versions
                self.assertEqual(self.stamps()[1], updated)
                self.assertEqual(self.failures(), [])


    def test_sparse_open_matchday_correction_keeps_other_fields_and_the_halftime_pair(self):
        original = self.before[0]
        match = original[1]
        home, away = self.x("SELECT home_team_id, away_team_id FROM core.matches WHERE id=%s", (match,)).fetchone()
        self.x("""UPDATE core.team_match_stats SET xg=1.25,passes=455
                   WHERE season_id=2026 AND match_id=%s AND team_id=%s AND period='all'""", (match, home))

        def extra_row():
            self.x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,blocked_shots)
                       VALUES (2026,%s,%s,'second_half',4) ON CONFLICT DO NOTHING""", (match, away))

        def stats():
            return self.x("""SELECT team_id,period::text,corners,blocked_shots,xg,passes,xmin::text
                              FROM core.team_match_stats WHERE season_id=2026 AND match_id=%s ORDER BY team_id,period""",
                          (match,)).fetchall()

        extra_row()
        before = stats()
        source = "date,home,away,ft_home,ft_away,home_corners\n2026-11-01,North FC,South FC,2,1,0\n"
        self.assertEqual(self.read([league()], self.files(results=source), NOW + timedelta(days=1)), ("ok", 2, 0))
        state = self.state()[0]
        self.assertEqual(state[:5], original[:5])
        self.assertEqual(state[7], original[7] + 1)
        with self.subTest("score at halftime"):
            self.assertEqual(state[5:7], (1, 0))
        with self.subTest("same key outside columns"):
            self.assertEqual(stats()[0][:6], (home, "all", 0, None, 1.25, 455))
        with self.subTest("independent period"):
            self.assertEqual(stats()[-1], before[-1])
        extra_row()
        before, stamps = stats(), self.stamps()
        no_halftime_or_stats = "date,home,away,ft_home,ft_away,ht_home\n2026-11-01,North FC,South FC,2,1,1\n"
        self.assertEqual(self.read([league()], self.files(results=no_halftime_or_stats), NOW + timedelta(days=2)), ("ok", 2, 0))
        self.assertEqual((self.state()[0], stats(), self.stamps()[1]), (state, before, stamps[1]))

    def test_attested_final_accepts_late_stats_without_moving_the_match(self):
        folder = "ENG_6_national-league-north"
        header = "date,home,away,ft_home,ft_away"
        row = "2026-08-31,AFC Telford,Bedford,0,1"
        plain = f"{header}\n{row}\n"
        enriched = f"{header},ht_home,ht_away,home_corners\n{row},0,1,4\n"
        scope = [league(folder, results=1, fixtures=0)]
        def read_result(day, body):
            self.assertEqual(self.read(scope, self.files(folder, results=body, fixtures=None), NOW + timedelta(days=day)),
                             ("ok", 1, 0))
            state = self.state(folder)[0]
            position = self.x("SELECT archive_position FROM core.matches WHERE id=%s", (state[1],)).fetchone()[0]
            return state, position

        original, before_position = read_result(1, plain)
        state, position = read_result(2, enriched)
        self.assertEqual((state[0:5], position), (original[0:5], before_position))
        self.assertEqual(state[5:8], (0, 1, original[7] + 1))
        self.assertEqual(state[10][0][1:4], ["all", None, 4])
        self.assertEqual(read_result(3, plain), (state, position))

    def test_a_qualified_league_keeps_only_the_proven_rolling_prefix(self):
        folder = "ENG_6_national-league-north"
        first_day = datetime(2026, 9, 5, tzinfo=timezone.utc)
        past = "2026-08-31,First Home,First Away,1,0"
        overlap = [
            f"{(first_day + timedelta(days=i // 10)).date()},Home {i},Away {i},1,0"
            for i in range(60)
        ]
        new = "2026-11-18,New Home,New Away,0,1"

        def read_day(rows, step):
            body = "date,home,away,ft_home,ft_away\n" + "\n".join(rows) + "\n"
            return self.read([league(folder, results=len(rows), fixtures=0)],
                             self.files(folder, results=body, fixtures=None), NOW + timedelta(days=step))

        self.assertEqual(read_day([past, *overlap], 1), ("ok", 61, 0))
        first = self.state(folder)[0]
        self.assertIn("2026-08-31", first[0])
        self.assertEqual(read_day([*overlap, new], 2), ("ok", 62, 0))
        accepted = self.state(folder)
        self.assertEqual(accepted[0], first)
        self.assertEqual(len(accepted), 62)
        self.assertEqual(read_day([*overlap, new], 3), ("ok", 62, 0))
        self.assertEqual(self.state(folder), accepted)
        # Missing the first of several matches on the boundary day is an interior omission.
        for step, invalid in ((4, [*overlap[1:], new]), (5, [*overlap[-3:], new])):
            with self.subTest(step=step):
                self.assertEqual(read_day(invalid, step), ("ok", 0, 1))
                self.assertEqual(self.failures()[-1][0], "SNAPSHOT_DROPS_RESULT")
                self.assertEqual(self.state(folder), accepted)


class SharedCupSheetTest(SnapshotDatabase):
    # openfootball/south-america, copa-libertadores/2024_copas.txt (CC0).
    KEY = "copa-sudamericana:2024"
    TEXT = """= Copa Sudamericana 2024
# Matches 3
▪ Preliminary round
  Tue Mar 5 2024
    19:00  Real Tomayapo (BOL)     v Jorge Wilstermann (BOL)  4-3 pen. (0-0)
    21:30  Deportivo Garcilaso (PER) v AD Tarma (PER)           4-3 pen. (0-0)
  Wed Mar 6
    21:30  Deportivo Cuenca (ECU)  v Delfín SC (ECU)          2-5 (0-3)
"""
    MORE = """▪ Group A
  Tue Apr 2
    23:00  Universidad Cesar Vallejo (PER) v Defensa y Justicia (ARG)  0-1 (0-0)
"""

    def stage(self):
        self.assertEqual(self.read_cup(self.KEY, self.TEXT, NOW), "ok")
        # Two matches have active bindings from both sources. The owner gives its own
        # date and repeats the regulation score on shoot-outs without extra time.
        self.edition_id = self.edition(self.KEY)[0]
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'match','opta','shared-'||id,id FROM core.matches
                  WHERE competition_season_id=%s AND archive_position<2""", (self.edition_id,))
        self.x("""UPDATE core.matches SET source='opta',match_date=match_date+archive_position::int,
                  home_score_90=home_score,away_score_90=away_score,revision=revision+1
                  WHERE competition_season_id=%s AND archive_position<2""", (self.edition_id,))
        self.x("UPDATE core.competition_seasons SET cup_digest='earlier-projection' WHERE id=%s", (self.edition_id,))

    def read_shared(self, text, day):
        if self.MORE in text:
            text = text.replace("# Matches 3", "# Matches 4")
        self.x("SET ROLE vega_collect")
        try:
            return self.read_cup(self.KEY, text, NOW + timedelta(days=day))
        finally:
            self.x("RESET ROLE")

    def public(self):
        competition, = self.x("""SELECT competition_id FROM api.cup_editions
                                 WHERE competition='copa-sudamericana' AND season='2024'""").fetchone()
        answer = self.api(f"/api/cups/edition?competition={competition}&season=2024")
        self.assertEqual(answer["status"], 200)
        return answer["body"]["matches"]

    def test_existing_keys_keep_the_owners_day_and_shootout_without_touching_a_parent(self):
        self.stage()
        before, visible = self.matches(self.KEY), self.public()
        self.assertEqual([m["date"] for m in visible], ["2024-03-05", "2024-03-06", "2024-03-06"])
        self.assertEqual(self.read_shared(self.TEXT, 1), "ok")
        self.assertEqual(self.matches(self.KEY), before)
        self.assertEqual(self.public(), visible)
        self.assertEqual(self.read_shared(self.TEXT + self.MORE, 2), "ok")
        after = self.matches(self.KEY)
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual(self.public()[:3], visible)
        self.assertEqual(self.read_shared(self.TEXT + self.MORE, 3), "ok")
        self.assertEqual(self.matches(self.KEY), after)

    def test_a_real_change_or_a_retired_key_is_still_refused(self):
        self.stage()
        before = self.matches(self.KEY), self.edition(self.KEY)
        for day, (old, new) in enumerate((
                ("4-3 pen.", "3-4 pen."), ("(0-0)", "(1-1)"), ("Tue Mar 5", "Mon Mar 4"),
                ("Preliminary round", "Other round"), ("AD Tarma", "Other team")), 1):
            with self.subTest(new=new):
                self.assertIn(self.read_shared(self.TEXT.replace(old, new) + self.MORE, day),
                              ("SHARED_MATCH", "SNAPSHOT_DROPS_RESULT", "PERIODS_CONFLICT"))
                self.assertEqual((self.matches(self.KEY), self.edition(self.KEY)), before)
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND provider='opta'")
        self.assertEqual(self.read_shared(self.TEXT, 6), "SHARED_MATCH")
        self.assertEqual((self.matches(self.KEY), self.edition(self.KEY)), before)

    def test_disagreeing_stored_facts_cannot_be_excused_by_the_date(self):
        self.stage()
        for day, alteration in enumerate(("match_date=match_date+1", "match_date=match_date-2",
                                           "home_score_90=NULL,away_score_90=NULL,home_score=1,away_score=1",
                                           "home_team_id=away_team_id,away_team_id=home_team_id"), 1):
            with self.subTest(alteration=alteration), self.db.transaction(force_rollback=True):
                self.x(f"UPDATE core.matches SET {alteration} WHERE competition_season_id=%s AND archive_position=1", (self.edition_id,))
                before = self.matches(self.KEY), self.edition(self.KEY)
                self.assertEqual(self.read_shared(self.TEXT + self.MORE, day), "SHARED_MATCH")
                self.assertEqual((self.matches(self.KEY), self.edition(self.KEY)), before)

    def test_only_a_late_kickoff_can_confirm_the_owners_next_day(self):
        self.stage()
        before = self.matches(self.KEY), self.edition(self.KEY)
        for day, slot in enumerate(("19:00", "20:59", "25:00", ""), 1):
            with self.subTest(slot=slot):
                self.assertEqual(self.read_shared(self.TEXT.replace("21:30", slot, 1), day), "SHARED_MATCH")
                self.assertEqual((self.matches(self.KEY), self.edition(self.KEY)), before)
        # A previous day's last time is never carried to a new date.
        self.x("""UPDATE core.matches SET source='opta',match_date=match_date+1
                  WHERE competition_season_id=%s AND archive_position=2""", (self.edition_id,))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'match','opta','third',id FROM core.matches
                  WHERE competition_season_id=%s AND archive_position=2""", (self.edition_id,))
        self.assertEqual(self.read_shared(self.TEXT.replace("21:30  Deportivo Cuenca", "       Deportivo Cuenca"), 5), "SHARED_MATCH")

    def test_one_time_slot_can_cover_several_matches_on_the_same_day(self):
        self.stage()
        self.x("""UPDATE core.matches SET match_date=match_date+1
                  WHERE competition_season_id=%s AND archive_position=0""", (self.edition_id,))
        before = self.matches(self.KEY)
        same_time = self.TEXT.replace("21:30  Deportivo Garcilaso", "       Deportivo Garcilaso").replace("19:00", "21:00")
        self.assertEqual(self.read_shared(same_time, 1), "ok")
        self.assertEqual(self.matches(self.KEY), before)
        # A clock change on the next read must not be hidden by yesterday's digest.
        self.assertEqual(self.read_shared(same_time.replace("21:00", "19:00"), 2), "SHARED_MATCH")
        self.assertEqual(self.matches(self.KEY), before)

    def test_an_extra_listing_on_the_owners_day_cannot_duplicate_a_shared_game(self):
        self.stage()
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  SELECT 'team','openfootball','name:AD Tarma',away_team_id,false FROM core.matches
                  WHERE competition_season_id=%s AND archive_position=1""", (self.edition_id,))
        before = self.matches(self.KEY), self.edition(self.KEY)
        for day, (team, result) in enumerate((("AD Tarma (PER)", "4-3 pen. (0-0)"), ("AD Tarma", "3-0 (0-0)")), 1):
            with self.subTest(team=team):
                duplicate = f"    21:30  Deportivo Garcilaso (PER) v {team}      {result}\n"
                text = self.TEXT.replace("# Matches 3", "# Matches 4") + duplicate
                self.assertEqual(self.read_shared(text, day), "SHARED_MATCH")
                self.assertEqual((self.matches(self.KEY), self.edition(self.KEY)), before)

    def test_the_original_sheet_day_is_also_reserved_for_both_clubs(self):
        self.stage()
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  SELECT 'team','openfootball','name:AD Tarma',away_team_id,false FROM core.matches
                  WHERE competition_season_id=%s AND archive_position=1""", (self.edition_id,))
        before = self.matches(self.KEY), self.edition(self.KEY)
        for day, sides in enumerate(("Deportivo Garcilaso (PER) v AD Tarma", "AD Tarma v Deportivo Garcilaso (PER)"), 1):
            with self.subTest(sides=sides), self.db.transaction(force_rollback=True):
                local = self.TEXT.replace("# Matches 3", "# Matches 4")
                extra = f"    21:30  {sides}     4-3 pen. (0-0)\n"
                text = local.replace("  Wed Mar 6", extra + "  Wed Mar 6")
                self.assertEqual(self.read_shared(text, day), "SHARED_MATCH")
                self.assertEqual((self.matches(self.KEY), self.edition(self.KEY)), before)


class CupApiScoreTest(SnapshotDatabase):
    """22c: the 90-minute score is never invented: source -> cups.save -> PostgreSQL -> the real /api/cups/edition."""

    def edition_scores(self, matches):
        with self.db.transaction():
            cups.save(self.db, "open-cups", "euro", "2024", {"name": "Scores", "matches": matches}, NOW)
        competition = self.x("SELECT competition_id FROM api.cup_editions WHERE competition = 'euro' AND season = '2024'").fetchone()[0]
        out = self.api(f"/api/cups/edition?competition={competition}&season=2024")
        self.assertEqual(out["status"], 200)
        return {(m["team1"], m["team2"]): m.get("score") for m in out["body"]["matches"]}

    def test_22c_extra_time_without_regulation_has_no_ft(self):
        scores = self.edition_scores([
            {"date": "2024-07-01", "team1": "One", "team2": "Two", "score": {"et": [2, 1]}},
            {"date": "2024-07-02", "team1": "Three", "team2": "Four", "score": {"ft": [1, 1], "et": [2, 1]}},
            {"date": "2024-07-03", "team1": "Five", "team2": "Six", "score": {"ft": [0, 0], "et": [0, 0], "p": [4, 3]}},
            {"date": "2024-07-04", "team1": "Seven", "team2": "Eight", "score": {"ft": [3, 0]}},
        ])
        self.assertEqual(scores[("One", "Two")], {"et": [2, 1]})
        self.assertEqual(scores[("Three", "Four")], {"ft": [1, 1], "et": [2, 1]})
        self.assertEqual(scores[("Five", "Six")], {"ft": [0, 0], "et": [0, 0], "p": [4, 3]})
        self.assertEqual(scores[("Seven", "Eight")], {"ft": [3, 0]})


class CupCatalogueLogoTest(SnapshotDatabase):
    """C6 (FAILURE_MODES.md §22, written before the code): a cup-only competition's verified logo reaches the catalogue
    by the edition's own competition (its FK), additively: source -> open_matchday.save -> PostgreSQL -> the real API."""

    def test_the_catalogue_carries_the_competition_logo(self):
        results = [{"date": "2026-08-01", "home": "Brickfield", "away": "Llanuwchllyn", "ft_home": "5", "ft_away": "1"}]
        with self.db.transaction():
            open_matchday.save(self.db, "WAL_2_cymru-north", "Cymru North", "2026/2027", results, [], NOW)
        reference = "https://media.vega.invalid/sha256/" + "0b2958916b260998034409a86e6ede3879dd706020e0371df9b9e03ddb826022" + ".png"
        logo = self.x("INSERT INTO core.assets(kind, source_url, s3_key) VALUES ('logo', %s, 'sources/v2/images/x.png') RETURNING id", (reference,)).fetchone()[0]
        competition = self.x("SELECT competition_id FROM core.competition_seasons WHERE cup_key LIKE 'open-matchday:WAL_2_cymru-north:%'").fetchone()[0]
        self.x("UPDATE core.competitions SET logo_asset_id = %s WHERE id = %s", (logo, competition))
        index = self.api("/api/cup-index?kind=supplemental")
        self.assertEqual(index["status"], 200)
        [entry] = index["body"]["competitions"]
        self.assertEqual((entry["folder"], entry["image_url"]), ("WAL_2_cymru-north", reference))
        cups = self.api("/api/cups/index")["body"]["cups"]
        self.assertEqual([c.get("imageUrl") for c in cups if c["key"] == "WAL_2_cymru-north"], [reference])
        # No logo: the field is absent, the body otherwise as before.
        self.x("UPDATE core.competitions SET logo_asset_id = NULL WHERE id = %s", (competition,))
        self.assertNotIn("image_url", self.api("/api/cup-index?kind=supplemental")["body"]["competitions"][0])


class CupLogosTest(SnapshotDatabase):
    """19.4 L1–L6: reviewed competition logos through curated.cup_logos."""

    LOGOS = json.loads((REPO / "dashboard/shared/cup-logos.json").read_text())["logos"]

    def competition(self, provider, key, name, logo=None):
        comp = self.x("INSERT INTO core.competitions(name, logo_asset_id) VALUES (%s, %s) RETURNING id", (name, logo)).fetchone()[0]
        self.x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('competition', %s, %s, %s)",
               (provider, key, comp))
        return comp

    def logo(self, comp):
        return self.x("""SELECT a.id, a.kind::text, a.source_url, a.author FROM core.competitions c
                         LEFT JOIN core.assets a ON a.id = c.logo_asset_id WHERE c.id = %s""", (comp,)).fetchone()

    def test_L1_to_L6(self):
        own = self.x("INSERT INTO core.assets(kind, source_url) VALUES ('logo', 'https://cdn.pitchapi.dev/l/world-cup.png') RETURNING id").fetchone()[0]
        ids = {
            "aut": self.competition("vega", "cup:open-matchday:AUT_CUP_ofb-cup", "OFB Cup"),
            "aut_archive": self.competition("vega", "cup:open-cups:austria-cup-archive", "austria-cup-archive"),
            "dfb": self.competition("vega", "cup:open-matchday:GER_CUP_dfb-pokal", "DFB-Pokal"),
            "dfb_archive": self.competition("vega", "cup:open-cups:germany-cup-archive", "germany-cup-archive"),
            "dfb_openligadb": self.competition("vega", "cup:openligadb:germany-cup", "germany-cup"),
            "unl": self.competition("vega", "cup:openligadb:nations-league", "nations-league"),
            "unl_results": self.competition("vega", "cup:nations-results:nations-league", "nations-league"),
            "world_cup": self.competition("pitchapi", "l_1XLtP0", "World Cup"),
        }
        self.x("""INSERT INTO core.family_artwork_qualifications(competition_id,asset_id,certificate,manifest_sha256)
                  VALUES (%s,%s,'{"asset_role":"competition_logo","competition_identity_only":true}',repeat('a',64))""",
               (ids["world_cup"], own))
        self.x("UPDATE core.competitions SET logo_asset_id=%s WHERE id=%s", (own, ids["world_cup"]))
        with self.db.transaction():
            curated.cup_logos(self.db)
        aut = self.logo(ids["aut"])
        self.assertEqual(aut[1:], ("logo", self.LOGOS["open-matchday:AUT_CUP_ofb-cup"]["imageUrl"], "SportScore"))
        self.assertEqual(self.logo(ids["aut_archive"])[0], aut[0])
        self.assertEqual(self.logo(ids["dfb"])[2], self.LOGOS["open-matchday:GER_CUP_dfb-pokal"]["imageUrl"])
        self.assertEqual({self.logo(ids[k])[0] for k in ("dfb", "dfb_archive", "dfb_openligadb")}, {self.logo(ids["dfb"])[0]})
        self.assertEqual(self.logo(ids["unl_results"])[0], self.logo(ids["unl"])[0])
        self.assertEqual(self.logo(ids["unl"])[2], self.LOGOS["openligadb:nations-league"]["imageUrl"])
        self.assertEqual(self.logo(ids["world_cup"])[0], own)  # L4
        # L3: the competitions of the other keys are not in this base: nothing created for them.
        self.assertEqual(self.x("SELECT count(*) FROM core.competitions").fetchone()[0], len(ids))
        # L6: a second pass writes nothing.
        assets = self.x("SELECT count(*) FROM core.assets").fetchone()[0]
        rows = self.x("SELECT id, logo_asset_id, updated_at, xmin::text FROM core.competitions ORDER BY id").fetchall()
        with self.db.transaction():
            curated.cup_logos(self.db)
        self.assertEqual(self.x("SELECT count(*) FROM core.assets").fetchone()[0], assets)
        self.assertEqual(self.x("SELECT id, logo_asset_id, updated_at, xmin::text FROM core.competitions ORDER BY id").fetchall(), rows)


class CupLogoKeysTest(unittest.TestCase):
    def test_L5_every_logo_key_and_alias_is_named_by_a_source_family_or_the_site(self):
        logos = json.loads((REPO / "dashboard/shared/cup-logos.json").read_text())["logos"]
        for key in logos:
            self.assertTrue(key.startswith("l_") or key.split(":", 1)[0] in curated.CUP_FAMILY, key)
        archives = dict(re.findall(r'"([A-Z]{3}_CUP_[a-z0-9-]+)": \{\s*key: "([a-z-]+)"',
                                   (REPO / "dashboard/frontend/src/services/cup-archives.js").read_text()))
        self.assertEqual(sorted(archives.values()), sorted(cups.NATIONAL_CUP_ARCHIVES))
        site = {(f"open-matchday:{folder}", f"cup:open-cups:{key}") for folder, key in archives.items()}
        site |= {("open-matchday:GER_CUP_dfb-pokal", "cup:openligadb:germany-cup"),
                 ("openligadb:nations-league", "cup:nations-results:nations-league")}
        aliases = {(key, also) for key, targets in curated.CUP_LOGO_ALSO.items() for also in targets}
        self.assertEqual(aliases, site)
        self.assertTrue(all(key in logos for key, _ in aliases))


class CupPublishedPhasesTest(SnapshotDatabase):
    def edition_response(self, competition, season):
        [public] = self.x("SELECT competition_id FROM api.cup_editions WHERE competition=%s AND season=%s",
                          (competition, season)).fetchone()
        return self.api(f"/api/cups/edition?competition={public}&season={season}")["body"]

    def test_verified_award_and_source_loss(self):
        text = (ROOT / "tests/fixtures/openfootball/france-2024.txt").read_text()
        key = "france-cup:2024/2025"
        self.assertEqual(self.read_cup(key, text.replace("[awarded]", ""), NOW), "ok")
        match = lambda: next(m for m in self.edition_response("france-cup", "2024/2025")["matches"]
                             if m["team1"] == "Tours FC" and m["team2"] == "FC Lorient")
        self.assertEqual(match()["score"], {"ft": [0, 3]})
        self.assertEqual(self.read_cup(key, text, NOW + timedelta(days=1)), "ok")
        approved = match()
        self.assertEqual((approved["status"], approved["awardScore"]), ("awarded", [0, 3]))
        self.assertNotIn("score", approved)
        before = self.matches(key)
        self.assertEqual(self.read_cup(key, text.replace("[awarded]", ""), NOW + timedelta(days=2)), "PERIODS_CONFLICT")
        self.assertEqual(self.matches(key), before)
        self.assertEqual(match(), approved)

    def legacy_club_final(self):
        key = "club-world-cup:2021"
        text = (ROOT / "tests/fixtures/openfootball/openfootball-2021.txt").read_text()
        self.assertEqual(self.read_cup(key, text, NOW), "ok")
        # The previous reader copied the aet total twice and never read half times.
        edition = self.edition(key)[0]
        self.x("""UPDATE core.matches SET home_score_90=home_score_et,away_score_90=away_score_et,
                  home_score_ht=NULL,away_score_ht=NULL WHERE competition_season_id=%s""", (edition,))
        with serve_editions(self.tmp, {key: text}):
            body = cups.bridge("projection", "open-cups", "competition=club-world-cup&season=2021")["body"]
        for game in body["matches"]:
            game["score"].pop("ht")
            if "et" in game["score"]:
                game["score"]["ft"] = game["score"]["et"]
        # 85567cb42 used [name, matches, reader version] for the check on a later pass.
        old = json.dumps([body["name"], body["matches"], 2], sort_keys=True, ensure_ascii=False)
        self.x("UPDATE core.competition_seasons SET cup_digest=%s WHERE id=%s", (hashlib.sha256(old.encode()).hexdigest(), edition))
        return key, text, edition

    def test_restore_the_regulation_draw_on_a_previously_imported_club_final(self):
        from vega.worker import publish

        key, text, edition = self.legacy_club_final()
        # Source spellings can outlive a change of display name. Changing a period must never rename a club.
        self.x("UPDATE core.teams SET name='Chelsea' WHERE name='Chelsea FC (ENG)'")
        teams = self.x("SELECT id,name,xmin::text FROM core.teams ORDER BY id").fetchall()
        before = self.matches(key)
        self.assertEqual(len(before), 8)
        self.assertIsNotNone(publish(self.db, NOW, force=True))
        self.assertEqual(self.collect_edition(key, text, NOW + timedelta(days=1)), "ok")
        self.assertEqual(self.edition(key)[0], edition)
        self.assertEqual(teams, self.x("SELECT id,name,xmin::text FROM core.teams ORDER BY id").fetchall())
        self.assertIsNotNone(publish(self.db, NOW + timedelta(days=1), force=True))
        after = self.matches(key)
        self.assertEqual(list(before), list(after))
        for ref, row in after.items():
            self.assertEqual(row[:5], before[ref][:5])  # parent, order, status, result
            if row[9] is None:
                self.assertEqual(row[5:7], before[ref][5:7])
            self.assertEqual(row[9:13], before[ref][9:13])  # extra time and shoot-out
            self.assertEqual(row[-3], before[ref][-3] + 1)
        published = self.edition_response("club-world-cup", "2021")["matches"]
        self.assertEqual([m["score"]["ht"] for m in published],
                         [[3, 0], [0, 0], [2, 1], [3, 0], [1, 0], [0, 1], [0, 3], [0, 0]])
        self.assertEqual(published[-1]["score"], {"ft": [1, 1], "ht": [0, 0], "et": [2, 1]})
        self.assertEqual(self.read_cup(key, text, NOW + timedelta(days=2)), "ok")
        self.assertEqual(self.matches(key), after)
        self.assertIsNone(publish(self.db, NOW + timedelta(days=2), force=True))
        self.assertEqual(self.read_cup(key, text.replace("(1-1, 0-0)", "(2-1, 0-0)"),
                                      NOW + timedelta(days=3)), "PERIODS_CONFLICT")
        self.assertEqual(self.matches(key), after)

    def test_club_final_review_rejects_an_extra_parent_without_an_active_openfootball_key(self):
        key, text, edition = self.legacy_club_final()
        self.x("""INSERT INTO core.matches(competition_season_id,season_id,status,source,match_date)
                  SELECT id,season_id,'not_started','opta',DATE '2022-02-13' FROM core.competition_seasons WHERE id=%s""",
               (edition,))
        before = self.matches(key), self.edition(key)
        self.assertEqual(self.collect_edition(key, text, NOW + timedelta(days=1)), "PERIODS_CONFLICT")
        self.assertEqual((self.matches(key), self.edition(key)), before)

    def test_club_final_review_cannot_authorize_another_change(self):
        key, text, edition = self.legacy_club_final()
        before = self.matches(key)
        for day, (old, new) in enumerate((
                ("(1-1, 0-0)", "(0-0, 0-0)"), ("2-1 a.e.t.", "3-1 a.e.t."),
                ("4-1 (3-0)", "4-1 (2-0)"), ("2-1 a.e.t. (1-1, 0-0)", "2-1 a.e.t."),
                ("(1-1, 0-0)", "(1-1, 1-0)")), 1):
            with self.subTest(new=new):
                self.assertIn(old, text)
                self.assertEqual(self.read_cup(key, text.replace(old, new), NOW + timedelta(days=day)), "PERIODS_CONFLICT")
                self.assertEqual(self.matches(key), before)
        self.x("""UPDATE core.matches SET home_score_90=0,away_score_90=0 WHERE
                  competition_season_id=%s AND home_score_et IS NOT NULL""", (edition,))
        changed = self.matches(key)
        self.assertEqual(self.read_cup(key, text, NOW + timedelta(days=6)), "PERIODS_CONFLICT")
        self.assertEqual(self.matches(key), changed)

    def test_club_final_review_stops_on_a_changed_team_or_another_source(self):
        key, text, edition = self.legacy_club_final()
        self.x("""UPDATE core.provider_ids SET is_current=false
                  WHERE entity_type='team' AND provider='openfootball' AND provider_key='name:Chelsea FC (ENG)'""")
        before = self.matches(key)
        self.assertEqual(self.read_cup(key, text, NOW + timedelta(days=1)), "PERIODS_CONFLICT")
        self.assertEqual(self.matches(key), before)
        self.x("""UPDATE core.provider_ids SET is_current=true
                  WHERE entity_type='team' AND provider='openfootball' AND provider_key='name:Chelsea FC (ENG)'""")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'match','opta','shared',id FROM core.matches
                  WHERE competition_season_id=%s AND home_score_et IS NOT NULL""", (edition,))
        shared = self.matches(key)
        self.assertIn(self.read_cup(key, text, NOW + timedelta(days=2)), ("SHARED_MATCH", "PERIODS_CONFLICT"))
        self.assertEqual(self.matches(key), shared)

    def test_club_world_cup_22_halves_and_edition_notification(self):
        from vega.worker import publish

        count = 0
        for year in (2021, 2022, 2023):
            key = f"club-world-cup:{year}"
            text = (ROOT / f"tests/fixtures/openfootball/openfootball-{year}.txt").read_text()
            self.assertEqual(self.read_cup(key, text, NOW), "ok")
            matches = self.edition_response("club-world-cup", str(year))["matches"]
            count += len(matches)
            self.assertTrue(all(m["score"].get("ht") is not None for m in matches))
            if year == 2021:
                self.assertEqual(matches[-1]["score"], {"ft": [1, 1], "ht": [0, 0], "et": [2, 1]})
            generation = publish(self.db, NOW, force=True)
            self.assertIsNotNone(generation)
            old = self.matches(key)
            self.assertEqual(self.read_cup(key, text, NOW + timedelta(days=1)), "ok")
            self.assertIsNone(publish(self.db, NOW + timedelta(days=1), force=True))
            self.assertEqual(self.matches(key), old)
        self.assertEqual(count, 22)

    # Frozen OpenFootball text -> real bridge -> scheduled source -> PostgreSQL -> public cup route.
    # This independent list is in file order, including the goalless coin toss and the first, drawn
    # final in 1968, all three golden goals, the silver goal and ten shoot-outs.
    EURO_90 = {
        "1960": [(1, 1)],
        "1964": [(1, 1), (1, 1)],
        "1968": [(0, 0), (1, 1)],
        "1976": [(1, 1), (2, 2), (2, 2), (2, 2)],
        "1984": [(1, 1), (1, 1)],
        "1992": [(2, 2)],
        "1996": [(0, 0), (0, 0), (0, 0), (1, 1), (1, 1)],
        "2000": [(1, 1), (0, 0), (1, 1)],
        "2004": [(1, 1), (0, 0), (0, 0)],
    }

    def euro(self, year):
        raw = (FIXTURE.parent / "euro-history.txt").read_text()
        text = raw.split(f"= {year}\n")[1].split("\n= ")[0]
        with serve_editions(self.tmp, {f"euro:{year}": text}):
            body = cups.bridge("projection", "open-cups", f"competition=euro&season={year}")["body"]
        return text, body

    def collect_edition(self, key, text, at):
        self.x("SET ROLE vega_collect")
        try:
            return self.read_cup(key, text, at)
        finally:
            self.x("RESET ROLE")

    def test_euro_regulation_new_installs_replay_existing_23_and_leave_the_other_117_alone(self):
        # The old digest already describes the entire official file. A digest hit must not skip the
        # first repair. A re-read must not write even one match twice, or rename a nation.
        total = changed = 0
        for year, regular in self.EURO_90.items():
            key = f"euro:{year}"
            text, body = self.euro(year)
            self.assertEqual(self.collect_edition(key, text, NOW), "ok")
            fresh = self.matches(key)
            native = cups.match_rows("open-cups", "euro", year, body)
            edition = self.edition(key)[0]
            self.x("UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL WHERE competition_season_id=%s AND home_score_et IS NOT NULL", (edition,))
            self.x("UPDATE core.competition_seasons SET cup_digest=%s WHERE id=%s", (cups.rows_digest(body["name"], native), edition))
            before = self.matches(key)
            # The modern display names differ in the stored editions. The historical team keys still agree.
            self.x("UPDATE core.teams SET name='Czechia' WHERE name='Czech Republic'")
            self.x("UPDATE core.teams SET name='Türkiye' WHERE name='Turkey'")
            teams = self.x("SELECT id,name,xmin::text FROM core.teams ORDER BY id").fetchall()
            self.assertEqual(self.collect_edition(key, text, NOW + timedelta(days=1)), "ok")
            after = self.matches(key)
            self.assertEqual(list(after), list(before))
            self.assertEqual(self.x("SELECT id,name,xmin::text FROM core.teams ORDER BY id").fetchall(), teams)
            reviewed = iter(regular)
            response = self.edition_response("euro", year)["matches"]
            self.assertEqual(len(response), len(native))
            for (provider_key, row), published in zip(native, response):
                total += 1
                source = body["matches"][row["position"]]
                self.assertEqual((published["team1"], published["team2"]), (source["team1"], source["team2"]))
                score = source["score"]
                old, new = before[provider_key], after[provider_key]
                if "et" not in score:
                    self.assertEqual(old, new)
                    self.assertEqual(published["score"], score)
                    continue
                self.assertNotIn("ft", score)
                ft = next(reviewed)
                self.assertEqual(new[5:7], ft, provider_key)
                self.assertEqual(fresh[provider_key][5:7], ft)
                self.assertEqual(new[:5] + new[7:13], old[:5] + old[7:13])
                self.assertEqual(new[13], old[13] + 1)
                self.assertEqual(published["score"], dict(score, ft=list(ft)))
                changed += 1
            self.assertIsNone(next(reviewed, None))
            self.assertEqual(self.run_record("openfootball", f"open-cups:{key}")[2], len(regular))
            version = self.x("SELECT version FROM ops.resource_versions WHERE resource_kind='competition_season' AND resource_id=%s", (edition,)).fetchone()
            self.assertIsNotNone(version)
            self.assertEqual(self.collect_edition(key, text, NOW + timedelta(days=2)), "ok")
            self.assertEqual(self.matches(key), after)
            self.assertEqual(self.run_record("openfootball", f"open-cups:{key}")[2], 0)
            self.assertEqual(self.x("SELECT version FROM ops.resource_versions WHERE resource_kind='competition_season' AND resource_id=%s",
                                    (edition,)).fetchone(), version)
        self.assertEqual((total, changed), (140, 23))

    def test_euro_regulation_stops_on_a_changed_source_or_stored_match(self):
        # Never absorb a new key, changed day, different sides, unknown FT, different ET, missing
        # shoot-out, duplicate or unreviewed edition alongside a correction. Refuse on the last row
        # after the first rows have passed, without a partial write on earlier matches.
        year = "1976"
        key = f"euro:{year}"
        text, body = self.euro(year)
        self.assertEqual(self.collect_edition(key, text, NOW), "ok")
        edition = self.edition(key)[0]
        self.x("UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL WHERE competition_season_id=%s", (edition,))
        self.x("UPDATE core.competition_seasons SET cup_digest=%s WHERE id=%s",
               (cups.rows_digest(body["name"], cups.match_rows("open-cups", "euro", year, body)), edition))
        for i, (old, new) in enumerate((("June 20", "June 21"), ("Czechoslovakia", "Other"), ("5-3 pen.", "3-5 pen."),
                                        ("2-2 a.e.t.", "2-2 a.e.t. (1-1)"), ("4-2 a.e.t.", "3-2 a.e.t.")), 1):
            with self.subTest(changed=old):
                before = self.matches(key), self.edition(key)
                self.assertEqual(self.collect_edition(key, text.replace(old, new), NOW + timedelta(days=i)), "PERIODS_CONFLICT")
                self.assertEqual((self.matches(key), self.edition(key)), before)
        last = self.x("SELECT id FROM core.matches WHERE competition_season_id=%s ORDER BY archive_position DESC LIMIT 1", (edition,)).fetchone()[0]
        for field in ("home_team_name='Other'", "match_date=match_date+1", "home_team_id=away_team_id",
                      "home_score_90=1,away_score_90=1", "home_penalty_score=3,away_penalty_score=5",
                      "home_score_et=1,away_score_et=1", "status='not_started'", "match_number=10"):
            with self.subTest(stored=field), self.db.transaction(force_rollback=True):
                self.x(f"UPDATE core.matches SET {field} WHERE id=%s", (last,))
                before = self.matches(key), self.edition(key)
                with self.assertRaises(SourceError):
                    cups.save(self.db, "open-cups", "euro", year, body, NOW + timedelta(days=9))
                self.assertEqual((self.matches(key), self.edition(key)), before)
        for sql in ("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=%s",
                    "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES ('match','opta','fixture',%s)",
                    "UPDATE core.matches SET date_unverified=true WHERE id=%s",
                    "UPDATE core.competition_seasons SET cup_digest='unreviewed' WHERE id=(SELECT competition_season_id FROM core.matches WHERE id=%s)"):
            with self.subTest(sql=sql), self.db.transaction(force_rollback=True):
                self.x(sql, (last,))
                before = self.matches(key), self.edition(key)
                with self.assertRaises(SourceError):
                    cups.save(self.db, "open-cups", "euro", year, body, NOW + timedelta(days=9))
                self.assertEqual((self.matches(key), self.edition(key)), before)
        for change in ({"source": {}}, {"source": {"url": "https://example.invalid/euro"}}, {"season": "1972"}, {"matches": body["matches"] + body["matches"][-1:]}):
            with self.db.transaction(force_rollback=True), self.assertRaises(SourceError):
                cups.save(self.db, "open-cups", "euro", year, dict(body, **change), NOW + timedelta(days=10))

    def test_euro_regulation_does_not_change_another_competition_or_unreviewed_year(self):
        text, body = self.euro("1976")
        with self.db.transaction():
            cups.save(self.db, "open-cups", "world-cup-history", "1976", body, NOW)
            cups.save(self.db, "open-cups", "euro", "1980", body, NOW)
        other = ("world-cup-history:1976", "euro:1980")
        controls = [self.matches(k) for k in other]
        self.assertTrue(all(row[5:7] == (None, None) for rows in controls for row in rows.values()))
        self.assertEqual(self.collect_edition("euro:1976", text, NOW), "ok")
        self.assertEqual([self.matches(k) for k in other], controls)
        self.assertEqual([m[5:7] for m in self.matches("euro:1976").values()], self.EURO_90["1976"])


if __name__ == "__main__":
    unittest.main()
