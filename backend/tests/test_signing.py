"""« S'il signe là » (vega/signing.py, docs/FAILURE_MODES_SIGNING.md). The pairs of fixtures/signing_pairs.json are those
backend/api/test/signing.test.mjs checks on the API's copy of the formulas; its players, clubs and coefficients are invented.
The second class runs the whole calculation on a small invented football: three leagues, five seasons."""

from datetime import date, timedelta
import json
import os
from pathlib import Path
import random
import sys
import unittest
from unittest import mock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from prerequisites import required  # noqa: E402
from vega import signing  # noqa: E402

try:
    import psycopg
except ImportError:
    psycopg = None
DSN = os.environ.get("VEGA_V2_SIGNING_TEST_DSN")
PAIRS = json.loads((Path(__file__).parent / "fixtures/signing_pairs.json").read_text())


def arrival(window, y, x=0.0, five=True, fee=None):
    """An arrival whose only telling feature is the first."""
    over = signing.shift(window, 2 if window.month == 7 else 1)
    return {"x": [x, *[0.0] * (len(signing.FEATURES) - 1)], "y": y, "share": 0.8 if y else 0.2, "fee": fee, "loan": False,
            "window": window, "over": over, "five": five}


class Formulas(unittest.TestCase):
    def test_the_pairs_shared_with_the_api(self):
        model = PAIRS["model"]
        self.assertEqual(model["features"], list(signing.FEATURES))
        for pair in PAIRS["pairs"]:
            player, club, winter = PAIRS["players"][pair["player"]], PAIRS["clubs"][pair["club"]], pair["winter"]
            with self.subTest(player=pair["player"], club=pair["club"], winter=winter):
                got = signing.vector(player, club, winter)
                self.assertEqual(len(got), len(signing.FEATURES))
                for a, b in zip(got, pair["vector"]):
                    self.assertAlmostEqual(a, b, places=9)
                for fee, chance in pair["chances"].items():
                    self.assertAlmostEqual(signing.chance(model, player, club, winter, float(fee)), chance, places=9)
                for s, expected in enumerate(pair["stats"]):
                    got = signing.translate(model, player, club, s, winter)
                    self.assertEqual(got is None, expected is None, signing.STATS[s])
                    for a, b in zip(got or (), expected or ()):
                        self.assertAlmostEqual(a, b, places=9)

    def test_the_windows_and_what_lies_between_them(self):
        self.assertEqual(signing.windows(date(2022, 7, 1), date(2024, 1, 1)), [date(2022, 7, 1), date(2023, 1, 1), date(2023, 7, 1), date(2024, 1, 1)])
        self.assertEqual([signing.shift(date(2024, 1, 1), n) for n in (-3, -1, 0, 1, 2)],
                         [date(2022, 7, 1), date(2023, 7, 1), date(2024, 1, 1), date(2024, 7, 1), date(2025, 1, 1)])
        self.assertEqual([m for m in range(1, 13) if signing.is_winter(date(2026, m, 15))], [1, 9, 10, 11, 12])

    def test_a_price_counts_more_above_fifteen_millions_and_a_loan_has_none(self):
        self.assertEqual(signing.fee_terms(0), (1.0, 0.0, 0.0, 0.0))
        self.assertEqual(signing.fee_terms(40, loan=True), (1.0, 1.0, 0.0, 0.0))
        self.assertEqual(signing.fee_terms(15)[3], 0.0)
        self.assertGreater(signing.fee_terms(16)[3], 0.0)

    def test_the_price_moves_the_chances_and_not_their_average(self):
        rng, rows = random.Random(7), []
        for day in signing.windows(date(2022, 7, 1), date(2024, 1, 1)):
            for n in range(400):
                x, fee = rng.gauss(0, 1), rng.choice((0.0, 5.0, 40.0)) if n % 2 else None
                rows.append(arrival(day, rng.random() < signing.sigmoid(x - 0.5 + (fee or 0) / 40), x, fee=fee))
        said = signing.sigmoid(signing.score(signing.fit_chance(rows), rows))
        # The arrivals hold as many regulars as their chances add up to: fitted apart, the price counted twice.
        self.assertAlmostEqual(float(said.mean()), sum(a["y"] for a in rows) / len(rows), places=6)
        dear = [i for i, a in enumerate(rows) if a["fee"] == 40.0]
        self.assertAlmostEqual(float(said[dear].mean()), sum(rows[i]["y"] for i in dear) / len(dear), delta=0.03)

    def test_a_hundred_seasons_hold_exactly_the_chance_above_half(self):
        rng = random.Random(3)
        logits = [rng.gauss(-0.3, 1) for _ in range(800)]
        shares = [min(1.0, max(0.0, rng.random() * 0.7 + 0.3 * signing.sigmoid(z))) for z in logits]
        dots = signing.dots(logits, shares)
        self.assertEqual([int(k) for k in dots], list(range(signing.LEAST, signing.MOST + 1)))
        for chance, row in dots.items():
            self.assertEqual((len(row), sum(v > 50 for v in row)), (100, int(chance)))
            self.assertEqual(row, sorted(row))
            self.assertTrue(0 <= row[0] and row[-1] <= 100)

    def test_a_window_is_forecast_from_the_seasons_over_before_it_alone(self):
        rng, rows = random.Random(5), []
        for day in signing.windows(date(2022, 7, 1), date(2025, 1, 1)):
            for _ in range(60):
                x = rng.gauss(0, 1)
                rows.append(arrival(day, rng.random() < signing.sigmoid(1.5 * x), x))
        with mock.patch.object(signing, "MIN_FIT", 100):
            signing.judge(rows)
            said = {id(a): a["said"] for a in rows}
            # The first two windows have nothing over before them.
            self.assertEqual({a["window"] for a in rows if a["said"] is None}, {date(2022, 7, 1), date(2023, 1, 1)})
            # Turning the answers of a window round changes neither its own forecasts nor the next window's: its season is not over.
            last = date(2024, 7, 1)
            for a in rows:
                if a["window"] == last:
                    a["y"] = not a["y"]
            signing.judge(rows)
            self.assertEqual([a["said"] for a in rows], [said[id(a)] for a in rows])
            earlier = [a for a in rows if a["window"] == date(2023, 7, 1)]
            for a in earlier:
                a["y"] = not a["y"]
            signing.judge(rows)
            self.assertNotEqual([a["said"] for a in rows], [said[id(a)] for a in rows])

    def test_a_model_that_says_nothing_is_not_published(self):
        rng, rows = random.Random(6), []
        for day in signing.windows(date(2022, 7, 1), date(2025, 1, 1)):
            rows += [{**arrival(day, rng.random() < 0.4, rng.gauss(0, 1)), "line": "A"} for _ in range(60)]
        with mock.patch.multiple(signing, MIN_FIT=100, MIN_JUDGED=50):
            self.assertIsNone(signing.build(rows))
        self.assertIsNone(signing.build(rows[:10]))


# The invented football: a club lines up its best players of the day, and four of each squad change club between two halves.
ROLES = ("goalkeeper", "centre_back", "centre_back", "full_back", "full_back", "defensive_midfielder", "central_midfielder",
         "central_midfielder", "winger", "winger", "centre_forward")
CLUBS, SQUAD, MOVED = 6, 16, 4  # clubs of a league, players of a club, players who leave it at each window
FIRST, TODAY = date(2021, 7, 1), date(2026, 9, 15)
SMALL = {"MIN_FIT": 200, "MIN_JUDGED": 60, "MIN_MOVES": 60, "MIN_PEERS": 6, "IDEAS": 5}


def football(db):
    """Three leagues, the third outside the five: each club plays each other twice in a half, from July 2021 to today."""
    rng = random.Random(11)
    x = db.execute
    # July 2022 can only use consolidated roles from an award year ending before July.
    for year in range(2020, 2027):
        x("INSERT INTO core.seasons(id, label) VALUES (%s, %s) ON CONFLICT DO NOTHING", (year, f"{year}/{year + 1}"))
        x("SELECT core.ensure_season_partitions(%s)", (year,))
    x("INSERT INTO agg.power_runs(id, kind, status, method_version) VALUES (1, 'elo', 'published', 'test')")
    for league, key in enumerate((*signing.FIVE[:2], "l_other1"), 1):
        x("INSERT INTO core.competitions(id, name, kind, calendar_year) VALUES (%s, %s, 'league', false)", (league, f"League {league}"))
        x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('competition', 'pitchapi', %s, %s)", (key, league))
        x("INSERT INTO agg.league_levels(competition_id, entry_level, level, teams, links, linked, run_id) VALUES (%s, 1500, %s, %s, 9, true, 1)",
          (league, 1700 - 150 * (league == 3), CLUBS))
        for year in range(2021, 2027):
            x("INSERT INTO core.competition_seasons(id, competition_id, season_id) VALUES (%s, %s, %s)", (10 * year + league, league, year))
    clubs = {c: 1 + (c - 1) // CLUBS for c in range(1, 3 * CLUBS + 1)}
    elo = {c: 1700 - 150 * (league == 3) + rng.gauss(0, 60) for c, league in clubs.items()}
    squads = {c: list(range((c - 1) * SQUAD + 1, c * SQUAD + 1)) for c in clubs}
    role = {p: ROLES[n % 11] for squad in squads.values() for n, p in enumerate(squad)}
    worth = {p: rng.gauss(0, 1) + (elo[c] - 1660) / 60 for c, squad in squads.items() for p in squad}
    for c in clubs:
        x("INSERT INTO core.teams(id, name) VALUES (%s, %s)", (c, f"Club {c}"))
    for p in role:
        x("INSERT INTO core.players(id, name, birth_date) VALUES (%s, %s, %s)", (p, f"Player {p}", date(1994 + p % 11, 1 + p % 12, 1)))
    matches, listed, played, elos, transfers, number = [], [], [], [], [], 0
    for day in signing.windows(FIRST, TODAY):
        if day > FIRST:
            leaving = [(p, c) for c in clubs for p in rng.sample(squads[c], MOVED)]
            places = [c for _, c in leaving]
            rng.shuffle(places)
            for (p, c), to in zip(leaving, places):
                if to != c:
                    squads[c].remove(p)
                    squads[to].append(p)
                    transfers.append((p, c, to, day + timedelta(days=10), "transfer", int(1e6 * max(0.0, 10 + 8 * worth[p]))))
        season = day.year - (day.month == 1)
        pairs = [(a, b) for a in clubs for b in clubs if a != b and clubs[a] == clubs[b]]
        for a, b in pairs:
            number += 1
            on = day + timedelta(days=40 + rng.randrange(100))
            if on >= TODAY:
                continue
            matches.append((number, 10 * season + clubs[a], season, on, on, "finished", a, b, "pitchapi"))
            for c in (a, b):
                elos.append((number, c, season, on, elo[c], elo[c], 0.5, 0.5, 1))
                eleven = set(sorted(squads[c], key=lambda p: -worth[p] - rng.gauss(0, 0.8))[:11])
                for p in squads[c]:
                    listed.append((season, number, c, p, p in eleven))
                    if p in eleven:
                        n = max(0.0, 2 + worth[p])
                        played.append((season, number, p, c, 90, 40, rng.random() < n / 20, int(rng.random() * n), int(n), int(n * 10), int(n * 12)))
    for table, columns, rows in (
            ("core.matches", "id, competition_season_id, season_id, kickoff_at, match_date, status, home_team_id, away_team_id, source", matches),
            ("agg.team_elo", "match_id, team_id, season_id, kickoff_at, elo_before, elo_after, expected, result, run_id", elos),
            ("core.lineup_players", "season_id, match_id, team_id, player_id, is_starter", listed),
            ("core.player_match_stats", "season_id, match_id, player_id, team_id, minutes_played, touches, goals, total_shots, chances_created, "
                                        "accurate_passes, accurate_passes_total", [(*r[:6], int(r[6]), *r[7:]) for r in played])):
        with db.cursor().copy(f"COPY {table}({columns}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
    with db.cursor() as cur:
        cur.executemany("""INSERT INTO core.player_transfers(player_id, from_team_id, to_team_id, transfer_date, kind, fee_eur, source, as_of)
                           VALUES (%s, %s, %s, %s, %s, %s, 'transfermarkt', '2026-09-01')""", transfers)
        cur.executemany("""INSERT INTO agg.player_power(season_id, player_id, role, matches, minutes, total, rate, eligible, run_id)
                           VALUES (%s, %s, %s, 20, 1800, 0, 0, true, 1)""", [(year, p, r) for p, r in role.items() for year in range(2020, 2027)])


@required(DSN and psycopg, "requires VEGA_V2_SIGNING_TEST_DSN and psycopg")
class Database(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from template_base import fresh

        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_signing_test":
            raise RuntimeError("dedicated local test DB required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)
        with cls.db.transaction():
            football(cls.db)
        cls.db.execute("ANALYZE")

    def setUp(self):
        patch = mock.patch.multiple(signing, **SMALL)
        patch.start()
        self.addCleanup(patch.stop)

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def ideas(self):
        """Those the API takes: kept beside the model, for the day written."""
        return sorted(p for (p,) in self.db.execute("""SELECT jsonb_array_elements_text(m.payload->'ideas'->'players')::integer
            FROM api.signing_models m JOIN api.signing_runs r ON r.as_of = m.payload->'ideas'->>'asOf'"""))

    def dearest(self):
        """As the API reads them (backend/api/src/routes/signing.mjs), over every player."""
        return sorted(p for (p,) in self.db.execute("""SELECT p.player_key FROM api.signing_players p
            WHERE NOT p.data->'league' <@ (SELECT jsonb_agg(DISTINCT c.data->'league') FROM api.signing_clubs c)
            ORDER BY p.market_value_eur DESC NULLS LAST, (p.data->>'elo')::float8 DESC, p.player_key LIMIT %s""", (SMALL["IDEAS"],)))

    def test_january_features_ignore_the_following_summer(self):
        day = date(2026, 1, 1)
        older = signing.read_half(self.db, date(2025, 1, 1), date(2025, 7, 1))
        newer = signing.read_half(self.db, date(2025, 7, 1), day)

        def before():
            return signing.read_before(self.db, day, older, newer, {}, set())

        with self.db.transaction(force_rollback=True):
            self.db.execute("""INSERT INTO agg.league_level_seasons(competition_id,season_id,level,opening_level,teams,run_id)
                               VALUES (1,2025,1600,1510,6,1)""")
            original = before()
            self.assertIn(1, original.levels)
            self.assertIn(2, original.levels)
            self.assertTrue(original.roles)
            self.db.execute("UPDATE agg.league_level_seasons SET level=1990 WHERE season_id=2025")
            self.db.execute("UPDATE agg.league_levels SET level=1910 WHERE competition_id=2")
            self.db.execute("UPDATE agg.player_power SET role='winger', minutes=2500 WHERE season_id=2025")
            changed = before()
            with self.subTest("league with a season record"):
                self.assertEqual(original.levels[1], changed.levels[1])
            with self.subTest("league without a season record"):
                self.assertEqual(original.levels[2], changed.levels[2])
            with self.subTest("roles and peer groups"):
                self.assertEqual(original.roles, changed.roles)
                self.assertEqual(original.rivals, changed.rivals)

    def test_a_debutant_keeps_the_role_seen_before_the_window(self):
        day = date(2026, 1, 1)
        with self.db.transaction(force_rollback=True):
            player, club = self.one(
                """SELECT s.player_id, s.team_id FROM core.player_match_stats s
                   JOIN core.matches m ON m.id=s.match_id AND m.season_id=s.season_id
                   WHERE s.season_id=2025 AND m.match_date < %s AND s.minutes_played > 0
                   ORDER BY 1,2 LIMIT 1""", day)
            self.db.execute("DELETE FROM agg.player_power WHERE player_id=%s", (player,))
            self.db.execute("""UPDATE core.lineup_players SET position_id=35
                               WHERE season_id=2025 AND player_id=%s AND team_id=%s""", (player, club))
            older = signing.read_half(self.db, date(2025, 1, 1), date(2025, 7, 1))
            newer = signing.read_half(self.db, date(2025, 7, 1), day)
            before = signing.read_before(self.db, day, older, newer, {}, set())
            self.assertEqual(before.roles.get(player), "centre_back")
            self.assertIn((club, "centre_back"), before.rivals)

    def test_a_penalty_without_measured_touches_cannot_cancel_another_goal(self):
        start, end = date(2025, 7, 1), date(2026, 1, 1)
        with self.db.transaction(force_rollback=True):
            player, club, ids = self.one(
                """SELECT s.player_id, s.team_id, array_agg(s.match_id ORDER BY s.match_id)
                   FROM core.player_match_stats s JOIN core.matches m ON (s.season_id,s.match_id)=(m.season_id,m.id)
                   WHERE s.season_id=2025 AND m.match_date >= %s AND m.match_date < %s
                   GROUP BY 1,2 HAVING count(*) >= 3 ORDER BY 1,2 LIMIT 1""", start, end)
            self.db.execute("""UPDATE core.player_match_stats SET goals=(match_id=ANY(%s))::int,
                               touches=CASE WHEN match_id=%s THEN NULL ELSE 40 END
                               WHERE season_id=2025 AND player_id=%s AND team_id=%s AND match_id=ANY(%s)""",
                            (ids[:2], ids[0], player, club, ids))
            self.db.execute("""INSERT INTO core.match_events(season_id,match_id,team_id,player_id,seq,event_type,minute,period,is_own_goal,is_penalty)
                               VALUES (2025,%s,%s,%s,1,'goal',67,'second_half',false,true)""", (ids[0], club, player))
            for measured in (False, True):
                if measured:
                    self.db.execute("""UPDATE core.player_match_stats SET touches=40
                                       WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (ids[0], player))
                half = signing.read_half(self.db, start, end)
                index = list(zip(half.player, half.team)).index((player, club))
                with self.subTest(measured=measured):
                    self.assertEqual(half.sums[index][signing.COL["goals"]], 1)

    def test_a_permanent_transfer_without_a_price_ends_the_loan(self):
        with self.db.transaction(force_rollback=True):
            day = date(2026, 1, 1)
            first = next(a for a in signing.read_arrivals(self.db, TODAY) if a["window"] == day)
            player, club = first["player"], first["club"]
            self.db.execute("""UPDATE core.player_transfers SET kind='loan', fee_eur=NULL
                               WHERE player_id=%s AND to_team_id=%s AND transfer_date='2026-01-11'""", (player, club))
            self.db.execute("""INSERT INTO core.player_transfers(player_id,from_team_id,to_team_id,transfer_date,kind,fee_eur,source,as_of)
                               VALUES (%s,%s,%s,'2026-03-30','transfer',NULL,'transfermarkt','2026-06-30')""",
                            (player, first["origin"], club))
            last = next(a for a in signing.read_arrivals(self.db, TODAY)
                        if (a["window"], a["player"], a["club"]) == (day, player, club))
            self.assertEqual((last["fee"], last["loan"]), (None, False))

    def test_disputed_fees_and_loans_leave_the_arrival_but_no_price_or_loan(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            day = date(2026, 1, 1)
            arrivals = [a for a in signing.read_arrivals(self.db, TODAY) if a["five"] and a["window"] == day and a["fee"]]
            loan, price = arrivals[:2]
            x("""UPDATE core.player_transfers SET kind='loan', fee_eur=NULL
                 WHERE player_id=%s AND to_team_id=%s AND transfer_date='2026-01-11'""", (loan["player"], loan["club"]))
            x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                 VALUES ('player','transfermarkt','new-key',%s)""", (price["player"],))
            signing.daily(self.db, TODAY)
            ids = [loan["player"], price["player"]]
            query = """SELECT player_key,fee,loan FROM api.signing_arrivals
                       WHERE opened_on='2026-01-01' AND player_key=ANY(%s)"""
            expected = {ids[0]: (0.0, True), ids[1]: (price["fee"], False)}
            def seen():
                # The published values are real numbers in millions. Compare to the nearest euro.
                return {p: (None if fee is None else round(fee, 6), is_loan) for p, fee, is_loan in x(query, (ids,))}
            self.assertEqual(seen(), expected)
            x("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
                 VALUES ('player','transfermarkt','new-key',%s,'test',now())""", (arrivals[2]["player"],))
            x("""INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                    release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
                 VALUES ('player','transfermarkt','retired',%s,'r','s',repeat('0',64),'forward','tier0a','opta','o','quarantined')""",
              (loan["player"],))
            for held in (True, False):
                if not held:
                    x("UPDATE ops.reep_links SET status='superseded' WHERE target_key='retired'")
                    x("UPDATE ops.provider_links SET quarantined_at=NULL WHERE provider_key='new-key'")
                wanted = dict.fromkeys(ids, (None, False)) if held else expected
                with self.subTest(held=held, stage="before refit"):
                    self.assertEqual(seen(), wanted)
                with self.subTest(held=held, stage="calculation"):
                    x("SET LOCAL ROLE vega_calc")
                    recalculated = signing.read_arrivals(self.db, TODAY)
                    x("RESET ROLE")
                    self.assertEqual({a["player"]: (a["fee"], a["loan"]) for a in recalculated
                                      if a["window"] == day and a["player"] in ids}, wanted)

    def test_a_reevaluated_market_link_expires_the_shortlist_in_the_same_transaction(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            signing.daily(self.db, TODAY)
            player, = self.one("""SELECT player_id FROM agg.signing_players WHERE data->>'league'='3'
                                  AND NOT player_id=ANY(%s) ORDER BY 1 LIMIT 1""", self.ideas())
            x("""INSERT INTO core.player_market_values(player_id,valued_at,value_eur,source,as_of)
                 VALUES (%s,'2026-09-02',90000000,'transfermarkt','2026-09-02')""", (player,))
            signing.refresh_ideas(self.db)
            self.assertIn(player, self.ideas())
            x("""INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                   release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
                 VALUES ('player','transfermarkt','old',%s,'r','s',repeat('0',64),'forward','tier0a','opta','o','active')""",
              (player,))
            self.assertIn(player, self.ideas())
            for action, update, eligible in (
                ("quarantine", "UPDATE ops.reep_links SET status='quarantined' WHERE target_key='old'", False),
                ("release", "UPDATE ops.reep_links SET status='superseded' WHERE target_key='old'", True),
                ("restored dispute", "UPDATE ops.reep_links SET status='quarantined' WHERE target_key='old'", False),
                ("removed dispute", "DELETE FROM ops.reep_links WHERE target_key='old'", True),
            ):
                with self.subTest(action=action):
                    x(update)
                    self.assertEqual(self.ideas(), [])
                    signing.refresh_ideas(self.db)
                    self.assertEqual(self.ideas(), self.dearest())
                    self.assertEqual(player in self.ideas(), eligible)
                    written = self.one("SELECT xmin,ctid FROM agg.signing_models")
                    signing.refresh_ideas(self.db)
                    self.assertEqual(self.one("SELECT xmin,ctid FROM agg.signing_models"), written)

    def test_only_effective_disputes_invalidate_the_saved_market_list(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            signing.daily(self.db, TODAY)
            first, second = self.ideas()[:2]
            row = """INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                       release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
                     VALUES (%s,%s,'key',%s,'r','s',repeat('0',64),'forward','tier0a','opta','o','quarantined')"""
            x(row, ("team", "transfermarkt", first))
            x(row, ("player", "opta", first))
            self.assertTrue(self.ideas())
            for action, args in (
                (row, ("player", "transfermarkt", first)),
                ("UPDATE ops.reep_links SET entity_id=%s WHERE target_provider='transfermarkt' AND entity_type='player'", (second,)),
                ("UPDATE ops.reep_links SET target_key='key-2' WHERE target_provider='transfermarkt' AND entity_type='player'", ()),
            ):
                with self.subTest(action=action):
                    x(action, args)
                    self.assertFalse(self.ideas())
                    signing.refresh_ideas(self.db)
                    self.assertTrue(self.ideas())
                    x("UPDATE ops.reep_links SET status_reason='manual_review' WHERE target_provider='transfermarkt'")
                    self.assertTrue(self.ideas())

    def test_the_whole_calculation_and_its_rhythm(self):
        fitted, players, clubs = signing.daily(self.db, TODAY)
        self.assertGreaterEqual(fitted, SMALL["MIN_FIT"])
        number, payload = self.one("SELECT id, payload FROM agg.signing_models")
        # Better than the average chance on windows it had not seen.
        self.assertLess(payload["error"], payload["blind"])
        self.assertGreaterEqual(payload["judged"], SMALL["MIN_JUDGED"])
        # The arrivals of the five leagues alone, none whose season is not over, and what was said only from the third window.
        count, first, last, early = self.one("""SELECT count(*), min(opened_on), max(opened_on), count(*) FILTER (WHERE said IS NOT NULL AND opened_on < '2023-07-01')
                                                FROM agg.signing_arrivals WHERE model_id = %s""", number)
        self.assertEqual((first, last, early), (date(2022, 7, 1), date(2026, 1, 1), 0))
        self.assertGreater(count, SMALL["MIN_JUDGED"])
        self.assertEqual(self.one("SELECT count(*) FROM agg.signing_arrivals a JOIN core.teams t ON t.id = a.team_id WHERE t.id > %s", 2 * CLUBS)[0], 0)
        # Every club of the five leagues' present editions; no goalkeeper, nobody under the minutes asked for.
        self.assertEqual(clubs, 2 * CLUBS)
        roles, least = self.one("SELECT array_agg(DISTINCT data->>'role'), min((data->>'minutes')::float) FROM agg.signing_players")
        self.assertNotIn("goalkeeper", roles)
        self.assertGreaterEqual(least, signing.MIN_MINUTES)
        self.assertEqual(players, self.one("SELECT count(*) FROM agg.signing_players")[0])
        # Whom the API opens on: the dearest outside the five leagues, by the last value the site shows, as many as asked for.
        self.assertEqual(self.ideas(), self.dearest())
        self.assertEqual((len(self.ideas()), self.one("SELECT count(*) FROM agg.signing_players WHERE player_id = ANY(%s) AND data->>'league' <> '3'", self.ideas())[0]),
                         (SMALL["IDEAS"], 0))
        # The same day again: nothing is due, nothing is written.
        written = self.one("SELECT max(xmin::text::bigint) FROM agg.signing_players")[0]
        self.assertEqual(signing.daily(self.db, TODAY), (None, None, None))
        self.assertEqual(self.one("SELECT max(xmin::text::bigint) FROM agg.signing_players")[0], written)
        # The next day, the players and the clubs alone, and the dearest again: a value read since counts, not one through a link in quarantine.
        before = self.ideas()
        poor, doubtful = [p for (p,) in self.db.execute("SELECT player_id FROM agg.signing_players WHERE data->>'league' = '3' AND NOT player_id = ANY(%s) ORDER BY 1 LIMIT 2", (before,))]
        self.db.execute("""INSERT INTO core.player_market_values(player_id, valued_at, value_eur, source, as_of)
                           SELECT unnest(%s::integer[]), '2026-09-02', 90000000, 'transfermarkt', '2026-09-02'""", ([poor, doubtful],))
        self.db.execute("""INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule, quarantined_at)
                           VALUES ('player', 'transfermarkt', 'x1', %s, 'test', now())""", (doubtful,))
        self.assertEqual(signing.daily(self.db, TODAY + timedelta(days=1)), (None, players, clubs))
        self.assertEqual(self.ideas(), self.dearest())
        self.assertEqual((poor in self.ideas(), doubtful in self.ideas(), len(set(before) - set(self.ideas()))), (True, False, 1))
        self.assertEqual(self.one("SELECT count(*), max(as_of) FROM agg.signing_runs"), (1, TODAY + timedelta(days=1)))
        # A disputed provider key can now point at another player, while the
        # dispute still records the original owner. Neither price is usable.
        written = self.one("SELECT max(xmin::text::bigint) FROM agg.signing_players")[0]
        self.db.execute("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id)
                           VALUES ('player', 'transfermarkt', 'x1', %s)""", (poor,))
        self.assertNotIn(poor, self.dearest())
        self.assertEqual(signing.daily(self.db, TODAY + timedelta(days=1)), (None, None, None))
        self.assertEqual(self.ideas(), self.dearest())
        self.db.execute("UPDATE ops.provider_links SET quarantined_at=NULL WHERE provider='transfermarkt' AND provider_key='x1'")
        self.assertEqual(signing.daily(self.db, TODAY + timedelta(days=1)), (None, None, None))
        self.assertEqual(self.ideas(), self.dearest())
        self.assertIn(poor, self.ideas())
        self.assertIn(doubtful, self.ideas())
        self.assertEqual(self.one("SELECT max(xmin::text::bigint) FROM agg.signing_players")[0], written)
        published = self.one("SELECT xmin FROM agg.signing_models")
        self.assertEqual(signing.daily(self.db, TODAY + timedelta(days=1)), (None, None, None))
        self.assertEqual(self.one("SELECT xmin FROM agg.signing_models"), published)
        # A change after the scheduled job is republished by the existing
        # calculator loop, even if the night job is no longer due.
        from vega import worker
        self.db.execute("UPDATE ops.provider_links SET quarantined_at=now() WHERE provider='transfermarkt' AND provider_key='x1'")
        turns = []
        runner = worker.Worker.__new__(worker.Worker)
        runner.calc_conn = self.db
        runner.home_snapshots = lambda: None
        runner.calculate = lambda **kw: turns.append(1)
        with self.db.transaction():
            self.db.execute("SET LOCAL ROLE vega_calc")
            worker.calc_loop(runner, stop=lambda: bool(turns), sleep=lambda _: None)
        self.assertEqual(self.ideas(), self.dearest())
        # A rewrite of the same price and a touch to last-read time are inert.
        self.db.execute("UPDATE core.player_market_values SET value_eur=value_eur, as_of=as_of+1 WHERE player_id=%s", (poor,))
        self.assertEqual(self.one("SELECT count(*) FROM ops.signing_idea_changes"), (0,))
        # Leave a change committing in the middle of a refresh for the next turn.
        with psycopg.connect(DSN, autocommit=True) as writer:
            writer.execute("SET ROLE vega_collect")
            writer.execute("UPDATE ops.provider_links SET quarantined_at=NULL WHERE provider='transfermarkt' AND provider_key='x1'")
            with mock.patch.object(signing, "dearest", side_effect=ValueError("interrupted")):
                with self.assertRaisesRegex(ValueError, "interrupted"):
                    signing.refresh_ideas(self.db)
            self.assertEqual(self.ideas(), [])
            original = signing.dearest
            def changed_during_read(*args):
                result = original(*args)
                writer.execute("UPDATE ops.provider_links SET quarantined_at=now() WHERE provider='transfermarkt' AND provider_key='x1'")
                return result
            with mock.patch.object(signing, "dearest", side_effect=changed_during_read):
                signing.refresh_ideas(self.db)
            self.assertEqual(self.ideas(), [])
            self.assertEqual(self.one("SELECT count(*) FROM ops.signing_idea_changes"), (1,))
            signing.refresh_ideas(self.db)
            self.assertEqual(self.ideas(), self.dearest())
            self.assertNotIn(poor, self.ideas())
            # Retiring an ownership link starts BEFORE the dispute lands.
            # Its transaction cannot see that dispute or a concurrent refresh.
            writer.execute("UPDATE ops.provider_links SET quarantined_at=NULL WHERE provider='transfermarkt' AND provider_key='x1'")
            with writer.transaction():
                affected = writer.execute("UPDATE core.provider_ids SET is_current=false WHERE provider='transfermarkt' AND provider_key='x1'")
                self.assertEqual(affected.rowcount, 1)
                self.db.execute("UPDATE ops.provider_links SET quarantined_at=now() WHERE provider='transfermarkt' AND provider_key='x1'")
                signing.refresh_ideas(self.db)
                self.assertNotIn(poor, self.dearest())
            self.assertIn(poor, self.dearest())
            self.assertEqual(self.ideas(), [])
            signing.refresh_ideas(self.db)
            self.assertEqual(self.ideas(), self.dearest())
        # A month later, one model in the place of the other, its arrivals with it.
        kept = self.ideas()
        self.assertEqual(signing.refresh(self.db, TODAY + signing.REFIT_AFTER), fitted)
        self.assertEqual((len(kept), self.ideas()), (SMALL["IDEAS"], kept))  # and the day's dearest beside it
        self.assertEqual(self.one("SELECT count(*), min(id) > %s FROM agg.signing_models", number), (1, True))
        self.assertEqual(self.one("SELECT count(*) FROM agg.signing_arrivals")[0], count)
        # Too few arrivals: the model in place stays, and serves.
        with mock.patch.object(signing, "MIN_FIT", 10**6):
            self.assertEqual(signing.refresh(self.db, TODAY + 3 * signing.REFIT_AFTER), 0)
        self.assertEqual(self.one("SELECT count(*) FROM agg.signing_models")[0], 1)
        # What the API reads: a player and a club give a chance and rates.
        model = self.one("SELECT payload FROM api.signing_models")[0]
        player = self.one("SELECT data FROM api.signing_players WHERE data->>'line' = 'A' ORDER BY player_key LIMIT 1")[0]
        club = self.one("SELECT data FROM api.signing_clubs ORDER BY team_key LIMIT 1")[0]
        self.assertTrue(0 < signing.chance(model, player, club, True, 10.0) < 1)
        low = signing.translate(model, player, club, signing.STATS.index("shots"), True)
        self.assertTrue(0 <= low[1] <= low[0] <= low[2])


if __name__ == "__main__":
    unittest.main()
