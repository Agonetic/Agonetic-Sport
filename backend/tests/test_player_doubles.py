"""A player stored under two records becomes one at night (docs/audits/2026-12-28/FAILURE_MODES_PLAYER_TWO_RECORDS.md, PD-1 to PD-11).

A disposable PostgreSQL 18, the collector's and the calculator's own roles, and the night's own command."""

import contextlib
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import sys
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
    def test_pd1_one_number_in_one_club_and_season(self):
        done = self.settle()
        self.assertEqual((done["found"], done["joined"], done["held"], done["unsure"]), (1, 1, [], []), done)
        self.assertEqual(done["pairs"], [{"gone": self.gone, "stays": self.stays, "was": "I. Daf", "is": "Ilan Daf"}])
        self.assertEqual(self.merged(), {self.gone: self.stays})
        self.assertEqual(sorted(m for (m,) in self.x("SELECT match_id FROM core.player_match_stats WHERE player_id = %s", self.stays)), sorted((self.told, self.tie)))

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

    def test_pd3_two_birth_dates(self):
        self.x("UPDATE core.players SET birth_date = CASE id WHEN %s THEN date '1999-05-01' ELSE date '2004-05-01' END WHERE id IN (%s, %s)", self.gone, self.gone, self.stays)
        self.assertLeft()

    def test_pd4_two_matches_on_one_day(self):
        other = self.match(self.league_, self.away, self.home, TODAY - timedelta(days=5), (0, 0), "pitchapi")
        self.plays(other, self.stays, 20)
        self.assertLeft(unsure=1)

    def test_pd4_a_match_held_twice_is_one_match(self):
        twin = self.match(self.cup, self.home, self.away, TODAY - timedelta(days=5), (2, 0), "pitchapi")
        self.plays(twin, self.stays, 20)
        done = self.settle()
        self.assertEqual((done["joined"], done["unsure"], self.merged()), (1, [], {self.gone: self.stays}), done)

    def test_pd5_a_match_held_twice_gives_them_two_numbers_or_two_clubs(self):
        """Or no number: what one of its rows does not say proves nothing."""
        for worn, shirt, club in ((20, 8, "home"), (20, 0, "home"), (None, None, "home"), (20, 20, "away")):
            with self.subTest(worn=worn, shirt=shirt, club=club):
                self.setUp()
                self.plays(self.match(self.cup, self.home, self.away, TODAY - timedelta(days=12), (0, 0), "opta"), self.gone, 20)
                self.x("UPDATE core.lineup_players SET shirt_number = %s WHERE match_id = %s", worn, self.tie)
                self.plays(self.match(self.cup, self.home, self.away, TODAY - timedelta(days=5), (2, 0), "pitchapi"), self.stays, shirt, getattr(self, club))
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


class Nightly(Base):
    def run_cli(self, *argv):
        from vega.panna import __main__ as cli
        out = io.StringIO()
        with patch.object(cli, "run_sync", return_value={"status": "ok", "errors": 0, "identity_source": "disabled", "assets_processed": 1, "calendar_ready": True}):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(["--database-url", clubs.DSN, "--calc-database-url", clubs.DSN, *argv])
        return code, out.getvalue()

    def night(self):
        code, out = self.run_cli("--mode", "sync")
        return code, json.loads([line for line in out.splitlines() if line.startswith("{")][-1])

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
        code, out = self.run_cli("--mode", "repair-player-doubles", "--dry-run")
        plan = json.loads(out)
        self.assertEqual((code, plan["found"], plan["joined"], plan["held"], self.merged()), (0, 1, 0, [], {}), out)
        code, out = self.run_cli("--mode", "repair-player-doubles")
        self.assertEqual((code, self.merged()), (0, {self.gone: self.stays}), out)


if __name__ == "__main__":
    unittest.main()
