"""A league match held twice becomes one (docs/audits/2026-12-26/FAILURE_MODES_LEAGUE_MATCH_DOUBLES.md, LD-1 to LD-16).

A disposable PostgreSQL 18, the collector's and the calculator's own roles, the store that reads the calendars, and the
calculations that write about every match. Written before the code."""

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

try:
    import psycopg
except ImportError:
    psycopg = None

from template_base import fresh, is_disposable_local_dsn  # noqa: E402

DSN = os.environ.get("VEGA_V2_PANNADATA_E2E_DSN") or os.environ.get("VEGA_V2_PANNA_TEST_DSN")
SEASON = 2026
STATE = ("SELECT id, match_date::text, status::text, home_score, away_score, home_score_ht, revision, updated_at FROM core.matches ORDER BY id",
         "SELECT provider::text, provider_key, entity_id, is_current FROM core.provider_ids WHERE entity_type = 'match' ORDER BY 1, 2",
         "SELECT old_match_id, match_id FROM core.match_redirects ORDER BY 1")


@unittest.skipUnless(psycopg and DSN and is_disposable_local_dsn(DSN), "requires a disposable local PostgreSQL 18 (VEGA_V2_PANNADATA_E2E_DSN)")
class Base(unittest.TestCase):
    def setUp(self):
        self.db = fresh(DSN)
        self.db.autocommit = True
        self.addCleanup(self.db.close)
        self.x("INSERT INTO core.countries(code) VALUES ('KSA') ON CONFLICT DO NOTHING")
        self.x("INSERT INTO core.seasons(id, label) VALUES (%s, '2026/2027') ON CONFLICT DO NOTHING", SEASON)
        self.x("SELECT core.ensure_season_partitions(%s)", SEASON)
        self.keys = 0

    def x(self, query, *values):
        return self.db.execute(query, values or None)

    def one(self, query, *values):
        found = self.x(query, *values).fetchone()
        return found and found[0]

    def league(self, name="Pro League", clubs=6, kind=None, cup_key=None):
        """(edition, its clubs). PitchAPI gives most leagues no kind."""
        comp = self.one("INSERT INTO core.competitions(name, country_code, kind) VALUES (%s, 'KSA', %s) RETURNING id", name, kind)
        self.key("competition", "pitchapi", comp)
        edition = self.one("INSERT INTO core.competition_seasons(competition_id, season_id, native_label, cup_key) VALUES (%s, %s, '2026/2027', %s) RETURNING id",
                           comp, SEASON, cup_key)
        teams = [self.one("INSERT INTO core.teams(name, country_code) VALUES (%s, 'KSA') RETURNING id", f"{name} {i}") for i in range(clubs)]
        for team in teams:
            self.key("team", "pitchapi", team)
        return edition, teams

    def key(self, kind, provider, entity, current=True):
        self.keys += 1
        name = f"{kind[0]}_{self.keys:06d}" if provider == "pitchapi" else f"o{self.keys}"
        self.x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES (%s, %s, %s, %s, %s)", kind, provider, name, entity, current)
        return name

    def round(self, edition, name, stage="regular"):
        return self.one("""INSERT INTO core.rounds(competition_season_id, name, stage) VALUES (%s, %s, %s)
                           ON CONFLICT (competition_season_id, name) DO UPDATE SET stage = EXCLUDED.stage RETURNING id""", edition, name, stage)

    def match(self, edition, home, away, day, status="finished", score=(1, 0), by="pitchapi", round=None, ht=None):
        """`by`: whose match it is, « pitchapi », « opta » or « both »."""
        home_score, away_score = score if status in ("finished", "awarded") else (None, None)
        found = self.one(
            """INSERT INTO core.matches(competition_season_id, season_id, match_date, home_team_id, away_team_id, status, home_score, away_score,
                                        home_score_ht, away_score_ht, round_id, source, first_finished_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s = 'finished' THEN now() END) RETURNING id""",
            edition, SEASON, day, home, away, status, home_score, away_score, *(ht or (None, None)), round and self.round(edition, *([round] if isinstance(round, str) else round)),
            "opta" if by == "opta" else "pitchapi", status)
        for provider in ("pitchapi", "opta") if by == "both" else (by,):
            self.key("match", provider, found)
        return found

    def once(self, edition, teams, day=date(2026, 9, 4), **more):
        """Every club at home to every other once, three matches a week: {(host, guest): match}."""
        games = [(h, a) for h in teams for a in teams if h != a]
        return {(h, a): self.match(edition, h, a, day + timedelta(days=7 * (i // 3)), **more) for i, (h, a) in enumerate(games)}

    def settle(self, dry_run=False):
        from vega.panna.fixture_doubles import settle_fixture_doubles
        with psycopg.connect(DSN, autocommit=True) as calc, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            calc.execute("SET ROLE vega_calc")
            self.x("SET ROLE vega_collect")
            try:
                return settle_fixture_doubles(self.db, calc, dry_run=dry_run)
            finally:
                self.x("RESET ROLE")

    def state(self):
        return [self.x(query).fetchall() for query in STATE]

    def ids(self, edition):
        return {i for (i,) in self.x("SELECT id FROM core.matches WHERE competition_season_id = %s", edition)}

    def assertGone(self, gone, stays):
        """The row left, its address and its keys lead to the one that stays."""
        self.assertIsNone(self.one("SELECT 1 FROM core.matches WHERE id = %s", gone), "the row is still there")
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", gone), stays)
        self.assertEqual(self.one("SELECT api.internal_id('match', %s)", f"m_v{gone:07d}"), stays)

    def assertNothing(self, edition):
        before = self.state()
        done = self.settle()
        self.assertEqual((done["found"], done["merged"]), (0, 0), done)
        self.assertEqual(self.state(), before)
        return done


class TwoSources(Base):
    """LD-1 to LD-3: one final, from PitchAPI and from Opta."""

    def setUp(self):
        super().setUp()
        self.edition, self.teams = self.league("Liga MX", 4)
        self.home, self.away = self.teams[:2]

    def players(self, *names):
        return [self.one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", name) for name in names]

    def told(self, match, players, minute, xg=None, saves=None):
        """What one source says of a match: its eleven, its goals, its shots, its players' figures."""
        for i, player in enumerate(players):
            team = self.home if i % 2 == 0 else self.away
            self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number) VALUES (%s, %s, %s, %s, true, %s)", SEASON, match, team, player, i + 1)
            self.x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, xg, saves) VALUES (%s, %s, %s, %s, 90, %s, %s, %s)",
                   SEASON, match, team, player, int(i < 3), xg, saves)
            if i < 3:
                self.x("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, player_id) VALUES (%s, %s, %s, %s, 'goal', %s, %s)",
                       SEASON, match, team, i, minute + 10 * i, player)
                self.x("INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, minute, player_id, outcome, x, y) VALUES (%s, %s, %s, %s, %s, %s, %s, 'goal', %s, 50)",
                       SEASON, match, team, i, f"{match}-{i}", minute + 10 * i, player, minute)

    def count(self, table, match):
        return self.one(f"SELECT count(*) FROM core.{table} WHERE season_id = %s AND match_id = %s", SEASON, match)

    def final(self, day=date(2026, 12, 3)):
        ours = self.match(self.edition, self.home, self.away, day, score=(2, 1), round="Apertura - Semi-finals")
        theirs = self.match(self.edition, self.home, self.away, day, score=(2, 1), by="opta", ht=(2, 0))
        return ours, theirs

    def test_ld1_ld2_ld3_one_final_two_sources(self):
        ours, theirs = self.final()
        shared, double = self.players("Alexis Vega", "Paulinho", "Erik Lira", "Kevin Mier"), self.players("K. Mier")
        self.told(ours, shared, 12, saves=3)
        self.told(theirs, [*shared[:3], *double], 11, xg=0.4)
        for player in shared[:3]:
            self.x("INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, position) VALUES (%s, %s, %s, %s, 'Striker')", SEASON, theirs, self.home, player)
        run = self.one("INSERT INTO agg.power_runs(kind, season_id, method_version) VALUES ('elo', %s, 'test') RETURNING id", SEASON)
        for match, z in ((ours, 1.5), (theirs, 1.1)):
            for player in (shared[0], *(double if match == theirs else ())):
                self.x("""INSERT INTO agg.player_match_grades(season_id, match_id, player_id, award_season, z, first_z, role, minutes, run_id) VALUES (%s, %s, %s, %s, %s, %s, 'ST', 90, %s)""",
                       SEASON, match, player, SEASON, z, z, run)
        self.x("""INSERT INTO ops.identity_review(entity_type, provider, provider_key, provider_name, candidate_entity_ids, reason, status)
                  VALUES ('match', 'opta', 'op_final', 'Toluca vs Cruz Azul', %s, 'CROSS_PROVIDER_DUPLICATE_MATCH', 'pending')""", sorted([ours, theirs]))
        from vega.panna.identity_guard import baseline_report, require_preserved
        baseline_report(self.db, create=True)
        done = self.settle()
        report = require_preserved(self.db)
        self.x("RESET vega.native_identity_batch")
        self.assertEqual((report["opta_keys_lost"], report["batch_keys_lost"]), (0, 0))
        self.assertEqual((done["found"], done["merged"], done["held"]), (1, 1, []), done)
        self.assertGone(theirs, ours)
        # The goals are told once, with their own minutes; so are the shots and the eleven.
        self.assertEqual([m for (m,) in self.x("SELECT minute FROM core.match_events WHERE match_id = %s ORDER BY seq", ours)], [12, 22, 32])
        self.assertEqual([self.count(table, ours) for table in ("shots", "lineup_players", "player_match_stats", "opta_lineup_details")], [3, 4, 4, 3])
        # The blanks of the players both have are filled, nothing said is changed.
        self.assertEqual(self.x("SELECT xg, saves FROM core.player_match_stats WHERE match_id = %s AND player_id = %s", ours, shared[0]).fetchone(), (0.4, 3))
        self.assertEqual(self.x("SELECT home_score, away_score, home_score_ht, away_score_ht, status::text FROM core.matches WHERE id = %s", ours).fetchone(), (2, 1, 2, 0, "finished"))
        self.assertEqual({p for (p,) in self.x("SELECT provider::text FROM core.provider_ids WHERE entity_type = 'match' AND entity_id = %s AND is_current", ours)}, {"pitchapi", "opta"})
        self.assertEqual(self.x("SELECT player_id, first_z FROM agg.player_match_grades WHERE match_id IN (%s, %s)", ours, theirs).fetchall(), [(shared[0], 1.5)])
        self.assertEqual(self.x("SELECT status::text, resolved_entity_id FROM ops.identity_review WHERE provider_key = 'op_final'").fetchone(), ("linked", ours))
        self.assertNothing(self.edition)

    def test_ld2_the_row_that_stays_takes_the_families_it_lacks(self):
        ours, theirs = self.final()
        self.told(theirs, self.players("A", "B", "C", "D"), 11)
        self.x("""INSERT INTO ops.provider_games(game_key, competition_code, season_year, played_on, home_club, away_club, home_score, away_score, minutes, shoot_out, match_id)
                  VALUES ('4700001', 'MEX1', 2026, '2026-12-03', '11', '12', 2, 1, 90, false, %s)""", theirs)
        self.x("INSERT INTO ops.match_reports(match_id, season_id, game_key, home_score, away_score, minutes, shoot_out) VALUES (%s, 2026, '4700001', 2, 1, 90, false)", theirs)
        self.x("""INSERT INTO agg.match_forecast_log(match_id, season_id, home_win, draw, away_win, home_goals, away_goals, rho, home_elo, away_elo, home_form, away_form,
                                                     model_version, kickoff_at, first_computed_at, computed_at)
                  VALUES (%s, 2026, 0.45, 0.25, 0.30, 1.5, 1.2, -0.02, 1550, 1500, 0.1, 0.0, 'v2', '2026-12-03T02:00Z', '2026-12-02T12:00Z', '2026-12-03T01:00Z')""", theirs)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual([self.count(table, ours) for table in ("match_events", "shots", "lineup_players", "player_match_stats")], [3, 3, 4, 4])
        self.assertEqual([self.one("SELECT match_id FROM ops.provider_games"), self.one("SELECT match_id FROM ops.match_reports")], [ours, ours])
        self.assertEqual(self.x("SELECT match_id, home_win FROM agg.match_forecast_log").fetchall(), [(ours, 0.45)])

    def test_ld1_opta_has_the_result_first(self):
        ours = self.match(self.edition, self.home, self.away, date(2026, 12, 3), "not_started")
        self.match(self.edition, self.home, self.away, date(2026, 12, 2), score=(2, 1), by="opta")
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.x("SELECT status::text, home_score, away_score FROM core.matches WHERE id = %s", ours).fetchone(), ("finished", 2, 1))

    def test_ld1_nothing_when_it_is_not_sure(self):
        day = date(2026, 12, 3)
        for label, rows in {
            "three days apart": [(0, "pitchapi", (2, 1)), (3, "opta", (2, 1))],
            "two scores": [(0, "pitchapi", (2, 1)), (0, "opta", (1, 1))],
            "two of ours": [(0, "pitchapi", (2, 1)), (2, "pitchapi", (2, 1)), (1, "opta", (2, 1))],
            "opta has both": [(0, "both", (2, 1)), (1, "opta", (2, 1))],
        }.items():
            with self.subTest(label):
                edition, teams = self.league(label, 4)
                for days, by, score in rows:
                    self.match(edition, teams[0], teams[1], day + timedelta(days=days), score=score, by=by)
                self.assertNothing(edition)


class Postponed(Base):
    """LD-4, LD-9 to LD-13: a postponed row and the other match of its round."""

    def setUp(self):
        super().setUp()
        self.edition, self.teams = self.league("Liga Profesional", 8)
        self.home, self.away = self.teams[:2]

    def pair(self, day, moved, round=None, new="finished", new_round=None, **more):
        """(the postponed row, the other). The other is written second, as the provider gives it a new key."""
        gone = self.match(self.edition, self.home, self.away, day, "postponed", round=round)
        return gone, self.match(self.edition, self.home, self.away, day + timedelta(days=moved), new, round=new_round or round, **more)

    def test_ld4_the_same_round(self):
        for i, (moved, new) in enumerate(((39, "finished"), (60, "not_started"), (-3, "finished"), (30, "awarded"))):
            with self.subTest(moved=moved, new=new):
                self.edition, (self.home, self.away, *_) = self.league(f"L{i}", 6)
                gone, stays = self.pair(date(2026, 11, 5), moved, "14", new)
                before = self.x("SELECT match_date, status::text, home_score, round_id FROM core.matches WHERE id = %s", stays).fetchone()
                self.assertEqual(self.settle()["merged"], 1)
                self.assertGone(gone, stays)
                self.assertEqual(self.x("SELECT match_date, status::text, home_score, round_id FROM core.matches WHERE id = %s", stays).fetchone(), before)
                self.assertNothing(self.edition)

    def test_nothing_when_it_is_another_match(self):
        day = date(2026, 12, 5)
        cases = {
            "LD-5 only the dates are close": dict(moved=10),
            "LD-7 the second meeting": dict(moved=158, round="16", new="not_started", new_round="34"),
            "LD-7 the second meeting has no round yet": dict(moved=158, round="16", new="not_started", new_round=("?", "regular")),
            "LD-9 a best of three": dict(moved=7, round=("Round One", "playoff")),
            "LD-9 a round named a semi-final": dict(moved=7, round="Clausura - Semi-finals"),
            "LD-10 both postponed": dict(moved=30, round="14", new="postponed"),
            "LD-10 the other is cancelled": dict(moved=30, round="14", new="canceled"),
        }
        for label, case in cases.items():
            with self.subTest(label):
                self.edition, (self.home, self.away, *_) = self.league(label, 6)
                self.pair(day, **case)
                self.assertNothing(self.edition)

    def test_ld10_two_results_and_a_replay(self):
        a, b, c, d = self.teams[2:6]
        for home, away, days, status in ((a, b, 3, "finished"), (c, d, 73, "canceled"), (d, c, 60, "awarded")):
            self.match(self.edition, home, away, date(2026, 9, 20), status, score=(3, 0))
            self.match(self.edition, home, away, date(2026, 9, 20) + timedelta(days=days), score=(1, 2))
        self.assertNothing(self.edition)

    def test_ld11_the_row_says_more_than_a_date(self):
        gone, stays = self.pair(date(2026, 11, 5), 39, "14")
        self.x("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute) VALUES (%s, %s, %s, 0, 'goal', 9)", SEASON, gone, self.home)
        other = self.match(self.edition, self.teams[2], self.teams[3], date(2026, 11, 5), "postponed", round="14")
        moved = self.match(self.edition, self.teams[2], self.teams[3], date(2026, 12, 14), round="14")
        done = self.settle()
        self.assertEqual((done["found"], done["merged"], [(h["gone"], h["stays"]) for h in done["held"]]), (2, 1, [(gone, stays)]), done)
        self.assertGone(other, moved)
        self.assertIsNotNone(self.one("SELECT 1 FROM core.matches WHERE id = %s", gone))

    def test_ld12_a_night_of_our_calculations_holds_nothing(self):
        from vega import dated_players, forecast, ml_observations, power
        self.once(self.edition, self.teams)
        with contextlib.redirect_stdout(io.StringIO()):
            power.refresh_elo(self.db)
        gone = self.match(self.edition, self.home, self.away, date(2027, 1, 5), "not_started", round="60")
        with contextlib.redirect_stdout(io.StringIO()):
            forecast.refresh(self.db, SEASON)
            dated_players.start_round()
            dated_players.drain(self.db)
            ml_observations.seed_initial_schedule_observations(self.db)
        self.assertTrue(self.one("SELECT count(*) FROM ml_shadow.fixture_schedule_revisions WHERE match_id = %s", gone))
        self.x("""INSERT INTO agg.match_forecast_log(match_id, season_id, home_win, draw, away_win, home_goals, away_goals, rho, home_elo, away_elo, home_form, away_form,
                                                     model_version, kickoff_at, first_computed_at, computed_at)
                  VALUES (%s, 2026, 0.45, 0.25, 0.30, 1.5, 1.2, -0.02, 1550, 1500, 0.1, 0.0, 'v2', '2027-01-05T18:00Z', '2027-01-02T12:00Z', '2027-01-04T12:00Z')""", gone)
        self.x("INSERT INTO core.match_h2h(season_id, match_id, home_wins, draws, away_wins) VALUES (%s, %s, 1, 2, 3)", SEASON, gone)
        player = self.one("INSERT INTO core.players(name) VALUES ('Probable') RETURNING id")
        self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (%s, %s, %s, %s, true)", SEASON, gone, self.home, player)
        self.x("INSERT INTO ops.match_watch(match_id) VALUES (%s)", gone)
        self.x("UPDATE core.matches SET status = 'postponed' WHERE id = %s", gone)
        stays = self.match(self.edition, self.home, self.away, date(2027, 2, 9), "not_started", round="60")
        done = self.settle()
        self.assertEqual((done["merged"], done["held"]), (1, []), done)
        self.assertGone(gone, stays)
        self.assertEqual(self.one("SELECT count(*) FROM agg.match_forecast_log"), 0)  # the forecast of a date that never came
        self.assertEqual(self.one("SELECT count(*) FROM core.lineup_players WHERE match_id = %s", stays), 0)

    def test_ld13_the_next_calendar_does_not_bring_it_back(self):
        from vega.normalize import EntityRef, NormalizedFamily
        from vega.store import Store
        gone, stays = self.pair(date(2026, 11, 5), 60, "14", "not_started")
        name = lambda kind, entity: self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type = %s AND provider = 'pitchapi' AND entity_id = %s AND is_current", kind, entity)  # noqa: E731
        old, new, home, away = name("match", gone), name("match", stays), name("team", self.home), name("team", self.away)
        self.assertEqual(self.settle()["merged"], 1)
        rows = [{"id": old, "home_team_id": home, "away_team_id": away, "match_date": date(2026, 11, 5), "status": "postponed"},
                {"id": new, "home_team_id": home, "away_team_id": away, "match_date": date(2027, 1, 4), "status": "not_started"}]
        found = Store(self.db).save_matches(NormalizedFamily(rows={"core.matches": rows}, references=[EntityRef("team", home, {"name": "A"}), EntityRef("team", away, {"name": "B"})]), self.edition, family="league_matches")
        self.assertEqual((found, self.ids(self.edition)), ([stays, stays], {stays}))
        self.assertEqual(self.x("SELECT match_date::text, status::text FROM core.matches WHERE id = %s", stays).fetchone(), ("2027-01-04", "not_started"))

    def test_ld16_the_cups_of_the_public_files(self):
        self.edition, (self.home, self.away, *_) = self.league("FA Cup", 6, cup_key="open-matchday:ENG_CUP_fa-cup:2026/2027")
        self.pair(date(2026, 11, 5), 30, "2")
        self.assertNothing(self.edition)


class KnownOnce(Base):
    """LD-5 to LD-8, LD-14: the provider gave a match a new key with its new date, and no round says so. Opta has it once."""

    def league_of(self, name="Saudi", clubs=6):
        """A league Opta has whole: (edition, clubs, {(host, guest): match}). The first of January's matches are to come."""
        edition, teams = self.league(name, clubs)
        held = self.once(edition, teams, date(2026, 11, 1), by="both")
        self.x("""UPDATE core.matches SET status = 'not_started', home_score = NULL, away_score = NULL, first_finished_at = NULL
                  WHERE competition_season_id = %s AND match_date > '2026-12-26'""", edition)
        self.arrived(held.values(), 60)
        self.published(0)
        return edition, teams, held

    def arrived(self, matches, days):
        """The provider gave these rows their key so many days ago."""
        self.x("UPDATE core.provider_ids SET updated_at = now() - %s * interval '1 day' WHERE entity_type = 'match' AND entity_id = ANY(%s)", days, list(matches))

    def published(self, days, status="ok"):
        """Opta's calendar the import read last was published so many days ago."""
        self.x("""INSERT INTO ops.panna_sync_state(release_tag, asset_name, asset_updated_at, status) VALUES ('opta-latest', 'opta_fixtures.parquet', now() - %s * interval '1 day', %s)
                  ON CONFLICT (release_tag, asset_name) DO UPDATE SET asset_updated_at = EXCLUDED.asset_updated_at, status = EXCLUDED.status""", days, status)

    def beside(self, edition, match, days, status="postponed", **more):
        """The date the match had, or was given, in a row of its own."""
        home, away, day = self.x("SELECT home_team_id, away_team_id, match_date FROM core.matches WHERE id = %s", match).fetchone()
        return self.match(edition, home, away, day + timedelta(days=days), status, **more)

    def moved(self, edition, match, days):
        """A match to come given another date: the provider's new row, which Opta has, and the former one, which it has no more."""
        self.x("DELETE FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'opta' AND entity_id = %s", match)
        return self.beside(edition, match, days, "not_started", by="both")

    def test_ld5_ld6_a_round_given_new_dates(self):
        edition, teams, held = self.league_of()
        matches = list(held.values())
        # As in Saudi Arabia (played + postponed, to come + postponed, to come twice) and in Argentina (brought forward).
        pairs = {self.beside(edition, matches[9], -21): matches[9], self.beside(edition, matches[4], 3): matches[4],
                 self.beside(edition, matches[25], -22): matches[25], matches[26]: self.moved(edition, matches[26], -28), matches[27]: self.moved(edition, matches[27], -28)}
        self.assertEqual({(p["gone"], p["stays"]) for p in self.settle(dry_run=True)["pairs"]}, set(pairs.items()))
        done = self.settle()
        self.assertEqual((done["found"], done["merged"], done["held"], done["unsure"]), (5, 5, [], []), done)
        for gone, stays in pairs.items():
            self.assertGone(gone, stays)
        self.assertEqual(self.ids(edition), {*matches, *pairs.values()} - set(pairs))
        self.assertNothing(edition)

    def test_ld6_two_dates_that_came_in_one_import(self):
        """Saudi Arabia, 26 December: the row to leave has the higher number in 27 pairs of 27, and says nothing by it. Opta has had time to follow."""
        edition, teams, held = self.league_of()
        stays = list(held.values())[26]
        gone = self.beside(edition, stays, 28, "not_started")
        why = lambda: [(p["gone"], p["why"]) for p in self.assertNothing(edition)["unsure"]]  # noqa: E731
        doubt = [(gone, "OPTA_MAY_NOT_HAVE_FOLLOWED")]
        self.assertEqual(why(), doubt)  # it came today
        for label, row, calendar, status in (("six days before Opta's last calendar", 6, 0, "ok"), ("a month ago, and Opta's calendar is as old", 30, 29, "ok"),
                                             ("a month ago, and the import failed", 30, 0, "error")):
            with self.subTest(label):
                self.arrived([gone], row)
                self.published(calendar, status)
                self.assertEqual(why(), doubt)
        self.x("DELETE FROM ops.panna_sync_state")
        self.assertEqual(why(), doubt)  # no calendar was ever read
        self.arrived([gone], 8)
        self.published(0)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(gone, stays)
        self.assertEqual(self.x("SELECT match_date::text FROM core.matches WHERE id = %s", stays).fetchone(), self.x("SELECT (date '2026-11-01' + 7 * 8)::text").fetchone())

    def test_ld7_ld8_clubs_that_meet_twice_at_home(self):
        """The A-League, Croatia: Opta has the two meetings, whatever their dates and even one of them postponed."""
        edition, teams, held = self.league_of("A-League")
        matches = list(held.values())
        for match, days, status in ((matches[3], 40, "not_started"), (matches[26], 30, "not_started"), (matches[25], -40, "postponed"), (matches[8], 10, "postponed")):
            self.beside(edition, match, days, status, by="both")
        self.assertNothing(edition)

    def test_ld8_what_opta_does_not_say(self):
        """Nothing goes; what looks alike is said."""
        def unknown(edition, held):  # Opta has not the clubs' other matches around those dates
            self.x("DELETE FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'opta' AND entity_id = %s", list(held.values())[24])
        cases = {
            "Opta has the date that came first": (25, dict(days=-20, status="not_started"), None, 1),
            "a play-off entered after the season": (4, dict(days=40, status="not_started"), None, 0),
            "a play-off entered days after the match": (4, dict(days=10, status="not_started"), None, 0),
            "a play-off postponed": (4, dict(days=30), None, 0),
            "two months away": (25, dict(days=-46), None, 0),
            "both postponed": (25, dict(days=-20), lambda e, held: self.x("UPDATE core.matches SET status = 'postponed' WHERE id = %s", list(held.values())[25]), 0),
            "Opta has the former date": (25, dict(days=-20, by="opta"), None, 0),
            "Opta has neither": (25, dict(days=-20), lambda e, held: self.x("DELETE FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'opta' AND entity_id = %s", list(held.values())[25]), 0),
            "Opta's calendar has a hole": (25, dict(days=-20), unknown, 1),
        }
        for label, (index, case, change, unsure) in cases.items():
            with self.subTest(label):
                edition, teams, held = self.league_of(label)
                if change:
                    change(edition, held)
                self.arrived([self.beside(edition, list(held.values())[index], **case)], 0 if "came first" in label else 30)
                self.assertEqual(len(self.assertNothing(edition)["unsure"]), unsure)
                self.x("DELETE FROM core.provider_ids WHERE entity_type = 'match'")

    def test_ld14_one_pair_refused(self):
        edition, teams, held = self.league_of()
        matches = list(held.values())
        blocked, free = self.beside(edition, matches[9], -21), self.beside(edition, matches[26], -28)
        self.x("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute) VALUES (%s, %s, %s, 0, 'goal', 9)", SEASON, blocked, teams[0])
        done = self.settle()
        self.assertEqual((done["found"], done["merged"], [h["gone"] for h in done["held"]]), (2, 1, [blocked]), done)
        self.assertGone(free, matches[26])


class Nightly(Base):
    """LD-15: after Opta's import, every night."""

    def setUp(self):
        super().setUp()
        self.edition, teams = self.league("Liga MX", 4)
        self.ours = self.match(self.edition, *teams[:2], date(2026, 12, 3), score=(2, 1))
        self.theirs = self.match(self.edition, *teams[:2], date(2026, 12, 3), score=(2, 1), by="opta")

    def run_cli(self, *argv, result=None):
        from vega.panna import __main__ as cli
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, "run_sync", return_value=dict(result or {"status": "ok", "errors": 0, "identity_source": "disabled", "assets_processed": 1, "calendar_ready": True})) as sync:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["--database-url", DSN, "--calc-database-url", DSN, *argv])
        self.synced = sync
        lines = [line for line in out.getvalue().splitlines() if line.startswith("{")]
        return code, out.getvalue(), json.loads(lines[-1]) if lines and lines[-1].endswith("}") else None

    def test_incomplete_or_empty_sync_does_not_run_destructive_repairs(self):
        before = self.state()
        for status, errors, assets in (("partial", 1, 0), ("ok", 1, 1), ("ok", 0, 0), ("degraded", 0, 1)):
            with self.subTest(status=status, errors=errors, assets=assets):
                _, _, done = self.run_cli("--mode", "sync", result=dict(status=status, errors=errors, assets_processed=assets,
                                                                        identity_source="disabled"))
                self.assertEqual(self.state(), before)
                self.assertFalse({"fixture_doubles", "club_doubles", "replaced_ties", "player_doubles"} & done.keys())

    def test_blocked_native_precheck_leaves_the_calendar_whole(self):
        from vega.panna import __main__ as cli
        before = self.state()
        with patch("vega.panna.sync._native_guard_ok", return_value=False) as guard, \
                patch("vega.panna.sync.discover_github_assets") as discover, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["--database-url", DSN, "--calc-database-url", DSN, "--mode", "sync",
                             "--native-identity", "--report-identity-separately"])
        self.assertEqual((guard.call_count, discover.call_count, code), (1, 0, 1))
        self.assertEqual(self.state(), before)

    def test_an_unproven_calendar_does_not_authorise_cleanup(self):
        before = self.state()
        for ready in (False, None, "true", 1, "missing"):
            with self.subTest(ready=ready):
                summary = {"status": "ok", "errors": 0, "identity_source": "disabled", "assets_processed": 1}
                if ready != "missing":
                    summary["calendar_ready"] = ready
                with patch("vega.panna.fixture_doubles.after_import") as cleanup:
                    self.run_cli("--mode", "sync", result=summary)
                    cleanup.assert_not_called()
                self.assertEqual(self.state(), before)

    def test_ld15_after_the_import(self):
        code, _, result = self.run_cli("--mode", "sync")
        self.assertEqual((code, result["fixture_doubles"]["merged"], result["errors"]), (0, 1, 0))
        self.assertGone(self.theirs, self.ours)
        before = self.state()
        self.assertEqual(self.run_cli("--mode", "sync")[2]["fixture_doubles"]["merged"], 0)
        self.assertEqual(self.state(), before)

    def test_ld15_not_when_the_import_wrote_nothing(self):
        for argv, result in ((("--mode", "dry-run"), None), (("--mode", "sync"), {"status": "locked", "errors": 0, "assets_processed": 0})):
            before = self.state()
            self.run_cli(*argv, result=result)
            self.assertEqual(self.state(), before)

    def test_ld15_ld18_a_disabled_or_unauthorized_merge_changes_nothing(self):
        before = self.state()
        for why, guard in (
            ("off", patch.dict(os.environ, {"V2_FIXTURE_DOUBLES": "off"})),
            ("no_calculator_access", patch("vega.panna.fixture_doubles._can_delete_agg", return_value=False)),
        ):
            with self.subTest(why), guard:
                code, _, result = self.run_cli("--mode", "sync")
                self.assertEqual((code, result["errors"], result["fixture_doubles"], self.state()), (0, 0, {"status": why}, before))

    def test_ld17_too_many_rows_to_leave(self):
        """More than a night has ever had to take out: a wrong reading, not doubles. Nothing goes, and the alarm rings."""
        before = self.state()
        with patch("vega.panna.fixture_doubles.AT_MOST", 0):
            code, out, result = self.run_cli("--mode", "sync")
            self.assertEqual((code, result["errors"], result["status"], result["fixture_doubles"]), (1, 1, "partial", {"status": "too_many", "found": 1, "merged": 0, "held": 0, "unsure": 0}), out)
            self.assertIn('"event": "fixture_doubles", "status": "too_many", "found": 1', out)
            self.assertEqual(self.run_cli("--mode", "repair-fixture-doubles")[0], 1)
            self.assertEqual(self.state(), before)
            # The owner has read the list and says how many.
            self.assertEqual(self.run_cli("--mode", "repair-fixture-doubles", "--at-most", "1")[0], 0)
        self.assertGone(self.theirs, self.ours)

    def test_ld15_an_error_is_counted_and_the_import_stands(self):
        with patch("vega.panna.fixture_doubles.settle_fixture_doubles", side_effect=psycopg.OperationalError("lost")):
            code, out, result = self.run_cli("--mode", "sync")
        self.assertEqual((code, result["errors"], result["status"], result["assets_processed"]), (1, 1, "partial", 1), out)

    def test_ld15_the_command(self):
        before = self.state()
        code, out, _ = self.run_cli("--mode", "repair-fixture-doubles", "--dry-run")
        plan = json.loads(out)
        self.assertEqual((code, plan["found"], plan["merged"], plan["leagues"]), (0, 1, 0, {"Liga MX 2026/2027": 1}))
        self.assertEqual((plan["pairs"][0]["gone"], plan["pairs"][0]["stays"], self.state()), (self.theirs, self.ours, before))
        code, out, _ = self.run_cli("--mode", "repair-fixture-doubles")
        self.assertEqual((code, json.loads(out)["merged"]), (0, 1))


if __name__ == "__main__":
    unittest.main()
