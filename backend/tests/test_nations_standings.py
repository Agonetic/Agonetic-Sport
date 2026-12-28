"""Nations League standings in a projection, including the draws before the knockouts."""
from collections import Counter
import random
import unittest
from unittest.mock import patch

import test_forecast
from vega import forecast


class NationsStandingsTest(unittest.TestCase):
    def test_completed_groups_once_and_a_missing_leg_every_replay(self):
        rows, teams = test_forecast.ForecastTest().season()
        # A cancelled return leg is still to play. None of the other groups has a points tie.
        rows[-1] = (*rows[-1][:5], "canceled", None, None, *rows[-1][8:])
        leagues = forecast.nations_leagues(rows)
        strengths = {t: 1600 - t for group in teams.values() for t in group}
        table = forecast.group_table
        calls = Counter()

        def counted(members, games):
            calls[frozenset(members)] += 1
            return table(members, games)

        with patch.object(forecast, "group_table", counted):
            forecast.simulate_nations_season(leagues, test_forecast.MODEL, strengths, simulations=31, seed=3)
        for name, members in teams.items():
            self.assertEqual(calls[frozenset(members)], 31 if name == rows[-1][2] else 1, name)

    def test_finished_groups_match_replaying_the_same_scores_through_the_final(self):
        rows, teams = test_forecast.ForecastTest().season()
        # Some ties have an access list, some need a draw. A, B and C all feed knockouts or play-offs.
        rows = [(*r[:6], 1, 1, *r[8:]) if r[2] in ("1", "B2", "C3") else r for r in rows]
        played = forecast.nations_leagues(rows)
        replayed = forecast.nations_leagues([(*r[:5], "not_started", None, None, *r[8:]) for r in rows])
        scores = {(r[3], r[4]): r[6:8] for r in rows}
        strengths = {t: 1600 - t for group in teams.values() for t in group}
        rank = {t: k for k, t in enumerate(reversed(teams["1"]))}
        play = forecast._knockout_play

        def same_scores(rng, model):
            _, tie, final = play(rng, model)
            return lambda h, a, now: scores[h, a], tie, final

        def run(leagues):
            rng = random.Random(12)
            with patch.object(forecast.random, "Random", return_value=rng), patch.object(forecast, "_knockout_play", same_scores):
                odds = forecast.simulate_nations_season(leagues, test_forecast.MODEL, strengths, rank=rank, simulations=41, reach=70)
            return odds, rng.getstate()

        self.assertEqual(run(played), run(replayed))

    def test_a_draw_for_each_team_even_if_overall_goals_settle_the_tie(self):
        # Three teams level head to head. The last three wins split them into singletons.
        results = [(1, 2, 1, 0), (2, 3, 1, 0), (3, 1, 1, 0), (1, 4, 5, 0), (2, 4, 1, 0), (3, 4, 2, 0)]
        rng, expected = random.Random(4), random.Random(4)
        self.assertEqual(forecast.uefa_order({1, 2, 3, 4}, results, rng), [1, 3, 2, 4])
        for _ in range(3):
            expected.random()
        self.assertEqual(rng.getstate(), expected.getstate())
        # The access list also decides this tie, but all four clubs still draw.
        rank = {1: 4, 2: 2, 3: 1, 4: 3}
        results = [(h, a, 1, 1) for h in rank for a in rank if h != a]
        rng, expected = random.Random(6), random.Random(6)
        self.assertEqual(forecast.uefa_order(set(rank), results, rng, rank), [3, 2, 4, 1])
        for _ in rank:
            expected.random()
        self.assertEqual(rng.getstate(), expected.getstate())

    def test_a_completed_group_on_its_own_still_draws_each_replay(self):
        members = {1, 2, 3, 4}
        results = [(h, a, 1, 1) for h in members for a in members if h != a]
        groups = {"B1": {"members": members, "results": results, "fixtures": []}}
        rng, expected = random.Random(14), random.Random(14)
        places = ["first", "second", "third", "fourth"]
        counts = {t: dict.fromkeys(places, 0) for t in members}
        for _ in range(29):
            for team, place in zip(sorted(members, key=lambda t: expected.random()), places):
                counts[team][place] += 1
        with patch.object(forecast.random, "Random", return_value=rng), patch.object(forecast, "group_table", wraps=forecast.group_table) as tables:
            odds = forecast.simulate_nations(groups, test_forecast.MODEL, dict.fromkeys(members, 1500), knockout=False, simulations=29)
        self.assertEqual(odds, {t: {k: v / 29 for k, v in counts[t].items()} for t in members})
        self.assertEqual(rng.getstate(), expected.getstate())
        self.assertLessEqual(tables.call_count, 2)  # overall and head to head
