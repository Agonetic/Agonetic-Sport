"""Replay old return legs through the real CLI and read their published scorers."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import subprocess
import sys
import time
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")
ARSENAL = (19858, 2019, "g:europa-league:2020-02-27:1974", 4404, "Arsenal FC", "Olympiakos Piraeus", "1:0",
           [(53, "Pape Cissé", 0, 1), (113, "Pierre-Emerick Aubameyang", 1, 1), (120, "Youssef El-Arabi", 1, 2)])
NACIONAL = (617004, 2006, "g:europa-league:2006-09-28:1818", 10935, "CD Nacional", "Rapid Bucureşti", "0:1",
            [(29, "Juliano Spadacio", 1, 0), (90, "Ionuţ Rada", 1, 1), (101, "Lucian Burdujan", 1, 2)])


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ArchiveSides(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.x("INSERT INTO core.competitions(id,name) VALUES (10,'Europa')")
        for year in (2004, 2006, 2019):
            Store(self.db).season(f"{year}/{year + 1}")
            self.x("""INSERT INTO core.competition_seasons
                     (id,competition_id,season_id,native_label,archive_key,archive_country,archive_name,archive_position)
                     VALUES (%s,10,%s,%s,'g:europa-league','Europe','Europa',0)""", (year, year, f"{year}/{year+1}"))
        clubs = (
            (5115, "Arsenal FC", False, 17095), (4358, "Olympiakos Piraeus", True, 19295),
            (677, "CD Nacional", False, 512348), (4770, "Rapid Bucureşti", True, 615437),
        )
        for tid, name, current, _ in clubs:
            self.team(tid, name, current)
        for tid, name, _, witness in clubs:
            self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                          home_team_id,home_team_name,away_team_id,away_team_name,home_score,away_score)
                      VALUES(%s,2004,2004,%s,'2004-10-19','finished','worldclub',%s,%s,%s,%s,0,0)""",
                   (witness, f"w:{witness}", tid, name, 5115 if tid != 5115 else 4358,
                    "Arsenal FC" if tid != 5115 else "Olympiakos Piraeus"))
        self.x("UPDATE core.teams SET name='FC Rapid 1923 Bucureşti' WHERE id=4770")
        self.seed(ARSENAL)

    def team(self, tid, name, current):
        self.x("INSERT INTO core.teams(id,name) VALUES (%s,%s)", (tid, name))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES('team','vega',%s,%s,%s)""", ("archive:europe:" + archives.normalize(name), tid, current))
        if not current:
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES('team','opta',%s,%s)""", (str(tid), tid))

    def seed(self, case):
        mid, sid, key, old, home, away, first, goals = case
        sep = "\t"*9 + "\n" + "\t"*18 + "\n" + "\t"*10
        label = f"{home} vs. {away} 1:2 n.V.{sep}(Hinspiel {first})"
        self.team(old, label, True)
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,archive_position,match_date,
                         home_team_id,home_team_name,status,source,home_score,away_score,revision)
                  VALUES(%s,%s,%s,%s,0,%s,%s,%s,'finished','worldclub',1,2,1)""",
               (mid, sid, sid, key, key.split(":")[2], old, label))
        for seq, (minute, player, h, a) in enumerate(goals):
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,minute,source_minute,
                             player_name,score_home,score_away,team_id)
                      VALUES(%s,%s,%s,'goal',%s,%s,%s,%s,%s,%s)""",
                   (sid, mid, seq, minute, str(minute), player, h, a, old))

    def cli(self, *args, status="ok"):
        options = "-c%20role%3Dvega_collect"
        if "--dry-run" in args:
            options += "%20-c%20default_transaction_read_only%3Don"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-archive-sides", *args],
                                env=dict(os.environ, V2_DATABASE_URL=DSN+"?options="+options),
                                capture_output=True, timeout=40, text=True)
        self.assertNotIn(DSN, result.stdout + result.stderr)
        self.assertEqual(result.returncode, int(status != "ok"), result.stderr[-350:])
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status, report)
        return report

    def state(self):
        return [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY 2").fetchall()
                for table in ("core.matches", "core.match_events", "core.teams", "core.provider_ids", "ops.resource_versions")]

    def test_from_preview_to_archive_and_second_run(self):
        self.seed(NACIONAL)
        before = self.state()
        report = self.cli("--dry-run")
        self.assertEqual((report["matches"], report["goals"], report["updated"]), (2, 6, 0))
        self.assertRegex(report["targets_sha256"], "^[a-f0-9]{64}$")
        token = report["plan_sha256"]
        self.cli(status="invalid_scope")
        self.cli("--dry-run", "--season", "2019", status="invalid_scope")
        self.cli("--dry-run", "--at-most", "1", status="invalid_scope")
        self.cli("--at-most", "0", "--plan-sha256", token, status="invalid_scope")
        self.cli("--at-most", "2", "--plan-sha256", "0"*64, status="plan_changed")
        self.cli("--at-most", "1", "--plan-sha256", token, status="plan_changed")
        self.assertEqual(self.state(), before)
        self.x("""CREATE TEMP VIEW rest AS
                  SELECT 'm'::text kind,to_jsonb(m) - ARRAY['home_team_name','away_team_name','home_team_id',
                        'away_team_id','revision','updated_at'] payload FROM core.matches m
                  UNION ALL SELECT 'g',to_jsonb(e)-'team_id' FROM core.match_events e""")
        self.x("CREATE TEMP TABLE saved AS TABLE rest")
        done = self.cli("--at-most", "2", "--plan-sha256", token)
        self.assertEqual(done["updated"], 2)
        self.assertFalse(self.x("(TABLE saved EXCEPT ALL TABLE rest) UNION ALL (TABLE rest EXCEPT ALL TABLE saved)").fetchall())
        self.assertEqual(self.state()[2:4], before[2:4])
        self.assertEqual(self.x("""SELECT team1,team2,home_score,away_score,home_score_90,away_score_et
                               FROM api.archive_matches WHERE match_id=19858""").fetchone(),
                         ("Arsenal FC", "Olympiakos Piraeus", 1, 2, None, None))
        self.assertEqual(self.x("SELECT team,minute FROM api.archive_goals WHERE match_id=19858 ORDER BY seq").fetchall(),
                         [("Olympiakos Piraeus", "53"), ("Arsenal FC", "113"), ("Olympiakos Piraeus", "120")])
        self.assertEqual(self.x("SELECT team,minute FROM api.archive_goals WHERE match_id=617004 ORDER BY seq").fetchall(),
                         [("CD Nacional", "29"), ("Rapid Bucureşti", "90"), ("Rapid Bucureşti", "101")])
        self.assertEqual(self.x("""SELECT resource_id FROM ops.resource_versions WHERE resource_kind='archive_season'
                                  ORDER BY 1""").fetchall(), [(2006,), (2019,)])
        after = self.state()
        again = self.cli("--dry-run")
        self.assertEqual((again["matches"], again["goals"], again["known"]), (0, 0, 2))
        self.cli("--at-most", "2", "--plan-sha256", token, status="plan_changed")
        self.cli("--at-most", "2", "--plan-sha256", again["plan_sha256"])
        self.assertEqual(self.state(), after)

    def test_rejects_reassigned_names_incomplete_events_and_decisions(self):
        self.seed(NACIONAL)
        preview = self.cli("--dry-run")
        self.assertEqual(preview["matches"], 2)
        self.x("UPDATE core.match_events SET player_name='Changed' WHERE match_id=19858 AND seq=0")
        self.x("DELETE FROM core.match_events WHERE match_id=617004 AND seq=2")
        before = self.state()
        self.cli("--at-most", "2", "--plan-sha256", preview["plan_sha256"], status="plan_changed")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.assertEqual(before, self.state())

    def test_alias_must_be_uncontested_and_witnessed(self):
        self.seed(NACIONAL)
        preview = self.cli("--dry-run")
        self.x("UPDATE core.matches SET home_team_name='Another club' WHERE id=17095")
        self.x("""INSERT INTO ops.identity_baseline_keys VALUES
                  ('team','vega','archive:europe:cd nacional',990,false,false,false)""")
        self.cli("--at-most", "2", "--plan-sha256", preview["plan_sha256"], status="plan_changed")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)

    def test_historical_alias_cannot_override_a_lost_owner_or_an_extra_event(self):
        self.seed(NACIONAL)
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_id=5115 AND provider='opta'")
        self.x("INSERT INTO core.match_events(season_id,match_id,seq,minute) VALUES (2006,617004,99,10)")
        before = self.state()
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.assertEqual(before, self.state())

    def test_other_provider_approval_and_archive_lock_are_binding(self):
        self.seed(NACIONAL)
        with self.db.transaction():
            self.x("SELECT pg_advisory_xact_lock(hashtext('vega.archives.apply'))")
            self.cli("--at-most", "2", "--plan-sha256", "1"*64, status="locked")
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (19858,'summary','opta')")
        self.x("UPDATE core.teams SET name='Unrelated homonym' WHERE id=4770")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)

    def test_external_owner_arriving_while_the_plan_locks_its_club_cancels_the_batch(self):
        plan = self.cli("--dry-run")
        before = self.state()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.db.transaction():
                self.x("SELECT 1 FROM core.provider_ids WHERE entity_type='team' AND entity_id=5115 FOR UPDATE")
                waiting = pool.submit(self.cli, "--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and not waiting.done():
                    if self.x("""SELECT 1 FROM pg_locks WHERE NOT granted
                                 AND pg_backend_pid()=ANY(pg_blocking_pids(pid))""").fetchone():
                        break
                else:
                    self.fail("the CLI never locked the reviewed owner")
                self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (19858,'summary','opta')")
            waiting.result()
        self.assertEqual(self.state(), before)

    def replay(self, case, *, reviewed=False):
        _, sid, key, _, home, away, _, goals = case
        sequence = [dict(minute=str(t), player=name, score=[h, a], side="home" if i == 1 else "away")
                    for i, (t, name, h, a) in enumerate(goals)]
        if case == NACIONAL:
            if reviewed:
                sequence[1]["minute"] = "91"
            for g, side in zip(sequence, ("home", "away", "away")):
                g["side"] = side
        match = dict(key=key, competitionId="g:europa-league", competition="Europa", country="Europe",
                     date=key.split(":")[2], round="", team1=home, team2=away, score=[1, 2], source=None,
                     notes=["après prolongation"], goals=sequence)
        data = dict(matches=[match], competitions=[dict(id="g:europa-league", name="Europa", country="Europe")])
        with self.db.transaction():
            return archives._season(self.db, f"{sid}/{sid+1}", data, archives.provider_of, {}, {}, write=True)

    def test_ordinary_replay_never_seats_a_broken_label_and_cannot_undo_a_review(self):
        old = self.state()
        self.assertEqual(self.replay(ARSENAL)["counts"]["held"], 1)
        self.assertEqual(old, self.state())
        self.seed(NACIONAL)
        preview = self.cli("--dry-run")
        self.cli("--at-most", "2", "--plan-sha256", preview["plan_sha256"])
        self.assertEqual(self.replay(NACIONAL, reviewed=True)["counts"]["held"], 0)
        self.assertEqual(self.x("SELECT source_minute FROM core.match_events WHERE match_id=617004 AND seq=1").fetchone(), ("91",))
        self.x("UPDATE core.provider_ids SET entity_id=677 WHERE entity_id=5115 AND provider='vega'")
        old = self.state()
        self.replay(ARSENAL)
        self.replay(NACIONAL)
        self.assertEqual(old, self.state())

    def test_native_corrected_clock_needs_the_exact_unclaimed_return_leg(self):
        self.seed(NACIONAL)
        p = self.cli("--dry-run")
        self.cli("--at-most", "2", "--plan-sha256", p["plan_sha256"])
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (617004,'summary','opta')")
        old = self.state()
        self.assertEqual(self.replay(NACIONAL, reviewed=True)["counts"]["held"], 1)
        self.assertEqual(old, self.state())
        self.x("DELETE FROM ops.family_provenance WHERE match_id=617004")
        self.assertEqual(self.replay(NACIONAL, reviewed=True)["counts"]["held"], 0)
        self.assertEqual(self.x("""SELECT home_score_90,away_score_90,home_score_et,away_score_et
                                    FROM api.archive_matches WHERE match_id=617004""").fetchone(), (1, 0, 1, 2))
        after = self.state()
        self.replay(NACIONAL, reviewed=True)
        self.replay(NACIONAL)
        self.assertEqual(after, self.state())


if __name__ == "__main__":
    unittest.main()
