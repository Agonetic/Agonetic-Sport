"""What a line-up adds to a forecast (vega/lineup.py): the pure calculations."""
import random
import unittest
from math import exp

from vega import lineup
if __package__:
    from .score_draws import poisson_draw as poisson
else:
    from score_draws import poisson_draw as poisson


class LineupTest(unittest.TestCase):
    def test_a_rate_is_drawn_towards_zero_while_a_player_has_played_little(self):
        self.assertAlmostEqual(lineup.rate(3.0, 260), 0.38028169014084506)
        self.assertAlmostEqual(lineup.rate(4.5, 1760), 0.1832579185520362)
        self.assertEqual(lineup.rate(0.0, 0), 0.0)

    def test_a_line_up_is_compared_with_the_clubs_earlier_ones_from_rates_known_before_the_match(self):
        self.addCleanup(setattr, lineup, "STARTERS", lineup.STARTERS)
        self.addCleanup(setattr, lineup, "MIN_HISTORY", lineup.MIN_HISTORY)
        lineup.STARTERS, lineup.MIN_HISTORY = 2, 1
        previous = {1: (4.5, 450.0, "winger"), 9: (9.0, 900.0, "goalkeeper")}
        matches = [(1, "A", "B", 0.15, 2, 0), (2, "B", "A", 0.1, 1, 1), (3, "A", "B", 0.15, 0, 0), (4, "B", "A", 0.1, 3, 0)]
        appearances = {
            1: [(1, "winger", 90.0, 0.9), (2, "winger", 90.0, -0.45), (3, "centre_back", 90.0, 0.0), (9, "goalkeeper", 90.0, 5.0)],
            2: [(1, "winger", 90.0, 0.0), (2, "winger", 90.0, 0.0), (3, "centre_back", 90.0, 0.0)],
        }
        starters = {(1, "A"): [1, 9], (1, "B"): [2, 3], (2, "B"): [2, 3], (2, "A"): [1, 9], (3, "A"): [1], (3, "B"): [2, 3], (4, "B"): [2, 3], (4, "A"): [1, 9]}
        kept, totals, usual = lineup.deviations(matches, appearances, starters, previous)
        # Match 1: no earlier line-up to compare with. Match 3: a side without its starters.
        self.assertEqual([(row[0], row[2], row[3]) for row in kept], [(0.1, 1, 1), (0.1, 3, 0)])
        # Match 2 & Match 4 (lineup-v2): unchanged XIs evaluated with current pre-match rates have zero deviation.
        self.assertAlmostEqual(kept[0][1], 0.0, places=9)
        self.assertAlmostEqual(kept[1][1], 0.0, places=9)
        # The year's totals, for the year after: nothing of the year before is carried twice.
        self.assertEqual(totals[1], (0.9, 180.0, "winger"))
        self.assertEqual(totals[9], (5.0, 90.0, "goalkeeper"))
        self.assertEqual(totals[2][2], "winger")
        # Each club's line-ups of the year: A's three complete ones, B's four (stored as count * current EWMA usual).
        now_a, now_b = 90 * 5.4 / 1080, 90 * -0.45 / 630
        self.assertEqual(usual["A"][0], 3)
        self.assertAlmostEqual(usual["A"][1], 3 * now_a, places=9)
        self.assertEqual(usual["B"][0], 4)
        self.assertAlmostEqual(usual["B"][1], 4 * now_b, places=9)
        # With no appearance for 9 in the later matches, his role falls back to the minutes he played.
        args = matches, appearances, starters, previous
        _, _, measured = lineup.deviations(*args, measured_gks={9})
        self.assertGreater(measured["A"][1], usual["A"][1])
        self.assertEqual(lineup.deviations(*args, usuals_only=True), ([], {}, usual))
        self.assertEqual(lineup.deviations(*args, measured_gks={9}, usuals_only=True), ([], {}, measured))

    def test_a_national_appearance_changes_both_sides_of_an_unchanged_xi_comparison(self):
        matches = [(m, 1, 2, 0, 0, 0) for m in range(1, 6)]
        starters = {(m, team): range(100 * team, 100 * team + 11) for m, *_ in matches for team in (1, 2)}
        international = {"national": [(100, "winger", 90, 2)]}
        kept, totals, usual = lineup.deviations(matches, international, starters, {})
        confirmed = lineup.side_sums([(1, "winger", 2, 90)] + [(1, "winger", 0, 0)] * 10)
        self.assertEqual(kept, [])
        self.assertEqual(totals, {100: (2, 90, "winger")})
        self.assertEqual(usual[1][0], 5)
        self.assertAlmostEqual(usual[1][1] / 5, confirmed[1])

    def test_only_earlier_appearances_enter_the_fit_even_if_they_are_not_club_games(self):
        matches = [(m, 1, 2, 0, 0, 0) for m in range(1, 7)]
        starters = {(m, team): list(range(100 * team, 100 * team + 11)) for m, *_ in matches for team in (1, 2)}
        starters[6, 1][-1] = 111
        appearances = {m: [(111, "winger", 90, 2)] for m in ("late", "early", "same", 6)}
        clocks = {m: m for m, *_ in matches}
        clocks.update(late=7, early=5.5, same=6)
        kept, totals, usual = lineup.deviations(matches, appearances, starters, {}, kickoffs=clocks)
        self.assertEqual(len(kept), 1)
        self.assertAlmostEqual(kept[0][1], lineup.rate(2, 90))
        self.assertEqual(totals[111], (8, 360, "winger"))
        self.assertEqual(usual[1][0], 6)
        self.assertAlmostEqual(usual[1][1] / 6, lineup.rate(8, 360) / sum(lineup.EWMA_DECAY ** n for n in range(6)))

    def test_a_date_belongs_to_the_award_year_that_starts_in_august(self):
        from datetime import date

        self.assertEqual([lineup.year_of(date(2026, 8, 1)), lineup.year_of(date(2026, 7, 31)), lineup.year_of(date(2027, 2, 14))], [2026, 2025, 2026])

    def test_a_sides_sum_leaves_its_goalkeeper_out_and_needs_eleven_starters(self):
        eleven = [("A", "goalkeeper", 9.0, 900.0)] + [("A", "winger", 4.5, 450.0)] * 2 + [("A", None, 0.0, 0.0)] * 8
        ten = [("B", "winger", 4.5, 450.0)] * 10
        self.assertEqual(lineup.side_sums(eleven + ten), {"A": 0.9})

    def test_an_unchanged_confirmed_lineup_is_retried_after_a_database_error(self):
        from datetime import datetime, timezone
        from unittest.mock import MagicMock, Mock

        now = datetime(2031, 10, 1, tzinfo=timezone.utc)
        due, model, coefficients, starters, usual = (Mock() for _ in range(5))
        due.fetchall.return_value = [(71, 2031, now.date(), 1, 2, False, 1510, 1490, 8, now)]
        model.fetchone.return_value = (35.0,)
        coefficients.fetchone.return_value = (0.26, 0.93, 0.32, 0.91, -0.03)
        starters.fetchall.return_value = [(team, "winger", 0, 900) for team in (1, 2) for _ in range(11)]
        usual.fetchall.return_value = [(1, 15, 0.0), (2, 15, 0.0)]
        reads = [due, model, coefficients, starters, usual]
        for failure, completed in (("read coefficients", reads[:2]), ("save forecast", reads)):
            with self.subTest(failure=failure):
                conn, seen = MagicMock(), {}
                conn.execute.side_effect = [*completed, ConnectionError(failure)]
                with self.assertRaises(ConnectionError):
                    lineup.forecast_matches(conn, now, seen)
                conn.execute.side_effect = [*reads, None]
                self.assertEqual(lineup.forecast_matches(conn, now, seen), 1)
                self.assertEqual(conn.execute.call_args.args[1][:2], (71, 2031))

    def test_the_worth_of_a_line_up_is_found_again_in_scores_drawn_from_it(self):
        rng = random.Random(7)
        coefficients = ((0.27, 0.9), (0.32, 0.9))
        rows = []
        for _ in range(6000):
            delta, deviation = rng.uniform(-0.6, 0.6), rng.gauss(0, 0.5)
            x = delta + 0.11 * deviation  # 44 Elo points per unit
            rows.append((delta, deviation, poisson(rng, exp(0.27 + 0.9 * x)), poisson(rng, exp(0.32 - 0.9 * x))))
        elo, error = lineup.fit(rows, coefficients)
        self.assertLess(abs(elo - 44), 3 * error)
        self.assertTrue(4 < error < 12)
        self.assertGreater(lineup.likelihood(rows, coefficients, elo / 400), lineup.likelihood(rows, coefficients, 0.0))
        # Too few matches: nothing is fitted.
        self.assertIsNone(lineup.fit(rows[: lineup.MIN_FIT - 1], coefficients))


if __name__ == "__main__":
    unittest.main()
