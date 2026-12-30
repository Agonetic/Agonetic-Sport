"""Only the pairs a person has checked are joined, and past seasons are counted again (docs/audits/2026-12-28/FAILURE_MODES_CHECKED_PAIRS.md).

A disposable PostgreSQL 18, the collector's and the calculator's own roles, and the calculator that makes the sums and the tables."""

from datetime import date
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import test_club_doubles as clubs  # noqa: E402


class Players(clubs.Base):
    """One club in a league (PitchAPI) and a cup (Opta): the cup's players have a record of their own."""

    def setUp(self):
        super().setUp()
        self.leagues = {season: self.league("Championnat", season) for season in (2021, 2025)}
        self.cups = {season: self.league("Coupe", season) for season in (2021, 2025)}
        self.home, self.away = self.club("Amiens"), self.club("Pau")
        self.kept = {name: self.player(name, "pitchapi") for name in ("Ilan Daf", "Muhammet Demir")}
        self.left = {name: self.player(name, "opta") for name in ("I. Daf", "M. Demir")}
        for season in (2021, 2025):
            told = self.match(self.leagues[season], self.home, self.away, date(season, 9, 1), (1, 0), "pitchapi")
            cup = self.match(self.cups[season], self.home, self.away, date(season, 11, 15), (2, 0), "opta")
            for shirt, player in enumerate(self.kept.values(), 60):
                self.plays(season, told, player, shirt)
            for shirt, player in enumerate(self.left.values(), 10):
                self.plays(season, cup, player, shirt)
            self.cup = cup
        self.x("UPDATE core.matches SET first_finished_at = match_date")

    def player(self, name, provider):
        found = self.one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", name)
        self.key("player", provider, found)
        return found

    def plays(self, season, match, player, shirt):
        self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number) VALUES (%s, %s, %s, %s, true, %s)", season, match, self.home, player, shirt)
        self.x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, touches) VALUES (%s, %s, %s, %s, 90, 1, 40)", season, match, self.home, player)

    def repair(self, dry_run=False, **only):
        from vega.panna.reconcile import repair_duplicate_players
        with self.roles() as calc:
            return repair_duplicate_players(self.db, calc_conn=calc, dry_run=dry_run, **only)

    def calculate(self):
        from vega import calculator
        with self.roles() as calc:
            calculator.process_dirty(calc)

    def sums(self, player):
        """{(edition, minutes)} of a player in the calculator's sums."""
        return set(self.x("SELECT competition_season_id, minutes FROM agg.player_season_stats WHERE player_id = %s", player).fetchall())

    def merged(self):
        return dict(self.x("SELECT id, merged_into FROM core.players WHERE merged_into IS NOT NULL").fetchall())

    def test_selected_player_does_not_clean_a_previous_unrelated_merge(self):
        for edition in (*self.leagues.values(), *self.cups.values()):
            self.dirty(edition)
        self.calculate()
        old, old_kept = self.left["M. Demir"], self.kept["Muhammet Demir"]
        self.x("UPDATE core.players SET merged_into = %s WHERE id = %s", old_kept, old)
        before = self.sums(old)
        self.assertEqual(len(before), 2)
        pair = {self.left["I. Daf"]: self.kept["Ilan Daf"]}
        for selected in ({}, {old: self.kept["Ilan Daf"]}, pair):
            self.repair(dry_run=True, only=selected)
            self.repair(only=selected)
            self.assertEqual(self.sums(old), before)
        self.assertEqual(self.merged(), {old: old_kept, **pair})
        self.repair(only={old: old_kept})
        self.assertEqual(self.sums(old), set())

    def test_the_search_finds_both(self):
        self.assertEqual(self.repair(dry_run=True)["pairs_found"], 2)

    def test_only_the_checked_pair_is_joined(self):
        one, other = self.left["I. Daf"], self.left["M. Demir"]
        empty = self.player("Banc Muet", "pitchapi")
        self.x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, xg) VALUES (2025, %s, %s, %s, 0)", self.cup, self.home, empty)
        done = self.repair(only={one: self.kept["Ilan Daf"]})
        self.assertEqual((done["merged"], done["not_found"], done["phantom_pms_deleted"]), (1, [], 0), done)
        self.assertEqual(self.merged(), {one: self.kept["Ilan Daf"]})
        self.assertEqual(self.one("SELECT count(*) FROM core.lineup_players WHERE player_id = %s", other), 2)
        self.assertEqual(self.one("SELECT count(*) FROM core.player_match_stats WHERE player_id = %s", empty), 1)

    def test_a_pair_the_search_does_not_find_is_said_and_left(self):
        wrong = {self.left["M. Demir"]: self.kept["Ilan Daf"]}
        done = self.repair(only=wrong)
        self.assertEqual((done["merged"], done["not_found"]), (0, [list(*wrong.items())]), done)
        self.assertEqual(self.merged(), {})

    def test_past_seasons_are_counted_with_the_player_who_stays(self):
        for edition in (*self.leagues.values(), *self.cups.values()):
            self.dirty(edition)
        self.calculate()
        one, kept = self.left["I. Daf"], self.kept["Ilan Daf"]
        self.assertEqual(self.sums(one), {(edition, 90) for edition in self.cups.values()})
        # A past table can hold a club whose matches the base no longer has: it stays as it is.
        gone = self.club("Club parti")
        self.x("""INSERT INTO agg.standings(competition_season_id, team_id, position, played, won, drawn, lost, goals_for, goals_against, points)
                  VALUES (%s, %s, 3, 9, 1, 1, 7, 5, 20, 4)""", self.cups[2021], gone)
        self.repair(only={one: kept})
        self.calculate()
        self.assertEqual(self.sums(one), set())
        self.assertEqual(self.sums(kept), {(edition, 90) for edition in (*self.leagues.values(), *self.cups.values())})
        self.assertEqual(self.one("SELECT played FROM agg.standings WHERE team_id = %s", gone), 9)

    def test_twice_writes_nothing_more(self):
        pair = {self.left["I. Daf"]: self.kept["Ilan Daf"]}
        self.repair(only=pair)
        self.calculate()
        before = self.state(), self.merged(), self.x("SELECT * FROM core.lineup_players ORDER BY match_id, player_id").fetchall()
        done = self.repair(only=pair)
        self.assertEqual(done["merged"], 0, done)
        self.assertEqual((self.state(), self.merged(), self.x("SELECT * FROM core.lineup_players ORDER BY match_id, player_id").fetchall()), before)
        self.assertEqual(self.x("SELECT scope_kind::text, player_id, competition_season_id FROM ops.dirty_scopes WHERE scope_kind <> 'cohort'").fetchall(), [])


class Competitions(clubs.Base):
    """The Irish league under two records: Opta's holds the old seasons."""

    def setUp(self):
        super().setUp()
        self.x("INSERT INTO core.countries(code) VALUES ('ISL'), ('ENG') ON CONFLICT DO NOTHING")
        self.kept, self.left = {}, {}
        for name, seconds, country, opta in (("Premier Division", "Irish Premier", "IRL", "Irish_Premier"), ("Besta deild", "Icelandic Premier", "ISL", "Icelandic_Premier")):
            now = self.league(name, 2025)
            stays = self.one("SELECT competition_id FROM core.competition_seasons WHERE id = %s", now)
            self.x("UPDATE core.competitions SET country_code = %s WHERE id = %s", country, stays)
            leaves = self.one("INSERT INTO core.competitions(name, kind) VALUES (%s, 'league') RETURNING id", seconds)
            self.key("competition", "opta", leaves, opta)
            self.kept[country], self.left[country] = stays, leaves
            clubs_ = [self.club(f"{country} {i}", country) for i in range(4)]
            self.match(now, clubs_[0], clubs_[1], date(2025, 9, 1), (1, 0), "pitchapi")
            for season in (2021, 2025):
                edition = self.one("INSERT INTO core.competition_seasons(competition_id, season_id, native_label) VALUES (%s, %s, %s) RETURNING id", leaves, season, str(season))
                self.match(edition, clubs_[0], clubs_[1], date(season, 9, 20), (2, 1), "opta")
                self.match(edition, clubs_[2], clubs_[3], date(season, 9, 21), (0, 0), "opta")
                self.dirty(edition)
        self.x("UPDATE core.matches SET first_finished_at = match_date")
        self.table(edition)

    def repair(self, dry_run=False, **only):
        from vega.panna.reconcile import repair_duplicate_entities
        with self.roles() as calc:
            return repair_duplicate_entities(self.db, calc_conn=calc, dry_run=dry_run, **only)

    def edition(self, country, season):
        return self.one("SELECT id FROM core.competition_seasons WHERE competition_id = %s AND season_id = %s", self.kept[country], season)

    def test_a_past_edition_without_a_peer_keeps_its_publication(self):
        previous = self.one("SELECT id FROM core.competition_seasons WHERE competition_id=%s AND season_id=2021", self.left["IRL"])
        absent = self.club("Former club")
        self.x("""INSERT INTO agg.standings(competition_season_id, team_id, position, played, won, drawn, lost, goals_for, goals_against, points)
                  VALUES (%s, %s, 8, 9, 1, 1, 7, 5, 20, 4)""", previous, absent)
        published = self.table(previous)
        self.assertEqual(len(published), 5)
        for dry in (True, False, False):
            self.repair(only={self.left["IRL"]: self.kept["IRL"]}, dry_run=dry)
            self.assertEqual(self.table(previous if dry else self.edition("IRL", 2021)), published)

    def test_a_partial_or_adjusted_table_cannot_be_joined_into_an_existing_edition(self):
        previous = self.one("SELECT id FROM core.competition_seasons WHERE competition_id=%s AND season_id=2025", self.left["IRL"])
        target = self.edition("IRL", 2025)
        for column in ("points", "goals_for", "played"):
            self.x(f"UPDATE agg.standings SET {column}={column}+1 WHERE competition_season_id=%s", previous)
            before = self.table(previous), self.table(target)
            for dry in (True, False):
                done = self.repair(only={self.left["IRL"]: self.kept["IRL"]}, dry_run=dry)
                self.assertEqual((done["competitions_merged"], done["competitions_found"]), (0, 0), done)
                self.assertEqual((self.table(previous), self.table(target)), before)
                self.assertIsNone(self.edition("IRL", 2021))
            self.x(f"UPDATE agg.standings SET {column}={column}-1 WHERE competition_season_id=%s", previous)
        self.x("UPDATE core.matches SET match_date=NULL WHERE competition_season_id=%s", previous)
        done = self.repair(only={self.left["IRL"]: self.kept["IRL"]})
        self.assertEqual(done["competitions_merged"], 0)

    def test_replacement_is_published_before_the_old_edition_retires(self):
        self.repair(only={self.left["IRL"]: self.kept["IRL"]})
        self.assertEqual([r[0] for r in self.x("SELECT played FROM agg.standings WHERE competition_season_id=%s ORDER BY played",
                                              self.edition("IRL", 2025)).fetchall()], [1, 1, 2, 2])

    def test_the_checked_league_keeps_the_dates_of_its_old_name(self):
        self.x("""INSERT INTO core.entity_names(entity_type, entity_id, name, normalized, kind, source, valid_from, valid_to)
                  VALUES ('competition',%s,'Former name','formername','alias','vega','1953-01-01','1990-05-01')""", self.left["IRL"])
        self.repair(only={self.left["IRL"]: self.kept["IRL"]})
        self.assertEqual(self.x("""SELECT entity_id, valid_from::text, valid_to::text FROM core.entity_names
                                   WHERE entity_type='competition' AND name='Former name'""").fetchall(),
                         [(self.kept["IRL"], "1953-01-01", "1990-05-01")])

    def test_the_checked_league_takes_its_old_seasons_and_their_tables(self):
        done = self.repair(only={self.left["IRL"]: self.kept["IRL"]})
        self.assertEqual((done["competitions_merged"], done["not_found"]), (1, []), done)
        self.assertEqual(sorted(p for _, p in self.table(self.edition("IRL", 2021)).values()), [0, 1, 1, 3])
        self.assertEqual(sorted(n for n, _ in self.table(self.edition("IRL", 2025)).values()), [1, 1, 2, 2])
        self.assertEqual(self.one("SELECT count(*) FROM core.competitions WHERE id = %s", self.left["ISL"]), 1)
        self.assertIsNone(self.edition("ISL", 2021))

    def guard(self):
        """The Opta import's own check before it writes: what it counts, or what stops it."""
        from vega.panna.identity_guard import IdentityChanged, require_preserved
        try:
            report = require_preserved(self.db)
            self.x("RESET vega.native_identity_batch")
        except IdentityChanged as stopped:
            return "stopped", stopped.report["opta_keys_lost"]
        return "goes on", report["opta_keys_lost"]

    def owner(self, key):
        return self.x("SELECT entity_id, is_current FROM core.provider_ids WHERE entity_type = 'competition' AND provider = 'opta' AND provider_key = %s", key).fetchone()

    def test_the_import_goes_on_after_a_league_is_joined(self):
        # 28 December 2026: three leagues joined at night, and the next import stopped on their three Opta keys, moved by no merge it knew.
        from vega.panna.identity_guard import baseline_report
        baseline_report(self.db, create=True)
        self.assertEqual(self.guard(), ("goes on", 0))
        self.repair(only={self.left["IRL"]: self.kept["IRL"]})
        self.assertEqual(self.owner("Irish_Premier"), (self.kept["IRL"], True))
        self.assertEqual(self.guard(), ("goes on", 0))
        self.assertEqual(self.x("SELECT provider_key, entity_id, is_current, actor FROM ops.identity_corrections").fetchall(), [("Irish_Premier", self.kept["IRL"], True, "repair-entities")])
        # The same key on another league afterwards is still what the check is there for.
        self.x("UPDATE core.provider_ids SET entity_id = %s WHERE entity_type = 'competition' AND provider_key = 'Irish_Premier'", self.kept["ISL"])
        self.assertEqual(self.guard(), ("stopped", 1))

    def test_the_leagues_joined_before_are_recorded_once(self):
        from vega.panna.identity_guard import baseline_report
        record = next((ROOT / "sql").glob("*_joined_leagues_recorded.sql")).read_text()
        baseline_report(self.db, create=True)
        # As the repair left them until 28 December 2026: joined, and nothing recorded.
        self.repair(only={self.left["IRL"]: self.kept["IRL"]})
        self.x("DELETE FROM ops.identity_corrections")
        self.x("UPDATE core.provider_ids SET entity_id = %s WHERE entity_type = 'competition' AND provider = 'opta' AND provider_key = 'Icelandic_Premier'", self.kept["ISL"])
        self.assertEqual(self.guard(), ("stopped", 2))
        for _ in range(2):
            with self.db.transaction():
                self.x(record)
            # The Icelandic key moved while its league is still there: no merge explains it, so it still stops the import.
            self.assertEqual(self.guard(), ("stopped", 1))
            self.assertEqual(self.x("SELECT provider_key, entity_id, is_current FROM ops.identity_corrections").fetchall(), [("Irish_Premier", self.kept["IRL"], True)])

    def test_no_club_or_match_is_joined_on_the_way(self):
        # Two records of one club, which the next stage of the whole repair joins.
        a, b = self.club("Leicester City", "ENG", pitchapi="t_lei"), self.club("Leicester City FC", "ENG", opta="op_lei")
        self.assertEqual(self.repair(dry_run=True)["teams_found"], 1)
        self.repair(only={self.left["IRL"]: self.kept["IRL"]})
        self.assertEqual(self.x("SELECT id, merged_into FROM core.teams WHERE id = ANY(%s) ORDER BY id", [a, b]).fetchall(), [(a, None), (b, None)])

    def test_a_dry_run_says_and_writes_nothing(self):
        before = self.state(), self.x("SELECT id, competition_id, season_id FROM core.competition_seasons ORDER BY id").fetchall()
        done = self.repair(dry_run=True, only={self.left["IRL"]: self.kept["IRL"], self.left["ISL"]: self.kept["IRL"]})
        self.assertEqual((done["competitions_found"], done["not_found"]), (1, [[self.left["ISL"], self.kept["IRL"]]]), done)
        self.assertEqual((self.state(), self.x("SELECT id, competition_id, season_id FROM core.competition_seasons ORDER BY id").fetchall()), before)


class Command(unittest.TestCase):
    def test_a_pair_badly_written_stops_before_the_base(self):
        import contextlib
        import io
        from unittest.mock import patch
        from vega.panna import __main__ as panna

        for mode in ("repair-duplicate-players", "repair-entities"):
            with self.subTest(mode=mode), patch.object(panna.psycopg, "connect") as base, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(panna.main(["--mode", mode, "--pair", "12:13", "--pair", "14"]), 1)
                base.assert_not_called()


if __name__ == "__main__":
    unittest.main()
