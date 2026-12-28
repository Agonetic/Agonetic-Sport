"""A knockout match without a round is no league match (docs/audits/2026-12-27/FAILURE_MODES_MATCH_WITHOUT_ROUND.md, NR-1 to NR-11).

A disposable PostgreSQL 18, the calculator that makes the tables and the night's step that asks for a past one. Written before the code."""

from datetime import date, timedelta
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import test_club_doubles as clubs  # noqa: E402

START = date(2021, 9, 16)
DOUBLE = ((0, 1), (2, 3), (2, 0), (3, 1), (0, 3), (1, 2), (1, 0), (3, 2), (0, 2), (1, 3), (3, 0), (2, 1))  # six days of two matches


class Base(clubs.Base):
    def setUp(self):
        super().setUp()
        self.edition = self.league("Conference League", 2021)
        self.four = [self.club(name) for name in ("Feyenoord", "Partizan", "Rennes", "Leicester")]

    def play(self, home, away, day, score, name=None):
        """A finished match; `name`: its round's, stored as the collector stores it."""
        from vega.store import round_stage
        match = self.match(self.edition, home, away, day, score, "pitchapi")
        if name:
            found = self.one("""INSERT INTO core.rounds(competition_season_id, name, stage) VALUES (%s, %s, %s)
                                ON CONFLICT (competition_season_id, name) DO UPDATE SET name = EXCLUDED.name RETURNING id""", self.edition, name, round_stage(name))
            self.x("UPDATE core.matches SET round_id = %s WHERE id = %s", found, match)
        return match

    def phase(self, start=START, name="{}", unnamed=()):
        """The league phase: each club has six matches. `unnamed`: the places of the matches without a round. Its last day."""
        for i, (home, away) in enumerate(DOUBLE):
            day = start + timedelta(days=14 * (i // 2))
            self.play(self.four[home], self.four[away], day, (1, 0), None if i in unnamed or name is None else name.format(i // 2 + 1))
        return day

    def made(self):
        self.dirty(self.edition)
        return {club: played for club, (played, _) in self.table(self.edition).items()}

    def every(self, played):
        return dict.fromkeys(self.four, played)


class OneTable(Base):
    def test_nr1_the_return_leg(self):
        self.phase()
        a, b, c, d = self.four
        for home, away, day, name in ((b, a, date(2022, 3, 10), "1/8"), (c, d, date(2022, 3, 10), "1/8"), (d, c, date(2022, 3, 17), "1/8"), (a, b, date(2022, 3, 17), None)):
            self.play(home, away, day, (3, 1), name)
        self.assertEqual(self.made(), self.every(6))

    def test_nr2_the_last_league_day(self):
        last = self.phase(unnamed=(10,))
        self.play(self.four[0], self.four[1], last + timedelta(days=6), (3, 1), "1/8")
        self.assertEqual(self.made(), self.every(6))

    def test_nr3_no_round_known(self):
        last = self.phase(name=None)
        self.x("UPDATE core.matches SET match_date = %s WHERE id = (SELECT max(id) FROM core.matches WHERE competition_season_id = %s)", last + timedelta(days=60), self.edition)
        self.assertEqual(self.made(), self.every(6))

    def test_nr4_two_tournaments_a_season(self):
        last = self.phase()
        self.play(self.four[0], self.four[1], last + timedelta(days=10), (3, 1), "1/2")
        self.play(self.four[0], self.four[2], last + timedelta(days=14), (3, 1), "final")
        self.phase(start=last + timedelta(days=30), name=None)
        self.assertEqual(self.made(), self.every(12))

    def test_nr5_a_round_that_names_a_final_or_a_third_place(self):
        last = self.phase(name="Clausura - Round {}")
        self.play(self.four[0], self.four[1], last + timedelta(days=5), (3, 1), "Clausura - 8th Finals")
        self.play(self.four[2], self.four[3], last + timedelta(days=40), (3, 1), "bronze")
        self.assertEqual(self.made(), self.every(6))

    def test_nr6_a_league_match_in_a_knockout_week(self):
        last = self.phase()
        self.play(self.four[0], self.four[1], last + timedelta(days=30), (3, 1), "1/8")
        self.play(self.four[0], self.four[2], last + timedelta(days=31), (3, 1), "7")
        self.play(self.four[1], self.four[3], last + timedelta(days=32), (3, 1))
        self.assertEqual(self.made(), self.every(7))

    def test_nr7_a_qualifier(self):
        self.play(self.four[0], self.four[1], START - timedelta(days=40), (3, 1), "Qualifying")
        self.play(self.four[1], self.four[0], START - timedelta(days=33), (3, 1))
        self.phase()
        self.assertEqual(self.made(), self.every(6))

    def test_nr9_a_club_with_no_league_match(self):
        last = self.phase()
        late = self.club("Marseille")
        self.x("INSERT INTO agg.standings(competition_season_id, team_id, position, played, won, drawn, lost, goals_for, goals_against, points) VALUES (%s, %s, 5, 1, 0, 0, 1, 1, 3, 0)",
               self.edition, late)
        self.play(self.four[0], self.four[1], last + timedelta(days=60), (3, 1), "1/8")
        self.play(self.four[2], late, last + timedelta(days=60), (3, 1))
        self.assertEqual(self.made(), self.every(6))

    def test_nr10_the_pass_by_club(self):
        last = self.phase()
        self.assertEqual(self.made(), self.every(6))
        self.play(self.four[0], self.four[1], last + timedelta(days=60), (3, 1), "1/8")
        self.play(self.four[1], self.four[0], last + timedelta(days=67), (3, 1))
        self.x("INSERT INTO ops.dirty_scopes(scope_kind, competition_season_id, team_id) VALUES ('team_season', %s, %s), ('team_season', %s, %s)",
               self.edition, self.four[0], self.edition, self.four[1])
        self.assertEqual({club: played for club, (played, _) in self.table(self.edition).items()}, self.every(6))


class PastTable(Base):
    """NR-8: production, 27 December 2026. The table was made on 4 December with the match in it, and nothing asks for a past one."""

    def setUp(self):
        super().setUp()
        last = self.phase()
        a, b = self.four[:2]
        self.play(b, a, last + timedelta(days=60), (2, 5), "1/8")
        self.play(a, b, last + timedelta(days=67), (3, 1))
        self.assertEqual(self.made(), self.every(6))
        self.x("UPDATE agg.standings SET played = 7 WHERE competition_season_id = %s AND team_id = ANY(%s)", self.edition, [a, b])

    def asked(self):
        return [edition for (edition,) in self.x("SELECT competition_season_id FROM ops.dirty_scopes WHERE scope_kind = 'competition_season'").fetchall()]

    def test_nr8_the_night_asks_for_it_once(self):
        before = self.state()
        plan = self.settle(dry_run=True)
        self.assertEqual((plan["tables"], self.asked()), ([{"edition": self.edition, "league": "Conference League 2021/2022", "too_many": 2}], []), plan)
        done = self.settle()
        self.assertEqual((done["found"], [t["edition"] for t in done["tables"]], self.asked()), (0, [self.edition], [self.edition]), done)
        self.assertEqual({club: played for club, (played, _) in self.table(self.edition).items()}, self.every(6))
        self.assertEqual((self.settle()["tables"], self.asked(), self.state()), ([], [], before))

    def test_nr11_a_match_too_many_that_nothing_explains(self):
        self.x("UPDATE agg.standings SET played = 8 WHERE competition_season_id = %s AND team_id = %s", self.edition, self.four[2])
        self.assertEqual((self.settle()["tables"], self.asked()), ([], []))


if __name__ == "__main__":
    unittest.main()
