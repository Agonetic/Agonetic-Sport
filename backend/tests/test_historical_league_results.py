"""Replay the league-sheet command, including a rescheduled match and a second meeting, on PG18."""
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
class LeagueSheets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Substitute the evidence file in a private package copy. The deployed program
        # must never accept a sheet supplied by an operator on the command line.
        sandbox = tempfile.TemporaryDirectory()
        cls.addClassCleanup(sandbox.cleanup)
        cls.base = Path(sandbox.name)
        shutil.copytree(ROOT / "vega", cls.base / "vega", ignore=shutil.ignore_patterns("__pycache__"))

    def setUp(self):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_sources_test":
            raise RuntimeError("only a disposable local sources database")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.year = date.today().year - 3
        self.season = f"{self.year}/{self.year + 1}"
        Store(self.db).season(self.season)
        self.cid = self.x("INSERT INTO core.competitions(name,kind) VALUES ('Test league','league') RETURNING id").fetchone()[0]
        self.ed = self.x("""INSERT INTO core.competition_seasons(competition_id,season_id,is_current)
                           VALUES (%s,%s,false) RETURNING id""", (self.cid, self.year)).fetchone()[0]
        self.link("competition", "Armenian_Premier", self.cid)
        self.teams = {}
        for key in ("A", "B", "C", "D"):
            tid = self.x("INSERT INTO core.teams(name) VALUES (%s) RETURNING id", ("Club " + key,)).fetchone()[0]
            self.teams[key] = tid
            self.link("team", key, tid)
            self.x("INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)", (tid, self.ed))
        self.older = self.game("other", "08-01", "A", "B", (5, 1))
        self.moved = self.game("delayed", "08-04", "C", "D", (None, None), "postponed")
        self.regular = self.game("waiting", "09-01", "A", "C", (None, None), "not_started")
        self.decider = self.game("decider", "11-01", "B", "D", (1, 1))
        self.award = self.game("discipline", "08-13", "D", "A", (1, 0))
        y = self.year
        self.review = dict(league="l_v0000260", season=self.season, sheets=[
            dict(decision="add", kickoff=f"{y}-07-22T18:00:00Z", home="A", away="B", score=[2, 1], halftime=[1, 1]),
            dict(decision="finish", kickoff=f"{y}-10-14T11:00:00Z", home="C", away="D", score=[1, 2], halftime=[0, 0],
                 match="delayed", previous=[f"{y}-08-04", "postponed", None, None]),
            dict(decision="finish", kickoff=f"{y}-09-01T11:00:00Z", home="A", away="C", score=[0, 1], halftime=[0, 0],
                 match="waiting", previous=[f"{y}-09-01", "not_started", None, None]),
            dict(decision="shootout", date=f"{y}-11-01", home="B", away="D", score=[1, 1], penalties=[1, 3],
                 match="decider", previous=[f"{y}-11-01", "finished", 1, 1]),
            dict(decision="award", date=f"{y}-08-13", home="D", away="A", score=[0, 2],
                 match="discipline", previous=[f"{y}-08-13", "finished", 1, 0]),
        ])
        for n, s in enumerate(self.review["sheets"]):
            s["evidence"] = f"https://results.example.org/fixture/{n}"
        rows = [f"{y}-{r}" for r in (
            "07-22 A B finished 2 1 - -", "08-01 A B finished 5 1 - -", "08-13 D A awarded 0 2 - -",
            "09-01 A C finished 0 1 - -", "10-14 C D finished 1 2 - -", "11-01 B D finished 1 1 1 3")]
        self.review["calendar"] = sha256("\n".join(rows).encode()).hexdigest()

    def link(self, kind, key, uid):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES (%s,'opta',%s,%s)""", (kind, key, uid))

    def game(self, key, day, home, away, score, status="finished"):
        mid = self.x("""INSERT INTO core.matches(competition_season_id,season_id,match_date,home_team_id,away_team_id,
                        status,home_score,away_score,source) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'opta') RETURNING id""",
                     (self.ed, self.year, f"{self.year}-{day}", self.teams[home], self.teams[away], status, *score)).fetchone()[0]
        self.link("match", key, mid)
        return mid

    def state(self):
        return [self.x(f"SELECT xmin::text,* FROM {t} ORDER BY 1,2").fetchall() for t in
                ("core.matches", "core.provider_ids", "core.match_coverage", "ops.resource_versions", "ops.dirty_scopes")]

    def command(self, *args, status="ok", published=False, mode="repair-league-results"):
        path = "vega/sources/data/historical_league_results.json"
        (self.base / path).write_text((ROOT / path).read_text() if published else json.dumps([self.review]))
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   PYTHONPATH=os.pathsep.join((str(self.base), str(ROOT))))
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", mode, *args],
                                cwd=self.base, env=env, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0 if status == "ok" else 1,
                         result.stderr.partition("invalid choice:")[2][:90] or result.stderr[-520:] or result.stdout[-240:])
        summary = json.loads(result.stdout)
        self.assertEqual(summary["status"], status, summary)
        return summary

    def test_published_sheets_replay_the_last_rounds_without_replacing_existing_fixtures(self):
        samples = json.loads((ROOT / "api/test/fixtures/last-rounds.json").read_text())
        for s in samples:
            if "missing" not in s:
                continue
            with self.subTest(league=s["league"]):
                year = int(s["season"][:4])
                Store(self.db).season(s["season"])
                key = s.get("opta", s["league"])
                provider = "opta" if "opta" in s else "pitchapi"
                cid = int(s["league"][3:]) if provider == "opta" else 184
                self.x("INSERT INTO core.competitions(id,name,kind) VALUES (%s,%s,'league')", (cid, key))
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                          VALUES ('competition',%s,%s,%s)""", (provider, key, cid))
                ed = self.x("""INSERT INTO core.competition_seasons(competition_id,season_id,is_current)
                               VALUES (%s,%s,false) RETURNING id""", (cid, year)).fetchone()[0]
                ids = []
                for i, (public, name) in enumerate(s["clubs"]):
                    tid = self.x("INSERT INTO core.teams(name) VALUES (%s) RETURNING id", (name,)).fetchone()[0]
                    ids.append(tid)
                    self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                              VALUES ('team',%s,%s,%s)""", (provider, s["keys"][i] if "keys" in s else public, tid))
                    self.x("INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)", (tid, ed))
                expected = {}
                for i, (day, h, a, x, y, status) in enumerate(s["games"]):
                    link = s["missing"].get(str(i), "")
                    sides = (day, ids[h], ids[a])
                    expected[sides] = [None, status, x, y]
                    if link is None:
                        continue
                    if link:
                        x, y, status = None, None, "not_started"
                    mid = self.x("""INSERT INTO core.matches(competition_season_id,season_id,match_date,home_team_id,
                                    away_team_id,status,home_score,away_score,source)
                                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                                 (ed, year, *sides, status, x, y, provider)).fetchone()[0]
                    expected[sides][0] = mid
                    if link:
                        self.link("match", link, mid)
                scope = ("--provider-key", s["league"], "--season", str(year))
                n = len(s["missing"])
                self.assertEqual(self.command(*scope, "--dry-run", published=True)["matches"], n)
                self.assertEqual(self.command(*scope, "--at-most", str(n), published=True)["updated"], n)
                self.assertEqual(self.command(*scope, "--dry-run", published=True)["matches"], 0)
                rows = self.x("""SELECT match_date::text,home_team_id,away_team_id,id,status,home_score,away_score
                                 FROM core.matches WHERE competition_season_id=%s AND season_id=%s""", (ed, year)).fetchall()
                self.assertEqual(len(rows), len(s["games"]))
                for d, h, a, mid, status, x, y in rows:
                    old, *score = expected.pop((d, h, a))
                    self.assertEqual([status, x, y], score)
                    if old is not None:
                        self.assertEqual(mid, old)
                self.assertFalse(expected)
                if s["league"] == "l_1TTHxD":
                    self.check_historical_scorers(cid, ed, year)

    def check_historical_scorers(self, cid, ed, year):
        self.x("INSERT INTO core.countries(code) VALUES ('ISL') ON CONFLICT DO NOTHING")
        self.x("UPDATE core.competitions SET name='Besta deild',country_code='ISL' WHERE id=%s", (cid,))
        self.link("competition", "Icelandic_Premier", cid)

        def goals(*args, status="ok"):
            return self.command("--season", str(year), *args, status=status, published=True,
                                mode="restore-league-goals")

        m, = self.x("""SELECT id FROM core.matches WHERE season_id=%s AND competition_season_id=%s
                       AND source='vega' AND status='finished'""", (year, ed)).fetchone()
        before = self.state()
        plan = goals("--dry-run")
        self.assertEqual((plan["matches"], plan["goals"]), (1, 4))
        self.assertEqual(before, self.state())
        apply = ("--at-most", "1", "--plan-sha256", plan["plan_sha256"])
        # A change elsewhere in the sealed calendar blocks even a matching sheet.
        other, = self.x("""SELECT id FROM core.matches WHERE season_id=%s AND competition_season_id=%s
                           AND source='pitchapi' AND home_score IS NOT NULL ORDER BY id LIMIT 1""",
                        (year, ed)).fetchone()
        self.x("UPDATE core.matches SET home_score=home_score+1 WHERE id=%s", (other,))
        goals(*apply, status="conflict")
        self.x("UPDATE core.matches SET home_score=home_score-1 WHERE id=%s", (other,))
        self.x("UPDATE core.matches SET home_score_ht=0 WHERE id=%s", (m,))
        goals("--dry-run", status="conflict")
        self.x("UPDATE core.matches SET home_score_ht=1 WHERE id=%s", (m,))
        self.assertEqual(goals(*apply)["updated"], 1)
        events = self.x("""SELECT minute,player_name,is_own_goal,is_penalty,score_home,score_away
                           FROM core.match_events WHERE match_id=%s AND season_id=%s ORDER BY seq""",
                        (m, year)).fetchall()
        self.assertEqual(events, [
            (1, "Asgeir Sigurgeirsson", False, False, 0, 1),
            (44, "Kari Gautason", True, False, 1, 1),
            (67, "Hallgrimur Mar Steingrimsson", False, True, 1, 2),
            (78, "Vidar Orn Kjartansson", False, False, 1, 3),
        ])
        done = self.state()
        self.assertEqual(goals("--dry-run")["matches"], 0)
        self.assertEqual(goals(*apply)["updated"], 0)
        self.assertEqual(done, self.state())

    def test_complete_calendar_read_only_bound_apply_and_replay(self):
        before = self.state()
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["updated"]), (5, 0))
        self.command(status="invalid_scope")
        self.command("--at-most", "4", status="over_limit")
        self.command("--at-most", "5", "--scratch", "foo", status="invalid_scope")
        self.assertEqual(self.state(), before)
        self.assertEqual(self.command("--at-most", "5")["updated"], 5)
        rows = self.x("""SELECT match_id,day::text,status,score_home,score_away,score_penalty_home,score_penalty_away
                         FROM api.fixtures WHERE competition_season_id=%s ORDER BY day""", (self.ed,)).fetchall()
        y = self.year
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0][1:], (f"{y}-07-22", "finished", 2, 1, None, None))
        self.assertEqual(rows[1:], [
            (self.older, f"{y}-08-01", "finished", 5, 1, None, None),
            (self.award, f"{y}-08-13", "awarded", 0, 2, None, None),
            (self.regular, f"{y}-09-01", "finished", 0, 1, None, None),
            (self.moved, f"{y}-10-14", "finished", 1, 2, None, None),
            (self.decider, f"{y}-11-01", "finished", 1, 1, 1, 3)])
        self.assertEqual(self.x("SELECT count(*) FROM core.provider_ids WHERE provider='vega' AND entity_type='match'").fetchone()[0], 5)
        self.assertTrue(self.x("SELECT 1 FROM core.match_coverage WHERE match_id=%s AND season_id=%s", (rows[0][0], y)).fetchone())
        self.assertTrue(self.x("SELECT 1 FROM ops.dirty_scopes WHERE competition_season_id=%s AND scope_kind='competition_season'",
                               (self.ed,)).fetchone())
        after = self.state()
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.command("--at-most", "5")["updated"], 0)
        self.assertEqual(self.state(), after)

    def refused(self):
        before = self.state()
        self.command("--dry-run", status="conflict")
        self.command("--at-most", "5", status="conflict")
        self.assertEqual(self.state(), before)

    def test_calendar_only_league_requires_both_its_own_public_id_and_source(self):
        # A league without a standings subscription can have reviewed sheets.
        # The local public id must belong to this exact Opta competition.
        self.review.update(league=f"l_v{self.cid + 1:07d}", opta="Maltese_Premier")
        self.x("UPDATE core.provider_ids SET provider_key='Maltese_Premier' WHERE entity_type='competition' AND entity_id=%s", (self.cid,))
        self.refused()
        self.review["league"] = f"l_v{self.cid:07d}"
        self.assertEqual(self.command("--dry-run")["matches"], 5)
        self.review["opta"] = "Other"
        self.refused()

    def test_an_earlier_kickoff_needs_two_independent_records_and_an_empty_time(self):
        # The same scheduled game was brought forward. A single match sheet,
        # a copied link or an already recorded kickoff must still stop the batch.
        sheet = self.review["sheets"][2]
        self.x("UPDATE core.matches SET match_date=match_date+2 WHERE id=%s", (self.regular,))
        sheet["previous"][0] = f"{self.year}-09-03"
        self.refused()
        sheet["report"] = sheet["evidence"] + "#copy"
        self.refused()
        sheet["report"] = "https://other.example.net/results/round"
        self.x("UPDATE core.matches SET kickoff_at=match_date + interval '13 hours' WHERE id=%s", (self.regular,))
        self.refused()
        self.x("UPDATE core.matches SET kickoff_at=NULL WHERE id=%s", (self.regular,))
        self.assertEqual(self.command("--dry-run")["matches"], 5)
        self.assertEqual(self.command("--at-most", "5")["updated"], 5)
        self.assertEqual(self.x("SELECT match_date,home_score,away_score FROM core.matches WHERE id=%s",
                                (self.regular,)).fetchone(), (date(self.year, 9, 1), 0, 1))
        before = self.state()
        self.assertEqual(self.command("--at-most", "5")["updated"], 0)
        self.assertEqual(self.state(), before)

    def test_another_key_repeating_the_former_day_does_not_create_a_second_match(self):
        self.x("UPDATE core.matches SET match_date=match_date+3 WHERE id=%s", (self.regular,))
        sheet = self.review["sheets"][2]
        sheet["previous"][0] = f"{self.year}-09-04"
        sheet["report"] = "https://other.example.net/results/round"
        self.command("--at-most", "5")
        # Run the importer next to the exact same sheets used by the repair.
        replay = """
import os, json, psycopg
from datetime import date
from vega.panna.reconcile import reconcile_matches
y,cid,teams = json.loads(os.environ["SAMPLE"])
def fixture(key, day, home, away):
    return dict(match_id=key, competition="Armenian_Premier", season_id=y, season_raw=f"{y}/{y+1}",
                match_date=date(y,9,day), match_status="Fixture", home_team_id=home, away_team_id=away,
                home_team=home, away_team=away, home_score=None, away_score=None,
                home_score_ht=None, away_score_ht=None, attendance=None)
with psycopg.connect(os.environ["VEGA_V2_SOURCES_TEST_DSN"]) as db:
    db.execute("SET LOCAL ROLE vega_collect")
    reconcile_matches(db, [fixture("replacement",4,"A","C"),fixture("return",8,"C","A")],
                      {"Armenian_Premier":cid},teams,{y})
"""
        env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(self.base), str(ROOT))),
                   SAMPLE=json.dumps([self.year, self.cid, self.teams]))
        subprocess.run([sys.executable, "-c", replay], cwd=self.base, env=env, check=True, timeout=30)
        self.assertEqual(self.x("""SELECT provider_key FROM core.provider_ids
                       WHERE entity_type='match' AND provider_key IN ('return','replacement')""").fetchall(), [("return",)])
        self.assertEqual(self.x("""SELECT candidate_entity_ids FROM ops.identity_review
                       WHERE provider_key='replacement' AND status='pending'""").fetchall(), [([self.regular],)])

    def test_unrelated_result_drift(self):
        self.x("UPDATE core.matches SET away_score=2 WHERE id=%s", (self.older,))
        self.refused()

    def test_preserve_existing_shootout(self):
        self.x("UPDATE core.matches SET home_penalty_score=2, away_penalty_score=4 WHERE id=%s", (self.decider,))
        self.refused()

    def test_moved_again(self):
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (self.moved,))
        self.refused()

    def test_different_kickoff(self):
        self.x("UPDATE core.matches SET kickoff_at='2024-01-03T15:00Z' WHERE id=%s", (self.regular,))
        self.refused()

    def test_half_already_disagrees(self):
        self.x("UPDATE core.matches SET home_score_ht=1,away_score_ht=0 WHERE id=%s", (self.regular,))
        self.refused()

    def test_current_edition(self):
        self.x("UPDATE core.competition_seasons SET is_current=true WHERE id=%s", (self.ed,))
        self.refused()

    def test_missing_current_flags_require_a_completed_game_in_a_later_regular_edition(self):
        self.x("UPDATE core.competition_seasons SET is_current=NULL WHERE id=%s", (self.ed,))
        self.refused()
        following = Store(self.db).season(f"{self.year+1}/{self.year+2}")
        later = self.x("""INSERT INTO core.competition_seasons(competition_id,season_id)
                          VALUES (%s,%s) RETURNING id""", (self.cid, following)).fetchone()[0]
        self.refused()
        self.x("""INSERT INTO core.matches(competition_season_id,season_id,match_date,home_team_id,away_team_id,status,source)
                  VALUES (%s,%s,%s,%s,%s,'not_started','opta')""",
               (later, following, date(following, 8, 1), self.teams["B"], self.teams["C"]))
        self.refused()
        self.x("UPDATE core.matches SET status='finished' WHERE competition_season_id=%s", (later,))
        self.refused()
        self.x("""UPDATE core.matches SET home_score=1,away_score=1,match_date=CURRENT_DATE+1
                  WHERE competition_season_id=%s""", (later,))
        self.refused()
        self.x("UPDATE core.matches SET match_date=%s WHERE competition_season_id=%s", (date(following, 8, 1), later))
        self.x("UPDATE core.competition_seasons SET cup_key=%s WHERE id=%s", (f"open-cups:test:{following}", later))
        self.refused()
        self.x("UPDATE core.competition_seasons SET cup_key=NULL,archive_key='archive' WHERE id=%s", (later,))
        self.refused()
        self.x("UPDATE core.competition_seasons SET archive_key=NULL WHERE id=%s", (later,))
        self.x("UPDATE core.competition_seasons SET is_current=true WHERE id=%s", (self.ed,))
        self.refused()
        self.x("UPDATE core.competition_seasons SET is_current=NULL WHERE id=%s", (self.ed,))
        before = self.state()
        self.assertEqual(self.command("--dry-run")["matches"], 5)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.command("--at-most", "5")["updated"], 5)
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertIsNone(self.x("SELECT is_current FROM core.competition_seasons WHERE id=%s", (self.ed,)).fetchone()[0])

    def test_redirected_team_with_old_registration_is_not_a_second_club(self):
        self.x("UPDATE core.teams SET merged_into=%s WHERE id=%s", (self.teams["D"], self.teams["C"]))
        self.refused()

    def test_second_run_detects_lost_ownership_and_both_playoff_flags(self):
        self.review["sheets"][0].update(playoff="Final", leg=2)
        self.command("--at-most", "5")
        for change, undo in (
            ("UPDATE core.matches SET source='opta' WHERE round_id IS NOT NULL",
             "UPDATE core.matches SET source='vega' WHERE round_id IS NOT NULL"),
            ("UPDATE core.matches SET has_playoff=false WHERE round_id IS NOT NULL",
             "UPDATE core.matches SET has_playoff=true WHERE round_id IS NOT NULL"),
            ("UPDATE core.rounds SET is_two_legged=false", "UPDATE core.rounds SET is_two_legged=true"),
        ):
            with self.subTest(change=change):
                self.x(change)
                self.refused()
            self.x(undo)
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_retired_match_key(self):
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=%s", (self.moved,))
        self.refused()

    def test_identity_pending_on_different_provider(self):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES ('team','pitchapi','t_hold',%s,false)""", (self.teams["C"],))
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                  VALUES ('team','pitchapi','t_hold','unconfirmed','{}','duplicate')""")
        self.refused()

    def test_another_claim_does_not_reassign_the_clubs_own_confirmed_key(self):
        club = self.teams["C"]
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason,status)
                  VALUES ('team','pitchapi','other','unconfirmed',%s,'duplicate','pending')""", ([club],))
        self.refused()
        self.x("""INSERT INTO ops.identity_baseline_keys(entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                  VALUES ('team','opta','C',%s,true,true,false)""", (club,))
        self.assertEqual(self.command("--dry-run")["matches"], 5)
        # A proposed club for another key is not its owner. An actual disputed alias,
        # even a retired one on a different provider, still blocks this club.
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES ('team','pitchapi','t_other',%s,false)""", (club,))
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                  VALUES ('team','pitchapi','t_other','other','{}','duplicate')""")
        self.refused()
        self.x("DELETE FROM ops.identity_review WHERE provider_key='t_other'")
        self.x("UPDATE ops.identity_review SET provider='opta',provider_key='C' WHERE entity_type='team' AND provider_key='other'")
        self.refused()
        self.x("UPDATE ops.identity_review SET provider_key='other' WHERE entity_type='team' AND provider_key='C'")
        self.x("UPDATE ops.identity_baseline_keys SET entity_id=%s WHERE provider_key='C'", (self.teams["A"],))
        self.refused()
        self.x("UPDATE ops.identity_baseline_keys SET entity_id=%s WHERE provider_key='C'", (club,))
        old = self.x("SELECT xmin::text,* FROM ops.identity_review").fetchall()
        self.assertEqual(self.command("--at-most", "5")["updated"], 5)
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.x("SELECT xmin::text,* FROM ops.identity_review").fetchall(), old)

    def test_old_sheet_key_cannot_be_reused(self):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES ('match','vega','league-sheet:https://results.example.org/fixture/0',%s,false)""", (self.older,))
        self.refused()

    def test_another_meeting_occupies_the_slot(self):
        self.game("other-fixture", "07-22", "C", "A", (1, 0))
        self.refused()

    def test_an_inconsistent_sheet_is_not_a_calendar(self):
        self.review["sheets"][0]["score"] = [3, 0]
        self.refused()

    def test_promotion_final_is_not_a_league_round(self):
        self.review["sheets"][0].update(playoff="Final", leg=2)
        self.command("--at-most", "5")
        self.assertEqual(self.x("""SELECT r.name,r.stage::text,r.is_two_legged,m.leg,m.has_playoff
                                  FROM core.matches m JOIN core.rounds r ON m.round_id=r.id
                                  WHERE m.competition_season_id=%s""", (self.ed,)).fetchall(),
                         [("Final", "playoff", True, 2, True)])

    def test_conflicting_round_is_not_rewritten(self):
        self.review["sheets"][0].update(playoff="Final", leg=1)
        self.x("INSERT INTO core.rounds(competition_season_id,name,stage) VALUES (%s,'Final','regular')", (self.ed,))
        self.refused()

    def test_league_scope_must_be_explicit_and_known(self):
        self.command("--season", str(self.year), "--dry-run", status="invalid_scope")
        self.command("--provider-key", "l_v0000260", "--dry-run", status="invalid_scope")
        self.command("--season", str(self.year + 1), "--provider-key", "l_v0000260", "--dry-run", status="not_found")
        plan = self.command("--season", str(self.year), "--provider-key", "l_v0000260", "--dry-run")
        self.assertEqual(plan["matches"], 5)

    def test_confirmed_extra_time_and_direct_penalties_are_distinct(self):
        sheet = self.review["sheets"][3]
        sheet.update(after_extra_time=True, regular=[1, 1])
        self.command("--at-most", "5")
        self.assertEqual(self.x("""SELECT home_score_90,away_score_90,home_score_et,away_score_et,computed_shootout
                                  FROM core.matches WHERE id=%s""", (self.decider,)).fetchone(), (1, 1, 1, 1, None))
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_direct_kicks_do_not_create_extra_time(self):
        self.review["sheets"][3].update(after_extra_time=False, regular=[1, 1])
        self.command("--at-most", "5")
        self.assertEqual(self.x("""SELECT home_score_90,away_score_90,home_score_et,away_score_et
                                  FROM core.matches WHERE id=%s""", (self.decider,)).fetchone(), (1, 1, None, None))

    def test_existing_period_score_disagrees(self):
        self.review["sheets"][3].update(after_extra_time=False, regular=[1, 1])
        self.x("UPDATE core.matches SET home_score_et=1,away_score_et=1 WHERE id=%s", (self.decider,))
        self.refused()

    def test_primary_calendar_cannot_nullify_a_ruling_or_create_a_twin(self):
        from vega.panna.reconcile import reconcile_matches
        self.command("--at-most", "5")
        def replay(key, day, home, away, score, status="Played"):
            fixture = dict(match_id=key, competition="Armenian_Premier", season_id=self.year, season_raw=self.season,
                           match_date=date.fromisoformat(f"{self.year}-{day}"), match_status=status,
                           home_team_id=home, away_team_id=away, home_team=home, away_team=away,
                           home_score=score[0], away_score=score[1], home_score_ht=None, away_score_ht=None, attendance=None)
            with self.db.transaction():
                self.x("SET LOCAL ROLE vega_collect")
                return reconcile_matches(self.db, [fixture], {"Armenian_Premier": self.cid}, self.teams, {self.year})

        def schedule():
            return self.x("""SELECT id,match_date,home_score,away_score,status::text,source::text,
                             home_penalty_score,away_penalty_score FROM core.matches ORDER BY id""").fetchall()
        before = schedule()
        replay("discipline", "08-13", "D", "A", (1, 0))
        replay("delayed", "08-04", "C", "D", (None, None), "Postponed")
        replay("waiting", "09-01", "A", "C", (2, 1))
        replay("decider", "11-01", "B", "D", (1, 1))
        self.assertEqual(schedule(), before)
        replay("wrong", "07-22", "A", "B", (1, 0))
        self.assertEqual(schedule(), before)
        self.assertFalse(self.x("SELECT 1 FROM core.provider_ids WHERE provider_key='wrong'").fetchone())
        replay("shifted", "07-23", "A", "B", (2, 1))
        self.assertEqual(schedule(), before)
        self.assertFalse(self.x("SELECT 1 FROM core.provider_ids WHERE provider_key='shifted'").fetchone())
        self.assertTrue(self.x("SELECT 1 FROM ops.identity_review WHERE provider_key='shifted' AND status='pending'").fetchone())
        # Until both conflicts have been dismissed, no new key can take their candidate.
        replay("confirmed", "07-22", "A", "B", (2, 1))
        self.assertFalse(self.x("SELECT 1 FROM core.provider_ids WHERE provider_key='confirmed'").fetchone())
        self.x("UPDATE ops.identity_review SET status='ignored' WHERE provider_key IN ('wrong','shifted')")
        replay("confirmed", "07-22", "A", "B", (2, 1))
        self.assertEqual(schedule(), before)
        self.assertEqual(self.x("""SELECT p.entity_id FROM core.provider_ids p JOIN core.provider_ids s USING(entity_type,entity_id)
                                   WHERE p.provider_key='confirmed' AND s.provider='vega'""").fetchall(), [(before[-1][0],)])

    def deny(self, provider, key, candidates=()):
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason,status)
                  VALUES ('match',%s,%s,'do not use',%s,'duplicate',%s)""",
               (provider, key, list(candidates), "pending" if candidates else "ignored"))

    def test_rejected_opta_key_cannot_claim_a_sheet_outside_the_nightly_import(self):
        from vega.panna.reconcile import reconcile_matches
        self.command("--at-most", "5")
        self.deny("opta", "rejected")
        fx = dict(match_id="rejected", competition="Armenian_Premier", season_id=self.year, season_raw=self.season,
                  match_date=date(self.year, 7, 22), match_status="Played",
                  home_team_id="A", away_team_id="B", home_team="A", away_team="B",
                  home_score=2, away_score=1, home_score_ht=None, away_score_ht=None, attendance=None)
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            reconcile_matches(self.db, [fx], {"Armenian_Premier": self.cid}, self.teams, {self.year})
        self.assertFalse(self.x("SELECT 1 FROM core.provider_ids WHERE provider_key='rejected'").fetchone())
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone(), (6,))

    def test_returning_pitch_calendar_keeps_the_reviewed_final_and_its_old_link(self):
        from vega.normalize import normalize_family
        from vega.store import StoreError
        self.review["sheets"][0].update(playoff="Final", leg=2)
        self.command("--at-most", "5")
        for name, tid in self.teams.items():
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES ('team','pitchapi',%s,%s)""", ("t_00000" + name, tid))
        mid, public = self.x("""SELECT match_id,id FROM api.fixtures WHERE round_name='Final' AND
                                competition_season_id=%s""", (self.ed,)).fetchone()
        store = Store(self.db)
        def replay(key, score, home="A", away="B"):
            batch = normalize_family("summary", {
                "id": key, "status": "finished", "score_home": score[0], "score_away": score[1],
                "date": f"{self.year}-07-22", "home_team": {"id": "t_00000" + home, "name": "Club " + home},
                "away_team": {"id": "t_00000" + away, "name": "Club " + away},
            }, match_id=key)
            return store.save_matches(batch, self.ed)
        for args in (("m_aaaaaa", (1, 0)), ("m_bbbbbb", (1, 2), "B", "A")):
            with self.assertRaisesRegex(StoreError, "MATCH_KEY_CONFLICT"):
                replay(*args)
        self.assertEqual(replay("m_cccccc", (2, 1)), [mid])
        # A second key with a contradictory score must not create another meeting.
        with self.assertRaisesRegex(StoreError, "MATCH_KEY_CONFLICT"):
            replay("m_eeeeee", (3, 1))
        self.assertEqual(replay("m_cccccc", (2, 1)), [mid])
        self.assertEqual(replay("m_dddddd", (2, 1)), [mid])
        self.assertEqual(replay("m_dddddd", (2, 1)), [mid])
        self.assertEqual(self.x("""SELECT provider_key, is_current FROM core.provider_ids WHERE provider='pitchapi'
                                AND entity_type='match' AND entity_id=%s ORDER BY provider_key""", (mid,)).fetchall(),
                         [("m_cccccc", True), ("m_dddddd", False)])
        self.assertEqual(self.x("SELECT api.internal_id('match',%s)", (public,)).fetchone()[0], mid)
        self.assertEqual(self.x("SELECT api.internal_id('match','m_cccccc')").fetchone()[0], mid)
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone(), (6,))
        self.assertEqual(self.x("SELECT round_name,has_playoff,score_home,score_away FROM api.fixtures WHERE match_id=%s",
                               (mid,)).fetchone(), ("Final", True, 2, 1))

    def pitch_page(self, fixtures, **info):
        from vega.normalize import NormalizedFamily, normalize_family
        page = NormalizedFamily()
        for key, day, home, away, hs, as_ in fixtures:
            batch = normalize_family("summary", {
                "id": key, "status": "finished", "score_home": hs, "score_away": as_,
                "date": f"{self.year}-{day}", "home_team": {"id": "t_00000" + home, "name": "Club " + home},
                "away_team": {"id": "t_00000" + away, "name": "Club " + away},
                **info,
            }, match_id=key)
            page.references.extend(batch.references)
            for row in batch.rows["core.matches"]:
                page.add("matches", row)
        return Store(self.db).save_matches(page, self.ed)

    def pitch_teams(self):
        for name, tid in self.teams.items():
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES ('team','pitchapi',%s,%s)""", ("t_00000" + name, tid))

    def test_shifted_pitch_sheets_are_not_attached_or_duplicated(self):
        from vega.store import StoreError
        self.command("--at-most", "5")
        self.pitch_teams()
        before = self.state()
        for row in (("m_aaaaaa", "07-23", "A", "B", 2, 1),
                    ("m_bbbbbb", "09-02", "A", "C", 0, 1),
                    ("m_cccccc", "09-12", "A", "C", 0, 1)):
            with self.subTest(row=row), self.assertRaisesRegex(StoreError, "MATCH_KEY_CONFLICT"):
                self.pitch_page([row])
        self.assertEqual(self.state(), before)
        # Neither a different fixture ten days later nor an actual return leg should be swallowed.
        self.assertEqual(self.pitch_page([("m_dddddd", "08-01", "A", "B", 5, 1)]), [self.older])
        self.assertNotEqual(self.pitch_page([("m_eeeeee", "07-28", "B", "A", 1, 2)]), [self.older])
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone(), (7,))

    def test_first_key_and_alias_both_respect_identity_decisions(self):
        from vega.store import StoreError
        self.command("--at-most", "5")
        self.pitch_teams()
        mid, = self.x("SELECT id FROM core.matches WHERE match_date=%s", (date(self.year, 7, 22),)).fetchone()
        for key in ("m_aaaaaa", "m_bbbbbb"):
            self.deny("pitchapi", key)
            with self.subTest(key=key), self.assertRaisesRegex(StoreError, "MATCH_KEY_CONFLICT"):
                self.pitch_page([(key, "07-22", "A", "B", 2, 1)])
            self.assertEqual(self.pitch_page([("m_cccccc", "07-22", "A", "B", 2, 1)]), [mid])
        self.deny("opta", "other", [mid])
        with self.assertRaisesRegex(StoreError, "MATCH_KEY_CONFLICT"):
            self.pitch_page([("m_dddddd", "07-22", "A", "B", 2, 1)])
        self.assertEqual(self.x("""SELECT provider_key FROM core.provider_ids WHERE provider='pitchapi'
                                AND entity_type='match' AND entity_id=%s""", (mid,)).fetchall(), [("m_cccccc",)])

    def test_a_matching_calendar_after_a_summary_can_complete_a_reviewed_round_only(self):
        from datetime import datetime, timezone
        from vega.normalize import normalize_family
        from vega.worker import Worker

        self.command("--at-most", "5")
        self.pitch_teams()
        key = "m_aaaaaa"
        mid, = self.pitch_page([(key, "07-22", "A", "B", 2, 1)])
        self.x("""INSERT INTO ops.family_state(match_id,family,status,last_success_at) VALUES(%s,'summary','ok',now())
                  ON CONFLICT (match_id,family) DO UPDATE SET status='ok', last_success_at=now()""", (mid,))
        worker = Worker(Store(self.db), None)
        def replay(away_score, day="22", away="B"):
            batch = normalize_family("summary", {
                "id": key, "status": "finished", "score_home": 2, "score_away": away_score, "round_name": "12",
                "date": f"{self.year}-07-{day}", "home_team": {"id": "t_00000A", "name": "Club A"},
                "away_team": {"id": "t_00000" + away, "name": "Club " + away},
            }, match_id=key)
            with self.db.transaction():
                worker._save_group(None, None, batch.rows["core.matches"], "calendar", datetime.now(timezone.utc))
            return self.x("SELECT round_name,score_home,score_away FROM api.fixtures WHERE match_id=%s", (mid,)).fetchone()
        self.assertEqual(replay(0), (None, 2, 1))
        self.assertEqual(replay(1, day="23"), (None, 2, 1))
        self.assertEqual(replay(1, away="C"), (None, 2, 1))
        self.assertEqual(replay(1), ("12", 2, 1))
        self.assertEqual(replay(1), ("12", 2, 1))
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_a_fresh_summary_cannot_remove_a_league_win_from_the_table(self):
        from vega import calculator
        self.command("--at-most", "5")
        self.pitch_teams()
        rows = [("m_aaaaaa", "07-22", "A", "B", 2, 1)]
        def table():
            self.x(calculator.STANDINGS_SQL, {"cs": self.ed, "playoffs": []})
            return self.x("SELECT team_id,played,points FROM agg.standings ORDER BY team_id").fetchall()
        before = table()
        self.assertTrue(before)
        mid, = self.pitch_page(rows, round_name="Final", has_playoff=True)
        self.assertEqual(table(), before)
        self.assertEqual(self.x("SELECT round_id,has_playoff FROM core.matches WHERE id=%s", (mid,)).fetchone(), (None, None))
        self.pitch_page(rows, round_name="1", has_playoff=False)
        self.assertEqual(self.x("SELECT round_name FROM api.fixtures WHERE match_id=%s", (mid,)).fetchone(), ("1",))
        self.pitch_page(rows, round_name="Final", has_playoff=False)
        self.assertEqual(table(), before)
        self.assertEqual(self.x("SELECT round_name FROM api.fixtures WHERE match_id=%s", (mid,)).fetchone(), ("1",))
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_playoff_marker_on_a_regular_result_stops_the_plan(self):
        self.command("--at-most", "5")
        for column, value in (("has_playoff", "true"), ("round_id", "(SELECT id FROM core.rounds WHERE name='Final')")):
            if column == "round_id":
                self.x("INSERT INTO core.rounds(competition_season_id,name,stage) VALUES (%s,'Final','final')", (self.ed,))
            with self.subTest(column=column):
                self.x(f"UPDATE core.matches SET {column}={value} WHERE id=%s", (self.regular,))
                self.refused()
            self.x(f"UPDATE core.matches SET {column}=NULL WHERE id=%s", (self.regular,))

    def test_reviewed_page_locks_all_meetings_before_first_claim(self):
        # A non-transactional sequence counts first-key writes even on a rolled-back lock retry.
        self.review["sheets"].append(dict(decision="add", kickoff=f"{self.year}-07-22T18:00:00Z",
            home="C", away="D", score=[1, 3], halftime=[1, 0], evidence="https://results.example.org/fixture/5"))
        rows = [f"{self.year}-{r}" for r in (
            "07-22 A B finished 2 1 - -", "07-22 C D finished 1 3 - -", "08-01 A B finished 5 1 - -",
            "08-13 D A awarded 0 2 - -", "09-01 A C finished 0 1 - -", "10-14 C D finished 1 2 - -",
            "11-01 B D finished 1 1 1 3")]
        self.review["calendar"] = sha256("\n".join(rows).encode()).hexdigest()
        self.command("--at-most", "6")
        self.pitch_teams()
        self.x("""CREATE SEQUENCE pg_temp.claims;
                  CREATE FUNCTION pg_temp.count_claims() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN PERFORM nextval('pg_temp.claims'); RETURN NEW; END $$;
                  CREATE TRIGGER count_claims BEFORE INSERT ON core.provider_ids
                  FOR EACH ROW WHEN (NEW.provider_key='m_aaaaaa') EXECUTE FUNCTION pg_temp.count_claims()""")
        ids = self.pitch_page([("m_aaaaaa", "07-22", "A", "B", 2, 1), ("m_bbbbbb", "07-22", "C", "D", 1, 3)])
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual(self.x("SELECT last_value,is_called FROM pg_temp.claims").fetchone(), (1, True))
