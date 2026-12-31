"""Public archive, replay and complete repair receipts on a disposable PostgreSQL 18."""
import hashlib
import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")
REPEATS = "repair-archive-repeated-goals"
HEADERS = "repair-archive-goal-scores"
VEN = "g:fra-coupe-de-france:2021-11-27:2233"
NORWICH = "g:eng-league-cup:1991-10-09:478"
MOLDE = "g:nor-eliteserien:2012-10-07:3187"


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ArchiveRepeatedGoals(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive corrections database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.mode = REPEATS

    def seed(self, mid, rev, sid, eid, key, edition, country, day, ht, at, score, position, goals,
             *, kicks=None, round_name=None, disagreement=None):
        with self.db.transaction():
            Store(self.db).season(f"{sid}/{sid+1}")
            self.x("INSERT INTO core.competitions(id,name) VALUES (%s,%s)", (eid, key))
            self.x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,
                    archive_key,archive_name,archive_country,archive_position)
                    VALUES (%s,%s,%s,%s,%s,'Test',%s,0)""", (eid, eid, sid, f"{sid}/{sid+1}", edition, country))
            if round_name:
                self.x("INSERT INTO core.rounds(id,competition_season_id,name) VALUES(%s,%s,%s)", (eid, eid, round_name))
            for team, name, actual, opta in (ht, at):
                self.x("INSERT INTO core.teams(id,name) VALUES (%s,%s)", (team, actual))
                alias = f"archive:{archives.normalize(country)}:{archives.normalize(name)}"
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                          VALUES ('team','vega',%s,%s,%s)""", (alias, team, opta is None))
                if opta:
                    self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                              VALUES ('team','opta',%s,%s,true)""", (opta, team))
            self.x("""INSERT INTO core.matches(id,revision,season_id,competition_season_id,archive_key,home_team_id,
                    away_team_id,status,source,match_date,home_team_name,away_team_name,home_score,away_score,
                    decided_on_penalties,archive_position,round_id)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,'finished',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (mid, rev, sid, eid, key, ht[0], at[0], archives.provider_of({"competitionId": edition}),
                     day, ht[1], at[1], *score, kicks, position, eid if round_name else None))
            for seq, (minute, name, home, away, tid) in enumerate(goals):
                self.x("""INSERT INTO core.match_events(season_id,match_id,seq,source_minute,minute,score_home,
                          score_away,team_id,event_type,player_name,score_disagreement)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'goal',%s,%s)""",
                        (sid, mid, seq, str(minute), minute, home, away, tid, name, disagreement))

    def venissieux(self):
        self.seed(732869, 1, 2021, 6597, VEN, "g:fra-coupe-de-france", "France", "2021-11-27",
                  (12654, "Vénissieux FC", "Vénissieux FC", None),
                  (12761, "Moulins Yzeure Foot", "Moulins Yzeure Foot", None), (2, 2), 992,
                  [(3, "Maxime Pélican", 0, 1, 12761), (3, "Maxime Pélican", 0, 2, 12761),
                   (75, "Bilel Guechi", 1, 2, 12654), (75, "Bilel Guechi", 2, 2, 12654)], kicks=True)

    def cli(self, *args, status="ok"):
        flags = "-c%20role%3Dvega_collect"
        if "--dry-run" in args:
            flags += "%20-c%20default_transaction_read_only%3Don"
        run = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", self.mode, *args],
                             env=dict(os.environ, V2_DATABASE_URL=DSN+"?options="+flags),
                             capture_output=True, timeout=60, text=True)
        self.assertNotIn(DSN, run.stdout+run.stderr)
        self.assertEqual(run.returncode, int(status != "ok"), run.stderr[-250:])
        report = json.loads(run.stdout)
        self.assertEqual(report["status"], status)
        return report

    def images(self):
        rows = self.x("SELECT archive_key,to_jsonb(m) FROM core.matches m WHERE archive_key IS NOT NULL")
        return {key: {"match": match, "events": [r[0] for r in self.x(
                "SELECT to_jsonb(e) FROM core.match_events e WHERE season_id=%s AND match_id=%s ORDER BY seq",
                (match["season_id"], match["id"]))]} for key, match in rows}

    def public(self, sid):
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_calc")
            self.x("SELECT agg.refresh_archive_seasons()")
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            return (self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                                home_penalty_score,away_penalty_score,goal_count
                                FROM api.archive_matches WHERE season_id=%s""", (sid,)).fetchone(),
                    self.x("""SELECT minute,player,team,score_home,score_away,score_disagreement
                                FROM api.archive_goals WHERE season_id=%s ORDER BY seq""", (sid,)).fetchall(),
                    self.x("SELECT events,matches,score_disagreements FROM api.archive_goal_seasons WHERE season_id=%s",
                           (sid,)).fetchone())

    def apply(self, count):
        images = self.images()
        preview = self.cli("--dry-run")
        self.assertEqual(preview["matches"], count)
        self.assertEqual(self.images(), images)
        changed = self.cli("--at-most", str(count), "--plan-sha256", preview["plan_sha256"])
        self.assertEqual(changed["updated"], count)
        after = self.images()
        body, receipt = self.x("SELECT plan,receipt FROM ops.archive_plans WHERE sha256=%s AND applied_at IS NOT NULL",
                               (preview["plan_sha256"],)).fetchone()
        self.assertEqual(hashlib.sha256(body.encode()).hexdigest(), preview["plan_sha256"])
        self.assertEqual({k: v["before"] for k, v in json.loads(body)["changes"].items()}, images)
        self.assertEqual(receipt["after"], after)
        self.cli("--at-most", str(count), "--plan-sha256", preview["plan_sha256"], status="plan_changed")
        retry = self.cli("--dry-run")
        self.assertEqual((retry["matches"], retry["known"]), (0, count))
        self.assertEqual(self.cli("--at-most", str(count), "--plan-sha256", retry["plan_sha256"])["updated"], 0)
        self.assertEqual(self.images(), after)
        self.assertEqual(self.x("SELECT count(*) FROM ops.archive_plans").fetchone()[0], 1)

    def test_direct_shootout_keeps_both_clocks_and_all_source_values(self):
        self.venissieux()
        self.assertEqual(self.public(2021)[2], (4, 1, 0))
        self.apply(1)
        self.assertEqual(self.public(2021), (
            (1, 1, 1, 1, None, None, 4, 3, 2),
            [("3", "Maxime Pélican", "Moulins Yzeure Foot", 0, 1, None),
             ("75", "Bilel Guechi", "Vénissieux FC", 1, 1, None)], (2, 1, 0)))

    def test_refuse_new_actor_data_partial_goals_and_stale_preview(self):
        self.venissieux()
        plan = self.cli("--dry-run")
        self.cli("--at-most", "1", status="invalid_scope")
        self.cli("--dry-run", "--at-most", "1", status="invalid_scope")
        self.cli("--dry-run", "--season", "2021", status="invalid_scope")
        for mutation in (
            "UPDATE core.match_events SET is_penalty=false WHERE seq=0",
            "UPDATE core.match_events SET period='second_half' WHERE seq=1",
            "UPDATE core.match_events SET player_name='Other' WHERE seq=2",
            "UPDATE core.match_events SET team_id=12761 WHERE seq=2",
            "UPDATE core.match_events SET minute=4 WHERE seq=0",
            "UPDATE core.match_events SET score_disagreement=true WHERE seq=1",
            "UPDATE core.matches SET away_team_id=NULL",
            "UPDATE core.matches SET revision=revision+1",
            "UPDATE core.matches SET home_penalty_score=4",
            "UPDATE core.matches SET match_date=match_date+1",
            "UPDATE core.provider_ids SET is_current=false WHERE entity_id=12761",
            "DELETE FROM core.match_events WHERE seq=3",
        ):
            with self.subTest(mutation=mutation), self.db.transaction(force_rollback=True):
                from vega.panna.archive_repeated_goals import repair
                self.x(mutation)
                before = self.images()
                result = repair(self.db, dry_run=False, at_most=1, plan_sha256=plan["plan_sha256"])
                self.assertEqual(result["status"], "plan_changed")
                self.assertEqual(self.images(), before)
        self.x("UPDATE core.match_events SET updated_at=updated_at+interval '1 second' WHERE seq=0")
        self.cli("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual(self.x("SELECT count(*) FROM ops.archive_plans").fetchone()[0], 0)

    def test_replay_does_not_create_new_sides_or_an_unseen_round(self):
        self.venissieux()
        before = self.images()
        edition = {"id": "g:fra-coupe-de-france", "name": "Test", "country": "France"}
        match = dict(key=VEN, competitionId=edition["id"], competition="Test", country="France",
                     date="2021-11-27", team1="Other spelling", team2="Wrong club", score=[2, 2],
                     notes=["tirs au but"], goals=[], round="Other round")
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            result = archives._season(self.db, "2021/2022", {"matches": [match], "competitions": [edition]},
                                      archives.provider_of, {}, {}, write=True)
        self.assertFalse(result["wrote"])
        self.assertEqual(self.images(), before)
        self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone()[0], 2)
        self.assertEqual(self.x("SELECT count(*) FROM core.rounds").fetchone()[0], 0)
        self.assertIn(VEN, archives.twin_keep())
        self.assertNotIn(NORWICH, archives.twin_keep())

    def test_equal_totals_do_not_restore_a_second_berget_or_hide_real_goals(self):
        goals = [(3, "Mattias Moström", 1, 0, 781), (23, "Jo Inge Berget", 2, 0, 781),
                 (84, "Tommy Høiland", 2, 1, 782), (85, "Anel Rashkaj", 2, 2, 782),
                 (86, "Vegard Forren", 3, 2, 781)]
        self.seed(994001, 2, 2012, 6101, MOLDE, "g:nor-eliteserien", "Norvège", "2012-10-07",
                  (781, "Molde FK", "Molde FK", None), (782, "Sandnes Ulf", "Sandnes Ulf", None), (3, 2), 0, goals)
        raw = goals[:2] + [goals[1]] + goals[2:]
        edition = {"id": "g:nor-eliteserien", "name": "Test", "country": "Norvège"}
        game = dict(key=MOLDE, competitionId=edition["id"], competition="Test", country="Norvège",
                    date="2012-10-07", team1="Molde FK", team2="Sandnes Ulf", score=[3, 2], notes=[],
                    goals=[dict(minute=str(t), player=n, side="home" if team == 781 else "away",
                                score=[h + int(i >= 2), a], scoreDisagreement=True)
                           for i, (t, n, h, a, team) in enumerate(raw)])
        before = self.images()
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            archives._season(self.db, "2012/2013", {"matches": [game], "competitions": [edition]},
                             archives.provider_of, {}, {}, write=True)
        self.assertEqual(self.public(2012)[2], (5, 1, 0))
        self.assertEqual(self.images(), before)
        self.assertIn(MOLDE, archives.twin_keep())
