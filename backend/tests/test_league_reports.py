"""Missing first rounds, exercised through the collector command on PostgreSQL 18."""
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
class MissingRounds(unittest.TestCase):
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
        y = self.year = date.today().year - 2
        Store(self.db).season(f"{y}/{y+1}")
        cid = self.x("INSERT INTO core.competitions(name,kind) VALUES ('PrvaLiga','league') RETURNING id").fetchone()[0]
        self.link("competition", "Slovenian_Liga", cid)
        self.ed = self.x("""INSERT INTO core.competition_seasons(competition_id,season_id,is_current)
                          VALUES(%s,%s,NULL) RETURNING id""", (cid, y)).fetchone()[0]
        self.ids = {}
        for club in "ABCD":
            uid = self.x("INSERT INTO core.teams(name) VALUES(%s) RETURNING id", (club,)).fetchone()[0]
            self.ids[club] = uid
            self.link("team", club, uid)
            self.x("INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)", (uid, self.ed))
        # Two rounds absent, six later fixtures identifying the clubs, and one future game.
        rows = []
        for n, (h, a) in enumerate(("AB", "CD", "AC", "BD", "AD", "BC", "CA", "DB", "BA"), 1):
            day = date(y, 7, n)
            status = "not_started" if n == 9 else "finished"
            hs, gs = (None, None) if n == 9 else (n % 3, 0)
            rows.append(f"{day} {h} {a} {status} " + ("- -" if n == 9 else f"{hs} {gs}"))
            mid = None
            if n > 2:
                mid = self.x("""INSERT INTO core.matches(competition_season_id,season_id,source,status,match_date,
                    home_team_id,away_team_id,home_score,away_score)
                    VALUES(%s,%s,'opta',%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (self.ed, y, status, day, self.ids[h], self.ids[a], hs, gs)).fetchone()[0]
                self.link("match", "m" + str(n), mid)
            if n != 9:
                self.x("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,away_club,
                          home_score,away_score,minutes,shoot_out,match_id)
                          VALUES(%s,'SL1',%s,%s,%s,%s,%s,%s,90,false,%s)""",
                       (str(n), y, day, str(ord(h)), str(ord(a)), hs, gs, mid))
        self.review = dict(competition="Slovenian_Liga", code="SL1", year=y, league=f"l_v{cid:07d}",
                           reports=["1", "2"], calendar=sha256("\n".join(sorted(rows)).encode()).hexdigest())

    def link(self, kind, key, uid):
        self.x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES (%s,'opta',%s,%s)",
               (kind, key, uid))

    def state(self):
        return [self.x(f"SELECT xmin::text,* FROM {t} ORDER BY 1,2").fetchall() for t in
                ("core.matches", "core.provider_ids", "core.match_coverage", "ops.provider_games",
                 "ops.resource_versions", "ops.dirty_scopes")]

    def command(self, *args, status="ok"):
        (self.base / "vega/sources/data/league_reports.json").write_text(json.dumps([self.review]))
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   PYTHONPATH=os.pathsep.join((str(self.base), str(ROOT))))
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        res = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "recover-league-reports",
                              "--provider-key", self.review["league"], "--season", str(self.year), *args],
                             env=env, cwd=self.base, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, res.stdout + res.stderr)
        self.assertEqual(res.returncode, 0 if status == "ok" else 1, res.stderr[-510:] or res.stdout[-240:])
        summary = json.loads(res.stdout)
        self.assertEqual(summary["status"], status, summary)
        return summary

    def test_apply_and_replay_preserve_the_old_calendar_and_future_games(self):
        before = self.state()
        self.assertEqual(self.command("--dry-run")["matches"], 2)
        self.command("--at-most", "1", status="over_limit")
        self.assertEqual(before, self.state())
        self.assertEqual(self.command("--at-most", "2")["updated"], 2)
        after = self.state()
        self.assertEqual(len(after[0]), 9)
        self.assertEqual(after[3], before[3])
        self.assertTrue(all(g in after[0] for g in before[0]))
        self.assertEqual(self.x("""SELECT home_score,away_score,kickoff_at,home_score_ht,away_score_ht FROM core.matches
                     WHERE source='vega' ORDER BY match_date""").fetchall(), [(1, 0, None, None, None), (2, 0, None, None, None)])
        self.assertEqual(self.command("--at-most", "2")["updated"], 0)
        self.assertEqual(self.state(), after)

    def rejected(self):
        before = self.state()
        self.command("--at-most", "2", status="conflict")
        self.assertEqual(self.state(), before)

    def test_a_claimed_game_or_a_different_score_holds_both_results(self):
        self.x("UPDATE ops.provider_games SET match_id=(SELECT max(id) FROM core.matches) WHERE game_key='2'")
        self.rejected()
        self.x("UPDATE ops.provider_games SET match_id=NULL,away_score=1 WHERE game_key='2'")
        self.rejected()

    def test_domestic_league_without_a_kind_still_excludes_cups_and_unknown_countries(self):
        self.x("INSERT INTO core.countries(code) VALUES ('SRB') ON CONFLICT DO NOTHING")
        cid = self.x("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (self.ed,)).fetchone()[0]
        self.x("UPDATE core.competitions SET name='Super Liga',kind=NULL,country_code='SRB' WHERE id=%s", (cid,))
        self.assertEqual(self.command("--dry-run")["matches"], 2)
        self.x("UPDATE core.competitions SET name='National Cup' WHERE id=%s", (cid,))
        self.rejected()
        self.x("UPDATE core.competitions SET name='Super Liga',country_code=NULL WHERE id=%s", (cid,))
        self.rejected()

    def test_names_and_a_single_anchor_cannot_decide_the_club(self):
        self.x("DELETE FROM ops.provider_games WHERE game_key IN ('5','7')")
        self.rejected()

    def test_a_disputed_identity_holds_the_whole_edition(self):
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason,status)
                VALUES ('team','opta','C','same',%s,'duplicate','pending')""", ([self.ids["C"]],))
        self.rejected()

    def test_a_change_elsewhere_or_a_displaced_fixture_stops_the_write(self):
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE status='not_started'")
        self.rejected()
        self.x("UPDATE core.matches SET match_date=match_date-1 WHERE status='not_started'")
        self.x("UPDATE ops.provider_games SET played_on=played_on+2 WHERE game_key='1'")
        self.rejected()

    def test_an_existing_report_is_not_moved_or_reused(self):
        self.command("--at-most", "2")
        self.x("UPDATE core.matches SET home_score=9 WHERE source='vega'")
        self.rejected()


    def closing(self, *, booked=False):
        y = self.year
        self.x("UPDATE core.competition_seasons SET is_current=false WHERE id=%s", (self.ed,))
        self.x("UPDATE core.matches SET status='finished',home_score=0,away_score=0 WHERE status='not_started'")
        self.x("UPDATE ops.provider_games SET played_on=played_on+10 WHERE game_key IN ('1','2')")
        self.review["closing"] = True
        games = [(11,"AB"), (12,"CD"), *enumerate(("AC","BD","AD","BC","CA","DB","BA"), 3)]
        rows = [f"{date(y,7,n)} {h} {a} finished {(n-10 if n>10 else n)%3} 0" for n,(h,a) in games]
        self.review["calendar"] = sha256("\n".join(sorted(rows)).encode()).hexdigest()
        if booked:
            self.review["fixtures"] = {}
            for n,(h,a) in enumerate(("AB","CD"),1):
                day = date(y,7,10 if n==1 else 14)
                mid = self.x("""INSERT INTO core.matches(competition_season_id,season_id,source,status,
                    match_date,home_team_id,away_team_id) VALUES (%s,%s,'opta','not_started',%s,%s,%s)
                    RETURNING id""",(self.ed,y,day,self.ids[h],self.ids[a])).fetchone()[0]
                self.link("match","m"+str(n),mid)
                self.review["fixtures"][str(n)] = ["m"+str(n),day.isoformat()]

    def test_calendar_year_league_with_reports_labelled_a_year_earlier(self):
        self.closing()
        self.x("UPDATE ops.provider_games SET season_year=season_year-1,competition_code='KAS1'")
        self.x("UPDATE core.provider_ids SET provider_key='Kazakhstan_Premier' WHERE entity_type='competition'")
        self.review.update(competition="Kazakhstan_Premier", code="KAS1")
        self.rejected()
        self.review["source_year"] = self.year-1
        self.assertEqual(self.command("--dry-run")["matches"],2)
        self.assertEqual(self.command("--at-most","2")["updated"],2)
        before = self.state()
        self.assertEqual(self.command("--at-most","2")["updated"],0)
        self.assertEqual(before,self.state())

    def test_rescheduled_closing_games_keep_both_original_ids_and_no_invented_kickoff(self):
        self.closing(booked=True)
        before = self.state()
        self.assertEqual(self.command("--dry-run")["matches"],2)
        self.command("--at-most","1",status="over_limit")
        self.assertEqual(before,self.state())
        self.assertEqual(self.command("--at-most","2")["updated"],2)
        after = self.state()
        self.assertEqual(len(after[0]),len(before[0]))
        self.assertTrue(all(g in after[1] for g in before[1]))
        self.assertEqual(self.x("""SELECT match_date,home_score,away_score,kickoff_at,home_score_ht
                   FROM core.matches WHERE source='vega' ORDER BY match_date""").fetchall(),
                   [(date(self.year,7,11),1,0,None,None), (date(self.year,7,12),2,0,None,None)])
        self.assertEqual(self.command("--at-most","2")["updated"],0)
        self.assertEqual(self.state(),after)

    def test_closing_never_overwrites_a_known_time_foreign_key_or_live_season(self):
        self.closing(booked=True)
        self.x("UPDATE core.competition_seasons SET is_current=true WHERE id=%s", (self.ed,))
        self.rejected()
        self.x("UPDATE core.competition_seasons SET is_current=NULL WHERE id=%s", (self.ed,))
        self.rejected()
        self.x("UPDATE core.competition_seasons SET is_current=false WHERE id=%s", (self.ed,))
        self.review["fixtures"]["1"][0] = "m2"
        self.rejected()
        self.review["fixtures"]["1"][0] = "m1"
        self.x("UPDATE core.matches SET kickoff_at=match_date+interval '2 hours' WHERE status='not_started'")
        self.rejected()
        self.x("UPDATE core.matches SET kickoff_at=NULL WHERE status='not_started'")
        self.assertEqual(self.command("--dry-run")["matches"],2)
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE status='not_started'")
        self.rejected()

    def test_closing_requires_every_outstanding_game_and_no_repurposed_report(self):
        self.closing(booked=True)
        self.review["reports"].pop()
        self.rejected()
        self.review["reports"].append("2")
        self.assertEqual(self.command("--dry-run")["matches"],2)
        self.x("UPDATE ops.provider_games SET match_id=(SELECT min(id) FROM core.matches WHERE status='not_started') WHERE game_key='2'")
        self.rejected()
