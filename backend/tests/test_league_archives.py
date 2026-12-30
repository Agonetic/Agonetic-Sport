"""Two histories of one season, exercised through the deployed command on PG18."""
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlparse

from template_base import fresh
from vega.store import Store

DSN = os.getenv("VEGA_V2_SOURCES_TEST_DSN")
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(DSN, "local sources database required")
class ArchiveLeague(unittest.TestCase):
    def setUp(self):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_sources_test":
            raise RuntimeError("only a disposable local sources database")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        shutil.copytree(ROOT / "vega", self.base / "vega", ignore=shutil.ignore_patterns("__pycache__"))
        y = self.year = date.today().year - 3
        season = f"{y}/{y+1}"
        Store(self.db).season(season)
        self.ed, self.history = [self.edition(name, key) for name, key in
                                 (("Ekstraklasa", None), ("Archived", "g:pol-ekstraklasa"))]
        self.ids = {}
        for key in ("A", "B", "C", "Old C"):
            tid = self.x("INSERT INTO core.teams(name) VALUES(%s) RETURNING id", (key,)).fetchone()[0]
            self.ids[key] = tid
            if key != "Old C":
                self.link("team", key, tid)
        self.primary = self.game(self.ed, 1, "A", "B", 2, 0)
        self.game(self.history, 1, "B", "A", 0, 2)  # reversed duplicate
        self.shared = self.game(self.history, 2, "B", "A", 2, 1)
        self.link("match", "existing", self.shared)
        self.game(self.history, 3, "C", "A", 2, 3)
        self.game(self.history, 4, "A", "Old C", 1, 0)
        self.game(self.ed, 5, "B", "C", 4, 2)
        lines = ["01 A B finished 2 0", "02 B A finished 2 1", "03 C A finished 2 3",
                 "04 A C finished 1 0", "05 B C finished 4 2", "06 C B finished 0 0"]
        self.review = dict(league="l_214sqK", season=season, reference="https://example.test/league",
                           calendar=sha256("\n".join(f"{y}-08-{row}" for row in lines).encode()).hexdigest(),
                           aliases={"Old C": "C"}, missing=[[f"{y}-08-06", "C", "B", 0, 0]])

    def edition(self, name, key):
        cid = self.x("INSERT INTO core.competitions(name,kind) VALUES(%s,'league') RETURNING id", (name,)).fetchone()[0]
        if not key:
            self.link("competition", "l_214sqK", cid, "pitchapi")
        return self.x("""INSERT INTO core.competition_seasons(competition_id,season_id,is_current,archive_key)
                      VALUES(%s,%s,false,%s) RETURNING id""", (cid, self.year, key)).fetchone()[0]

    def link(self, kind, key, uid, provider="opta"):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES (%s,%s,%s,%s)""", (kind, provider, key, uid))

    def game(self, edition, day, home, away, hs, gs):
        return self.x("""INSERT INTO core.matches(competition_season_id,season_id,source,status,match_date,
                    home_team_id,away_team_id,home_score,away_score,archive_key)
                    VALUES(%s,%s,'vega','finished',%s,%s,%s,%s,%s,%s) RETURNING id""",
                      (edition, self.year, date(self.year, 8, day), self.ids[home], self.ids[away],
                       hs, gs, f"game-{day}-{home}" if edition == self.history else None)).fetchone()[0]

    def state(self):
        return [self.x(f"SELECT xmin::text,* FROM {t} ORDER BY 1,2").fetchall() for t in
                ("core.matches", "core.provider_ids", "core.match_coverage", "ops.resource_versions", "ops.dirty_scopes")]

    def run_command(self, *args, status="ok"):
        (self.base / "vega/sources/data/league_archives.json").write_text(json.dumps([self.review]))
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   PYTHONPATH=os.pathsep.join((str(self.base), str(ROOT))))
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        res = subprocess.run([sys.executable, "-m", "vega.sources.league_archives", *args],
                             env=env, cwd=self.base, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, res.stdout + res.stderr)
        self.assertEqual(res.returncode, 0 if status == "ok" else 1, res.stderr[-650:] or res.stdout[-240:])
        result = json.loads(res.stdout)
        self.assertEqual(result["status"], status, result)
        return result

    def test_calendar_keeps_the_match_and_goal_history_and_can_be_replayed(self):
        before = self.state()
        report = self.run_command("--dry-run")
        self.assertEqual((report["links"], report["missing"], report["written"]), (3, 1, 0))
        self.run_command("--at-most", "3", status="over_limit")
        self.assertEqual(self.state(), before)
        self.assertEqual(self.run_command("--at-most", "4")["written"], 4)
        after = self.state()
        self.assertEqual(self.run_command("--at-most", "4")["written"], 0)
        self.assertEqual(after, self.state())
        self.assertTrue(all(g in after[0] for g in before[0]))
        self.assertEqual(self.x("SELECT count(*) FROM core.matches WHERE competition_season_id=%s", (self.history,)).fetchone(), (4,))
        self.assertEqual(self.x("SELECT count(*) FROM core.league_match_links").fetchone(), (3,))
        self.assertEqual(self.x("SELECT match_id FROM api.fixtures WHERE competition_season_id=%s ORDER BY day LIMIT 2", (self.ed,)).fetchall(),
                         [(self.primary,), (self.shared,)])
        self.assertEqual(self.x("SELECT count(*) FROM api.fixtures WHERE competition_season_id=%s", (self.ed,)).fetchone(), (6,))

    def test_drift_or_ambiguity_fails_closed(self):
        for field, value in (("calendar", "0"*64), ("aliases", {}), ("missing", [])):
            with self.subTest(field=field):
                old = self.review[field]
                self.review[field] = value
                before = self.state()
                self.run_command("--at-most", "4", status="conflict")
                self.assertEqual(self.state(), before)
                self.review[field] = old
        self.game(self.ed, 2, "B", "C", 2, 0)
        self.run_command("--at-most", "4", status="conflict")

    def test_current_edition_and_busy_sync(self):
        with self.db.transaction():
            self.x("SELECT pg_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))")
            self.run_command("--at-most", "4", status="busy")
        self.x("UPDATE core.competition_seasons SET is_current=true WHERE id=%s", (self.ed,))
        self.run_command("--at-most", "4", status="conflict")
