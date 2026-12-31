"""Exercise the reviewed side correction through the public collector command."""
from datetime import date, timedelta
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
class FixtureOrder(unittest.TestCase):
    def setUp(self):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_sources_test":
            raise RuntimeError("only a disposable local sources database")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        shutil.copytree(ROOT / "vega", self.root / "vega", ignore=shutil.ignore_patterns("__pycache__"))
        today = date.today()
        self.year = y = today.year
        Store(self.db).season(f"{y}/{y+1}")
        cid = self.x("INSERT INTO core.competitions(name,kind) VALUES ('League','league') RETURNING id").fetchone()[0]
        self.link("competition", "calendar", cid)
        self.ed = self.x("""INSERT INTO core.competition_seasons(competition_id,season_id,is_current)
                          VALUES(%s,%s,NULL) RETURNING id""", (cid, y)).fetchone()[0]
        self.clubs = {}
        for club in "AB":
            uid = self.x("INSERT INTO core.teams(name) VALUES(%s) RETURNING id", (club,)).fetchone()[0]
            self.clubs[club] = uid
            self.link("team", club, uid)
            self.x("INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)", (uid, self.ed))
        self.league = f"l_v{cid:07d}"
        self.digest = "a"*64
        self.x("""INSERT INTO ops.panna_sync_state(release_tag,asset_name,status,completed_at,asset_sha256)
                  VALUES('opta-latest','opta_fixtures.parquet','ok',now(),%s)""", (self.digest,))
        self.review = dict(league=self.league, opta="calendar", season=y, calendar="https://league.example/fixtures",
                           results="https://league.example/results", source="sha256:"+self.digest, fixtures=[])
        self.previous = self.fixture("played", today-timedelta(days=20), "AB", (4,1), (2,1))
        self.upcoming = self.fixture("upcoming", today+timedelta(days=20), "BA")
        for club, side in (("A","away"),("B","home")):
            self.x("""INSERT INTO core.lineups(season_id, match_id, team_id, side) VALUES(%s,%s,%s,%s)""",
                   (y, self.previous, self.clubs[club], side))
        self.x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,score_home,score_away)
                  VALUES(%s,%s,%s,1,NULL,NULL)""", (y, self.previous, self.clubs["A"]))
        self.scope = ("--provider-key", self.league, "--season", str(y))

    def link(self, kind, key, uid, provider="opta"):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES (%s,%s,%s,%s)""",
               (kind, provider, key, uid))

    def fixture(self, key, day, sides, score=None, half=None):
        h,a = sides
        self.review["fixtures"].append(dict(key=key,day=str(day),home=h,away=a,score=score,half=half))
        mid = self.x("""INSERT INTO core.matches(competition_season_id,season_id,source,status,match_date,
                        home_team_id,away_team_id,home_score,away_score,home_score_ht,away_score_ht,first_finished_at)
                        VALUES (%s,%s,'opta',%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN now() END) RETURNING id""",
                     (self.ed,self.year,"finished" if score else "not_started",day,self.clubs[a],self.clubs[h],
                      *(score or (None,None))[::-1],*(half or (None,None))[::-1],bool(score))).fetchone()[0]
        self.link("match", key, mid)
        return mid

    def command(self, *args, status="ok"):
        path = self.root / "vega/sources/data/league_fixture_order.json"
        path.write_text(json.dumps([self.review]))
        env = dict(os.environ, V2_DATABASE_URL=DSN+"?options=-c%20role%3Dvega_collect",
                   PYTHONPATH=os.pathsep.join((str(self.root),str(ROOT))))
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        r = subprocess.run([sys.executable,"-m","vega.panna","--mode","align-league-fixtures",*args],
                           cwd=self.root, env=env, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, r.stdout+r.stderr)
        self.assertEqual(r.returncode, 0 if status=="ok" else 1, r.stderr[-480:] or r.stdout[-256:])
        self.assertEqual(json.loads(r.stdout)["status"], status, r.stdout)
        return json.loads(r.stdout)

    def state(self):
        return [self.x(f"SELECT xmin::text,* FROM {t} ORDER BY 1,2").fetchall() for t in
                ("core.matches","core.provider_ids","core.lineups","core.match_events","ops.dirty_scopes","ops.resource_versions")]

    def test_preview_commit_replay_keeps_goals_lineups_and_keys_on_the_original_clubs(self):
        before = self.state()
        self.assertEqual(self.command(*self.scope, "--dry-run")["matches"],2)
        self.command(*self.scope,status="invalid_scope")
        self.command(*self.scope,"--at-most","1",status="over_limit")
        self.command(*self.scope,"--at-most","2","--force",status="invalid_scope")
        self.assertEqual(before,self.state())
        self.assertEqual(self.command(*self.scope,"--at-most","2")["updated"],2)
        a,b = self.clubs["A"],self.clubs["B"]
        self.assertEqual(self.x("""SELECT id,home_team_id,away_team_id,home_score,away_score,home_score_ht,away_score_ht
                                  FROM core.matches WHERE competition_season_id=%s ORDER BY id""",(self.ed,)).fetchall(),
                         [(self.previous,a,b,4,1,2,1),(self.upcoming,b,a,None,None,None,None)])
        self.assertEqual(self.x("SELECT team_id,side FROM core.lineups WHERE match_id=%s ORDER BY team_id",
                                (self.previous,)).fetchall(),[(a,"home"),(b,"away")])
        after=self.state()
        self.assertEqual((before[1],before[3]),(after[1],after[3]))
        self.assertNotEqual(before[-2:],after[-2:])
        self.assertEqual(self.command(*self.scope,"--at-most","2")["matches"],0)
        self.assertEqual(after,self.state())

    def conflict(self):
        before=self.state()
        self.command(*self.scope,"--dry-run",status="conflict")
        self.command(*self.scope,"--at-most","2",status="conflict")
        self.assertEqual(self.state(),before)

    def test_a_future_only_change_refreshes_public_pages_without_rebuilding_a_played_table(self):
        self.x("""UPDATE core.matches SET home_team_id=away_team_id,away_team_id=home_team_id,
                  home_score=away_score,away_score=home_score,home_score_ht=away_score_ht,away_score_ht=home_score_ht
                  WHERE id=%s""", (self.previous,))
        before = self.state()
        self.assertEqual(self.command(*self.scope,"--at-most","1")["updated"],1)
        after = self.state()
        self.assertEqual(before[-2],after[-2])
        self.assertNotEqual(before[-1],after[-1])

    def test_second_provider_or_started_game_stops_the_whole_edition(self):
        self.link("match","elsewhere",self.upcoming,"pitchapi")
        self.conflict()

    def test_changed_release_requires_a_new_comparison(self):
        self.x("UPDATE ops.panna_sync_state SET asset_sha256=repeat('b',64)")
        self.conflict()

    def test_changed_time_score_or_competition_is_not_a_reversal(self):
        self.x("UPDATE core.matches SET away_score=3 WHERE id=%s",(self.previous,))
        self.conflict()

    def test_unreviewed_side_detail_prevents_a_partial_correction(self):
        self.x("UPDATE core.match_events SET score_home=1,score_away=0 WHERE match_id=%s",(self.previous,))
        self.conflict()

    def test_teams_are_not_swapped_if_the_fixture_is_now_played(self):
        self.x("UPDATE core.matches SET status='finished',home_score=1,away_score=0 WHERE id=%s",(self.upcoming,))
        self.conflict()

    def test_another_meeting_cannot_replace_the_original_key(self):
        self.review["fixtures"][-1]["key"]="other"
        self.conflict()

    def test_correct_lineups_are_kept_and_an_opposite_report_is_not_rewritten(self):
        a,b = self.clubs["A"],self.clubs["B"]
        self.link("team","11",a,"transfermarkt")
        self.link("team","22",b,"transfermarkt")
        self.x("""UPDATE core.lineups SET side=CASE WHEN team_id=%s THEN 'home'::core.side ELSE 'away'::core.side END
                  WHERE season_id=%s AND match_id=%s""", (a,self.year,self.previous))
        self.x("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,away_club,
                  home_score,away_score,minutes,shoot_out,match_id) VALUES('889','TEST',%s,%s,'22','11',1,4,90,false,%s)""",
               (self.year,self.review["fixtures"][0]["day"],self.previous))
        before=self.state()
        self.assertEqual(self.command(*self.scope,"--at-most","2")["updated"],2)
        self.assertEqual(before[2],self.state()[2])
        self.assertEqual(self.x("SELECT home_club,away_club,home_score,away_score FROM ops.provider_games WHERE match_id=%s",
                                (self.previous,)).fetchone(),("22","11",1,4))
        self.assertEqual(self.command(*self.scope,"--dry-run")["matches"],0)

    def test_obsolete_team_key_and_ambiguous_lineup_are_not_repaired(self):
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND provider_key='A'")
        self.conflict()

    def test_a_market_price_is_tied_to_its_original_side(self):
        self.x("""INSERT INTO core.match_odds(season_id,match_id,bookmaker,title,home,draw,away,first_home,
                  first_draw,first_away,updated_at,fetched_at) VALUES(%s,%s,'a','a',2,3,4,2,3,4,now(),now())""",
               (self.year,self.upcoming))
        self.conflict()

    def test_another_owner_of_the_same_day_prevents_a_change(self):
        self.fixture("collision",date.today()+timedelta(days=20),"AB")
        self.conflict()
