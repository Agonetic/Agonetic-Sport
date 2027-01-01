"""Public archive, replay and complete repair receipts on a disposable PostgreSQL 18."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from archive_fixtures import make_sources
from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")
REPEATS = "repair-archive-repeated-goals"
HEADERS = "repair-archive-goal-scores"
GAPS = "repair-archive-goal-gaps"
CASSEL = "g:fra-coupe-de-france:2022-10-29:2196"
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
        self.x("SET TIME ZONE 'UTC'")  # Compare the exact JSON representation used by the receipt.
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

    def cassel(self):
        self.mode = GAPS
        self.seed(734496, 1, 2022, 6606, CASSEL, "g:fra-coupe-de-france", "France", "2022-10-29",
                  (12850, "Pays de Cassel", "US Pays de Cassel", None),
                  (12929, "CS Chaumontois", "CS Chaumontois", None), (2, 1), 930,
                  [(75, "Alexis Zmijak", 1, 0, 12850), (90, "Nicolas Bruneel", 2, 0, 12850)], disagreement=True)
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES ('team','opta','1yrczgyi4wd5eis94u3coeh3o',12850,true)""")
        for kind, native, owner in (("match", "2405992a", 734496), ("team", "e0be2f05", 12850),
                                    ("team", "1c5a1dd7", 12929)):
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                      VALUES (%s,'fbref',%s,%s,true)""", (kind, native, owner))
            self.x("""INSERT INTO ops.identity_baseline_keys
                      VALUES (%s,'fbref',%s,%s,true,false,false)""", (kind, native, owner))

    def counts(self, *args, status="ok"):
        options = "-c%20role%3Dvega_calc"
        if "--dry-run" in args:
            options += "%20-c%20default_transaction_read_only%3Don"
        run = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "refresh-archive-goal-counts", *args],
                             env=dict(os.environ, V2_DATABASE_URL="", V2_CALC_DATABASE_URL=DSN+"?options="+options),
                             capture_output=True, timeout=30, text=True)
        self.assertNotIn(DSN, run.stdout+run.stderr)
        self.assertEqual(run.returncode, int(status != "ok"), run.stderr[-250:])
        report = json.loads(run.stdout)
        self.assertEqual(report["status"], status)
        return report

    def test_score_repair_can_publish_the_same_goal_totals_without_a_whole_archive_pass(self):
        self.venissieux()
        self.cassel()
        self.assertEqual(self.public(2022)[2], (2, 1, 2))
        repair = self.cli("--dry-run")
        self.assertEqual(self.cli("--at-most", "1", "--plan-sha256", repair["plan_sha256"])["updated"], 1)
        unchanged = self.images()
        rows = "SELECT season_id, xmin::text, to_jsonb(s) FROM agg.archive_seasons s ORDER BY 1"
        before = self.x(rows).fetchall()
        self.assertEqual([k for k, *_ in before], [2021, 2022])
        one = ("--season", "2022")
        preview = self.counts(*one, "--dry-run")
        self.assertEqual((preview["changes"], preview["updated"], preview["season"]), (1, 0, 2022))
        self.assertEqual((preview["before"]["goal_events"], preview["after"]["goal_events"]), (2, 3))
        self.assertEqual((preview["before"]["score_disagreements"], preview["after"]["score_disagreements"]), (2, 0))
        self.assertEqual(self.x(rows).fetchall(), before)
        request = (*one, "--at-most", "1", "--plan-sha256", preview["plan_sha256"])
        self.assertEqual(self.counts(*request)["updated"], 1)
        after = self.x(rows).fetchall()
        self.assertEqual(after[0], before[0])
        self.assertEqual({k for k, v in after[1][2].items() if v != before[1][2][k]}, {"goal_events", "score_disagreements"})
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            self.assertEqual(self.x("""SELECT events,matches,score_disagreements FROM api.archive_goal_seasons
                                       WHERE season_id=2022""").fetchone(), (3, 1, 0))
        self.counts(*request, status="plan_changed")
        stable = self.counts(*one, "--dry-run")
        self.assertEqual((stable["changes"], stable["updated"]), (0, 0))
        self.assertEqual(self.counts(*one, "--at-most", "1", "--plan-sha256", stable["plan_sha256"])["updated"], 0)
        self.assertEqual(self.images(), unchanged)
        # Compare every field and the row versions against the actual nightly publication.
        self.assertEqual(self.x("SELECT agg.refresh_archive_seasons()").fetchone()[0], 0)
        self.assertEqual(self.x(rows).fetchall(), after)

    def test_scoped_counts_prune_other_seasons_without_spilling_or_changing_the_index(self):
        # Plans and original row versions cannot be observed through the CLI.
        from vega.panna.archive_goal_counts import COUNTS

        self.venissieux()
        self.cassel()
        self.public(2022)
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_calc")
            self.x("SET LOCAL work_mem='4MB'")
            prior = "SELECT season_id,xmin::text FROM agg.archive_seasons ORDER BY 1"
            saved = self.x(prior).fetchall()
            difference = f"""WITH expected AS (
                SELECT goal_competitions,goal_matches,goal_events,score_disagreements,latest_goal_match
                FROM agg.archive_seasons WHERE season_id=%(season)s
            ), got AS ({COUNTS})
            (TABLE got EXCEPT ALL TABLE expected) UNION ALL (TABLE expected EXCEPT ALL TABLE got)"""
            for year in (2021, 2022):
                args = {"season": year}
                self.assertEqual(self.x(difference, args).fetchall(), [])
                root = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+COUNTS, args).fetchone()[0][0]["Plan"]
                self.assertEqual(root["Temp Written Blocks"], 0)
                pending = [root]
                seen = set()
                while pending:
                    node = pending.pop()
                    pending.extend(node.get("Plans", ()))
                    name = node.get("Relation Name", "")
                    if name.startswith("match_events") and node["Actual Loops"]:
                        seen.add(name)
                self.assertEqual(len(seen), 1)
                self.assertIn(str(year), seen.pop())
            self.assertEqual(self.x(prior).fetchall(), saved)

    def test_counter_publication_requires_a_repaired_season_and_its_current_revision(self):
        self.cassel()
        self.public(2022)
        self.apply(1)
        one = ("--season", "2022")
        plan = self.counts(*one, "--dry-run")["plan_sha256"]
        apply = ("--at-most", "1", "--plan-sha256", plan)
        self.x("""UPDATE ops.resource_versions SET version=version+1
                  WHERE resource_kind='archive_season' AND resource_id=2022""")
        self.counts(*one, *apply, status="plan_changed")
        self.x("DELETE FROM ops.resource_versions WHERE resource_kind='archive_season' AND resource_id=2022")
        self.counts(*one, "--dry-run", status="unavailable")
        self.counts(*one, *apply, status="unavailable")

    def test_counter_publication_never_races_an_archive_writer(self):
        self.cassel()
        self.public(2022)
        self.apply(1)
        one = ("--season", "2022")
        preview = self.counts(*one, "--dry-run")
        with self.db.transaction():
            self.x("SELECT pg_advisory_xact_lock(hashtext('vega.archives.apply'))")
            self.assertEqual(preview, self.counts(*one, "--dry-run"))
            self.counts(*one, "--at-most", "1", "--plan-sha256", preview["plan_sha256"], status="locked")
        self.assertEqual(preview, self.counts(*one, "--dry-run"))

    def test_archive_goal_counts_refuse_broad_requests_races_and_unknown_seasons(self):
        self.cassel()
        self.public(2022)
        self.apply(1)
        one = ("--season", "2022")
        plan = self.counts(*one, "--dry-run")["plan_sha256"]
        apply = ("--at-most", "1", "--plan-sha256", plan)
        for invalid in [("--dry-run",), (*one,), (*one, "--dry-run", *apply), (*one, *apply, *one),
                        (*one, "--at-most", "2", "--plan-sha256", plan), (*one, "--dry-run", "--force")]:
            self.counts(*invalid, status="invalid_scope")
        self.counts("--season", "2032", "--dry-run", status="unavailable")
        with self.db.transaction():
            self.x("SELECT pg_advisory_xact_lock(92003,0)")
            self.counts(*one, *apply, status="locked")
        self.x("UPDATE core.match_events SET score_disagreement=true WHERE season_id=2022 AND seq=1")
        self.counts(*one, *apply, status="plan_changed")
        self.assertEqual(self.x("SELECT goal_events,score_disagreements FROM agg.archive_seasons WHERE season_id=2022").fetchone(),
                         (2, 2))

    def test_restore_one_equaliser_and_the_full_clock_with_original_owners_and_a_receipt(self):
        self.cassel()
        self.assertEqual(self.public(2022)[2], (2, 1, 2))
        original = self.images()[CASSEL]["events"]
        keys = "SELECT to_jsonb(p),xmin::text FROM core.provider_ids p ORDER BY entity_type,provider,provider_key"
        before = self.x(keys).fetchall()
        self.apply(1)
        self.assertEqual(self.public(2022), (
            (2, 1, None, None, None, None, None, None, 3),
            [("75", "Alexis Zmijak", "Pays de Cassel", 1, 0, None),
             ("89", "Lucas Depeaux", "CS Chaumontois", 1, 1, None),
             ("90+3", "Nicolas Bruneel", "Pays de Cassel", 2, 1, None)], (3, 1, 0)))
        self.assertEqual(self.x(keys).fetchall(), before)
        events = self.images()[CASSEL]["events"]
        self.assertEqual(events[0], original[0] | dict(score_disagreement=None, is_penalty=True))
        self.assertEqual(events[2], original[1] | dict(seq=2, minute_added=3, source_minute="90+3",
                                                     score_away=1, score_disagreement=None))
        self.assertIsNone(events[1]["player_id"])
        self.assertEqual(events[1]["minute"], 89)
        self.assertIsNone(events[1]["minute_added"])
        self.assertIsNone(events[1]["is_penalty"])
        self.assertIsNone(events[1]["period"])

    def test_goal_gap_never_borrows_a_name_or_overrides_an_ownership_hold(self):
        self.cassel()
        preview = self.cli("--dry-run")
        self.assertEqual(preview["matches"], 1)
        self.cli("--at-most", "1", status="invalid_scope")
        self.cli("--dry-run", "--season", "2022", status="invalid_scope")
        self.cli("--at-most", "2", "--plan-sha256", preview["plan_sha256"], status="invalid_scope")
        for mutation in (
            "DELETE FROM ops.identity_baseline_keys WHERE entity_type='match'",
            "UPDATE ops.identity_baseline_keys SET withheld=true WHERE entity_id=12929",
            "UPDATE core.provider_ids SET is_current=false WHERE provider='fbref' AND entity_id=12850",
            "UPDATE core.provider_ids SET provider_key='different' WHERE provider='fbref' AND entity_type='match'",
            "UPDATE core.provider_ids SET is_current=false WHERE provider='opta'",
            """INSERT INTO ops.identity_corrections(entity_type,provider,provider_key,entity_id,is_current,actor)
               VALUES ('match','fbref','2405992a',734496,false,'test')""",
            """INSERT INTO ops.identity_corrections(entity_type,provider,provider_key,entity_id,is_current,actor)
               VALUES ('team','fbref','1c5a1dd7',12929,false,'test')""",
            """INSERT INTO ops.native_identity_additions(entity_type,provider,provider_key,entity_id,batch)
               VALUES ('match','fbref','2405992a',734497,gen_random_uuid())""",
            """INSERT INTO ops.opta_goal_figures(season_id,match_id,player_id,team_id,goals,own_goals)
               VALUES (2022,734496,123,12929,0,1)""",
            """INSERT INTO core.match_goal_reports(season_id,match_id,source_url,adjustments,proof)
               VALUES (2022,734496,'https://example.test/fixture','{"1":1}',decode(repeat('00',32),'hex'))""",
            """INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
               VALUES ('match','opta','unverified',734496,false)""",
            "UPDATE core.matches SET home_team_id=away_team_id,away_team_id=home_team_id",
            "UPDATE core.matches SET computed_extra_time=ARRAY[1,1,2,1]::smallint[]",
            "UPDATE core.matches SET revision=revision+1",
            "UPDATE core.matches SET match_date=match_date+1",
            "UPDATE core.match_events SET is_penalty=false WHERE seq=0",
            "UPDATE core.match_events SET player_name='Other' WHERE seq=1",
            "UPDATE core.match_events SET period='second_half' WHERE seq=1",
            "UPDATE core.match_events SET team_id=12929 WHERE seq=1",
            "UPDATE core.match_events SET source_minute='90+1' WHERE seq=1",
            "DELETE FROM core.match_events WHERE seq=1",
        ):
            with self.subTest(mutation=mutation), self.db.transaction(force_rollback=True):
                from vega.panna.archive_goal_gaps import repair
                self.x(mutation)
                original = self.images()
                self.x("SET LOCAL ROLE vega_collect")
                report = repair(self.db, at_most=1, plan_sha256=preview["plan_sha256"])
                self.assertEqual((report["status"], report["matches"]), ("plan_changed", 0))
                self.assertEqual(self.images(), original)
        self.x("UPDATE core.provider_ids SET is_current=is_current WHERE provider='fbref' AND entity_type='match'")
        self.cli("--at-most", "1", "--plan-sha256", preview["plan_sha256"], status="plan_changed")
        self.assertEqual(self.x("SELECT count(*) FROM ops.archive_plans").fetchone()[0], 0)

    def test_a_linked_sheet_and_its_displaced_copy_cannot_be_rebuilt_by_ordinal(self):
        self.cassel()
        edition = dict(id="g:fra-coupe-de-france", name="Coupe de France", country="France")
        raw = dict(key=CASSEL, team1="Pays de Cassel", team2="CS Chaumontois", date="2022-10-29",
                   country="France", competitionId=edition["id"], competition=edition["name"],
                   dateNote=False, score=[2, 1], source=None, round="Unverified", goals=[])
        for i, (clock, name) in enumerate((("75", "Alexis Zmijak"), ("90", "Nicolas Bruneel"))):
            raw["goals"].append(dict(date=raw["date"], player=name, minute=clock,
                                     team=raw["team1"], score=[i+1, 0], scoreDisagreement=True, side="home",
                                     match="Pays de Cassel vs. CS Chaumontois 2:1", sourceSeason="2022-2023",
                                     sourceFile="fra-coupe-de-france.csv.gz", sourceRow=5445+i))
        moved = raw | dict(key=CASSEL+"1", team1="US Pays de Cassel")
        initial = self.images()
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            data = dict(competitions=[edition], matches=[raw, moved])
            report = archives._season(self.db, "2022/2023", data, archives.provider_of, {}, {}, write=True)
            self.assertIsNone(report["refused"])
            self.assertEqual([m["class"] for m in report["matches"]], ["held", "held"])
        self.assertIn(CASSEL, archives.twin_keep())
        self.assertEqual(self.x("SELECT count(*) FROM core.rounds").fetchone()[0], 0)
        self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone()[0], 2)
        self.assertEqual(self.images(), initial)

    def test_missing_linked_match_never_returns_from_a_tombstone_or_changed_source(self):
        country = "France"
        edition = dict(id="g:fra-coupe-de-france", name="Coupe de France", country=country)
        game = dict(key=CASSEL, team1="Pays de Cassel", team2="CS Chaumontois", date="2022-10-29",
                    country=country, competitionId=edition["id"], competition=edition["name"],
                    dateNote=False, score=[2, 1], source=None, round="", notes=[], goals=[])
        for i, (clock, name) in enumerate((("75", "Alexis Zmijak"), ("90", "Nicolas Bruneel"))):
            game["goals"].append(dict(date=game["date"], player=name, minute=clock,
                                      team=game["team1"], score=[i+1, 0], scoreDisagreement=True, side="home",
                                      match="Pays de Cassel vs. CS Chaumontois 2:1", sourceSeason="2022-2023",
                                      sourceFile="fra-coupe-de-france.csv.gz", sourceRow=5445+i))
        for case in ("changed", "moved", "removed", "existing edition", "fresh"):
            with self.subTest(case=case), self.db.transaction(force_rollback=True):
                source = dict(competitions=[edition], matches=[game])
                if case == "changed":
                    source["matches"] = [game | dict(team2="Replacement", round="New round")]
                if case == "moved":
                    source["matches"] = [game | dict(key=CASSEL+"1", date="2022-10-30",
                                                     goals=[g | dict(sourceRow=6000+i, date="2022-10-30")
                                                            for i, g in enumerate(game["goals"])])]
                if case == "removed":
                    self.x("""INSERT INTO ops.archive_removals (kind,id,season_id,archive_key,plan_sha256)
                              VALUES ('match',734496,2022,%s,repeat('e',64))""", (CASSEL,))
                if case == "existing edition":
                    self.cassel()
                    self.x("DELETE FROM core.provider_ids WHERE entity_type='match'")
                    self.x("DELETE FROM core.matches WHERE id=734496")
                self.x("SET LOCAL ROLE vega_collect")
                result = archives._season(self.db, "2022/2023", source, archives.provider_of, {}, {}, True)
                self.assertIsNone(result["refused"])
                self.assertEqual(self.x("SELECT count(*) FROM core.rounds").fetchone()[0], 0)
                if case == "fresh":
                    self.assertEqual(result["matches"][0]["class"], "new")
                    self.assertEqual(len(self.images()[CASSEL]["events"]), 2)
                else:
                    self.assertEqual(result["matches"][0]["class"], "held")
                    self.assertFalse(self.images())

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
                self.x("SET LOCAL ROLE vega_collect")
                result = repair(self.db, dry_run=False, at_most=1, plan_sha256=plan["plan_sha256"])
                self.assertEqual(result["status"], "plan_changed")
                self.assertEqual(self.images(), before)
        self.x("UPDATE core.match_events SET updated_at=updated_at+interval '1 second' WHERE seq=0")
        self.cli("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual(self.x("SELECT count(*) FROM ops.archive_plans").fetchone()[0], 0)

    def test_enriched_or_previously_computed_fixture_never_appears_in_a_new_plan(self):
        self.venissieux()
        for change in (
            "computed_extra_time=ARRAY[2,2,2,2]::smallint[]",
            "computed_shootout=ARRAY[5,4]::smallint[]",
            "leg=2",
            "kickoff_at=now()",
            "first_finished_at=now()",
            "match_number=10",
            "attendance=400",
            "has_playoff=true",
            "group_name='C'",
        ):
            with self.subTest(change=change):
                self.x("UPDATE core.matches SET " + change)
                before = self.images()
                report = self.cli("--dry-run")
                self.assertEqual(before, self.images())
                self.x("UPDATE core.matches SET " + change.split("=")[0] + "=NULL")
                self.assertEqual((report["matches"], report["held"]), (0, {"fixture": 1}))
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

    def test_accumulating_copies_and_late_daley_are_not_extra_goals(self):
        self.venissieux()
        self.seed(545741, 1, 1997, 2984, "r:engsoccerdata/turkey/all/1997:301", "engsoccerdata/turkey/all/1997",
                  "Turquie", "1998-05-10", (4794, "Bursaspor", "Bursaspor", None),
                  (757, "Trabzonspor", "Trabzonspor Kulübü", None), (1, 2), 215,
                  [(11, "Ünal Karaman", 0, 1, 757), (11, "Ünal Karaman", 0, 2, 757),
                   (39, "Ilian Iliev", 1, 2, 4794), (39, "Ilian Iliev", 2, 2, 4794),
                   (63, "Ogün Temizkanoğlu", 2, 3, 757), (63, "Ogün Temizkanoğlu", 2, 4, 757)], disagreement=True)
        self.seed(664244, 1, 2012, 4917, MOLDE, "g:nor-eliteserien", "Norvège", "2012-10-07",
                  (553, "Molde FK", "Molde FK", None), (11813, "Sandnes Ulf", "Sandnes Ulf", None), (3, 2), 6378,
                  [(3, "Mattias Moström", 1, 0, 553), (23, "Jo Inge Berget", 2, 0, 553),
                   (23, "Jo Inge Berget", 3, 0, 553), (84, "Tommy Høiland", 3, 1, 11813),
                   (85, "Anel Rashkaj", 3, 2, 11813), (86, "Vegard Forren", 4, 2, 553)], disagreement=True)
        self.seed(522224, 1, 1991, 2857, "r:soccerdata/1991-92/eng.1:40", "soccerdata/1991-92/eng.1",
                  "Angleterre", "1991-08-28", (5203, "West Ham United", "West Ham United FC", None),
                  (863, "Aston Villa", "Aston Villa FC", None), (3, 1), 4861,
                  [(50, "Tony Daley", 0, 1, 863), (66, "Mike Small", 1, 1, 5203), (68, "Leroy Rosenior", 2, 1, 5203),
                   (87, "Kenny Brown", 3, 1, 5203), (90, "Tony Daley", 3, 2, 863)], disagreement=True)
        for sid, events in ((1991, 5), (1997, 6), (2012, 6)):
            self.assertEqual(self.public(sid)[2], (events, 1, events))
        preview = self.cli("--dry-run")
        self.assertEqual((preview["matches"], preview["copies"]), (4, 7))
        self.cli("--at-most", "3", "--plan-sha256", preview["plan_sha256"], status="plan_changed")
        self.apply(4)
        for sid, clocks, scores in (
            (1991, ["50", "66", "68", "87"], [(0, 1), (1, 1), (2, 1), (3, 1)]),
            (1997, ["11", "39", "63"], [(0, 1), (1, 1), (1, 2)]),
            (2012, ["3", "23", "84", "85", "86"], [(1, 0), (2, 0), (2, 1), (2, 2), (3, 2)]),
        ):
            header, events, counts = self.public(sid)
            self.assertEqual((header[:2], header[-1]), (scores[-1], len(scores)))
            self.assertEqual([e[0] for e in events], clocks)
            self.assertEqual([e[3:5] for e in events], scores)
            self.assertEqual(counts, (len(scores), 1, 0))
        self.assertNotIn("g:esp-copa-del-rey:2021-12-01:1448", archives.twin_keep())

    def test_fresh_archives_keep_both_cup_games_without_reopening_a_reviewed_result(self):
        berlin, cologne = "Tasmania 1900 Berlin", "1. FC Köln"
        replay, draw = "g:dfb-pokal:1966-02-19:309", "g:dfb-pokal:1966-01-22:287"
        season = "1965-1966"
        # Preserve both original CSV line numbers and the two public group
        # ordinals. The builder orders groups by date, not by line number.
        def prefix(first, count, date):
            return [(season, date, f"Club {i} vs. Another 1:0", "Other", f"Club {i}", "3", 1, 0)
                    for i in range(first, first + count)]

        january = f"{cologne} vs. {berlin} 1:1 n.V."
        february = f"{berlin} vs. {cologne} 1:2"
        rows = [*prefix(0, 269, "1965-08-01"),
                (season, "1966-01-22", january, "Heinz Hornig", cologne, "69", 1, 0),
                (season, "1966-01-22", january, "Klaus Konieczka", berlin, "87", 1, 1),
                *prefix(269, 18, "1965-08-02"), *prefix(287, 18, "1966-01-29"),
                (season, "1966-02-19", february, "Hannes Löhr", cologne, "29", 0, 1),
                (season, "1966-02-19", february, "Hannes Löhr", cologne, "78", 0, 2),
                *prefix(305, 3, "1966-02-01")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            source = make_sources(path / "actual", {"dfb-pokal": rows})
            changed = list(rows)
            changed[-4] = (*rows[-4][:5], "80", 0, 2)
            drift = make_sources(path / "changed", {"dfb-pokal": changed})
            shifted = make_sources(path / "shifted", {"dfb-pokal": rows[:-1]})

            def load(folder, *flags):
                run = subprocess.run([sys.executable, "-m", "vega.archives", "--sources", str(folder),
                                      "--seasons", "1965/1966", *flags], capture_output=True, text=True, timeout=90,
                                     env=dict(os.environ, V2_DATABASE_URL=DSN, PGOPTIONS="-c role=vega_collect"))
                self.assertNotIn(DSN, run.stdout+run.stderr)
                self.assertEqual(run.returncode, 0, run.stderr[-250:])

            def preview(folder):
                plan = path / "plan.json"
                load(folder, "--plan", str(plan))
                result = json.loads(plan.read_bytes())["seasons"]["1965/1966"]
                self.assertIsNone(result["refused"])
                return {m["key"]: m for m in result["matches"]}

            self.assertEqual(preview(drift)[replay]["held"], "reviewed_goal_sequence")
            shifted_key = replay.rsplit(":", 1)[0] + ":308"
            self.assertEqual(preview(shifted)[shifted_key]["class"], "held")
            correct = preview(source)
            self.assertEqual((correct[draw]["class"], correct[replay]["class"]), ("new", "new"))
            self.assertEqual(correct[replay]["after"]["row"]["home_score"], "0")
            load(source, "--fresh")
            actual = self.images()
            self.assertEqual(len(actual), 310)
            for key, scores in ((draw, (1, 1, 1, 1, 1, 1)), (replay, (0, 2, None, None, None, None))):
                m = actual[key]["match"]
                self.assertEqual(tuple(m[f] for f in ("home_score","away_score","home_score_90","away_score_90",
                                                        "home_score_et","away_score_et")), scores)
            self.assertEqual([(g["player_name"], g["source_minute"], g["score_home"], g["score_away"],
                               g["score_disagreement"]) for g in actual[replay]["events"]],
                             [("Hannes Löhr","29",0,1,None), ("Hannes Löhr","78",0,2,None)])
            for folder in (source, drift):
                self.assertEqual(preview(folder)[replay]["held"], "reviewed_goal_sequence")
            self.assertEqual(actual, self.images())

    def test_retired_editions_and_club_keys_cannot_be_recreated_by_an_empty_import(self):
        edition, match = self.french_source()
        def replay():
            with self.db.transaction():
                self.x("SET LOCAL ROLE vega_collect")
                return archives._season(self.db, "2021/2022", {"matches": [match], "competitions": [edition]},
                                        archives.provider_of, {}, {}, True)
        with self.subTest(case="edition"), self.db.transaction(force_rollback=True):
            self.x("""INSERT INTO ops.archive_removals (kind,id,season_id,archive_key,plan_sha256)
                      VALUES ('edition',6597,2021,%s,repeat('b',64))""", (edition["id"],))
            self.assertIsNotNone(replay()["refused"])
            self.assertEqual(self.x("SELECT count(*) FROM core.competitions").fetchone()[0], 0)
            self.assertEqual(self.x("SELECT count(*) FROM core.competition_seasons").fetchone()[0], 0)
        alias = "archive:france:"+archives.normalize(match["team1"])
        for case in (
            """INSERT INTO ops.identity_baseline_keys VALUES ('team','vega',%s,12654,true,false,false)""",
            """INSERT INTO ops.identity_corrections(entity_type,provider,provider_key,actor)
               VALUES ('team','vega',%s,'test removal')""",
            """INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,status,reason)
               VALUES ('team','vega',%s,'original','ignored','ambiguous')""",
            """INSERT INTO ops.native_identity_conflicts(entity_type,provider,provider_key,batch,proposal)
               VALUES ('team','vega',%s,gen_random_uuid(),'{}')""",
            """INSERT INTO ops.native_identity_additions(entity_type,provider,provider_key,entity_id,batch,retired_at)
               VALUES ('team','vega',%s,12654,gen_random_uuid(),now())""",
        ):
            with self.subTest(case=case), self.db.transaction(force_rollback=True):
                self.x(case, (alias,))
                self.assertEqual(replay()["matches"][0]["class"], "held")
                self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone()[0], 0)
                self.assertEqual(self.images(), {})

    def test_moved_goal_group_cannot_create_a_second_match_or_round(self):
        edition, match = self.french_source()
        other = match | dict(key=VEN+"0", round="New round", team1=match["team2"], team2=match["team1"])
        attached = match | dict(key="r:third-party:8", team1="Vénissieux", team2="Moulins Yzeure")
        redated = match | dict(key=VEN+"5", date="2021-11-28",
                               goals=[g | dict(date="2021-11-28", sourceRow=5100+i)
                                      for i, g in enumerate(match["goals"])])
        for shifted in (other, attached, redated):
            with self.subTest(key=shifted["key"]), self.db.transaction(force_rollback=True):
                self.x("SET LOCAL ROLE vega_collect")
                result = archives._season(self.db, "2021/2022", {"matches": [match, shifted], "competitions": [edition]},
                                          archives.provider_of, {}, {}, True)
                self.assertEqual({e["key"]: e["class"] for e in result["matches"]},
                                 {VEN: "new", shifted["key"]: "held"})
                self.assertEqual(list(self.images()), [VEN])
                self.assertEqual(self.x("SELECT count(*) FROM core.rounds").fetchone()[0], 0)
                self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone()[0], 2)

    def french_source(self):
        home, away = "Vénissieux FC", "Moulins Yzeure Foot"
        edition = dict(id="g:fra-coupe-de-france", name="Coupe de France", country="France")
        match = dict(key=VEN, competitionId=edition["id"], competition=edition["name"], country=edition["country"],
                     date="2021-11-27", dateNote=False, round="", team1=home, team2=away, score=[2, 2],
                     notes=["tirs au but"], source=None, goals=[])
        for i, score in enumerate(([0, 1], [0, 2], [1, 2], [2, 2])):
            match["goals"].append(dict(date=match["date"], player="Maxime Pélican" if i < 2 else "Bilel Guechi",
                                       team=away if i < 2 else home, minute="3" if i < 2 else "75", score=score,
                                       match=f"{home} vs. {away} 4:3 i.E.", sourceSeason="2021-2022",
                                       sourceFile="fra-coupe-de-france.csv.gz", sourceRow=5049+i,
                                       side="away" if i < 2 else "home"))
        return edition, match

    def test_seed_only_the_exact_source_and_never_resurrect_a_removed_sheet(self):
        edition, match = self.french_source()
        home, away = match["team1"], match["team2"]
        raw = json.dumps(match)

        def replay(game, label="2021/2022", write=False):
            with self.db.transaction():
                self.x("SET LOCAL ROLE vega_collect")
                data = {"matches": [game], "competitions": [edition]}
                return archives._season(self.db, label, data, archives.provider_of, {}, {}, write)

        for other in (match | dict(date="2021-12-01"), match | dict(team2=home), match | dict(goals=match["goals"][:2]),
                      match | dict(goals=[match["goals"][0] | dict(sourceRow=900), *match["goals"][1:]])):
            self.assertEqual(replay(other)["matches"][0]["class"], "held")
        self.assertEqual(replay(match, "2022/2023")["matches"][0]["class"], "held")
        with self.db.transaction(force_rollback=True):
            self.x("""INSERT INTO ops.archive_removals (kind,id,season_id,archive_key,plan_sha256)
                      VALUES ('match',732869,2021,%s,repeat('a',64))""", (VEN,))
            self.assertEqual(replay(match)["matches"][0]["class"], "held")
        with self.db.transaction(force_rollback=True):
            self.x("INSERT INTO core.teams(id,name) VALUES (10,%s),(11,%s)", (home, away))
            for name, owner in ((home, 10), (away, 11)):
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                          VALUES ('team','vega',%s,%s)""", ("archive:france:"+archives.normalize(name), owner))
            self.assertEqual(replay(match)["matches"][0]["class"], "new")
            self.x("UPDATE core.teams SET name='Other' WHERE id=11")
            self.assertEqual(replay(match)["matches"][0]["class"], "held")
            self.x("UPDATE core.teams SET name=%s WHERE id=11", (away,))
            self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND entity_id=11")
            self.assertEqual(replay(match)["matches"][0]["class"], "held")
        self.assertEqual(replay(match)["matches"][0]["class"], "new")
        self.assertTrue(replay(match, write=True)["wrote"])
        self.assertEqual(self.public(2021), (
            (1, 1, 1, 1, None, None, 4, 3, 2),
            [("3", "Maxime Pélican", away, 0, 1, None),
             ("75", "Bilel Guechi", home, 1, 1, None)], (2, 1, 0)))
        before = self.images()
        self.assertFalse(replay(match, write=True)["wrote"])
        self.assertEqual(self.images(), before)
        self.assertEqual(json.dumps(match), raw)

    def test_the_berlin_replay_has_two_away_goals_not_the_draws_home_goal(self):
        key = "g:dfb-pokal:1966-02-19:309"
        self.seed(398637, 1, 1965, 2446, key, "g:dfb-pokal", "Allemagne", "1966-02-19",
                  (6889, "Tasmania 1900 Berlin", "Tasmania 1900 Berlin", None),
                  (545, "1. FC Köln", "1. FC Köln", None), (1, 2), 1464,
                  [(29, "Hannes Löhr", 0, 1, 545), (78, "Hannes Löhr", 0, 2, 545)], disagreement=True)
        self.mode = HEADERS
        self.assertEqual(self.public(1965)[2], (2, 1, 2))
        self.assertEqual(self.cli("--dry-run")["matches"], 1)
        self.x("UPDATE core.matches SET match_date='1966-01-22' WHERE id=398637")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.x("UPDATE core.matches SET match_date='1966-02-19' WHERE id=398637")
        self.apply(1)
        self.assertEqual(self.public(1965), (
            (0, 2, None, None, None, None, None, None, 2),
            [("29", "Hannes Löhr", "1. FC Köln", 0, 1, None),
             ("78", "Hannes Löhr", "1. FC Köln", 0, 2, None)],
            (2, 1, 0)))
        self.assertIn(key, archives.twin_keep())

    def test_german_headers_preserve_all_fourteen_distinct_goals(self):
        self.seed(450086, 1, 1976, 2618, "g:dfb-pokal:1976-08-08:340", "g:dfb-pokal", "Allemagne", "1976-08-08",
                  (7589, "TV Unterboihingen", "TV Unterboihingen", None), (7625, "SG Dielheim", "SG Dielheim", None),
                  (8, 0), 4959, [(3, "Bubi Röcker", 1, 0, 7589), (10, "Bruno Großmann", 2, 0, 7589),
                                 (22, "Bruno Großmann", 3, 0, 7589), (36, "H. Großmann", 4, 0, 7589),
                                 (50, "H. Großmann", 5, 0, 7589), (52, "F.-R. Gramlich", 5, 1, 7625),
                                 (66, "Theo Stetter", 6, 1, 7589), (68, "Striegel", 7, 1, 7589),
                                 (80, "H. Großmann", 8, 1, 7589), (88, "Haberkorn", 8, 2, 7625)], disagreement=True)
        self.seed(455038, 1, 1977, 2636, "g:dfb-pokal:1977-08-10:355", "g:dfb-pokal", "Allemagne", "1977-08-10",
                  (7678, "Alemannia Plaidt", "Alemannia Plaidt", None),
                  (7686, "Lichterfelder SU", "Lichterfelder SU", None), (2, 1), 4892,
                  [(25, "D. Gilke", 0, 1, 7686), (43, "Ottmar Schmitz", 1, 1, 7678),
                   (55, "Günter Kleemann", 2, 1, 7678), (77, "Peter Kemp", 3, 1, 7678)], disagreement=True)
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.mode = HEADERS
        before = self.images()
        self.assertEqual(self.public(1976)[2], (10, 1, 10))
        self.assertEqual(self.public(1977)[2], (4, 1, 4))
        self.apply(2)
        for key, image in self.images().items():
            self.assertEqual(image["events"], [e | {"score_disagreement": None} for e in before[key]["events"]])
        for sid, score in ((1976, (8, 2)), (1977, (3, 1))):
            header, events, counts = self.public(sid)
            self.assertEqual(header[:2], score)
            self.assertEqual(events[-1][3:5], score)
            self.assertEqual(counts, (sum(score), 1, 0))
