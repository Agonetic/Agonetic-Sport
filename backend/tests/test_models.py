"""Models against docs/calculs: a synthetic Ligue 1 of 8 clubs, 56 matches, 88 players.

Expected values are recomputed here, in plain Python, from the rows inserted, with the
formulas of the docs; the database must agree.
"""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import unittest
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vega import models
from template_base import fresh

try:
    import psycopg
except ImportError:
    psycopg = None
DSN = os.environ.get("VEGA_V2_MODELS_TEST_DSN")
TEAMS = range(1, 9)
SQUAD = (("G", 11), ("D", 32), ("D", 33), ("D", 34), ("D", 35), ("M", 62), ("M", 63), ("M", 64), ("M", 65), ("O", 92), ("O", 93))


def half_up(value):
    """Math.round of the site (Python's round() is banker's rounding)."""
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


def centile(values, x, direction=1):
    """docs/calculs/04-clubs/02: round(100 × (#below + ½ #equal) / n), inverted if lower is better."""
    raw = half_up(100 * (sum(v < x for v in values) + 0.5 * sum(v == x for v in values)) / len(values))
    return 100 - raw if direction == -1 else raw


@unittest.skipUnless(DSN and psycopg, "requires disposable local models DB and psycopg")
class ModelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_models_test":
            raise RuntimeError("dedicated local models DB required")
        from vega.calculator import refresh_competition_season
        from vega.store import Store

        cls.db = fresh(DSN)
        with cls.db.transaction():
            Store(cls.db).season("2025/2026")
        cls.facts = cls.build()
        refresh_competition_season(cls.db, 1)
        cls.cohorts = models.refresh_season(cls.db, 2025)

    def test_a_league_round_closes_with_its_team_and_the_race(self):
        from vega import rounds

        # The synthetic league's matches carry no round: one week, long over, closes.
        closed = rounds.refresh(self.db, 2025)
        self.assertEqual(closed, {1})
        status, played, matches = self.one("SELECT status, played, matches FROM agg.league_rounds WHERE competition_season_id = 1")
        self.assertEqual(status, "closed")
        self.assertEqual(played, matches)
        self.assertEqual(self.one("SELECT count(*) FROM agg.league_round_matches WHERE competition_season_id = 1")[0], matches)
        # The Team of the Round: eleven distinct players, each in a slot of his role, or none when the round cannot fill one.
        team = self.db.execute("SELECT slot, slot_role, role, player_id, minutes FROM agg.round_teams WHERE competition_season_id = 1 ORDER BY slot").fetchall()
        self.assertIn(len(team), (0, 11))
        if team:
            self.assertEqual(len({t[3] for t in team}), 11)
            self.assertTrue(all(t[2] in rounds.SLOT_ROLES[t[1]] for t in team))
        # The race: best first, its players read with their grade.
        race = self.db.execute("SELECT rank, z FROM agg.round_season_race WHERE competition_season_id = 1 ORDER BY rank").fetchall()
        self.assertTrue(race)
        self.assertEqual([r[1] for r in race], sorted((r[1] for r in race), reverse=True))
        self.assertEqual(self.one("SELECT count(*) FROM api.round_season_race WHERE competition_season_id = 1")[0], len(race))
        # The whole race is kept, not its first ten (VI-44): every eligible player, in the race's order.
        key = self.one("SELECT round_key FROM agg.league_rounds WHERE competition_season_id = 1")[0]
        eligible = rounds.race_after(self.db, 1, key, 2025)
        stored = self.db.execute("SELECT player_id FROM agg.round_season_race WHERE competition_season_id = 1 ORDER BY rank").fetchall()
        self.assertEqual([r[0] for r in stored], [r[0] for r in eligible])
        # A second pass closes nothing again and rewrites nothing.
        self.assertEqual(rounds.refresh(self.db, 2025), set())
        self.assertEqual(self.one("SELECT count(*) FROM agg.round_season_race WHERE competition_season_id = 1")[0], len(race))
        self.assertEqual(rounds.open_league_matches(self.db, 2025), set())

    def test_league_moves_follow_completed_rankings_and_selected_leagues(self):
        from vega import power
        from vega.store import Store

        self.enterContext(self.db.transaction(force_rollback=True))
        x = self.db.execute
        x("""INSERT INTO core.competitions(id, name, kind) VALUES (9411, 'A', 'league'), (9412, 'B', 'league');
             INSERT INTO core.teams(id, name) SELECT i, 'Team ' || i FROM generate_series(9411, 9414)i;
             INSERT INTO core.players(id, name) SELECT i, 'Player ' || i FROM generate_series(9411, 9414)i""")
        # Publish the older year last. Its ID stays the maximum across the August rollover.
        for season in (2034, 2033):
            Store(self.db).season(f"{season}/{season + 1}")
            run = power._start(self.db, "players", season)
            power._publish(self.db, run, "players", season, 20, 4)
            x("""INSERT INTO core.competition_seasons(id, competition_id, season_id)
                 SELECT %(offset)s+i, i, %(year)s FROM generate_series(9411,9412)i;
            """, {"year": season, "offset": (season - 2033) * 2})
            x("""INSERT INTO core.matches(id, competition_season_id, season_id, match_date, status,
                                          home_team_id, away_team_id, home_score, away_score, source)
                 SELECT cs.id*100+n, cs.id, cs.season_id, make_date(cs.season_id,10,n), 'finished',
                        cs.competition_id, cs.competition_id+2, 3, 1, 'pitchapi'
                 FROM core.competition_seasons cs CROSS JOIN generate_series(1,10)n
                 WHERE cs.season_id=%s AND cs.competition_id IN (9411,9412)""", (season,))
            # Two players stay and two transfer from A to B.
            x("""INSERT INTO agg.player_power_matches(season_id,match_id,player_id,team_id,role,minutes,contribution,run_id)
                 SELECT season_id,id,9410+p,home_team_id,'centre_back',90,p*(season_id-2032),%s
                 FROM core.matches CROSS JOIN generate_series(1,4)p
                 WHERE season_id=%s AND home_team_id=CASE WHEN p<=2 THEN 9410+p ELSE season_id-2033+9411 END""",
              (run, season))
        x("SET LOCAL ROLE vega_calc")
        both, cutoff = {9411, 9412}, date(2035, 8, 1)
        self.assertEqual(power.league_moves(self.db, cutoff - timedelta(days=1), both), ([], 0.0))

        def stored():
            return x("SELECT id, xmin FROM agg.league_move_sets ORDER BY id").fetchall()

        previous = stored()
        for cache in (False, True):
            with self.subTest(cache=cache):
                pairs, variance = power.league_moves(self.db, cutoff, both, cache=cache)
                self.assertEqual([pair[:3] for pair in pairs], [(9411, 9412, 2)])
                self.assertGreater(variance, 0)
                if not cache:
                    self.assertEqual(stored(), previous)
        current = stored()
        self.assertNotEqual(current, previous)
        cached, spread = power.league_moves(self.db, cutoff, [9412, 9411])
        self.assertEqual(stored(), current)
        self.assertAlmostEqual(spread, variance, places=5)
        self.assertAlmostEqual(cached[0][3], pairs[0][3], places=5)
        self.assertEqual(power.league_moves(self.db, cutoff, {9411}), ([], 0.0))

    def test_power_rankings_of_clubs(self):
        rows = self.db.execute("SELECT team_id, elo, rank, matches, scope FROM agg.team_power WHERE season_id=2025 ORDER BY rank").fetchall()
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(r[4] == "clubs" and r[3] == 14 for r in rows))
        self.assertAlmostEqual(sum(r[1] for r in rows) / 8, 1500, places=2)  # Elo only moves points between clubs
        self.assertEqual([r[2] for r in rows], sorted(r[2] for r in rows))
        # The season in Elo terms: start + change = Elo, the record adds up, peak ≥ Elo ≥ low.
        for elo, change, matches, start, peak, low, w, d, l, result, expected in self.db.execute(
            """SELECT elo, elo_change, matches, elo_start, elo_peak, elo_low, wins, draws, losses, result_sum, expected_sum
               FROM agg.team_power WHERE season_id=2025"""
        ).fetchall():
            self.assertAlmostEqual(start + change, elo, places=2)
            self.assertEqual(w + d + l, matches)
            self.assertAlmostEqual(result, w + 0.5 * d, places=3)
            self.assertTrue(peak + 1e-3 >= elo >= low - 1e-3)
            self.assertTrue(0 < expected < matches)
        points = self.facts["points"]
        self.assertGreater(points[rows[0][0]], points[rows[-1][0]])

    def test_power_rankings_of_players(self):
        from vega import power

        self.assertEqual(
            self.one("SELECT linked_leagues, linked_league_ids FROM agg.power_runs WHERE kind='players' AND season_id=2025 AND status='published'"),
            self.one("SELECT count(*), array_agg(competition_id ORDER BY competition_id) FROM agg.league_levels WHERE linked"),
        )

        # One league in the base: it is its own scale, and its country's top division.
        self.assertEqual(self.db.execute("SELECT count(*), bool_and(linked), sum(links) FROM agg.league_levels").fetchone(), (1, True, 0))
        ranked = self.db.execute(
            "SELECT player_id, role, minutes, total, rate, score, rank, role_rank FROM agg.player_power WHERE season_id=2025 AND eligible ORDER BY rank"
        ).fetchall()
        self.assertEqual(len(ranked), 88)  # 14 matches of 90 minutes: everyone is eligible
        # The synthetic line-ups name no formation: each slot keeps its own reading (role_of).
        self.assertEqual({r[1] for r in ranked}, {"goalkeeper", "full_back", "centre_back", "defensive_midfielder", "central_midfielder", "winger", "centre_forward"})
        self.assertTrue(all(0 <= r[5] <= 100 for r in ranked))
        self.assertEqual(ranked[0][6], 1)
        # The legacy profile keeps raw weighted contributions. Only Score Agonetic ranks the player.
        difference = self.one("""WITH expected AS (
            SELECT p.player_id, l.score, l.rank,
              row_number() OVER (PARTITION BY p.universe, p.role ORDER BY l.rank) AS role_rank
            FROM agg.player_power p JOIN agg.player_level l USING (player_id, season_id) WHERE p.season_id=2025
        ), projected AS (
            SELECT player_id, score, rank, role_rank FROM agg.player_power WHERE season_id=2025 AND score IS NOT NULL
        ) SELECT count(*) FROM ((TABLE expected EXCEPT ALL TABLE projected)
                               UNION ALL (TABLE projected EXCEPT ALL TABLE expected)) differences""")
        self.assertEqual(difference, (0,))
        self.assertEqual(self.one("""SELECT count(index), count(index_season), count(total_percentile), count(rate_percentile)
                                   FROM agg.player_power WHERE season_id=2025"""), (0, 0, 0, 0))
        for player, role, minutes, total, rate, *_ in ranked:
            own, linked, top = self.db.execute(
                "SELECT own_total, linked, top_division FROM agg.player_power WHERE season_id=2025 AND player_id=%s", (player,)
            ).fetchone()
            self.assertTrue(linked and top)
            self.assertAlmostEqual(own, total, places=3)
            self.assertAlmostEqual(rate, 90 * total / (minutes + 450), places=3)
            summed = self.db.execute(
                "SELECT sum(contribution * stakes), sum(minutes), count(*) FROM agg.player_power_matches WHERE season_id=2025 AND player_id=%s AND contribution IS NOT NULL", (player,)
            ).fetchone()
            self.assertAlmostEqual(summed[0], own, places=3)
            self.assertEqual(summed[1], minutes)
        self.assertEqual([r[5] for r in ranked], sorted((r[5] for r in ranked), reverse=True))
        run = self.db.execute(
            """SELECT method_version, elo_k, regularisation_minutes, eligibility_minutes, eligibility_share, level_share, score_scale, year_start, year_end
               FROM agg.power_runs WHERE kind='players' AND status='published'"""
        ).fetchone()
        # 14 matches of 90 minutes: the year is young, half the most used player's minutes make a player eligible.
        self.assertEqual(run[:7], ("score-vega-v11.1", 20.0, 450.0, 630.0, 0.5, None, None))
        self.assertEqual([d.isoformat() for d in run[7:]], ["2025-08-01", "2026-07-31"])
        elo = self.db.execute("SELECT seed_rounds, level_exchange, measured_se FROM agg.power_runs WHERE kind='elo' AND status='published'").fetchone()
        self.assertEqual(elo[0], 1)  # nothing ties the league to another: its level does not move
        self.assertAlmostEqual(elo[1], power.LEVEL_EXCHANGE, places=5)
        self.assertEqual(elo[2], power.MEASURED_SE)
        # Every player-match has its grade, read against the reference the run kept (the year before
        # being absent, its own); an ordinary match of the role is near 50.
        graded, total = self.one("SELECT count(match_index), count(*) FROM agg.player_power_matches WHERE season_id=2025 AND contribution IS NOT NULL")
        self.assertEqual(graded, total)
        self.assertGreater(self.one("SELECT count(*) FROM agg.match_grade_roles")[0], 0)
        self.assertLess(abs(self.one("SELECT avg(match_index) FROM agg.player_power_matches WHERE season_id=2025 AND minutes >= 60")[0]), 0.5)
        # The grades are kept where the statistics are, one per graded player-match, with the
        # finished year they were read against (none: the year's own rows) and their first value.
        kept, same, firsts = self.one("""SELECT count(*), count(*) FILTER (WHERE g.z = p.match_index), count(*) FILTER (WHERE g.first_z = g.z)
            FROM agg.player_match_grades g JOIN agg.player_power_matches p ON p.season_id = g.award_season AND p.match_id = g.match_id AND p.player_id = g.player_id""")
        self.assertEqual((kept, same, firsts), (graded, graded, graded))
        self.assertEqual(self.one("SELECT count(*) FROM agg.player_match_grades")[0], graded)
        # The editions' sums: matches of 20 minutes or more, the minutes-weighted z.
        sums = self.one("""SELECT sum(grade_count), sum(grade_minutes), round(sum(zm_sum)::numeric, 3) FROM agg.player_grade_editions""")
        direct = self.one("""SELECT count(*), sum(minutes), round(sum(minutes * z::float8)::numeric, 3) FROM agg.player_match_grades WHERE minutes >= 20""")
        self.assertEqual(sums, direct)
        # A second run rewrites no grade that did not move.
        changed = self.one("SELECT max(changed_at) FROM agg.player_match_grades")[0]
        power.refresh_players(self.db, 2025)
        self.assertEqual(self.one("SELECT max(changed_at) FROM agg.player_match_grades")[0], changed)
        self.assertEqual(self.one("SELECT count(*) FROM agg.player_match_grades")[0], graded)
        # Its level is known exactly against itself: measured, a top division of the men's universe.
        self.assertEqual(self.db.execute("SELECT level_se, tier, universe, movers FROM agg.league_levels").fetchone(), (0.0, 1, "men", 0))
        # The season before has no statistics: its award year is not computed from this season's first months.
        self.assertFalse(power.previous_year_changed(self.db, 2025))
        self.assertEqual(self.one("SELECT count(*) FROM agg.player_award WHERE season_id=2025"), (88,))

    def level_run(self, season=2025):
        return self.one("""SELECT id, version, reference_season, players, settings, measured FROM agg.level_runs
                           WHERE season_id = %s AND status = 'published'""", season)

    def test_a_players_club_sets_the_ranking_even_after_more_national_minutes(self):
        from vega import power

        self.enterContext(self.db.transaction(force_rollback=True))
        x = self.db.execute
        x("""INSERT INTO core.competitions(id,name,kind) VALUES(970,'Qualifiers','international');
             INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(970,970,2025,'2025/2026');
             INSERT INTO core.teams(id,name,is_national) VALUES(971,'Nation A',true),(972,'Nation B',true);
             INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
             SELECT n,970,2025,'pitchapi','finished',971,972,1,1,'2026-03-01'::date + (n-9701) FROM generate_series(9701,9715) n;
             INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,position_id,touches,tackles,recoveries)
             SELECT 2025,n,971,101,90,32,40,2,3 FROM generate_series(9701,9715) n""")
        # All 29 appearances count for eligibility. The 15 internationals cannot choose a league.
        for universe, linked in (("women", False), ("men", True)):
            with self.subTest(universe=universe), self.db.transaction(force_rollback=True):
                x("UPDATE agg.league_levels SET universe=%s, linked=%s WHERE competition_id=1", (universe, linked))
                power.refresh_players(self.db, 2025)
                self.assertEqual(self.one("""SELECT team_id, universe, linked, top_division, in_league, eligible, minutes
                                            FROM agg.player_power WHERE season_id=2025 AND player_id=101"""),
                                 (1, universe, linked, linked, True, True, 29 * 90))
                self.assertEqual(self.one("""SELECT team_id, universe, minutes FROM agg.player_level
                                            WHERE season_id=2025 AND player_id=101"""), (1, universe, 14 * 90))
                self.assertEqual(101 in self.award_rows(), linked)

    def test_the_next_season_keeps_measured_league_elo_without_a_club_elo(self):
        from vega import level, power

        self.enterContext(self.db.transaction(force_rollback=True))
        x = self.db.execute
        x("UPDATE agg.league_levels SET level=1826 WHERE competition_id=1")
        x("UPDATE agg.league_level_seasons SET level=1826 WHERE competition_id=1 AND season_id=2025")
        x("DELETE FROM agg.team_elo WHERE team_id=1")
        power.refresh_players(self.db, 2025)
        elo, minutes = level.read_inputs(self.db, 2026, 2025)["before_league_elo"][101]
        self.assertAlmostEqual(elo, 1826., places=4)
        self.assertEqual(minutes, 14 * 90)
        self.assertEqual(self.one("SELECT dominance FROM agg.player_level WHERE season_id=2025 AND player_id=101"), (0.,))

    def test_player_levels_beside_the_ranking(self):
        # Score Agonetic v9 (issue #82, FAILURE_MODES §49, 49p and 49q) and v9.1 (issue #90, §54, 54h): the level is
        # computed by the ranking's run, beside it. Expected values are recomputed here from the rows the run
        # kept and the rows inserted.
        from vega import level, power

        x = self.db.execute
        run, version, reference, players, settings, measured = self.level_run()
        self.assertEqual((version, players), ("score-vega-v11.1", 88))
        self.assertEqual(reference, 2025)  # the award year is over: it measures its own references and keeps them
        self.assertEqual({k: settings[k] for k in ("psi", "e", "start_share_sigma", "goal", "keeper_lambda", "defence_bound", "block_bound", "scale", "previous_weight", "acquired_minutes")},
                         {"psi": 5.0, "e": level.E, "start_share_sigma": level.START_SHARE_SIGMA, "goal": level.GOAL, "keeper_lambda": 13291.0, "defence_bound": 4.0,
                          "block_bound": 4.0, "scale": 36.0, "previous_weight": 0.5, "acquired_minutes": 450})
        self.assertEqual((settings["keeper_measured_share"], settings["position_offsets"]), (0.5, {"men": {"full_back": -1.05}}))
        self.assertEqual(settings, level.SETTINGS)
        self.assertEqual(set(measured["lam"]), set(level.OUTFIELD))
        self.assertTrue(all(len(measured[k][p]) == 5 for k in ("lam", "sd", "prices") for p in level.OUTFIELD))
        rows = x("""SELECT player_id, position, team_id, universe, eligible, linked, minutes, level, own, blocks, starts, club, start_share,
                           score, rank, position_rank, run_id FROM agg.player_level WHERE season_id = 2025 ORDER BY rank""").fetchall()
        # Every player of the league has a level: 14 club matches each, all judged.
        self.assertEqual(len(rows), 88)
        self.assertEqual({r[0] for r in rows}, {p for p, *_ in self.facts["players"]})
        self.assertTrue(all(r[16] == run and r[3] == "men" and r[4] and r[5] and r[6] == 14 * 90 for r in rows))
        # The position: the v8 role of the slot, a winger's slot read as one of three.
        role = dict(x("SELECT player_id, role FROM agg.player_power WHERE season_id = 2025").fetchall())
        slot = {p: position for p, _, _, position in self.facts["players"]}

        def position_of(player):
            if role[player] != "winger":
                return role[player]
            row, place = divmod(slot[player], 10)
            return "attacking_midfielder" if row in (8, 9) and place in (4, 5, 6) else "wide_midfielder" if row in (6, 7) and place in (1, 2, 8, 9) else "winger"

        self.assertEqual({r[0]: r[1] for r in rows}, {p: position_of(p) for p in role})
        self.assertEqual(sum(r[1] == "goalkeeper" for r in rows), 8)
        # 54h: every keeper has goals prevented in each of his matches, so everybody is measured.
        self.assertEqual(self.one("SELECT count(*), bool_and(measured) FROM agg.player_level WHERE season_id = 2025"), (88, True))
        self.assertEqual(self.one("SELECT count(*), bool_and(measured) FROM api.player_levels WHERE season_id = 2025"), (88, True))
        self.assertTrue({r[1] for r in rows} <= set(level.POSITIONS))
        # The parts add up; everybody started every match, so position-centered starts is 0.0.
        extra = {p: (lg, dom) for p, lg, dom in x("SELECT player_id, league_level, dominance FROM agg.player_level WHERE season_id = 2025").fetchall()}
        for r in rows:
            lg_c, dom_c = extra[r[0]]
            self.assertAlmostEqual(r[8], r[9] + r[10], places=3)
            self.assertAlmostEqual(r[7], r[8] + r[11], places=3)
            self.assertEqual(r[12], 1.0)
            self.assertAlmostEqual(r[10], level.start_share_prior(1.0, lg_c, pos_mean_z=level._start_z(1.0)), places=3)
            self.assertAlmostEqual(r[11], level.club_prior(r[1], lg_c, dom_c), places=3)
        # The score: one curve around fixed inter-season anchor SCORE_ANCHOR = 0.0; the rank is the level's, the position's rank too.
        for r in rows:
            self.assertAlmostEqual(r[13], 100 / (1 + 10 ** (-(r[7] - level.SCORE_ANCHOR) / 36)), places=2)
            self.assertTrue(0 <= r[13] <= 100)
        self.assertEqual([r[14] for r in rows], list(range(1, 89)))
        self.assertEqual([r[7] for r in rows], sorted((r[7] for r in rows), reverse=True))
        for position in {r[1] for r in rows}:
            self.assertEqual([r[15] for r in rows if r[1] == position], list(range(1, sum(r[1] == position for r in rows) + 1)))
        # One position each: its share is whole, its talents are the cell's rates drawn towards the position's
        # mean by the minutes, its value their sum at the position's prices; the blocks are the value above
        # the position's mean.
        blocks = level.BLOCKS
        cells = {(p, position): (minutes, block_minutes, sums, keeper_minutes, prevented, comp) for p, position, minutes, *rest in x(
            f"""SELECT player_id, position, minutes, {', '.join(b + '_minutes' for b in blocks)}, {', '.join(b + '_sum' for b in blocks)},
                       keeper_minutes, goals_prevented, components FROM agg.player_level_cells WHERE season_id = 2025""").fetchall()
            for block_minutes, sums, keeper_minutes, prevented, comp in [(rest[:5], rest[5:10], rest[10], rest[11], rest[12])]}
        self.assertEqual(len(cells), 88)
        positions = x(f"""SELECT player_id, position, acquired, minutes, minutes_two_seasons, share, value, level, {', '.join(blocks)}
                          FROM agg.player_level_positions WHERE season_id = 2025""").fetchall()
        self.assertEqual(len(positions), 88)
        by_position = defaultdict(list)
        for player, position, acquired, minutes, both, share, value, own_level, *talents in positions:
            by_position[position].append(value)
            self.assertEqual((acquired, minutes, both, share), (True, 1260, 1260, 1.0))
            cell = cells[(player, position)]
            self.assertEqual(cell[0], 1260)
            if position == "goalkeeper":
                kexp = (cell[5] or {}).get("keeper_exposure")
                self.assertIsNotNone(kexp)
                r_gp_sum, q_sum, q_ref_sum, k_mins = kexp
                self.assertAlmostEqual(cell[4], r_gp_sum, places=3)
                q0 = q_ref_sum / (k_mins / 90.0)
                prior_q = q0 * (level.KEEPER_LAMBDA / 90.0)
                self.assertAlmostEqual(value, level.GOAL * q0 * r_gp_sum / (q_sum + prior_q), places=3)
                self.assertEqual(talents, [None] * 5)
                continue
            for b, name in enumerate(blocks):
                self.assertTrue(0 <= cell[1][b] <= 1260)  # the minutes of the matches that measure the block
                if not cell[1][b]:
                    self.assertAlmostEqual(talents[b], 0.0, places=5)  # nothing seen: the position's mean
                    continue
                bound = level.DEFENCE_BOUND if name == "defence" else level.BLOCK_BOUND
                self.assertTrue(-bound - 1e-6 <= talents[b] <= bound + 1e-6)
            corr_r = (measured.get("block_corr") or {}).get("men", {}).get(position)
            expected = level._apply_block_covariance(talents, measured["prices"][position], corr_r)
            self.assertAlmostEqual(value, expected, places=2)
        mean = {position: sum(values) / len(values) for position, values in by_position.items()}
        of = {r[0]: r for r in rows}
        # 54h: the men's full-backs are centred 1.05 under their mean, the other positions on theirs.
        offset = {"full_back": -1.05}
        self.assertEqual(sum(position == "full_back" for _, position, *_ in positions), 8)  # one per club (slot 32)
        ks = measured.get("keeper_scale")
        k_scale = float(ks.get("men", 1.0)) if isinstance(ks, dict) else float(ks if ks is not None else 1.0)
        from vega import unified_engine as ue

        lg_levels = dict(x("SELECT competition_id, level FROM agg.league_levels WHERE level IS NOT NULL").fetchall())
        # Synthetic base holds one domestic league at ~1500 Elo -> asymmetric tau(league_elo) discounts positive excess only.
        synth_tau = ue.league_translation(float(next(iter(lg_levels.values())))) if lg_levels else 1.0
        for player, position, _, _, _, _, value, own_level, *_ in positions:
            scale = k_scale if position == "goalkeeper" else 1.0
            raw = (value - mean[position]) * scale
            expected_blk = synth_tau * max(raw, 0.0) + min(raw, 0.0) + offset.get(position, 0.0)
            self.assertAlmostEqual(of[player][9], expected_blk, places=3)
            self.assertAlmostEqual(own_level, of[player][7], places=3)  # one position: its level is the player's
        for position in by_position:
            held = [of[player][9] for player, at, *_ in positions if at == position]
            # Asymmetric tau <= 1 discounts positive excess while keeping negative excess at 1.0 -> mean <= positional offset.
            if synth_tau >= 0.9999:
                self.assertAlmostEqual(sum(held) / len(held), offset.get(position, 0.0), places=3)
            else:
                self.assertLessEqual(sum(held) / len(held), offset.get(position, 0.0) + 1e-3)
        # An attacking position's blocks are centred on the year: their sums over its players are nil.
        for position in set(level.ATTACK) & set(by_position):
            for b in range(5):
                self.assertAlmostEqual(sum(c[2][b] for (_, at), c in cells.items() if at == position), 0.0, places=2)
        # A non-attacking position is priced by the announced weights; too few players for a measure of
        # their own: the stated defaults.
        for position in set(by_position) - set(level.ATTACK) - {"goalkeeper"}:
            for b, name in enumerate(blocks):
                self.assertAlmostEqual(measured["prices"][position][b], level.E * power.WEIGHTS[position][name], places=6)
        self.assertEqual({measured["lam"][p][b] for p in level.OUTFIELD for b in range(5)}, {level.DEFAULT_LAMBDA})
        self.assertNotIn("keeper", measured)  # 54a: the keeper's reference is a setting, not a measure
        # The reads: one row per player and per position, with the run's version.
        self.assertEqual(self.one("SELECT count(*), min(version), max(version) FROM api.player_levels WHERE season_id = 2025"), (88, level.LEVEL_VERSION, level.LEVEL_VERSION))
        self.assertEqual(self.one("SELECT count(*) FROM api.player_level_positions WHERE season_id = 2025")[0], 88)
        # 49q: a second run gives the same levels, publishes its own run and supersedes the earlier.
        kept = x("SELECT player_id, level, score, rank FROM agg.player_level WHERE season_id = 2025 ORDER BY player_id").fetchall()
        runs = self.one("SELECT count(*) FROM agg.level_runs WHERE season_id = 2025")[0]
        self.assertEqual(power.refresh_players(self.db, 2025), 88)
        self.assertEqual(x("SELECT player_id, level, score, rank FROM agg.player_level WHERE season_id = 2025 ORDER BY player_id").fetchall(), kept)
        self.assertEqual(self.one("""SELECT count(*), count(*) FILTER (WHERE status = 'published'), count(*) FILTER (WHERE status = 'running')
                                     FROM agg.level_runs WHERE season_id = 2025"""), (runs + 1, 1, 0))
        self.assertNotEqual(self.level_run()[0], run)
        self.assertEqual(self.one("SELECT count(DISTINCT run_id) FROM agg.player_level WHERE season_id = 2025")[0], 1)
        self.assertEqual(power.stale_rankings(self.db), [])

    def test_player_levels_of_two_years_are_computed_oldest_first(self):
        # 49r, 49o: a year's level reads half of the year before's sums, so the years the level leaves stale
        # are run oldest first; a year whose level is older than the year before's is run again.
        from vega import level, power
        from vega.store import Store

        x = self.db.execute
        with self.db.transaction():
            before = Store(self.db).season("2024/2025")
        self.assertEqual(before, 2024)
        player, position = self.one("SELECT player_id, position FROM agg.player_level WHERE season_id = 2025 AND position = 'centre_back' ORDER BY player_id LIMIT 1")
        alone = self.one("SELECT minutes_two_seasons, defence FROM agg.player_level_positions WHERE season_id = 2025 AND player_id = %s", player)
        try:
            # A base ranked before the level existed: two published rankings with players, no level.
            x("DELETE FROM agg.player_level WHERE season_id = 2025")
            x("DELETE FROM agg.player_level_positions WHERE season_id = 2025")
            x("DELETE FROM agg.player_level_cells WHERE season_id = 2025")
            x("DELETE FROM agg.level_runs")
            x("""INSERT INTO agg.power_runs(kind, season_id, method_version, status, finished_at, players)
                 VALUES ('players', 2024, %s, 'published', now(), 3)""", (power.METHOD_VERSION,))
            self.assertEqual(power.stale_rankings(self.db), [2024, 2025])
            for season in power.stale_rankings(self.db):
                power.refresh_players(self.db, season)
            self.assertEqual(power.stale_rankings(self.db), [])
            self.assertEqual(self.level_run(2024)[1:4], (level.LEVEL_VERSION, None, 0))  # no statistics that year: an empty level
            self.assertEqual(self.one("SELECT count(*) FROM agg.player_level WHERE season_id = 2025")[0], 88)
            # The year before now has sums for one centre-back: 900 minutes, a defence of + 1 per 90.
            previous = self.level_run(2024)[0]
            x("""INSERT INTO agg.player_level_cells(season_id, player_id, position, team_id, minutes, finishing_minutes, creation_minutes,
                   progression_minutes, defence_minutes, retention_minutes, finishing_sum, creation_sum, progression_sum, defence_sum, retention_sum,
                   keeper_minutes, goals_prevented, run_id)
                 VALUES (2024, %s, %s, 1, 900, 900, 900, 900, 900, 900, 0, 0, 0, 10, 0, 0, 0, %s)""", (player, position, previous))
            x("UPDATE agg.level_runs SET players = 1, started_at = clock_timestamp() WHERE id = %s", (previous,))
            self.assertEqual(power.stale_rankings(self.db), [2025])  # its level is older than the year before's
            power.refresh_players(self.db, 2025)
            self.assertEqual(power.stale_rankings(self.db), [])
            both, defence = self.one("SELECT minutes_two_seasons, defence FROM agg.player_level_positions WHERE season_id = 2025 AND player_id = %s", player)
            self.assertEqual((alone[0], both), (1260, 2160))
            minutes, total = self.one("SELECT defence_minutes, defence_sum FROM agg.player_level_cells WHERE season_id = 2025 AND player_id = %s", player)
            measured = self.level_run()[5]
            lam, sd = measured["lam"][position][3], measured["sd"][position][3]
            self.assertAlmostEqual(defence, max(-2.0, min(2.0, 90 * (total + 0.5 * 10) / sd / (minutes + 0.5 * 900 + lam))), places=3)
            self.assertNotAlmostEqual(defence, alone[1], places=3)
        finally:
            # The other tests read the published seasons: this one leaves 2025 alone behind, as it was.
            x("DELETE FROM agg.player_level_cells WHERE season_id = 2024")
            x("DELETE FROM agg.level_runs WHERE season_id = 2024")
            x("DELETE FROM agg.power_runs WHERE season_id = 2024")
            power.refresh_players(self.db, 2025)
        self.assertEqual(self.one("SELECT minutes_two_seasons FROM agg.player_level_positions WHERE season_id = 2025 AND player_id = %s", player)[0], 1260)
        self.assertEqual(power.stale_rankings(self.db), [])

    def test_a_keeper_without_goals_prevented_on_half_his_minutes_is_not_measured(self):
        # 54i: goals prevented are missing for whole leagues and years. The keeper stays in the level, flagged.
        from vega import power

        x = self.db.execute
        keeper = 100
        matches = [m for (m,) in x("SELECT match_id FROM core.player_match_stats WHERE season_id = 2025 AND player_id = %s ORDER BY match_id", (keeper,)).fetchall()]
        kept = dict(x("SELECT match_id, goals_prevented FROM core.player_match_stats WHERE season_id = 2025 AND player_id = %s", (keeper,)).fetchall())
        self.assertEqual(len(matches), 14)
        flags = "SELECT player_id, measured FROM agg.player_level WHERE season_id = 2025 AND position = 'goalkeeper' ORDER BY player_id"
        others = [(team * 100, True) for team in range(2, 9)]
        self.assertEqual(x(flags).fetchall(), [(keeper, True)] + others)
        blank = "UPDATE core.player_match_stats SET goals_prevented = NULL WHERE season_id = 2025 AND player_id = %s AND match_id = ANY(%s)"
        try:
            x(blank, (keeper, matches[:7]))  # 630 of his 1 260 minutes keep them: half
            power.refresh_players(self.db, 2025)
            self.assertEqual(x(flags).fetchall(), [(keeper, True)] + others)
            x(blank, (keeper, matches[:8]))  # 540: under half
            power.refresh_players(self.db, 2025)
            self.assertEqual(x(flags).fetchall(), [(keeper, False)] + others)
            minutes, covered = self.one("SELECT minutes, keeper_minutes FROM agg.player_level_cells WHERE season_id = 2025 AND player_id = %s", keeper)
            self.assertEqual((minutes, covered), (1260, 540))
            row = self.one("SELECT level, score, rank, position_rank FROM agg.player_level WHERE season_id = 2025 AND player_id = %s", keeper)
            self.assertTrue(all(v is not None for v in row) and 0 <= row[1] <= 100)
            self.assertEqual(self.one("SELECT measured FROM api.player_levels WHERE season_id = 2025 AND player_key = %s", keeper)[0], False)
        finally:
            for match, prevented in kept.items():
                x("UPDATE core.player_match_stats SET goals_prevented = %s WHERE season_id = 2025 AND player_id = %s AND match_id = %s", (prevented, keeper, match))
            power.refresh_players(self.db, 2025)
        self.assertEqual(x(flags).fetchall(), [(keeper, True)] + others)

    def test_a_level_of_another_version_is_computed_again(self):
        # 54j: after the deployment the levels in place are of `score-vega-v9`. Their years are listed, and
        # no other year reads their sums.
        from vega import level, power
        from vega.store import Store

        x = self.db.execute
        with self.db.transaction():
            self.assertEqual(Store(self.db).season("2024/2025"), 2024)
        player, position = self.one("SELECT player_id, position FROM agg.player_level WHERE season_id = 2025 AND position = 'centre_back' ORDER BY player_id LIMIT 1")
        levels = "SELECT player_id, level, score, rank FROM agg.player_level WHERE season_id = 2025 ORDER BY player_id"
        kept = x(levels).fetchall()
        self.assertEqual(power.stale_rankings(self.db), [])
        try:
            x("UPDATE agg.level_runs SET version = 'score-vega-v9' WHERE season_id = 2025 AND status = 'published'")
            self.assertEqual(power.stale_rankings(self.db), [2025])
            # The year before, as a run of the earlier version left it: sums for one centre-back.
            previous = x("""INSERT INTO agg.level_runs(season_id, version, status, started_at, finished_at, players, settings)
                            VALUES (2024, 'score-vega-v9', 'published', now(), now(), 1, '{}') RETURNING id""").fetchone()[0]
            x("""INSERT INTO agg.player_level_cells(season_id, player_id, position, team_id, minutes, finishing_minutes, creation_minutes,
                   progression_minutes, defence_minutes, retention_minutes, finishing_sum, creation_sum, progression_sum, defence_sum, retention_sum,
                   keeper_minutes, goals_prevented, run_id)
                 VALUES (2024, %s, %s, 1, 900, 900, 900, 900, 900, 900, 0, 0, 0, 10, 0, 0, 0, %s)""", (player, position, previous))
            self.assertEqual(power.refresh_players(self.db, 2025), 88)
            self.assertEqual(power.stale_rankings(self.db), [])  # 2024 has no published ranking: nothing asks for its level
            self.assertEqual(self.level_run()[1], "score-vega-v11.1")
            self.assertEqual(self.one("SELECT minutes_two_seasons FROM agg.player_level_positions WHERE season_id = 2025 AND player_id = %s", player)[0], 1260)
            self.assertEqual(x(levels).fetchall(), kept)
        finally:
            x("DELETE FROM agg.player_level_cells WHERE season_id = 2024")
            x("DELETE FROM agg.level_runs WHERE season_id = 2024")
            x("UPDATE agg.level_runs SET version = %s WHERE season_id = 2025 AND status = 'published'", (level.LEVEL_VERSION,))
        self.assertEqual(power.stale_rankings(self.db), [])

    def test_a_level_of_other_settings_is_computed_again(self):
        # 54k: the keeper's reference became a setting, so the level runs published before it hold no
        # `keeper_lambda`. A year whose level was computed with other settings than the code's is listed again;
        # its new run holds the code's settings and, here, the same levels.
        from psycopg.types.json import Jsonb
        from vega import level, power

        x = self.db.execute
        levels = "SELECT player_id, level, score, rank FROM agg.player_level WHERE season_id = 2025 ORDER BY player_id"
        kept = x(levels).fetchall()
        self.assertEqual(power.stale_rankings(self.db), [])
        run = self.level_run()[0]
        try:
            x("UPDATE agg.level_runs SET settings = settings - 'keeper_lambda' WHERE id = %s", (run,))
            self.assertEqual(power.stale_rankings(self.db), [2025])
            self.assertEqual(power.refresh_players(self.db, 2025), 88)
            self.assertEqual(power.stale_rankings(self.db), [])
            again, _, _, _, settings, measured = self.level_run()
            self.assertNotEqual(again, run)
            self.assertEqual(settings, level.SETTINGS)
            self.assertEqual(x(levels).fetchall(), kept)
            # Another value of a setting, not only a missing one.
            x("UPDATE agg.level_runs SET settings = jsonb_set(settings, '{keeper_lambda}', '5395') WHERE id = %s", (again,))
            self.assertEqual(power.stale_rankings(self.db), [2025])
        finally:
            x("UPDATE agg.level_runs SET settings = %s WHERE season_id = 2025 AND status = 'published'", (Jsonb(level.SETTINGS),))
        self.assertEqual(power.stale_rankings(self.db), [])

    def test_a_year_that_read_another_national_elo_is_ranked_again(self):
        # §56 (56a–56h): a year's ranking and level read the national teams' Elo. When the published Elo run is of
        # other national teams (or of another national method) than the run the ranking read, the year is listed.
        from psycopg.types.json import Jsonb
        from vega import level, power
        from vega.store import Store

        x = self.db.execute
        published = "SELECT id FROM agg.power_runs WHERE kind = 'elo' AND status = 'published'"
        row = "SELECT version, k, start_date, seed_edition, national_teams, national_teams_md5 FROM agg.nation_elo_runs WHERE run_id = %s"
        write = "INSERT INTO agg.nation_elo_runs(run_id, version, k, start_date, seed_edition, national_teams, national_teams_md5) VALUES (%s,%s,%s,%s,%s,%s,%s)"
        ranking = "SELECT player_id, index, rank FROM agg.player_power WHERE season_id = 2025 ORDER BY player_id"
        levels = "SELECT player_id, level, score, rank FROM agg.player_level WHERE season_id = 2025 ORDER BY player_id"
        with self.db.transaction():
            years = [Store(self.db).season(label) for label in ("2022/2023", "2023/2024", "2024/2025")]
        self.assertEqual(years, [2022, 2023, 2024])
        self.assertEqual(power.stale_rankings(self.db), [])
        kept = x(ranking).fetchall(), x(levels).fetchall()
        team = x("INSERT INTO core.teams(id, name, is_national) VALUES (920, 'Nation Z', true) RETURNING id").fetchone()[0]
        try:
            # 56a: a team marked national, the Elo run again: the year's ranking read the earlier national teams.
            power.refresh_elo(self.db)
            self.assertEqual(power.stale_rankings(self.db), [2025])
            # 56b: ranked again, on the same numbers (the team has no match), it is listed no more.
            self.assertEqual(power.refresh_players(self.db, 2025), 88)
            self.assertEqual(power.stale_rankings(self.db), [])
            self.assertEqual((x(ranking).fetchall(), x(levels).fetchall()), kept)
            # 56c: the Elo run again with the same national teams, as every pass with a due season does.
            read = x(published).fetchone()[0]
            power.refresh_elo(self.db)
            served = x(published).fetchone()[0]
            self.assertNotEqual(read, served)
            self.assertEqual(x(row, (read,)).fetchone(), x(row, (served,)).fetchone())
            self.assertEqual(power.stale_rankings(self.db), [])
            read_row, served_row = x(row, (read,)).fetchone(), x(row, (served,)).fetchone()
            # 56d: the run the ranking read holds no national set (a run from before 170): production after #92.
            x("UPDATE agg.nation_elo_runs SET national_teams = NULL, national_teams_md5 = NULL WHERE run_id = %s", (read,))
            self.assertEqual(power.stale_rankings(self.db), [2025])
            # 56e: it has no row at all (a run from before 168).
            x("DELETE FROM agg.nation_elo_runs WHERE run_id = %s", (read,))
            self.assertEqual(power.stale_rankings(self.db), [2025])
            # 56g: neither run has a row: nothing to compare. Nor without a published Elo run.
            x("DELETE FROM agg.nation_elo_runs WHERE run_id = %s", (served,))
            self.assertEqual(power.stale_rankings(self.db), [])
            x(write, (served, *served_row))
            x("UPDATE agg.power_runs SET status = 'superseded' WHERE id = %s", (served,))
            self.assertEqual(power.stale_rankings(self.db), [])
            x("UPDATE agg.power_runs SET status = 'published' WHERE id = %s", (served,))
            # 56f: the run it read is of another national method, with the same national teams.
            x(write, (read, "nations-elo-v0", *read_row[1:]))
            self.assertEqual(power.stale_rankings(self.db), [2025])
            # 56h: with 2025, a year with players ranked before any Elo run (its level in place), a year without
            # players, and a year of an older method: that one first, then the years oldest first.
            x("""INSERT INTO agg.power_runs(kind, season_id, method_version, status, started_at, finished_at, players) VALUES
                   ('players', 2022, 'power-ranking-v1', 'published', '2020-01-01', '2020-01-01', NULL),
                   ('players', 2023, %(method)s, 'published', '2020-01-01', '2020-01-01', 3),
                   ('players', 2024, %(method)s, 'published', '2020-01-01', '2020-01-01', 0)""", {"method": power.METHOD_VERSION})
            x("""INSERT INTO agg.level_runs(season_id, version, status, started_at, finished_at, players, settings)
                 VALUES (2023, %s, 'published', '2020-01-01', '2020-01-01', 0, %s)""", (level.LEVEL_VERSION, Jsonb(level.SETTINGS)))
            self.assertEqual(power.stale_rankings(self.db), [2022, 2023, 2025])
            x("DELETE FROM agg.nation_elo_runs WHERE run_id = %s", (read,))
            x(write, (read, *read_row))
            self.assertEqual(power.stale_rankings(self.db), [2022, 2023])
        finally:
            # The other tests read the published seasons: this one leaves 2025 alone behind, on the earlier national teams.
            x("DELETE FROM agg.level_runs WHERE season_id = 2023")
            x("DELETE FROM agg.power_runs WHERE season_id IN (2022, 2023, 2024)")
            x("DELETE FROM core.teams WHERE id = %s", (team,))
            power.refresh_elo(self.db)
            power.refresh_players(self.db, 2025)
        self.assertEqual(power.stale_rankings(self.db), [])
        self.assertEqual((x(ranking).fetchall(), x(levels).fetchall()), kept)

    def test_a_blank_duel_side_reads_like_a_written_zero(self):
        # Issue #71 (calculation audit of 16 November 2026, item 1): a defender's duel attempts are
        # his duels won and lost, added once the blanks have their zeros. The same match is graded
        # the same whether the source writes a 0 or leaves it blank.
        from vega import power

        x = self.db.execute
        match, player = 1, 103  # a defender of club 1, at home to club 2
        key = "season_id=2025 AND match_id=%s AND player_id=%s"
        before = self.one(f"SELECT duels_won, duels_lost FROM core.player_match_stats WHERE {key}", match, player)
        # The match publishes both sides of the duels, and his row carries statistics.
        self.assertEqual(self.one(
            f"""SELECT (SELECT touches IS NOT NULL FROM core.player_match_stats WHERE {key}),
                       EXISTS (SELECT 1 FROM core.player_match_stats WHERE season_id=2025 AND match_id=%s AND player_id<>%s AND duels_won > 0),
                       EXISTS (SELECT 1 FROM core.player_match_stats WHERE season_id=2025 AND match_id=%s AND player_id<>%s AND duels_lost > 0)""",
            match, player, match, player, match, player), (True, True, True))

        def defence(won, lost):
            x(f"UPDATE core.player_match_stats SET duels_won=%s, duels_lost=%s WHERE {key}", (won, lost, match, player))
            power.refresh_players(self.db, 2025)
            return self.one(f"SELECT defence FROM agg.player_power_matches WHERE {key}", match, player)[0]

        try:
            # D1: five duels won, none lost.
            written = defence(5, 0)
            self.assertIsNotNone(written)
            self.assertAlmostEqual(defence(5, None), written, places=5)
            # D2: none won, three lost.
            written = defence(0, 3)
            self.assertAlmostEqual(defence(None, 3), written, places=5)
            # And the two readings differ from each other: the duels do count in the block.
            self.assertNotAlmostEqual(defence(5, 0), written, places=3)
        finally:
            x(f"UPDATE core.player_match_stats SET duels_won=%s, duels_lost=%s WHERE {key}", (*before, match, player))
            power.refresh_players(self.db, 2025)

    def test_zzz_a_world_cup_final_counts_for_its_stakes(self):
        # Version 3 (072): the World Cup's matches enter the players' ranking, each match
        # counted for its stakes, the clubs' Elo and the national teams' alike.
        from vega import power

        x = self.db.execute
        x("INSERT INTO core.competitions(id,name,kind) VALUES(90,'World Cup','international')")
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('competition','pitchapi','l_1XLtP0',90)")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(90,90,2025,'2026')")
        x("INSERT INTO core.teams(id,name,is_national) VALUES(900,'Nation A',true),(901,'Nation B',true)")
        final = x("INSERT INTO core.rounds(competition_season_id,name,stage) VALUES(90,'final','final') RETURNING id").fetchone()[0]
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date,round_id,is_neutral)
             VALUES(9000,90,2025,'pitchapi','finished',900,901,2,1,'2026-07-19',%s,true)""", (final,))
        x("INSERT INTO core.match_coverage(season_id,match_id) VALUES(2025,9000)")
        for player, nation, position in ((100, 900, 11), (201, 901, 32)):  # club 1's keeper, a defender of club 2
            x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES(2025,9000,%s,%s,true,%s)", (nation, player, position))
            x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,goals,total_shots,recoveries,interceptions,tackles,
                   clearances,shot_blocks,duels_won,duels_lost,accurate_passes,accurate_passes_total,touches,saves,goals_prevented)
                 VALUES(2025,9000,%s,%s,90,0,0,9,3,4,5,2,6,2,40,45,60,%s,%s)""", (nation, player, 4 if position == 11 else None, 0.2 if position == 11 else None))
        power.refresh_elo(self.db)
        power.refresh_players(self.db, 2025)
        final_stakes = power.stakes("l_1XLtP0", None, "final", "final")
        self.assertAlmostEqual(final_stakes, 1.30 * 1.15)
        # The national teams' Elo moved by K × the stakes; a league match by K.
        elo = dict(x("SELECT team_id, stakes FROM agg.team_elo WHERE match_id=9000").fetchall())
        self.assertEqual({k: round(v, 4) for k, v in elo.items()}, {900: 1.495, 901: 1.495})
        before, after, expected = self.one("SELECT elo_before, elo_after, expected FROM agg.team_elo WHERE match_id=9000 AND team_id=900")
        # §51 (51i): a national match from 1 July 2021 moves by K_n 30 × its weight (a final's stakes) × the goal margin's G.
        self.assertAlmostEqual(after - before, power.NATION_K * final_stakes * power.goal_factor(1) * (1 - expected), places=3)
        self.assertEqual(before, 1500.0)  # no FIFA edition held: every nation starts at 1500
        # §53 (53b): the run's national settings in their own table: a row for the published Elo run (a superseded one
        # keeps its own), none for a run of another kind.
        self.assertEqual(self.one("""SELECT r.method_version, n.version, n.k, n.start_date, n.seed_edition FROM agg.power_runs r
                                     JOIN agg.nation_elo_runs n ON n.run_id = r.id WHERE r.kind='elo' AND r.status='published'"""),
                         (power.ELO_METHOD_VERSION, "nations-elo-v1", 30.0, date(2021, 7, 1), None))
        self.assertEqual(self.one("""SELECT count(*) FROM agg.nation_elo_runs n JOIN agg.power_runs r ON r.id = n.run_id
                                     WHERE r.kind <> 'elo'""")[0], 0)
        self.assertEqual(x("SELECT team_id, matches, rank, provisional FROM agg.team_power WHERE scope='nations' AND season_id=2025 ORDER BY 1").fetchall(),
                         [(900, 1, 1, True), (901, 1, 2, True)])
        self.assertFalse(power.stale_rankings(self.db))
        self.assertEqual(self.one("SELECT count(*), min(stakes), max(stakes) FROM agg.team_elo WHERE match_id<>9000"), (112, 1.0, 1.0))
        # The two players' final is one of their matches of the year, with their national team.
        rows = x("SELECT player_id, team_id, role, round(stakes::numeric, 4), contribution IS NOT NULL FROM agg.player_power_matches WHERE match_id=9000 ORDER BY 1").fetchall()
        self.assertEqual([(r[0], r[1], float(r[3]), r[4]) for r in rows], [(100, 900, 1.495, True), (201, 901, 1.495, True)])
        self.assertEqual(rows[0][2], "goalkeeper")
        for player, club in ((100, 1), (201, 2)):
            team, matches, own = self.one("SELECT team_id, matches, own_total FROM agg.player_power WHERE season_id=2025 AND player_id=%s", player)
            self.assertEqual((team, matches), (club, 15))  # he is ranked through his club
            self.assertAlmostEqual(own, self.one("SELECT sum(stakes * contribution) FROM agg.player_power_matches WHERE season_id=2025 AND player_id=%s", player)[0], places=3)
            self.assertIsNotNone(self.one("SELECT rank FROM agg.player_power WHERE season_id=2025 AND player_id=%s", player)[0])
        self.assertEqual(self.one("SELECT max(stakes), min(stakes) FROM agg.player_power_matches WHERE match_id<>9000"), (1.0, 1.0))
        # The run keeps the scale it read (worker.due_seasons compares it with the present one).
        self.assertEqual(
            self.one("SELECT linked_leagues FROM agg.power_runs WHERE kind='players' AND season_id=2025 AND status='published'")[0],
            self.one("SELECT count(*) FROM agg.league_levels WHERE linked")[0],
        )

    def test_the_national_seed_reads_the_fifa_edition_of_18_february_2021(self):
        # §51 (51j): 1500 + the points less the edition's mean; without that edition, the earliest held, traced.
        from vega import power

        x = self.db.execute
        self.addCleanup(lambda: [x(q) for q in (
            "DELETE FROM agg.team_power WHERE team_id IN (910, 911)", "DELETE FROM agg.team_elo WHERE team_id IN (910, 911)",
            "DELETE FROM core.ranking_editions WHERE kind='fifa_men'", "DELETE FROM core.matches WHERE id=9100",
            "DELETE FROM core.competition_seasons WHERE id=91", "DELETE FROM core.competitions WHERE id=91", "DELETE FROM core.teams WHERE id IN (910, 911)")])
        x("INSERT INTO core.teams(id,name,is_national) VALUES(910,'Nation C',true),(911,'Nation D',true)")
        x("INSERT INTO core.competitions(id,name) VALUES(91,'internationals')")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,cup_key) VALUES(91,91,2025,'2025/2026','nations-results:internationals:2025/2026')")
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date,is_neutral)
             VALUES(9100,91,2025,'international_results','finished',910,911,1,0,'2026-03-27',false)""")
        for edition, label, points in ((9101, "2021-04-07", (1550, 1450)), (9102, "2021-02-18", (1600, 1400))):
            x("INSERT INTO core.ranking_editions(id,kind,provider,label) VALUES(%s,'fifa_men','fifa',%s)", (edition, label))
            x("INSERT INTO core.ranking_rows(edition_id,row_no,team_id,points) VALUES(%s,1,910,%s),(%s,2,911,%s)", (edition, points[0], edition, points[1]))
        for label, seeds in (("2021-02-18", (1600, 1400)), ("2021-04-07", (1550, 1450))):
            power.refresh_elo(self.db)
            self.assertEqual(x("SELECT team_id, elo_before FROM agg.team_elo WHERE match_id=9100 ORDER BY 1").fetchall(), [(910, seeds[0]), (911, seeds[1])])
            self.assertEqual(self.one("""SELECT n.seed_edition FROM agg.nation_elo_runs n JOIN agg.power_runs r ON r.id = n.run_id
                                         WHERE r.kind='elo' AND r.status='published'""")[0], label)
            stakes = self.one("SELECT stakes FROM agg.team_elo WHERE match_id=9100 AND team_id=910")[0]
            self.assertEqual(stakes, 1.0)  # I_m of a friendly-less round: as `stakes` gives it
            x("DELETE FROM core.ranking_editions WHERE label='2021-02-18'")

        # 51j': a row fifa.save could not link (a nation the base names otherwise) is linked by its FIFA name through the
        # measurement's map to the national team International Results keys by that name.
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('team','international_results','South Korea',911)")
        self.addCleanup(lambda: x("DELETE FROM core.provider_ids WHERE entity_type='team' AND entity_id=911"))
        x("INSERT INTO core.countries(code) VALUES ('KOR') ON CONFLICT DO NOTHING")
        x("DELETE FROM core.ranking_rows WHERE edition_id=9101 AND team_id=911")
        x("INSERT INTO core.ranking_rows(edition_id,row_no,country_code,entity_name,points) VALUES(9101,2,'KOR','Korea Republic',1450)")
        power.refresh_elo(self.db)
        self.assertEqual(x("SELECT team_id, elo_before FROM agg.team_elo WHERE match_id=9100 ORDER BY 1").fetchall(), [(910, 1550), (911, 1450)])

    def test_a_season_ranked_by_an_older_method_is_ranked_again(self):
        from vega import power
        from vega.store import Store

        with self.db.transaction():
            season = Store(self.db).season("1999/2000")
        self.db.execute(
            "INSERT INTO agg.power_runs(kind, season_id, method_version, status, finished_at) VALUES ('players', %s, 'power-ranking-v1', 'published', now())",
            (season,),
        )
        self.assertIn(season, power.stale_rankings(self.db))
        # No player statistics that year: a quick, empty run of the present method.
        self.assertEqual(power.refresh_players(self.db, season), 0)
        self.assertNotIn(season, power.stale_rankings(self.db))
        self.assertEqual(self.one("SELECT method_version FROM agg.power_runs WHERE kind='players' AND season_id=%s AND status='published'", season)[0],
                         power.METHOD_VERSION)
        # The other tests read the published seasons: this one leaves none behind.
        self.db.execute("DELETE FROM agg.power_runs WHERE season_id = %s", (season,))

    def test_zzzz_matches_to_play_are_forecast_and_the_league_projected(self):
        # 076: forecast.refresh, from the Elo the season's models have settled.
        from vega import forecast

        x = self.db.execute
        self.assertEqual(self.one("SELECT count(*) FROM agg.match_forecasts")[0], 0)  # nothing left to play in the seed
        x("INSERT INTO core.countries(code) VALUES ('FRA') ON CONFLICT DO NOTHING")
        x("UPDATE core.competitions SET country_code='FRA' WHERE id=1")  # a domestic league
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
             VALUES (9100,1,2025,'pitchapi','not_started',1,2,'2026-05-20'), (9101,1,2025,'pitchapi','not_started',3,4,'2026-05-20')""")
        minimum, forecast.MIN_FIT = forecast.MIN_FIT, 20  # the seed has 56 club matches
        try:
            self.assertEqual(forecast.refresh(self.db, 2025), (2, 1))
            rows = x("SELECT match_id, home_win + draw + away_win, home_goals, away_goals, likely_home, likely_away FROM agg.match_forecasts ORDER BY 1").fetchall()
            self.assertEqual([r[0] for r in rows], [9100, 9101])
            for _, total, home_goals, away_goals, likely_home, likely_away in rows:
                self.assertAlmostEqual(total, 1.0, places=5)
                self.assertTrue(home_goals > 0 and away_goals > 0 and likely_home >= 0 and likely_away >= 0)
            model = self.one("SELECT version, matches, strength_spread, simulations FROM agg.forecast_models")
            self.assertEqual(model, (forecast.MODEL_VERSION, 56, forecast.STRENGTH_SPREAD, forecast.SIMULATIONS))  # the World Cup final is no club match
            # Version 2: what a club's recent form adds, fitted on the matches where both sides have one; each
            # side's form in Elo points beside its forecast, FORM_AHEAD of it for a match further ahead than the horizon (§98).
            weights = self.one("SELECT form_xg, form_luck, form_matches FROM agg.forecast_models")
            self.assertTrue(weights[2] >= 0 and (weights[2] >= forecast.MIN_FIT or weights[:2] == (0.0, 0.0)))
            forms = []
            for days in (2, 60):
                x("UPDATE core.matches SET kickoff_at = now() + %s * interval '1 day' WHERE id = 9101", (days,))
                forecast.refresh(self.db, 2025)
                forms.append(self.one("SELECT home_form, away_form FROM agg.match_forecasts WHERE match_id = 9101"))
            x("DELETE FROM agg.match_forecast_log WHERE match_id = 9101")  # kept while it was two days ahead: another test's subject
            near, ahead = forms
            self.assertTrue(near[0] and near[1])
            for whole, part in zip(near, ahead):
                self.assertAlmostEqual(part, forecast.FORM_AHEAD * whole, places=3)
            self.assertEqual(self.one("SELECT count(*) FROM api.match_forecasts WHERE match_key = 9100 AND home_form IS NOT NULL")[0], 1)
            x("UPDATE core.matches SET kickoff_at = NULL WHERE id = 9101")
            # The league: eight clubs, each somewhere, each place taken once; nobody loses points.
            teams = x("SELECT team_id, played, points, projected_points FROM agg.season_projections WHERE competition_season_id=1 ORDER BY 1").fetchall()
            self.assertEqual([t[0] for t in teams], list(TEAMS))
            self.assertTrue(all(played == 14 and projected >= points for _, played, points, projected in teams))
            self.assertEqual([round(v, 4) for (v,) in x("SELECT sum(probability) FROM agg.season_projection_places WHERE competition_season_id=1 GROUP BY team_id")], [1.0] * 8)
            self.assertEqual([round(v, 4) for (v,) in x("SELECT sum(probability) FROM agg.season_projection_places WHERE competition_season_id=1 GROUP BY place ORDER BY place")], [1.0] * 8)
            # Only the four clubs with a match left can still move.
            fixed = x("SELECT team_id FROM agg.season_projection_places WHERE competition_season_id=1 GROUP BY team_id HAVING count(*) = 1 ORDER BY 1").fetchall()
            self.assertTrue(set(t for (t,) in fixed) <= {5, 6, 7, 8})
            # The official table takes four points off a club: its projection starts four lower and ends four lower, the
            # others' points stay (which tables count: test_calculator, forecast.DEDUCTIONS).
            before = {t: (points, projected) for t, _, points, projected in teams}
            table = x("SELECT home_team_id, away_team_id, home_score, away_score FROM core.matches WHERE competition_season_id = 1 AND status = 'finished'").fetchall()
            for team in TEAMS:
                sides = [(h, a) if home == team else (a, h) for home, away, h, a in table if team in (home, away)]
                won, drawn = sum(f > g for f, g in sides), sum(f == g for f, g in sides)
                x("""INSERT INTO core.standings_official(competition_season_id, team_id, position, played, won, drawn, lost, points, source, as_of)
                     VALUES (1, %s, %s, %s, %s, %s, %s, %s, 'sportscore', now())""",
                  (team, team, len(sides), won, drawn, len(sides) - won - drawn, 3 * won + drawn - 4 * (team == 1)))
            forecast.refresh(self.db, 2025)
            after = {t: (points, projected) for t, points, projected in
                     x("SELECT team_id, points, projected_points FROM agg.season_projections WHERE competition_season_id = 1").fetchall()}
            self.assertEqual({t: before[t][0] - after[t][0] for t in TEAMS}, {t: 4 * (t == 1) for t in TEAMS})
            self.assertAlmostEqual(before[1][1] - after[1][1], 4, places=4)
            x("DELETE FROM core.standings_official WHERE competition_season_id = 1")
            # A second pass replaces the first: one model, the same rows.
            self.assertEqual(forecast.refresh(self.db, 2025), (2, 1))
            self.assertEqual(self.one("SELECT count(*) FROM agg.forecast_models")[0], 1)
            self.assertEqual(self.one("SELECT count(*) FROM agg.match_forecasts")[0], 2)
            # The reads.
            self.assertEqual(self.one("SELECT count(*) FROM api.match_forecasts WHERE match_key = 9100")[0], 1)
            self.assertEqual(self.one("SELECT count(*) FROM api.season_projections WHERE competition_season_id = 1")[0], 8)
            # PR #248: the replays the site prints beside the projection are the replays run, 10 000; each share it
            # publishes is a whole number of them, not all of them a whole number of 1 000.
            self.assertEqual(x("SELECT DISTINCT simulations FROM api.season_projections WHERE competition_season_id = 1").fetchall(), [(10_000,)])
            shares = [p for (p,) in x("SELECT probability FROM api.season_projection_places WHERE competition_season_id = 1").fetchall()]
            self.assertTrue(all(abs(p * 10_000 - round(p * 10_000)) < 1e-6 for p in shares))
            self.assertTrue(any(abs(p * 1_000 - round(p * 1_000)) > 1e-6 for p in shares))
        finally:
            forecast.MIN_FIT = minimum
        # Too few matches to fit a model: nothing is forecast, and what was is gone.
        self.assertEqual(forecast.refresh(self.db, 2025), (0, 0))
        self.assertEqual(self.one("SELECT (SELECT count(*) FROM agg.match_forecasts), (SELECT count(*) FROM agg.season_projections)"), (0, 0))

    def test_zzzz_probable_lineup_shift_is_applied_without_double_counting_form(self):
        # Regression: forecast.refresh() used to call non-existent lineup.own_rate() whenever
        # agg.match_probable_lineups had rows for the season, crashing 2026/2027 projections.
        from vega import forecast, lineup, power

        x = self.db.execute
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,kickoff_at)
             VALUES (9109,1,2025,'pitchapi','not_started',1,2, now() + interval '2 days')""")
        team1_players = [
            pid for (pid,) in x("SELECT player_id FROM agg.player_power WHERE season_id = 2025 AND team_id = 1 AND own_total IS NOT NULL ORDER BY player_id LIMIT 11").fetchall()
        ]
        self.assertEqual(len(team1_players), 11)
        x("INSERT INTO agg.lineup_models(version, matches, rated, elo_per_unit, elo_per_unit_error) VALUES (%s, 3000, 3000, 45.0, 3.0)", (lineup.MODEL_VERSION,))
        x("INSERT INTO agg.lineup_usuals(season_id, team_id, lineups, total) VALUES (2025, 1, 8, -80.0)")
        x("""INSERT INTO agg.match_probable_lineups(match_id, season_id, team_id, side, method, computed_at, basis_lineups, basis_from, basis_to, formation)
             VALUES (9109, 2025, 1, 'home', 'probable-v1', now(), 8, '2025-09-01', '2025-11-01', '4-3-3')""")
        for ord_i, pid in enumerate(team1_players, 1):
            x("""INSERT INTO agg.match_probable_lineup_players(match_id, team_id, player_id, role, ord, share)
                 VALUES (9109, 1, %s, 'starter', %s, 1.0)""", (pid, ord_i))
        minimum, forecast.MIN_FIT = forecast.MIN_FIT, 20
        p_minimum, power.MIN_FIT = power.MIN_FIT, 20
        try:
            self.assertGreaterEqual(forecast.refresh(self.db, 2025)[0], 1)
            with_prob = self.one("SELECT home_win, home_goals, home_form, away_form FROM agg.match_forecasts WHERE match_id = 9109")
            home_slope = self.one("SELECT home_slope FROM agg.forecast_models ORDER BY id DESC LIMIT 1")[0]
            x("DELETE FROM agg.match_probable_lineups WHERE match_id = 9109")
            forecast.refresh(self.db, 2025)
            without_prob = self.one("SELECT home_win, home_goals, home_form, away_form FROM agg.match_forecasts WHERE match_id = 9109")
            self.assertNotAlmostEqual(with_prob[0], without_prob[0], places=3)
            if home_slope > 0:
                self.assertGreater(with_prob[1], without_prob[1])
            elif home_slope < 0:
                self.assertLess(with_prob[1], without_prob[1])
            # Stored form shift must stay identical (probable-lineup shift is not folded into home_form).
            self.assertAlmostEqual(with_prob[2], without_prob[2], places=6)
            self.assertAlmostEqual(with_prob[3], without_prob[3], places=6)
        finally:
            forecast.MIN_FIT = minimum
            power.MIN_FIT = p_minimum
            x("DELETE FROM agg.match_probable_lineups WHERE match_id = 9109")
            x("DELETE FROM agg.lineup_usuals WHERE season_id = 2025 AND team_id = 1")
            x("DELETE FROM agg.lineup_models")
            x("DELETE FROM core.matches WHERE id = 9109")
            x("DELETE FROM agg.match_forecast_log WHERE match_id = 9109")
            forecast.refresh(self.db, 2025)

    def test_zzzz_the_forecasts_published_are_kept(self):
        # 194 (FAILURE_MODES.md §89.1): the last forecast written before a match's kick-off stays once it is played.
        from datetime import datetime, timezone

        from vega import forecast

        sys.path.insert(0, str(ROOT / "tools"))
        import evaluate_forecast

        x = self.db.execute
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,kickoff_at)
             VALUES (9110,1,2025,'pitchapi','not_started',1,2, now() + interval '2 days'),
                    (9111,1,2025,'pitchapi','not_started',3,4, now() - interval '10 minutes'),
                    (9112,1,2025,'pitchapi','not_started',5,6, now() + interval '60 days')""")
        # A day without an hour: three days ahead, and today's (its kick-off is read as 00:00 UTC, already past).
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
             VALUES (9113,1,2025,'pitchapi','not_started',7,8, (now() AT TIME ZONE 'UTC')::date + 3),
                    (9114,1,2025,'pitchapi','not_started',2,1, (now() AT TIME ZONE 'UTC')::date)""")
        self.addCleanup(x, "DELETE FROM core.matches WHERE id BETWEEN 9110 AND 9114")
        log = lambda: x("SELECT match_id FROM agg.match_forecast_log ORDER BY 1").fetchall()  # noqa: E731
        row = lambda: self.one("SELECT first_computed_at, computed_at, home_win, draw, away_win FROM agg.match_forecast_log WHERE match_id = 9110")  # noqa: E731
        minimum, forecast.MIN_FIT = forecast.MIN_FIT, 20
        try:
            forecast.refresh(self.db, 2025)
            # The five are forecast as before; two are kept: 9111 is under way though the base still calls it « to
            # play » and 9114's day has begun (89.1-a), 9112 is further ahead than the form's horizon (89.1-b).
            self.assertTrue({9110, 9111, 9112, 9113, 9114} <= {m for (m,) in x("SELECT match_id FROM agg.match_forecasts").fetchall()})
            self.assertEqual(log(), [(9110,), (9113,)])
            self.assertEqual(self.one("""SELECT l.kickoff_at = m.match_date::timestamp AT TIME ZONE 'UTC'
                                         FROM agg.match_forecast_log l JOIN core.matches m ON m.id = l.match_id WHERE l.match_id = 9113""")[0], True)
            # 92d (231, §92.1): each forecast written has its terms beside it, and no terms stand without a forecast.
            terms = lambda: {m for (m,) in x("SELECT match_id FROM agg.match_forecast_terms").fetchall()}  # noqa: E731
            self.assertEqual(terms(), {m for (m,) in x("SELECT match_id FROM agg.match_forecasts").fetchall()})
            self.assertTrue({9110, 9111, 9112, 9113, 9114} <= terms())
            self.assertEqual(self.one("""SELECT bool_and(t.season_id = f.season_id AND t.model_id = f.model_id AND t.home_scale > 0 AND t.away_scale > 0
                                                        AND t.rho BETWEEN -0.3 AND 0.3)
                                         FROM agg.match_forecast_terms t JOIN agg.match_forecasts f USING (match_id)""")[0], True)
            # 92g: it names a match without a foreign key, so it carries the archive removals' guard (141).
            self.assertEqual(self.one("""SELECT count(*) FROM pg_trigger WHERE tgrelid = 'agg.match_forecast_terms'::regclass
                                         AND tgname = 'archive_removed_match_id' AND NOT tgisinternal""")[0], 1)
            self.assertEqual(self.one("""SELECT t.rho::numeric::float8 = v.rho FROM agg.match_forecast_terms t
                                         JOIN api.match_forecast_terms v ON v.match_key = t.match_id WHERE t.match_id = 9110""")[0], True)
            # The forecast is the one its terms give: the Elo's at each strength and form, times the scales, its grid
            # drawn with the terms' rho (forecast.forecast_with).
            f, home, away = self.one("""SELECT (f.home_win, f.draw, f.away_win, f.home_goals, f.away_goals), (o.home_base, o.home_slope), (o.away_base, o.away_slope)
                                        FROM agg.match_forecasts f JOIN agg.forecast_models o ON o.id = f.model_id WHERE f.match_id = 9110""")
            start = self.one("""SELECT t.rho, t.home_scale, t.away_scale, f.home_elo + f.home_form, f.away_elo + f.away_form
                                FROM agg.match_forecast_terms t JOIN agg.match_forecasts f USING (match_id) WHERE t.match_id = 9110""")
            again_ = forecast.forecast_with({"home": tuple(map(float, home)), "away": tuple(map(float, away))}, start[:3], start[3], start[4])
            for got, key in zip(map(float, f), ("home", "draw", "away", "home_goals", "away_goals")):
                self.assertAlmostEqual(got, again_[key], places=4)
            # 92e: the kept forecast's rho is its terms'.
            kept = self.one("""SELECT (l.home_win, l.draw, l.away_win, l.home_goals, l.away_goals, l.home_elo, l.away_elo, l.home_form, l.away_form)
                                    = (f.home_win, f.draw, f.away_win, f.home_goals, f.away_goals, f.home_elo, f.away_elo, f.home_form, f.away_form),
                                 l.model_version, l.rho = t.rho, l.kickoff_at = m.kickoff_at, l.first_computed_at = l.computed_at
                               FROM agg.match_forecast_log l JOIN agg.match_forecasts f USING (match_id)
                               JOIN agg.match_forecast_terms t USING (match_id)
                               JOIN agg.forecast_models o ON o.id = f.model_id JOIN core.matches m ON m.id = l.match_id
                               WHERE l.match_id = 9110""")
            self.assertEqual(kept, (True, forecast.MODEL_VERSION, True, True, True))
            # 92e: a forecast written without terms (by the code before 231, while it applies) is kept with its model's rho.
            x("UPDATE agg.match_forecast_terms SET rho = 0.25 WHERE match_id = 9110")
            x("DELETE FROM agg.match_forecast_terms WHERE match_id = 9113")
            x(forecast.LOG, (2025, datetime.now(timezone.utc) + forecast.FORM_HORIZON))
            self.assertEqual(x("""SELECT l.match_id, l.rho = 0.25, l.rho = o.rho FROM agg.match_forecast_log l JOIN agg.match_forecasts f USING (match_id)
                                  JOIN agg.forecast_models o ON o.id = f.model_id WHERE l.match_id IN (9110, 9113) ORDER BY 1""").fetchall(),
                             [(9110, True, False), (9113, False, True)])
            # 92e′: terms of another model than the forecast's are read by nobody (the read, the kept forecast).
            x("UPDATE agg.match_forecast_terms SET model_id = model_id + 1000000 WHERE match_id = 9110")
            self.assertEqual(self.one("SELECT count(*) FROM api.match_forecast_terms WHERE match_key = 9110")[0], 0)
            x(forecast.LOG, (2025, datetime.now(timezone.utc) + forecast.FORM_HORIZON))
            self.assertEqual(self.one("""SELECT l.rho = o.rho FROM agg.match_forecast_log l JOIN agg.match_forecasts f USING (match_id)
                                         JOIN agg.forecast_models o ON o.id = f.model_id WHERE l.match_id = 9110""")[0], True)
            # 89.1-c: a second pass keeps one row and its first writing's time, and replaces the rest.
            first = row()
            x("UPDATE agg.match_forecast_log SET home_win = 0.123 WHERE match_id = 9110")  # what the next pass must replace
            forecast.refresh(self.db, 2025)
            again = row()
            self.assertEqual(log(), [(9110,), (9113,)])
            self.assertEqual(again[0], first[0])
            self.assertGreater(again[1], first[1])
            self.assertEqual(again[2:], first[2:])
            # 89.1-h: the read, under the match's public id.
            self.assertEqual(self.one("SELECT count(*), min(home_win + draw + away_win) > 0.999 FROM api.match_forecast_log WHERE match_key = 9110"), (1, True))
            # 89.1-a: once the match has kicked off, a pass forecasts it again and its row does not move.
            x("UPDATE core.matches SET kickoff_at = clock_timestamp() WHERE id = 9110")
            forecast.refresh(self.db, 2025)
            self.assertEqual(row(), again)
            # 89.1-e: played, it is no longer forecast and its row stays; the evaluator's export reads it with its result.
            x("UPDATE core.matches SET status = 'finished', home_score = 2, away_score = 1 WHERE id = 9110")
            forecast.refresh(self.db, 2025)
            self.assertEqual(row(), again)
            self.assertEqual(self.one("SELECT count(*) FROM agg.match_forecasts WHERE match_id = 9110")[0], 0)
            # 92d: its terms went with its forecast; those of the matches still to play are written again.
            self.assertNotIn(9110, terms())
            self.assertTrue({9111, 9112, 9113, 9114} <= terms())
            self.assertEqual(terms(), {m for (m,) in x("SELECT match_id FROM agg.match_forecasts").fetchall()})
            exported = evaluate_forecast.log_rows(self.db)
            self.assertEqual([(r["home_goals"], r["away_goals"]) for r in exported], [(2, 1)])
            self.assertAlmostEqual(exported[0]["home_win"], again[2], places=6)
            self.assertEqual(len(evaluate_forecast.from_log(exported)["matches"]), 1)
            # The backtest's export: the matches the model is fitted on, each with its day and its two strengths before it.
            observed = evaluate_forecast.observed_rows(self.db)
            self.assertGreaterEqual(len(observed), 56)
            self.assertTrue({"match", "date", "competition", "elo_home", "elo_away", "neutral", "home_goals", "away_goals", "home", "away",
                             "home_xg", "away_xg"} <= set(observed[0]))
        finally:
            forecast.MIN_FIT = minimum
        # 89.1-d: a pass without a model empties the forecasts as before and leaves the log as it is.
        self.assertEqual(forecast.refresh(self.db, 2025), (0, 0))
        self.assertEqual(log(), [(9110,), (9113,)])
        # 92d: and their terms with them.
        self.assertEqual(self.one("SELECT count(*) FROM agg.match_forecast_terms t WHERE NOT EXISTS (SELECT 1 FROM agg.match_forecasts f WHERE f.match_id = t.match_id)")[0], 0)
        self.assertEqual(self.one("SELECT count(*) FROM agg.match_forecast_terms WHERE match_id BETWEEN 9110 AND 9114")[0], 0)
        # 89.1-g: a match deleted takes its row with it.
        x("DELETE FROM core.matches WHERE id BETWEEN 9110 AND 9114")
        self.assertEqual(log(), [])

    def test_zzzzz_every_competition_s_matches_are_forecast(self):
        # Every competition has its predictions (the user, 17 Nov 2026): a complementary source's league (open-matchday's
        # National League) is projected like a league, and every match still to play between two rated teams is
        # forecast, a cup's included. A cup is no league: it is never projected as one.
        from vega import forecast

        x = self.db.execute
        x("INSERT INTO core.competitions(id, name) VALUES (9200, 'national-league'), (9201, 'fa-cup')")
        x("""INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label, cup_key) VALUES
             (9200, 9200, 2025, '2025/2026', 'open-matchday:ENG_5_national-league:2025/2026'),
             (9201, 9201, 2025, '2025/2026', 'open-matchday:ENG_CUP_fa-cup:2025/2026')""")
        from datetime import date, timedelta

        day = lambda n: (date.today() + timedelta(days=n)).isoformat()
        rows = []
        for k, (h, a) in enumerate(((1, 2), (3, 4), (5, 6), (7, 8))):
            rows += [(9200 + k, 9200, 'finished', h, a, 1, 0, day(-40)), (9210 + k, 9201, 'finished', h, a, 2, 1, day(-39))]
        rows += [(9204, 9200, 'not_started', 2, 3, None, None, day(10)), (9205, 9200, 'not_started', 6, 7, None, None, day(10)),
                 (9214, 9201, 'not_started', 1, 3, None, None, day(11)), (9215, 9201, 'not_started', 5, 7, None, None, day(11)),
                 # A source that stopped updating (OpenFootball's Libertadores 2026, at its August play-offs): a match still
                 # « to play » weeks after its day is no match to forecast.
                 (9206, 9200, 'not_started', 4, 8, None, None, day(-20))]
        for row in rows:
            x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, home_score, away_score, match_date)
                 VALUES (%s, %s, 2025, 'openfootball', %s, %s, %s, %s, %s, %s)""", row)
        minimum, forecast.MIN_FIT = forecast.MIN_FIT, 20
        try:
            forecast.refresh(self.db, 2025)
            forecast_ids = {m for (m,) in x("SELECT match_id FROM agg.match_forecasts").fetchall()}
            self.assertTrue({9204, 9205, 9214, 9215} <= forecast_ids)
            self.assertNotIn(9206, forecast_ids)
            self.assertEqual(self.one("SELECT count(*) FROM agg.season_projections WHERE competition_season_id = 9200")[0], 8)
            self.assertEqual(self.one("SELECT count(DISTINCT team_id) FROM agg.season_projection_places WHERE competition_season_id = 9200")[0], 8)
            # The cup's drawn round is replayed as a cup (its stages), never as a league table (no places).
            self.assertEqual(self.one("SELECT count(*) FROM agg.season_projection_places WHERE competition_season_id = 9201")[0], 0)
            self.assertGreater(self.one("SELECT count(*) FROM agg.cup_stage_odds WHERE competition_season_id = 9201")[0], 0)

            # A failed last stage must roll back both editions, including the new model and the places.
            from unittest.mock import patch

            def published(edition):
                return [x(f"SELECT xmin::text, * FROM agg.{table} WHERE competition_season_id = %s ORDER BY 3, 4", (edition,)).fetchall()
                        for table in ("season_projections", "season_projection_places", "cup_stage_odds")]

            with self.db.transaction(force_rollback=True):
                x("SET LOCAL ROLE vega_calc")
                league, cup = published(9200), published(9201)
                models_before = x("SELECT id FROM agg.forecast_models ORDER BY id").fetchall()
                odds = {9201: {1: {"final": 1.0, "win": 0.25}, 3: {"win": 0.75, "invalid": 0.5}}}
                with patch.object(forecast, "knockout_projections", return_value=odds), self.assertRaises(psycopg.errors.CheckViolation) as failure:
                    forecast.refresh(self.db, 2025, editions={9200, 9201})
                self.assertEqual(failure.exception.diag.table_name, "cup_stage_odds")
                self.assertEqual((published(9200), published(9201)), (league, cup))
                self.assertEqual(x("SELECT id FROM agg.forecast_models ORDER BY id").fetchall(), models_before)
                # Retry just the cup with two clubs left. The other clubs' stages go with their projections.
                del odds[9201][3]["invalid"]
                with patch.object(forecast, "knockout_projections", return_value=odds):
                    forecast.refresh(self.db, 2025, editions={9201})
                self.assertEqual(published(9200), league)
                run, = self.one("SELECT model_id FROM agg.match_forecasts WHERE match_id = 9214")
                self.assertNotIn((run,), models_before)
                self.assertEqual(x("SELECT team_id, model_id FROM agg.season_projections WHERE competition_season_id = 9201 ORDER BY 1").fetchall(),
                                 [(1, run), (3, run)])
                self.assertEqual(x("SELECT team_id, stage, probability FROM agg.cup_stage_odds WHERE competition_season_id = 9201 ORDER BY 1, 2").fetchall(),
                                 [(1, "final", 1.0), (1, "win", 0.25), (3, "win", 0.75)])
        finally:
            forecast.MIN_FIT = minimum
            x("DELETE FROM agg.match_forecasts WHERE match_id BETWEEN 9200 AND 9216")
            x("DELETE FROM core.matches WHERE id BETWEEN 9200 AND 9215")

    def test_zzzzz_every_league_match_counts_once_and_no_strength_gives_no_projection(self):
        # FAILURE_MODES §91 (91r, 91s; #217), written before the code. A league's awarded match counts with its score, a
        # postponed match alone is still to play, the source's old copy of a played match and a canceled match are not;
        # a league one of whose clubs still to play has no Elo is not projected.
        from datetime import date, timedelta

        from vega import forecast

        x = self.db.execute
        day = lambda n: (date.today() + timedelta(days=n)).isoformat()
        unrated = 62020  # a club the Elo has never read; its id is given, as the seed's are (the identity does not follow them)
        rows = [(62000 + k, 62000, 'finished', h, h + 1, 1, 0, day(-40)) for k, h in enumerate((1, 3, 5, 7))]
        rows += [(62004, 62000, 'awarded', 2, 1, 3, 0, day(-30)), (62005, 62000, 'postponed', 4, 3, None, None, day(-20)),
                 (62006, 62000, 'postponed', 1, 2, None, None, day(-45)),  # the source's old copy of 62000
                 (62007, 62000, 'canceled', 6, 5, None, None, day(-20)), (62008, 62000, 'not_started', 8, 7, None, None, day(10))]
        rows += [(62010 + k, 62001, 'finished', h, h + 1, 1, 0, day(-40)) for k, h in enumerate((1, 3, 5))]
        rows += [(62013, 62001, 'not_started', 7, unrated, None, None, day(10))]
        minimum, forecast.MIN_FIT = forecast.MIN_FIT, 20
        try:
            x("INSERT INTO core.competitions(id, name) VALUES (62000, 'national-league-north'), (62001, 'national-league-south')")
            x("""INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label, cup_key) VALUES
                 (62000, 62000, 2025, '2025/2026', 'open-matchday:ENG_6_national-league-north:2025/2026'),
                 (62001, 62001, 2025, '2025/2026', 'open-matchday:ENG_6_national-league-south:2025/2026')""")
            x("INSERT INTO core.teams(id, name) VALUES (%s, 'Unrated FC')", (unrated,))
            for row in rows:
                x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, home_score, away_score, match_date)
                     VALUES (%s, %s, 2025, 'openfootball', %s, %s, %s, %s, %s, %s)""", row)
            forecast.refresh(self.db, 2025)
            projected = {team: (played, points, float(mean)) for team, played, points, mean in x(
                "SELECT team_id, played, points, projected_points FROM agg.season_projections WHERE competition_season_id = 62000").fetchall()}
            self.assertEqual({team: row[:2] for team, row in projected.items()},
                             {1: (2, 3), 2: (2, 3), 3: (1, 3), 4: (1, 0), 5: (1, 3), 6: (1, 0), 7: (1, 3), 8: (1, 0)})
            for team in (3, 4, 7, 8):  # a match left: the postponed one, the one to play
                self.assertGreater(projected[team][2], projected[team][1])
            for team in (1, 2, 5, 6):  # none left: the old copy and the canceled match are not replayed
                self.assertEqual(projected[team][2], projected[team][1])
            # 91s: no Elo for a club still to play, no projection of its league.
            self.assertEqual(self.one("SELECT count(*) FROM agg.season_projections WHERE competition_season_id = 62001")[0], 0)
            self.assertEqual(self.one("SELECT count(*) FROM agg.season_projection_places WHERE competition_season_id = 62001")[0], 0)
        finally:
            forecast.MIN_FIT = minimum
            # The base as it was found, for the cases that follow, whatever was written before a failure.
            for statement in ("DELETE FROM agg.match_forecasts WHERE match_id BETWEEN 62000 AND 62013",
                              "DELETE FROM agg.season_projections WHERE competition_season_id IN (62000, 62001)",
                              "DELETE FROM core.matches WHERE id BETWEEN 62000 AND 62013",
                              "DELETE FROM core.competition_seasons WHERE id IN (62000, 62001)",
                              "DELETE FROM core.competitions WHERE id IN (62000, 62001)"):
                x(statement)
            x("DELETE FROM core.teams WHERE id = %s", (unrated,))

    # §60: the Ballon d'Or is published alongside Score Agonetic. These cases run before the tests adding a World Cup
    # final or matches to play (test_zzz*), and each puts the base back as it found it.

    AWARD = """SELECT player_id, team_id, position, universe, eligible, linked, top_division, measured, individual, collective, card_points,
                      fair_play_minutes, fair_play, z_individual, z_collective, z_fair_play, level, score, rank, reason
               FROM agg.player_award WHERE season_id = 2025 ORDER BY player_id"""
    HONOURS = """SELECT player_id, team_id, competition_season_id, kind, reached, league_rank, progress, factor, prestige, share, value, reason
                 FROM agg.player_award_honours WHERE season_id = 2025 ORDER BY player_id, competition_season_id, team_id"""
    LEVEL_TABLES = {
        "player_level": "SELECT * FROM agg.player_level WHERE season_id = 2025 ORDER BY player_id",
        "player_level_cells": "SELECT * FROM agg.player_level_cells WHERE season_id = 2025 ORDER BY player_id, position, team_id",
        "player_power": "SELECT * FROM agg.player_power WHERE season_id = 2025 ORDER BY player_id",
        "level_runs": "SELECT id, status, started_at FROM agg.level_runs WHERE season_id = 2025 ORDER BY id",
        "power_runs": "SELECT id, status, started_at FROM agg.power_runs WHERE kind = 'players' AND season_id = 2025 ORDER BY id",
    }

    def award_rows(self):
        names = ("player", "team", "position", "universe", "eligible", "linked", "top_division", "measured", "individual", "collective", "card_points",
                 "fair_play_minutes", "fair_play", "z_individual", "z_collective", "z_fair_play", "level", "score", "rank", "reason")
        return {r[0]: dict(zip(names, r)) for r in self.db.execute(self.AWARD).fetchall()}

    def honours(self, edition=None):
        names = ("player", "team", "edition", "kind", "reached", "league_rank", "progress", "factor", "prestige", "share", "value", "reason")
        rows = [dict(zip(names, r)) for r in self.db.execute(self.HONOURS).fetchall()]
        return [r for r in rows if edition is None or r["edition"] == edition]

    def award_run(self):
        return self.one("""SELECT id, version, status, level_run_id, reference_season, players, settings, spreads, started_at
                           FROM agg.award_runs WHERE season_id = 2025 AND status = 'published'""")

    def snapshot(self, queries):
        return {name: self.db.execute(sql).fetchall() for name, sql in queries.items()}

    def standings(self):
        return dict(self.db.execute("""SELECT team_id, position FROM api.standings
                                       WHERE competition_season_id = 1 AND stage IS NULL AND group_name IS NULL""").fetchall())

    def award_cup(self, edition, key, matches):
        """A complementary cup edition of 2025 (results only, no player rows), as cups.save and open_matchday.save write
        it: a competition without a kind (§60.3), a collector's key; matches are (id, round name, home, away, status,
        score, extra time, shoot-out[, day], 1 October 2025 by default). Removed, and the race read again, after the case."""
        from vega import award

        x = self.db.execute
        x("INSERT INTO core.competitions(id,name) VALUES(%s,%s)", (edition, f"Coupe {edition}"))
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,cup_key) VALUES(%s,%s,2025,'2025/2026',%s)",
          (edition, edition, key))
        rounds = {}
        for mid, name, home, away, status, score, extra, shootout, *day in matches:
            if name not in rounds:
                rounds[name] = x("INSERT INTO core.rounds(competition_season_id,name) VALUES(%s,%s) RETURNING id", (edition, name)).fetchone()[0]
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,round_id,home_team_id,away_team_id,home_score,away_score,
                   home_score_et,away_score_et,home_penalty_score,away_penalty_score,match_date)
                 VALUES(%s,%s,2025,'openfootball',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
              (mid, edition, status, rounds[name], home, away, *(score or (None, None)), *(extra or (None, None)), *(shootout or (None, None)),
               day[0] if day else "2025-10-01"))

        def remove():
            x("DELETE FROM core.matches WHERE competition_season_id = %s", (edition,))
            x("DELETE FROM core.rounds WHERE competition_season_id = %s", (edition,))
            x("DELETE FROM core.competition_seasons WHERE id = %s", (edition,))
            x("DELETE FROM core.competitions WHERE id = %s", (edition,))
            award.reread(self.db, 2025)

        self.addCleanup(remove)

    # One national cup edition of 2025 for each of the five countries, keyed as their collectors key them; one ordinary round between clubs 7 and 8 (no
    # honour of its own). Editions 91 to 95.
    HELD = {"ENG": "open-cups:efl-cup-archive:2025/2026", "ESP": "open-matchday:ESP_CUP_copa-del-rey:2025/2026",
            "GER": "open-cups:germany-cup-archive:2025/2026", "ITA": "open-matchday:ITA_CUP_coppa-italia:2025/2026",
            "FRA": "open-cups:france-cup:2025/2026"}

    def held_cups(self, *countries):
        for n, country in enumerate(countries or self.HELD):
            edition = 91 + list(self.HELD).index(country)
            self.award_cup(edition, self.HELD[country], [(9910 + edition - 90, "1. Runde", 7, 8, "finished", (1, 0), None, None)])

    def test_60_the_race_is_computed_and_stored_by_the_ranking_s_run(self):
        # 60.1, « Stored » and « When »: one published run of the present version and settings, reading the year's
        # published level; a row per men's player with a level; the synthetic league's 88 players all in the race.
        from vega import award, level

        run, version, status, level_run, reference, players, settings, spreads, _ = self.award_run()
        self.assertEqual((version, status, players, reference), (award.AWARD_VERSION, "published", 88, 2025))
        self.assertEqual(settings, award.SETTINGS)
        self.assertEqual(level_run, self.level_run()[0])
        self.assertEqual(set(spreads), {"individual", "collective", "fair_play", "collective_scale", "national_cups"})
        self.assertTrue(set(spreads["fair_play"]) <= set(level.POSITIONS))
        # Award v2: fixed concave collective scale across seasons; no national cup in the base.
        scale = spreads["collective_scale"]
        self.assertEqual(scale, {"mode": "concave_bounded", "c": award.COLLECTIVE_SCALE_C, "source": "fixed"})
        self.assertEqual(spreads["national_cups"], {"counted": False, "held": [], "mode": "auto_league_factor"})
        rows = self.award_rows()
        self.assertEqual(set(rows), {p for p, *_ in self.facts["players"]})
        self.assertEqual(sorted(r["rank"] for r in rows.values()), list(range(1, 89)))
        self.assertTrue(all(r["reason"] is None and r["universe"] == "men" and r["eligible"] and r["linked"] and r["top_division"] and r["measured"]
                            for r in rows.values()))
        self.assertTrue(all(0 < r["score"] < 100 for r in rows.values()))
        # The race in its order: by A, the best first.
        ordered = sorted(rows.values(), key=lambda r: r["rank"])
        self.assertTrue(all(a["level"] >= b["level"] for a, b in zip(ordered, ordered[1:])))
        self.assertEqual(self.one("SELECT count(*) FROM agg.award_runs WHERE season_id = 2025 AND status = 'published'")[0], 1)
        self.assertEqual(self.one("SELECT count(*) FROM api.award_race WHERE season_id = 2025")[0], 88)

    def test_60b_the_individual_part_is_the_year_s_level_without_the_year_before(self):
        # Award v3 (stationary_v3): individual is zero-minutes-subsidy stationary index J_p on the award year alone,
        # centered at 0.0 (both positive & negative values across the league) and decoupled from predictive shrinkage.
        from vega import award  # noqa: F401

        level = dict(self.db.execute("SELECT player_id, level FROM agg.player_level WHERE season_id = 2025").fetchall())
        rows = self.award_rows()
        self.assertEqual(set(rows), set(level))
        self.assertTrue(any(r["individual"] > 0 for r in rows.values()))
        self.assertTrue(any(r["individual"] < 0 for r in rows.values()))
        self.assertTrue(any(abs(r["individual"] - level[p]) > 1.0 for p, r in rows.items()))

    def test_60d_league_honours_by_the_final_table(self):
        ranks = self.standings()
        self.assertEqual(ranks, {8: 1, 6: 2, 2: 3, 5: 4, 4: 5, 7: 6, 3: 7, 1: 8})
        values = {1: 0.5, 2: 0.2, 3: 0.1, 4: 0.05}
        league = self.honours(1)
        self.assertEqual(len(league), 88)  # every league honour is kept, whatever its rank
        rows = self.award_rows()
        for h in league:
            self.assertEqual((h["kind"], h["reached"], h["league_rank"], h["reason"]), ("league", None, ranks[h["team"]], None), h)
            self.assertAlmostEqual(h["progress"], 1.0)
            self.assertAlmostEqual(h["factor"], 1.0)  # the strongest league of the base
            self.assertAlmostEqual(h["share"], 1.0)  # 14 of 14 matches
            self.assertAlmostEqual(h["value"], values.get(ranks[h["team"]], 0.0), places=6)
            self.assertAlmostEqual(rows[h["player"]]["collective"], h["value"], places=6)
        self.assertEqual(len(self.honours()), 88)  # no other honour in the base

    def test_60e_a_player_of_two_clubs_has_the_honours_of_each(self):
        # 105 plays 7 matches for club 1 (rank 8), then 7 for club 2 (rank 3), in 205's place; club 1 fields 9105
        # in the other 7.
        from vega import award, power  # noqa: F401

        x = self.db.execute
        mine = [m for (m,) in x("""SELECT p.match_id FROM core.player_match_stats p JOIN core.matches m ON m.id = p.match_id
                                   WHERE p.season_id = 2025 AND p.player_id = 105 AND 2 NOT IN (m.home_team_id, m.away_team_id)
                                   ORDER BY p.match_id LIMIT 7""").fetchall()]
        theirs = [m for (m,) in x("""SELECT p.match_id FROM core.player_match_stats p JOIN core.matches m ON m.id = p.match_id
                                     WHERE p.season_id = 2025 AND p.player_id = 205 AND 1 NOT IN (m.home_team_id, m.away_team_id)
                                     ORDER BY p.match_id LIMIT 7""").fetchall()]
        self.assertEqual((len(mine), len(theirs)), (7, 7))
        move = ["UPDATE core.player_match_stats SET player_id = %s WHERE season_id = 2025 AND player_id = %s AND match_id = ANY(%s)",
                "UPDATE core.lineup_players SET player_id = %s WHERE season_id = 2025 AND player_id = %s AND match_id = ANY(%s)"]
        x("INSERT INTO core.players(id,name) VALUES(9105,'P9105')")
        try:
            for sql in move:
                x(sql, (9105, 105, mine))
                x(sql, (105, 205, theirs))
            power.refresh_players(self.db, 2025)
            got = [(h["team"], h["league_rank"], h["share"], h["value"]) for h in self.honours(1) if h["player"] == 105]
            self.assertEqual([g[:2] for g in got], [(1, 8), (2, 3)])
            self.assertAlmostEqual(got[0][2], 0.5)
            self.assertAlmostEqual(got[1][2], 0.5)
            self.assertAlmostEqual(got[0][3], 0.0)
            self.assertAlmostEqual(got[1][3], 0.5 * 0.2 * 0.5)
            self.assertAlmostEqual(self.award_rows()[105]["collective"], 0.05, places=6)
        finally:
            for sql in move:
                x(sql, (205, 105, theirs))
                x(sql, (105, 9105, mine))
            power.refresh_players(self.db, 2025)
            x("DELETE FROM core.players WHERE id = 9105")
        self.assertEqual(len(self.honours(1)), 88)

    def test_60f_a_final_won_on_penalties_and_one_without_a_winner(self):
        from vega import award

        self.held_cups()
        self.award_cup(70, "open-cups:fa-cup-archive:2025/2026", [(9701, "Final", 1, 2, "finished", (1, 1), (1, 1), (4, 3))])
        self.award_cup(71, "open-cups:copa-del-rey-archive:2025/2026", [(9711, "Final", 3, 4, "finished", (1, 1), None, None)])
        award.reread(self.db, 2025)
        reached = {(h["edition"], h["team"]): (h["kind"], h["reached"], h["reason"]) for h in self.honours() if h["edition"] in (70, 71)}
        self.assertEqual(reached, {(70, 1): ("national_cup", "winner", None), (70, 2): ("national_cup", "final", None),
                                   (71, 3): ("national_cup", "final", "no_winner"), (71, 4): ("national_cup", "final", "no_winner")})
        # No player rows: the share is his minutes in the club's PitchAPI matches of the edition's window, all of them.
        cup = self.honours(70)
        self.assertEqual(len(cup), 22)
        self.assertTrue(all(abs(h["share"] - 1.0) < 1e-9 for h in cup))
        self.assertTrue(all(abs(h["value"] - (award.CUP_VALUE if h["team"] == 1 else award.CUP_VALUE * award.ROUND_VALUE_NATIONAL_CUP["final"])) < 1e-6 for h in cup))

    def test_shootout_query_rollback_allows_fallback_and_preserves_a_published_race(self):
        from unittest.mock import patch
        from vega import award

        self.held_cups()
        self.award_cup(70, "open-cups:fa-cup-archive:2025/2026", [(9701, "Final", 1, 2, "finished", (1, 1), None, (4, 3))])
        award.reread(self.db, 2025)
        before = self.award_run(), self.award_rows(), self.honours()
        self.db.execute("UPDATE core.matches SET home_penalty_score=NULL, away_penalty_score=NULL WHERE id=9701")
        with patch.object(award, "EVENT_SHOOTOUTS", "SELECT 1 / 0 WHERE %(ids)s::int[] IS NOT NULL"):
            with self.subTest("no independent evidence"), self.assertRaisesRegex(RuntimeError, "shootout"):
                with self.db.transaction():
                    award.reread(self.db, 2025)
            self.assertEqual((self.award_run(), self.award_rows(), self.honours()), before)
            with self.subTest("reviewed evidence survives SQL error"), self.db.transaction():
                with patch.object(award, "listed_shootouts", return_value={9701: (4, 3)}):
                    self.assertGreater(award.reread(self.db, 2025), 0)
                self.assertEqual(self.db.execute("SELECT 1").fetchone(), (1,))
                self.assertEqual(self.honours(), before[2])

    def test_60g_quarter_finalists_eliminated_or_still_to_play(self):
        from vega import award

        self.held_cups()
        self.award_cup(72, "open-cups:coppa-italia-archive:2025/2026", [(9721, "Quarter-finals", 5, 6, "finished", (0, 2), None, None),
                                                            (9722, "Quarter-finals", 7, 8, "not_started", None, None, None)])
        award.reread(self.db, 2025)
        reached = {(h["team"], h["reached"]) for h in self.honours(72)}
        self.assertEqual(reached, {(5, "quarter_final"), (6, "quarter_final"), (7, "quarter_final"), (8, "quarter_final")})

    def test_60h_a_league_with_one_match_to_play(self):
        from vega import award

        x = self.db.execute
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
             VALUES(9057,1,2025,'pitchapi','not_started',1,2,'2025-10-08')""")
        try:
            award.reread(self.db, 2025)
            league = self.honours(1)
            self.assertEqual(len(league), 88)
            # Ballon d'Or v3 (02 §3.B): unfinished league uses worst-case rank_secured (no fictitious title while rivals can catch up).
            # Teams 6 & 8 lead on 21 pts while team 2 (20 pts, 1 game left -> 23) and team 1 (18 pts, 1 game left -> 21) can catch/tie -> secured rank = 4!
            top_secured = [h for h in league if h["team"] in (6, 8)]
            self.assertTrue(all(h["league_rank"] == 4 and abs(h["value"] - 0.5 * 0.1) < 1e-6 for h in top_secured))
            self.assertTrue(all(h["league_rank"] > 4 and h["value"] == 0.0 for h in league if h["team"] not in (6, 8)))
            self.assertEqual(sorted(r["rank"] for r in self.award_rows().values()), list(range(1, 89)))  # the race exists
        finally:
            x("DELETE FROM core.matches WHERE id = 9057")
            award.reread(self.db, 2025)
        self.assertTrue(all(abs(h["progress"] - 1.0) < 1e-9 for h in self.honours(1)))

    def test_60i_card_points_of_the_covered_matches(self):
        # Match 17, club 3 at club 4: 301 a yellow, a second yellow and its red; 302 a direct red; 303 a yellow then a
        # direct red. Its events are covered; no other match's are.
        from vega import award

        x = self.db.execute
        events = [(301, 20, "yellow_card"), (301, 60, "second_yellow"), (301, 60, "red_card"), (302, 30, "red_card"),
                  (303, 10, "yellow_card"), (303, 50, "red_card")]
        try:
            for seq, (player, minute, kind) in enumerate(events, 1):
                x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,player_id)
                     VALUES(2025,17,3,%s,%s,%s,%s)""", (seq, kind, minute, player))
            x("UPDATE core.match_coverage SET events = 'ok' WHERE season_id = 2025 AND match_id = 17")
            award.reread(self.db, 2025)
            rows = self.award_rows()
            self.assertEqual([rows[p]["card_points"] for p in (301, 302, 303)], [3, 4, 5])
            played = {p for (p,) in x("SELECT player_id FROM core.player_match_stats WHERE season_id = 2025 AND match_id = 17").fetchall()}
            self.assertEqual(len(played), 22)
            self.assertEqual({p for p, r in rows.items() if r["fair_play_minutes"] > 0}, played)
            self.assertTrue(all(rows[p]["fair_play_minutes"] == 90 for p in played))
            self.assertEqual(sum(r["card_points"] for r in rows.values()), 12)
            # Pulled to the centre-backs' mean: the clean covered centre-back above, the direct reds below, the worst last.
            self.assertEqual({rows[p]["position"] for p in (302, 303, 402)}, {"centre_back"})
            self.assertGreater(rows[402]["fair_play"], rows[302]["fair_play"])
            self.assertGreater(rows[302]["fair_play"], rows[303]["fair_play"])
            self.assertTrue(all(abs(r["z_fair_play"]) <= award.Z_CAP for r in rows.values()))
        finally:
            x("DELETE FROM core.match_events WHERE season_id = 2025 AND match_id = 17")
            x("UPDATE core.match_coverage SET events = 'pending' WHERE season_id = 2025 AND match_id = 17")
            award.reread(self.db, 2025)

    def test_a_card_for_an_unused_substitute_does_not_change_fair_play(self):
        from vega import award

        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            mid = x("""SELECT min(match_id) FROM core.player_match_stats
                       WHERE season_id=2025 AND player_id=302 AND match_id<>17""").fetchone()[0]
            x("UPDATE core.match_coverage SET events='ok' WHERE season_id=2025 AND match_id IN (17,%s)", (mid,))
            x("UPDATE core.lineup_players SET is_starter=false WHERE season_id=2025 AND match_id=%s AND player_id=302", (mid,))
            x("DELETE FROM core.player_match_stats WHERE season_id=2025 AND match_id=%s AND player_id=302", (mid,))
            x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, player_id)
                 VALUES (2025,17,3,1,'red_card',30,302)""")
            award.reread(self.db, 2025)
            before = self.award_rows()[302]
            self.assertEqual((before["card_points"], before["fair_play_minutes"]), (4, 90))
            x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, player_id)
                 VALUES (2025,%s,3,1,'yellow_card',60,302)""", (mid,))
            award.reread(self.db, 2025)
            self.assertEqual(self.award_rows()[302], before)
            self.assertEqual(x("SELECT player_id FROM core.match_events WHERE season_id=2025 AND match_id=%s", (mid,)).fetchall(),
                             [(302,)])

            # The award spans two partitions. Restrict additional sheet/appearance
            # checks to the actors in the two covered cards.
            window = {"start": date(2025, 8, 1), "end": date(2026, 8, 1),
                      "seasons": [2025, 2026], "friendlies": award.friendlies(self.db)}
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + award.CARDS, window).fetchone()[0][0]["Plan"]
            self.assertEqual((plan["Actual Rows"], plan["Temp Written Blocks"]), (1, 0))
            nodes = [plan]
            for node in nodes:
                nodes += node.get("Plans", [])
            for table in ("lineup_players", "player_match_stats", "match_events"):
                reads = [n for n in nodes if n.get("Relation Name", "").startswith(table) and n["Actual Loops"]]
                self.assertTrue(reads, table)
                for read in reads:
                    self.assertTrue(read["Relation Name"].endswith(("2025", "2026")), read["Relation Name"])
                    self.assertLessEqual(read["Actual Rows"] * read["Actual Loops"], 2, read)

            def conduct():
                return award.read_inputs(self.db, 2025)["cards"][302]

            # Real entry or measured minutes override a bench listing.
            with self.db.transaction(force_rollback=True):
                x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, player_id, related_player_id)
                     VALUES (2025,%s,3,2,'substitution',45,301,302)""", (mid,))
                self.assertEqual(conduct(), (5, 90))
            with self.db.transaction(force_rollback=True):
                x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played)
                     VALUES (2025,%s,3,302,0)""", (mid,))
                self.assertEqual(conduct(), (4, 90))
                x("UPDATE core.player_match_stats SET minutes_played=30 WHERE season_id=2025 AND match_id=%s AND player_id=302", (mid,))
                self.assertEqual(conduct(), (5, 120))
            # An incomplete sheet alone is insufficient to disqualify an identified card.
            x("DELETE FROM core.lineup_players WHERE season_id=2025 AND match_id=%s AND player_id=302", (mid,))
            self.assertEqual(conduct(), (5, 90))

    def test_60j_a_season_without_covered_events(self):
        from vega import award  # noqa: F401

        rows = self.award_rows()
        self.assertTrue(all(r["card_points"] == 0 and r["fair_play_minutes"] == 0 and r["z_fair_play"] == 0 for r in rows.values()))
        by_position = defaultdict(set)
        for r in rows.values():
            by_position[r["position"]].add(round(r["fair_play"], 9))
        self.assertTrue(all(len(values) == 1 for values in by_position.values()), by_position)  # the position's mean

    def test_60k_a_keeper_not_measured_is_out_of_the_race(self):
        from vega import award, power  # noqa: F401

        x = self.db.execute
        keeper = 100
        matches = [m for (m,) in x("SELECT match_id FROM core.player_match_stats WHERE season_id = 2025 AND player_id = %s ORDER BY match_id", (keeper,)).fetchall()]
        kept = dict(x("SELECT match_id, goals_prevented FROM core.player_match_stats WHERE season_id = 2025 AND player_id = %s", (keeper,)).fetchall())
        try:
            x("UPDATE core.player_match_stats SET goals_prevented = NULL WHERE season_id = 2025 AND player_id = %s AND match_id = ANY(%s)",
              (keeper, matches[:8]))  # 540 of his 1 260 minutes in goal: under half
            power.refresh_players(self.db, 2025)
            row = self.award_rows()[keeper]
            self.assertEqual((row["measured"], row["rank"], row["reason"]), (False, None, "keeper_data"))
            self.assertTrue(all(row[k] is not None for k in ("individual", "collective", "fair_play", "level", "score")))
            self.assertEqual(sorted(r["rank"] for p, r in self.award_rows().items() if p != keeper), list(range(1, 88)))
            self.assertEqual(self.award_run()[5], 88)  # computed and kept, out of the race
        finally:
            for match, prevented in kept.items():
                x("UPDATE core.player_match_stats SET goals_prevented = %s WHERE season_id = 2025 AND player_id = %s AND match_id = %s", (prevented, keeper, match))
            power.refresh_players(self.db, 2025)
        self.assertIsNotNone(self.award_rows()[keeper]["rank"])

    def test_60o_a_cup_written_after_its_race_is_read_again_alone(self):
        from vega import award, power

        x = self.db.execute
        self.held_cups()  # the five countries' cups in the base (§60.3), read before the case
        award.reread(self.db, 2025)
        self.assertEqual(award.due(self.db), [])
        before = self.snapshot(self.LEVEL_TABLES)
        run = self.award_run()[0]
        collective = {p: r["collective"] for p, r in self.award_rows().items()}
        self.award_cup(73, "open-cups:knvb-beker-archive:2025/2026", [(9731, "Final", 1, 3, "finished", (2, 0), None, None)])
        self.assertEqual(award.due(self.db), [2025])
        self.assertEqual(power.stale_rankings(self.db), [])  # the ranking and the level are not run again
        award.reread(self.db, 2025)
        self.assertEqual({(h["team"], h["reached"]) for h in self.honours(73)}, {(1, "winner"), (3, "final")})
        rows = self.award_rows()
        for p, r in rows.items():
            gained = {1: award.CUP_VALUE, 3: award.CUP_VALUE * award.ROUND_VALUE_NATIONAL_CUP["final"]}.get(p // 100, 0.0)
            self.assertAlmostEqual(r["collective"], collective[p] + gained, places=6)
        self.assertEqual(self.snapshot(self.LEVEL_TABLES), before)
        self.assertNotEqual(self.award_run()[0], run)  # a new run of the race, published
        self.assertEqual(self.one("SELECT count(*) FROM agg.award_runs WHERE season_id = 2025 AND status = 'published'")[0], 1)
        self.assertEqual(award.due(self.db), [])
        self.assertEqual(x("SELECT count(*) FROM agg.player_award WHERE season_id = 2025").fetchone()[0], 88)

    def test_60p_a_race_of_another_version_or_other_settings_or_missing(self):
        from vega import award, power

        x = self.db.execute
        self.assertEqual(power.stale_rankings(self.db), [])
        self.assertEqual(award.stale(self.db), [])
        for change in ("UPDATE agg.award_runs SET version = 'vega-award-v0' WHERE season_id = 2025 AND status = 'published'",
                       "UPDATE agg.award_runs SET settings = '{}' WHERE season_id = 2025 AND status = 'published'",
                       "UPDATE agg.award_runs SET status = 'superseded' WHERE season_id = 2025 AND status = 'published'"):
            x(change)
            self.assertEqual(award.stale(self.db), [2025], change)
            self.assertEqual(power.stale_rankings(self.db), [2025], change)
            power.refresh_players(self.db, 2025)
            self.assertEqual(power.stale_rankings(self.db), [], change)
            self.assertEqual(self.award_run()[1:3], (award.AWARD_VERSION, "published"))
        # A race started before the year's level: computed again.
        x("UPDATE agg.award_runs SET started_at = started_at - interval '1 day' WHERE season_id = 2025 AND status = 'published'")
        self.assertEqual(power.stale_rankings(self.db), [2025])
        power.refresh_players(self.db, 2025)
        self.assertEqual(power.stale_rankings(self.db), [])

    def test_60t_the_level_and_the_ranking_are_not_touched_by_the_race(self):
        from vega import award

        before = self.snapshot(self.LEVEL_TABLES)
        award.reread(self.db, 2025)
        self.assertEqual(self.snapshot(self.LEVEL_TABLES), before)

    def test_60v_a_value_table_changed_then_the_race_read_again(self):
        # LEAGUE_RANKS given a fifth place: club 4 (fifth) gains it, and the run keeps the table it was given.
        from unittest import mock
        from vega import award

        self.assertEqual(self.standings()[4], 5)
        try:
            with mock.patch.dict(award.LEAGUE_RANKS, {5: 0.05}):
                award.reread(self.db, 2025)
                self.assertEqual(self.award_run()[6]["league_ranks"]["5"], 0.05)
            rows = self.award_rows()
            for h in self.honours(1):
                if h["team"] == 4:
                    self.assertAlmostEqual(h["value"], 0.5 * 0.05, places=6)
                    self.assertAlmostEqual(rows[h["player"]]["collective"], 0.025, places=6)
            self.assertEqual(award.stale(self.db), [2025])  # other settings than the present ones
        finally:
            award.reread(self.db, 2025)
        self.assertTrue(all(h["value"] == 0 for h in self.honours(1) if h["team"] == 4))
        self.assertEqual(award.stale(self.db), [])

    def test_60y_award_due_is_bounded_by_the_award_year(self):
        # After the 2025 race: a match of season 2026 dated 1 September 2026 (award year 2026) updated, then an event of
        # it, list nothing; a match of season 2026 dated 1 May 2026 (inside award year 2025) lists 2025.
        from vega import award
        from vega.store import Store

        x = self.db.execute
        with self.db.transaction():
            Store(self.db).season("2026/2027")
        self.assertEqual(award.due(self.db), [])
        x("INSERT INTO core.competitions(id,name,kind) VALUES(75,'Ligue 75','league')")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(75,75,2026,'2026/2027')")
        try:
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES(9751,75,2026,'pitchapi','finished',1,2,1,0,'2026-09-01')""")
            self.assertEqual(award.due(self.db), [])
            x("UPDATE core.matches SET home_score = 2, updated_at = clock_timestamp() WHERE season_id = 2026 AND id = 9751")
            self.assertEqual(award.due(self.db), [])
            x("INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,player_id) VALUES(2026,9751,1,1,'yellow_card',10,101)")
            self.assertEqual(award.due(self.db), [])
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES(9752,75,2026,'pitchapi','finished',2,1,0,0,'2026-05-01')""")
            self.assertEqual(award.due(self.db), [2025])
        finally:
            x("DELETE FROM core.match_events WHERE season_id = 2026 AND match_id = 9751")
            x("DELETE FROM core.matches WHERE season_id = 2026 AND id IN (9751, 9752)")
            x("DELETE FROM core.competition_seasons WHERE id = 75")
            x("DELETE FROM core.competitions WHERE id = 75")
        self.assertEqual(award.due(self.db), [])

    # The ranking's own tables, without their run's ids and times: what a run without the race writes.
    RUN_TABLES = {name: f"""SELECT to_jsonb(t) - ARRAY['run_id', 'calc_run_id', 'updated_at', 'graded_at', 'changed_at', 'computed_at', 'created_at']
                            FROM agg.{name} t WHERE season_id = 2025 ORDER BY {order}""" for name, order in (
        ("player_level", "player_id"), ("player_level_cells", "player_id, position, team_id"), ("player_power", "player_id"),
        ("player_power_matches", "match_id, player_id"), ("player_match_grades", "match_id, player_id"))}

    def test_60z_a_failure_of_the_race_never_blocks_the_ranking_or_the_level(self):
        # award.read_inputs (a statement error inside the read's transaction), award.compute, then award.write (after its
        # rows, a statement error inside the write's transaction) made to fail in turn.
        import contextlib
        import io
        from unittest import mock
        from vega import award, power

        x = self.db.execute
        power.refresh_players(self.db, 2025)  # the reference: a run whose race is published
        expected = self.snapshot(self.RUN_TABLES)
        race, rows, honours = self.award_run(), self.award_rows(), self.honours()
        real_write = award.write

        def read_fails(conn, season):
            conn.execute("SELECT 1 / 0")

        def compute_fails(people, inputs, spreads):
            raise ZeroDivisionError("a player's name")

        def write_fails(conn, *args):
            real_write(conn, *args)
            conn.execute("SELECT 1 / 0")

        failed = "SELECT version, settings, started_at, level_run_id, players, finished_at IS NOT NULL FROM agg.award_runs WHERE season_id = 2025 AND status = 'failed' ORDER BY id"
        before = len(x(failed).fetchall())
        for n, (step, target, broken) in enumerate((("read", "read_inputs", read_fails), ("compute", "compute", compute_fails),
                                                    ("write", "write", write_fails)), 1):
            out = io.StringIO()
            with mock.patch.object(award, target, broken), contextlib.redirect_stdout(out):
                power.refresh_players(self.db, 2025)
            ranking = self.one("SELECT id, started_at FROM agg.power_runs WHERE kind = 'players' AND season_id = 2025 AND status = 'published'")
            self.assertEqual(self.snapshot(self.RUN_TABLES), expected, step)
            runs = x(failed).fetchall()
            self.assertEqual(len(runs), before + n, step)
            self.assertEqual(runs[-1], (award.AWARD_VERSION, award.SETTINGS, ranking[1], self.level_run()[0], None, True), step)
            self.assertEqual(self.award_run(), race, step)  # the race published before, as it was
            self.assertEqual((self.award_rows(), self.honours()), (rows, honours), step)
            self.assertRegex(out.getvalue(), rf"award race failed season=2025 step={step} error=\S+")
            self.assertNotIn("a player's name", out.getvalue())
            self.assertNotIn("division by zero", out.getvalue())
            self.assertEqual((power.stale_rankings(self.db), award.stale(self.db)), ([], []), step)  # no loop
        # Repaired: the next ranking run publishes the race on its level.
        power.refresh_players(self.db, 2025)
        self.assertNotEqual(self.award_run()[0], race[0])
        self.assertEqual(self.award_run()[3], self.level_run()[0])
        self.assertEqual(self.award_rows(), rows)
        self.assertEqual(len(x(failed).fetchall()), before + 3)
        self.assertEqual((power.stale_rankings(self.db), award.stale(self.db)), ([], []))

    def test_60aa_a_memory_error_in_the_race_is_not_caught(self):
        from unittest import mock
        from vega import award, power

        runs = """SELECT 'power', id, status FROM agg.power_runs WHERE season_id = 2025 UNION ALL SELECT 'level', id, status FROM agg.level_runs
                  WHERE season_id = 2025 UNION ALL SELECT 'award', id, status FROM agg.award_runs WHERE season_id = 2025 ORDER BY 1, 2"""
        before = self.db.execute(runs).fetchall()

        def compute(people, inputs, spreads):
            raise MemoryError

        with mock.patch.object(award, "compute", compute), self.assertRaises(MemoryError):
            power.refresh_players(self.db, 2025)
        self.assertEqual(self.db.execute(runs).fetchall(), before)

    def test_60ac_players_at_the_edges_of_the_individual_part(self):
        # 9301 and 9302 play a national-team match alone (award cells, no club cell); 9303 comes on for club 1 in match 1
        # with no position in his line-up or his statistics. Nothing raises; a row is a men's level row's.
        from vega import award, power

        x = self.db.execute
        men = "SELECT player_id FROM agg.player_level WHERE season_id = 2025 AND universe = 'men'"
        x("INSERT INTO core.competitions(id,name,kind) VALUES(74,'Amicaux 74','cup')")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(74,74,2025,'2025/2026')")
        x("INSERT INTO core.teams(id,name,is_national) VALUES(83,'Nation 83',true),(84,'Nation 84',true)")
        x("INSERT INTO core.players(id,name) VALUES(9301,'P9301'),(9302,'P9302'),(9303,'P9303')")
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
             VALUES(9741,74,2025,'pitchapi','finished',83,84,1,1,'2025-11-15')""")
        x("INSERT INTO core.match_coverage(season_id,match_id) VALUES(2025,9741)")

        def plays(match, team, player, position, minutes):
            x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES(2025,%s,%s,%s,%s,%s)",
              (match, team, player, position is not None, position))
            x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,goals,xg,total_shots,recoveries,tackles,
                   accurate_passes,accurate_passes_total,touches) VALUES(2025,%s,%s,%s,%s,0,0.1,1,3,2,20,25,40)""", (match, team, player, minutes))

        try:
            plays(9741, 83, 9301, 93, 90)
            plays(9741, 84, 9302, 33, 90)
            power.refresh_players(self.db, 2025)
            rows = self.award_rows()
            self.assertFalse({9301, 9302} & set(rows))
            self.assertFalse({9301, 9302} & {p for (p,) in x(men).fetchall()})
            self.assertEqual(set(rows), {p for p, *_ in self.facts["players"]})
            self.assertEqual(sorted(r["rank"] for r in rows.values()), list(range(1, 89)))
            plays(1, 1, 9303, None, 30)
            power.refresh_players(self.db, 2025)
            self.assertEqual(set(self.award_rows()), {p for (p,) in x(men).fetchall()})
            self.assertTrue({p for p, *_ in self.facts["players"]} <= set(self.award_rows()))
        finally:
            x("DELETE FROM core.player_match_stats WHERE season_id = 2025 AND player_id IN (9301, 9302, 9303)")
            x("DELETE FROM core.lineup_players WHERE season_id = 2025 AND player_id IN (9301, 9302, 9303)")
            x("DELETE FROM core.match_coverage WHERE season_id = 2025 AND match_id = 9741")
            x("DELETE FROM core.matches WHERE season_id = 2025 AND id = 9741")
            x("DELETE FROM core.competition_seasons WHERE id = 74")
            x("DELETE FROM core.competitions WHERE id = 74")
            power.refresh_players(self.db, 2025)
            for table in ("agg.player_grade_exclusions", "agg.player_power_matches", "agg.player_match_grades"):
                x(f"DELETE FROM {table} WHERE player_id IN (9301, 9302, 9303)")
            x("DELETE FROM core.players WHERE id IN (9301, 9302, 9303)")
            x("DELETE FROM core.teams WHERE id IN (83, 84)")
        self.assertEqual(set(self.award_rows()), {p for p, *_ in self.facts["players"]})

    def test_a_friendly_leaves_the_race_as_it_was(self):
        # 02-ballon-dor.md § 1: friendlies are out of the race, the individual part and the fair play alike. The keepers of
        # clubs 1 and 2 meet with their nations, one of them sent off: nothing moves while the match is a friendly, and it
        # counts once it is a qualifier. Keepers alone, for the context fitted on the others to stay the same to the last digit.
        from vega import power

        x = self.db.execute

        def race():
            power.refresh_players(self.db, 2025)
            return self.award_rows()

        before = self.award_rows()
        for competition, name, key in ((78, "International Friendlies", "Intl_Friendlies"), (79, "UEFA World Cup Qualifiers", "UEFA_WC_Qualifiers")):
            x("INSERT INTO core.competitions(id,name,kind) VALUES(%s,%s,'international')", (competition, name))
            x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('competition','opta',%s,%s)", (key, competition))
            x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(%s,%s,2025,'2025/2026')", (competition, competition))
        x("INSERT INTO core.teams(id,name,is_national) VALUES(87,'Nation 87',true),(88,'Nation 88',true)")
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
             VALUES(9781,78,2025,'opta','finished',87,88,0,2,'2025-11-15')""")
        x("INSERT INTO core.match_coverage(season_id,match_id,events) VALUES(2025,9781,'ok')")
        for team, keeper, conceded, prevented in ((87, 100, 2, -1.5), (88, 200, 0, 1.5)):
            x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES(2025,9781,%s,%s,true,11)", (team, keeper))
            x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,goals,touches,saves,goals_conceded,goals_prevented)
                 VALUES(2025,9781,%s,%s,90,0,40,4,%s,%s)""", (team, keeper, conceded, prevented))
        x("INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,player_id) VALUES(2025,9781,87,1,'red_card',89,100)")
        try:
            self.assertEqual({p for p, r in race().items() if r != before.get(p)}, set())
            x("UPDATE core.matches SET competition_season_id = 79 WHERE season_id = 2025 AND id = 9781")
            qualifier = race()
            self.assertLess(qualifier[100]["individual"], before[100]["individual"])
            self.assertGreater(qualifier[200]["individual"], before[200]["individual"])
            self.assertEqual([(qualifier[p]["card_points"], qualifier[p]["fair_play_minutes"]) for p in (100, 200)], [(4, 90), (0, 90)])
        finally:
            for table in ("match_events", "player_match_stats", "lineup_players", "match_coverage"):
                x(f"DELETE FROM core.{table} WHERE season_id = 2025 AND match_id = 9781")
            x("DELETE FROM core.matches WHERE season_id = 2025 AND id = 9781")
            x("DELETE FROM core.competition_seasons WHERE id IN (78, 79)")
            x("DELETE FROM core.provider_ids WHERE entity_type = 'competition' AND entity_id IN (78, 79)")
            x("DELETE FROM core.competitions WHERE id IN (78, 79)")
            after = race()
            x("DELETE FROM core.teams WHERE id IN (87, 88)")
        self.assertEqual(after, before)

    def test_60ad_the_league_rank_is_read_from_the_base_tables(self):
        # The league's official table (sportscore, whole league) beside Agonetic's: agreeing, clubs 6 and 8 swapped (a points
        # deduction); one club's matches counted otherwise; two clubs at one place with different points.
        from vega import award

        x = self.db.execute
        vega = self.standings()
        self.assertEqual(vega, {8: 1, 6: 2, 2: 3, 5: 4, 4: 5, 7: 6, 3: 7, 1: 8})
        official = {8: 2, 6: 1, 2: 3, 5: 4, 4: 5, 7: 6, 3: 7, 1: 8}

        def table(ranks, played=None, points=None):
            x("DELETE FROM core.standings_official WHERE competition_season_id = 1")
            for team, rank in ranks.items():
                x("""INSERT INTO core.standings_official(competition_season_id,stage,group_name,team_id,position,played,points,source,as_of)
                     VALUES(1,NULL,NULL,%s,%s,%s,%s,'sportscore',now())""",
                  (team, rank, (played or {}).get(team, 14), (points or {}).get(team, 40 - 3 * rank)))
            award.reread(self.db, 2025)
            return {h["team"]: h["league_rank"] for h in self.honours(1)}

        try:
            self.assertEqual(table(official), official)
            self.assertEqual(table(official, played={1: 13}), vega)
            self.assertEqual(table({**official, 6: 1, 8: 1}, points={6: 37, 8: 36}), vega)
            seen = []

            class Seen:
                def __init__(self, conn):
                    self.conn = conn

                def execute(self, sql, *args, **kwargs):
                    seen.append(str(sql))
                    return self.conn.execute(sql, *args, **kwargs)

                def __getattr__(self, name):
                    return getattr(self.conn, name)

            award.read_inputs(Seen(self.db), 2025)
            self.assertTrue(seen)
            self.assertEqual([s for s in seen if "api." in s], [])
            self.assertFalse(self.one("SELECT has_schema_privilege('vega_calc', 'api', 'USAGE')")[0])
        finally:
            x("DELETE FROM core.standings_official WHERE competition_season_id = 1")
            award.reread(self.db, 2025)
        self.assertEqual({h["team"]: h["league_rank"] for h in self.honours(1)}, vega)

    def test_60ae_one_honour_per_team_and_real_competition(self):
        # PitchAPI's World Cup (l_1XLtP0) and OpenFootball's (world-cup-history) of the same year, the same final; the
        # German cup of OpenLigaDB and open-matchday's copy of it, the same final.
        from vega import award

        x = self.db.execute
        x("INSERT INTO core.competitions(id,name,kind) VALUES(76,'World Cup 76','international')")
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('competition','pitchapi','l_1XLtP0',76)")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(76,76,2025,'2026')")
        x("INSERT INTO core.teams(id,name,is_national) VALUES(85,'Nation 85',true),(86,'Nation 86',true)")
        final = x("INSERT INTO core.rounds(competition_season_id,name,stage) VALUES(76,'Final','final') RETURNING id").fetchone()[0]
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,round_id,home_team_id,away_team_id,home_score,away_score,match_date)
             VALUES(9761,76,2025,'pitchapi','finished',%s,85,86,2,0,'2026-07-19')""", (final,))
        for team, player in ((85, 105), (86, 205)):
            x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played) VALUES(2025,9761,%s,%s,90)""", (team, player))
        self.addCleanup(x, "DELETE FROM core.teams WHERE id IN (85, 86)")  # after the cups' own clean-up
        try:
            self.held_cups()
            self.award_cup(77, "open-cups:world-cup-history:2026", [(9771, "Final", 85, 86, "finished", (2, 0), None, None, "2026-07-19")])
            self.award_cup(78, "openligadb:germany-cup:2025/2026", [(9781, "Final", 1, 2, "finished", (1, 0), None, None)])
            self.award_cup(79, "open-matchday:GER_CUP_dfb-pokal:2025/2026", [(9791, "Final", 1, 2, "finished", (1, 0), None, None)])
            award.reread(self.db, 2025)
            got = {(h["player"], h["edition"]): h["reached"] for h in self.honours() if h["edition"] in (76, 77)}
            self.assertEqual(got, {(105, 76): "winner", (205, 76): "final"})
            self.assertEqual(self.honours(79), [])
            self.assertEqual({(h["team"], h["reached"]) for h in self.honours(78)}, {(1, "winner"), (2, "final")})
            self.assertEqual(len(self.honours(78)), 22)
        finally:
            x("DELETE FROM core.player_match_stats WHERE season_id = 2025 AND match_id = 9761")
            x("DELETE FROM core.matches WHERE season_id = 2025 AND id = 9761")
            x("DELETE FROM core.rounds WHERE competition_season_id = 76")
            x("DELETE FROM core.competition_seasons WHERE id = 76")
            x("DELETE FROM core.provider_ids WHERE entity_type = 'competition' AND entity_id = 76")
            x("DELETE FROM core.competitions WHERE id = 76")

    def test_60af_a_final_of_two_legs_is_won_on_aggregate(self):
        # Club 1 wins 3–0 at home, loses 1–0 away: 3–1 on aggregate, the second leg lost.
        from vega import award

        self.held_cups()
        self.award_cup(80, "open-cups:portugal-cup-archive:2025/2026", [(9801, "Final", 1, 2, "finished", (3, 0), None, None, "2025-10-01"),
                                                            (9802, "Final", 2, 1, "finished", (1, 0), None, None, "2025-10-02")])
        self.award_cup(81, "open-cups:swiss-cup-archive:2025/2026", [(9811, "Final", 3, 4, "finished", (2, 0), None, None, "2025-10-01"),
                                                            (9812, "Final", 4, 3, "not_started", None, None, None, "2025-10-02")])
        award.reread(self.db, 2025)
        reached = {(h["edition"], h["team"]): (h["reached"], h["reason"]) for h in self.honours() if h["edition"] in (80, 81)}
        self.assertEqual(reached, {(80, 1): ("winner", None), (80, 2): ("final", None), (81, 3): ("final", None), (81, 4): ("final", None)})

    # §60.3 (stage 1.1): a final's shoot-out from its copy, the national cups written as their collectors write them, the
    # five countries' cups, a year in progress on its reference year's k.

    def pitchapi_final(self, edition, provider, home, away, score, day, players):
        """A PitchAPI edition of 2025 holding one final (round stage `final`), with a player row for each (team, player)."""
        x = self.db.execute
        x("INSERT INTO core.competitions(id,name) VALUES(%s,%s)", (edition, f"Competition {edition}"))
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('competition','pitchapi',%s,%s)", (provider, edition))
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(%s,%s,2025,'2026')", (edition, edition))
        final = x("INSERT INTO core.rounds(competition_season_id,name,stage) VALUES(%s,'Final','final') RETURNING id", (edition,)).fetchone()[0]
        mid = 9000 + edition
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,round_id,home_team_id,away_team_id,home_score,away_score,match_date)
             VALUES(%s,%s,2025,'pitchapi','finished',%s,%s,%s,%s,%s,%s)""", (mid, edition, final, home, away, *score, day))
        for team, player in players:
            x("INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played) VALUES(2025,%s,%s,%s,90)", (mid, team, player))

        def remove():
            x("DELETE FROM core.player_match_stats WHERE season_id = 2025 AND match_id = %s", (mid,))
            x("DELETE FROM core.matches WHERE season_id = 2025 AND id = %s", (mid,))
            x("DELETE FROM core.rounds WHERE competition_season_id = %s", (edition,))
            x("DELETE FROM core.competition_seasons WHERE id = %s", (edition,))
            x("DELETE FROM core.provider_ids WHERE entity_type = 'competition' AND entity_id = %s", (edition,))
            x("DELETE FROM core.competitions WHERE id = %s", (edition,))
            award.reread(self.db, 2025)

        from vega import award

        self.addCleanup(remove)

    def test_60ag_a_final_takes_its_shoot_out_from_its_copy(self):
        # The World Cup 2022 final as production holds it: PitchAPI's 3–3 without a shoot-out; OpenFootball's copy the same
        # day, the same sides and ids, 3–3 (after extra time 3–3), 4–2 on penalties. Then the copy one day before.
        from vega import award

        x = self.db.execute
        x("INSERT INTO core.teams(id,name,is_national) VALUES(87,'Nation 87',true),(88,'Nation 88',true)")
        self.addCleanup(x, "DELETE FROM core.teams WHERE id IN (87, 88)")
        self.pitchapi_final(82, "l_1XLtP0", 87, 88, (3, 3), "2026-07-19", [(87, 105), (88, 205)])
        self.award_cup(83, "open-cups:world-cup-history:2026", [(9831, "Final", 87, 88, "finished", (3, 3), (3, 3), (4, 2), "2026-07-19")])
        award.reread(self.db, 2025)
        got = {(h["player"], h["edition"]): (h["reached"], h["reason"]) for h in self.honours() if h["edition"] in (82, 83)}
        self.assertEqual(got, {(105, 82): ("winner", None), (205, 82): ("final", None)})
        self.assertEqual(self.one("SELECT home_penalty_score, away_penalty_score FROM core.matches WHERE id = 9082"), (None, None))  # not written
        x("UPDATE core.matches SET match_date = '2026-07-18', home_team_id = 88, away_team_id = 87, home_penalty_score = 2, away_penalty_score = 4 WHERE id = 9831")
        award.reread(self.db, 2025)
        got = {(h["player"], h["edition"]): (h["reached"], h["reason"]) for h in self.honours() if h["edition"] in (82, 83)}
        self.assertEqual(got, {(105, 82): ("winner", None), (205, 82): ("final", None)})
        x("UPDATE core.matches SET away_score = 2, away_score_et = 2 WHERE id = 9831")  # another score: no copy
        award.reread(self.db, 2025)
        got = {(h["player"], h["edition"]): (h["reached"], h["reason"]) for h in self.honours() if h["edition"] in (82, 83)}
        self.assertEqual(got, {(105, 82): ("final", "no_winner"), (205, 82): ("final", "no_winner")})

    def test_60at_a_listed_final_without_a_shoot_out_or_a_copy(self):
        # The Champions League 2026 final as production holds it: PitchAPI's PSG–Arsenal 1–1, no shoot-out, no copy; its
        # PitchAPI key in award.REVIEWED_SHOOTOUTS (4–3 for PSG). Then the row's own score other than the entry's.
        from vega import award

        x = self.db.execute
        x("INSERT INTO core.teams(id,name) VALUES(89,'Paris Saint-Germain'),(90,'Arsenal')")
        self.addCleanup(x, "DELETE FROM core.teams WHERE id IN (89, 90)")
        self.pitchapi_final(96, "l_0bfbkO", 89, 90, (1, 1), "2026-05-30", [(89, 105), (90, 205)])
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','pitchapi','m_0DIsqq',9096)")
        self.addCleanup(x, "DELETE FROM core.provider_ids WHERE entity_type = 'match' AND entity_id = 9096")
        award.reread(self.db, 2025)
        got = {(h["team"], h["reached"], h["reason"]) for h in self.honours(96)}
        self.assertEqual(got, {(89, "winner", None), (90, "final", None)})
        x("UPDATE core.matches SET home_score_et = 2, away_score_et = 2 WHERE id = 9096")  # the base wins: 2–2 after extra time, the entry ignored
        award.reread(self.db, 2025)
        self.assertEqual({(h["team"], h["reached"], h["reason"]) for h in self.honours(96)}, {(89, "final", "no_winner"), (90, "final", "no_winner")})

    def test_60ak_the_german_cup_written_as_openligadb_writes_it(self):
        from vega import award

        self.held_cups("ENG", "ESP", "ITA", "FRA")
        self.award_cup(84, "openligadb:germany-cup:2025/2026", [
            (9841, "Quarts de finale", 1, 3, "finished", (2, 0), None, None), (9842, "Quarts de finale", 2, 4, "finished", (1, 0), None, None),
            (9843, "Quarts de finale", 5, 6, "finished", (0, 1), None, None), (9844, "Quarts de finale", 7, 8, "finished", (1, 2), None, None),
            (9845, "Demi-finales", 1, 6, "finished", (1, 0), None, None), (9846, "Demi-finales", 2, 8, "finished", (2, 1), None, None),
            (9847, "Finale", 1, 2, "finished", (3, 0), None, None)])
        award.reread(self.db, 2025)
        reached = {(h["team"], h["kind"], h["reached"], h["reason"]) for h in self.honours(84)}
        self.assertEqual(reached, {(1, "national_cup", "winner", None), (2, "national_cup", "final", None), (6, "national_cup", "semi_final", None),
                                   (8, "national_cup", "semi_final", None), (3, "national_cup", "quarter_final", None),
                                   (4, "national_cup", "quarter_final", None), (5, "national_cup", "quarter_final", None),
                                   (7, "national_cup", "quarter_final", None)})
        values = {
            1: award.CUP_VALUE * award.ROUND_VALUE_NATIONAL_CUP["winner"],
            2: award.CUP_VALUE * award.ROUND_VALUE_NATIONAL_CUP["final"],
            6: award.CUP_VALUE * award.ROUND_VALUE_NATIONAL_CUP["semi_final"],
            8: award.CUP_VALUE * award.ROUND_VALUE_NATIONAL_CUP["semi_final"],
        }
        self.assertTrue(all(abs(h["value"] - values.get(h["team"], 0.0)) < 1e-6 for h in self.honours(84)))
        self.assertEqual(self.award_run()[7]["national_cups"], {"counted": True, "held": ["ENG", "ESP", "FRA", "GER", "ITA"], "mode": "auto_league_factor"})

    def test_60al_the_fa_cup_archive_written_as_openfootball_writes_it(self):
        from vega import award

        self.held_cups()
        self.award_cup(85, "open-cups:fa-cup-archive:2025/2026", [
            (9851, "Quarterfinals", 5, 6, "finished", (0, 2), None, None), (9852, "Quarterfinals", 7, 8, "finished", (1, 0), None, None),
            (9853, "Quarterfinals", 3, 4, "finished", (2, 0), None, None), (9854, "Quarterfinals", 1, 2, "finished", (1, 0), None, None),
            (9855, "Semifinals", 6, 7, "finished", (2, 1), None, None), (9856, "Semifinals", 3, 1, "finished", (0, 1), None, None),
            (9857, "Final", 6, 1, "finished", (1, 0), None, None)])
        award.reread(self.db, 2025)
        self.assertEqual({(h["team"], h["kind"], h["reached"]) for h in self.honours(85)},
                         {(6, "national_cup", "winner"), (1, "national_cup", "final"), (7, "national_cup", "semi_final"), (3, "national_cup", "semi_final"),
                          (5, "national_cup", "quarter_final"), (8, "national_cup", "quarter_final"), (4, "national_cup", "quarter_final"),
                          (2, "national_cup", "quarter_final")})

    def test_60am_one_cup_of_two_sources_gives_one_honour(self):
        # The FA Cup in OpenFootball's archive and in open-matchday's folder; the German cup of OpenLigaDB and open-matchday.
        from vega import award

        self.held_cups()
        self.award_cup(86, "open-cups:fa-cup-archive:2025/2026", [(9861, "Final", 1, 2, "finished", (1, 0), None, None)])
        self.award_cup(87, "open-matchday:ENG_CUP_fa-cup:2025/2026", [(9871, "Final", 1, 2, "finished", (1, 0), None, None)])
        self.award_cup(88, "openligadb:germany-cup:2025/2026", [(9881, "Finale", 3, 4, "finished", (2, 0), None, None)])
        self.award_cup(89, "open-matchday:GER_CUP_dfb-pokal:2025/2026", [(9891, "Final", 3, 4, "finished", (2, 0), None, None)])
        award.reread(self.db, 2025)
        self.assertEqual({(h["team"], h["reached"]) for h in self.honours(86)}, {(1, "winner"), (2, "final")})
        self.assertEqual(self.honours(87), [])
        self.assertEqual({(h["team"], h["reached"]) for h in self.honours(88)}, {(3, "winner"), (4, "final")})
        self.assertEqual(self.honours(89), [])
        self.assertEqual(len([h for h in self.honours() if h["player"] == 101 and h["kind"] == "national_cup"]), 1)

    def test_60ar_a_year_in_progress_ends_on_its_reference_year_s_k(self):
        # The published 2025 run made a year in progress whose reference year (2026 here, a season without matches) has no
        # published run yet; then that reference run published, as if computed after it.
        from psycopg.types.json import Jsonb
        from vega import award
        from vega.store import Store

        x = self.db.execute
        with self.db.transaction():
            Store(self.db).season("2026/2027")
        own = self.award_run()[7]
        try:
            x("UPDATE agg.award_runs SET reference_season = 2026 WHERE season_id = 2025 AND status = 'published'")
            award.reread(self.db, 2025)
            spreads = self.award_run()[7]
            self.assertEqual(spreads["collective_scale"], {"mode": "concave_bounded", "c": award.COLLECTIVE_SCALE_C, "source": "fixed"})
            self.assertEqual(len(spreads["individual"]), len(own["individual"]))
            for got, kept in zip(spreads["individual"], own["individual"]):
                self.assertAlmostEqual(got, kept, places=6)
            self.assertEqual(award.stale(self.db), [])  # no loop
            reference = {**own, "individual": [own["individual"][0] + 10.0, own["individual"][1]],
                         "collective_scale": {"mode": "concave_bounded", "c": award.COLLECTIVE_SCALE_C, "source": "fixed"}}
            x("""INSERT INTO agg.award_runs(season_id, version, status, started_at, finished_at, reference_season, players, settings, spreads)
                 VALUES (2026, %s, 'published', clock_timestamp(), clock_timestamp(), 2026, 5, %s, %s)""",
              (award.AWARD_VERSION, Jsonb(award.settings()), Jsonb(reference)))
            award.reread(self.db, 2025)
            spreads = self.award_run()[7]
            self.assertEqual(spreads["collective_scale"], {"mode": "concave_bounded", "c": award.COLLECTIVE_SCALE_C, "source": "fixed"})
            for r in self.award_rows().values():
                self.assertAlmostEqual(r["z_collective"], award.collective_score(r["collective"]), places=5)
            self.assertEqual(award.stale(self.db), [])
        finally:
            x("DELETE FROM agg.award_runs WHERE season_id = 2026")
            x("UPDATE agg.award_runs SET reference_season = 2025 WHERE season_id = 2025 AND status = 'published'")
            award.reread(self.db, 2025)
        self.assertEqual(self.award_run()[7]["collective_scale"]["source"], "fixed")
        self.assertEqual(award.stale(self.db), [])

    def test_60as_the_national_cups_wait_for_the_five_countries(self):
        from vega import award

        self.award_cup(90, "openligadb:germany-cup:2025/2026", [(9901, "Finale", 1, 2, "finished", (3, 0), None, None)])
        award.reread(self.db, 2025)
        # Award v2 counts domestic cups automatically weighted by league_factor (no 5-country freeze).
        self.assertEqual({(h["team"], h["kind"], h["reached"]) for h in self.honours(90)}, {(1, "national_cup", "winner"), (2, "national_cup", "final")})
        self.assertEqual(self.award_run()[7]["national_cups"], {"counted": True, "held": ["GER"], "mode": "auto_league_factor"})
        self.held_cups("ENG", "ESP", "ITA", "FRA")
        award.reread(self.db, 2025)
        self.assertEqual({(h["team"], h["kind"], h["reached"]) for h in self.honours(90)}, {(1, "national_cup", "winner"), (2, "national_cup", "final")})
        self.assertEqual(self.award_run()[7]["national_cups"], {"counted": True, "held": ["ENG", "ESP", "FRA", "GER", "ITA"], "mode": "auto_league_factor"})

    def test_60au_reread_leaves_a_run_of_another_version_to_the_ranking(self):
        from vega import award

        x = self.db.execute
        before = self.award_run()
        honours = self.honours()
        try:
            x("UPDATE agg.award_runs SET version = 'vega-award-v1' WHERE id = %s", (before[0],))
            self.assertEqual(award.stale(self.db), [2025])
            self.assertEqual(award.reread(self.db, 2025), 0)
            after = self.award_run()
            self.assertEqual((after[0], after[1]), (before[0], "vega-award-v1"))  # nothing stored under the present version
            self.assertEqual(self.honours(), honours)
            self.assertEqual(award.stale(self.db), [2025])  # left to the next ranking's run, which reads the honours again
        finally:
            x("UPDATE agg.award_runs SET version = %s WHERE season_id = 2025 AND status = 'published'", (award.AWARD_VERSION,))
        self.assertEqual(award.stale(self.db), [])

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE")
        cls.db.close()

    @classmethod
    def build(cls, db=None):
        x = (cls.db if db is None else db).execute
        x("INSERT INTO core.competitions(id,name,country_code,kind) VALUES(1,'Ligue 1',NULL,'league')")
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('competition','pitchapi','l_3FJFUl',1)")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(1,1,2025,'2025/2026')")
        x("INSERT INTO core.teams(id,name) SELECT t, 'Club ' || t FROM generate_series(1,8) t")
        # A UEFA coefficient for club 1 only; the others take the association floor.
        x("INSERT INTO core.ranking_editions(id,kind,provider,label,is_current) VALUES(1,'uefa_clubs','uefa','2025/2026',true)")
        x("INSERT INTO core.ranking_rows(edition_id,row_no,team_id,position,points) VALUES(1,1,1,10,100)")
        players = []
        for team in TEAMS:
            for slot, (group, position) in enumerate(SQUAD):
                pid = team * 100 + slot
                players.append((pid, team, group, position))
                birth = "2000-01-01" if team == 1 else None
                x("INSERT INTO core.players(id,name,birth_date) VALUES(%s,%s,%s)", (pid, f"P{pid}", birth))
        facts = {k: {t: 0 for t in TEAMS} for k in ("points", "matches", "goals_for", "goals_against")}
        facts["recoveries"] = {}
        mid = 0
        for home in TEAMS:
            for away in TEAMS:
                if home == away:
                    continue
                mid += 1
                hs, as_ = (home * 3 + away) % 4, (away * 2 + home) % 3
                x(
                    "INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date) VALUES(%s,1,2025,'pitchapi','finished',%s,%s,%s,%s,'2025-10-01')",
                    (mid, home, away, hs, as_),
                )
                x("INSERT INTO core.match_coverage(season_id,match_id) VALUES(2025,%s)", (mid,))
                for team, gf, ga in ((home, hs, as_), (away, as_, hs)):
                    facts["points"][team] += 3 if gf > ga else 1 if gf == ga else 0
                    facts["matches"][team] += 1
                    facts["goals_against"][team] += ga
                    facts["goals_for"][team] += gf
                    x(
                        """INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,npxg,total_shots,shots_on_target,possession_pct,
                             passes,accurate_passes,touches_opp_box,big_chances,duels_won,aerials_won,tackles,interceptions,fouls,corners,
                             opposition_half_passes,own_half_passes,long_balls_accurate,accurate_crosses,xg_set_play)
                           VALUES(2025,%s,%s,'all',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (mid, team, 0.4 + 0.15 * team + 0.05 * (mid % 3), 0.35 + 0.15 * team, 8 + team + mid % 4, 3 + team % 3,
                         40 + team * 2 + (mid % 5), 300 + team * 20, 240 + team * 18, 15 + team, 1 + team % 4, 40 + mid % 7,
                         12 + team % 5, 14 + mid % 6, 9 + team % 4, 11 + mid % 3, 4 + team % 3, 120 + team * 10, 150 - team * 5,
                         20 + team % 6, 3 + mid % 4, 0.1 + 0.02 * team),
                    )
                for pid, team, group, position in players:
                    if team not in (home, away):
                        continue
                    # Player 102 (a defender) has no xG in one match: no xG ranking for him.
                    xg = None if (pid == 102 and mid == 1) else round(0.01 * (pid % 17), 2)
                    recoveries = (pid * 7 + mid) % 9
                    facts["recoveries"][pid] = facts["recoveries"].get(pid, 0) + recoveries
                    # As in production: the line-up carries the position, the statistics row has none.
                    x(
                        "INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES(2025,%s,%s,%s,true,%s)",
                        (mid, team, pid, position),
                    )
                    x(
                        """INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,position_id,minutes_played,goals,xg,
                             total_shots,recoveries,interceptions,tackles,clearances,shot_blocks,duels_won,duels_lost,accurate_passes,
                             accurate_passes_total,touches,chances_created,passes_into_final_third,dribbles_succeeded,touches_opp_box,saves,goals_prevented)
                           VALUES(2025,%s,%s,%s,%s,90,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (mid, team, pid, None, int((pid + mid) % 5 == 0), xg, pid % 4, recoveries, (pid + mid) % 4, (pid * 3 + mid) % 5,
                         (pid + 2 * mid) % 6, pid % 3, (pid * 5 + mid) % 8, (pid + mid) % 7, 20 + pid % 30, 30 + pid % 30,
                         40 + (pid * 11 + mid) % 25, (pid + mid) % 4, (pid * 2 + mid) % 6, pid % 5, (pid + mid) % 3,
                         (pid + mid) % 6 if group == "G" else None, 0.1 * ((pid + mid) % 3) if group == "G" else None),
                    )
        facts["players"] = players
        return facts

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def cohort(self, key):
        return self.one("SELECT id FROM agg.cohorts WHERE key=%s", key)[0]

    def test_cohorts_and_runs_of_a_season(self):
        keys = {k for (k,) in self.db.execute("SELECT key FROM agg.cohorts")}
        self.assertEqual(keys, {"team:2025:cs:1"} | {f"player:2025:cs:1:{g}" for g in "GDMO"})
        runs = self.db.execute("SELECT kind, cohort_definition FROM agg.calc_runs WHERE status='published'").fetchall()
        self.assertEqual(sum(kind == "percentiles" for kind, _ in runs), 5)
        self.assertEqual([scope for kind, scope in runs if kind == "levels"], ["season:2025"])
        self.assertEqual(self.one("SELECT count(*) FROM agg.calc_runs WHERE status='running'")[0], 0)

    def test_club_percentiles_ranks_and_size(self):
        cohort = self.cohort("team:2025:cs:1")
        ppm = {t: self.facts["points"][t] / self.facts["matches"][t] for t in TEAMS}
        gapm = {t: self.facts["goals_against"][t] / self.facts["matches"][t] for t in TEAMS}
        for team in TEAMS:
            value, pct, rank = self.one(
                "SELECT value, percentile, rank FROM agg.team_percentiles WHERE cohort_id=%s AND team_id=%s AND metric_key='ppm'", cohort, team
            )
            self.assertAlmostEqual(value, ppm[team], places=5)
            self.assertEqual(pct, centile(list(ppm.values()), ppm[team]))
            self.assertEqual(rank, 1 + sum(v > ppm[team] for v in ppm.values()))
            # Lower is better: the percentile is inverted and the rank counts lower values.
            pct, rank = self.one(
                "SELECT percentile, rank FROM agg.team_percentiles WHERE cohort_id=%s AND team_id=%s AND metric_key='goals_against_pm'", cohort, team
            )
            self.assertEqual(pct, centile(list(gapm.values()), gapm[team], -1))
            self.assertEqual(rank, 1 + sum(v < gapm[team] for v in gapm.values()))
        self.assertEqual(self.one("SELECT size FROM agg.cohorts WHERE id=%s", cohort)[0], 8)

    def test_player_percentiles_coverage_and_thresholds(self):
        defenders = self.cohort("player:2025:cs:1:D")
        keepers = self.cohort("player:2025:cs:1:G")
        d_players = [p for p, _, g, _ in self.facts["players"] if g == "D"]
        per90 = {p: 90 * self.facts["recoveries"][p] / (14 * 90) for p in d_players}
        for pid in (101, 204, 803):
            value, pct, rank = self.one(
                "SELECT value_p90, percentile, rank FROM agg.player_percentiles WHERE cohort_id=%s AND player_id=%s AND metric_key='recoveries'",
                defenders, pid,
            )
            self.assertAlmostEqual(value, per90[pid], places=4)
            self.assertEqual(pct, centile(list(per90.values()), per90[pid]))
            self.assertEqual(rank, 1 + sum(v > per90[pid] for v in per90.values()))
        # Player 102's xG is blank in one match that shows xG for others: a zero the source
        # did not write (068), so he is ranked on xG like the 31 others.
        self.assertEqual(self.one("SELECT xg_n, appearances FROM agg.player_season_stats WHERE player_id=102 AND competition_season_id=1"), (14, 14))
        self.assertIsNotNone(self.one("SELECT 1 FROM agg.player_percentiles WHERE cohort_id=%s AND player_id=102 AND metric_key='xg'", defenders))
        self.assertEqual(
            self.one("SELECT count(*) FROM agg.player_percentiles WHERE cohort_id=%s AND metric_key='xg'", defenders)[0], 32
        )
        # 8 keepers: values and ranks, but fewer than 30 peers so no percentile.
        self.assertEqual(
            self.one("SELECT count(*), count(percentile) FROM agg.player_percentiles WHERE cohort_id=%s AND metric_key='saves'", keepers),
            (8, 0),
        )

    def test_passing_ranks_need_a_record_for_every_appearance(self):
        from vega import calculator

        cohort = self.cohort("player:2025:cs:1:D")
        x = self.db.execute
        for minutes, made, tried in ((0, 0, 0), (None, 75, 76)):
            with self.subTest(minutes=minutes), self.db.transaction(force_rollback=True):
                x("""UPDATE core.player_match_stats SET minutes_played=%s, accurate_passes=%s, accurate_passes_total=%s
                     WHERE season_id=2025 AND player_id=101 AND match_id=2""", (minutes, made, tried))
                for passes in (None, 0):
                    x("""UPDATE core.player_match_stats SET accurate_passes=%s, accurate_passes_total=%s, touches=NULL
                         WHERE season_id=2025 AND player_id=101 AND match_id=1""", (passes, passes))
                    calculator.refresh_competition_season(self.db, 1)
                    models.refresh_cohort(self.db, cohort)
                    values = dict(x("""SELECT metric_key, value_p90 FROM agg.player_percentiles
                                        WHERE cohort_id=%s AND player_id=101 AND metric_key IN ('accurate_passes','pass_completion')""",
                                    (cohort,)).fetchall())
                    if passes is None:
                        self.assertEqual(values, {})
                    else:
                        # A known zero on the pitch counts. Unknown or zero minutes never do.
                        self.assertAlmostEqual(values["accurate_passes"], 12 * 31 / 13, places=4)
                        self.assertAlmostEqual(values["pass_completion"], 100 * 31 / 41, places=4)

    def expected_distribution(self):
        """The rows build() inserted, counted per line, metric and value (all play 90 minutes)."""
        expected = Counter()
        mid = 0
        for home in TEAMS:
            for away in TEAMS:
                if home == away:
                    continue
                mid += 1
                for pid, team, group, _ in self.facts["players"]:
                    if team not in (home, away):
                        continue
                    shots = pid % 4
                    xg = None if (pid == 102 and mid == 1) else round(0.01 * (pid % 17), 2)
                    won, lost = (pid * 5 + mid) % 8, (pid + mid) % 7
                    values = {
                        "appearances": 1.0,
                        "recoveries": float((pid * 7 + mid) % 9),
                        # No shot: no xG and nothing on target, both worth 0; unknown otherwise.
                        "xg": xg if xg is not None else (0.0 if shots == 0 else None),
                        "shots_on_target": 0.0 if shots == 0 else None,
                        "pass_accuracy": (20 + pid % 30) / (30 + pid % 30) * 100,
                        "duel_rate": won / (won + lost) * 100 if won + lost >= 4 else None,
                        "saves": float((pid + mid) % 6) if group == "G" else None,
                    }
                    for metric, value in values.items():
                        if value is not None:
                            expected[(group, metric, value)] += 1
        return dict(expected)

    def distribution(self, metrics):
        rows = self.db.execute(
            "SELECT profile_group, metric, value, appearances FROM agg.performance_distribution WHERE competition_season_id=1 AND metric = ANY(%s)",
            (sorted(metrics),),
        ).fetchall()
        return {(g, m, v): n for g, m, v, n in rows}

    def test_performance_distribution_counts_every_appearance(self):
        # 055: the calculator filled the histogram (setUpClass); the read sums these rows.
        expected = self.expected_distribution()
        metrics = {m for _, m, _ in expected}
        self.assertEqual(self.distribution(metrics), expected)
        self.assertEqual(sum(n for (_, m, _), n in expected.items() if m == "appearances"), 88 * 14)
        self.assertEqual(self.one("SELECT agg.refresh_performance_distribution(1)")[0], 0)  # nothing to rewrite
        # One appearance changes: its old value loses a peer, the new one appears. Without a
        # line-up position a keeper is known by his saves, anyone else joins the outfield line.
        x = self.db.execute
        keeper, mid_fielder = 100, 105  # both of team 1, at home in match 1
        try:
            x("UPDATE core.player_match_stats SET recoveries=99 WHERE season_id=2025 AND match_id=1 AND player_id=%s", (mid_fielder,))
            x("UPDATE core.lineup_players SET position_id=NULL WHERE season_id=2025 AND match_id=1 AND player_id = ANY(%s)", ([keeper, mid_fielder],))
            self.assertGreater(self.one("SELECT agg.refresh_performance_distribution(1)")[0], 0)
            now = self.distribution(metrics)
            self.assertEqual(now[("F", "recoveries", 99.0)], 1)
            self.assertEqual(now[("F", "appearances", 1.0)], 1)
            self.assertEqual(now[("M", "appearances", 1.0)], expected[("M", "appearances", 1.0)] - 1)
            self.assertEqual(now[("G", "appearances", 1.0)], expected[("G", "appearances", 1.0)])
            # Under 30 minutes the appearance is no peer.
            x("UPDATE core.player_match_stats SET minutes_played=29 WHERE season_id=2025 AND match_id=1 AND player_id=%s", (mid_fielder,))
            x("SELECT agg.refresh_performance_distribution(1)")
            self.assertNotIn(("F", "appearances", 1.0), self.distribution(metrics))
        finally:
            x("UPDATE core.player_match_stats SET recoveries=%s, minutes_played=90 WHERE season_id=2025 AND match_id=1 AND player_id=%s",
              ((mid_fielder * 7 + 1) % 9, mid_fielder))
            x("UPDATE core.lineup_players SET position_id=11 WHERE season_id=2025 AND match_id=1 AND player_id=%s", (keeper,))
            x("UPDATE core.lineup_players SET position_id=62 WHERE season_id=2025 AND match_id=1 AND player_id=%s", (mid_fielder,))
            x("SELECT agg.refresh_performance_distribution(1)")
        self.assertEqual(self.distribution(metrics), expected)

    def test_player_list_rows_hold_each_player_s_season(self):
        # 060: the calculator wrote the rows of the player list (setUpClass); the list sums them.
        matches, mid = {t: [] for t in TEAMS}, 0
        for home in TEAMS:
            for away in TEAMS:
                if home != away:
                    mid += 1
                    matches[home].append(mid)
                    matches[away].append(mid)

        def editions():
            return {r[0]: r[1:] for r in self.db.execute(
                """SELECT player_id, matches, total_minutes, unknown_matches, starts, known_starts, goals_sum, goals_count, goals_minutes,
                          xg_count, recoveries_sum, pass_accuracy_numerator, pass_accuracy_denominator, pass_accuracy_count,
                          identity_match_id, identity_team_id, latest_match_id, latest_position
                   FROM agg.player_list_editions WHERE competition_season_id=1 AND season_id=2025"""
            )}

        def clubs():
            return self.db.execute("SELECT player_id, team_id, first_order FROM agg.player_list_teams WHERE competition_season_id=1 ORDER BY 1").fetchall()

        def positions():
            return self.db.execute(
                "SELECT player_id, position_number, minutes, first_order FROM agg.player_list_positions WHERE competition_season_id=1 ORDER BY 1"
            ).fetchall()

        players = sorted(self.facts["players"])
        expected = {}
        for pid, team, _, position in players:
            mids = matches[team]  # all on the same day: the first one is his identity and his latest
            expected[pid] = (
                14, 14 * 90, 0, 14, 14, sum((pid + m) % 5 == 0 for m in mids), 14, 14 * 90,
                14, self.facts["recoveries"][pid], 14 * (20 + pid % 30), 14 * (30 + pid % 30), 14,
                mids[0], team, mids[0], position,
            )
        self.assertEqual(editions(), expected)
        self.assertEqual(clubs(), [(pid, team, 1) for pid, team, _, _ in players])
        self.assertEqual(positions(), [(pid, position, 14 * 90, 1) for pid, _, _, position in players])
        self.assertEqual(self.one("SELECT agg.refresh_player_list(1)")[0], 0)  # nothing to rewrite
        x = self.db.execute
        pid, (first, second) = 105, matches[1][:2]
        change = "UPDATE core.player_match_stats SET minutes_played=%s WHERE season_id=2025 AND match_id=%s AND player_id=%s"
        try:
            # Not played: the match leaves his totals, and his club and position start at his second row.
            x(change, (0, first, pid))
            self.assertEqual(self.one("SELECT agg.refresh_player_list(1)")[0], 3)  # his row, his club, his position
            row = editions()[pid]
            self.assertEqual(row[:5], (13, 13 * 90, 0, 13, 13))  # starts are counted on played matches
            self.assertEqual(row[5], sum((pid + m) % 5 == 0 for m in matches[1][1:]))
            self.assertEqual(row[13:], (first, 1, second, 62))
            self.assertIn((pid, 1, 2), clubs())
            self.assertIn((pid, 62, 13 * 90, 2), positions())
            # Minutes unknown: the match is counted apart.
            x(change, (None, first, pid))
            x("SELECT agg.refresh_player_list(1)")
            self.assertEqual(editions()[pid][:3], (13, 13 * 90, 1))
        finally:
            x(change, (90, first, pid))
            x("SELECT agg.refresh_player_list(1)")
        self.assertEqual(editions(), expected)
        self.assertEqual(clubs(), [(pid, team, 1) for pid, team, _, _ in players])

    def test_daily_then_scoped_refresh_cannot_lose_new_match_zeros_for_other_clubs(self):
        from vega import calculator

        db = self.db
        x = db.execute
        for daily_first in (True, False):
            with self.subTest(daily_first=daily_first), db.transaction(force_rollback=True):
                # A correction on an old match cannot rely on the night's full pass for new results.
                x("UPDATE core.matches SET first_finished_at=now()-interval '3 days' WHERE competition_season_id=1")
                models.record_daily_pass(db, 2025)
                x("UPDATE agg.calc_runs SET started_at=now()-interval '1 day', finished_at=now()-interval '1 day' WHERE kind='levels'")
                x("DELETE FROM ops.dirty_scopes WHERE scope_kind='competition_season' AND competition_season_id=1")
                pairs = x("""SELECT player_id, team_id FROM core.player_match_stats
                             WHERE season_id=2025 AND match_id=3""").fetchall()
                teams = {team for _, team in pairs}
                self.assertNotIn(8, teams)
                counts = """SELECT s.player_id, s.big_chances_created_n, l.big_chances_created_count
                            FROM agg.player_season_stats s JOIN agg.player_list_editions l USING (player_id, competition_season_id)
                            WHERE s.competition_season_id=1 ORDER BY s.player_id"""
                self.assertIn((802, 0, 0), x(counts).fetchall())
                x("""UPDATE core.player_match_stats SET big_chances_created=1
                     WHERE season_id=2025 AND match_id=3 AND player_id=105""")

                def scoped():
                    calculator.refresh_competition_season(db, 1, players=pairs, teams=teams)

                if not daily_first:
                    scoped()
                models.refresh_daily(db, 2025, global_models=False)
                self.assertEqual(calculator.queue_played_editions(db, 2025), 0)
                after_daily = x(counts).fetchall()
                if daily_first:
                    scoped()
                after_both = x(counts).fetchall()
                scoped()
                after_retry = x(counts).fetchall()
                calculator.refresh_competition_season(db, 1)
                expected = x(counts).fetchall()
                self.assertEqual(len(expected), 88)
                self.assertIn((802, 14, 14), expected)
                self.assertEqual(after_both, expected)
                self.assertEqual(after_retry, expected)
                self.assertEqual(after_daily, expected)

    def test_blanks_are_zeros_where_the_match_shows_the_statistic(self):
        # 068: agg.match_zeros says, match by match, the statistics whose blank is a zero.
        from vega.metric_catalog import KEEPER_ZERO_STATS, ZERO_STATS

        x = self.db.execute
        columns = [r[0] for r in x(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='agg' AND table_name='match_zeros' ORDER BY ordinal_position"
        )]
        self.assertEqual(tuple(columns[3:]), ZERO_STATS + KEEPER_ZERO_STATS)

        def zero(match, column):
            return self.one(f"SELECT {column} FROM agg.match_zeros WHERE season_id=2025 AND match_id=%s", match)[0]

        def counts(player):
            return self.one(
                """SELECT xg_count, big_chances_created_count, big_chances_created_sum FROM agg.player_list_editions
                   WHERE competition_season_id=1 AND player_id=%s""", player)

        def read(player, match):
            return self.one(
                "SELECT xg, big_chances_created FROM api.player_appearances WHERE season_id=2025 AND match_id=%s AND player_id=%s",
                match, player)

        def refresh():
            x("SELECT agg.refresh_match_zeros(1)")
            x("SELECT agg.refresh_player_list(1)")

        # Player 102 has no xG in match 1 (the seed): his row is measured and the match
        # shows xG, so it is a zero. No big chance in the edition: the statistic stays blank.
        self.assertTrue(zero(1, "xg"))
        self.assertFalse(zero(1, "big_chances_created"))
        self.assertEqual(read(102, 1), (0.0, None))
        self.assertEqual(counts(102), (14, 0, None))
        self.assertEqual(self.one("SELECT agg.refresh_match_zeros(1)")[0], 0)  # nothing to rewrite
        try:
            # His row of match 1 is no longer measured; match 2 shows no xG at all; one
            # big chance appears in match 3 (the three matches are his club's, and 105's).
            x("UPDATE core.player_match_stats SET touches=NULL WHERE season_id=2025 AND match_id=1 AND player_id=102")
            x("UPDATE core.player_match_stats SET xg=NULL WHERE season_id=2025 AND match_id=2")
            x("UPDATE core.player_match_stats SET big_chances_created=1 WHERE season_id=2025 AND match_id=3 AND player_id=105")
            refresh()
            # The edition now shows big chances: a zero in every complete match. Match 2
            # lacks the xG the edition shows elsewhere: it is not complete, its blanks stay.
            self.assertEqual([zero(m, "xg") for m in (1, 2, 3)], [True, False, True])
            self.assertEqual([zero(m, "big_chances_created") for m in (1, 2, 3)], [True, False, True])
            self.assertEqual(read(102, 1), (None, None))  # not measured: nothing is known of his match
            self.assertEqual(read(105, 2), (None, None))
            self.assertEqual(read(105, 1)[1], 0.0)
            self.assertEqual(read(105, 3)[1], 1.0)
            self.assertEqual(counts(102), (12, 12, 0))
            self.assertEqual(counts(105), (13, 13, 1))
        finally:
            x("UPDATE core.player_match_stats SET touches=40 + mod(player_id * 11 + match_id, 25) WHERE season_id=2025 AND match_id=1 AND player_id=102")
            x("""UPDATE core.player_match_stats SET xg=round((0.01 * mod(player_id, 17))::numeric, 2)::real
                 WHERE season_id=2025 AND match_id=2""")
            x("UPDATE core.player_match_stats SET big_chances_created=NULL WHERE season_id=2025 AND match_id=3 AND player_id=105")
            refresh()
        self.assertEqual(counts(102), (14, 0, None))
        self.assertEqual(counts(105), (14, 0, None))

    def test_a_keeper_who_faced_no_shot_prevented_no_goal(self):
        # 070: the starting goalkeeper's blanks. Club 1's keeper is player 100, club 3's 300;
        # they meet in match 2, where 100 made no save (the seed); in match 1 he made five.
        from vega.calculator import refresh_competition_season

        x = self.db.execute

        def listed(player):
            return self.one(
                "SELECT goals_prevented_count, saves_count FROM agg.player_list_editions WHERE competition_season_id=1 AND player_id=%s", player)

        def season(player):
            return self.one(
                "SELECT goals_prevented_n, penalties_saved_n, penalties_saved_sum FROM agg.player_season_stats WHERE competition_season_id=1 AND player_id=%s",
                player)

        def read(player, match):
            return self.one(
                "SELECT goals_prevented, xgot_faced FROM api.player_appearances WHERE season_id=2025 AND match_id=%s AND player_id=%s",
                match, player)

        self.assertEqual((listed(100), season(100)), ((14, 14), (14, 0, None)))
        self.assertEqual(self.one("SELECT saves FROM core.player_match_stats WHERE season_id=2025 AND match_id=2 AND player_id=100")[0], 0)
        blank = "UPDATE core.player_match_stats SET goals_prevented=%s WHERE season_id=2025 AND match_id=%s AND player_id=100"
        try:
            # No goals prevented written for him in either match; the other keeper of match 2 saved a penalty.
            x(blank, (None, 1))
            x(blank, (None, 2))
            x("UPDATE core.player_match_stats SET penalties_saved=1 WHERE season_id=2025 AND match_id=2 AND player_id=300")
            refresh_competition_season(self.db, 1)
            # Nothing to stop in match 2: zero. Five saves in match 1: the blank stays.
            self.assertEqual(read(100, 2)[0], 0.0)
            self.assertIsNone(read(100, 1)[0])
            self.assertEqual(read(100, 2)[1], None)  # the edition shows no expected goals on target faced
            self.assertEqual(listed(100), (13, 14))
            # The edition shows penalties saved: a zero for each starting keeper, for him alone.
            self.assertEqual(season(100), (13, 14, 0))
            self.assertEqual(season(300)[1:], (14, 1))
            self.assertEqual(season(105)[:2], (0, 0))
            self.assertEqual(read(105, 2), (None, None))
        finally:
            x(blank, (0.2, 1))
            x(blank, (0.0, 2))
            x("UPDATE core.player_match_stats SET penalties_saved=NULL WHERE season_id=2025 AND match_id=2 AND player_id=300")
            refresh_competition_season(self.db, 1)
        self.assertEqual((listed(100), season(100)), ((14, 14), (14, 0, None)))

    def test_a_recalculated_cohort_writes_only_what_moved(self):
        rows = {
            "player": ("SELECT * FROM agg.player_percentiles ORDER BY 1,2,3", "SELECT ctid, xmin::text, xmax::text FROM agg.player_percentiles ORDER BY cohort_id, player_id, metric_key"),
            "team": ("SELECT * FROM agg.team_percentiles ORDER BY 1,2,3", "SELECT ctid, xmin::text, xmax::text FROM agg.team_percentiles ORDER BY cohort_id, team_id, metric_key"),
        }
        for entity, (values, versions) in rows.items():
            with self.subTest(entity):
                cohorts = [c for (c,) in self.db.execute("SELECT id FROM agg.cohorts WHERE entity_type = %s ORDER BY id", (entity,))]
                for cohort in cohorts:  # the class's other tests move its statistics
                    models.refresh_cohort(self.db, cohort)
                rows_of = "SELECT ctid, xmin::text, xmax::text, * FROM agg.cohorts ORDER BY id"
                before, kept = self.db.execute(values).fetchall(), self.db.execute(versions).fetchall()
                held = self.db.execute(rows_of).fetchall()
                self.assertGreater(len(before), 20)
                models.ensure_cohorts(self.db, 1)
                for cohort in cohorts:
                    models.refresh_cohort(self.db, cohort)
                self.assertEqual(self.db.execute(versions).fetchall(), kept, "nothing moved: nothing written, nothing locked")
                self.assertEqual(self.db.execute(rows_of).fetchall(), held, "nor the cohort's own row")
                key, value = ("player_id", "value_p90") if entity == "player" else ("team_id", "value")
                table = f"agg.{entity}_percentiles"
                self.db.execute(f"UPDATE {table} SET percentile = 1, {value} = {value} + 1 WHERE metric_key = 'goals' OR {key} % 4 = 1")
                self.db.execute(f"DELETE FROM {table} WHERE {key} % 4 = 2")
                self.db.execute(f"INSERT INTO {table}(cohort_id, {key}, metric_key, {value}) SELECT DISTINCT cohort_id, {key}, 'gone', 1.0 FROM {table}")
                run = self.one("SELECT max(id) FROM agg.calc_runs")[0]
                for cohort in cohorts:
                    models.refresh_cohort(self.db, cohort)
                self.assertEqual(self.db.execute(values).fetchall(), before)
                self.assertGreater(self.one("SELECT min(calc_run_id) FROM agg.cohorts WHERE entity_type = %s", entity)[0], run)
                # Rows that only leave are a move too, and a size that is wrong is written again.
                size = self.one("SELECT size FROM agg.cohorts WHERE id = %s", cohorts[0])[0]
                self.db.execute(f"INSERT INTO {table}(cohort_id, {key}, metric_key, {value}) SELECT %s, max({key}), 'gone', 1.0 FROM {table}", (cohorts[0],))
                models.refresh_cohort(self.db, cohorts[0])
                moved = self.one("SELECT calc_run_id FROM agg.cohorts WHERE id = %s", cohorts[0])[0]
                self.assertEqual(moved, self.one("SELECT max(id) FROM agg.calc_runs")[0])
                self.db.execute("UPDATE agg.cohorts SET size = size + 1 WHERE id = %s", (cohorts[0],))
                models.refresh_cohort(self.db, cohorts[0])
                self.assertEqual(self.one("SELECT size FROM agg.cohorts WHERE id = %s", cohorts[0])[0], size)
                self.assertEqual(self.db.execute(values).fetchall(), before)

    def test_a_pass_reads_an_edition_s_position_groups_once(self):
        cohorts = [c for (c,) in self.db.execute("SELECT id FROM agg.cohorts WHERE key LIKE 'player:2025:cs:1:%' ORDER BY id")]
        self.assertEqual(len(cohorts), 4)
        read = []

        class Counted:
            def __init__(self, conn):
                self.conn = conn

            def __getattr__(self, name):
                return getattr(self.conn, name)

            def execute(self, sql, *args):
                read.append(sql == models.PLAYER_GROUPS)
                return self.conn.execute(sql, *args)

        with self.db.transaction(force_rollback=True):
            self.db.execute("DELETE FROM ops.dirty_scopes WHERE scope_kind = 'cohort'")
            for cohort in cohorts:
                models.mark_cohort(self.db, cohort)
            self.assertEqual(models.process_cohorts(Counted(self.db), min_age_seconds=0), 4)
            self.assertEqual(sum(read), 1)
            models.refresh_cohort(Counted(self.db), cohorts[0])  # outside a pass: nothing kept from it
            self.assertEqual(sum(read), 2)
            # A match written during the pass moves its edition's version: the next cohort reads the groups again.
            read.clear()
            with models._shared_groups():
                for cohort, bumped, reads in zip(cohorts, (False, False, True, False), (1, 1, 2, 2)):
                    if bumped:
                        self.db.execute("""INSERT INTO ops.resource_versions(resource_kind, resource_id) VALUES ('competition_season', 1)
                                           ON CONFLICT (resource_kind, resource_id) DO UPDATE SET version = ops.resource_versions.version + 1""")
                    models.refresh_cohort(Counted(self.db), cohort)
                    self.assertEqual(sum(read), reads)

    def test_partitioned_tables_get_their_own_statistics(self):
        # 056: autovacuum never analyses a partitioned table itself.
        parents = self.one("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='p' AND n.nspname IN ('core','agg','ops')")[0]
        self.assertGreater(parents, 5)
        self.assertEqual(self.one("SELECT ops.analyze_partitioned()")[0], parents)
        self.assertGreater(
            self.one("SELECT count(*) FROM pg_stats WHERE schemaname='core' AND tablename='player_match_stats' AND inherited")[0], 10
        )

    def _in_one_transaction(self):
        """A connection whose single transaction is rolled back: now() stays put and nothing is kept."""
        return psycopg.connect(DSN)

    def test_z_cohort_queue_has_a_maximum_wait(self):
        """FAILURE_MODES §18 (VI-26): due at the earlier of 10 minutes after the last mark and 60 minutes
        after the first mark not yet refreshed."""
        conn = self._in_one_transaction()
        real_refresh = models.refresh_cohort
        refreshed, remark = [], set()

        def refresh(c, cohort):
            refreshed.append(cohort)
            if cohort in remark:  # marked again while it is refreshed (§18e)
                models.mark_cohort(c, cohort)

        models.refresh_cohort = refresh
        try:
            x = conn.execute
            one = lambda sql, *a: x(sql, a).fetchone()
            team, other = self.cohort("team:2025:cs:1"), self.cohort("player:2025:cs:1:D")
            x("DELETE FROM ops.dirty_scopes WHERE scope_kind='cohort'")

            def queue(cohort, first_minutes_ago, last_minutes_ago):
                x("DELETE FROM ops.dirty_scopes WHERE scope_kind='cohort' AND cohort_id=%s", (cohort,))
                x("""INSERT INTO ops.dirty_scopes(scope_kind, cohort_id, first_queued_at, queued_at)
                     VALUES ('cohort', %s, now() - make_interval(mins => %s), now() - make_interval(mins => %s))""",
                  (cohort, first_minutes_ago, last_minutes_ago))

            def run(**kw):
                refreshed.clear()
                models.process_cohorts(conn, **kw)
                return list(refreshed)

            queued = lambda cohort: one("SELECT count(*) FROM ops.dirty_scopes WHERE scope_kind='cohort' AND cohort_id=%s", cohort)[0]
            queue(team, 5, 5)
            self.assertEqual(run(), [])  # 18a: the debounce is kept
            queue(team, 11, 11)
            self.assertEqual(run(), [team])  # 18b
            self.assertEqual(queued(team), 0)  # 18f
            queue(team, 61, 1)
            self.assertEqual(run(), [team])  # 18c: starving, refreshed at the maximum wait
            queue(team, 30, 1)
            self.assertEqual(run(), [])  # 18d: within the maximum wait
            queue(team, 61, 1)
            remark.add(team)
            self.assertEqual(run(), [team])  # 18e: forced, and marked again during its refresh
            remark.clear()
            self.assertEqual(
                one("SELECT first_queued_at = now(), queued_at = now(), revision FROM ops.dirty_scopes WHERE scope_kind='cohort' AND cohort_id=%s", team),
                (True, True, 2),
            )  # stays queued, its wait starting again from the claim
            self.assertEqual(run(), [])  # not on every pass
            x("""UPDATE ops.dirty_scopes SET first_queued_at = first_queued_at - interval '61 minutes',
                   queued_at = queued_at - interval '1 minute' WHERE scope_kind='cohort' AND cohort_id=%s""", (team,))
            self.assertEqual(run(), [team])  # an hour after the claim, once more
            queue(team, 70, 1)  # due 10 minutes ago (maximum wait)
            queue(other, 15, 15)  # due 5 minutes ago (debounce)
            self.assertEqual((run(limit=1), run(limit=1)), ([team], [other]))  # 18g: oldest due first
            queue(team, 0, 0)
            self.assertEqual(run(min_age_seconds=0), [team])  # 18h
            # 18k and the mark itself: a new row has both times now(); a mark again keeps the first.
            models.mark_cohort(conn, team)
            self.assertEqual(one("SELECT first_queued_at = now(), queued_at = now(), revision FROM ops.dirty_scopes WHERE scope_kind='cohort' AND cohort_id=%s", team), (True, True, 1))
            x("UPDATE ops.dirty_scopes SET first_queued_at = now() - interval '30 minutes', queued_at = now() - interval '30 minutes' WHERE scope_kind='cohort'")
            cohorts = models.mark_cohorts(conn, 1)
            self.assertIn(team, cohorts)
            self.assertEqual(
                one("""SELECT count(*) FILTER (WHERE first_queued_at = now() - interval '30 minutes' AND queued_at = now() AND revision = 2),
                              count(*) FILTER (WHERE first_queued_at = now() AND queued_at = now() AND revision = 1), count(*)
                       FROM ops.dirty_scopes WHERE scope_kind='cohort'"""),
                (1, len(cohorts) - 1, len(cohorts)),
            )
        finally:
            models.refresh_cohort = real_refresh
            conn.rollback()
            conn.close()

    def test_z_cohort_re_marked_every_minute_is_still_refreshed(self):
        """FAILURE_MODES §18, end to end with the real refresh: over 70 simulated minutes one club
        cohort is marked every minute, a players' cohort once; the first is refreshed at minute 60,
        once, and stays queued after its last mark; the second at minute 10."""
        conn = self._in_one_transaction()
        real_refresh = models.refresh_cohort
        timeline = []
        minute = [0]

        def refresh(c, cohort):
            timeline.append((minute[0], cohort))
            return real_refresh(c, cohort)

        models.refresh_cohort = refresh
        try:
            x = conn.execute
            team, other = self.cohort("team:2025:cs:1"), self.cohort("player:2025:cs:1:D")

            def last_runs():  # agg.cohorts names the run that last moved a row: a recalculation is seen in its runs
                return dict(x("""SELECT c.id, max(r.id) FROM agg.cohorts c JOIN agg.calc_runs r ON r.kind = 'percentiles' AND r.cohort_definition = c.key
                                 WHERE c.id = ANY(%s) GROUP BY 1""", ([team, other],)).fetchall())

            before = last_runs()
            x("DELETE FROM ops.dirty_scopes WHERE scope_kind='cohort'")
            models.mark_cohort(conn, other)
            for m in range(70):
                minute[0] = m
                if m:  # one simulated minute passes for every queued cohort
                    x("""UPDATE ops.dirty_scopes SET queued_at = queued_at - interval '1 minute',
                           first_queued_at = first_queued_at - interval '1 minute' WHERE scope_kind='cohort'""")
                models.mark_cohort(conn, team)
                models.process_cohorts(conn)
            self.assertEqual(timeline, [(10, other), (60, team)], timeline)
            after = last_runs()
            self.assertNotEqual(after[team], before[team])
            self.assertNotEqual(after[other], before[other])
            self.assertEqual(
                x("SELECT revision, now() - first_queued_at FROM ops.dirty_scopes WHERE scope_kind='cohort' AND cohort_id=%s", (team,)).fetchone(),
                (9, timedelta(minutes=8)),
            )  # marked at minutes 61 to 69: queued since minute 61
            self.assertEqual(x("SELECT count(*) FROM ops.dirty_scopes WHERE scope_kind='cohort'").fetchone()[0], 1)
        finally:
            models.refresh_cohort = real_refresh
            conn.rollback()
            conn.close()

    def test_z_incremental_cohort_refresh(self):
        from vega.calculator import process_dirty

        self.db.execute("UPDATE core.matches SET home_score = home_score + 3 WHERE id = 1")
        self.db.execute("INSERT INTO ops.dirty_scopes(scope_kind, competition_season_id) VALUES ('competition_season', 1)")
        before = self.one("SELECT percentile FROM agg.team_percentiles WHERE cohort_id=%s AND team_id=1 AND metric_key='goals_for_pm'", self.cohort("team:2025:cs:1"))[0]
        process_dirty(self.db)
        self.assertEqual(models.process_cohorts(self.db, min_age_seconds=3600), 0)  # debounced
        self.assertEqual(models.process_cohorts(self.db, min_age_seconds=0), 5)
        after = self.one("SELECT percentile FROM agg.team_percentiles WHERE cohort_id=%s AND team_id=1 AND metric_key='goals_for_pm'", self.cohort("team:2025:cs:1"))[0]
        self.assertGreaterEqual(after, before)
        self.assertEqual(self.one("SELECT count(*) FROM ops.dirty_scopes")[0], 0)
        self.assertEqual(self.one("SELECT count(*) FROM ops.resource_versions WHERE resource_kind='cohort'")[0], 5)
        self.db.execute("UPDATE core.matches SET home_score = home_score - 3 WHERE id = 1")

    def test_zz_the_player_ranking_computes_with_no_transaction_open(self):
        """The base ends a session that stays idle inside a transaction (60 s in production).
        A large season's references take longer than that to fit: the ranking must not hold
        a transaction while it computes."""
        import time
        from vega import power

        before = self.db.execute(
            "SELECT player_id, score, rank FROM agg.player_power WHERE season_id=2025 ORDER BY player_id"
        ).fetchall()
        fit = power.references

        def slow(rows, columns):
            time.sleep(1.2)
            return fit(rows)

        self.db.execute("SET idle_in_transaction_session_timeout = '400ms'")
        power.references = slow
        try:
            power.refresh_players(self.db, 2025)
        finally:
            power.references = fit
            self.db.execute("RESET idle_in_transaction_session_timeout")
        after = self.db.execute(
            "SELECT player_id, score, rank FROM agg.player_power WHERE season_id=2025 ORDER BY player_id"
        ).fetchall()
        self.assertEqual(after, before)
        self.assertTrue(after)
        self.assertEqual(
            self.one("SELECT count(*) FROM agg.power_runs WHERE kind='players' AND season_id=2025 AND status='published'")[0], 1
        )
        # The run's times are its real ones: from before the read to after the write (the
        # fit alone slept 1.2 s), and no published run of any model reads as instantaneous.
        self.assertGreater(
            self.one("SELECT extract(epoch FROM finished_at - started_at) FROM agg.power_runs WHERE kind='players' AND season_id=2025 AND status='published'")[0],
            1.2,
        )
        self.assertEqual(self.one("SELECT count(*) FROM agg.power_runs WHERE status='published' AND finished_at <= started_at")[0], 0)
        self.assertEqual(self.one("SELECT count(*) FROM agg.calc_runs WHERE status='published' AND finished_at <= started_at")[0], 0)

    def test_dated_xg_export_uses_the_shot_provider_and_fit_defaults(self):
        from tools import evaluate_xg as ev
        from vega import xg

        with self.db.transaction(force_rollback=True):
            x = self.db.execute
            first, second, third = [r[0] for r in x("SELECT id FROM core.matches WHERE season_id=2025 AND status='finished' ORDER BY id LIMIT 3")]
            x("SET LOCAL TIME ZONE 'America/Los_Angeles'")
            x("UPDATE core.matches SET match_date=NULL, kickoff_at='2026-03-10 00:01Z' WHERE id=%s", (first,))
            x("UPDATE core.matches SET match_date='2026-03-12' WHERE id IN (%s,%s)", (second, third))
            x("INSERT INTO ops.family_provenance (match_id,family,provider) VALUES (%s,'shots','opta'),(%s,'shots','pitchapi')",
              (first, second))
            x("""INSERT INTO core.shots(season_id, match_id, shot_no, x, y, outcome, body_part, period) VALUES
                 (2025,%s,701,90,34,'goal',NULL,'first_half'), (2025,%s,702,90,34,'miss','other','second_half'),
                 (2025,%s,703,90,34,'goal','header','second_half'), (2025,%s,704,0,0,'goal',NULL,NULL),
                 (2025,%s,705,90,34,'goal',NULL,'penalties')""", (first, second, third, first, second))
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + ev.DB_SHOTS_SQL).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            data = ev.from_db(self.db)
            self.assertEqual(ev.from_db(self.db), data)
            shots = ev.validate(data)
            self.assertEqual([(s["date"], s["provider"], s["body"]) for s in shots], [
                ("2026-03-10", "opta", "right_foot"), ("2026-03-12", "pitchapi", "other"), ("2026-03-12", "unknown", "header")])
            worker = x(xg.BINS).fetchall()
            self.assertCountEqual([(r[0], r[1], r[4], r[5]) for r in worker],
                                  [(s["situation"], s["body"], 1, int(s["outcome"] == "goal")) for s in shots])
            x("SET LOCAL ROLE vega_calc")
            restricted = ev.from_db(self.db)
            self.assertEqual(restricted["provenance"]["provider_source"], "unavailable")
            self.assertEqual(ev.validate(restricted), [dict(s, provider="unknown") for s in shots])
            x("RESET ROLE")
            x("UPDATE core.matches SET kickoff_at=NULL WHERE id=%s", (first,))
            with self.assertRaisesRegex(ev.Rejected, "date"):
                ev.from_db(self.db)

    def test_zzzzz_every_shot_is_given_vega_expected_goals(self):
        # 080: xg.refresh, on shots written here (the seed has too few to fit a model).
        from vega import xg

        x = self.db.execute
        matches = [m for (m,) in x("SELECT id FROM core.matches WHERE season_id=2025 AND status='finished' ORDER BY id LIMIT 40").fetchall()]

        def write(first, count):
            # Shots from 1 to 30 metres, one in five a header, one in ninety-seven a penalty;
            # the closer the shot, the more often it is a goal.
            x("""INSERT INTO core.shots(season_id, match_id, shot_no, x, y, outcome, situation, body_part, is_own_goal)
                 SELECT 2025, (%(matches)s::int[])[1 + mod(g, %(n)s)], 1000 + g / %(n)s, 105 - (1 + mod(g, 30)), 34 + (mod(g, 7) - 3) * 3,
                   (CASE WHEN mod(g, 97) = 0 THEN (CASE WHEN mod(g, 4) = 0 THEN 'miss' ELSE 'goal' END)
                         WHEN mod(g * 7919, 1000) / 1000.0 < exp(-(1 + mod(g, 30)) / 8.0) THEN 'goal' ELSE 'miss' END)::core.shot_outcome,
                   (CASE WHEN mod(g, 97) = 0 THEN 'penalty' ELSE (ARRAY['regular_play','from_corner','set_piece','fast_break','free_kick','throw_in_set_piece','individual_play'])[1 + mod(g, 7)] END)::core.shot_situation,
                   (CASE WHEN mod(g, 5) = 0 THEN 'header' WHEN mod(g, 211) = 0 THEN 'other' ELSE 'right_foot' END)::core.body_part, false
                 FROM generate_series(%(first)s, %(first)s + %(count)s - 1) g""", {"matches": matches, "n": len(matches), "first": first, "count": count})

        self.assertEqual(xg.refresh(self.db, 2025), 0)  # below the minimum: no model, no value
        self.assertEqual(self.one("SELECT count(*) FROM agg.xg_models")[0], 0)
        write(0, 6000)
        x("INSERT INTO core.shots(season_id, match_id, shot_no, x, y, outcome, is_own_goal) VALUES (2025, %s, 900, 100, 34, 'goal', true), (2025, %s, 901, 130, 34, 'miss', false)", (matches[0], matches[0]))
        # A shoot-out kick at the spot is distinct from an in-match penalty, even with valid coordinates.
        x("""INSERT INTO core.shots(season_id, match_id, shot_no, x, y, outcome, situation, period, is_own_goal)
             VALUES (2025, %s, 902, 94, 34, 'goal', 'penalty', 'penalties', false)""", (matches[0],))
        minimum, xg.MIN_FIT = xg.MIN_FIT, 1000
        try:
            readable = "is_own_goal IS NOT TRUE AND outcome IS NOT NULL AND x BETWEEN 0 AND 105 AND y BETWEEN 0 AND 68 AND period IS DISTINCT FROM 'penalties'"
            held = self.one(f"SELECT count(*) FROM core.shots WHERE season_id=2025 AND {readable}")[0]
            self.assertEqual(xg.refresh(self.db, 2025), held)
            model, shots, penalty = self.one("SELECT id, shots, penalty FROM agg.xg_models")
            self.assertEqual(shots, self.one(f"SELECT count(*) FROM core.shots WHERE {readable} AND situation IS DISTINCT FROM 'penalty'")[0])
            # An own goal, a shot off the pitch and a shoot-out kick have no value.
            self.assertEqual(self.one("SELECT count(*) FROM agg.shot_xg WHERE shot_no IN (900, 901, 902)")[0], 0)
            low, high = self.one("SELECT min(xg), max(xg) FROM agg.shot_xg")
            self.assertTrue(0 < low < high < 1)
            near, far = self.one("""SELECT avg(v.xg) FILTER (WHERE s.x >= 100), avg(v.xg) FILTER (WHERE s.x <= 85) FROM agg.shot_xg v
                                    JOIN core.shots s USING (season_id, match_id, shot_no) WHERE s.situation <> 'penalty' AND s.shot_no >= 1000""")
            self.assertGreater(near, 3 * far)
            # The values add up to the goals scored (the fit is on bins: within two per cent).
            total, goals = self.one("""SELECT sum(v.xg), count(*) FILTER (WHERE s.outcome = 'goal') FROM agg.shot_xg v
                                       JOIN core.shots s USING (season_id, match_id, shot_no) WHERE s.situation IS DISTINCT FROM 'penalty'""")
            self.assertLess(abs(total - goals) / goals, 0.02)
            # A penalty is worth the share of the base's penalties that were scored.
            taken, scored, value = self.one("""SELECT count(*), count(*) FILTER (WHERE s.outcome = 'goal'), min(v.xg) FROM agg.shot_xg v
                                               JOIN core.shots s USING (season_id, match_id, shot_no) WHERE s.situation = 'penalty'""")
            self.assertAlmostEqual(value, scored / taken, places=5)
            self.assertAlmostEqual(penalty, scored / taken, places=9)
            # The same base again: the same model, the season scored anew.
            self.assertEqual(xg.refresh(self.db, 2025), held)
            self.assertEqual(self.one("SELECT count(*), min(id) FROM agg.xg_models"), (1, model))
            # A base grown by more than a quarter: a new fit, every shot read by it, the old model gone.
            write(6000, 2400)
            self.assertEqual(xg.refresh(self.db, 2025), held + 2400)
            self.assertEqual(self.one("SELECT count(*) FROM agg.xg_models WHERE id <> %s", model)[0], 1)
            self.assertEqual(self.one("SELECT count(*) FROM agg.xg_models")[0], 1)
            self.assertEqual(self.one("SELECT count(DISTINCT model_id) FROM agg.shot_xg")[0], 1)
            # The match page's shots carry the value.
            self.assertEqual(self.one("SELECT count(*), count(vega_xg) FROM api.match_shot_rows WHERE season_id=2025 AND shot_no >= 1000"), (8400, 8400))
        finally:
            xg.MIN_FIT = minimum
            x("DELETE FROM agg.shot_xg")
            x("DELETE FROM agg.xg_models")
            x("DELETE FROM core.shots WHERE season_id=2025 AND shot_no >= 900")

    def test_zzzzzz_players_are_placed_on_the_axes_learnt_from_their_season(self):
        # 081: embedding.refresh, on season rows written here (two kinds of players, 240 of them).
        from vega import embedding

        x = self.db.execute
        stats = ["goals", "assists", "total_shots", "shots_on_target", "accurate_passes", "touches", "tackles", "interceptions",
                 "clearances", "recoveries", "duels_won", "duels_lost", "dribbles_succeeded", "chances_created"]
        # Per match: a forward shoots and dribbles, a defender tackles and clears; g varies each a little.
        forward = [0.5, 0.2, 3, 1.2, 20, 40, 0.5, 0.3, 0.2, 2, 3, 4, 2.5, 1.5]
        defender = [0.05, 0.05, 0.4, 0.1, 55, 70, 2.5, 2, 4.5, 6, 5, 3, 0.3, 0.3]
        values = ", ".join(f"round((CASE WHEN mod(g, 2) = 0 THEN {f} ELSE {d} END) * 20 * (0.85 + mod(g * {7 + i}, 30) / 100.0))::int, 1800"
                           for i, (f, d) in enumerate(zip(forward, defender)))
        columns = ", ".join(f"{key}_sum, {key}_min" for key in stats)
        x("INSERT INTO core.competitions(id, name) VALUES (990, 'Women''s Test League')")
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id) VALUES (990, 990, 2025)")
        x("INSERT INTO core.players(id, name) SELECT 7000 + g, 'Synthetic ' || g FROM generate_series(1, 240) g")
        x(f"""INSERT INTO agg.player_season_stats(player_id, team_id, competition_season_id, season_id, appearances, starts, minutes, {columns})
              SELECT 7000 + g, 1, CASE WHEN g > 234 THEN 990 ELSE 1 END, 2025, 20, 20, CASE WHEN g = 1 THEN 300 ELSE 1800 END, {values}
              FROM generate_series(1, 240) g""")
        minimum, embedding.MIN_PLAYERS = embedding.MIN_PLAYERS, 100
        try:
            # A vector needs 90 % of the statistics kept measured (VI-23 B8): the league's own 88
            # players (the build above) measure 12 of the 14 (no assists, no shots on target) and
            # are not placed; the 239 synthetic players of 450 minutes or more measure all 14.
            held = self.one("SELECT count(*) FROM (SELECT player_id FROM agg.player_season_stats WHERE season_id=2025 AND player_id > 7000 GROUP BY 1 HAVING sum(minutes) >= 450) q")[0]
            self.assertEqual(held, 239)
            self.assertEqual(embedding.refresh(self.db, 2025), held)
            self.assertEqual(self.one("SELECT count(*) FROM agg.player_embeddings WHERE season_id=2025 AND player_id < 7000")[0], 0)
            version, players, kept, share = self.one("SELECT version, players, statistics, variance_kept FROM agg.embedding_models WHERE season_id=2025")
            self.assertEqual((version, players), (embedding.MODEL_VERSION, held))
            self.assertTrue(kept >= embedding.DIMENSIONS and 0 < share <= 1)
            # The player short of minutes has no vector; those of the women's competition are marked.
            self.assertEqual(self.one("SELECT count(*) FROM agg.player_embeddings WHERE player_id = 7001")[0], 0)
            self.assertEqual([r[0] for r in x("SELECT player_id FROM agg.player_embeddings WHERE women ORDER BY 1").fetchall()], list(range(7235, 7241)))
            # A forward's nearest players are forwards (even numbers), a defender's are defenders.
            for player in (7010, 7011):
                near = x("""SELECT o.player_key FROM api.player_embedding_vectors o, api.player_embedding_vectors me
                            WHERE me.season_id = 2025 AND me.player_key = %s AND o.season_id = 2025 AND o.player_key <> me.player_key AND o.player_key > 7000
                            ORDER BY power(o.e1-me.e1,2)+power(o.e2-me.e2,2)+power(o.e3-me.e3,2)+power(o.e4-me.e4,2)+power(o.e5-me.e5,2)
                                   + power(o.e6-me.e6,2)+power(o.e7-me.e7,2)+power(o.e8-me.e8,2)+power(o.e9-me.e9,2)+power(o.e10-me.e10,2) LIMIT 10""", (player,)).fetchall()
                self.assertTrue(all(o % 2 == player % 2 for (o,) in near), near)
            self.assertEqual(self.one("SELECT name, minutes FROM api.player_embedding_people WHERE season_id=2025 AND player_key=7010"), ("Synthetic 10", 1800))
            self.assertEqual(self.one("SELECT players FROM api.embedding_models WHERE season_id=2025")[0], held)
            # A second pass gives the same vectors.
            before = x("SELECT player_id, e1, e5, e10 FROM agg.player_embeddings WHERE season_id=2025 ORDER BY 1").fetchall()
            self.assertEqual(embedding.refresh(self.db, 2025), held)
            self.assertEqual(x("SELECT player_id, e1, e5, e10 FROM agg.player_embeddings WHERE season_id=2025 ORDER BY 1").fetchall(), before)
            # Too few players for axes to be learnt: the season keeps no vector.
            embedding.MIN_PLAYERS = held + 1
            self.assertEqual(embedding.refresh(self.db, 2025), 0)
            self.assertEqual(self.one("SELECT (SELECT count(*) FROM agg.player_embeddings), (SELECT count(*) FROM agg.embedding_models)"), (0, 0))
        finally:
            embedding.MIN_PLAYERS = minimum
            x("DELETE FROM agg.player_embeddings")
            x("DELETE FROM agg.embedding_models")
            x("DELETE FROM agg.player_season_stats WHERE player_id > 7000")
            x("DELETE FROM core.players WHERE id > 7000")
            x("DELETE FROM core.competition_seasons WHERE id = 990")
            x("DELETE FROM core.competitions WHERE id = 990")

    def test_zzzzzzz_a_clubs_changes_and_its_substitutes_are_read_per_match(self):
        # 082: the two views behind /api/teams/{id}/substitutions, on events written here.
        x = self.db.execute
        match, home, away, hs, as_ = self.one("""SELECT id, home_team_id, away_team_id, home_score, away_score FROM core.matches
                                               WHERE season_id=2025 AND status='finished' AND home_score = 2 AND away_score = 1 ORDER BY id LIMIT 1""")
        x("INSERT INTO core.players(id, name) VALUES (7900, 'Joker Test')")
        try:
            # The running score on a goal event is not read (the source writes it before the goal in some
            # matches, after it in others): the goals are counted by the team they are credited to.
            # 1-0, the home side changes (leading); 1-1, the away side changes (level); 2-1 at the end.
            x("DELETE FROM core.match_events WHERE season_id=2025 AND match_id=%s AND event_type IN ('goal', 'substitution')", (match,))
            x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, score_home, score_away) VALUES
                 (2025, %(m)s, %(h)s, 501, 'goal', 20, 0, 0), (2025, %(m)s, %(h)s, 502, 'substitution', 58, NULL, NULL),
                 (2025, %(m)s, %(a)s, 503, 'goal', 61, 1, 1), (2025, %(m)s, %(a)s, 504, 'substitution', 66, NULL, NULL),
                 (2025, %(m)s, %(h)s, 505, 'substitution', 70, NULL, NULL), (2025, %(m)s, %(h)s, 506, 'goal', 88, NULL, NULL)""", {"m": match, "h": home, "a": away})
            x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (2025, %s, %s, 7900, false)", (match, home))
            x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, assists) VALUES (2025, %s, %s, 7900, 32, 1, 0)", (match, home))
            rows = x("""SELECT team_key, change_minute, goals_for_then, goals_against_then, goals_for, goals_against, complete
                        FROM api.team_change_matches WHERE season_id=2025 AND match_key=%s ORDER BY change_minute""", (match,)).fetchall()
            self.assertEqual(rows, [(home, 58, 1, 0, 2, 1, True), (away, 66, 1, 1, 1, 2, True)])
            self.assertEqual(x("SELECT team_key, player_key, minutes, goals, assists FROM api.team_substitute_matches WHERE season_id=2025 AND player_key=7900").fetchall(),
                             [(home, 7900, 32, 1, 0)])
            # A timeline short of a goal is marked incomplete.
            x("DELETE FROM core.match_events WHERE season_id=2025 AND match_id=%s AND seq=506", (match,))
            self.assertEqual([r[0] for r in x("SELECT complete FROM api.team_change_matches WHERE season_id=2025 AND match_key=%s", (match,)).fetchall()], [False, False])
        finally:
            x("DELETE FROM core.match_events WHERE season_id=2025 AND match_id=%s AND seq >= 500", (match,))
            x("DELETE FROM core.player_match_stats WHERE player_id=7900")
            x("DELETE FROM core.lineup_players WHERE player_id=7900")
            x("DELETE FROM core.players WHERE id=7900")

    def test_zzzzzzzz_the_in_play_model_is_fitted_on_the_matches_whose_goals_give_the_score(self):
        # 086: inplay.refresh, on goal events written here for the seed's finished club matches.
        from vega import inplay

        x = self.db.execute
        x("DELETE FROM core.match_events WHERE season_id=2025 AND event_type IN ('goal', 'red_card')")
        matches = x("""SELECT m.id, m.home_team_id, m.away_team_id, m.home_score, m.away_score FROM core.matches m
                       JOIN agg.team_elo e ON e.match_id = m.id AND e.team_id = m.home_team_id
                       JOIN core.teams t ON t.id = m.home_team_id AND t.is_national IS NOT TRUE
                       WHERE m.season_id=2025 AND m.status='finished' ORDER BY m.id""").fetchall()
        goals = 0
        for index, (match, home, away, hs, as_) in enumerate(matches):
            if index == 0:
                continue  # a match without its goal events: left out of the fit when it has goals
            for k in range(hs):
                x("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, minute_added) VALUES (2025,%s,%s,%s,'goal',%s,0)", (match, home, 600 + k, 5 + 17 * k))
            for k in range(as_):
                x("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, minute_added) VALUES (2025,%s,%s,%s,'goal',%s,%s)", (match, away, 650 + k, 90 if k == 2 else 40 + 20 * k, 3 if k == 2 else 0))
            goals += hs + as_
        first = matches[0]
        model = x("""INSERT INTO agg.forecast_models(version,matches,home_base,home_slope,away_base,away_slope,rho,strength_spread,simulations)
                     VALUES ('forecast-v1',1000,0.3,0.9,0.1,0.9,-0.03,90,1000) RETURNING id""").fetchone()[0]
        minimum, inplay.MIN_FIT = inplay.MIN_FIT, 20
        try:
            fitted = len(matches) - (1 if first[3] + first[4] > 0 else 0)
            self.assertEqual(inplay.refresh(self.db), fitted)
            row = self.one("SELECT version, matches, goals, red_matches, q1 + q2 + q3 + q4 + q5 + q6 + after_90, down, up FROM agg.inplay_models")
            self.assertEqual(row[:4], (inplay.MODEL_VERSION, fitted, goals, 0))
            self.assertAlmostEqual(row[4], 1.0, places=9)
            self.assertEqual(row[5:], (1.0, 1.0))  # no dismissal in the base: none assumed to matter
            # Too few matches with a side ahead to say what the score changes: the two factors stay at 1 (version 2).
            self.assertEqual(self.one("SELECT ahead, behind, state_matches FROM agg.inplay_models"), (1.0, 1.0, fitted))
            # A second pass keeps one model, and the two factors as they were found: the base has not grown.
            searched = []
            search, inplay.fit_state = inplay.fit_state, lambda *args: searched.append(1) or (0.9, 1.2)
            try:
                self.assertEqual(inplay.refresh(self.db), fitted)
                self.assertEqual((searched, self.one("SELECT ahead, behind FROM api.inplay_models")), ([], (1.0, 1.0)))
                x("UPDATE agg.inplay_models SET state_matches = 1")
                self.assertEqual(inplay.refresh(self.db), fitted)
                self.assertEqual((searched, self.one("SELECT ahead, behind, state_matches FROM agg.inplay_models")), ([1], (0.9, 1.2, fitted)))
            finally:
                inplay.fit_state = search
            self.assertEqual(self.one("SELECT count(*) FROM api.inplay_models")[0], 1)
            self.assertEqual(self.one("SELECT count(*) FROM api.forecast_models WHERE id=%s", model)[0], 1)
            played = matches[1]
            status, home_elo, away_elo = self.one("SELECT status, home_elo, away_elo FROM api.match_strengths WHERE match_key=%s", played[0])
            self.assertEqual(status, "finished")
            self.assertTrue(home_elo > 0 and away_elo > 0)
            sides = x("SELECT kind, side FROM api.match_inplay_events WHERE season_id=2025 AND match_key=%s ORDER BY seq", (played[0],)).fetchall()
            self.assertEqual((sum(1 for k, s_ in sides if s_ == "home"), sum(1 for k, s_ in sides if s_ == "away")), (played[3], played[4]))
            # A match not rated yet takes each side's strength after its last rated match.
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,match_date)
                 VALUES (9300,1,2025,'pitchapi','in_play',%s,%s,'2026-05-25')""", (played[1], played[2]))
            live = self.one("SELECT status, home_elo, away_elo FROM api.match_strengths WHERE match_key=9300")
            self.assertEqual(live[0], "in_play")
            self.assertTrue(live[1] > 0 and live[2] > 0)
            # Too few matches: nothing is fitted and the model in place stays.
            inplay.MIN_FIT = 10_000
            self.assertEqual(inplay.refresh(self.db), 0)
            self.assertEqual(self.one("SELECT count(*) FROM agg.inplay_models")[0], 1)
        finally:
            inplay.MIN_FIT = minimum
            x("DELETE FROM core.matches WHERE id=9300")
            x("DELETE FROM agg.inplay_models")
            x("DELETE FROM agg.forecast_models WHERE id=%s", (model,))
            x("DELETE FROM core.match_events WHERE season_id=2025 AND seq >= 600")

    def test_zzzzzzzzz_no_transaction_is_open_while_a_model_computes(self):
        # The base ends a session idle inside a transaction after 60 s, and these computations
        # take longer than that on a full season: each must run with no transaction open.
        from psycopg.pq import TransactionStatus
        from vega import embedding, inplay, xg

        x = self.db.execute
        seen = {}

        def spy(name, real):
            def wrapped(*args, **kwargs):
                seen[name] = self.db.info.transaction_status
                return real(*args, **kwargs)
            return wrapped

        model = x("""INSERT INTO agg.forecast_models(version,matches,home_base,home_slope,away_base,away_slope,rho,strength_spread,simulations)
                     VALUES ('forecast-v1',1000,0.3,0.9,0.1,0.9,-0.03,90,1000) RETURNING id""").fetchone()[0]
        originals = (embedding.embed, xg.fit, inplay.fit)
        embedding.embed, xg.fit, inplay.fit = spy("embedding", embedding.embed), spy("xg", xg.fit), spy("inplay", inplay.fit)
        try:
            embedding.refresh(self.db, 2025)
            xg.refresh(self.db, 2025)
            inplay.refresh(self.db)
        finally:
            embedding.embed, xg.fit, inplay.fit = originals
            x("DELETE FROM agg.forecast_models WHERE id=%s", (model,))
        self.assertEqual(sorted(seen), ["embedding", "inplay", "xg"])
        self.assertEqual(set(seen.values()), {TransactionStatus.IDLE})
        self.assertEqual(self.db.info.transaction_status, TransactionStatus.IDLE)

    def test_zzzzzzzzzz_a_return_from_absence_is_read_from_the_line_ups(self):
        # 087: returns.refresh, on a club playing every week and a player away for six of them.
        from datetime import date, timedelta
        from psycopg.pq import TransactionStatus
        from vega import returns

        x = self.db.execute
        start = date(2026, 1, 3)
        x("INSERT INTO core.teams(id, name) VALUES (9477, 'Club Hebdo'), (9478, 'Adversaire')")
        x("INSERT INTO core.players(id, name) VALUES (7960, 'Revenant Test'), (7961, 'Toujours Là')")
        for week in range(12):
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date)
                 VALUES (%s,1,2025,'pitchapi','finished',9477,9478,1,0,%s)""", (9400 + week, start + timedelta(days=7 * week)))
            x("INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played) VALUES (2025,%s,9477,7961,90)", (9400 + week,))
            if week < 5 or week >= 10:
                x("INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played) VALUES (2025,%s,9477,7960,%s)",
                  (9400 + week, 80 if week < 5 else 30 if week == 10 else 50))
        today = start + timedelta(days=7 * 11 + 2)
        seen = []
        original, minimum = returns.curve, returns.MIN_RETURNS

        def spy(*args, **kwargs):
            seen.append(self.db.info.transaction_status)
            return original(*args, **kwargs)

        returns.curve, returns.MIN_RETURNS = spy, 1
        try:
            self.assertEqual(returns.refresh(self.db, today), (2, 1))
            self.assertEqual(seen, [TransactionStatus.IDLE])  # the appearances are gone through with no transaction open
            self.assertEqual(x("SELECT bucket, match_no, returns, minutes, usual_minutes, version FROM agg.return_curves ORDER BY 2").fetchall(),
                             [("30_59", 1, 1, 30.0, 80.0, returns.MODEL_VERSION), ("30_59", 2, 1, 50.0, 80.0, returns.MODEL_VERSION)])
            self.assertEqual(self.one("""SELECT player_id, team_id, absent_from, returned_on, days, matches_missed, matches_back, bucket, usual_minutes, minutes_back
                                         FROM agg.player_returns"""),
                             (7960, 9477, start + timedelta(days=28), start + timedelta(days=70), 42, 5, 2, "30_59", 80.0, 40.0))
            self.assertEqual(self.one("SELECT team, days, matches_back, usual_minutes FROM api.player_returns WHERE player_key=7960"), ("Club Hebdo", 42, 2, 80.0))
            self.assertEqual(self.one("SELECT count(*) FROM api.return_curves")[0], 2)
            # Four months later nobody is coming back any more; the curve stays.
            self.assertEqual(returns.refresh(self.db, today + timedelta(days=120)), (2, 0))
            self.assertEqual(self.one("SELECT count(*) FROM agg.player_returns")[0], 0)
        finally:
            returns.curve, returns.MIN_RETURNS = original, minimum
            x("DELETE FROM agg.player_returns")
            x("DELETE FROM agg.return_curves")
            x("DELETE FROM core.player_match_stats WHERE player_id IN (7960, 7961)")
            x("DELETE FROM core.matches WHERE id BETWEEN 9400 AND 9411")
            x("DELETE FROM core.players WHERE id IN (7960, 7961)")
            x("DELETE FROM core.teams WHERE id IN (9477, 9478)")

    def test_zzzzzzzzzzz_players_below_the_rankings_minutes_who_play_like_its_regulars_are_flagged(self):
        # 088: breakout.refresh, on ranking rows written here under a role of their own.
        from vega import breakout
        from vega.store import Store

        x = self.db.execute
        with self.db.transaction():
            Store(self.db).season("2024/2025")
        run = x("INSERT INTO agg.power_runs(kind, season_id, method_version, status) VALUES ('players', 2025, 'test', 'published') RETURNING id").fetchone()[0]
        x("INSERT INTO core.players(id, name) SELECT 7700 + g, 'Régulier ' || g FROM generate_series(1, 40) g")
        x("""INSERT INTO core.players(id, name, birth_date) VALUES (7751, 'Révélation', '2004-03-03'), (7752, 'Moyen', '2005-01-01'), (7753, 'Trop peu', '2005-01-01'),
             (7754, 'Ancien titulaire', '2004-01-01'), (7755, 'Vétéran', '1990-05-05'), (7756, 'Jeune', '2006-09-09'), (7757, 'Hors échelle', '2005-01-01'),
             (7758, 'Âge inconnu', NULL), (7759, 'Vingt-trois ans', '2002-07-31')""")
        row = "INSERT INTO agg.player_power(season_id, player_id, role, team_id, matches, minutes, total, rate, eligible, linked, run_id) "
        # Forty regulars of the role, their rates from 0.00 to 0.39: the top fifth starts at 0.312.
        x(row + "SELECT 2025, 7700 + g, 'test_role', 1, 30, 2400, 1, (g - 1) / 100.0, true, true, %s FROM generate_series(1, 40) g", (run,))
        x(row + """VALUES (2025, 7751, 'test_role', 1, 8, 600, 1, 0.36, false, true, %(r)s), (2025, 7752, 'test_role', 1, 8, 600, 1, 0.20, false, true, %(r)s),
                          (2025, 7753, 'test_role', 1, 3, 200, 1, 0.38, false, true, %(r)s), (2025, 7754, 'test_role', 1, 8, 600, 1, 0.39, false, true, %(r)s),
                          (2025, 7755, 'test_role', 1, 8, 600, 1, 0.37, false, true, %(r)s), (2025, 7756, 'test_role', 1, 8, 500, 1, 0.35, false, true, %(r)s),
                          (2025, 7757, 'test_role', 1, 8, 600, 1, 0.39, false, false, %(r)s), (2024, 7754, 'test_role', 1, 30, 2500, 1, 0.30, true, true, %(r)s),
                          (2025, 7758, 'test_role', 1, 8, 600, 1, 0.39, false, true, %(r)s), (2025, 7759, 'test_role', 1, 8, 600, 1, 0.39, false, true, %(r)s)""", {"r": run})
        try:
            with self.db.transaction(force_rollback=True):
                # Historical season: only the legacy ranking is available.
                x("DELETE FROM agg.player_level WHERE season_id=2025")
                candidates, flagged = breakout.refresh(self.db, 2025)
                self.assertEqual(flagged, 2)
                self.assertGreaterEqual(candidates, 5)
                # Too low a rate, too few minutes, a regular of an earlier season, a league off the scale, an age unknown,
                # 23 on the first of August or older: not flagged.
                rows = x("SELECT player_id, rank, minutes, percentile, regulars FROM agg.player_breakouts WHERE season_id=2025 ORDER BY rank").fetchall()
                self.assertEqual(rows, [(7751, 1, 600, 90.0, 40), (7756, 2, 500, 87.5, 40)])
                self.assertEqual(self.one("SELECT version, candidates, flagged FROM agg.breakout_runs WHERE season_id=2025"), (breakout.MODEL_VERSION, candidates, 2))
                self.assertEqual(self.one("SELECT name, role, percentile FROM api.player_breakouts WHERE season_id=2025 AND player_key=7751"), ("Révélation", "test_role", 90.0))
                # A second pass replaces the first; a season without anyone to flag still records its run.
                self.assertEqual(breakout.refresh(self.db, 2025), (candidates, 2))
                self.assertEqual(self.one("SELECT count(*) FROM agg.player_breakouts WHERE season_id=2025")[0], 2)
                self.assertEqual(breakout.refresh(self.db, 2024), (0, 0))
                self.assertEqual(self.one("SELECT flagged FROM api.breakout_runs WHERE season_id=2024")[0], 0)
            with self.db.transaction(force_rollback=True):
                # Same players measured today, with deliberately contradictory old values.
                # A position without enough regulars cannot borrow the unrelated old scale.
                self.assertEqual(breakout.refresh(self.db, 2025)[1], 0)
                x("""INSERT INTO agg.player_level(season_id, player_id, position, team_id, universe, eligible, linked, minutes,
                          level, own, blocks, starts, club, start_share, club_level, score, rank, position_rank, run_id)
                     SELECT p.season_id, p.player_id, 'winger', 1, 'men', p.eligible, p.linked, p.minutes,
                         0, p.rate * 10, 0, 0, 0, 0, 0, 50, p.player_id, p.player_id,
                         (SELECT id FROM agg.level_runs WHERE season_id=2025 AND status='published')
                     FROM agg.player_power p WHERE p.run_id=%s AND p.season_id=2025""", (run,))
                x("UPDATE agg.player_power SET rate=0 WHERE run_id=%s AND player_id=7751", (run,))
                # 7756 was a regular only in Score Agonetic. 7754 has only a legacy prior.
                # 7751 was not a regular in Score Agonetic, despite an older contradictory flag.
                x(row + "VALUES (2024, 7751, 'test_role', 1, 25, 1900, 1, 0.3, true, true, %s)", (run,))
                x("""INSERT INTO agg.player_level(season_id, player_id, position, team_id, universe, eligible, linked, minutes,
                          level, own, blocks, starts, club, start_share, club_level, score, rank, position_rank, run_id)
                     SELECT 2024, player_id, position, team_id, universe, player_id=7756, true, CASE WHEN player_id=7756 THEN 2500 ELSE 180 END,
                          level, own, blocks, starts, club, start_share, club_level, score, rank, position_rank, run_id
                     FROM agg.player_level WHERE season_id=2025 AND player_id IN (7751, 7756)""")
                self.assertEqual(breakout.refresh(self.db, 2025)[1], 1)
                self.assertEqual(x("SELECT player_id, role, round(rate::numeric, 2)::float8 FROM agg.player_breakouts WHERE season_id=2025").fetchall(),
                                 [(7751, "winger", 3.60)])
                params = dict(season=2025, minutes=270, top=0.8, regulars=30, age=23)
                plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + breakout.FLAG, params).fetchone()[0][0]["Plan"]
                self.assertEqual(plan["Temp Written Blocks"], 0)
                self.assertEqual(plan["Actual Rows"], 1)
        finally:
            x("DELETE FROM agg.player_breakouts")
            x("DELETE FROM agg.breakout_runs")
            x("DELETE FROM agg.player_power WHERE run_id=%s", (run,))
            x("DELETE FROM agg.power_runs WHERE id=%s", (run,))
            x("DELETE FROM core.players WHERE id BETWEEN 7701 AND 7759")

    def test_zzzzzzzzzzzz_action_values_are_read_per_90_of_a_league_and_placed_among_the_role(self):
        # 089: actions.refresh, on season rows and ranking roles written here.
        from vega import actions
        from vega.store import Store

        x = self.db.execute
        with self.db.transaction():
            Store(self.db).season("2024/2025")
        run = x("INSERT INTO agg.power_runs(kind, method_version, status) VALUES ('elo', 'test-actions-elo', 'superseded') RETURNING id").fetchone()[0]
        level_run = self.one("SELECT id FROM agg.level_runs WHERE season_id=2025 AND status='published'")[0]
        # Collected competitions carry no kind: a league is one the ranking gives a level to.
        x("INSERT INTO core.competitions(id, name) VALUES (9500, 'Ligue des valeurs'), (9501, 'Coupe des valeurs'), (9502, 'Autre ligue')")
        x("INSERT INTO agg.league_levels(competition_id, entry_level, level, teams, links, linked, run_id) VALUES (9500, 1500, 1500, 20, 0, false, %s), (9502, 1500, 1500, 20, 0, false, %s)", (run, run))
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id) VALUES (9500, 9500, 2025), (9501, 9501, 2025), (9502, 9502, 2025)")
        x("INSERT INTO core.teams(id, name) VALUES (9500, 'Club A'), (9501, 'Club B')")
        x("INSERT INTO core.players(id, name) SELECT 7800 + g, 'Pair ' || g FROM generate_series(1, 37) g")
        names = [f"adv_{key}" for key in ("vaep_total", "vaep_offensive", "vaep_defensive", "pv_total", "pv_offensive", "pv_defensive", "xt_total")]
        columns = ", ".join(f"{name}_sum, {name}_min" for name in names)
        insert = f"INSERT INTO agg.player_season_stats(player_id, team_id, competition_season_id, season_id, appearances, starts, minutes, {columns}) "

        def row(player, team, edition, minutes, vaep, pv, xt=2):
            # Offensive part 1.5 times the total, defensive part its remainder.
            values = (vaep, vaep * 1.5, -vaep * 0.5, pv, pv, 0, xt)
            x(insert + f"VALUES (%s, %s, %s, 2025, 10, 10, %s, {', '.join(['%s, %s'] * 7)})",
              (player, team, edition, minutes, *(v for value in values for v in (value, minutes))))

        # Twenty players of a role in the league: VAEP rising with g, PV falling, xT the same for all.
        for g in range(2, 21):
            row(7800 + g, 9500, 9500, 900, g, 21 - g)
        # The first of them played for two clubs of the league: his two halves are read as one.
        row(7801, 9500, 9500, 450, 0.5, 10, 1)
        row(7801, 9501, 9500, 450, 0.5, 10, 1)
        row(7831, 9500, 9500, 900, 30, 30)  # a goalkeeper
        row(7832, 9500, 9500, 400, 30, 30)  # under the minutes
        row(7833, 9500, 9501, 900, 30, 30)  # a competition without a level is no league
        row(7834, 9500, 9502, 900, 3, 3)  # alone of his role in his league
        row(7835, 9500, 9500, 500, 30, 30)  # more minutes in the other league: read there, not here
        row(7835, 9501, 9502, 1000, 5, 5)
        row(7836, 9500, 9500, 900, 30, 30)  # no role in the ranking
        x(insert.replace(f", {columns}", "") + "VALUES (7837, 9500, 9500, 2025, 10, 10, 900)")  # nothing measured
        level_sql = (
            "INSERT INTO agg.player_level(season_id, player_id, position, team_id, universe, eligible, linked, minutes, "
            "level, own, blocks, starts, club, start_share, club_level, score, rank, position_rank, run_id) "
        )
        x(
            level_sql
            + "SELECT 2025, 7800 + g, 'test_role', 9500, 'men', true, true, 900, 0, 0, 0, 0, 0, 0.5, 0, 50, 7800 + g, g, %s "
            + "FROM generate_series(1, 35) g WHERE g <= 20 OR g BETWEEN 32 AND 35",
            (level_run,),
        )
        x(
            level_sql
            + "VALUES (2025, 7831, 'goalkeeper', 9500, 'men', true, true, 900, 0, 0, 0, 0, 0, 0.5, 0, 50, 7831, 1, %s), "
            + "(2025, 7837, 'test_role', 9500, 'men', true, true, 900, 0, 0, 0, 0, 0, 0.5, 0, 50, 7837, 37, %s)",
            (level_run, level_run),
        )
        # The season's pass has read it already (models.refresh_daily): start from a season never read.
        x("DELETE FROM agg.player_action_values WHERE season_id=2025")
        x("DELETE FROM agg.action_value_runs WHERE season_id=2025")
        try:
            self.assertEqual(actions.pending(self.db), [2025])
            self.assertEqual(actions.refresh(self.db, 2025), (22, 20))
            read = lambda player: self.one(
                """SELECT competition_id, role, minutes, vaep, vaep_offensive, vaep_defensive, pv, xt, peers, vaep_rank, vaep_percentile,
                          pv_rank, pv_percentile, xt_rank, xt_percentile FROM agg.player_action_values WHERE season_id=2025 AND player_id=%s""", player)
            near = lambda found, expected: [self.assertAlmostEqual(a, b, places=4) if isinstance(b, float) else self.assertEqual(a, b) for a, b in zip(found, expected, strict=True)]
            # actions-v3 applies Empirical Bayes shrinkage (EB_PRIOR_MINUTES=900) toward the (league, role) prior mean.
            shrunk = lambda total, minutes, prior: 90 * (total + prior * 900 / 90) / (minutes + 900)
            mu9500_vaep, mu9500_pv, mu9500_xt = 1.05, 1.05, 0.2
            # The best VAEP of the twenty: rank 1, and 19 below him plus half of himself; the worst PV.
            near(read(7820), (9500, "test_role", 900, shrunk(20, 900, mu9500_vaep),
                              shrunk(30, 900, 1.5 * mu9500_vaep), shrunk(-10, 900, -0.5 * mu9500_vaep),
                              shrunk(1, 900, mu9500_pv), shrunk(2, 900, mu9500_xt),
                              20, 1, 97.5, 20, 2.5, 1, 50.0))
            # Two clubs, one league: 1 over 900 minutes; the lowest VAEP, the highest PV.
            near(read(7801), (9500, "test_role", 900, shrunk(1, 900, mu9500_vaep),
                              shrunk(1.5, 900, 1.5 * mu9500_vaep), shrunk(-0.5, 900, -0.5 * mu9500_vaep),
                              shrunk(20, 900, mu9500_pv), shrunk(2, 900, mu9500_xt),
                              20, 20, 2.5, 1, 97.5, 1, 50.0))
            # Too few players of his role in his league: shrunk values, no place among them.
            mu9502_vaep, mu9502_xt = 90.0 * 8.0 / 1900.0, 90.0 * 4.0 / 1900.0
            near(read(7834), (9502, "test_role", 900, shrunk(3, 900, mu9502_vaep),
                              shrunk(4.5, 900, 1.5 * mu9502_vaep), shrunk(-1.5, 900, -0.5 * mu9502_vaep),
                              shrunk(3, 900, mu9502_vaep), shrunk(2, 900, mu9502_xt),
                              2, None, None, None, None, None, None))
            near(read(7835)[:4], (9502, "test_role", 1000, shrunk(5, 1000, mu9502_vaep)))
            # No goalkeeper, nobody under the minutes, in a cup only, without a role or without a measure.
            self.assertEqual(x("SELECT player_id FROM agg.player_action_values WHERE player_id IN (7831, 7832, 7833, 7836, 7837)").fetchall(), [])
            self.assertEqual(self.one("SELECT version, players, placed FROM agg.action_value_runs WHERE season_id=2025"), (actions.MODEL_VERSION, 22, 20))
            self.assertEqual(self.one("SELECT competition, role, peers, vaep_rank, version FROM api.player_action_values WHERE season_id=2025 AND player_key=7820"),
                             ("Ligue des valeurs", "test_role", 20, 1, actions.MODEL_VERSION))
            # Reading an unchanged season again does not rewrite it.
            def versions():
                return x("""SELECT player_id, xmin, ctid FROM agg.player_action_values WHERE season_id=2025
                            UNION ALL SELECT 0, xmin, ctid FROM agg.action_value_runs WHERE season_id=2025
                            ORDER BY 1""").fetchall()

            self.assertEqual(actions.pending(self.db), [])
            initial = versions()
            self.assertEqual(actions.refresh(self.db, 2025), (22, 20))
            self.assertEqual(self.one("SELECT count(*) FROM agg.player_action_values WHERE season_id=2025")[0], 22)
            with self.subTest("unchanged"):
                self.assertEqual(versions(), initial)
            with self.db.transaction(force_rollback=True):
                # Compare both ways at the stored (real) precision of the original INSERT.
                args = actions.parameters(2025)
                x("CREATE TEMP TABLE action_expected (LIKE agg.player_action_values) ON COMMIT DROP")
                x(f"INSERT INTO action_expected({', '.join(actions.COLUMNS)}) {actions.SELECT}", args)
                self.assertEqual(x("""(TABLE action_expected EXCEPT ALL SELECT * FROM agg.player_action_values WHERE season_id=2025)
                                      UNION ALL
                                      (SELECT * FROM agg.player_action_values WHERE season_id=2025 EXCEPT ALL TABLE action_expected)""").fetchall(), [])
                plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + actions.APPLY, args).fetchone()[0][0]["Plan"]
                self.assertEqual(plan["Temp Written Blocks"], 0)
                self.assertEqual(plan["Actual Rows"], 1)
            with self.subTest("no publication"), self.db.transaction(force_rollback=True):
                x("UPDATE agg.level_runs SET status='superseded' WHERE id=%s", (level_run,))
                x("DELETE FROM agg.action_value_runs WHERE season_id=2025")
                # No published ranking was visible to lock. The initial result
                # cannot be acknowledged while its roles are still in flight.
                self.assertEqual(actions.refresh(self.db, 2025), (0, 0))
                self.assertIsNone(x("SELECT 1 FROM agg.action_value_runs WHERE season_id=2025").fetchone())
            with self.subTest("corrected value"), self.db.transaction(force_rollback=True):
                # Correct one measurement while the same roles and counts apply.
                stamp = self.one("SELECT computed_at FROM agg.action_value_runs WHERE season_id=2025")[0]
                x("UPDATE agg.player_season_stats SET adv_xt_total_sum=0 WHERE player_id=7820 AND season_id=2025")
                self.assertEqual(actions.refresh(self.db, 2025), (22, 20))
                self.assertLess(read(7820)[7], 0.2)
                self.assertGreater(self.one("SELECT computed_at FROM agg.action_value_runs WHERE season_id=2025")[0], stamp)
            with self.subTest("retired reading"), self.db.transaction(force_rollback=True):
                x("UPDATE agg.player_season_stats SET adv_xt_total_min=0 WHERE player_id=7820 AND season_id=2025")
                self.assertEqual(actions.refresh(self.db, 2025), (21, 0))
                self.assertIsNone(x("SELECT 1 FROM agg.player_action_values WHERE season_id=2025 AND player_id=7820").fetchone())
            # A later publication changes a dormant year's roles without changing the action model.
            # Both resulting groups are below the twenty-player threshold.
            with self.db.transaction(force_rollback=True):
                x("UPDATE agg.level_runs SET status='superseded' WHERE id=%s", (level_run,))
                newer = self.one("""INSERT INTO agg.level_runs(season_id, version, status, settings, finished_at)
                                    VALUES (2025, 'test-actions', 'published', '{}', clock_timestamp()) RETURNING id""")[0]
                x("""UPDATE agg.player_level SET run_id=%s, position=CASE WHEN player_id=7820 THEN 'winger' ELSE position END
                     WHERE season_id=2025""", (newer,))
                x("SET LOCAL ROLE vega_calc")
                self.assertEqual(actions.pending(self.db), [2025])
                self.assertEqual(actions.refresh(self.db, 2025), (22, 0))
                self.assertEqual(actions.pending(self.db), [])
                self.assertEqual(read(7801)[8:11], (19, None, None))
                self.assertEqual(read(7820)[8:11], (1, None, None))
                self.assertEqual(self.one("SELECT count(*) FROM agg.player_action_values WHERE season_id=2025 AND pv_rank IS NOT NULL"), (0,))
            self.assertEqual(actions.pending(self.db), [])
            # A reading of another version is waited for again; a season whose only ranking was superseded never is.
            x("UPDATE agg.action_value_runs SET version='actions-v0'")
            with self.db.transaction():
                older = Store(self.db).season("2019/2020")
            x("INSERT INTO agg.level_runs(season_id, version, status, settings) VALUES (%s, 'test-actions', 'superseded', '{}')", (older,))
            self.assertEqual(actions.pending(self.db), [2025])
        finally:
            x("DELETE FROM agg.level_runs WHERE version='test-actions'")
            x("DELETE FROM agg.player_action_values")
            x("DELETE FROM agg.action_value_runs")
            x("DELETE FROM agg.league_levels WHERE competition_id IN (9500, 9502)")
            x("DELETE FROM agg.player_level WHERE player_id BETWEEN 7801 AND 7837")
            x("DELETE FROM agg.power_runs WHERE id=%s", (run,))
            x("DELETE FROM agg.player_season_stats WHERE competition_season_id IN (9500, 9501, 9502)")
            x("DELETE FROM core.players WHERE id BETWEEN 7801 AND 7837")
            x("DELETE FROM core.teams WHERE id IN (9500, 9501)")
            x("DELETE FROM core.competition_seasons WHERE id IN (9500, 9501, 9502)")
            x("DELETE FROM core.competitions WHERE id IN (9500, 9501, 9502)")

    def test_zzzzzzzzzzzzz_the_worth_of_a_line_up_is_fitted_on_rates_known_before_each_match(self):
        # 090: lineup.refresh, on an award year written here: four clubs whose eleventh starter is a strong
        # player one match and a weak one the next, and who score more with the strong one.
        from datetime import date, datetime, timedelta, timezone
        from unittest import mock

        from psycopg.pq import TransactionStatus

        from vega import lineup
        from vega.store import Store

        x = self.db.execute
        with self.db.transaction():
            year = Store(self.db).season("2031/2032")
        x("INSERT INTO core.competitions(id, name) VALUES (9600, 'Ligue des compositions')")
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id) VALUES (9600, 9600, %s)", (year,))
        x("INSERT INTO core.teams(id, name) SELECT 9600 + g, 'Club ' || g FROM generate_series(1, 4) g")
        x("INSERT INTO core.players(id, name) SELECT 9700 + g, 'Joueur ' || g FROM generate_series(1, 48) g")
        elo = x("INSERT INTO agg.power_runs(kind, method_version, status) VALUES ('elo', 'test-lineup', 'published') RETURNING id").fetchone()[0]
        run = x("""INSERT INTO agg.power_runs(kind, season_id, method_version, status, players, finished_at)
                   VALUES ('players', %s, 'test-lineup', 'published', 48, now() - interval '1 hour') RETURNING id""", (year,)).fetchone()[0]
        x("INSERT INTO agg.league_levels(competition_id, entry_level, level, teams, links, linked, run_id) VALUES (9600, 1500, 1500, 4, 0, false, %s)", (elo,))
        forecast_model = x("""INSERT INTO agg.forecast_models(version, matches, home_base, home_slope, away_base, away_slope, rho, strength_spread, simulations)
                              VALUES ('forecast-v1', 60000, 0.26, 0.93, 0.32, 0.91, -0.03, 90, 1000) RETURNING id""").fetchone()[0]
        first = date(2031, 8, 10)
        for g in range(1, 41):
            home, away = g % 4, (g + 1 + (g // 4) % 3) % 4
            strong = [(g + team) % 2 == 0 for team in (home, away)]
            score = (2 if strong[0] and not strong[1] else 0 if strong[1] and not strong[0] else 1, 1)
            day = first + timedelta(days=g)
            kickoff = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)
            x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, home_score, away_score, match_date, kickoff_at)
                 VALUES (%s, 9600, %s, 'pitchapi', 'finished', %s, %s, %s, %s, %s, %s)""", (9600 + g, year, 9601 + home, 9601 + away, *score, day, kickoff))
            for team, with_strong, result in ((home, strong[0], score[0] > score[1]), (away, strong[1], score[1] > score[0])):
                x("INSERT INTO agg.team_elo(match_id, team_id, season_id, kickoff_at, elo_before, elo_after, expected, result, run_id) VALUES (%s, %s, %s, %s, 1500, 1500, 0.5, %s, %s)",
                  (9600 + g, 9601 + team, year, kickoff, 1.0 if result else 0.5, elo))
                # Players 1 to 10 of the club start every match (the first is its goalkeeper); the eleventh starter is its strong or its weak one.
                x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                     SELECT %(y)s, %(m)s, %(t)s, 9700 + %(i)s * 12 + j, true FROM generate_series(1, 12) j WHERE j <= 10 OR j = %(last)s""",
                  {"y": year, "m": 9600 + g, "t": 9601 + team, "i": team, "last": 11 if with_strong else 12})
                x("""INSERT INTO agg.player_power_matches(season_id, match_id, player_id, team_id, role, minutes, contribution, stakes, run_id)
                     SELECT %(y)s, %(m)s, 9700 + %(i)s * 12 + j, %(t)s, CASE WHEN j = 1 THEN 'goalkeeper' ELSE 'winger' END, 90,
                            CASE j WHEN 11 THEN 0.9 WHEN 12 THEN -0.9 WHEN 1 THEN 3.0 ELSE 0 END, 1, %(r)s
                     FROM generate_series(1, 12) j WHERE j <= 10 OR j = %(last)s""",
                  {"y": year, "m": 9600 + g, "t": 9601 + team, "i": team, "last": 11 if with_strong else 12, "r": run})
        minimum, original, seen = lineup.MIN_FIT, lineup.fit, []

        def spy(*args, **kwargs):
            seen.append(self.db.info.transaction_status)
            return original(*args, **kwargs)

        lineup.MIN_FIT, lineup.fit = 5, spy
        try:
            kept = lineup.refresh(self.db)
            self.assertEqual(seen, [TransactionStatus.IDLE])  # the years are gone through with no transaction open
            self.assertGreaterEqual(kept, 15)
            version, matches, rated, worth, error = self.one("SELECT version, matches, rated, elo_per_unit, elo_per_unit_error FROM agg.lineup_models")
            self.assertEqual((version, matches, rated), (lineup.MODEL_VERSION, kept, self.one("SELECT count(*) / 2 FROM agg.team_elo")[0]))
            # The clubs score more with their strong eleventh starter: a better line-up is worth Elo points.
            self.assertGreater(worth, 0)
            self.assertGreater(error, 0)
            self.assertEqual(self.one("SELECT version, matches FROM api.lineup_models"), (lineup.MODEL_VERSION, kept))
            # Fitted once, it is not fitted again until the base has grown enough; then one model is kept.
            self.assertIsNone(lineup.refresh(self.db))
            x("UPDATE agg.lineup_models SET rated = 1")
            self.assertEqual(lineup.refresh(self.db), kept)
            self.assertEqual(self.one("SELECT count(*) FROM agg.lineup_models")[0], 1)
            # Too few matches to fit on: nothing is written over the model held.
            lineup.MIN_FIT = 100000
            x("UPDATE agg.lineup_models SET rated = 1")
            self.assertEqual(lineup.refresh(self.db), 0)
            self.assertEqual(self.one("SELECT matches FROM agg.lineup_models")[0], kept)
            # The ranking's season of each player: the strong eleventh starter of a club, its weak one, its goalkeeper.
            x("""INSERT INTO agg.player_power(season_id, player_id, role, team_id, matches, minutes, total, rate, eligible, linked, run_id, own_total, level_total)
                 SELECT %s, 9700 + i * 12 + j, CASE WHEN j = 1 THEN 'goalkeeper' ELSE 'winger' END, 9601 + i, 20, 1800, 0, 0, true, true, %s,
                        CASE j WHEN 11 THEN 18.0 WHEN 12 THEN -18.0 WHEN 1 THEN 60.0 ELSE 0 END, 0
                 FROM generate_series(0, 3) i, generate_series(1, 12) j""", (year, run))
            # The reads behind a replacement: a player's own part of the year, and a club's league matches.
            self.assertEqual(self.one("SELECT name, role, team, minutes, own_total FROM api.player_own_totals WHERE season_id=%s AND player_key=9711", year),
                             ("Joueur 11", "winger", "Club 1", 1800, 18.0))
            self.assertEqual(self.one("SELECT competition_key, count(*) FROM api.team_league_matches WHERE season_id=%s AND team_key=9601 GROUP BY 1", year), (9600, 20))

            # 091. Each club's usual line-up of the year: written again after each ranking of the year.
            lineup.MIN_FIT = 5
            x("UPDATE agg.lineup_models SET rated = 1")
            lineup.refresh(self.db)
            worth = self.one("SELECT elo_per_unit FROM agg.lineup_models")[0]
            autumn = date(2031, 10, 1)
            self.assertEqual(lineup.usuals_due(self.db, autumn), [year])
            _, _, expected = lineup.read(self.db, year, {})
            # A national appearance after the clubs' last match changes the rated
            # starter, never the number of club elevens or an earlier fit row.
            with self.db.transaction(force_rollback=True):
                before, _, _ = lineup.read(self.db, year, {})
                x("INSERT INTO core.teams(id, name, is_national) VALUES (9651, 'National A', true), (9652, 'National B', true)")
                x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id,
                                              home_score, away_score, match_date)
                     VALUES (9650, 9600, %s, 'pitchapi', 'finished', 9651, 9652, 1, 0, '2031-09-30')""", (year,))
                x("""INSERT INTO agg.player_power_matches(season_id, match_id, player_id, team_id, role, minutes, contribution, stakes, run_id)
                     VALUES (%s,9650,9702,9651,'winger',90,1,2,%s)""", (year, run))
                x("UPDATE agg.player_power SET own_total=2, minutes=minutes+90 WHERE season_id=%s AND player_id=9702", (year,))
                x("SET LOCAL ROLE vega_calc")
                after, totals, shifted = lineup.read(self.db, year, {})
                self.assertEqual(after, before)
                self.assertEqual(totals[9702], (2, 1890, 'winger'))
                self.assertEqual(shifted[9601][0], 20)
                self.assertEqual(set(shifted), set(expected))
                self.assertAlmostEqual((shifted[9601][1] - expected[9601][1]) / 20, lineup.rate(2, 1890))
                self.assertEqual(lineup.refresh_usuals(self.db, year), 4)
                self.assertAlmostEqual(self.one("SELECT total FROM agg.lineup_usuals WHERE season_id=%s AND team_id=9601", year)[0],
                                       shifted[9601][1], places=5)
            # Publishing needs each club's final average only. The fit also needs every pre-match average.
            with mock.patch.object(lineup, "_ewma_usual", wraps=lineup._ewma_usual) as average:
                self.assertEqual(lineup.refresh_usuals(self.db, year), 4)
            self.assertEqual(average.call_count, 4)
            self.assertEqual(lineup.usuals_due(self.db, autumn), [])
            stored = {team: (count, total) for team, count, total in x("SELECT team_id, lineups, total FROM agg.lineup_usuals WHERE season_id=%s", (year,)).fetchall()}
            self.assertEqual(stored, expected)
            usual = {team: total / count for team, (count, total) in stored.items()}
            # Forty matches, two line-ups each.
            self.assertEqual(self.one("SELECT sum(lineups), min(lineups) >= 15 FROM agg.lineup_usuals WHERE season_id=%s", year), (80, True))
            self.assertEqual(self.one("SELECT clubs FROM agg.lineup_usual_runs WHERE season_id=%s", year)[0], 4)
            x("UPDATE agg.power_runs SET finished_at = now() + interval '1 minute' WHERE id=%s", (run,))
            self.assertEqual(lineup.usuals_due(self.db, autumn), [year])
            self.assertEqual(lineup.usuals_due(self.db, date(2031, 7, 1)), [])  # another award year

            # A match about to start between two of the clubs, forecast from their strengths alone.
            now = datetime(2031, 10, 1, 12, tzinfo=timezone.utc)
            x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, match_date, kickoff_at)
                 VALUES (9641, 9600, %s, 'pitchapi', 'not_started', 9601, 9602, %s, %s)""", (year, autumn, now + timedelta(minutes=40)))
            x("""INSERT INTO agg.match_forecasts(match_id, season_id, home_win, draw, away_win, home_goals, away_goals, likely_home, likely_away, home_elo, away_elo, model_id)
                 VALUES (9641, %s, 0.45, 0.27, 0.28, 1.4, 1.3, 1, 1, 1500, 1500, %s)""", (year, forecast_model))
            self.assertEqual(lineup.forecast_matches(self.db, now), 0)  # no line-up yet
            # Club 1 starts its strong eleventh player, club 2 its weak one; each club's goalkeeper is left out.
            x("""INSERT INTO core.lineups(season_id, match_id, team_id, side, confirmed) VALUES (%(y)s, 9641, 9601, 'home', true), (%(y)s, 9641, 9602, 'away', false)""", {"y": year})
            x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                 SELECT %s, 9641, 9601 + i, 9700 + i * 12 + j, true FROM generate_series(0, 1) i, generate_series(1, 12) j WHERE j <= 10 OR j = 11 + i""", (year,))
            self.assertEqual(lineup.forecast_matches(self.db, now), 0)  # one of the two is not confirmed
            x("UPDATE core.lineups SET confirmed = true WHERE match_id = 9641")
            self.assertEqual(lineup.forecast_matches(self.db, now - timedelta(hours=5)), 0)  # too long before kick-off
            self.assertEqual(lineup.forecast_matches(self.db, now), 1)
            row = self.one("""SELECT home_deviation, away_deviation, elo_per_unit, home_elo, away_elo, home_win, draw, away_win, first_computed_at, computed_at
                              FROM agg.match_lineup_forecasts WHERE match_id = 9641""")
            strong = lineup.rate(18.0, 1800)
            self.assertAlmostEqual(row[0], strong - usual[9601], places=5)
            self.assertAlmostEqual(row[1], -strong - usual[9602], places=5)
            self.assertEqual(row[2:5], (worth, 1500.0, 1500.0))
            from vega import forecast

            model = {"home": (0.26, 0.93), "away": (0.32, 0.91), "rho": -0.03}
            expected = forecast.forecast(model, 1500 + worth * row[0], 1500 + worth * row[1])
            before = forecast.forecast(model, 1500, 1500)
            self.assertAlmostEqual(row[5], expected["home"], places=5)
            self.assertAlmostEqual(row[5] + row[6] + row[7], 1.0, places=5)
            self.assertGreater(row[5], before["home"])  # the stronger eleven against the weaker one
            shifts = self.one("SELECT home_shift, away_shift, home_win FROM api.match_lineup_forecasts WHERE match_key = 9641")
            self.assertAlmostEqual(shifts[0], worth * row[0], places=3)
            self.assertAlmostEqual(shifts[1], worth * row[1], places=3)
            # Read once, a match is not read again until one of its line-ups is written again.
            self.assertEqual(lineup.forecast_matches(self.db, now), 0)
            x("UPDATE core.lineups SET updated_at = clock_timestamp() + interval '1 minute' WHERE match_id = 9641 AND team_id = 9602")
            self.assertEqual(lineup.forecast_matches(self.db, now), 1)
            again = self.one("SELECT first_computed_at, computed_at FROM agg.match_lineup_forecasts WHERE match_id = 9641")
            self.assertEqual(again[0], row[8])
            # 92h–92j (231, FAILURE_MODES §92.2): the forecast had no terms, the line-up forecast is the Elo's (above). With
            # the terms it was published with, the line-up forecast keeps them: the Elo's expected goals at the strengths
            # the elevens give, times the scales, and the grid drawn with the terms' rho.
            # 92e′: terms of another model than the forecast's are not read; the forecast's own are.
            x("INSERT INTO agg.match_forecast_terms(match_id, season_id, model_id, rho, home_scale, away_scale) VALUES (9641, %s, %s, -0.08, 1.2, 0.9)",
              (year, forecast_model + 1000000))
            x("UPDATE core.lineups SET updated_at = clock_timestamp() + interval '2 minutes' WHERE match_id = 9641 AND team_id = 9602")
            self.assertEqual(lineup.forecast_matches(self.db, now), 1)
            self.assertAlmostEqual(self.one("SELECT home_win FROM agg.match_lineup_forecasts WHERE match_id = 9641")[0], expected["home"], places=5)
            x("UPDATE agg.match_forecast_terms SET model_id = %s WHERE match_id = 9641", (forecast_model,))
            x("UPDATE core.lineups SET updated_at = clock_timestamp() + interval '3 minutes' WHERE match_id = 9641 AND team_id = 9602")
            self.assertEqual(lineup.forecast_matches(self.db, now), 1)
            terms = tuple(self.one("SELECT rho, home_scale, away_scale FROM agg.match_forecast_terms WHERE match_id = 9641"))
            read = self.one("SELECT home_win, draw, away_win, home_goals, away_goals FROM agg.match_lineup_forecasts WHERE match_id = 9641")
            with_terms = forecast.forecast_with(model, terms, 1500 + worth * row[0], 1500 + worth * row[1])
            for got, key in zip(read, ("home", "draw", "away", "home_goals", "away_goals")):
                self.assertAlmostEqual(got, with_terms[key], places=5)
            self.assertAlmostEqual(read[3], expected["home_goals"] * terms[1], places=5)
            self.assertAlmostEqual(read[4], expected["away_goals"] * terms[2], places=5)
            self.assertGreater(abs(read[0] - expected["home"]), 0.01)  # not the Elo's alone
            x("DELETE FROM agg.match_forecast_terms WHERE match_id = 9641")
            # A club without enough earlier line-ups: nothing is written, and the match is not looked at
            # again as long as its line-ups stay as they are.
            x("DELETE FROM agg.match_lineup_forecasts WHERE match_id = 9641")
            x("UPDATE agg.lineup_usuals SET lineups = 2 WHERE season_id=%s AND team_id = 9602", (year,))
            seen = {}
            self.assertEqual(lineup.forecast_matches(self.db, now, seen), 0)
            self.assertEqual(list(seen), [9641])
            x("UPDATE agg.lineup_usuals SET lineups = 20 WHERE season_id=%s AND team_id = 9602", (year,))
            self.assertEqual(lineup.forecast_matches(self.db, now, seen), 0)
            self.assertEqual(lineup.forecast_matches(self.db, now, {}), 1)
            # Once the match is no longer about to start, it is forgotten.
            self.assertEqual(lineup.forecast_matches(self.db, now + timedelta(days=1), seen), 0)
            self.assertEqual(seen, {})
        finally:
            lineup.MIN_FIT, lineup.fit = minimum, original
            x("DELETE FROM agg.match_lineup_forecasts WHERE match_id = 9641")
            x("DELETE FROM agg.match_forecast_terms WHERE match_id = 9641")
            x("DELETE FROM agg.match_forecasts WHERE match_id = 9641")
            x("DELETE FROM agg.lineup_usuals WHERE season_id=%s", (year,))
            x("DELETE FROM agg.lineup_usual_runs WHERE season_id=%s", (year,))
            x("DELETE FROM agg.lineup_models")
            x("DELETE FROM agg.player_power WHERE run_id=%s", (run,))
            x("DELETE FROM agg.player_power_matches WHERE run_id=%s", (run,))
            x("DELETE FROM agg.team_elo WHERE run_id=%s", (elo,))
            x("DELETE FROM agg.league_levels WHERE competition_id=9600")
            x("DELETE FROM agg.forecast_models WHERE id=%s", (forecast_model,))
            x("DELETE FROM agg.power_runs WHERE method_version='test-lineup'")
            x("DELETE FROM core.matches WHERE id BETWEEN 9601 AND 9641")
            x("DELETE FROM core.players WHERE id BETWEEN 9701 AND 9748")
            x("DELETE FROM core.teams WHERE id BETWEEN 9601 AND 9604")
            x("DELETE FROM core.competition_seasons WHERE id=9600")
            x("DELETE FROM core.competitions WHERE id=9600")

    def test_zzzzzzzzzzzzzz_a_keepers_shots_faced_and_a_teams_pressing_figures_are_read(self):
        # 092: two reads of facts held. The season's match 1 and two players written here.
        x = self.db.execute
        match, team = self.one("SELECT id, home_team_id FROM core.matches WHERE season_id = 2025 AND home_team_id IS NOT NULL ORDER BY id LIMIT 1")
        x("INSERT INTO core.players(id, name) VALUES (9801, 'Gardien'), (9802, 'Tireur')")
        try:
            # Three shots reach the keeper, one of them a goal; a blocked shot, an own goal and a shot without xGOT are not counted.
            for no, xgot, outcome, blocked, own in ((9801, 0.42, "saved", False, False), (9802, 0.71, "goal", False, False), (9803, 0.12, "saved", False, False),
                                                   (9804, 0.0, "saved", True, False), (9805, 0.9, "goal", False, True), (9806, None, "saved", False, False)):
                x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, period, minute, player_id, keeper_id, xg, xgot, outcome, is_on_target, is_blocked, is_own_goal)
                     VALUES (2025, %s, %s, %s, %s, 'second_half', 70, 9802, 9801, 0.2, %s, %s, true, %s, %s)""", (match, team, no, f"faced-{no}", xgot, outcome, blocked, own))
            shots, goals, xgot = self.one("SELECT shots, goals, xgot FROM api.keeper_shot_totals WHERE season_id = 2025 AND keeper_key = 9801")
            self.assertEqual((shots, goals), (3, 1))
            self.assertAlmostEqual(xgot, 1.25, places=5)
            # A team's pressing figures of a period; a row without any of them is not listed.
            self.assertEqual(self.one("SELECT count(*) FROM api.match_team_pressing_rows WHERE season_id = 2025 AND match_id = %s", match)[0], 0)
            x("""INSERT INTO core.team_match_stats(season_id, match_id, team_id, period, poss_won_att_3rd, poss_won_mid_3rd, poss_won_def_3rd, recoveries, ppda,
                   final_third_entries, final_third_entries_pct, penalty_area_entries, penalty_area_entries_pct)
                 VALUES (2025, %s, %s, 'all', 4, 25, 25, 57, 14.4, 38, 58, 11, 28)
                 ON CONFLICT (season_id, match_id, team_id, period) DO UPDATE SET poss_won_att_3rd = 4, poss_won_mid_3rd = 25, poss_won_def_3rd = 25, recoveries = 57,
                   ppda = 14.4, final_third_entries = 38, final_third_entries_pct = 58, penalty_area_entries = 11, penalty_area_entries_pct = 28""", (match, team))
            row = self.one("""SELECT period_name, poss_won_att_3rd, recoveries, ppda, final_third_entries, final_third_entries_pct, penalty_area_entries_pct
                              FROM api.match_team_pressing_rows WHERE season_id = 2025 AND match_id = %s AND team_id = %s""", match, team)
            self.assertEqual(row[:3], ("all", 4, 57))
            self.assertAlmostEqual(row[3], 14.4, places=4)
            self.assertEqual(row[4:], (38, 58.0, 28.0))
        finally:
            x("DELETE FROM core.shots WHERE keeper_id = 9801")
            x("""UPDATE core.team_match_stats SET poss_won_att_3rd = NULL, poss_won_mid_3rd = NULL, poss_won_def_3rd = NULL, recoveries = NULL, ppda = NULL,
                   final_third_entries = NULL, final_third_entries_pct = NULL, penalty_area_entries = NULL, penalty_area_entries_pct = NULL
                 WHERE season_id = 2025 AND match_id = %s AND team_id = %s""", (match, team))
            x("DELETE FROM core.players WHERE id IN (9801, 9802)")


@unittest.skipUnless(DSN and psycopg, "requires disposable local models DB and psycopg")
class DailyCorrectionsTest(unittest.TestCase):
    def setUp(self):
        from vega.calculator import refresh_competition_season
        from vega.store import Store

        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_models_test":
            raise RuntimeError("dedicated local models DB required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        Store(self.db).season("2025/2026")
        ModelsTest.build(self.db)
        refresh_competition_season(self.db, 1)
        models.refresh_season(self.db, 2025)

    def test_ranking_only_covers_inputs_seen_at_the_start_of_the_pass(self):
        from unittest.mock import patch
        from vega import power, worker

        x = self.db.execute
        x("UPDATE core.matches SET kickoff_at = (match_date + time '12:00') AT TIME ZONE 'UTC'")
        now = datetime.now(timezone.utc) + timedelta(days=2)
        refresh = power.refresh_players

        def correct_after_read(conn, season):
            result = refresh(conn, season)
            x("UPDATE core.player_match_stats SET minutes_played=70 WHERE match_id=1 AND player_id=104")
            x("UPDATE core.matches SET updated_at=clock_timestamp() WHERE id=1")
            return result

        with patch.object(power, "refresh_players", side_effect=correct_after_read):
            models.refresh_daily(self.db, 2025, global_models=False)
        self.assertIn(2025, worker.due_seasons(self.db, now))
        models.refresh_daily(self.db, 2025, global_models=False)
        self.assertNotIn(2025, worker.due_seasons(self.db, now))
        self.assertEqual(x("SELECT minutes FROM agg.player_power_matches WHERE match_id=1 AND player_id=104").fetchone(), (70,))
        x("UPDATE core.matches SET status='canceled', home_score=NULL, away_score=NULL, updated_at=clock_timestamp() WHERE id=1")
        power.refresh_elo(self.db)
        self.assertIn(2025, worker.due_seasons(self.db, now))
        models.refresh_daily(self.db, 2025, global_models=False)
        self.assertEqual(x("SELECT count(*) FROM agg.player_power_matches WHERE match_id=1").fetchone(), (0,))
        self.assertEqual(x("SELECT count(*) FROM agg.player_match_grades WHERE match_id=1").fetchone(), (0,))
        self.assertNotIn(2025, worker.due_seasons(self.db, now))

    def test_july_withdrawal_refreshes_the_previous_award_year(self):
        from vega import power, scope
        from vega.store import Store

        x = self.db.execute
        Store(self.db).season("2026/2027")
        x("INSERT INTO core.competitions(id,name,kind) VALUES (92,'Other League','league')")
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES (92,92,2026,'2026')")
        for mid, day in ((90001, "2026-07-12"), (90002, "2026-10-12")):
            x("""INSERT INTO core.matches(id,competition_season_id,season_id,match_date,kickoff_at,status,
                      home_team_id,away_team_id,home_score,away_score,source)
                 VALUES (%s,92,2026,%s,%s,'finished',1,2,2,1,'pitchapi')""", (mid, day, day + "T12:00Z"))
            x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,position_id,minutes_played,
                      goals,touches,tackles,recoveries,interceptions,clearances)
                 SELECT 2026,%s,team_id,player_id,position_id,minutes_played,goals,touches,tackles,recoveries,interceptions,clearances
                 FROM core.player_match_stats WHERE season_id=2025 AND match_id=1 AND team_id IN (1,2)""", (mid,))
        power.refresh_elo(self.db)
        power.refresh_players(self.db, 2025)
        self.assertEqual(x("SELECT count(*) FROM agg.player_power_matches WHERE match_id=90001").fetchone(), (22,))
        self.assertFalse(power.previous_year_changed(self.db, 2026))
        x("UPDATE core.matches SET updated_at=clock_timestamp(),status='canceled',home_score=NULL,away_score=NULL WHERE id=90001")
        self.assertTrue(power.previous_year_changed(self.db, 2026))
        models.refresh_daily(self.db, 2026, global_models=False)
        self.assertEqual(x("SELECT count(*) FROM agg.player_power_matches WHERE match_id=90001").fetchone(), (0,))
        self.assertFalse(power.previous_year_changed(self.db, 2026))
        x("UPDATE core.matches SET updated_at=clock_timestamp(),status='finished',home_score=2,away_score=1 WHERE id=90001")
        power.refresh_players(self.db, 2025)
        self.assertEqual(x("SELECT count(*) FROM agg.player_power_matches WHERE match_id=90001").fetchone(), (22,))
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('competition','pitchapi',%s,92)",
          (next(iter(scope.REMOVED)),))
        # A reschedule can cross the award-year boundary before removal.
        x("UPDATE core.matches SET match_date='2026-08-02',kickoff_at='2026-08-02T12:00Z' WHERE id=90001")
        scope.purge(self.db, self.db)
        self.assertIn(2025, power.stale_rankings(self.db))
        power.refresh_players(self.db, 2025)
        self.assertEqual(x("SELECT count(*) FROM agg.player_power_matches WHERE match_id=90001").fetchone(), (0,))


@unittest.skipUnless(DSN and psycopg, "requires disposable local models DB and psycopg")
class LeagueRoundsTest(unittest.TestCase):
    """rounds.refresh pass after pass, as vega_calc runs it, on a league of three clubs whose calendar moves (May 2026).
    A second league, of two clubs, has no round names at all."""

    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_models_test":
            raise RuntimeError("dedicated local models DB required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)
        x = cls.db.execute
        x("INSERT INTO core.seasons(id, label) VALUES (2025, '2025/2026'), (2026, '2026/2027')")
        x("SELECT core.ensure_season_partitions(2026)")
        x("INSERT INTO core.competitions(id, name) VALUES (1, 'League'), (2, 'Other league')")
        x("""INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label, is_current)
             VALUES (1, 1, 2026, '2026', true), (2, 2, 2026, '2026', true)""")
        x("INSERT INTO core.teams(id, name) VALUES (1, 'A'), (2, 'B'), (3, 'C'), (4, 'D'), (5, 'E')")
        x("INSERT INTO core.players(id, name) VALUES (11, 'Player of A')")
        x("INSERT INTO agg.level_runs(id, season_id, settings, version) OVERRIDING SYSTEM VALUE VALUES (1, 2026, '{}', 'x')")
        # The year's player ranking ran after every round here: it never holds a closure open.
        x("""INSERT INTO agg.power_runs(id, kind, method_version, status, season_id, started_at) OVERRIDING SYSTEM VALUE
             VALUES (1, 'players', 'x', 'published', 2025, '2026-12-30'), (2, 'players', 'x', 'published', 2026, '2026-12-30')""")
        x("""INSERT INTO agg.league_levels(competition_id, entry_level, level, teams, links, linked, run_id)
             VALUES (1, 1, 1, 3, 1, true, 1), (2, 1, 1, 2, 1, true, 1)""")

    def setUp(self):
        self.enterContext(self.db.transaction(force_rollback=True))
        self.x = self.db.execute

    def match(self, match, home, away, day, edition=1):
        self.x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, match_date, kickoff_at)
                  VALUES (%s, %s, 2026, 'pitchapi', 'not_started', %s, %s, %s::date, (%s::date + time '20:00') AT TIME ZONE 'UTC')""",
               (match, edition, home, away, day, day))

    def move(self, match, day):
        self.x("UPDATE core.matches SET match_date = %s::date, kickoff_at = (%s::date + time '20:00') AT TIME ZONE 'UTC' WHERE id = %s", (day, day, match))

    def play(self, match, z):
        """The match is over, player 11's ninety minutes of it graded."""
        self.x("UPDATE core.matches SET status = 'finished', home_score = 1, away_score = 0 WHERE id = %s", (match,))
        self.x("""INSERT INTO agg.player_match_grades(season_id, match_id, player_id, award_season, team_id, role, minutes, z, first_z, run_id)
                  VALUES (2026, %s, 11, 2025, 1, 'centre_forward', 90, %s, %s, 1)""", (match, z, z))

    def name_rounds(self, *matches):
        """The source gives each of these matches of the first league its own round."""
        for match in matches:
            self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (%s, 1, %s)", (500 + match, str(match)))
            self.x("UPDATE core.matches SET round_id = %s WHERE id = %s", (500 + match, match))

    def rounds(self, edition=1):
        return dict(self.x("SELECT round_key, status FROM agg.league_rounds WHERE competition_season_id = %s", (edition,)).fetchall())

    def rows(self, where="true"):
        """The stored rows of the rounds, their versions included: equal before and after a pass that writes nothing."""
        return {t: self.x(f"SELECT ctid::text, xmin::text, t.* FROM agg.{t} t WHERE {where} ORDER BY 1").fetchall()
                for t in ("league_rounds", "league_round_matches", "round_teams", "round_season_race")}

    def held(self, at):
        from vega import rounds

        return rounds.open_league_matches(self.db, 2026, now=datetime.fromisoformat(at).replace(tzinfo=timezone.utc))

    def refresh(self, at, **scope):
        from vega import rounds

        self.x("SET LOCAL ROLE vega_calc")
        changed = rounds.refresh(self.db, 2026, datetime.fromisoformat(at).replace(tzinfo=timezone.utc), **scope)
        self.x("RESET ROLE")
        return changed

    def test_a_replacement_with_the_same_home_and_away_clubs_holds_the_round(self):
        from vega import worker

        self.match(1, 1, 2, "2026-05-09")
        self.play(1, 0.5)
        self.name_rounds(1)
        self.match(2, 4, 5, "2026-05-10")
        self.match(3, 4, 5, "2026-05-11")
        self.x("UPDATE core.matches SET status='postponed' WHERE id=2")
        self.refresh("2026-05-10 01:00")
        old = self.rows()
        now = datetime(2026, 5, 10, 8, tzinfo=timezone.utc)
        self.assertEqual(worker.rounds_due(self.db, now), [])
        self.assertEqual(self.refresh("2026-05-10 08:00"), set())
        self.assertEqual(self.rows(), old)
        self.assertEqual(self.rounds(), {"r501": "open"})
        self.x("UPDATE core.matches SET status='canceled' WHERE id=3")
        self.assertEqual(worker.rounds_due(self.db, now), [2026])
        self.assertEqual(self.refresh("2026-05-10 08:00"), {1})
        self.assertEqual(self.rounds(), {"r501": "closed"})

    def test_the_replacement_keeps_the_postponed_slot_ahead_of_other_fixtures(self):
        from vega import worker

        self.match(1, 1, 2, "2026-12-05")
        self.play(1, 0.5)
        self.name_rounds(1)
        self.match(2, 3, 4, "2026-12-06")
        self.x("UPDATE core.matches SET status='postponed' WHERE id=2")
        self.match(4, 3, 4, "2026-12-08")
        for home, away, day in ((3, 5, "2026-12-07"), (4, 3, "2026-12-07"), (4, 3, "2026-12-06")):
            with self.subTest(opponent=(home, away), day=day), self.db.transaction(force_rollback=True):
                self.match(3, home, away, day)
                self.refresh("2026-12-06 01:00")
                before = self.rows()
                # The intervening fixture is stale. The replacement still has 23 hours.
                self.assertEqual(worker.rounds_due(self.db, datetime(2026, 12, 10, 21, tzinfo=timezone.utc)), [])
                self.assertEqual(self.refresh("2026-12-10 21:00"), set())
                self.assertEqual(self.rows(), before)
                self.assertEqual(self.refresh("2026-12-11 21:00"), {1})
                self.assertEqual(self.rounds(), {"r501": "closed"})

    def test_a_replacement_can_hold_only_one_of_two_overlapping_rounds(self):
        from vega import worker

        self.match(1, 1, 2, "2026-12-05")
        self.match(2, 3, 4, "2026-12-06")
        self.x("UPDATE core.matches SET status='postponed' WHERE id=2")
        self.match(3, 4, 3, "2026-12-06")
        self.x("UPDATE core.matches SET kickoff_at='2026-12-06 21:00Z' WHERE id=3")
        self.match(4, 3, 4, "2026-12-07")  # equidistant from the two rounds
        self.match(5, 1, 2, "2026-12-09")
        self.play(1, 0.5)
        self.play(5, 0.5)
        self.name_rounds(1, 5)
        self.refresh("2026-12-09 20:30")
        self.assertEqual(self.rounds(), {"r501": "open", "r505": "open"})
        now = datetime(2026, 12, 10, 8, tzinfo=timezone.utc)
        self.assertEqual(worker.rounds_due(self.db, now), [2026])
        self.assertEqual(self.refresh("2026-12-10 08:00"), {1})
        self.assertEqual(self.rounds(), {"r501": "open", "r505": "closed"})
        self.assertEqual(worker.rounds_due(self.db, now), [])
        self.assertEqual(self.refresh("2026-12-10 21:00"), {1})
        self.assertEqual(self.rounds(), {"r501": "closed", "r505": "closed"})

    def test_closure_waits_for_the_grade_year_of_the_recorded_match_date(self):
        from vega import worker

        self.match(1, 1, 2, "2026-07-31")
        self.play(1, 0.5)
        self.name_rounds(1)
        self.x("UPDATE agg.power_runs SET started_at='2026-07-31 09:00Z' WHERE season_id=2025")
        self.x("UPDATE agg.power_runs SET started_at='2026-08-01 03:00Z' WHERE season_id=2026")
        now = datetime(2026, 8, 1, 10, tzinfo=timezone.utc)
        for zone, kickoff in (("Europe/Paris", "2026-07-31 22:30Z"), ("UTC", "2026-08-01 00:30Z")):
            with self.subTest(zone=zone), self.db.transaction(force_rollback=True):
                self.x("SELECT set_config('TimeZone', %s, true)", (zone,))
                self.x("UPDATE core.matches SET kickoff_at=%s WHERE id=1", (kickoff,))
                self.refresh("2026-08-01 03:00")
                self.assertEqual(worker.rounds_due(self.db, now), [])
                self.assertEqual(self.refresh("2026-08-01 10:00"), set())
                self.assertEqual(self.rounds(), {"r501": "open"})
                self.x("UPDATE agg.power_runs SET started_at='2026-08-01 04:00Z' WHERE season_id=2025")
                self.assertEqual(worker.rounds_due(self.db, now), [2026])
                self.assertEqual(self.refresh("2026-08-01 10:00"), {1})
                self.assertEqual(self.rounds(), {"r501": "closed"})

    def test_round_spanning_august_needs_each_grade_year_through_its_own_final_whistle(self):
        from vega import worker

        now = datetime(2026, 8, 1, 10, tzinfo=timezone.utc)
        self.x("UPDATE agg.power_runs SET started_at='2026-07-31 09:00Z' WHERE season_id=2025")
        self.x("UPDATE agg.power_runs SET started_at='2026-08-01 03:00Z' WHERE season_id=2026")
        for july, august, hour in ((1, 2, "16:00"), (1, 2, "23:30"), (2, 1, "23:30")):
            with self.subTest(july=july, hour=hour), self.db.transaction(force_rollback=True):
                self.match(july, 1, 2, "2026-07-31")
                self.match(august, 3, 4, "2026-08-01")
                self.name_rounds(1)
                self.x("""UPDATE core.matches SET round_id=501, status='finished', home_score=1, away_score=0,
                         kickoff_at=CASE WHEN id=%s THEN %s::timestamptz ELSE '2026-07-31 23:30Z' END""",
                       (july, f"2026-07-31 {hour}Z"))
                self.refresh("2026-08-01 03:00")
                before = self.rows()
                self.assertEqual(worker.rounds_due(self.db, now), [])
                self.assertEqual(self.refresh("2026-08-01 10:00"), set())
                self.assertEqual(self.rows(), before)
                with self.db.transaction(force_rollback=True):
                    # The hard cap still applies when a ranking never catches up.
                    self.assertEqual(self.refresh("2026-08-08 00:00"), {1})
                    self.assertEqual(self.rounds(), {"r501": "closed"})
                self.x("""UPDATE agg.power_runs SET started_at=(SELECT kickoff_at + interval '2 hours'
                          FROM core.matches WHERE id=%s) WHERE season_id=2025""", (july,))
                with self.db.transaction(force_rollback=True):
                    # A late game outside the round's on-time window cannot hold closure.
                    self.move(august, "2026-08-06")
                    self.assertEqual(self.refresh("2026-08-07 08:00"), {1})
                    self.assertEqual(self.rounds(), {"r501": "closed"})
                self.assertEqual(worker.rounds_due(self.db, now), [2026])
                self.assertEqual(self.refresh("2026-08-01 10:00"), {1})
                self.assertEqual(self.rounds(), {"r501": "closed"})
                self.assertEqual(worker.rounds_due(self.db, now), [])

    def test_a_result_moved_from_an_open_round_counts_in_the_projection(self):
        from vega import forecast

        self.x("INSERT INTO core.countries(code) VALUES ('FRA') ON CONFLICT DO NOTHING")
        self.x("UPDATE core.competitions SET country_code='FRA', kind='league' WHERE id=1")
        self.x("INSERT INTO core.teams(id, name) VALUES (6,'F'), (7,'G'), (8,'H')")
        for home in (3, 5, 7):
            self.match(10 + home, home, home + 1, "2026-06-20")
        self.match(1, 1, 2, "2026-05-09")
        self.match(2, 2, 1, "2026-06-20")
        self.play(1, 0.5)
        self.name_rounds(1, 2)
        self.refresh("2026-05-10 01:00")
        self.assertEqual(self.rounds(), {"r501": "open"})
        # A future fixture remains in the old round, but no result.
        self.x("UPDATE core.matches SET round_id = CASE id WHEN 1 THEN 502 ELSE 501 END WHERE id IN (1, 2)")
        self.refresh("2026-05-22 08:00", editions={2})
        self.assertEqual(self.rounds(), {"r501": "open"})
        self.assertEqual(self.refresh("2026-05-22 08:00", editions={1}), {1})
        held = self.held("2026-06-09 08:00")
        table, fixtures = forecast.league_state(self.x(forecast.SEASON, (2026,)).fetchall(), held)[1]
        self.assertEqual((table[1], len(fixtures)), ((3, 1, 0, 1), 4))
        self.assertEqual(self.rounds(), {"r502": "closed"})

    def test_an_old_open_week_left_after_a_date_correction_is_due_once(self):
        from vega import worker

        self.match(1, 1, 2, "2026-05-09")
        self.play(1, 0.5)
        self.refresh("2026-05-10 01:00")
        self.x("CREATE TEMP TABLE stale AS TABLE agg.league_rounds")
        self.move(1, "2026-05-16")
        self.refresh("2026-05-26 03:00")
        published = self.rows("round_key='w2026-05-12'")
        # Persisted by an earlier worker alongside the already published new week.
        self.x("INSERT INTO agg.league_rounds TABLE stale ON CONFLICT DO NOTHING")
        self.x("INSERT INTO agg.league_round_matches VALUES (1, 'w2026-05-05', 1) ON CONFLICT DO NOTHING")
        at = "2026-05-27 03:00"
        now = datetime.fromisoformat(at).replace(tzinfo=timezone.utc)
        self.assertEqual(self.held(at), {1})
        self.assertEqual(worker.rounds_due(self.db, now), [2026])
        self.assertEqual(self.refresh(at), {1})
        self.assertEqual(self.held(at), set())
        self.assertEqual(self.rows("round_key='w2026-05-12'"), published)
        self.assertEqual(worker.rounds_due(self.db, now), [])
        self.assertEqual(self.refresh(at), set())

    def test_withdrawn_match_links_leave_only_the_edition_being_refreshed(self):
        self.match(1, 1, 2, "2026-05-09")
        self.match(2, 4, 5, "2026-05-09", edition=2)
        self.x("UPDATE core.matches SET status='finished', home_score=1, away_score=0")
        self.refresh("2026-05-19 03:00")
        self.x("INSERT INTO agg.league_round_matches VALUES (2, 'w2026-05-05', 1)")
        self.x("DELETE FROM core.matches WHERE id=1")
        links = "SELECT competition_season_id FROM agg.league_round_matches WHERE match_id=1 ORDER BY 1"
        self.refresh("2026-05-20 03:00", editions=set())
        self.assertEqual(self.x(links).fetchall(), [(1,), (2,)])
        for fixture in (False, True):
            with self.subTest(fixture=fixture), self.db.transaction(force_rollback=True):
                if fixture:
                    self.match(3, 1, 3, "2026-06-20")
                self.refresh("2026-05-20 03:00", editions={1})
                self.assertEqual(self.x(links).fetchall(), [(2,)])
                self.assertEqual(self.rounds(), {"w2026-05-05": "closed"})

    def test_a_match_moved_to_another_week_counts_once_in_the_race(self):
        """A week lists its matches when it opens: one rained off, then played three weeks later, stays listed there and is
        listed in the week it is played in. The race counts it once."""
        self.match(1, 1, 2, "2026-05-09")
        self.match(2, 1, 3, "2026-05-10")
        self.match(3, 2, 1, "2026-05-16")
        self.play(1, 0.5)
        self.refresh("2026-05-10 03:00")
        self.move(2, "2026-05-30")
        self.refresh("2026-05-15 03:00")
        self.play(3, 0.5)
        self.refresh("2026-05-20 03:00")
        self.play(2, 3.0)
        self.refresh("2026-06-03 03:00")
        self.assertEqual(self.x("SELECT round_key FROM agg.league_round_matches WHERE match_id = 2 ORDER BY 1").fetchall(),
                         [("w2026-05-05",), ("w2026-05-26",)])
        self.assertEqual(self.x("SELECT round_key, status FROM agg.league_rounds ORDER BY 1").fetchall(),
                         [("w2026-05-05", "closed"), ("w2026-05-12", "closed"), ("w2026-05-26", "closed")])
        # Three matches of 90 minutes: (90 x 0.5 + 90 x 0.5 + 90 x 3) / (270 + PRIOR_MINUTES).
        self.assertEqual(self.x("SELECT round_key, player_id, matches, minutes, z FROM agg.round_season_race").fetchall(),
                         [("w2026-05-26", 11, 3, 270, 0.5)])

    def test_a_match_its_source_withdrew_leaves_the_lists_of_the_rounds(self):
        """A match to come that no source has any more goes from the base (sources/snapshot.py): its line in a round goes with it.
        Without this, a week still open never equals its matches, and each pass writes it again."""
        self.match(1, 1, 2, "2026-05-02")
        self.match(2, 1, 3, "2026-05-03")
        self.match(3, 2, 3, "2026-05-09")
        self.match(4, 1, 2, "2026-05-10")
        self.play(1, 0.5)
        self.x("UPDATE core.matches SET status = 'canceled' WHERE id = 2")
        self.refresh("2026-05-05 03:00")
        self.play(3, 0.5)
        self.refresh("2026-05-10 03:00")
        listed = "SELECT round_key, match_id FROM agg.league_round_matches ORDER BY 1, 2"
        self.assertEqual(self.x(listed).fetchall(), [("w2026-04-28", 1), ("w2026-04-28", 2), ("w2026-05-05", 3), ("w2026-05-05", 4)])
        closed = self.rows("round_key = 'w2026-04-28'")["league_rounds"]
        self.x("DELETE FROM core.matches WHERE id IN (2, 4)")
        self.refresh("2026-05-10 03:10", editions={2})
        self.assertEqual(len(self.x(listed).fetchall()), 4)
        self.refresh("2026-05-10 03:20", editions={1})
        self.assertEqual(self.x(listed).fetchall(), [("w2026-04-28", 1), ("w2026-05-05", 3)])
        self.assertEqual(self.x("SELECT matches FROM agg.league_rounds WHERE round_key = 'w2026-05-05'").fetchone()[0], 1)
        # The week closed before stays as it was published, and the next pass writes nothing.
        self.assertEqual(self.rows("round_key = 'w2026-04-28'")["league_rounds"], closed)
        before = self.rows()
        self.refresh("2026-05-10 03:30")
        self.assertEqual(self.rows(), before)

    def test_a_week_still_open_goes_once_the_rounds_have_names(self):
        """A league whose first results carry no round starts in weeks. Once the source names its rounds, nothing closes a week
        left open: its results waited « to play » in the season projection until the end of the season."""
        self.match(1, 1, 2, "2026-05-02")
        self.match(2, 2, 3, "2026-05-09")
        self.match(3, 3, 1, "2026-05-16")
        self.match(4, 4, 5, "2026-05-09", edition=2)
        self.play(1, 0.5)
        self.refresh("2026-05-05 03:00")
        for match in (2, 4):
            self.x("UPDATE core.matches SET status = 'finished', home_score = 0, away_score = 0 WHERE id = %s", (match,))
        self.refresh("2026-05-10 03:00")
        self.assertEqual(self.rounds(), {"w2026-04-28": "closed", "w2026-05-05": "open"})
        self.assertEqual(self.held("2026-05-10 03:00"), {2, 4})
        published = self.rows("round_key = 'w2026-04-28'")
        self.name_rounds(1, 2, 3)
        # A pass over other editions leaves this one's week, and the other league, still cut into weeks, keeps its own.
        self.refresh("2026-05-10 03:10", editions={2})
        self.assertEqual(self.rounds(), {"w2026-04-28": "closed", "w2026-05-05": "open"})
        self.refresh("2026-05-10 03:20", editions={1})
        self.assertEqual(self.rounds(), {"w2026-04-28": "closed", "r501": "closed", "r502": "open"})
        self.assertEqual(self.rounds(edition=2), {"w2026-05-05": "open"})
        # Its match waits for its own round now, no longer for the week.
        self.assertEqual(self.x("SELECT round_key FROM agg.league_round_matches WHERE match_id = 2").fetchall(), [("r502",)])
        self.assertEqual(self.held("2026-05-10 03:20"), {2, 4})
        self.refresh("2026-05-10 12:00")
        self.assertEqual(self.rounds(), {"w2026-04-28": "closed", "r501": "closed", "r502": "closed"})
        self.assertEqual(self.held("2026-05-10 12:00"), set())
        # The week closed before the names came stays as it was published, and a pass with nothing to clean writes nothing.
        self.assertEqual(self.rows("round_key = 'w2026-04-28'"), published)
        before = self.rows()
        self.assertEqual(self.refresh("2026-05-11 03:00"), set())
        self.assertEqual(self.rows(), before)

    def test_a_match_of_a_closed_week_counts_once_after_the_rounds_have_names(self):
        """The weeks closed before the names came keep their matches, which their named rounds list too."""
        for match, day, after in ((1, "2026-05-02", "2026-05-05 03:00"), (2, "2026-05-09", "2026-05-12 03:00"), (3, "2026-05-16", "2026-05-19 03:00")):
            self.match(match, 1, 2, day)
            self.play(match, match)
            self.refresh(after)
        self.match(4, 1, 2, "2026-05-23")
        self.play(4, 4)
        self.name_rounds(1, 2, 3, 4)
        self.refresh("2026-05-26 03:00")
        self.assertEqual(self.x("SELECT count(*), count(DISTINCT match_id) FROM agg.league_round_matches").fetchone(), (7, 4))
        matches, minutes, z = self.x("SELECT matches, minutes, z FROM agg.round_season_race WHERE round_key = 'r504'").fetchone()
        self.assertEqual((matches, minutes), (4, 360))
        self.assertAlmostEqual(z, 90 * (1 + 2 + 3 + 4) / (360 + 450), places=6)


@unittest.skipUnless(DSN and psycopg, "requires disposable local models DB and psycopg")
class RoundWithoutDataTest(unittest.TestCase):
    """A closed round whose grades went after its closure: the source had not followed its matches (FAILURE_MODES.md §100).
    One league of two clubs, a round of five matches; each match has eleven players of its own, all with the same grade."""

    ELEVEN = ("goalkeeper", "full_back", "centre_back", "centre_back", "full_back", "central_midfielder", "defensive_midfielder",
              "central_midfielder", "winger", "centre_forward", "winger")
    AFTER = datetime(2026, 5, 12, 3, tzinfo=timezone.utc)

    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_models_test":
            raise RuntimeError("dedicated local models DB required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)
        x = cls.db.execute
        x("INSERT INTO core.seasons(id, label) VALUES (2025, '2025/2026'), (2026, '2026/2027')")
        x("SELECT core.ensure_season_partitions(2026)")
        x("INSERT INTO core.competitions(id, name) VALUES (1, 'League'), (2, 'Other league')")
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id, is_current) VALUES (1, 1, 2026, true), (2, 2, 2026, true)")
        x("INSERT INTO core.teams(id, name) VALUES (1, 'A'), (2, 'B')")
        x("INSERT INTO core.players(id, name) SELECT i, 'Player ' || i FROM generate_series(100, 2099) i")
        x("INSERT INTO agg.level_runs(id, season_id, settings, version) OVERRIDING SYSTEM VALUE VALUES (1, 2026, '{}', 'x')")
        x("""INSERT INTO agg.power_runs(id, kind, method_version, status, season_id, started_at) OVERRIDING SYSTEM VALUE
             VALUES (1, 'players', 'x', 'published', 2025, '2026-12-30'), (2, 'players', 'x', 'published', 2026, '2026-12-30')""")
        x("""INSERT INTO agg.league_levels(competition_id, entry_level, level, teams, links, linked, run_id)
             VALUES (1, 1, 1, 2, 1, true, 1), (2, 1, 1, 2, 1, true, 1)""")

    def setUp(self):
        self.enterContext(self.db.transaction(force_rollback=True))
        self.x = self.db.execute

    # The league ---------------------------------------------------------------------------------------------------------------

    def match(self, match, day, *, round_id=None, edition=1, status="finished"):
        self.x("""INSERT INTO core.matches(id, competition_season_id, season_id, round_id, source, status, home_team_id, away_team_id,
                                           home_score, away_score, match_date, kickoff_at)
                  VALUES (%s, %s, 2026, %s, 'pitchapi', %s, 1, 2, 1, 0, %s::date, (%s::date + time '15:00') AT TIME ZONE 'UTC')""",
               (match, edition, round_id, status, day, day))

    def grade(self, *matches, z=1.0, players=None):
        """Eleven players of the home side graded in each of these matches: its own (match 3: 300 to 310), or `players` from one id."""
        for match in matches:
            first = 100 * match if players is None else players
            for i, role in enumerate(self.ELEVEN):
                self.x("""INSERT INTO agg.player_match_grades(season_id, match_id, player_id, award_season, team_id, role, minutes, z, first_z, run_id)
                          VALUES (2026, %s, %s, 2025, 1, %s, 90, %s, %s, 1)""", (match, first + i, role, z, z))

    def ungrade(self, *matches):
        """What the players' run does of a match the source did not follow (power.write_match_grades)."""
        self.x("DELETE FROM agg.player_match_grades WHERE match_id = ANY(%s)", (list(matches),))

    def close_round(self, *, edition=1, first=1, week=False):
        """A round of five matches, all graded, closed with its team: match 5's eleven, the best grades. Or a week, without a name."""
        named = None if week else 500 + edition
        if named:
            self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (%s, %s, '8')", (named, edition))
        for i in range(5):
            self.match(first + i, "2026-05-09", round_id=named, edition=edition)
            self.grade(first + i, z=1.0 + i / 10)
        self.assertEqual(self.refresh(), {edition})
        # The base's clock closed it; the league's own calendar is May 2026.
        self.x("UPDATE agg.league_rounds SET closed_at = %s WHERE competition_season_id = %s", (self.AFTER, edition))
        self.assertEqual(self.team(edition), self.eleven(first + 4))

    def refresh(self, now=None, **scope):
        from vega import rounds

        self.x("SET LOCAL ROLE vega_calc")
        changed = rounds.refresh(self.db, 2026, now or self.AFTER, **scope)
        self.x("RESET ROLE")
        return changed

    @staticmethod
    def eleven(match):
        return {(match, 100 * match + i) for i in range(11)}

    def team(self, edition=1):
        return set(self.x("SELECT match_id, player_id FROM agg.round_teams WHERE competition_season_id = %s", (edition,)).fetchall())

    def race_of(self, key):
        """A round's race: (player, matches, minutes, z), best first."""
        return self.x("""SELECT player_id, matches, minutes, round(z::numeric, 3)::float8 FROM agg.round_season_race
                         WHERE round_key = %s ORDER BY rank""", (key,)).fetchall()

    def stored(self, *tables):
        """The stored rows with their versions: equal before and after a pass that writes nothing."""
        return {t: self.x(f"SELECT ctid::text, xmin::text, t.* FROM agg.{t} t ORDER BY 1").fetchall()
                for t in tables or ("league_rounds", "league_round_matches", "round_teams", "round_season_race")}

    # The team -----------------------------------------------------------------------------------------------------------------

    def test_a_team_built_on_matches_without_data_goes(self):
        """100a. German 3. Liga, matchdays 8 to 18: ten matches of ten without a grade, eleven players graded on goals alone."""
        self.close_round()
        before = self.stored("league_rounds", "league_round_matches")
        self.ungrade(1, 2, 3, 4, 5)
        # The round is closed as before: its projection has nothing new to take in.
        self.assertEqual(self.refresh(), set())
        self.assertEqual(self.team(), set())
        self.assertEqual(self.x("SELECT count(*) FROM api.round_teams").fetchone(), (0,))
        self.assertEqual(self.stored("league_rounds", "league_round_matches"), before)
        # And the next pass writes nothing.
        after = self.stored()
        self.assertEqual(self.refresh(), set())
        self.assertEqual(self.stored(), after)

    def test_a_team_whose_players_are_all_graded_stays(self):
        """100b. Brazilian Serie B, matchdays 33 and 37: seven matches graded of ten, the eleven all from those seven."""
        self.close_round()
        before = self.stored()
        self.ungrade(1, 2)
        self.refresh()
        self.assertEqual(self.stored(), before)

    def test_a_team_stays_while_four_matches_in_five_are_graded(self):
        """100c. The share a team is published with keeps it too, whoever played in the fifth match. Three in four do not."""
        self.close_round()
        before = self.stored()
        self.ungrade(5)
        self.refresh()
        self.assertEqual(self.stored(), before)
        self.x("UPDATE core.matches SET status = 'canceled' WHERE id = 1")
        for by in (self.deploy, self.refresh):
            with self.subTest(by=by.__name__), self.db.transaction(force_rollback=True):
                by()
                self.assertEqual(self.team(), set())

    def test_a_match_played_after_the_closure_does_not_count(self):
        """100d. A postponed match played later joins its round without a grade: the team never stood on it."""
        self.close_round()
        self.ungrade(5)
        self.match(6, "2026-06-10", round_id=501)
        self.assertEqual(self.refresh(datetime(2026, 6, 11, 3, tzinfo=timezone.utc)), {1})
        self.assertEqual(self.x("SELECT status, played FROM agg.league_rounds").fetchone(), ("amended", 6))
        self.assertEqual(self.team(), self.eleven(5))
        self.deploy()
        self.assertEqual(self.team(), self.eleven(5))

    def test_a_match_called_off_does_not_count(self):
        """100n. Four graded matches of the five that were played: the sixth never was."""
        self.close_round()
        self.ungrade(5)
        self.match(6, "2026-05-09", round_id=501, status="canceled")
        self.x("INSERT INTO agg.league_round_matches(competition_season_id, round_key, match_id) VALUES (1, 'r501', 6)")
        for by in (self.deploy, self.refresh):
            by()
            self.assertEqual(self.team(), self.eleven(5))

    def test_a_match_known_by_its_date_alone_counts(self):
        """100o. Two matches without an hour, played and not graded, the eleven's own among them: three of five, not three of three."""
        self.close_round()
        self.ungrade(4, 5)
        self.x("UPDATE core.matches SET kickoff_at = NULL WHERE id IN (4, 5)")
        for by in (self.deploy, self.refresh):
            with self.subTest(by=by.__name__), self.db.transaction(force_rollback=True):
                by()
                self.assertEqual(self.team(), set())

    def test_a_pass_over_other_leagues_leaves_the_team(self):
        """100e. A region's pass reads its own leagues only: the same week of two leagues, which has one name in both."""
        self.close_round(week=True)
        self.close_round(edition=2, first=11, week=True)
        self.assertEqual(self.x("SELECT count(DISTINCT round_key) FROM agg.league_rounds").fetchone(), (1,))
        self.ungrade(1, 2, 3, 4, 5, 11, 12, 13, 14, 15)
        first = [row for row in self.stored("round_teams")["round_teams"] if row[2] == 1]
        self.refresh(editions={2})
        self.assertEqual(self.stored("round_teams")["round_teams"], first)
        self.assertEqual(len(first), 11)
        # Nor does the next one take the other league's race, not dated, for its own.
        self.x("""INSERT INTO agg.round_season_race(competition_season_id, round_key, rank, player_id, team_id, z, matches, minutes, cutoff_at)
                  SELECT competition_season_id, round_key, 1, 100, 1, 1, 3, 270, CASE competition_season_id WHEN 2 THEN clock_timestamp() END
                  FROM agg.league_rounds""")
        after = self.stored()
        self.refresh(editions={2})
        self.assertEqual(self.stored(), after)
        self.refresh(editions={1})
        self.assertEqual((self.team(1), self.team(2)), (set(), set()))

    def test_a_pass_over_another_season_leaves_the_round(self):
        """100p. Its matches are graded again, but the pass reads the other season's grades: it would make no team of them."""
        from vega import rounds

        self.close_round()
        self.ungrade(1, 2, 3, 4, 5)
        self.refresh()
        self.grade(1, 2, 3, 4, 5)
        before = self.stored("round_teams", "withdrawn_round_teams")
        rounds.refresh(self.db, 2025, self.AFTER)
        self.assertEqual(self.stored("round_teams", "withdrawn_round_teams"), before)
        self.refresh()
        self.assertEqual(len(self.team()), 11)

    def test_a_pass_cut_short_leaves_the_round_as_it_was(self):
        """100q. The team, its race and the mark change together or not at all."""
        from unittest.mock import patch
        from vega import rounds

        self.close_round()
        self.ungrade(1, 2, 3, 4, 5)
        before = self.stored("round_teams", "withdrawn_round_teams")
        with patch.object(rounds, "publish", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            rounds.refresh(self.db, 2026, self.AFTER)
        self.assertEqual(self.stored("round_teams", "withdrawn_round_teams"), before)

    # The team again -----------------------------------------------------------------------------------------------------------

    def test_the_team_comes_back_with_the_data(self):
        """100f. The source answers at last: four matches in five make a team, from their own grades, then it is frozen."""
        self.close_round()
        self.ungrade(1, 2, 3, 4, 5)
        self.refresh()
        self.grade(1, z=2.0)
        self.grade(2, 3, z=1.0)
        self.refresh()
        self.assertEqual(self.team(), set())
        self.grade(4, z=0.5)
        self.assertEqual(self.refresh(), set())
        self.assertEqual(self.team(), self.eleven(1))
        published = self.stored()
        self.x("UPDATE agg.player_match_grades SET z = 3 WHERE match_id = 4")
        self.grade(5, z=4.0)
        self.assertEqual(self.refresh(), set())
        self.assertEqual(self.stored(), published)

    def test_a_grade_that_moves_during_the_pass(self):
        """100r. A match gets its grades between the count and the publication, or loses them: the mark follows what was published,
        and no later pass stops on it."""
        from unittest.mock import patch
        from vega import rounds

        def refresh_while(change):
            publish = rounds.publish
            with patch.object(rounds, "publish", side_effect=lambda *a: (change(), publish(*a))[1]):
                self.refresh()

        marks = lambda: self.x("SELECT count(*) FROM agg.withdrawn_round_teams").fetchone()[0]
        self.close_round()
        self.ungrade(4, 5)
        refresh_while(lambda: self.grade(4))
        self.assertEqual((self.team(), marks()), (self.eleven(3), 0))
        self.ungrade(3)
        self.refresh()
        self.assertEqual((self.team(), marks()), (set(), 1))
        self.grade(3)
        refresh_while(lambda: self.ungrade(3))
        self.assertEqual((self.team(), marks()), (set(), 1))
        self.grade(3, 5)
        self.refresh()
        self.assertEqual((len(self.team()), marks()), (11, 0))

    def test_the_night_starts_for_a_team_to_take_away_or_give_back(self):
        """100s, 100t. Four matches in five graded again without a goalkeeper make no eleven: nothing is written until he is there.
        And the night's task, asked for every five minutes, starts for these rounds alone, in their region, until they are done."""
        from unittest.mock import patch
        from vega import worker

        def due(editions=(1, 2)):
            with patch.object(worker, "_active_season_editions", return_value=set(editions)):
                return worker.rounds_due(self.db, self.AFTER, schedule_windows=True)

        self.close_round()
        self.close_round(edition=2, first=11)
        self.assertEqual(due(), [])
        self.ungrade(1, 2, 3, 4, 5)
        self.assertEqual((due(), due({1}), due({2})), ([2026], [2026], []))
        self.refresh()
        self.assertEqual(due(), [])
        self.grade(1, 2, 3, 4)
        self.x("DELETE FROM agg.player_match_grades WHERE match_id < 5 AND role = 'goalkeeper'")
        self.assertEqual(due(), [])
        tables = ("round_teams", "round_season_race", "withdrawn_round_teams")
        before = self.stored(*tables)
        self.refresh()
        self.assertEqual(self.stored(*tables), before)
        self.grade(5, z=2.0)
        self.assertEqual(due(), [2026])
        self.refresh()
        self.assertEqual((due(), self.team()), ([], self.eleven(5)))

    def test_a_round_that_never_had_a_team_gets_none_later(self):
        """100g. Too few grades at its closure, all of them since: only a round whose team was taken away is built again."""
        self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (501, 1, '8')")
        for match in range(1, 6):
            self.match(match, "2026-05-09", round_id=501)
        self.grade(1)
        self.assertEqual(self.refresh(), {1})
        self.assertEqual(self.team(), set())
        before = self.stored()
        self.grade(2, 3, 4, 5)
        self.refresh()
        self.assertEqual(self.stored(), before)

    # At the Deploy --------------------------------------------------------------------------------------------------------------

    def deploy(self):
        """Migration 309 on a base that has not had it."""
        self.x("DROP TABLE agg.withdrawn_round_teams")
        self.x((ROOT / "sql/309_withdrawn_round_teams.sql").read_text())

    def test_data_back_the_day_of_the_deploy_replaces_the_false_team(self):
        """100k. The night grades the matches before it reads the rounds: without the Deploy's own pass, the rule would find five
        matches graded of five and keep the eleven made without data."""
        self.close_round()
        self.ungrade(1, 2, 3, 4, 5)
        self.deploy()
        self.assertEqual(self.team(), set())
        self.grade(1, 2, 3, 4, z=0.5)
        self.grade(5, z=0.1)
        self.assertEqual(self.refresh(), set())
        self.assertEqual({match for match, _ in self.team()}, {1})
        self.assertEqual(self.x("SELECT count(*) FROM agg.withdrawn_round_teams").fetchone(), (0,))

    def _withdrawn_race(self):
        self.season(graded=3, total=3)
        self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (504, 1, '4')")
        self.match(4, "2026-01-29", round_id=504)
        self.grade(4, z=-3.0, players=100)
        self.refresh()
        self.ungrade(4)

    def test_the_night_makes_the_race_the_deploy_left(self):
        """100l. The migration takes the team only; the race it left is made again by the next pass, once."""
        self._withdrawn_race()
        # A race made before migration 225 has no date.
        for made in ("now() - interval '1 day'", "NULL"):
            with self.subTest(made=made), self.db.transaction(force_rollback=True):
                self.x(f"UPDATE agg.round_season_race SET cutoff_at = {made}")
                self.deploy()
                self.assertEqual({row[1:] for row in self.race_of("r504")}, {(4, 360, 0.0)})
                self.refresh()
                self.assertEqual({row[1:] for row in self.race_of("r504")}, {(3, 270, 0.375)})
                after = self.stored()
                self.refresh()
                self.assertEqual(self.stored(), after)

    def test_withdrawn_race_dispatch_does_not_depend_on_the_league_or_a_recent_kickoff(self):
        from types import SimpleNamespace
        from vega import worker

        self._withdrawn_race()
        self.x("UPDATE agg.round_season_race SET cutoff_at=NULL")
        self.deploy()
        self.x("INSERT INTO core.countries(code) VALUES ('BRA') ON CONFLICT DO NOTHING")
        self.x("UPDATE core.competitions SET country_code='BRA'")

        for recent in (True, False):
            with self.subTest(recent=recent), self.db.transaction(force_rollback=True):
                now = datetime(2026, 2, 1 if recent else 21, 6, tzinfo=timezone.utc)
                if recent:
                    # No eligible fixture left in the region after a reclassification.
                    self.x("DELETE FROM agg.league_levels WHERE competition_id=1")
                else:
                    # The catch-up may repair the old race, but cannot close another
                    # round beyond the normal 21-day window, even in this edition.
                    self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (505,1,'5')")
                    self.match(5, "2026-01-30", round_id=505)
                self.x("SET LOCAL ROLE vega_calc")
                before = self.stored()
                self.assertEqual(worker.rounds_due(self.db, now.replace(hour=2), schedule_windows=True), [])
                self.assertEqual(worker.rounds_due(self.db, now, blocked=lambda key: key == "rounds 2026"), [])
                self.assertEqual(worker.rounds_due(self.db, now, schedule_windows=True), [2026])
                self.assertEqual(worker.rounds_due(self.db, now), [2026])
                self.assertEqual(self.stored(), before)

                # Run just the real regional selection and round calculation.
                def step(name, now, run, **kwargs):
                    if name[0] in ("live seasons", "rounds"):
                        return True, run()
                    return False, None

                night = SimpleNamespace(calc_conn=self.db, schedule_windows=True, clock=lambda: now, _daily_step=step)
                worker.Worker.daily(night)
                self.assertEqual({row[1:] for row in self.race_of("r504")}, {(3, 270, 0.375)})
                self.assertEqual(self.stored("league_rounds")["league_rounds"], before["league_rounds"])
                self.assertEqual(worker.rounds_due(self.db, now, schedule_windows=True), [])
                self.assertEqual(worker.rounds_due(self.db, now), [])
                after = self.stored()
                worker.Worker.daily(night)
                self.assertEqual(self.stored(), after)

    def test_a_dormant_team_that_lost_its_grades_still_needs_withdrawal(self):
        from vega import rounds, worker

        self.close_round()
        self.ungrade(1, 2, 3, 4, 5)
        now = self.AFTER + timedelta(days=30)
        self.assertEqual(worker.rounds_due(self.db, now), [2026])
        self.assertEqual(len(self.team()), 11)
        _, options = worker._round_jobs(self.db, now, None)[0]
        self.assertEqual(options, {"editions": {1}, "repair_only": True})

        rounds.refresh(self.db, 2026, now, **options)
        self.assertEqual(self.team(), set())
        self.assertEqual(worker.rounds_due(self.db, now), [])
        self.grade(1, 2, 3, 4, 5)
        self.assertEqual(worker.rounds_due(self.db, now), [2026])
        rounds.refresh(self.db, 2026, now, **options)
        self.assertEqual(len(self.team()), 11)
        self.assertEqual(worker.rounds_due(self.db, now), [])

    def test_the_deploy_and_the_night_take_the_same_teams(self):
        """100m. One rule written twice: each of the 32 ways to leave matches without a grade, once by the Deploy, once by the night.
        The team goes with two matches or more, its own among them."""
        self.close_round()
        for without in range(32):
            matches = [m for m in range(1, 6) if without >> (m - 1) & 1]
            for by in (self.deploy, self.refresh):
                with self.subTest(matches=matches, by=by.__name__), self.db.transaction(force_rollback=True):
                    self.ungrade(*matches)
                    by()
                    self.assertEqual(self.team(), set() if len(matches) > 1 and 5 in matches else self.eleven(5))

    def test_the_nightly_question_looks_at_the_rounds_in_doubt_only(self):
        """backend/AGENTS.md, a new query: a season of 400 rounds of ten matches, eleven of them without data. No temporary file, and of
        the 4,000 matches the 110 in doubt are read."""
        from vega import rounds

        for statement in (
            "SET LOCAL session_replication_role = replica",
            """INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, match_date, kickoff_at)
               SELECT 10000 + n, 1, 2026, 'pitchapi', 'finished', 1, 2, '2026-05-09', '2026-05-09Z' FROM generate_series(1, 4000) n""",
            """INSERT INTO agg.league_rounds(competition_season_id, round_key, season_id, label, window_start, window_end, matches, played, excused,
                                             last_match_at, status, closed_at)
               SELECT 1, 'r' || r, 2026, r, '2026-05-09Z', '2026-05-09Z', 10, 10, 0, '2026-05-09Z', 'closed', '2026-05-12Z' FROM generate_series(1, 400) r""",
            """INSERT INTO agg.league_round_matches(competition_season_id, round_key, match_id)
               SELECT 1, 'r' || 1 + (n - 1) / 10, 10000 + n FROM generate_series(1, 4000) n""",
            """INSERT INTO agg.round_teams(competition_season_id, round_key, slot, line, slot_role, formation, player_id, team_id, match_id, season_id, role, minutes, z)
               SELECT 1, 'r' || r, s, 0, 'CF', '4-3-3', 100 + s, 1, 10001 + 10 * (r - 1) + s % 10, 2026, 'winger', 90, 1
               FROM generate_series(1, 400) r, generate_series(0, 10) s""",
            """INSERT INTO agg.player_match_grades(season_id, match_id, player_id, award_season, team_id, role, minutes, z, first_z, run_id)
               SELECT 2026, 10000 + n, 100 + p, 2025, 1, 'winger', 90, 1, 1, 1 FROM generate_series(111, 4000) n, generate_series(1, 5) p""",
            "ANALYZE core.matches", "ANALYZE agg.league_rounds", "ANALYZE agg.league_round_matches", "ANALYZE agg.round_teams",
            "ANALYZE agg.player_match_grades",
        ):
            self.x(statement)
        plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + rounds.IN_DOUBT, {"season": 2026, "editions": None}).fetchone()[0][0]["Plan"]
        self.assertEqual((plan["Actual Rows"], plan["Temp Written Blocks"]), (11, 0))
        nodes = [plan]
        for node in nodes:
            nodes += node.get("Plans", [])
        self.assertEqual(sum(n["Actual Rows"] * n["Actual Loops"] for n in nodes if n.get("Relation Name") == "matches"), 110)

        # Dispatch checks archived elevens without loading the grade table.
        from vega import worker

        for live, expected in (([], 1), ([2026], 0)):
            plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + worker._DORMANT_ROUNDS,
                          {"live": live}).fetchone()[0][0]["Plan"]
            self.assertEqual((plan["Actual Rows"], plan["Temp Written Blocks"]), (expected, 0))
            nodes = [plan]
            for node in nodes:
                nodes += node.get("Plans", [])
            probes = [n for n in nodes if n.get("Relation Name") == "player_match_grades"]
            self.assertLessEqual(sum(n["Actual Loops"] for n in probes), expected * 4400)
            for probe in probes:
                self.assertLessEqual(probe["Actual Rows"], 1)
                self.assertEqual(probe.get("Rows Removed by Filter", 0), 0)

    # The race -----------------------------------------------------------------------------------------------------------------

    def season(self, graded, total):
        """`total` earlier matches of club A in rounds already closed, the first `graded` with the same eleven players (ids from 100)."""
        for match in range(1, total + 1):
            day = (datetime(2026, 1, 1) + timedelta(days=7 * match)).date().isoformat()
            self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (%s, 1, %s)", (500 + match, str(match)))
            self.match(match, day, round_id=500 + match)
            if match <= graded:
                self.grade(match, players=100)

    def test_a_canceled_result_with_grades_cannot_qualify_a_player_for_a_new_race(self):
        self.season(graded=3, total=3)
        self.refresh()
        published = self.race_of("r503")
        self.assertEqual(len(published), 11)
        self.x("UPDATE core.matches SET status='canceled', home_score=NULL, away_score=NULL WHERE id=2")
        self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (504, 1, '4')")
        self.match(4, "2026-01-29", round_id=504)
        self.grade(4, players=100)
        self.x("UPDATE agg.player_match_grades SET player_id=200 WHERE match_id=4 AND player_id=100")
        self.refresh()
        self.assertEqual(self.race_of("r503"), published)
        self.assertEqual([row[:3] for row in self.race_of("r504")], [(p, 3, 270) for p in range(101, 111)])

    def test_a_late_result_counts_from_the_next_closure_even_after_restoring_grades(self):
        from vega import rounds

        self.season(graded=4, total=4)
        self.refresh()
        self.x("UPDATE agg.league_rounds SET closed_at='2026-02-02 12:00Z' WHERE round_key='r504'")
        self.match(5, "2026-06-08", round_id=504)
        self.grade(5, players=100)
        june = datetime(2026, 6, 11, 12, tzinfo=timezone.utc)
        self.assertEqual(self.refresh(june), {1})
        self.assertEqual(self.race_of("r504")[0][:3], (100, 4, 360))
        self.ungrade(4)
        self.refresh(june)
        self.assertEqual(self.race_of("r504")[0][:3], (100, 3, 270))
        self.grade(4, players=100)
        self.refresh(june)
        self.assertEqual(self.race_of("r504")[0][:3], (100, 4, 360))
        self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (505, 1, '5')")
        self.match(6, "2026-06-10", round_id=505)
        self.grade(6, players=100)
        self.refresh(june)
        self.assertEqual(self.race_of("r505")[0][:3], (100, 6, 540))
        plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + rounds.CLOSED_MATCHES, (1, "r504")).fetchone()[0][0]["Plan"]
        self.assertEqual((plan["Actual Rows"], plan["Temp Written Blocks"]), (4, 0))
        published = self.stored()
        self.refresh(june)
        self.assertEqual(self.stored(), published)

    def test_the_race_goes_on_when_the_source_stops_following_the_league(self):
        """100h. A club's possible minutes are those of its graded matches: nobody has a minute in the others. With them, a
        player of every followed match fell under half after 7 matches of 15, and the ranking emptied."""
        self.season(graded=3, total=8)
        self.refresh()
        self.assertEqual([row[:3] for row in self.race_of("r508")], [(player, 3, 270) for player in range(100, 111)])

    def test_the_race_still_asks_for_half_of_the_graded_minutes(self):
        """100i. The rule itself does not move: three matches are not half of the eight followed of club A, they are of the three of
        club B. A grade without a club counts for none."""
        self.season(graded=8, total=8)
        for player, team, matches in ((200, 1, 3), (201, 2, 3), (202, None, 8)):
            self.x("""INSERT INTO agg.player_match_grades(season_id, match_id, player_id, award_season, team_id, role, minutes, z, first_z, run_id)
                      SELECT 2026, match, %s, 2025, %s, 'winger', 90, 9, 9, 1 FROM generate_series(1, %s) match""", (player, team, matches))
        self.refresh()
        self.assertEqual({player for player, *_ in self.race_of("r508")}, {201, *range(100, 111)})

    def test_the_race_of_a_round_without_data_is_made_again(self):
        """100j. The ranking beside the team counted the same false grades: it is made again from the grades that remain."""
        self.season(graded=3, total=3)
        self.grade(4, 5, z=-3.0, players=100)
        for match in (4, 5):
            self.x("INSERT INTO core.rounds(id, competition_season_id, name) VALUES (%s, 1, %s)", (500 + match, str(match)))
            self.match(match, (datetime(2026, 1, 1) + timedelta(days=7 * match)).date().isoformat(), round_id=500 + match)
        self.refresh()
        # 90 x (1 + 1 + 1 - 3 - 3) / (450 + PRIOR_MINUTES), then 90 x 3 / (270 + PRIOR_MINUTES).
        self.assertEqual({row[1:] for row in self.race_of("r505")}, {(5, 450, -0.3)})
        kept = lambda: [row for rows in self.stored("round_teams", "round_season_race").values() for row in rows if row[3] <= "r503"]
        published = kept()
        self.ungrade(4, 5)
        self.refresh()
        for key in ("r504", "r505"):
            self.assertEqual({row[1:] for row in self.race_of(key)}, {(3, 270, 0.375)})
        # The rounds whose team stands keep it, and the race they published.
        self.assertEqual(kept(), published)
        self.assertEqual(len(published), 3 * 11 + 11)
        after = self.stored()
        self.refresh()
        self.assertEqual(self.stored(), after)
        # The data comes back for one, then for the other: each has its team again with its own.
        for match, rounds_with_a_team in ((4, 4), (5, 5)):
            self.grade(match, players=100)
            self.refresh()
            self.assertEqual(self.x("SELECT count(DISTINCT round_key) FROM agg.round_teams").fetchone(), (rounds_with_a_team,))
        self.assertEqual({row[1:] for row in self.race_of("r505")}, {(5, 450, 0.5)})


if __name__ == "__main__":
    unittest.main()
