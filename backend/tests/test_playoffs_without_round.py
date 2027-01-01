"""The play-offs of a past season are no league matches (docs/audits/2026-12-28/FAILURE_MODES_PLAYOFFS_WITHOUT_ROUND.md, PO-1 to PO-23).

A disposable PostgreSQL 18, the calculator that makes the tables and the night's step that asks for a past one. Written before the code."""

from datetime import date, timedelta
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import test_club_doubles as clubs  # noqa: E402

START = date(2021, 8, 7)


def days(clubs, home=0):
    """Every club meets every other once: the matches, day by day."""
    ring = list(clubs)
    for n in range(len(ring) - 1):
        pairs = [(ring[i], ring[-1 - i]) for i in range(len(ring) // 2)]
        yield [pair[::-1] if (n + home) % 2 else pair for pair in pairs]
        ring[1:] = ring[-1:] + ring[1:-1]


class Base(clubs.Base):
    def setUp(self):
        super().setUp()
        self.edition = self.league("League One", 2021)
        self.eight = [self.club(f"Club {i}") for i in range(8)]

    def play(self, day, home, away, name=None, score=(2, 1)):
        return super().play(self.eight[home], self.eight[away], day, score, name)

    def tournament(self, start=START, places=range(8), named=None):
        """A single round robin, a day a week: seven matches a club of the eight. Its last day. `named`: the number of its first round."""
        for n, pairs in enumerate(days(places)):
            for home, away in pairs:
                self.play(start + timedelta(days=7 * n), home, away, named and str(named + n))
        return start + timedelta(days=7 * n)

    def before_last_day(self):
        *first, last = days(range(8))
        for n, pairs in enumerate(first):
            for home, away in pairs:
                self.play(START + timedelta(days=7 * n), home, away)
        return last

    def playoffs(self, day):
        """Two semi-finals in two legs and a final, five matches of the first four clubs."""
        for after, home, away in ((5, 0, 3), (6, 1, 2), (9, 3, 0), (10, 2, 1), (21, 0, 1)):
            self.play(day + timedelta(days=after), home, away)

    def made(self):
        self.dirty(self.edition)
        return self.played()

    def played(self):
        table = {club: played for club, (played, _) in self.table(self.edition).items()}
        return [table.get(club) for club in self.eight]


class BracketTest(unittest.TestCase):
    """PO-2 and PO-11 vary only the bracket. Check the exact matches excluded, not just totals per club."""

    def assertPlayoffs(self, ties):
        from vega.playoffs import Match, playoffs

        league = [(7 * n, home, away) for n, pairs in enumerate(days(range(8))) for home, away in pairs]
        games = league + [(league[-1][0] + after, home, away) for after, home, away in ties]
        for named in (False, True):
            with self.subTest(named=named):
                matches = [Match(i, START + timedelta(days=day), home, away, named and i < len(league))
                           for i, (day, home, away) in enumerate(games)]
                self.assertEqual(playoffs(matches), set(range(len(league), len(games))))

    def test_po2_byes_and_ties_in_three_matches(self):
        self.assertPlayoffs(((4, 3, 4), (8, 0, 4), (9, 1, 2), (12, 4, 0), (13, 2, 1), (16, 0, 4), (17, 1, 2), (30, 0, 1)))

    def test_po2_a_third_place(self):
        self.assertPlayoffs(((4, 2, 5), (4, 3, 4), (8, 0, 3), (9, 1, 2), (15, 3, 2), (16, 0, 1)))

    def test_po11_a_play_in_whose_loser_plays_again(self):
        play_in = ((4, 2, 3), (5, 4, 5), (8, 3, 4), (12, 0, 3), (13, 1, 2))
        self.assertPlayoffs((*play_in, (20, 0, 1)))
        self.assertPlayoffs((*play_in, (19, 3, 2), (20, 0, 1)))
        self.assertPlayoffs((*play_in, (20, 0, 1), (21, 3, 2)))

    def test_a_missing_fixture_elsewhere_keeps_the_extra_bracket(self):
        from vega.playoffs import Match, playoffs

        league = [(7 * n, h, a) for n, pairs in enumerate(days(range(8))) for h, a in pairs if {h, a} != {5, 6}]
        matches = [Match(i, START + timedelta(days=d), h, a, True) for i, (d, h, a) in enumerate(league)]
        knockouts = [(51, 0, 3), (52, 1, 2), (58, 3, 0), (59, 2, 1), (70, 0, 1)]
        games = [Match(i, START + timedelta(days=d), h, a, False) for i, (d, h, a) in enumerate(knockouts, len(league))]
        self.assertEqual(playoffs(matches + games), {m.id for m in games})

    def test_delayed_returns_can_look_like_a_final_and_third_place(self):
        from vega.playoffs import Match, playoffs

        delayed = [(1, 2), (3, 4), (1, 3), (2, 4), (5, 6), (6, 5)]
        for size in (6, 8):
            clubs = range(1, size + 1)
            omitted = delayed + ([(7, 8), (8, 7)] if size == 8 else [])
            league = [(h, a) for h in clubs for a in clubs if h != a and (h, a) not in omitted]
            for named in (True, False):
                with self.subTest(size=size, named=named):
                    games = [Match(i, START + timedelta(days=i), h, a, named and i <= len(league))
                             for i, (h, a) in enumerate(league + omitted, 1)]
                    self.assertEqual(playoffs(games[:len(league) + 5]), set())
                    self.assertEqual(playoffs(games), set())


class PastSeason(Base):
    def test_po3_between_two_tournaments(self):
        late = self.before_last_day()
        end = START + timedelta(days=42)
        at_the_end = sorted(late, key=lambda pair: not {0, 3} & set(pair))  # clubs 0 and 3 first: their semi-final is on the others' last day
        for n, (home, away) in enumerate(at_the_end):
            self.play(end + timedelta(days=0 if {home, away} & {0, 1, 2, 3} else 4), home, away)
        for after, home, away in ((4, 0, 3), (5, 1, 2), (16, 0, 1)):
            self.play(end + timedelta(days=after), home, away)
        self.tournament(start=end + timedelta(days=30))
        self.assertEqual(self.made(), [14] * 8)

    def test_po4_the_league_has_its_rounds(self):
        self.playoffs(self.tournament(named=1))
        self.assertEqual(self.made(), [7] * 8)

    def test_po4_a_final_in_two_legs(self):
        last = self.tournament(named=1)
        self.play(last + timedelta(days=6), 0, 1)
        self.play(last + timedelta(days=13), 1, 0)
        self.assertEqual(self.made(), [7] * 8)

    def test_po5_a_league_that_splits(self):
        for named in (None, 1):
            with self.subTest(rounds=bool(named)):
                self.x("DELETE FROM core.matches WHERE competition_season_id = %s", self.edition)
                last = self.tournament(named=named)
                end = self.tournament(start=last + timedelta(days=7), places=range(4), named=named and 8)
                # After the first three days, the group can look like semi-finals, third place and final.
                self.assertEqual(self.made(), [10] * 4 + [7] * 4)
                self.tournament(start=end + timedelta(days=14), places=range(4), named=named and 11)
                self.assertEqual(self.made(), [13] * 4 + [7] * 4)

    def test_po5_a_group_without_rounds_that_misses_its_last_matches(self):
        last = self.tournament(named=1)
        *first, end = days(range(6))
        for n, pairs in enumerate(first + [end[:1]]):
            for home, away in pairs:
                self.play(last + timedelta(days=7 * n + 7), home, away)
        self.assertEqual(self.made(), [7 + 5 if club in end[0] else 7 + 4 for club in range(6)] + [7] * 2)

    def test_po6_two_matches_of_a_club_put_off_to_the_end(self):
        for named in (None, 1):
            with self.subTest(rounds=bool(named)):
                self.x("DELETE FROM core.matches WHERE competition_season_id = %s", self.edition)
                last = self.tournament(named=named)
                for after, day in ((5, 2), (12, 4)):
                    self.x("""UPDATE core.matches SET match_date = %s, round_id = NULL
                              WHERE competition_season_id = %s AND match_date = %s AND %s IN (home_team_id, away_team_id)""",
                           last + timedelta(days=after), self.edition, START + timedelta(days=7 * day), self.eight[0])
                self.assertEqual(self.made(), [7] * 8)

    def test_po6_the_last_day_over_three_days(self):
        *first, late = days(range(8))
        for n, pairs in enumerate(first):
            for home, away in pairs:
                self.play(START + timedelta(days=7 * n + (24 if (n, home) == (2, pairs[0][0]) else 0)), home, away)
        for after, (home, away) in zip((42, 43, 43, 44), late):
            self.play(START + timedelta(days=after), home, away)
        self.assertEqual(self.made(), [7] * 8)

    def test_po8_most_matches_are_missing(self):
        self.tournament(places=range(4))
        last = self.tournament(start=START + timedelta(days=21), places=range(4))
        self.tournament(places=range(4, 8))
        self.playoffs(last)
        self.assertEqual(self.made(), [9, 9, 8, 8, 3, 3, 3, 3])

    def test_po9_three_matches_after_a_winter_break(self):
        """Without the three matches, and with those the base misses, every club has twelve: the number alone would leave them out."""
        last = self.tournament()
        early = ((70, 0, 3), (71, 1, 2), (75, 0, 1))
        for after, home, away in early:
            self.play(last + timedelta(days=after), home, away)
        known = {frozenset(pair) for pair in ((0, 3), (1, 2), (0, 1), (2, 3), (4, 5), (6, 7), (4, 6), (5, 7))}
        for n, pairs in enumerate(days(range(8), home=1)):
            for home, away in pairs:
                if frozenset((home, away)) not in known:
                    self.play(last + timedelta(days=77 + 7 * n), home, away)
        self.assertEqual(self.made(), [14, 14, 13, 13, 12, 12, 12, 12])

    def test_po10_a_cup(self):
        self.x("UPDATE core.competition_seasons SET cup_key = 'open-cups:england-cup:2021/2022' WHERE id = %s", self.edition)
        self.playoffs(self.tournament())
        self.assertEqual(self.made(), [10, 10, 9, 9, 7, 7, 7, 7])

    def test_po13_league_matches_the_same_days(self):
        """Two league matches of the last day beside a play-off that starts: no shape tells which is which."""
        late = self.before_last_day()
        end = START + timedelta(days=42)
        beside, rest = late[:2], late[2:]
        for home, away in rest:
            self.play(end - timedelta(days=4), home, away)
        for home, away in beside:
            self.play(end, home, away)
        out = [club for pair in rest for club in pair]
        self.play(end + timedelta(days=1), out[0], out[2])
        self.play(end + timedelta(days=6), out[0], beside[0][0])
        counts = [7] * 8
        for club in (out[0], out[2], out[0], beside[0][0]):
            counts[club] += 1
        self.assertEqual(self.made(), counts)

    def test_po14_a_league_match_without_a_round(self):
        for where in (0, 6):
            with self.subTest(day=where):
                self.x("DELETE FROM core.matches WHERE competition_season_id = %s", self.edition)
                self.tournament(named=1)
                self.x("UPDATE core.matches SET round_id = NULL WHERE id = (SELECT max(id) FROM core.matches WHERE competition_season_id = %s AND match_date = %s)",
                       self.edition, START + timedelta(days=7 * where))
                self.assertEqual(self.made(), [7] * 8)

    def test_po15_the_pass_by_club(self):
        self.playoffs(self.tournament())
        self.assertEqual(self.made(), [7] * 8)
        self.x("INSERT INTO ops.dirty_scopes(scope_kind, competition_season_id, team_id) VALUES ('team_season', %s, %s), ('team_season', %s, %s)",
               self.edition, self.eight[0], self.edition, self.eight[1])
        with mock.patch("vega.calculator.queue_edition") as whole:
            self.table(self.edition)
        self.assertEqual((self.played(), whole.call_count), ([7] * 8, 0))


class OneMatch(Base):
    """A play-off alone, or two: what tells it is who met whom, and how often."""

    def split(self, *late):
        """Every club met once, then two groups of four that meet twice: thirteen matches a club. `late`: a match of the groups left for the end."""
        last = self.tournament()
        for start in (7, 28):
            for places in (range(4), range(4, 8)):
                for n, pairs in enumerate(days(places)):
                    for home, away in pairs:
                        if (start, home, away) not in late:
                            self.play(last + timedelta(days=start + 7 * n), home, away)
        return last + timedelta(days=42)

    def test_po17_a_final_between_two_groups(self):
        last = self.split()
        self.play(last + timedelta(days=5), 0, 4)
        self.assertEqual(self.made(), [13] * 8)

    def test_po17_a_semi_final_in_a_group_then_the_final(self):
        last = self.tournament(start=self.split() + timedelta(days=7), places=range(4))  # the first group meets once more than the other
        self.play(last + timedelta(days=1), 4, 5)
        self.play(last + timedelta(days=7), 0, 4)
        self.assertEqual(self.made(), [16] * 4 + [13] * 4)

    def test_po18_a_match_of_a_group_put_off_to_the_end(self):
        home, away = next(iter(days(range(4))))[0]
        last = self.split((28, home, away))
        self.play(last + timedelta(days=5), home, away)
        self.assertEqual(self.made(), [13] * 8)

    def test_po19_a_last_match_whose_round_is_known(self):
        last = self.tournament(start=self.tournament() + timedelta(days=7))
        extra = self.play(last + timedelta(days=9), 2, 5, "15")
        self.assertEqual(self.made(), [15 if club in (2, 5) else 14 for club in range(8)])
        self.x("UPDATE core.matches SET round_id = NULL WHERE id = %s", extra)
        self.assertEqual(self.made(), [14] * 8)

    def test_po20_the_base_stops_when_the_second_half_starts(self):
        last = self.tournament()
        self.play(last + timedelta(days=7), 2, 5)
        self.assertEqual(self.made(), [8 if club in (2, 5) else 7 for club in range(8)])

    def test_po21_a_final_in_two_legs_between_two_tournaments(self):
        last = self.tournament()
        self.play(last + timedelta(days=5), 0, 1)
        self.play(last + timedelta(days=9), 1, 0)
        self.tournament(start=last + timedelta(days=25))
        self.assertEqual(self.made(), [14] * 8)

    def other_returns(self, start, already_played):
        for n, pairs in enumerate(days(range(8), home=1)):
            for home, away in pairs:
                if {home, away} != already_played:
                    self.play(START + timedelta(days=start + 7 * n), home, away)

    def test_po22_the_same_two_clubs_before_and_after_the_winter(self):
        late = self.before_last_day()
        for home, away in late[1:]:
            self.play(START + timedelta(days=42), home, away)
        home, away = late[0]
        self.play(START + timedelta(days=43), home, away)
        self.play(START + timedelta(days=113), away, home)
        self.other_returns(124, {home, away})
        self.assertEqual(self.made(), [14] * 8)

    def test_po22_the_same_two_clubs_two_weeks_in_a_row(self):
        """The last match of the first half and the first of the second: the others play the next days."""
        first = list(days(range(8)))
        for n, pairs in enumerate(first):
            for i, (home, away) in enumerate(reversed(pairs)):
                self.play(START + timedelta(days=7 * n + (i == 3)), home, away)
        home, away = first[-1][0]
        self.play(START + timedelta(days=48), away, home)
        self.other_returns(50, {home, away})
        self.assertEqual(self.made(), [14] * 8)

    def test_po22_a_tie_in_two_legs_of_a_cup(self):
        for after, home, away in ((0, 0, 7), (0, 1, 6), (0, 2, 5), (0, 3, 4), (30, 0, 3), (34, 3, 0), (60, 1, 2), (64, 2, 1), (90, 0, 1)):
            self.play(START + timedelta(days=after), home, away)
        self.assertEqual(self.made(), [4, 4, 3, 3, 1, 1, 1, 1])

    def test_po23_two_semi_finals_the_third_place_and_the_final(self):
        for named in (None, 1):
            with self.subTest(named=named):
                self.x("DELETE FROM core.matches WHERE competition_season_id = %s", self.edition)
                last = self.tournament(named=named)
                for after, home, away in ((1, 0, 3), (2, 1, 2), (6, 3, 2), (6, 6, 7), (7, 0, 1)):
                    self.play(last + timedelta(days=after), home, away)
                self.assertEqual(self.made(), [7] * 8)


class UnderWay(Base):
    def test_po7_a_season_that_is_not_over(self):
        today = self.one("SELECT current_date")
        for since, counts in ((29, [10, 10, 9, 9, 7, 7, 7, 7]), (30, [7] * 8), (31, [7] * 8)):
            with self.subTest(days_since_the_last_match=since):
                self.x("DELETE FROM core.matches WHERE competition_season_id = %s", self.edition)
                self.playoffs(self.tournament(start=today - timedelta(days=since + 21 + 42)))
                self.assertEqual(self.made(), counts)

    def test_po7_a_match_to_come(self):
        self.playoffs(self.tournament())
        self.x("""INSERT INTO core.matches(competition_season_id, season_id, match_date, home_team_id, away_team_id, status, source)
                  VALUES (%s, 2021, current_date + 5, %s, %s, 'not_started', 'pitchapi')""", self.edition, self.eight[2], self.eight[3])
        self.assertEqual(self.made(), [10, 10, 9, 9, 7, 7, 7, 7])


class PastTable(Base):
    """PO-16: production, 27 December 2026. The tables were made in the autumn with the play-offs in them."""

    def test_po16_the_night_asks_for_it_once(self):
        self.playoffs(self.tournament())
        self.assertEqual(self.made(), [7] * 8)
        before = self.state()
        self.assertEqual((self.settle()["tables"], self.asked()), ([], []))
        for club, more in zip(self.eight, (3, 3, 2, 2)):
            self.x("UPDATE agg.standings SET played = played + %s WHERE competition_season_id = %s AND team_id = %s", more, self.edition, club)
        done = self.settle()
        self.assertEqual((done["tables"], self.asked()), ([{"edition": self.edition, "league": "League One 2021/2022", "too_many": 10}], [self.edition]), done)
        self.assertEqual((self.played(), self.settle()["tables"], self.asked(), self.state()), ([7] * 8, [], [], before))


class Rescheduled(Base):
    """All ordered pairings occur once, no club playing twice a day."""

    END = {(0, 3): 105, (1, 2): 105, (0, 1): 112}
    BREAK = {(0, 1): 45, (1, 0): 49}

    def season(self, moved, missing=(), *, named=False):
        calendar = sorted((moved.get((h, a), 7 * (8 * half + n)), h, a)
                          for half in (0, 1) for n, pairs in enumerate(days(range(8), home=half))
                          for h, a in pairs if (h, a) not in missing)
        self.assertEqual(len({(d, c) for d, h, a in calendar for c in (h, a)}), 2 * len(calendar))
        for day, h, a in calendar:
            self.play(START + timedelta(days=day), h, a, str(day // 7 + 1) if named and (h, a) not in moved else None)
        return START + timedelta(days=calendar[-1][0])

    def test_calendar_dates_alone_never_exclude_league_results(self):
        for moves in (self.END, self.BREAK):
            for missing in ((), ((5, 6),)):
                for named in (False, True):
                    with self.subTest(moves=moves, missing=missing, named=named):
                        self.x("DELETE FROM core.matches WHERE competition_season_id = %s", self.edition)
                        self.season(moves, missing, named=named)
                        self.assertEqual(self.made(), [14 - int(any(i in pair for pair in missing)) for i in range(8)])

    def test_rescheduled_matches_still_count_before_real_extra_playoffs(self):
        for moves, missing, named in ((self.BREAK, (), False), (self.END, ((5, 6),), True)):
            with self.subTest(moves=moves):
                self.x("DELETE FROM core.matches WHERE competition_season_id = %s", self.edition)
                self.playoffs(self.season(moves, missing, named=named))
                self.assertEqual(self.made(), [14 - int(any(i in pair for pair in missing)) for i in range(8)])

    def test_undercounted_completed_calendar_rebuilds_once(self):
        self.season(self.END)
        self.made()
        for club in self.eight[:4]:
            self.x("UPDATE agg.standings SET played = %s WHERE competition_season_id = %s AND team_id = %s",
                   12 if club in self.eight[:2] else 13, self.edition, club)
        self.assertEqual(len(self.settle(dry_run=True)["tables"]), 1)
        self.assertEqual(self.asked(), [])
        self.assertEqual(len(self.settle()["tables"]), 1)
        self.assertEqual(self.asked(), [self.edition])
        self.assertEqual(self.played(), [14] * 8)
        self.assertEqual((self.settle()["tables"], self.asked()), ([], []))

    def test_missing_coverage_keeps_past_table_untouched(self):
        self.season(self.END, ((5, 6),))
        self.made()
        self.x("UPDATE agg.standings SET played = played - 1 WHERE competition_season_id = %s", self.edition)
        self.assertEqual((self.settle()["tables"], self.asked()), ([], []))


if __name__ == "__main__":
    unittest.main()
