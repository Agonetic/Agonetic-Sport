"""PG18 rehearsals of the bounded second-leg phase command and archive replay."""

import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")

# Each match starts in the state left by the two-club repair. The archive's
# score is already the correct played total. Kicks never belong in it.
CASES = (
    (19858, 2019, 413, "g:europa-league:2020-02-27:1974", "Europe",
     (5115, "Arsenal FC", "Arsenal FC", False, 17095),
     (4358, "Olympiakos Piraeus", "Olympiakos Piraeus", True, 19295),
     ((53, "Pape Cissé", 0, 1), (113, "Pierre-Emerick Aubameyang", 1, 1), (120, "Youssef El-Arabi", 1, 2)),
     (0, 1, 1, 2, None, None)),
    (735200, 2023, 6613, "g:esp-copa-del-rey:2024-02-27:1544", "Espagne",
     (609, "Real Sociedad", "Real Sociedad de Fútbol", True, 17038),
     (457, "RCD Mallorca", "Real Club Deportivo Mallorca", True, 17284),
     ((50, "Giovanni González", 0, 1), (71, "Mikel Oyarzabal", 1, 1)),
     (1, 1, 1, 1, 4, 5)),
    (659061, 2012, 4915, "g:europa-league:2013-04-11:1920", "Europe",
     (525, "FC Basel 1893", "FC Basel 1893", True, 17053),
     (5118, "Tottenham Hotspur", "Tottenham Hotspur FC", False, 18142),
     ((23, "Clint Dempsey", 0, 1), (27, "Mo Salah", 1, 1),
      (49, "Aleksandar Dragović", 2, 1), (82, "Clint Dempsey", 2, 2)),
     (2, 2, 2, 2, 4, 1)),
)


@unittest.skipUnless(DSN, "requires a disposable local archive corrections DB")
class ArchiveKnockoutsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive corrections database required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)

    def setUp(self):
        self.x = x = self.db.execute
        with self.db.transaction():
            x("""TRUNCATE core.matches,core.rounds,core.competition_seasons,core.competitions,core.provider_ids,
                 core.teams,ops.resource_versions,ops.archive_removals RESTART IDENTITY CASCADE""")
            store = Store(self.db)
            store.season("2004/2005")
            x("INSERT INTO core.teams(id,name) VALUES (9000000,'Other')")
            x("INSERT INTO core.competitions(id,name) VALUES (9000000,'Other')")
            x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,archive_key,archive_country)
                 VALUES (9000000,9000000,2004,'2004/2005','w:other','Europe')""")
            for mid, sid, eid, key, country, home, away, goals, phases in CASES:
                store.season(f"{sid}/{sid+1}")
                edition, date, _ = key.rsplit(":", 2)
                x("INSERT INTO core.competitions(id,name) VALUES (%s,%s)", (eid, key))
                x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,archive_key,
                             archive_name,archive_country,archive_position)
                     VALUES (%s,%s,%s,%s,%s,'Cup',%s,0)""", (eid, eid, sid, f"{sid}/{sid+1}", edition, country))
                for team, label, name, current, witness in (home, away):
                    alias = f"archive:{archives.normalize(country)}:{archives.normalize(label)}"
                    x("INSERT INTO core.teams(id,name) VALUES (%s,%s)", (team, name))
                    x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                         VALUES ('team','vega',%s,%s,%s)""", (alias, team, current))
                    if not current:
                        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                             VALUES ('team','opta',%s,%s)""", (str(team), team))
                    x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                                home_team_id,home_team_name,away_team_id,away_team_name,home_score,away_score)
                         VALUES (%s,2004,9000000,%s,'2004-01-01','finished','worldclub',%s,%s,9000000,'Other',0,0)""",
                      (witness, f"w:{witness}", team, label))
                x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                            home_team_id,home_team_name,away_team_id,away_team_name,home_score,away_score,revision,archive_position)
                     VALUES (%s,%s,%s,%s,%s,'finished','worldclub',%s,%s,%s,%s,%s,%s,2,0)""",
                  (mid, sid, eid, key, date, *home[:2], *away[:2], *phases[2:4]))
                last = 0
                for seq, (minute, player, h, a) in enumerate(goals):
                    x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,team_id,source_minute,
                                minute,player_name,score_home,score_away) VALUES (%s,%s,%s,'goal',%s,%s,%s,%s,%s,%s)""",
                      (sid, mid, seq, home[0] if h > last else away[0], str(minute), minute, player, h, a))
                    last = h

    def cli(self, *args, status="ok"):
        options = "-c%20role%3Dvega_collect"
        if "--dry-run" in args:
            options += "%20-c%20default_transaction_read_only%3Don"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-archive-knockouts", *args],
                                env=dict(os.environ, V2_DATABASE_URL=DSN + "?options=" + options),
                                capture_output=True, timeout=30, text=True)
        self.assertNotIn(DSN, result.stdout + result.stderr)
        self.assertEqual(result.returncode, int(status != "ok"), result.stderr[:180])
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status, report)
        return report

    def snapshot(self):
        return [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY 2").fetchall()
                for table in ("core.matches", "core.match_events", "core.teams", "core.provider_ids", "ops.resource_versions")]

    def replay(self, case, *, wrong_clock=False):
        _, sid, _, key, country, home, away, goals, phases = case
        edition, date, _ = key.rsplit(":", 2)
        events, last = [], 0
        for minute, player, h, a in goals:
            events.append(dict(player=player, side="home" if h > last else "away", minute=str(minute), score=[h, a]))
            last = h
        if wrong_clock:
            events[0]["minute"] = "90+8"
        match = dict(key=key, competitionId=edition, competition="Cup", country=country, date=date, round="",
                     team1=home[1], team2=away[1], score=list(phases[2:4]), goals=events,
                     notes=["tirs au but"] if phases[4] is not None else ["après prolongation"])
        data = dict(matches=[match], competitions=[dict(id=edition, name="Cup", country=country)])
        with self.db.transaction():
            result = archives._season(self.db, f"{sid}/{sid+1}", data, archives.provider_of, {}, {}, write=True)
        self.assertIsNone(result["refused"])
        return result

    def test_replay_cannot_publish_half_a_reviewed_result(self):
        before = self.snapshot()
        for case in CASES:
            with self.subTest(key=case[3]):
                result = self.replay(case)
                self.assertFalse(result["wrote"])
                self.assertEqual(self.snapshot(), before)

    def test_preview_apply_read_and_replay(self):
        before = self.snapshot()
        preview = self.cli("--dry-run")
        self.assertEqual((preview["matches"], preview["known"], preview["updated"]), (3, 0, 0))
        token = preview["plan_sha256"]
        self.cli(status="invalid_scope")
        self.cli("--dry-run", "--at-most", "1", status="invalid_scope")
        self.cli("--dry-run", "--dry-run", status="invalid_scope")
        self.cli("--season", "2012", "--dry-run", status="invalid_scope")
        self.cli("--plan-sha256", token, "--at-most", "0", status="invalid_scope")
        self.cli("--plan-sha256", token, "--at-most", "2", status="plan_changed")
        self.cli("--plan-sha256", "0" * 64, "--at-most", "3", status="plan_changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.cli("--plan-sha256", token, "--at-most", "3")["updated"], 3)
        after = self.snapshot()
        self.assertEqual(after[1:4], before[1:4])
        self.assertEqual({r[1]["resource_id"] for r in after[-1] if r[1]["resource_kind"] == "archive_season"},
                         {case[1] for case in CASES})
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            for mid, _, _, _, _, home, away, _, phases in CASES:
                self.assertEqual(self.x("""SELECT team1,team2,home_score,away_score,home_score_90,away_score_90,
                                           home_score_et,away_score_et,home_penalty_score,away_penalty_score
                                           FROM api.archive_matches WHERE match_id=%s""", (mid,)).fetchone(),
                                 (home[1], away[1], *phases[2:4], *phases))
        for case in CASES:
            self.assertEqual(self.replay(case)["matches"], [])
            self.assertEqual(self.replay(case, wrong_clock=True)["matches"][0]["class"], "held")
        self.cli("--plan-sha256", token, "--at-most", "3", status="plan_changed")
        repeat = self.cli("--dry-run")
        self.assertEqual((repeat["matches"], repeat["known"]), (0, 3))
        self.assertEqual(self.cli("--plan-sha256", repeat["plan_sha256"], "--at-most", "1")["updated"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_guard_drift_partial_scores_and_unrelated_actors(self):
        token = self.cli("--dry-run")["plan_sha256"]
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=19858")
        self.x("UPDATE core.matches SET home_score_90=1 WHERE id=735200")
        self.x("UPDATE core.match_events SET minute=minute+1 WHERE season_id=2012 AND match_id=659061 AND seq=1")
        before = self.snapshot()
        self.cli("--plan-sha256", token, "--at-most", "3", status="plan_changed")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), before)

    def test_shadow_owner_changed_date_and_manual_claim(self):
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=19858")
        self.x("UPDATE core.provider_ids SET entity_id=9000000 WHERE provider='vega' AND entity_id=609")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('match','opta','outside',659061)""")
        before = self.snapshot()
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), before)

    def test_no_match_on_an_unreviewed_sheet(self):
        self.x("UPDATE core.matches SET away_team_id=NULL,away_team_name=NULL WHERE id=19858")
        self.x("UPDATE core.match_events SET period='extra_time' WHERE season_id=2023 AND match_id=735200 AND seq=0")
        self.x("UPDATE core.match_events SET team_id=525 WHERE season_id=2012 AND match_id=659061 AND seq=0")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)

    def test_change_during_write_rolls_back_all_rows_and_publication(self):
        plan = self.cli("--dry-run")
        before = self.snapshot()
        self.x("""CREATE FUNCTION core.knockout_test_drift() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN
                      INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES ('match','opta','late-claim',NEW.id);
                      RETURN NEW;
                  END $$""")
        self.addCleanup(self.x, "DROP FUNCTION core.knockout_test_drift() CASCADE")
        self.x("""CREATE TRIGGER late_claim AFTER UPDATE OF home_score_90 ON core.matches
                  FOR EACH ROW WHEN (NEW.id=19858) EXECUTE FUNCTION core.knockout_test_drift()""")
        self.cli("--plan-sha256", plan["plan_sha256"], "--at-most", "3", status="plan_changed")
        self.assertEqual(self.snapshot(), before)

    def test_repair_reads_only_matching_event_partitions(self):
        plan = self.cli("--dry-run")
        from vega.panna import archive_knockouts

        # Inspect actual queries from the command under the collector's role.
        # Roll back each EXPLAIN ANALYZE before executing the unmodified statement.
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                          home_score,away_score) SELECT i,2004,9000000,'w:'||i,'2004-01-01','finished','worldclub',1,0
                          FROM generate_series(2000000,2019999) i""")
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,minute)
                  SELECT 2004,i,0,'goal',32 FROM generate_series(2000000,2019999) i""")
        self.x("ANALYZE core.matches")
        self.x("ANALYZE core.match_events")
        event_scans = set()
        db = self.db

        class Inspect:
            transaction = db.transaction

            def execute(_, sql, params=None):
                if params is not None:
                    with db.transaction(force_rollback=True):
                        root = db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]["Plan"]
                    self.assertEqual(root["Temp Written Blocks"], 0)
                    queue = [root]
                    while queue:
                        node = queue.pop()
                        queue.extend(node.get("Plans", []))
                        name = node.get("Relation Name", "")
                        if node["Actual Loops"] and name.startswith("match_events_"):
                            event_scans.add(name)
                            self.assertEqual(name, "match_events_archive" if params[0] <= 2020 else f"match_events_s{params[0]}")
                        if name in ("matches", "match_events_archive") and node["Node Type"].endswith("Scan"):
                            self.assertIn("Index", node["Node Type"])
                            self.assertLess(node["Actual Rows"] * node["Actual Loops"], 300)
                return db.execute(sql, params)

        with db.transaction(force_rollback=True):
            self.x("SET LOCAL ROLE vega_collect")
            result = archive_knockouts.repair(Inspect(), at_most=3, plan_sha256=plan["plan_sha256"])
            self.assertEqual(result["updated"], 3)
        self.assertEqual(event_scans, {"match_events_archive", "match_events_s2023"})

    def test_an_old_unparsed_owner_cannot_claim_the_new_home_key(self):
        # The obsolete whole-label entity now happens to have the exact same
        # display name as the home club, and its alias was reassigned too.
        self.x("INSERT INTO core.teams(id,name) VALUES (12956,'Real Sociedad')")
        self.x("UPDATE core.provider_ids SET entity_id=12956 WHERE entity_id=609 AND provider='vega'")
        before = self.snapshot()
        preview = self.cli("--dry-run")
        self.assertEqual(preview["matches"], 2)
        self.assertEqual(preview["held"], {"identity": 1})
        self.assertEqual(self.snapshot(), before)
