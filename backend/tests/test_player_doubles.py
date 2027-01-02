"""A player stored under two records becomes one at night (docs/audits/2026-12-28/FAILURE_MODES_PLAYER_TWO_RECORDS.md, PD-1 to PD-11).

A disposable PostgreSQL 18, the collector's and the calculator's own roles, and the night's own command."""

from datetime import date, timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import test_club_doubles as clubs  # noqa: E402

TODAY = date.today()


class Base(clubs.Base):
    """Amiens in its league, told by PitchAPI, and in the cup, told by Opta."""

    def setUp(self):
        super().setUp()
        self.league_, self.cup = self.league("Championnat", 2026), self.league("Coupe", 2026)
        self.home, self.away = self.club("Amiens"), self.club("Pau")
        self.told = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=20), (1, 0), "pitchapi")
        self.tie = self.match(self.cup, self.home, self.away, TODAY - timedelta(days=5), (2, 0), "opta")
        self.stays, self.gone = self.player("Ilan Daf", "pitchapi"), self.player("I. Daf", "opta")
        self.plays(self.told, self.stays, 20)
        self.plays(self.tie, self.gone, 20)

    def player(self, name, provider, born=None):
        found = self.one("INSERT INTO core.players(name, birth_date) VALUES (%s, %s) RETURNING id", name, born)
        self.key("player", provider, found)
        return found

    def plays(self, match, player, shirt, club=None, minutes=90):
        season = self.one("SELECT season_id FROM core.matches WHERE id = %s", match)
        self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number) VALUES (%s, %s, %s, %s, true, %s)", season, match, club or self.home, player, shirt)
        self.x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, touches) VALUES (%s, %s, %s, %s, %s, 1, 40)", season, match, club or self.home, player, minutes)

    def settle(self, dry_run=False, **options):
        from vega.panna.player_doubles import settle_player_doubles
        with self.roles() as calc:
            return settle_player_doubles(self.db, calc, dry_run=dry_run, **options)

    def merged(self):
        return dict(self.x("SELECT id, merged_into FROM core.players WHERE merged_into IS NOT NULL").fetchall())

    def assertLeft(self, unsure=0):
        done = self.settle()
        self.assertEqual((done["found"], done["joined"], len(done["unsure"]), self.merged()), (0, 0, unsure, {}), done)


class Proof(Base):
    def test_only_the_affected_matches_and_the_players_earlier_season_refresh(self):
        from vega import calculator

        old = self.league("Earlier", 2021)
        action, advanced, event, shot, untouched = matches = [
            self.match(old, self.home, self.away, date(2021, 4, day), (1, 0), "opta") for day in range(1, 6)
        ]
        self.x("""INSERT INTO core.match_actions(season_id, match_id, player_id, ordinal)
                  VALUES (2021,%s,%s,0),(2021,%s,%s,1)""", action, self.gone, action, self.gone)
        self.x("""INSERT INTO core.player_match_advanced(season_id, match_id, team_id, player_id, minutes_played)
                  VALUES (2021,%s,%s,%s,90)""", advanced, self.home, self.gone)
        self.x("""INSERT INTO core.match_events(season_id, match_id, team_id, related_player_id, seq)
                  VALUES (2021,%s,%s,%s,1)""", event, self.home, self.gone)
        self.x("""INSERT INTO core.shots(season_id, match_id, team_id, keeper_id, shot_no)
                  VALUES (2021,%s,%s,%s,1)""", shot, self.away, self.gone)
        self.x("INSERT INTO ops.resource_versions(resource_kind, resource_id) SELECT 'match', unnest(%s::int[])", matches)
        versions = """SELECT resource_id, version FROM ops.resource_versions
                      WHERE resource_kind='match' AND resource_id=ANY(%s)"""
        for dry, joined in ((True, 0), (False, 1), (False, 0)):
            self.assertEqual(self.settle(dry_run=dry)["joined"], joined)
            self.assertEqual(dict(self.x(versions, matches)), {m: 1 if dry or m == untouched else 2 for m in matches})
        self.assertEqual(self.x("""SELECT scope_kind, player_id, team_id FROM ops.dirty_scopes
                                   WHERE competition_season_id=%s""", old).fetchall(), [("player_season", self.stays, self.home)])
        with self.roles() as calc:
            calculator.process_dirty(calc)
        self.assertEqual(self.x("""SELECT player_id,team_id,minutes FROM agg.player_season_stats
                                   WHERE competition_season_id=%s""", old).fetchall(), [(self.stays, self.home, 90)])

    def test_pd1_one_number_in_one_club_and_season(self):
        done = self.settle()
        self.assertEqual((done["found"], done["joined"], done["held"], done["unsure"]), (1, 1, [], []), done)
        self.assertEqual(done["pairs"], [{"gone": self.gone, "stays": self.stays, "was": "I. Daf", "is": "Ilan Daf"}])
        self.assertEqual(self.merged(), {self.gone: self.stays})
        self.assertEqual(sorted(m for (m,) in self.x("SELECT match_id FROM core.player_match_stats WHERE player_id = %s", self.stays)), sorted((self.told, self.tie)))

    def test_calendar_player_merge_keeps_published_rank_and_records_the_lost_rank(self):
        self.x("""INSERT INTO agg.league_rounds(competition_season_id,round_key,season_id,label,window_start,window_end,
                         matches,played,excused,last_match_at,status,closed_at)
                  VALUES (%s,'R1',2026,'First','2026-09-20','2026-09-21',1,1,0,'2026-09-20','closed',now())""", self.league_)
        self.x("""INSERT INTO agg.round_season_race(competition_season_id,round_key,rank,player_id,z,matches,minutes)
                  VALUES (%s,'R1',1,%s,1.3,1,90),(%s,'R1',2,%s,0.5,1,90)""",
               self.league_, self.gone, self.league_, self.stays)
        expected = f"table=agg.round_season_race;edition={self.league_};round=R1;dropped_ord=1"
        for count in (1, 0):
            self.assertEqual(self.settle()["joined"], count)
            self.assertEqual(self.x("SELECT rank,player_id FROM agg.round_season_race").fetchall(), [(2, self.stays)])
            self.assertEqual(self.x("""SELECT context,candidate_entity_ids FROM ops.identity_review
                                       WHERE reason='FROZEN_ROUND_SIBLING_COLLISION'""").fetchall(),
                             [(expected, sorted([self.stays, self.gone]))])

    def test_pd1_in_one_match_that_both_sources_tell(self):
        self.x("DELETE FROM core.lineup_players WHERE player_id = %s", self.stays)
        self.x("DELETE FROM core.player_match_stats WHERE player_id = %s", self.stays)
        self.plays(self.tie, self.stays, 20)
        self.assertEqual(self.settle()["joined"], 1)

    def test_pd1_another_number_or_none_proves_nothing(self):
        # Esenler Erokspor: « M. Demir », number 79, is not Muhammet Doğukan Demir, number 67.
        for shirt in (79, 0, None):
            with self.subTest(shirt=shirt):
                self.x("UPDATE core.lineup_players SET shirt_number = %s WHERE player_id = %s", shirt, self.gone)
                self.assertLeft()

    def test_pd1_another_name_or_another_club(self):
        self.x("UPDATE core.players SET name = 'K. Traoré' WHERE id = %s", self.gone)
        self.assertLeft()
        self.x("UPDATE core.players SET name = 'I. Daf' WHERE id = %s", self.gone)
        self.x("UPDATE core.lineup_players SET team_id = %s WHERE player_id = %s", self.away, self.gone)
        self.assertLeft()

    def test_pd2_a_second_player_of_the_club_answers_the_name(self):
        self.plays(self.told, self.player("Ibrahim Daf", "pitchapi"), 7)
        self.assertLeft(unsure=1)

    def test_pd2_the_abbreviation_can_be_on_either_record(self):
        self.x("UPDATE core.players SET name = CASE WHEN id = %s THEN 'Ilan Daf' ELSE 'I. Daf' END WHERE id IN (%s, %s)",
               self.gone, self.gone, self.stays)
        self.plays(self.told, self.player("Ibrahim Daf", "pitchapi"), 7)
        self.assertLeft(unsure=1)

    def test_pd1_lost_shirt_proof_between_selection_and_repair(self):
        from vega.panna.reconcile import repair_duplicate_players

        def changed(conn, **options):
            self.x("UPDATE core.lineup_players SET shirt_number = 7 WHERE player_id = %s", self.gone)
            return repair_duplicate_players(conn, **options)

        with patch("vega.panna.player_doubles.repair_duplicate_players", side_effect=changed):
            done = self.settle()
        self.assertEqual((done["found"], done["joined"], done["held"], self.merged()), (1, 0, [[self.gone, self.stays]], {}))

    def test_pd4_minutes_from_opta_alone_are_evidence(self):
        self.x("DELETE FROM core.player_match_stats WHERE player_id = %s", self.gone)
        self.x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, minutes_played)
                  VALUES (2026, %s, %s, %s, 90)""", self.tie, self.home, self.gone)
        other = self.match(self.league_, self.away, self.home, TODAY - timedelta(days=5), (0, 0), "pitchapi")
        self.plays(other, self.stays, 20)
        self.assertLeft(unsure=1)

    def test_pd5_same_number_on_opposing_sides(self):
        self.plays(self.tie, self.stays, 20, club=self.away)
        self.assertLeft(unsure=1)

    def test_pd5_opponents_even_if_only_stats_remain(self):
        self.x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played)
                  VALUES (2026, %s, %s, %s, 90)""", self.tie, self.away, self.stays)
        self.assertLeft(unsure=1)

    def test_pd3_two_birth_dates(self):
        self.x("UPDATE core.players SET birth_date = CASE id WHEN %s THEN date '1999-05-01' ELSE date '2004-05-01' END WHERE id IN (%s, %s)", self.gone, self.gone, self.stays)
        self.assertLeft()

    def test_pd4_two_matches_on_one_day(self):
        other = self.match(self.league_, self.away, self.home, TODAY - timedelta(days=5), (0, 0), "pitchapi")
        self.plays(other, self.stays, 20)
        self.assertLeft(unsure=1)

    def test_pd5_two_numbers_in_one_match(self):
        self.plays(self.tie, self.stays, 21)
        self.assertLeft(unsure=1)

    def test_pd5_opta_names_both_in_one_match(self):
        for player in (self.gone, self.stays):
            self.x("INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id) VALUES (2026, %s, %s, %s)", self.tie, self.home, player)
        self.assertLeft(unsure=1)

    def test_pd6_two_records_answer_one(self):
        # Their names do not agree with each other, and both agree with the third.
        self.x("UPDATE core.players SET name = 'Ilan Daf Martin' WHERE id = %s", self.stays)
        self.plays(self.tie, self.player("Ilan Martin", "opta"), 20)
        self.assertLeft(unsure=2)

    def test_pd7_the_repair_refuses_the_pair(self):
        with patch("vega.panna.player_doubles.repair_duplicate_players", return_value={"merged": 0, "not_found": [[self.gone, self.stays]]}):
            done = self.settle()
        self.assertEqual((done["found"], done["joined"], done["held"]), (1, 0, [[self.gone, self.stays]]))

    def test_pd8_too_many(self):
        done = self.settle(at_most=0)
        self.assertEqual((done["status"], done["found"], done["joined"], self.merged()), ("too_many", 1, 0, {}))

    def test_pd9_a_season_nobody_plays_any_more(self):
        self.x("UPDATE core.matches SET match_date = match_date - 100")
        self.assertLeft()

    def test_pd9_nothing_to_join_costs_no_long_search(self):
        self.settle()
        with patch("vega.panna.player_doubles.repair_duplicate_players", side_effect=AssertionError("called")):
            self.assertEqual(self.settle()["found"], 0)


class Nightly(clubs.NightlyCommand, Base):
    def night(self):
        code, out, result = self.run_cli("--mode", "sync")
        self.assertIsNotNone(result, out)
        return code, result

    def _computed(self):
        from vega import calculator
        self.x("UPDATE core.matches SET first_finished_at=match_date")
        self.dirty(self.cup)
        with self.roles() as calc:
            calculator.process_dirty(calc)
        self.assertEqual(self.one("SELECT minutes FROM agg.player_season_stats WHERE player_id=%s", self.gone), 90)

    def _interrupt_cleanup(self, code, failures):
        # A non-transactional sequence counts attempts, even if PostgreSQL rolls back the transaction.
        self._computed()
        self.x("CREATE SEQUENCE ops.player_cleanup_attempts")
        self.x("GRANT USAGE ON SEQUENCE ops.player_cleanup_attempts TO vega_calc")
        self.x(f"""CREATE FUNCTION ops.interrupt_player_cleanup() RETURNS trigger LANGUAGE plpgsql AS $$
                   BEGIN
                     IF nextval('ops.player_cleanup_attempts') <= {failures} THEN
                       RAISE EXCEPTION 'concurrent calculation' USING ERRCODE='{code}';
                     END IF;
                     IF NOT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' AND classid=92002
                                    AND objid=OLD.competition_season_id AND pid=pg_backend_pid() AND granted) THEN
                       RAISE EXCEPTION 'season not locked';
                     END IF;
                     RETURN OLD;
                   END $$""")
        self.x("""CREATE TRIGGER interrupt_cleanup BEFORE DELETE ON agg.player_season_stats
                  FOR EACH ROW EXECUTE FUNCTION ops.interrupt_player_cleanup()""")

    def _cleared(self, attempts):
        self.assertEqual(self.one("SELECT last_value FROM ops.player_cleanup_attempts"), attempts)
        self.assertEqual(self.merged(), {self.gone: self.stays})
        self.assertEqual(self.one("SELECT count(*) FROM agg.player_season_stats WHERE player_id=%s", self.gone), 0)
        self.assertEqual(self.one("SELECT count(*) FROM ops.panna_sync_state WHERE release_tag='_player_agg_pending'"), 0)
        self.assertEqual(self.one("SELECT player_id FROM core.player_match_stats WHERE match_id=%s", self.tie), self.stays)

    def test_collection_retries_only_the_calculation_after_a_deadlock(self):
        self._interrupt_cleanup("40P01", 1)
        code, result = self.night()
        self.assertEqual((code, result["status"], result["errors"]), (0, "ok", 0), result)
        self.assertEqual(result["player_doubles"]["joined"], 1)
        self._cleared(2)
        self.assertEqual(self.night()[1]["player_doubles"]["found"], 0)
        self._cleared(2)

    def test_resume_after_repeated_conflicts_even_without_new_pairs(self):
        self._interrupt_cleanup("40001", 2)
        with patch("vega.panna.ownership._PASS6_MAX_RETRIES", 2):
            code, result = self.night()
        self.assertEqual((code, result["status"], result["errors"]), (1, "partial", 1), result)
        self.assertEqual(self.merged(), {self.gone: self.stays})
        self.assertEqual(self.one("SELECT last_value FROM ops.player_cleanup_attempts"), 2)
        self.assertEqual(self.one("SELECT minutes FROM agg.player_season_stats WHERE player_id=%s", self.gone), 90)
        trial, out, _ = self.run_cli("--mode", "repair-player-doubles", "--dry-run")
        self.assertEqual((trial, json.loads(out)["found"]), (0, 0), out)
        self.assertEqual(self.one("SELECT last_value FROM ops.player_cleanup_attempts"), 2)
        code, result = self.night()
        self.assertEqual((code, result["errors"], result["player_doubles"]["joined"]), (0, 0, 0), result)
        self._cleared(3)

    def test_no_retry_of_an_unrelated_error_or_cleanup_of_a_changed_owner(self):
        self._interrupt_cleanup("23514", 1)
        code, result = self.night()
        self.assertEqual((code, result["errors"]), (1, 1))
        self.assertEqual(self.one("SELECT last_value FROM ops.player_cleanup_attempts"), 1)
        self.assertEqual(self.merged(), {self.gone: self.stays})
        another = self.player("Another", "pitchapi")
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", another, self.gone)
        code, result = self.night()
        self.assertEqual((code, result["errors"]), (1, 1))
        self.assertEqual(self.one("SELECT last_value FROM ops.player_cleanup_attempts"), 1)
        self.assertEqual(self.one("SELECT minutes FROM agg.player_season_stats WHERE player_id=%s", self.gone), 90)
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", self.stays, self.gone)
        self.assertEqual(self.night()[0], 0)
        self._cleared(2)

    def test_explicit_cleanup_requires_calculator_access_before_merging(self):
        args = ("--mode", "repair-duplicate-players", "--pair", f"{self.gone}:{self.stays}")
        with patch("vega.panna.__main__._check_calc_privilege_ephemeral", return_value=False):
            self.assertEqual(self.run_cli(*args, "--dry-run")[0], 0)
            code, out, _ = self.run_cli(*args)
        self.assertEqual((code, json.loads(out).get("status"), self.merged()), (1, "error", {}))

    def test_wrong_owner_is_not_a_successful_recovery(self):
        other = self.player("Another", "pitchapi")
        self.assertEqual(self.night()[0], 0)
        code, out, _ = self.run_cli("--mode", "repair-duplicate-players", "--pair", f"{self.gone}:{other}")
        self.assertEqual((code, json.loads(out)["not_found"]), (1, [[self.gone, other]]))
        self.assertEqual(self.merged(), {self.gone: self.stays})

    def test_the_night_reports_an_unavailable_merge_lock(self):
        with patch("vega.panna.player_doubles.repair_duplicate_players", return_value={"status": "locked"}):
            code, result = self.night()
        self.assertEqual((code, result["status"], result["errors"], self.merged()), (1, "partial", 1, {}))

    def test_pending_cleanup_cannot_succeed_without_a_calculator(self):
        self._interrupt_cleanup("23514", 1)
        self.assertEqual(self.night()[0], 1)
        with patch("vega.panna.fixture_doubles._can_delete_agg", return_value=False):
            code, result = self.night()
        self.assertEqual((code, result["status"], result["errors"]), (1, "partial", 1))
        self.assertEqual(result["player_doubles"]["status"], "no_calculator_access")
        self.assertEqual(self.one("SELECT last_value FROM ops.player_cleanup_attempts"), 1)
        self.assertEqual(self.night()[0], 0)
        self._cleared(2)

    def test_owner_changed_after_search_keeps_the_active_player_and_all_his_statistics(self):
        from vega.panna import reconcile
        self._computed()
        self.x("""INSERT INTO core.match_actions(season_id, match_id, player_id, ordinal)
                  VALUES (2026, %s, %s, 0)""", self.tie, self.gone)
        other = self.player("Another", "pitchapi")
        discover = reconcile._load_player_fks

        def concurrent_change(conn):
            self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", other, self.stays)
            return discover(conn)

        with patch.object(reconcile, "_load_player_fks", side_effect=concurrent_change):
            code, out, _ = self.run_cli("--mode", "repair-duplicate-players", "--pair", f"{self.gone}:{self.stays}")
        self.assertEqual(self.merged(), {self.stays: other})
        self.assertEqual(self.one("SELECT minutes FROM agg.player_season_stats WHERE player_id=%s", self.gone), 90)
        self.assertEqual(self.one("SELECT player_id FROM core.match_actions WHERE match_id=%s", self.tie), self.gone)
        self.assertEqual((code, json.loads(out)["not_found"]), (1, [[self.gone, self.stays]]))
        self.assertEqual(self.one("SELECT count(*) FROM ops.panna_sync_state WHERE release_tag='_player_agg_pending'"), 0)

    def test_targeted_retry_cleans_the_previous_redirect_without_a_second_merge(self):
        self._interrupt_cleanup("23514", 1)
        self.assertEqual(self.night()[0], 1)
        # A merge made by a version which had no pending checkpoint yet.
        self.x("DELETE FROM ops.panna_sync_state WHERE release_tag='_player_agg_pending'")
        args = ("--mode", "repair-duplicate-players", "--pair", f"{self.gone}:{self.stays}")
        code, out, _ = self.run_cli(*args, "--dry-run")
        self.assertEqual((code, json.loads(out)["already_merged"]), (0, [[self.gone, self.stays]]))
        self.assertEqual(json.loads(out)["not_found"], [])
        self.assertEqual(self.one("SELECT last_value FROM ops.player_cleanup_attempts"), 1)
        for _ in range(2):
            code, out, _ = self.run_cli(*args)
            self.assertEqual((code, json.loads(out)["merged"]), (0, 0), out)
            self._cleared(2)

    def test_an_unavailable_guard_reports_the_operator_action(self):
        self.x("ALTER TABLE core.provider_ids DISABLE TRIGGER legacy_identity_preservation")
        try:
            code, result = self.night()
        finally:
            self.x("ALTER TABLE core.provider_ids ENABLE TRIGGER legacy_identity_preservation")
        self.assertEqual((code, result["status"], result["errors"], self.merged()), (1, "partial", 1, {}))
        self.assertEqual(result["player_doubles"]["status"], "identity_guard_unavailable")
        self.assertIn("identity migration", result["player_doubles"]["action"])

    def test_pd10_after_the_import(self):
        with patch("vega.panna.player_doubles.AT_MOST", 0):
            code, result = self.night()
        self.assertEqual((code, result["errors"], result["player_doubles"]["status"], self.merged()), (1, 1, "too_many", {}), result)
        code, result = self.night()
        self.assertEqual((code, result["errors"], result["player_doubles"]), (0, 0, {"status": "ok", "found": 1, "joined": 1, "held": 0, "unsure": 0}), result)
        self.assertEqual(self.merged(), {self.gone: self.stays})
        self.assertEqual(self.night()[1]["player_doubles"]["found"], 0)

    def test_pd10_the_switch_the_access_and_an_error(self):
        with patch.dict(os.environ, {"V2_FIXTURE_DOUBLES": "off"}):
            self.assertEqual(self.night()[1]["player_doubles"], {"status": "off"})
        with patch("vega.panna.fixture_doubles._can_delete_agg", return_value=False):
            self.assertEqual(self.night()[1]["player_doubles"], {"status": "no_calculator_access"})
        with patch("vega.panna.player_doubles.find_player_doubles", side_effect=clubs.psycopg.OperationalError("lost")):
            code, result = self.night()
        self.assertEqual((code, result["errors"], result["status"], self.merged()), (1, 1, "partial", {}), result)

    def test_pd11_the_command(self):
        code, out, _ = self.run_cli("--mode", "repair-player-doubles", "--dry-run")
        plan = json.loads(out)
        self.assertEqual((code, plan["found"], plan["joined"], plan["held"], self.merged()), (0, 1, 0, [], {}), out)
        code, out, _ = self.run_cli("--mode", "repair-player-doubles")
        self.assertEqual((code, self.merged()), (0, {self.gone: self.stays}), out)


class Undo(Base):
    def undo(self, *, since="2020-01-01", **kwargs):
        from vega.panna.reconcile import unmerge_incompatible_merges
        return unmerge_incompatible_merges(self.db, since=since, **kwargs)

    def test_editing_a_profile_does_not_make_an_older_merge_eligible_for_undo(self):
        self.x("UPDATE core.players SET name='Unrelated Name', merged_into=%s WHERE id=%s", self.stays, self.gone)
        cutoff = self.one("SELECT clock_timestamp()").isoformat()
        self.x("UPDATE core.players SET height_cm=181, updated_at=clock_timestamp() WHERE id=%s", self.gone)
        for dry in (True, False):
            with self.roles():
                result = self.undo(since=cutoff, dry_run=dry)
            self.assertEqual((result["found"], result["unmerged"], self.merged()), (0, 0, {self.gone: self.stays}))

    def test_only_a_change_of_destination_starts_a_new_merge(self):
        target = self.player("Another Player", "pitchapi")
        self.x("UPDATE core.players SET name='Unrelated Name', merged_into=%s WHERE id=%s", self.stays, self.gone)
        stamp = "SELECT merged_at FROM core.players WHERE id=%s"
        merged = self.one(stamp, self.gone)
        self.assertIsNotNone(merged)
        self.assertEqual(self.undo(since=merged.isoformat(), dry_run=True)["found"], 1)
        self.x("UPDATE core.players SET merged_into=merged_into, merged_at=NULL WHERE id=%s", self.gone)
        self.assertEqual(self.one(stamp, self.gone), merged)
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", target, self.gone)
        later = self.one(stamp, self.gone)
        self.assertGreater(later, merged)
        self.x("UPDATE core.players SET merged_into=NULL WHERE id=%s", self.gone)
        self.assertIsNone(self.one(stamp, self.gone))
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", self.stays, self.gone)
        self.assertGreater(self.one(stamp, self.gone), later)

    def test_an_undated_dispute_is_reported_but_never_automatically_reversed(self):
        # Simulate the row as it stood before merge times were recorded.
        with self.db.transaction():
            self.x("ALTER TABLE core.players DISABLE TRIGGER player_merge_time")
            self.x("UPDATE core.players SET name='Unrelated Name', merged_into=%s WHERE id=%s", self.stays, self.gone)
            self.x("ALTER TABLE core.players ENABLE TRIGGER player_merge_time")
        self.x("UPDATE core.players SET height_cm=181, updated_at=now() WHERE id=%s", self.gone)
        for dry in (True, False):
            with self.roles():
                result = self.undo(dry_run=dry)
            self.assertEqual((result["found"], result["unmerged"], result["undated"]), (0, 0, 1))
            self.assertEqual(result["sample_undated_pairs"], [{"dup_id": self.gone, "canon_id": self.stays}])
            self.assertEqual(self.merged(), {self.gone: self.stays})

    def test_undo_refreshes_both_players_and_only_the_match_whose_detail_moves(self):
        other, restored = self._disputed_redirects()
        self.stamp(self.tie, restored)
        changed = {("player", p) for p in (self.stays, other, restored)} | {
            ("match", self.told), ("competition_season", self.league_),
        }
        untouched = {("player", self.gone), ("match", self.tie), ("competition_season", self.cup)}
        for kind, key in changed | untouched:
            self.x("INSERT INTO ops.resource_versions(resource_kind, resource_id) VALUES (%s, %s)", kind, key)
        for dry, undone in ((True, 0), (False, 2), (False, 0)):
            with self.roles():
                self.assertEqual(self.undo(dry_run=dry)["unmerged"], undone)
            versions = {(kind, key): version for kind, key, version in self.x(
                "SELECT resource_kind,resource_id,version FROM ops.resource_versions WHERE resource_kind <> 'home'")}
            self.assertEqual(versions, {pair: 1 if dry or pair in untouched else 2 for pair in changed | untouched})
        self.assertEqual(set(self.x("""SELECT player_id, team_id, competition_season_id FROM ops.dirty_scopes
                                      WHERE scope_kind='player_season'""")),
                         {(p, self.home, self.league_) for p in (self.stays, restored)})

    def test_merge_and_undo_agree_on_supported_names_and_one_day_birth_differences(self):
        from vega.panna.reconcile import repair_duplicate_players

        self.x("UPDATE core.players SET birth_date='1999-03-24' WHERE id=%s", self.gone)
        self.x("UPDATE core.players SET birth_date='1999-03-25' WHERE id=%s", self.stays)
        self.plays(self.tie, self.stays, 20)
        pairs = {self.gone: self.stays}
        for alias, name, shirt in (("Ali Youssif", "Ali Youssef", 24), ("Koke", "Jorge Resurrección", 6)):
            old, keep = self.player(alias, "opta"), self.player(name, "pitchapi")
            pairs[old] = keep
            for match in (self.told, self.tie):
                self.plays(match, old, shirt)
                self.plays(match, keep, shirt)
        with self.roles() as calc:
            repair_duplicate_players(self.db, calc_conn=calc, only=pairs)
        self.assertEqual(self.merged(), pairs)
        preview = self.undo(dry_run=True)
        applied = self.undo()
        self.assertEqual((preview["found"], applied["unmerged"], self.merged()), (0, 0, pairs))

    def test_undo_rechecks_corrected_profiles_before_removing_the_redirect(self):
        self._changed_before_lock("UPDATE core.players SET name='Ilan Daf' WHERE id=%s")

    def test_undo_leaves_a_new_merge_of_the_same_players_made_before_the_lock(self):
        self._changed_before_lock("UPDATE core.players SET merged_into=NULL WHERE id=%s",
                                  "UPDATE core.players SET merged_into=%s WHERE id=%s")

    def _changed_before_lock(self, change, restore=None):
        from vega.panna.reconcile import unmerge_incompatible_merges

        self.x("UPDATE core.players SET name='Unrelated Name', merged_into=%s WHERE id=%s", self.stays, self.gone)
        db = self.db

        class CorrectedBeforeLock:
            def __getattr__(self, attr):
                return getattr(db, attr)

            def transaction(conn):
                with clubs.psycopg.connect(clubs.DSN) as other:
                    other.execute(change, (self.gone,))
                    if restore:
                        other.execute(restore, (self.stays, self.gone))
                return db.transaction()

        result = unmerge_incompatible_merges(CorrectedBeforeLock(), since="2020-01-01")
        self.assertEqual((result["found"], result["unmerged"], self.merged()), (1, 0, {self.gone: self.stays}))

    def _disputed_redirects(self):
        candidates = [self.one("INSERT INTO core.players(name,birth_date,merged_into) VALUES ('Tony Perez',%s,%s) RETURNING id",
                               birthday, self.stays) for birthday in ("1999-02-02", "1998-02-02")]
        self.key("player", "opta", self.stays, "disputed")
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason)
                  VALUES ('player','opta','disputed','Tony Perez','NAME')""")
        self.stamp(self.told, self.stays)
        return candidates

    def stamp(self, match, player):
        self.x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, opta_player_key)
                  VALUES (2026, %s, %s, %s, 'disputed')""", match, self.home, player)

    def test_a_stamped_key_beats_a_shared_review_name_even_on_the_higher_id(self):
        _, stamped = self._disputed_redirects()
        self.stamp(self.tie, stamped)
        result = self.undo()
        self.assertEqual((result["unmerged"], result["opta_links_reset"]), (2, 1))
        self.assertEqual(self.x("SELECT DISTINCT player_id FROM core.opta_lineup_details").fetchall(), [(stamped,)])
        self.assertEqual(self.undo()["unmerged"], 0)

    def test_an_ambiguous_review_cannot_choose_between_identical_names(self):
        self._disputed_redirects()
        result = self.undo()
        self.assertEqual((result["unmerged"], result["opta_links_reset"]), (2, 0))
        self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider_key='disputed'"), self.stays)
        self.assertEqual(self.one("SELECT player_id FROM core.opta_lineup_details"), self.stays)

    def test_an_older_namesake_still_competes_for_the_provider_key_and_spelling(self):
        older, newer = self._disputed_redirects()
        cutoff = self.one("SELECT merged_at FROM core.players WHERE id=%s", newer)
        self.x("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source)
                  VALUES ('player',%s,'Tony Perez','tony perez','source_spelling','opta')""", self.stays)
        with self.roles():
            result = self.undo(since=cutoff.isoformat())
        self.assertEqual((result["unmerged"], self.merged()), (1, {older: self.stays}))
        self.assertEqual(result["opta_links_reset"], 0)
        self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider_key='disputed'"), self.stays)
        self.assertEqual(self.one("SELECT player_id FROM core.opta_lineup_details"), self.stays)
        self.assertEqual(self.one("SELECT entity_id FROM core.entity_names WHERE name='Tony Perez'"), self.stays)

    def test_the_stamp_on_an_undated_namesake_cannot_be_given_to_the_newer_player(self):
        older, newer = self._disputed_redirects()
        with self.db.transaction():
            self.x("ALTER TABLE core.players DISABLE TRIGGER player_merge_time")
            self.x("UPDATE core.players SET merged_at=NULL WHERE id=%s", older)
            self.x("ALTER TABLE core.players ENABLE TRIGGER player_merge_time")
        self.stamp(self.tie, older)
        result = self.undo()
        self.assertEqual((result["undated"], result["unmerged"], self.merged()), (1, 1, {older: self.stays}))
        self.assertEqual(result["opta_links_reset"], 0)
        self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider_key='disputed'"), self.stays)
        self.assertCountEqual([row[0] for row in self.x("SELECT player_id FROM core.opta_lineup_details")],
                              [self.stays, older])

    def test_explicit_birthday_can_distinguish_the_two_names(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        _, dated = self._disputed_redirects()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "opta_players.parquet"
            pq.write_table(pa.table({"player_id": ["disputed"], "player_name": ["Tony Perez"],
                                     "dob": ["1998-02-02"]}), path)
            self.assertEqual(self.undo(opta_players_path=path)["opta_links_reset"], 1)
        self.assertEqual(self.one("SELECT player_id FROM core.opta_lineup_details"), dated)


class GoalFigures(Base):
    def _figure(self, player, match, *, own=1):
        self.x("""INSERT INTO ops.opta_goal_figures(season_id, match_id, player_id, team_id, goals, own_goals)
                  VALUES (2026, %s, %s, %s, %s, %s)""", match, player, self.home, 1 - own, own)

    def test_goal_figures_follow_the_scorer_on_a_nightly_merge(self):
        from vega.panna.own_goals import repair_opta_own_goals

        self.x("UPDATE core.matches SET home_score=1, away_score=2 WHERE id=%s", self.tie)
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'events','opta')", self.tie)
        for seq, team, scorer in ((1, self.home, None), (2, self.home, self.gone), (3, self.away, None)):
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,player_id)
                      VALUES (2026,%s,%s,%s,'goal',%s,%s)""", self.tie, seq, team, seq * 20, scorer)
        self._figure(self.gone, self.tie)

        def preview():
            with self.roles():
                result = repair_opta_own_goals(self.db, dry_run=True)
            self.assertEqual((result["by_figures"], result["own_goals"]), (1, 1))

        preview()
        self.assertEqual(self.settle()["joined"], 1)
        preview()
        figures = "SELECT player_id, goals, own_goals, xmin::text FROM ops.opta_goal_figures"
        before = self.x(figures).fetchall()
        self.assertEqual([row[:3] for row in before], [(self.stays, 0, 1)])
        self.assertEqual(self.settle()["joined"], 0)
        preview()
        self.assertEqual(self.x(figures).fetchall(), before)
        with self.roles():
            self.assertEqual(repair_opta_own_goals(self.db)["own_goals"], 1)
        self.assertEqual(self.x("""SELECT player_id, team_id FROM core.match_events
                                   WHERE season_id=2026 AND match_id=%s AND is_own_goal""", self.tie).fetchall(),
                         [(self.stays, self.away)])

    def test_same_scorer_figures_collapse_but_conflicting_figures_hold_the_merge(self):
        from vega.panna.ownership import _defer_history_conflict

        self._figure(self.gone, self.tie)
        self._figure(self.stays, self.tie, own=0)
        for dry in (True, False):
            result = self.settle(dry_run=dry)
            self.assertEqual((result["joined"], result["held"]), (0, [[self.gone, self.stays]]))
            with self.roles(), self.db.transaction():
                self.assertTrue(_defer_history_conflict(self.db, self.gone, self.stays, dry_run=dry))
        self.assertFalse(self.merged())
        self.x("UPDATE ops.opta_goal_figures SET goals=0,own_goals=1 WHERE player_id=%s", self.stays)
        self.assertEqual(self.settle()["joined"], 1)
        self.assertEqual(self.x("SELECT player_id,goals,own_goals FROM ops.opta_goal_figures").fetchall(),
                         [(self.stays, 0, 1)])

    def test_full_ownership_merge_preserves_goal_figures_without_an_appearance(self):
        from vega.panna.goal_figures import _PLAYER_FIGURES
        from vega.panna.ownership import _merge_player_full

        other = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=12), (0, 1), "opta")
        self._figure(self.gone, other)
        self.x("""INSERT INTO ops.opta_goal_figures(season_id,match_id,player_id,goals,own_goals)
                  SELECT 2026, 100000+i, 100000+i, 1, 0 FROM generate_series(1,8192) i""")
        self.x("ANALYZE ops.opta_goal_figures")
        with self.roles(), self.db.transaction():
            plan = self.one("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + _PLAYER_FIGURES + " FOR UPDATE",
                            [self.stays, self.gone])[0]["Plan"]
            self.assertEqual((plan["Temp Written Blocks"], plan["Actual Rows"]), (0, 1))
            self.assertIn("opta_goal_figures_player", str(plan))
            _merge_player_full(self.db, self.gone, self.stays, [])
        self.assertEqual(self.one("SELECT player_id FROM ops.opta_goal_figures WHERE match_id=%s", other), self.stays)


class DatedHistory(Base):
    def test_correcting_a_namesake_or_the_owner_keeps_the_expiry_with_its_read_date(self):
        from vega.panna.ownership import _AbortPass1Pair, _cleanup_wrong_homonym_tm_history_tx, _merge_player_full

        self.x("""INSERT INTO core.player_contracts(player_id,team_id,start_date,end_date,source,as_of) VALUES
                  (%s,%s,'2024-01-01',NULL,'transfermarkt','2025-01-01'),
                  (%s,%s,'2024-01-01','2029-01-01','transfermarkt','2026-01-01')""",
               self.stays, self.home, self.gone, self.home)
        for path in ("namesake", "owner", "withdrawn"):
            with self.subTest(path=path), self.roles(), self.db.transaction(force_rollback=True):
                if path == "withdrawn":
                    self.x("UPDATE core.player_contracts SET superseded_on='2025-06-01' WHERE player_id=%s", self.stays)
                    with self.assertRaises(_AbortPass1Pair):
                        _cleanup_wrong_homonym_tm_history_tx(self.db, self.gone, self.stays, ["20719"], move_to_target=True)
                    self.assertEqual(self.one("SELECT count(*) FROM core.player_contracts"), 2)
                    continue
                if path == "namesake":
                    _cleanup_wrong_homonym_tm_history_tx(self.db, self.gone, self.stays, ["20719"], move_to_target=True)
                else:
                    _merge_player_full(self.db, self.gone, self.stays, [("core", "player_contracts", "player_id")])
                self.assertEqual(self.x("SELECT player_id,end_date,as_of FROM core.player_contracts").fetchall(),
                                 [(self.stays, date(2029, 1, 1), date(2026, 1, 1))])

    def test_an_older_blank_does_not_replace_a_reported_contract_or_price(self):
        for player, observed, expiry, price in (
            (self.stays, "2025-01-01", None, None),
            (self.gone, "2026-01-01", "2029-01-01", 136000),
        ):
            self.x("""INSERT INTO core.player_contracts(player_id,team_id,start_date,end_date,source,as_of)
                      VALUES (%s,%s,'2024-01-01',%s,'transfermarkt',%s)""", player, self.home, expiry, observed)
            self.x("""INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of)
                      VALUES (%s,'2024-01-01',%s,'transfermarkt',%s)""", player, price, observed)
        self.x("UPDATE core.player_contracts SET agent='Sam' WHERE player_id=%s", self.stays)
        self.x("UPDATE core.player_contracts SET source_url='https://club/terms',release_clause_eur=700000 WHERE player_id=%s",
               self.gone)
        for joined in (1, 0, 0):
            self.assertEqual(self.settle()["joined"], joined)
            self.assertEqual(self.x("""SELECT player_id, value_eur, as_of FROM core.player_market_values""").fetchall(),
                             [(self.stays, 136000, date(2026, 1, 1))])
            self.assertEqual(self.x("""SELECT player_id, end_date, as_of, source_url, agent, release_clause_eur
                                       FROM core.player_contracts""").fetchall(),
                             [(self.stays, date(2029, 1, 1), date(2026, 1, 1), "https://club/terms", "Sam", 700000)])

    def test_disputed_or_withdrawn_terms_cannot_be_filled_from_another_contract(self):
        self.x("""INSERT INTO core.player_contracts(player_id,team_id,start_date,end_date,source,as_of,source_url) VALUES
                  (%s,%s,'2024-01-01',NULL,'transfermarkt','2025-01-01','https://club/terms'),
                  (%s,%s,'2024-01-01','2029-01-01','transfermarkt','2026-01-01','https://club/terms')""",
               self.stays, self.home, self.gone, self.home)
        for change in ("source='other'", "source_url='https://club/revised'", "superseded_on='2025-06-01'",
                       "end_date='2028-07-01'", "end_season_year=2029, end_season_competition='League'"):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.x(f"UPDATE core.player_contracts SET {change} WHERE player_id=%s", self.stays)
                rows = "SELECT * FROM core.player_contracts ORDER BY player_id"
                before = self.x(rows).fetchall()
                for dry in (True, False):
                    result = self.settle(dry_run=dry)
                    self.assertEqual((result["joined"], result["held"]), (0, [[self.gone, self.stays]]))
                    self.assertEqual(self.x(rows).fetchall(), before)
                    self.assertEqual(self.merged(), {})

    def test_a_late_conflicting_release_clause_holds_the_whole_player_pair(self):
        from vega.panna import reconcile

        self.x("""INSERT INTO core.player_contracts(player_id,team_id,start_date,release_clause_eur,source,as_of) VALUES
                  (%s,%s,'2024-01-01',NULL,'transfermarkt','2025-01-01'),
                  (%s,%s,'2024-01-01',1000000,'transfermarkt','2026-01-01')""", self.stays, self.home, self.gone, self.home)
        discover = reconcile._load_player_fks

        def late_change(conn):
            with clubs.psycopg.connect(clubs.DSN) as other:
                other.execute("UPDATE core.player_contracts SET release_clause_eur=800000 WHERE player_id=%s", (self.stays,))
            return discover(conn)

        with patch.object(reconcile, "_load_player_fks", side_effect=late_change):
            result = self.settle()
        self.assertEqual((result["joined"], result["held"]), (0, [[self.gone, self.stays]]))
        self.assertEqual(self.x("SELECT release_clause_eur FROM core.player_contracts ORDER BY 1").fetchall(),
                         [(800000,), (1000000,)])

    def _history(self):
        self.key("player", "transfermarkt", self.stays, "20719")
        old, new = self.stays, self.gone
        self.x("""INSERT INTO core.player_market_values(player_id,source,valued_at,value_eur,as_of,absent_since) VALUES
                  (%s,'transfermarkt','2026-03-01',1000000,'2026-05-01',NULL),
                  (%s,'transfermarkt','2026-03-01',2000000,'2026-05-03',NULL),
                  (%s,'transfermarkt','2026-03-02',3000000,'2026-05-03',NULL),
                  (%s,'transfermarkt','2026-03-02',3000000,'2026-04-20','2026-05-01'),
                  (%s,'transfermarkt','2026-03-03',4000000,'2026-05-01',NULL),
                  (%s,'transfermarkt','2026-03-03',4000000,'2026-04-20','2026-05-02'),
                  (%s,'transfermarkt','2026-03-04',5000000,'2026-05-02',NULL)""",
               old, new, old, new, old, new, new)
        self.x("""INSERT INTO core.player_injuries(player_id,source,start_date,label,as_of,absent_since,days,matches_missed) VALUES
                  (%s,'transfermarkt','2026-03-02','Knee','2026-04-20','2026-05-01',NULL,NULL),
                  (%s,'transfermarkt','2026-03-02','Knee','2026-05-03',NULL,14,4),
                  (%s,'transfermarkt','2026-03-02','Ankle','2026-05-03',NULL,11,2),
                  (%s,'transfermarkt','2026-03-02','Foot','2026-05-03',NULL,7,1),
                  (%s,'transfermarkt','2026-03-02','Foot','2026-05-03',NULL,7,1)""",
               old, new, new, old, new)
        self.x("""INSERT INTO core.player_suspensions(player_id,source,start_date,label,competition_code,as_of,absent_since) VALUES
                  (%s,'transfermarkt','2026-03-03','Red card','FR1','2026-04-25',NULL),
                  (%s,'transfermarkt','2026-03-03','Red card','FR1','2026-04-15','2026-05-01'),
                  (%s,'transfermarkt','2026-03-03','Red card','CL','2026-04-15',NULL),
                  (%s,'transfermarkt','2026-03-03','Yellow cards','CL','2026-04-15',NULL),
                  (%s,'transfermarkt','2026-03-03','Yellow cards','CL','2026-04-15',NULL)""",
               old, new, new, old, new)

    def _check_history(self):
        with self.subTest(table="values"):
            self.assertEqual(self.x("""SELECT value_eur,as_of::text,absent_since::text FROM core.player_market_values
                                    WHERE player_id=%s ORDER BY valued_at""", self.stays).fetchall(), [
                (2000000, "2026-05-03", None), (3000000, "2026-05-03", None),
                (4000000, "2026-05-01", "2026-05-02"), (5000000, "2026-05-02", None)])
        with self.subTest(table="injuries"):
            self.assertEqual(self.x("""SELECT label,days,matches_missed,absent_since::text FROM core.player_injuries
                                    WHERE player_id=%s ORDER BY label""", self.stays).fetchall(), [
                ("Ankle", 11, 2, None), ("Foot", 7, 1, None), ("Knee", 14, 4, None)])
        with self.subTest(table="suspensions"):
            self.assertEqual(self.x("""SELECT label,competition_code,absent_since::text FROM core.player_suspensions
                                    WHERE player_id=%s ORDER BY label,competition_code""", self.stays).fetchall(), [
                ("Red card", "CL", None), ("Red card", "FR1", "2026-05-01"), ("Yellow cards", "CL", None)])

    def test_namesake_correction_keeps_corrected_prices_and_latest_episode_status_on_retry(self):
        from vega.panna.ownership import _cleanup_wrong_homonym_tm_history_tx

        self._history()
        with self.roles():
            for _ in range(2):
                with self.db.transaction():
                    _cleanup_wrong_homonym_tm_history_tx(self.db, self.gone, self.stays, ["20719"], move_to_target=True)
                self._check_history()

    def test_ownership_merge_keeps_distinct_episodes_and_relistings(self):
        from vega.panna.ownership import _merge_player_full

        self._history()
        tables = ("player_market_values", "player_injuries", "player_suspensions")
        with self.roles(), self.db.transaction():
            _merge_player_full(self.db, self.gone, self.stays, [("core", table, "player_id") for table in tables])
        self._check_history()

    def test_nightly_join_keeps_distinct_episodes_and_relistings(self):
        self._history()
        self.assertEqual(self.settle()["joined"], 1)
        self.assertEqual(self.settle()["joined"], 0)
        self._check_history()

    def test_two_disagreeing_prices_for_one_read_day_defer_the_join(self):
        self.x("""INSERT INTO core.player_market_values(player_id,source,valued_at,value_eur,as_of) VALUES
                  (%s,'transfermarkt','2026-03-01',1000000,'2026-05-01'),
                  (%s,'transfermarkt','2026-03-01',2000000,'2026-05-01')""", self.gone, self.stays)
        for dry in (True, False):
            result = self.settle(dry_run=dry)
            self.assertEqual((result["joined"], result["held"]), (0, [[self.gone, self.stays]]))
        self.assertEqual(self.merged(), {})
        self.assertEqual(self.x("SELECT value_eur FROM core.player_market_values ORDER BY value_eur").fetchall(),
                         [(1000000,), (2000000,)])


class Observation(Base):
    def test_stranded_observations_do_not_assign_an_ambiguous_source_slot_by_id(self):
        from vega.panna.ownership import repair_stranded_merged_pfo

        another = self.player("Another Name", "pitchapi")
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", self.gone, another)
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", self.stays, self.gone)
        self.key("player", "transfermarkt", self.stays, "101")
        self.x("""INSERT INTO core.player_fact_observations(source, source_player_id, player_id, source_url, observed_on) VALUES
                  ('other','A',%s,'https://source/a','2026-07-24'), ('other','B',%s,'https://source/b','2026-07-24'),
                  ('transfermarkt_snapshot','101',%s,'https://source/101','2026-07-24'),
                  ('transfermarkt_snapshot','102',%s,'https://source/102','2026-07-24')""",
               self.gone, another, another, self.gone)
        for dry, count in ((True, 1), (False, 1), (False, 0)):
            with self.roles():
                result = repair_stranded_merged_pfo(self.db, dry_run=dry)
            self.assertEqual((result["repaired"], result["skipped"]), (count, 3))
            self.assertEqual(self.x("SELECT source_player_id FROM core.player_fact_observations WHERE player_id=%s",
                                    self.stays).fetchall(), [] if dry else [("101",)])
        self.x("DELETE FROM core.player_fact_observations WHERE source='other' AND source_player_id='B'")
        for preview in (True, False):
            with self.roles():
                result = repair_stranded_merged_pfo(self.db, dry_run=preview)
            self.assertEqual((result["repaired"], result["skipped"]), (1, 1))
            self.assertEqual(self.one("SELECT player_id FROM core.player_fact_observations WHERE source='other'"),
                             self.gone if preview else self.stays)

    def test_stranded_observation_requires_the_survivors_transfermarkt_identity(self):
        from vega.panna.ownership import repair_stranded_merged_pfo

        other = self.player("Another Person", "pitchapi", "1972-06-08")
        self.key("player", "transfermarkt", other, "102")
        self.key("player", "transfermarkt", self.stays, "101")
        self.x("UPDATE core.players SET birth_date='1998-06-08' WHERE id=%s", self.stays)
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", self.stays, self.gone)
        self.x("""INSERT INTO core.player_fact_observations(source, source_player_id, player_id, source_url, observed_on, birth_date)
                  VALUES ('transfermarkt_snapshot','102',%s,'https://tm/102','2026-07-24','1972-06-08')""", self.gone)
        for key, expected in (("102", 0), ("101", 1)):
            if key == "101":
                self.x("""UPDATE core.player_fact_observations SET source_player_id='101',birth_date='1998-06-08',
                          source_url='https://tm/101' WHERE player_id=%s""", self.gone)
            for dry in (True, False):
                with self.roles():
                    result = repair_stranded_merged_pfo(self.db, dry_run=dry)
                self.assertEqual((result["repaired"], result["skipped"]), (expected, 1 - expected))
                self.assertEqual(self.one("SELECT player_id FROM core.player_fact_observations WHERE source_player_id=%s", key),
                                 self.stays if expected and not dry else self.gone)


class Split(Base):
    def repair(self, dry_run=False):
        from vega.panna.reconcile import repair_duplicate_players

        with self.roles() as calc:
            return repair_duplicate_players(self.db, calc_conn=calc, dry_run=dry_run)

    def displaced(self):
        return self.one("SELECT entity_id FROM core.provider_ids WHERE provider='opta' AND provider_key='displaced'")

    def mislinked(self):
        self.key("player", "opta", self.stays, "displaced")
        self.x("""UPDATE core.players SET name='Luc Benoit', birth_date='1989-12-01',
                  birth_date_source_url='https://example.org/luc', preferred_foot='left',
                  preferred_foot_source_url='https://example.org/luc' WHERE id=%s""", self.stays)
        self.x("""UPDATE core.players SET name='Ilan Daf', birth_date='1998-06-02',
                  birth_date_source_url='https://example.org/ilan' WHERE id=%s""", self.gone)
        self.x("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source)
                  VALUES ('player', %s, 'Ilan Daf', 'ilan daf', 'source_spelling', 'pitchapi')""", self.stays)
        self.plays(self.told, self.gone, 20)
        self.plays(self.tie, self.stays, 20)
        third = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=14), (1, 0), "both")
        for player in (self.gone, self.stays):
            self.plays(third, player, 20)

    def test_split_keeps_first_grade_and_closed_round_for_surviving_player(self):
        self.mislinked()
        run = self.one("INSERT INTO agg.power_runs(kind, season_id, method_version) VALUES ('elo', 2026, 'test') RETURNING id")
        self.x("""INSERT INTO agg.player_match_grades(season_id, match_id, player_id, award_season, z, first_z,
                                                      role, minutes, run_id)
                  VALUES (2026, %s, %s, 2026, 1.6, 1.3, 'ST', 90, %s)""", self.told, self.stays, run)
        self.x("""INSERT INTO agg.league_rounds(competition_season_id,round_key,season_id,label,window_start,window_end,
                         matches,played,excused,last_match_at,status,closed_at)
                  VALUES (%s,'R1',2026,'First','2026-09-20','2026-09-21',1,1,0,'2026-09-20','closed',now())""", self.league_)
        self.x("""INSERT INTO agg.round_teams(competition_season_id,round_key,slot,line,slot_role,formation,
                         player_id,team_id,match_id,season_id,role,minutes,z)
                  VALUES (%s,'R1',1,3,'midfielder','442',%s,%s,%s,2026,'midfielder',90,1.3)""", self.league_, self.stays, self.home, self.told)

        def frozen():
            return (self.x("SELECT player_id,match_id,first_z FROM agg.player_match_grades").fetchall(),
                    self.x("SELECT player_id,match_id,z FROM agg.round_teams").fetchall())

        held = frozen()
        for expected in (1, 0):
            with self.subTest(splits=expected):
                self.assertEqual(self.repair()["unhijack_repaired"], expected)
                self.assertEqual(self.merged(), {self.gone: self.stays})
                self.assertEqual(frozen(), held)

    def test_an_unrelated_appearance_cannot_hide_a_positive_shirt_conflict(self):
        self.key("player", "opta", self.stays, "displaced")
        self.plays(self.tie, self.stays, 20)
        old = self.league("Previous", 2025)
        conflict = self.match(old, self.home, self.away, date(2025, 3, 5), (1, 0), "both")
        self.plays(conflict, self.stays, 7)
        self.plays(conflict, self.gone, 9)
        self.assertEqual(self.repair(dry_run=True)["pairs_found"], 0)
        extra = self.match(old, self.home, self.away, date(2025, 3, 12), (1, 0), "opta")
        self.x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id)
                  VALUES (2025, %s, %s, %s)""", extra, self.home, self.stays)
        planned = self.repair(dry_run=True)
        finished = self.repair()
        self.assertEqual((planned["pairs_found"], finished["merged"], self.merged()), (0, 0, {}))

    def test_season_club_and_beneficiary_cannot_separate_a_players_attempts(self):
        from vega.panna.reconcile import _SPLIT_APPEARANCES

        self.mislinked()
        old = self.league("Previous", 2025)
        earlier = self.match(old, self.home, self.away, date(2025, 3, 5), (1, 1), "opta")
        other = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=11), (1, 1), "opta")
        for season, game, team, opponent in ((2025, earlier, self.home, self.away), (2026, other, self.away, self.home)):
            self.plays(game, self.stays, 6, club=team, minutes=76)
            self.x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, minutes_played)
                      VALUES (%s, %s, %s, %s, 76)""", season, game, team, self.stays)
            self.x("""INSERT INTO core.match_actions(season_id, match_id, team_id, player_id, ordinal)
                      VALUES (%s, %s, %s, %s, 1)""", season, game, team, self.stays)
            for seq, credited in enumerate((team, opponent), 1):
                self.x("""INSERT INTO core.match_events(season_id, match_id, seq, team_id, player_id, event_type, is_own_goal)
                          VALUES (%s, %s, %s, %s, %s, 'goal', %s)""", season, game, seq, credited, self.stays, seq == 2)
        plan = self.db.execute(clubs.psycopg.sql.SQL("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ") + _SPLIT_APPEARANCES,
                               {"years": [2025], "player": self.stays}).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Temp Written Blocks"], 0)
        nodes = [plan]
        while nodes:
            node = nodes.pop()
            nodes.extend(node.get("Plans", []))
            table = node.get("Relation Name", "")
            if node["Actual Loops"] and table.endswith(("_s2021", "_s2025", "_s2026", "_archive")):
                self.assertTrue(table.endswith("_s2025"), table)
                self.assertLessEqual(node["Actual Rows"], 2)
        self.assertEqual(self.repair()["unhijack_repaired"], 1)
        owner = self.displaced()
        self.assertNotEqual(owner, self.stays)
        self.assertEqual(self.repair()["unhijack_repaired"], 0)
        for table in ("lineup_players", "player_match_stats", "opta_lineup_details", "match_actions"):
            with self.subTest(table=table):
                self.assertEqual(self.x(f"SELECT player_id FROM core.{table} WHERE match_id=ANY(%s)",
                                        [earlier, other]).fetchall(), [(owner,), (owner,)])
        self.assertEqual(self.x("SELECT team_id, player_id FROM core.match_events ORDER BY season_id, seq").fetchall(),
                         [(team, owner) for team in (self.home, self.away, self.away, self.home)])

    def test_score_and_shot_only_files_still_follow_their_own_provider(self):
        self.mislinked()
        solo = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=11), (0, 1), "opta")
        mixed = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=10), (0, 1), "both")
        for game in (solo, mixed):
            self.x("""INSERT INTO core.match_events(season_id, match_id, seq, team_id, player_id, event_type)
                      VALUES (2026, %s, 1, %s, %s, 'goal')""", game, self.away, self.stays)
            self.x("""INSERT INTO core.shots(season_id, match_id, shot_no, team_id, player_id)
                      VALUES (2026, %s, 1, %s, %s)""", game, self.away, self.stays)
            self.x("""INSERT INTO ops.family_provenance(match_id, family, provider)
                      VALUES (%s, 'events', %s), (%s, 'shots', 'opta')""", game, "opta" if game == solo else "pitchapi", game)
        for game, team in ((solo, self.away), (mixed, self.away), (self.tie, self.home)):
            self.x("""INSERT INTO ops.opta_goal_figures(season_id, match_id, player_id, team_id, goals, own_goals)
                      VALUES (2026, %s, %s, %s, 1, 0)""", game, self.stays, team)
        self.assertEqual(self.repair()["unhijack_repaired"], 1)
        owner = self.displaced()
        self.assertEqual(dict(self.x("SELECT match_id, player_id FROM ops.opta_goal_figures")),
                         {solo: owner, mixed: self.stays, self.tie: self.stays})
        self.assertEqual(self.x("SELECT player_id FROM core.match_events ORDER BY match_id").fetchall(), [(owner,), (self.stays,)])
        self.assertEqual(self.x("SELECT player_id FROM core.shots ORDER BY match_id").fetchall(), [(owner,), (owner,)])
        self.assertEqual(self.one("SELECT count(*) FROM ops.resource_versions WHERE resource_kind='match' AND resource_id=ANY(%s)",
                                  [solo, mixed]), 2)

    def test_birth_date_and_foot_follow_the_same_person_as_their_sources(self):
        self.mislinked()
        self.key("player", "transfermarkt", self.stays, "129")
        self.assertEqual(self.repair()["unhijack_repaired"], 1)
        profile = "SELECT birth_date, birth_date_source_url, preferred_foot, preferred_foot_source_url FROM core.players WHERE id=%s"
        self.assertEqual(self.x(profile, self.stays).fetchone(), (date(1998, 6, 2), "https://example.org/ilan", None, None))
        self.assertEqual(self.x(profile, self.displaced()).fetchone(),
                         (date(1989, 12, 1), "https://example.org/luc", "left", "https://example.org/luc"))

    def _repair_during(self, before_insert, change):
        attempts = []

        class Cursor(clubs.psycopg.Cursor):
            def execute(cur, query, *args, **kwargs):
                stmt = str(query)
                target = ("INSERT INTO core.players(" in stmt if before_insert else
                          "FROM core.players WHERE id = ANY(%s)" in stmt and "FOR UPDATE" in stmt)
                if not attempts and target:
                    attempts.append(True)
                    with clubs.psycopg.connect(clubs.DSN, autocommit=True) as concurrent:
                        concurrent.execute("SET lock_timeout='125ms'")
                        try:
                            change(concurrent)
                        except clubs.psycopg.errors.LockNotAvailable:
                            pass
                return super().execute(query, *args, **kwargs)
        self.db.cursor_factory = Cursor
        result = self.repair()
        self.assertTrue(attempts)
        return result

    def test_split_rechecks_late_positive_shirt_conflict(self):
        self.mislinked()
        result = self._repair_during(False, lambda other: other.execute(
            "UPDATE core.lineup_players SET shirt_number=41 WHERE match_id=%s AND player_id=%s", (self.tie, self.stays)))
        self.assertEqual((result["unhijack_repaired"], self.displaced(), self.merged()), (0, self.stays, {}))

    def test_displaced_key_is_held_until_its_appearances_are_moved(self):
        self.mislinked()
        fourth = self.player("Another", "pitchapi")
        result = self._repair_during(True, lambda other: other.execute(
            "UPDATE core.provider_ids SET entity_id=%s WHERE provider='opta' AND provider_key='displaced'", (fourth,)))
        self.assertEqual(result["unhijack_repaired"], 1)
        self.assertNotIn(self.displaced(), (fourth, self.stays))

    def test_a_late_second_match_key_protects_unconfirmed_events(self):
        self.mislinked()
        game = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=11), (0, 1), "opta")
        self.x("""INSERT INTO core.match_events(season_id, match_id, seq, team_id, player_id, event_type)
                  VALUES (2026, %s, 1, %s, %s, 'goal')""", game, self.away, self.stays)
        result = self._repair_during(True, lambda other: other.execute(
            """INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
               VALUES ('match','pitchapi','second_match_key',%s)""", (game,)))
        self.assertEqual(result["unhijack_repaired"], 1)
        self.assertEqual(self.one("SELECT player_id FROM core.match_events WHERE match_id=%s", game), self.stays)

    def test_split_rechecks_late_joint_opta_sheet(self):
        self.mislinked()

        def joint(other):
            for player in (self.gone, self.stays):
                other.execute("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id)
                                 VALUES (2026, %s, %s, %s)""", (self.tie, self.home, player))

        result = self._repair_during(False, joint)
        self.assertEqual((result["unhijack_repaired"], self.displaced(), self.merged()), (0, self.stays, {}))

    def _competing_names(self):
        self.plays(self.told, self.gone, 20)
        self.plays(self.tie, self.stays, 20)
        rival = self.player("Ilan Daf", "opta")
        self.plays(self.told, rival, 20)
        return rival

    def test_reverse_tie_is_not_decided_by_the_database_id(self):
        rival = self._competing_names()
        self.plays(self.tie, rival, 20)
        self.assertEqual(self.repair(dry_run=True)["pairs_found"], 0)
        self.assertEqual(self.repair()["merged"], 0)
        self.assertEqual(self.merged(), {})

    def test_a_weaker_identifier_cannot_reclaim_the_winner_on_retry(self):
        self._competing_names()
        self._assert_winning_key_survives()

    def test_an_alias_with_three_matches_cannot_replace_the_four_match_winner(self):
        rival = self._competing_names()
        for day in (16, 17):
            game = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=day), (0, 0), "pitchapi")
            for player in self.stays, self.gone, rival:
                self.plays(game, player, 20)
        self._assert_winning_key_survives()

    def _assert_winning_key_survives(self):
        key = self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type='player' AND entity_id=%s", self.gone)
        self.assertEqual(self.repair()["merged"], 1)
        self.assertEqual(self.merged(), {self.gone: self.stays})
        retry = self.repair()
        self.assertEqual(self.one("""SELECT provider_key FROM core.provider_ids WHERE entity_type='player'
                                  AND provider='opta' AND entity_id=%s AND is_current""", self.stays), key)
        self.assertEqual(retry["merged"], 0)

    def test_contradictory_minutes_cannot_downgrade_a_pending_namesake_review_to_a_reclaim(self):
        self.mislinked()
        self.x("UPDATE core.players SET name='Ilan Daf', birth_date=NULL")
        old = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=9), (0, 0), "opta")
        self.x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, minutes_played)
                  VALUES (2026, %s, %s, %s, 60)""", old, self.away, self.stays)
        self.x("UPDATE core.player_match_stats SET minutes_played=55 WHERE player_id=%s", self.stays)
        plan = self.repair(dry_run=True)
        result = self.repair()
        self.assertEqual((plan["by_reclaim"], result["merged"], self.displaced()), (0, 0, self.stays))
        self.assertEqual(self.one("SELECT count(*) FROM ops.identity_review WHERE reason='UNHIJACK_INCONCLUSIVE_OTHER_CLUB'"), 1)

    def test_a_matching_starter_flag_without_minutes_is_not_a_measured_slot(self):
        self.mislinked()
        self.x("UPDATE core.player_match_stats SET minutes_played=NULL")
        plan = self.repair(dry_run=True)
        result = self.repair()
        self.assertEqual((plan["unhijack_found"], result["unhijack_repaired"], self.displaced()), (0, 0, self.stays))


class AppearanceClaims(Base):
    def _game(self, days, *players):
        game = self.match(self.league_, self.home, self.away, TODAY - timedelta(days=days), (1, 0), "pitchapi")
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'lineups','pitchapi')", game)
        for player in players:
            self.plays(game, player, 10)
        return game

    def _appearance(self, game, key, name):
        return dict(player_id=key, player_name=name, vega_match_id=game, vega_team_id=self.home, shirt_number=10)

    def test_removing_a_tied_claim_lets_the_unique_match_proceed(self):
        from vega.panna.reconcile import reconcile_players_for_appearances

        exact = self.player("Alex James Walker", "pitchapi")
        rival = self.player("Alex Paul Walker", "pitchapi")
        apps = [self._appearance(self._game(day, exact, rival), "a", "Alex Walker") for day in (8, 9)]
        apps.append(self._appearance(self._game(10, exact), "b", "Alex James Walker"))
        before = self.one("SELECT count(*) FROM core.players")
        for rows in (apps, list(reversed(apps))):
            with self.roles(), self.db.transaction(force_rollback=True):
                found = reconcile_players_for_appearances(self.db, rows, {}, set())
                self.assertNotIn("a", found)
                self.assertEqual(found["b"], exact)
                self.assertEqual(self.one("SELECT count(*) FROM core.players"), before)

    def test_a_rejected_full_name_pair_cannot_reappear_through_lineup_matching(self):
        from test_reep_audit_lot3_e2e import _write_reep_snapshot
        from vega.panna import reep
        from vega.panna.reconcile import reconcile_players_for_appearances

        for i, second_name in enumerate(("Iago Aspas", "Paul Green")):
            with self.subTest(second_name=second_name), tempfile.TemporaryDirectory() as td:
                p = self.player("Iago Aspas", "pitchapi")
                tm = self.key("player", "transfermarkt", p, str(20001 + i))
                key = "optap990000000000000000" + str(i + 1)
                index = reep.build_reep_index(_write_reep_snapshot(
                    Path(td) / "bridge",
                    entities=[{"reep_id": "name", "entity_type": "player", "display_name": "Iago Aspas", "gender": "men"}],
                    bridges=[{"reep_id": "name", "entity_type": "player", "provider": provider, "external_id": value}
                             for provider, value in (("opta", key), ("transfermarkt", tm))]))
                rows = [self._appearance(self._game(8 + i * 2, p), key, "Iago Aspas"),
                        self._appearance(self._game(9 + i * 2, p), key, second_name)]
                for batch in (rows, list(reversed(rows))):
                    with self.roles(), self.db.transaction(force_rollback=True):
                        result = reconcile_players_for_appearances(self.db, batch, {}, set(), reep_index=index)
                        self.assertEqual(result.get(key) == p, second_name == "Iago Aspas")
                        self.assertEqual(self.one("SELECT count(*) FROM ops.reep_links WHERE target_key=%s AND status='active'", key),
                                         int(second_name == "Iago Aspas"))


if __name__ == "__main__":
    unittest.main()
