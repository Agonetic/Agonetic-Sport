"""A club stored under two records becomes one, with its matches (docs/audits/2026-12-27/FAILURE_MODES_CLUB_TWO_RECORDS.md, CD-1 to CD-13).

A disposable PostgreSQL 18, the collector's and the calculator's own roles, the night's own command, the store that reads the
calendars and the calculator that makes the tables. Written before the code."""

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
STATE = ("SELECT id, match_date::text, home_team_id, away_team_id, home_score, away_score, archive_key, revision, updated_at FROM core.matches ORDER BY id",
         "SELECT entity_type::text, provider::text, provider_key, entity_id, is_current FROM core.provider_ids ORDER BY 1, 2, 3",
         "SELECT old_match_id, match_id FROM core.match_redirects ORDER BY 1",
         "SELECT id, name, merged_into, updated_at FROM core.teams ORDER BY id")
DAY = date(2025, 10, 2)


@unittest.skipUnless(psycopg and DSN and is_disposable_local_dsn(DSN), "requires a disposable local PostgreSQL 18 (VEGA_V2_PANNADATA_E2E_DSN)")
class DoublesDatabase(unittest.TestCase):
    def setUp(self):
        self.db = fresh(DSN)
        self.db.autocommit = True
        self.addCleanup(self.db.close)
        self.keys = 0

    def x(self, query, *values):
        return self.db.execute(query, values or None)

    def one(self, query, *values):
        found = self.x(query, *values).fetchone()
        return found and found[0]

    def key(self, kind, provider, entity, name=None, current=True):
        self.keys += 1
        name = name or (f"{kind[0]}_{self.keys:06d}" if provider == "pitchapi" else f"o{self.keys}")
        self.x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES (%s, %s, %s, %s, %s)", kind, provider, name, entity, current)
        return name

    @contextlib.contextmanager
    def roles(self):
        with psycopg.connect(DSN, autocommit=True) as calc, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            calc.execute("SET ROLE vega_calc")
            self.x("SET ROLE vega_collect")
            try:
                yield calc
            finally:
                self.x("RESET ROLE")


class Base(DoublesDatabase):
    def setUp(self):
        super().setUp()
        for code in ("IRL", "TUR"):
            self.x("INSERT INTO core.countries(code) VALUES (%s) ON CONFLICT DO NOTHING", code)
        for season in (2021, 2025, 2026):
            self.x("INSERT INTO core.seasons(id, label) VALUES (%s, %s) ON CONFLICT DO NOTHING", season, f"{season}/{season + 1}")
            self.x("SELECT core.ensure_season_partitions(%s)", season)

    def league(self, name, season):
        comp = self.one("INSERT INTO core.competitions(name) VALUES (%s) RETURNING id", name)
        self.key("competition", "pitchapi", comp)
        return self.one("INSERT INTO core.competition_seasons(competition_id, season_id, native_label) VALUES (%s, %s, %s) RETURNING id", comp, season, f"{season}/{season + 1}")

    def club(self, name, country=None, **keys):
        found = self.one("INSERT INTO core.teams(name, country_code) VALUES (%s, %s) RETURNING id", name, country)
        for provider, key in keys.items():
            self.key("team", provider, found, key)
        return found

    def match(self, edition, home, away, day, score, by):
        """`by`: whose row it is, « pitchapi », « opta », « both » or « archive » (no provider's key, the archive's own)."""
        season = self.one("SELECT season_id FROM core.competition_seasons WHERE id = %s", edition)
        found = self.one("""INSERT INTO core.matches(competition_season_id, season_id, match_date, home_team_id, away_team_id, status, home_score, away_score, source, first_finished_at,
                                                     archive_key, archive_position)
                            VALUES (%s, %s, %s, %s, %s, 'finished', %s, %s, %s, now(), %s, %s) RETURNING id""",
                         edition, season, day, home, away, *score, {"archive": "worldclub", "opta": "opta"}.get(by, "pitchapi"),
                         *((f"g:tur-sueperlig:{day}:{home}-{away}", 7) if by == "archive" else (None, None)))
        for provider in {"both": ("pitchapi", "opta"), "archive": ()}.get(by, (by,)):
            self.key("match", provider, found)
        return found

    def play(self, home, away, day, score, name=None):
        """A finished match with an optional round stored as the collector stores it."""
        from vega.store import round_stage
        match = self.match(self.edition, home, away, day, score, "pitchapi")
        if name:
            found = self.one("""INSERT INTO core.rounds(competition_season_id, name, stage) VALUES (%s, %s, %s)
                                ON CONFLICT (competition_season_id, name) DO UPDATE SET name = EXCLUDED.name RETURNING id""", self.edition, name, round_stage(name))
            self.x("UPDATE core.matches SET round_id = %s WHERE id = %s", found, match)
        return match

    def told(self, match, home, away, minute):
        """What a provider says of a match: elevens, goals and shots."""
        # The positive control describes the same observations on both
        # records. Conflicting team statistics are exercised separately.
        season, day = self.x("SELECT season_id, match_date FROM core.matches WHERE id = %s", match).fetchone()
        for i in range(4):
            label = f"Player {day}-{i}"
            player = self.one("SELECT id FROM core.players WHERE name=%s", label)
            if player is None:
                player = self.one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", label)
            team = home if i % 2 == 0 else away
            self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number) VALUES (%s, %s, %s, %s, true, %s)", season, match, team, player, i + 1)
            self.x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals) VALUES (%s, %s, %s, %s, 90, %s)", season, match, team, player, 0)
            if i < 2:
                self.x("INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, minute, player_id, outcome, x, y) VALUES (%s, %s, %s, %s, %s, %s, %s, 'saved', 90, 50)",
                       season, match, team, i, f"{match}-{i}", minute + i, player)
        for team, side in ((home, "home"), (away, "away")):
            self.x("INSERT INTO core.team_match_stats(season_id, match_id, team_id, period, total_shots) VALUES (%s, %s, %s, 'all', %s)", season, match, team, minute)

    def settle(self, dry_run=False):
        from vega.panna.club_doubles import settle_club_doubles
        with self.roles() as calc:
            return settle_club_doubles(self.db, calc, dry_run=dry_run)

    def state(self):
        return [self.x(query).fetchall() for query in STATE]

    def asked(self):
        return [edition for (edition,) in self.x("SELECT competition_season_id FROM ops.dirty_scopes WHERE scope_kind = 'competition_season'").fetchall()]

    def calculate(self):
        from vega import calculator
        with self.roles() as calc:
            calculator.process_dirty(calc)

    def table(self, edition):
        """The table the calculator makes: {club: (played, points)}."""
        self.calculate()
        return {club: (played, points) for club, played, points in self.x("SELECT team_id, played, points FROM agg.standings WHERE competition_season_id = %s", edition)}

    def dirty(self, edition):
        self.x("""INSERT INTO ops.dirty_scopes(scope_kind, competition_season_id) VALUES ('competition_season', %s) ON CONFLICT DO NOTHING""", edition)

    def assertNothing(self, **said):
        before = self.state()
        done = self.settle()
        self.assertEqual(done["joined"], 0, done)
        self.assertEqual(self.state(), before)
        for name, value in said.items():
            self.assertEqual(len(done[name]), value, done)
        return done


class Rovers(Base):
    """Shamrock Rovers: one PitchAPI key in the Irish league, another in the Conference League."""

    def setUp(self):
        super().setUp()
        self.cup, self.home_league = self.league("Conference League", 2025), self.league("Premier Division", 2025)
        self.stays = self.club("Shamrock Rovers FC", "IRL", pitchapi="t_4YIcUe", opta="rovers")
        self.gone = self.club("Shamrock Rovers", None, pitchapi="t_03vYx2")
        self.others = [self.club(f"Club {i}", None, pitchapi=f"t_club{i}", opta=f"club{i}") for i in range(6)]
        for i, other in enumerate(self.others[:4]):
            self.match(self.home_league, self.stays, other, DAY + timedelta(days=3 + i), (1, 0), "both")
        self.match(self.home_league, self.others[4], self.others[5], DAY, (1, 1), "both")

    def games(self, n=6, scores=((0, 2), (1, 1), (3, 1), (0, 0), (1, 4), (2, 0)), *, start=0):
        """The same matches from the two providers, each under its own record of the club: [(PitchAPI's row, Opta's row)]."""
        out = []
        for i, (other, score) in enumerate(zip(self.others[start:n], scores[start:n]), start):
            day, home = DAY + timedelta(days=21 * i + 1), i % 2 == 0
            rows = [self.match(self.cup, *((club, other) if home else (other, club)), day, score, by) for club, by in ((self.gone, "pitchapi"), (self.stays, "opta"))]
            out.append(tuple(rows))
        return out


class OverlapSafety(Rovers):
    def alter_status(self, match, status):
        self.x("SET vega.identity_correction = 'on'")
        self.x("UPDATE core.matches SET status=%s, home_score=NULL, away_score=NULL, first_finished_at=NULL WHERE id=%s", status, match)
        self.x("RESET vega.identity_correction")

    def test_conflicting_status_holds_whole_club_in_either_direction(self):
        games = self.games(4, scores=((0, 2), (1, 1), (3, 1), (2, 1)))
        for match in games[-1]:
            for status in ("canceled", "suspended"):
                with self.subTest(match=match, status=status):
                    self.alter_status(match, status)
                    before = self.state()
                    plan, done = self.settle(dry_run=True), self.settle()
                    self.assertEqual(self.state(), before)
                    self.assertEqual((plan["matches"], len(plan["held"]), done["joined"], done["matches"]), (0, 1, 0, 0))
            self.x("UPDATE core.matches SET status='finished', home_score=2, away_score=1, first_finished_at=now() WHERE id=%s", match)

    def test_postponement_and_final_are_previewed_then_merged_as_four(self):
        kept, finished = self.games(4, scores=((0, 2), (1, 1), (3, 1), (2, 1)))[-1]
        self.alter_status(kept, "postponed")
        plan, done = self.settle(dry_run=True), self.settle()
        self.assertEqual((plan["matches"], done["matches"], done["held"]), (4, 4, []))
        self.assertEqual(self.x("SELECT status::text,home_score,away_score FROM core.matches WHERE id=ANY(%s)", [kept, finished]).fetchall(),
                         [("finished", 2, 1)])

    def test_the_first_half_and_the_full_match_survive_once(self):
        (keeper, loser), *_ = self.games(4)
        for match, team, period, shots in [(keeper, self.gone, "all", 10), (loser, self.stays, "all", 10), (loser, self.stays, "first_half", 4)]:
            self.x("INSERT INTO core.team_match_stats(season_id, match_id, team_id, period, total_shots) VALUES (2025,%s,%s,%s,%s)", match, team, period, shots)
        self.assertEqual(self.settle()["joined"], 1)
        self.assertNothing()
        self.assertEqual(self.x("""SELECT period::text,total_shots FROM core.team_match_stats WHERE season_id=2025
                                   AND match_id=ANY(%s) ORDER BY 1""", [keeper, loser]).fetchall(), [("all", 10), ("first_half", 4)])

    def test_conflicting_period_stats_block_the_entire_club(self):
        (keeper, loser), *_ = self.games(4)
        for match, team, shots in [(keeper, self.gone, 10), (loser, self.stays, 4)]:
            self.x("""INSERT INTO core.team_match_stats(season_id, match_id, team_id, period, total_shots)
                      VALUES (2025,%s,%s,'first_half',%s)""", match, team, shots)
        before = self.state()
        for dry in (True, False):
            done = self.settle(dry_run=dry)
            self.assertEqual((len(done["held"]), done["matches"]), (1, 0))
            self.assertEqual(self.state(), before)

    def test_blocker_beyond_display_sample(self):
        ids = []
        for i in range(41):
            other = self.club(f"Opponent {i}")
            for team, source in ((self.gone, "pitchapi"), (self.stays, "opta")):
                protected = self.match(self.cup, team, other, DAY + timedelta(days=10+5*i), (1, 0), source)
            ids.append(protected)
        before = self.state()
        for match in [ids[0], ids[39], ids[40]]:
            with patch("vega.sources.open_matchday_history.WITHDRAWN_IDS", frozenset({match})):
                plan = self.settle(dry_run=True)
            self.assertEqual(self.state(), before)
            self.assertEqual(len(plan["held"]), 1)
            self.assertTrue(plan["held"][0]["why"])
            self.assertEqual(plan["matches"], 0)

    def test_new_source_on_a_matching_fixture_holds_the_rotation(self):
        from vega.panna import reconcile

        pitch, opta = self.games(4)[0]
        drain = reconcile._drain_fixture_agg_pending

        def add_source(*args):
            with psycopg.connect(DSN) as collector:
                collector.execute(
                    """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                       VALUES ('match', 'opta', 'late-match', %s, true) ON CONFLICT DO NOTHING""", (pitch,),
                )
            return drain(*args)

        with patch.object(reconcile, "_drain_fixture_agg_pending", side_effect=add_source):
            result = self.settle()
        self.assertEqual((result["joined"], len(result["held"])), (0, 1))
        self.assertIn("Concurrent match source", result["held"][0]["why"])
        self.assertEqual(self.one("SELECT count(*) FROM core.matches WHERE id = ANY(%s)", [pitch, opta]), 2)
        self.assertIsNone(self.one("SELECT merged_into FROM core.teams WHERE id = %s", self.gone))

    def test_incomplete_aggregate_drain_before_commit(self):
        self.games(4)
        before = self.state()

        def incomplete(conn, calc, summary):
            summary["status"] = "incomplete"

        with patch("vega.panna.reconcile._drain_fixture_agg_pending", side_effect=incomplete):
            done = self.settle()
        self.assertEqual(self.state(), before)
        self.assertEqual((done["joined"], done["matches"], done["status"]), (0, 0, "incomplete"))
        self.assertEqual(self.settle()["joined"], 1)

    def test_undated_rematches_hold_the_pair_in_both_modes(self):
        self.games(3)
        for club, by in ((self.gone, "pitchapi"), (self.stays, "opta")):
            match = self.match(self.cup, club, self.others[0], DAY, (0, 0), by)
            self.alter_status(match, "postponed")
            self.x("UPDATE core.matches SET match_date=NULL WHERE id=%s", match)
        for mode in (True, False):
            with self.subTest(dry_run=mode):
                result = self.settle(dry_run=mode)
                self.assertEqual((result["joined"], len(result["held"])), (0, 1))
        self.assertIsNone(self.one("SELECT merged_into FROM core.teams WHERE id=%s", self.gone))

    def test_an_overlapping_rotation_resumes_the_recorded_match_reviews(self):
        from vega.panna import club_doubles, identity_cli
        from vega.panna.reconcile import record_review

        games = self.games(3)
        for ours, theirs in games:
            record_review(self.db, "match", "opta", str(theirs), "Rovers", [ours, theirs], "CROSS_PROVIDER_DUPLICATE_MATCH")

        def overlap(conn, **options):
            with psycopg.connect(DSN, autocommit=True) as collector:
                collector.execute("SET ROLE vega_collect")
                first = identity_cli.rotate_team_key(collector, **options)
                self.assertEqual(first["overlapping_fixtures_merged"], 3)
            return identity_cli.rotate_team_key(conn, **options)

        with patch.object(club_doubles, "rotate_team_key", overlap):
            done = self.settle()
        self.assertEqual((done["status"], done["joined"]), ("ok", 0))
        self.assertEqual(self.one("SELECT count(*) FROM ops.club_merge_cleanup"), 0)
        self.assertCountEqual(self.x("SELECT resolved_entity_id FROM ops.identity_review WHERE entity_type='match'").fetchall(),
                              [(ours,) for ours, _ in games])

    def test_cleanup_retries_after_commit_without_remerging(self):
        from vega.panna import identity_cli
        self.games(4)
        with patch.object(identity_cli, "_rekey_and_purge_rotated_team_agg",
                          return_value={"ok": False, "rows_deleted": 0, "rows_rekeyed": 0, "residual_agg_tables": ["team_index.team_id"]}):
            done = self.settle()
        self.assertEqual((done["status"], done["joined"], done["matches"]), ("incomplete", 1, 4))
        with patch.object(identity_cli, "_rekey_and_purge_rotated_team_agg", wraps=identity_cli._rekey_and_purge_rotated_team_agg) as retry:
            self.settle(dry_run=True)
            retry.assert_not_called()
            self.assertEqual(self.settle()["joined"], 0)
            retry.assert_called_once()
            self.assertNothing()
            retry.assert_called_once()


class RotatedAggregates(Rovers):
    def rotate(self):
        from vega.panna.identity_cli import rotate_team_key
        with self.roles() as calc:
            return rotate_team_key(self.db, canon_id=self.stays, dup_id=self.gone, promote_dup_key=False, calc_conn=calc)

    def test_partial_player_lists_follow_the_retained_matches(self):
        player = self.one("INSERT INTO core.players(name) VALUES ('Nolan') RETURNING id")
        match = self.match(self.cup, self.gone, self.others[0], DAY, (1, 0), "pitchapi")
        self.x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played)
                  VALUES (2025, %s, %s, %s, 90)""", match, self.gone, player)
        self.x("SELECT agg.refresh_player_list(%s)", self.cup)
        profile = "SELECT identity_team_id,latest_team_id FROM agg.player_list_editions WHERE player_id=%s"
        self.assertEqual(self.x(profile, player).fetchall(), [(self.gone, self.gone)])
        self.assertEqual(self.rotate()["status"], "ok")
        self.assertEqual(self.x(profile, player).fetchall(), [(self.stays, self.stays)])
        self.assertEqual(self.x("SELECT team_id,first_order FROM agg.player_list_teams WHERE player_id=%s", player).fetchall(),
                         [(self.stays, 1)])

    def test_the_first_appearance_survives_two_club_filter_rows(self):
        player = self.one("INSERT INTO core.players(name) VALUES ('Nolan') RETURNING id")
        self.x("""INSERT INTO agg.player_list_teams(competition_season_id,player_id,team_id,season_id,first_order)
                  VALUES (%s,%s,%s,2025,2),(%s,%s,%s,2025,5)""",
               self.cup, player, self.gone, self.cup, player, self.stays)
        self.assertEqual(self.rotate()["status"], "ok")
        self.assertEqual(self.x("SELECT team_id,first_order FROM agg.player_list_teams").fetchall(), [(self.stays, 2)])

    def test_signing_arrivals_and_club_snapshots_follow_a_rotation(self):
        one, two = self.others[:2]
        model = self.one("""INSERT INTO agg.signing_models(version,as_of,arrivals,priced,payload)
                            VALUES ('test', %s, 2, 0, '{}') RETURNING id""", DAY)
        self.x("""INSERT INTO agg.signing_arrivals(model_id,player_id,from_team_id,team_id,opened_on,line,
                                                  logit,before_share,age,gap,fee,loan,share)
                  VALUES (%s,45,%s,%s,%s,'A',1,0.2,22,10,NULL,false,0.4), (%s,46,%s,%s,%s,'D',2,0.3,25,11,NULL,true,0.6)""",
               model, one, self.gone, DAY, model, self.gone, two, DAY)
        self.x("""INSERT INTO agg.signing_clubs(team_id, data) VALUES (%s,'{"elo":1550}')""", self.gone)
        self.x("""INSERT INTO agg.signing_players(player_id, data) VALUES (45,jsonb_build_object('club',%s::int,'elo',1550))""", self.gone)
        for _ in range(2):
            result = self.rotate()
            self.assertEqual(result["status"], "ok", result.get("residual_agg_tables"))
            self.assertEqual(self.x("SELECT from_team_id,team_id,logit FROM agg.signing_arrivals ORDER BY player_id").fetchall(),
                             [(one, self.stays, 1), (self.stays, two, 2)])
            self.assertEqual(self.x("SELECT team_id,data FROM agg.signing_clubs").fetchall(), [(self.stays, {"elo": 1550})])
            self.assertEqual(self.one("SELECT data FROM agg.signing_players"), {"club": self.stays, "elo": 1550})

    def test_a_rotation_preserves_the_existing_signing_destination_and_discards_a_self_transfer(self):
        model = self.one("""INSERT INTO agg.signing_models(version,as_of,arrivals,priced,payload)
                            VALUES ('test', %s, 3, 0, '{}') RETURNING id""", DAY)
        for player, origin, destination, logit in ((41, self.others[0], self.stays, 1),
                                                    (41, self.others[0], self.gone, 2),
                                                    (42, self.gone, self.stays, 3)):
            self.x("""INSERT INTO agg.signing_arrivals(model_id,player_id,from_team_id,team_id,opened_on,line,
                                                      logit,before_share,age,gap,fee,loan,share)
                      VALUES (%s,%s,%s,%s,%s,'A',%s,0.2,22,10,NULL,false,0.4)""", model, player, origin, destination, DAY, logit)
        self.x("""INSERT INTO agg.signing_clubs(team_id, data) VALUES (%s,'{"elo":1550}'), (%s,'{"elo":1530}')""",
               self.stays, self.gone)
        self.assertEqual(self.rotate()["status"], "ok")
        self.assertEqual(self.x("SELECT team_id,data FROM agg.signing_clubs").fetchall(), [(self.stays, {"elo": 1550})])
        self.assertEqual(self.x("SELECT player_id,team_id,logit FROM agg.signing_arrivals").fetchall(), [(41, self.stays, 1)])

    def test_a_partial_season_rekey_counts_only_on_the_first_run(self):
        ed = self.league("Old League", 2021)
        self.x("""INSERT INTO agg.team_season_stats(competition_season_id,season_id,team_id,matches,
                  won,drawn,lost,goals_for,goals_against,points,clean_sheets) VALUES (%s,2021,%s,7,5,0,2,6,2,15,2)""",
               ed, self.gone)
        result = self.rotate()
        self.assertEqual(self.x("SELECT team_id,matches,points FROM agg.team_season_stats").fetchall(), [(self.stays, 7, 15)])
        self.assertEqual((result["agg_rows_rekeyed"], self.rotate()["agg_rows_rekeyed"]), (1, 0))


class TwoKeys(Rovers):
    """CD-1 to CD-8."""

    def test_cd1_cd3_cd4_cd5_one_club_one_row_a_match(self):
        games = self.games(2)
        self.assertNothing()  # Two days alone cannot prove a duplicate club.
        games += self.games(start=2)
        for ours, theirs in games[:2]:
            for row, minute in ((ours, 12), (theirs, 12)):
                self.told(row, *self.x("SELECT home_team_id, away_team_id FROM core.matches WHERE id = %s", row).fetchone(), minute)
        self.dirty(self.cup)
        self.assertEqual(self.table(self.cup)[self.others[0]], (2, 6))
        from vega.panna.identity_guard import baseline_report, require_preserved
        baseline_report(self.db, create=True)
        done = self.settle()
        report = require_preserved(self.db)
        self.x("RESET vega.native_identity_batch")
        self.assertEqual((report["opta_keys_lost"], report["batch_keys_lost"]), (0, 0))
        self.assertEqual((done["status"], done["found"], done["joined"], done["matches"], done["held"]), ("ok", 1, 1, 6, []), done)
        self.assertEqual(self.one("SELECT merged_into FROM core.teams WHERE id = %s", self.gone), self.stays)
        self.assertEqual(self.one("SELECT name FROM core.teams WHERE id = %s", self.stays), "Shamrock Rovers FC")
        self.assertEqual(self.x("SELECT provider_key, is_current FROM core.provider_ids WHERE entity_type = 'team' AND entity_id = %s AND provider = 'pitchapi' ORDER BY 2 DESC", self.stays).fetchall(),
                         [("t_4YIcUe", True), ("t_03vYx2", False)])
        self.assertEqual([self.one("SELECT api.internal_id('team', %s)", key) for key in ("t_4YIcUe", "t_03vYx2")], [self.stays, self.stays])
        for ours, theirs in games:
            self.assertEqual([self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", theirs), self.one("SELECT 1 FROM core.matches WHERE id = %s", theirs)], [ours, None])
            self.assertEqual({p for (p,) in self.x("SELECT provider::text FROM core.provider_ids WHERE entity_type = 'match' AND entity_id = %s AND is_current", ours)}, {"pitchapi", "opta"})
        ours = games[0][0]
        # Told once, by the row that stays, and under the club that stays.
        self.assertEqual([self.one(f"SELECT count(*) FROM core.{t} WHERE season_id = 2025 AND match_id = %s", ours) for t in ("shots", "lineup_players", "team_match_stats")], [2, 4, 2])
        self.assertEqual(self.one("SELECT total_shots FROM core.team_match_stats WHERE season_id = 2025 AND match_id = %s AND team_id = %s", ours, self.stays), 12)
        for table in ("shots", "lineup_players", "player_match_stats", "team_match_stats"):
            self.assertEqual(self.one(f"SELECT count(*) FROM core.{table} WHERE season_id = 2025 AND team_id = %s", self.gone), 0, table)
        self.assertEqual(self.table(self.cup), {self.stays: (6, 5), self.others[0]: (1, 3), self.others[1]: (1, 1), self.others[2]: (1, 0), self.others[3]: (1, 1), self.others[4]: (1, 3), self.others[5]: (1, 3)})
        self.assertNothing()

    def test_cd1_the_scores_count(self):
        for i, other in enumerate(self.others[:4]):
            for club, score, by in ((self.gone, (1, 0), "pitchapi"), (self.stays, (2, 0) if i else (1, 0), "opta")):
                self.match(self.cup, club, other, DAY + timedelta(days=21 * i + 1), score, by)
        self.assertNothing()

    def test_cd2_two_clubs(self):
        self.games(4)
        for label, spoil in {
            "they meet": lambda: self.match(self.home_league, self.stays, self.gone, date(2026, 3, 1), (1, 0), "pitchapi"),
            "one day, two opponents": lambda: [self.match(self.cup, club, other, date(2026, 3, 2), (1, 0), by) for club, other, by in ((self.gone, self.others[4], "pitchapi"), (self.stays, self.others[5], "opta"))],
        }.items():
            with self.subTest(label), self.db.transaction(force_rollback=True):
                spoil()
                from vega.panna.club_doubles import find_club_doubles
                self.assertEqual(find_club_doubles(self.db), [])

    def test_cd8_one_match_two_scores(self):
        self.games(4)
        for club, score, by in ((self.gone, (1, 0), "pitchapi"), (self.stays, (1, 2), "opta")):
            self.match(self.cup, club, self.others[5], date(2026, 3, 3), score, by)
        self.assertIn("CONFLICTING", self.assertNothing(held=1)["held"][0]["why"])

    def test_cd7_two_rows_of_one_provider(self):
        for i, other in enumerate(self.others[:4]):
            for club in (self.gone, self.stays):
                self.match(self.cup, club, other, DAY + timedelta(days=21 * i + 1), (1, 0), "pitchapi")
        self.assertNothing(held=1)

    def test_cd4_cd8_all_or_nothing(self):
        games = self.games()
        for label, column, value in (("another country", "country_code", "TUR"), ("a national team", "is_national", True)):
            with self.subTest(label):
                self.x(f"UPDATE core.teams SET {column} = %s WHERE id = %s", value, self.gone)
                self.assertNothing(held=1)
                self.x(f"UPDATE core.teams SET {column} = NULL WHERE id = %s", self.gone)
        with self.subTest("one row of six is protected"), patch("vega.sources.open_matchday_history.WITHDRAWN_IDS", frozenset({games[3][1]})):
            self.assertNothing(held=1)

    def _dependent_opponent(self, country):
        self.games(3)
        stays = self.club("United FC", "IRL", pitchapi="t_united", opta="united")
        gone = self.club("United", country, pitchapi="t_other")
        self.match(self.home_league, stays, self.others[0], date(2026, 5, 1), (2, 0), "both")
        for i, rival in enumerate(self.others[:3]):
            for club, by in ((gone, "pitchapi"), (stays, "opta")):
                self.match(self.cup, club, rival, date(2026, 4, 1) + timedelta(days=7 * i), (2, 1), by)
        self.joint = [self.match(self.cup, rovers, united, date(2026, 3, 2), (0, 0), by)
                      for rovers, united, by in ((self.gone, gone, "pitchapi"), (self.stays, stays, "opta"))]
        return gone, stays

    def test_a_disqualified_opponent_is_no_evidence_for_another_club(self):
        gone, stays = self._dependent_opponent("IRL")
        self.match(self.cup, gone, self.others[4], date(2026, 5, 2), (1, 0), "pitchapi")
        self.match(self.cup, stays, self.others[5], date(2026, 5, 2), (2, 1), "opta")
        self.assertEqual(self.assertNothing()["found"], 0)

    def test_a_refused_opponent_cannot_leave_one_club_playing_twice(self):
        opponent, _ = self._dependent_opponent("TUR")
        before = self.state()
        for dry in (True, False, False):
            done = self.settle(dry_run=dry)
            self.assertEqual((done["found"], done["joined"], done["matches"], len(done["held"])), (2, 0, 0, 2), done)
            self.assertEqual(self.state(), before)
        self.x("UPDATE core.teams SET country_code='IRL' WHERE id=%s", opponent)
        self.assertEqual(self.settle(dry_run=True)["matches"], 7)
        done = self.settle()
        self.assertEqual((done["joined"], done["matches"], done["held"]), (2, 7, []), done)
        self.assertEqual(self.one("SELECT count(*) FROM core.matches WHERE match_date='2026-03-02'"), 1)
        self.assertNothing()

    def test_a_late_failure_of_the_second_club_rolls_back_both(self):
        from vega.panna import reconcile

        self._dependent_opponent("IRL")
        kept, old = self.joint
        self.x("""INSERT INTO agg.match_forecast_log(match_id,season_id,home_win,draw,away_win,home_goals,away_goals,
                     rho,home_elo,away_elo,home_form,away_form,model_version,kickoff_at,first_computed_at,computed_at)
                  VALUES (%s,2025,0.45,0.25,0.30,1.5,1.2,-0.02,1550,1500,0.1,0,'v2',
                          '2026-03-02T15:00Z','2026-03-01T12:00Z','2026-03-02T01:00Z')""", old)
        before = self.state()
        merge = reconcile._execute_match_merges
        calls = 0

        def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("opponent changed during write")
            return merge(*args, **kwargs)

        with patch.object(reconcile, "_execute_match_merges", side_effect=fail_second):
            done = self.settle()
        self.assertEqual(calls, 2)
        self.assertEqual((done["joined"], done["matches"], len(done["held"])), (0, 0, 2), done)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.one("SELECT count(*) FROM ops.club_merge_cleanup"), 0)
        self.assertEqual(self.x("SELECT match_id FROM agg.match_forecast_log").fetchall(), [(old,)])
        self.assertEqual(self.settle()["joined"], 2)
        self.assertEqual(self.x("SELECT match_id FROM agg.match_forecast_log").fetchall(), [(kept,)])

    def test_cd8_one_club_refused_the_other_joined(self):
        self.games()
        other = [self.club("Breidablik UBK", None, pitchapi="t_0Nh6WP", opta="breidablik"), self.club("Breidablik", None, pitchapi="t_0SYp29")]
        self.match(self.home_league, other[0], self.others[0], date(2026, 5, 1), (1, 0), "both")
        for i, rival in enumerate(self.others[:3]):
            for club, by in ((other[1], "pitchapi"), (other[0], "opta")):
                self.match(self.cup, club, rival, date(2026, 4, 1) + timedelta(days=7 * i), (2, 1), by)
        self.x("UPDATE core.teams SET country_code = 'TUR' WHERE id = %s", self.gone)
        done = self.settle()
        self.assertEqual((done["found"], done["joined"], len(done["held"])), (2, 1, 1), done)
        self.assertEqual([self.one("SELECT merged_into FROM core.teams WHERE id = %s", club) for club in (self.gone, other[1])], [None, other[0]])


class Archive(Base):
    """The Süper Lig of 2021/22: the archive's rows first, Opta's beside for the two clubs it did not know there."""

    def setUp(self):
        super().setUp()
        self.edition = self.league("Super Lig", 2021)
        self.clubs = [self.club(f"Club {i}", "TUR", pitchapi=f"t_club{i}", opta=f"club{i}") for i in range(4)]
        self.stay = [self.club("Çaykur Rize Spor Kulübü", "TUR", pitchapi="t_1BOam4", opta="rize"), self.club("İstanbul Başakşehir Futbol Kulübü", "TUR", pitchapi="t_0vXWmF", opta="basak")]
        self.gone = [self.club("Çaykur Rizespor", None, vega="archive:turquie:caykur rizespor"), self.club("İstanbul Başakşehir", None, vega="archive:turquie:istanbul basaksehir")]
        self.rows, day = [], date(2021, 8, 13)
        everyone = [*self.clubs, *self.stay]
        for i, (home, away) in enumerate((h, a) for h in everyone for a in everyone if h != a):
            score, day = ((2, 1), (0, 0), (1, 3))[i % 3], day + timedelta(days=2)
            known = home in self.clubs and away in self.clubs
            theirs = self.match(self.edition, home, away, day, score, "opta")
            self.told(theirs, home, away, 10)
            if known:
                self.x("UPDATE core.matches SET archive_key = %s WHERE id = %s", f"g:tur-sueperlig:{day}:{home}-{away}", theirs)
            elif score != (0, 0):  # an archive of goals has no goalless match
                old = dict(zip(self.stay, self.gone))
                self.rows.append((self.match(self.edition, old.get(home, home), old.get(away, away), day, score, "archive"), theirs))

    def test_cd5_cd6_cd9_two_clubs_and_the_archive_s_rows(self):
        self.dirty(self.edition)
        before = self.table(self.edition)
        self.assertEqual((len(before), before[self.clubs[0]][0] > 10), (8, True), before)
        keys = dict(self.x("SELECT id, archive_key FROM core.matches WHERE archive_key IS NOT NULL").fetchall())
        self.assertEqual(self.settle(dry_run=True)["matches"], len(self.rows))
        done = self.settle()
        self.assertEqual((done["found"], done["joined"], done["matches"], done["held"]), (2, 2, len(self.rows), []), done)
        self.assertEqual([self.one("SELECT merged_into FROM core.teams WHERE id = %s", club) for club in self.gone], self.stay)
        self.assertEqual(self.one("SELECT count(*) FROM core.matches WHERE competition_season_id = %s", self.edition), 30)
        for gone, stays in self.rows:
            self.assertEqual([self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", gone), self.one("SELECT 1 FROM core.matches WHERE id = %s", gone)], [stays, None])
            self.assertEqual(self.x("SELECT archive_key, archive_position FROM core.matches WHERE id = %s", stays).fetchone(), (keys[gone], 7))
            self.assertEqual(self.one("SELECT count(*) FROM core.lineup_players WHERE season_id = 2021 AND match_id = %s", stays), 4)
        self.assertEqual(self.x("SELECT entity_id, is_current FROM core.provider_ids WHERE provider_key = 'archive:turquie:caykur rizespor'").fetchone(), (self.stay[0], True))
        self.assertEqual({played for played, _ in self.table(self.edition).values()}, {10})
        self.assertEqual(set(self.table(self.edition)), {*self.clubs, *self.stay})
        self.assertNothing()


class PastTable(Archive):
    """CD-13: production, 27 December 2026. The rows had left, and the table of Conference League 2023/24 still counted them: a past season's
    table is asked for once, at the very end, and nothing asked again."""

    test_cd5_cd6_cd9_two_clubs_and_the_archive_s_rows = None  # Archive's own

    def setUp(self):
        super().setUp()
        self.dirty(self.edition)
        self.late = self.table(self.edition)

    def forget(self):
        """The clubs are joined; the request for the table is lost."""
        self.assertEqual(self.settle()["joined"], 2)
        self.x("DELETE FROM ops.dirty_scopes")
        self.assertEqual(self.table(self.edition)[self.clubs[0]], self.late[self.clubs[0]])

    def test_cd13_the_next_run_asks_for_a_table_left_late(self):
        self.forget()
        plan = self.settle(dry_run=True)
        self.assertEqual(([t["edition"] for t in plan["tables"]], plan["tables"][0]["league"], self.asked()), ([self.edition], "Super Lig 2021/2022", []), plan)
        done = self.settle()
        self.assertEqual((done["found"], [t["edition"] for t in done["tables"]], self.asked()), (0, [self.edition], [self.edition]), done)
        self.assertEqual({played for played, _ in self.table(self.edition).values()}, {10})
        self.assertEqual(set(self.table(self.edition)), {*self.clubs, *self.stay})
        self.assertEqual((self.settle()["tables"], self.asked()), ([], []))

    def test_cd13_a_cleaning_that_does_not_end(self):
        with patch("vega.panna.identity_cli._rekey_and_purge_rotated_team_agg", return_value={"ok": False, "rows_deleted": 0, "rows_rekeyed": 0, "residual_agg_tables": ["team_index.team_id"]}):
            done = self.settle()
        self.assertEqual((done["joined"], [t["edition"] for t in done["tables"]]), (2, [self.edition]), done)
        self.assertEqual({club: played for club, (played, _) in self.table(self.edition).items()}, dict.fromkeys([*self.clubs, *self.stay], 10))

    def test_cd13_a_table_the_rows_that_left_do_not_explain_stays(self):
        self.forget()
        lost = self.one("SELECT id FROM core.matches WHERE home_team_id = %s AND away_team_id = %s", *self.clubs[:2])
        self.x("SET vega.identity_correction = 'on'")
        self.x("UPDATE core.matches SET status = 'canceled', home_score = NULL, away_score = NULL WHERE home_team_id = ANY(%s) AND away_team_id = ANY(%s)", self.clubs, self.clubs)
        self.assertIsNotNone(lost)
        self.assertEqual((self.settle()["tables"], self.asked()), ([], []))
        self.assertEqual(self.table(self.edition)[self.clubs[0]], self.late[self.clubs[0]])


class SourceMerges(Base):
    def test_retry_queues_a_newly_complete_table_after_an_interruption(self):
        from vega.panna import ownership
        from vega.sources import identity

        complete = self.league("First", 2025)
        partial = self.league("Second", 2025)
        original = self.club("One", openfootball="One")
        replacement = self.club("One FC", pitchapi="t_onefcx")
        away = self.club("Two")
        for edition, games in ((complete, 1), (partial, 2)):
            self.match(edition, original, away, DAY, (1, 0), "opta")
            self.x("""INSERT INTO agg.standings(competition_season_id,team_id,played,points)
                      VALUES (%s,%s,%s,%s),(%s,%s,%s,0)""", edition, original, games, games * 3, edition, away, games)
        queued = """SELECT competition_season_id,revision FROM ops.dirty_scopes
                    WHERE scope_kind='competition_season' ORDER BY competition_season_id"""
        with self.roles() as calc:
            with self.db.transaction():
                identity.merge_teams(self.db, [(original, replacement, "openfootball", "One")],
                                     identity.team_columns(self.db, [original]))
            with patch.object(ownership, "_load_agg_table_pks", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                identity.finish_team_merges(self.db, calc)
            self.assertEqual(self.x(queued).fetchall(), [(complete, 1)])
        self.match(partial, replacement, away, DAY + timedelta(days=7), (1, 0), "opta")
        with self.roles() as calc:
            identity.finish_team_merges(self.db, calc)
            identity.finish_team_merges(self.db, calc)
            self.assertEqual(self.x(queued).fetchall(), [(complete, 1), (partial, 1)])
        self.assertEqual(self.table(partial), {replacement: (2, 6), away: (2, 0)})

    def test_late_publication_cannot_lose_the_only_first_place(self):
        from vega.panna import ownership, reconcile

        league = self.league("Autumn", 2025)
        original, replacement, away = self.club("One"), self.club("One FC"), self.club("Two")
        self.x("UPDATE core.teams SET merged_into=%s WHERE id=%s", replacement, original)
        self.match(league, replacement, away, DAY, (1, 0), "opta")
        self.match(league, replacement, away, DAY + timedelta(days=7), (2, 1), "opta")
        load = ownership._load_agg_table_pks
        def publish(calc):
            with psycopg.connect(DSN, autocommit=True) as concurrent:
                concurrent.execute("SET ROLE vega_calc")
                concurrent.execute("SET lock_timeout='2s'")
                concurrent.execute("""INSERT INTO agg.standings(competition_season_id,team_id,played,points,position)
                                      VALUES (%s,%s,2,6,1),(%s,%s,2,0,2)""", (league, original, league, away))
            return load(calc)
        with self.roles() as calc:
            with patch.object(ownership, "_load_agg_table_pks", publish):
                reconcile.purge_merged_team_agg(self.db, calc)
            self.assertEqual(reconcile.purge_merged_team_agg(self.db, calc)["status"], "ok")
        self.assertEqual(self.table(league), {replacement: (2, 6), away: (2, 0)})

    def test_preview_counts_rekeys_and_collisions_for_unrebuildable_standings(self):
        from vega.panna import reconcile

        league = self.league("Autumn", 2025)
        first, second, survivor = self.club("One"), self.club("Uno"), self.club("One FC")
        self.x("UPDATE core.teams SET merged_into=%s WHERE id=ANY(%s)", survivor, [first, second])
        self.x("""INSERT INTO agg.standings(competition_season_id,team_id,played,points)
                  VALUES (%s,%s,1,3),(%s,%s,1,0)""", league, first, league, second)
        with self.roles() as calc:
            preview = reconcile.purge_merged_team_agg(self.db, calc, dry_run=True)
            self.assertEqual(preview["rows_rekeyed"], 1)
            self.assertEqual(preview["rows_deleted"], 1)
            self.assertEqual(preview["by_table"], {"standings": 1})
            self.assertEqual(self.table(league), {first: (1, 3), second: (1, 0)})
            applied = reconcile.purge_merged_team_agg(self.db, calc, chunk_size=1)
            for key in ("rows_rekeyed", "rows_deleted", "by_table"):
                self.assertEqual(preview[key], applied[key])
            self.assertEqual(self.table(league), {survivor: (1, 3)})

    def test_partial_rekeys_advance_the_edition_before_a_late_cleanup_failure(self):
        from vega.panna import ownership, reconcile

        league = self.league("Autumn", 2025)
        old, kept = self.club("One"), self.club("One FC")
        self.x("UPDATE core.teams SET merged_into=%s WHERE id=%s", kept, old)
        self.x("""INSERT INTO agg.standings(competition_season_id,team_id,played,points)
                  VALUES (%s,%s,1,3)""", league, old)
        self.x("""INSERT INTO agg.team_season_stats
                  (competition_season_id,team_id,season_id,matches,won,drawn,lost,goals_for,goals_against,points,clean_sheets)
                  VALUES (%s,%s,2025,1,1,0,0,1,0,3,1)""", league, old)
        version = "SELECT version FROM ops.resource_versions WHERE resource_kind='competition_season' AND resource_id=%s"
        before = self.one(version, league) or 0
        attempt = ownership._run_agg_tx_with_retry
        def interrupt(calc, action, *, label):
            if label == "merged_team_agg:team_percentiles":
                return False, None
            return attempt(calc, action, label=label)
        with self.roles() as calc:
            with patch.object(ownership, "_run_agg_tx_with_retry", interrupt):
                self.assertEqual(reconcile.purge_merged_team_agg(self.db, calc)["status"], "incomplete")
            self.assertEqual(reconcile.purge_merged_team_agg(self.db, calc)["status"], "ok")
        self.assertEqual(self.table(league), {kept: (1, 3)})
        self.assertEqual(self.one("SELECT team_id FROM agg.team_season_stats WHERE competition_season_id=%s", league), kept)
        self.assertGreater(self.one(version, league) or 0, before)

    def test_unlabelled_knockout_return_cannot_replace_a_missing_league_result(self):
        from vega.panna import reconcile

        league = self.league("Autumn", 2025)
        first, old, kept = self.club("One"), self.club("Two"), self.club("Two FC")
        self.x("UPDATE core.teams SET merged_into=%s WHERE id=%s", kept, old)
        regular = self.one("""INSERT INTO core.rounds(competition_season_id,name,stage)
                              VALUES (%s,'34','regular') RETURNING id""", league)
        knockout = self.one("""INSERT INTO core.rounds(competition_season_id,name,stage)
                               VALUES (%s,'Final','knockout') RETURNING id""", league)
        for day in range(5):
            match = self.match(league, first, kept, DAY + timedelta(days=7*day), (1, 0), "opta")
            self.x("UPDATE core.matches SET round_id=%s WHERE id=%s", regular, match)
        leg = self.match(league, first, kept, DAY + timedelta(days=48), (1, 0), "opta")
        self.x("UPDATE core.matches SET round_id=%s WHERE id=%s", knockout, leg)
        second_leg = self.match(league, kept, first, DAY + timedelta(days=52), (1, 0), "opta")
        original = {first: (6, 9), kept: (6, 9)}
        self.x("""INSERT INTO agg.standings(competition_season_id,team_id,played,points)
                  VALUES (%s,%s,6,9),(%s,%s,6,9)""", league, first, league, old)
        with self.roles() as calc:
            self.assertEqual(reconcile.filter_safe_rebuild_editions(self.db, [league], agg_conn=calc), [])
            self.assertEqual(reconcile.purge_merged_team_agg(self.db, calc)["status"], "ok")
        self.assertEqual(self.table(league), original)
        self.x("UPDATE core.matches SET round_id=%s WHERE id=%s", regular, second_leg)
        with self.roles() as calc:
            self.assertEqual(reconcile.filter_safe_rebuild_editions(self.db, [league], agg_conn=calc), [league])

    def test_a_regular_round_called_final_cannot_support_a_league_rebuild(self):
        from vega.panna import reconcile

        league = self.league("Autumn", 2025)
        original, replacement, away = self.club("One"), self.club("One FC"), self.club("Two")
        self.x("UPDATE core.teams SET merged_into=%s WHERE id=%s", replacement, original)
        match = self.match(league, replacement, away, DAY, (1, 0), "opta")
        final = self.one("""INSERT INTO core.rounds(competition_season_id,name,stage)
                            VALUES (%s,'Final','regular') RETURNING id""", league)
        self.x("UPDATE core.matches SET round_id=%s WHERE id=%s", final, match)
        self.x("""INSERT INTO agg.standings(competition_season_id,team_id,played,points)
                  VALUES (%s,%s,1,3),(%s,%s,1,0)""", league, original, league, away)
        with self.roles() as calc:
            self.assertEqual(reconcile.filter_safe_rebuild_editions(self.db, [league], agg_conn=calc), [])
            self.assertEqual(reconcile.purge_merged_team_agg(self.db, calc)["status"], "ok")
        self.assertEqual(self.table(league), {replacement: (1, 3), away: (1, 0)})
        self.x("UPDATE core.rounds SET name='34' WHERE id=%s", final)
        with self.roles() as calc:
            self.assertEqual(reconcile.filter_safe_rebuild_editions(self.db, [league], agg_conn=calc), [league])

    def test_source_merges_resume_under_split_roles_without_purging_history(self):
        from vega.panna import ownership
        from vega.sources import identity

        old = self.league("Incomplete", 2021)
        live = self.league("Spring", 2025)
        first = self.club("One", openfootball="One")
        second = self.club("Two", pitchapi="t_twotea")
        replacement = self.club("One FC", pitchapi="t_onefcx")
        self.match(old, first, second, date(2021, 3, 5), (1, 0), "opta")
        self.match(live, first, second, date(2025, 3, 5), (1, 0), "opta")
        self.x("""INSERT INTO agg.standings(competition_season_id,team_id,played,points)
                  VALUES (%s,%s,30,40),(%s,%s,30,44),(%s,%s,1,3),(%s,%s,1,0)""",
               old, first, old, second, live, first, live, second)
        def pending():
            return self.x("SELECT competition_season_id,revision FROM ops.dirty_scopes WHERE scope_kind='competition_season'").fetchall()

        with self.roles() as calc:
            with self.db.transaction():
                identity.merge_teams(self.db, [(first, replacement, "openfootball", "One")], identity.team_columns(self.db, [first]))
            self.assertEqual(pending(), [])
            with patch.object(ownership, "_load_agg_table_pks", side_effect=InterruptedError), self.assertRaises(InterruptedError):
                identity.finish_team_merges(self.db, calc)
            self.assertEqual(pending(), [(live, 1)])
            identity.finish_team_merges(self.db, calc)
            identity.finish_team_merges(self.db, calc)
            self.assertEqual(pending(), [(live, 1)])
        self.assertEqual(self.table(old), {replacement: (30, 40), second: (30, 44)})
        self.assertEqual(self.table(live), {replacement: (1, 3), second: (1, 0)})


class CheckedTeams(Base):
    def setUp(self):
        super().setUp()
        self.kept = self.club("Rovers", "IRL", pitchapi="t_456789")
        self.extra = self.club("Rovers", "IRL", opta="4444")
        self.rival = self.club("Dundalk")
        self.league_id = self.league("Premier Division", 2025)

    def repair(self, dry_run=False):
        from vega.panna.reconcile import repair_duplicate_entities
        with self.roles() as calc:
            return repair_duplicate_entities(self.db, calc_conn=calc, dry_run=dry_run)

    def womens_league(self):
        edition = self.league("National Division", 2025)
        self.x("""UPDATE core.competitions SET gender='women' WHERE id=(
                  SELECT competition_id FROM core.competition_seasons WHERE id=%s)""", edition)
        return edition

    def test_same_spelling_does_not_override_club_or_league_gender(self):
        self.match(self.league_id, self.kept, self.rival, DAY, (1, 0), "pitchapi")
        self.x("UPDATE core.teams SET is_women=true WHERE id=%s", self.extra)
        self.assertEqual(self.repair(dry_run=True)["teams_found"], 0)
        self.x("UPDATE core.teams SET is_women=false WHERE id=%s", self.extra)
        edition = self.womens_league()
        self.x("INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)", self.extra, edition)
        self.assertEqual(self.repair(dry_run=True)["teams_found"], 0)
        self.match(edition, self.extra, self.club("City"), DAY, (2, 0), "opta")
        before = self.state()
        self.assertEqual(self.repair()["teams_merged"], 0)
        self.assertEqual(self.state(), before)

    def test_two_womens_clubs_keep_their_gender_when_their_records_join(self):
        self.x("UPDATE core.teams SET gender='women' WHERE id=%s", self.kept)
        self.x("UPDATE core.teams SET is_women=true WHERE id=%s", self.extra)
        self.assertEqual(self.repair()["teams_merged"], 1)
        self.assertEqual(self.x("SELECT gender,is_women FROM core.teams WHERE id=%s", self.kept).fetchone(), ("women", True))

    def late_change(self, sql, *args):
        from vega.panna import reconcile

        original = reconcile._name_keys
        changed = False
        with psycopg.connect(DSN, autocommit=True) as concurrent:
            concurrent.execute("SET ROLE vega_collect")
            concurrent.execute("SET lock_timeout='2s'")

            def during_plan(name):
                nonlocal changed
                if name == "Rovers" and not changed:
                    self.assertEqual(concurrent.execute(sql, args).rowcount, 1)
                    changed = True
                return original(name)

            with patch.object(reconcile, "_name_keys", during_plan):
                result = self.repair()
        self.assertTrue(changed)
        self.assertEqual(result["teams_found"], 1)
        self.assertEqual(result["teams_merged"], 0)
        self.assertIsNone(self.one("SELECT merged_into FROM core.teams WHERE id=%s", self.extra))

    def test_a_late_opponent_correction_cannot_make_a_club_play_itself(self):
        game = self.match(self.league_id, self.kept, self.rival, DAY, (2, 0), "pitchapi")
        self.late_change("UPDATE core.matches SET away_team_id=%s WHERE id=%s", self.extra, game)
        self.assertEqual(self.x("SELECT home_team_id,away_team_id FROM core.matches WHERE id=%s", game).fetchone(),
                         (self.kept, self.extra))

    def test_a_youth_label_added_after_planning_prevents_a_club_merge(self):
        self.late_change("UPDATE core.teams SET name='Rovers U19' WHERE id=%s", self.extra)

    def test_a_retired_key_cannot_authorise_a_club_merge(self):
        self.late_change("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND entity_id=%s", self.kept)

    def test_schedule_votes_must_compare_the_same_age_band(self):
        self.x("UPDATE core.teams SET name='Rovers U19' WHERE id=%s", self.extra)
        self.x("UPDATE core.teams SET name='Rovers U21' WHERE id=%s", self.kept)
        for day in (DAY, DAY + timedelta(days=7)):
            self.match(self.league_id, self.extra, self.rival, day, (2, 1), "opta")
            self.match(self.league_id, self.kept, self.rival, day, (2, 1), "pitchapi")
        before = self.state()
        self.assertEqual(self.repair(dry_run=True)["teams_found"], 0)
        self.assertEqual(self.repair()["teams_merged"], 0)
        self.assertEqual(self.state(), before)
        self.x("UPDATE core.teams SET name='Rovers U19' WHERE id=%s", self.kept)
        self.assertEqual(self.repair()["teams_merged"], 1)

    def test_unplayed_dates_do_not_transfer_a_club_name_and_provider_key(self):
        self.x("UPDATE core.teams SET name='Town' WHERE id=%s", self.extra)
        self.key("team", "opta", self.kept, "3333")
        games = []
        for day in (DAY, DAY + timedelta(days=7)):
            games.append(self.match(self.league_id, self.extra, self.rival, day, (2, 1), "opta"))
            games.append(self.match(self.league_id, self.kept, self.rival, day + timedelta(days=1), (2, 1), "pitchapi"))
        self.x("""UPDATE core.matches SET status='not_started', first_finished_at=NULL,
                  home_score=NULL,away_score=NULL WHERE id=ANY(%s)""", games)
        before = self.state()
        self.assertEqual(self.repair(dry_run=True)["teams_hijacked_found"], 0)
        self.assertEqual(self.repair()["teams_merged"], 0)
        self.assertEqual(self.state(), before)
        self.x("UPDATE core.matches SET status='finished', home_score=2, away_score=1 WHERE id=ANY(%s)", games)
        self.assertEqual(self.repair()["teams_unhijacked"], 1)

    def test_schedule_votes_disappear_when_a_result_is_corrected_before_commit(self):
        from vega.panna import reconcile

        self.schedule()
        last = self.match(self.league_id, self.rival, self.kept, DAY - timedelta(days=2), (2, 1), "pitchapi")
        self.assertEqual(self.repair(dry_run=True)["teams_hijacked_found"], 1)
        count = reconcile._shared_fixture_count
        changed = []

        def correct(candidates):
            if not changed:
                with psycopg.connect(DSN, autocommit=True) as other:
                    other.execute("SET ROLE vega_collect")
                    other.execute("SET lock_timeout='2s'")
                    changed.append(other.execute("UPDATE core.matches SET away_score=2 WHERE id=%s", (last,)).rowcount)
            return count(candidates)

        with patch.object(reconcile, "_shared_fixture_count", correct):
            self.assertEqual(self.repair()["teams_unhijacked"], 0)
        self.assertEqual(changed, [1])
        self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider_key='3333'"), self.kept)

    def schedule(self):
        self.x("UPDATE core.teams SET name='Town' WHERE id=%s", self.extra)
        self.key("team", "opta", self.kept, "3333")
        self.match(self.league_id, self.rival, self.kept, DAY, (2, 1), "pitchapi")
        for day in (DAY, DAY + timedelta(days=2)):
            self.match(self.league_id, self.rival, self.extra, day, (2, 1), "opta")

    def test_two_opta_copies_of_one_pitch_fixture_cannot_reclaim_a_club(self):
        self.schedule()
        self.assertEqual(self.repair(dry_run=True)["teams_hijacked_found"], 0)
        self.assertEqual(self.repair()["teams_merged"], 0)
        self.assertEqual(self.one("SELECT name FROM core.teams WHERE id=%s", self.kept), "Rovers")
        self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider_key='3333'"), self.kept)

    def test_detached_team_elo_deletion_counts_once(self):
        self.schedule()
        self.match(self.league_id, self.rival, self.kept, DAY - timedelta(days=2), (2, 1), "pitchapi")
        game = self.match(self.womens_league(), self.kept, self.club("City"), DAY, (3, 0), "opta")
        run = self.one("""INSERT INTO agg.power_runs(kind,season_id,method_version,status)
                          VALUES ('elo',2025,'test','published') RETURNING id""")
        self.x("""INSERT INTO agg.team_elo(match_id,team_id,season_id,elo_before,elo_after,expected,result,run_id)
                  VALUES (%s,%s,2025,1500,1510,0.5,1,%s)""", game, self.kept, run)
        result = self.repair()
        self.assertEqual(result["teams_unhijacked"], 1)
        self.assertEqual(self.one("SELECT count(*) FROM agg.team_elo WHERE match_id=%s", game), 0)
        self.assertEqual(result["agg_rows_deleted"], 1)
        self.assertEqual(self.repair()["agg_rows_deleted"], 0)

    def test_a_later_identity_refusal_preserves_first_club_publication(self):
        from vega.panna.identity_guard import baseline_report
        from vega.panna import reconcile

        game = self.match(self.league_id, self.extra, self.rival, DAY, (1, 0), "opta")
        town = self.club("Town", "IRL", pitchapi="t_townfc", opta="8101")
        other = self.club("City", "IRL", opta="8102")
        competition = self.league("Division Two", 2025)
        for day in (DAY, DAY + timedelta(days=7)):
            self.match(competition, town, self.rival, day, (2, 1), "pitchapi")
            self.match(competition, other, self.rival, day, (2, 1), "opta")
        with self.roles() as calc:
            baseline_report(self.db, create=True)
            preview = reconcile.repair_duplicate_entities(self.db, calc_conn=calc, dry_run=True)
            self.assertEqual(preview["teams_found"], 2)
            self.assertEqual(preview["teams_hijacked_found"], 1)
            for _ in range(2):
                result = reconcile.repair_duplicate_entities(self.db, calc_conn=calc)
                self.assertEqual(result["status"], "identity_approval_required")
                self.assertEqual(self.one("SELECT home_team_id FROM core.matches WHERE id=%s", game), self.kept)
                self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider_key='8101'"), town)
                self.assertIsNone(self.one("SELECT merged_into FROM core.teams WHERE id=%s", other))
                self.assertEqual(self.x("""SELECT competition_season_id, revision FROM ops.dirty_scopes
                                           WHERE scope_kind='competition_season'""").fetchall(), [(self.league_id, 1)])
                changed = set(self.x("SELECT resource_kind::text, resource_id FROM ops.resource_versions").fetchall())
                self.assertTrue({("home", 1), ("team", self.kept), ("match", game),
                                 ("competition_season", self.league_id)} <= changed)
                self.assertNotIn(("competition_season", competition), changed)

    def test_two_independent_pairs_reclaim_the_club_and_keep_the_detached_womens_side(self):
        self.schedule()
        self.match(self.league_id, self.rival, self.kept, DAY - timedelta(days=2), (2, 1), "pitchapi")
        edition = self.womens_league()
        game = self.match(edition, self.kept, self.club("City"), DAY, (3, 0), "opta")
        self.dirty(edition)
        self.assertEqual(self.table(edition)[self.kept], (1, 3))
        self.assertEqual(self.repair()["teams_unhijacked"], 1)
        self.assertEqual(self.repair()["teams_merged"], 0)
        separated = self.one("SELECT entity_id FROM core.provider_ids WHERE provider_key='3333'")
        self.assertNotEqual(separated, self.kept)
        self.assertEqual(self.one("SELECT home_team_id FROM core.matches WHERE id=%s", game), separated)
        self.assertEqual(self.x("SELECT gender,is_women FROM core.teams WHERE id=%s", separated).fetchone(), ("women", True))
        table = self.table(edition)
        self.assertNotIn(self.kept, table)
        self.assertEqual(table[separated], (1, 3))

    def test_detaching_one_club_preserves_partial_tables(self):
        self.schedule()
        self.match(self.league_id, self.rival, self.kept, DAY - timedelta(days=2), (2, 1), "pitchapi")
        edition = self.womens_league()
        self.match(edition, self.kept, self.club("United"), DAY, (1, 0), "opta")
        unseen = self.partial_table(edition)
        self.assertEqual(self.repair()["teams_unhijacked"], 1)
        self.assertEqual(self.table(edition), {unseen: (7, 15)})
        self.assertTrue(self.one("""SELECT version FROM ops.resource_versions WHERE resource_kind='competition_season'
                                    AND resource_id=%s""", edition))

    def partial_table(self, edition=None):
        unseen = self.club("City")
        self.x("""INSERT INTO agg.standings(competition_season_id,team_id,position,played,won,drawn,lost,goals_for,goals_against,points)
                  VALUES (%s,%s,1,7,5,0,2,6,2,15)""", edition or self.league_id, unseen)
        return unseen

    def test_an_earlier_fixture_merge_refreshes_minutes_without_replacing_an_incomplete_table(self):
        source = self.league("Previous Championship", 2021)
        home, away, unseen = self.club("One"), self.club("Two"), self.club("Missing")
        player = self.one("INSERT INTO core.players(name) VALUES ('Ninety') RETURNING id")
        games = [self.match(source, home, away, DAY.replace(year=2021), (2, 1), provider)
                 for provider in ("pitchapi", "opta")]
        for game in games:
            self.x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,touches)
                      VALUES (2021,%s,%s,%s,90,20)""", game, home, player)
        self.x("UPDATE core.matches SET first_finished_at=match_date WHERE competition_season_id=%s", source)
        self.dirty(source)
        self.table(source)
        minutes = "SELECT minutes FROM agg.player_season_stats WHERE competition_season_id=%s AND player_id=%s"
        self.assertEqual(self.one(minutes, source, player), 180)
        self.x("""INSERT INTO agg.standings(competition_season_id,team_id,played,points)
                  VALUES (%s,%s,7,7)""", source, unseen)
        version = "SELECT version FROM ops.resource_versions WHERE resource_kind='competition_season' AND resource_id=%s"
        before = self.one(version, source) or 0
        self.assertEqual(self.repair()["matches_merged"], 1)
        self.assertEqual(self.repair()["matches_merged"], 0)
        self.assertEqual(self.table(source)[unseen], (7, 7))
        self.assertEqual(self.one(minutes, source, player), 90)
        self.assertEqual(self.one("""SELECT matches FROM agg.team_season_stats
                                    WHERE competition_season_id=%s AND team_id=%s""", source, home), 1)
        self.assertGreater(self.one(version, source) or 0, before)

    def test_an_earlier_complete_league_counts_a_duplicate_win_once_on_recovery(self):
        from vega.panna import reconcile

        league = self.league("Old Division", 2021)
        home, away = self.club("One"), self.club("Two")
        for provider in ("pitchapi", "opta"):
            self.match(league, home, away, DAY.replace(year=2021), (2, 1), provider)
        self.x("UPDATE core.matches SET first_finished_at=match_date WHERE competition_season_id=%s", league)
        self.dirty(league)
        self.assertEqual(self.table(league)[home], (2, 6))
        with patch.object(reconcile, "_drain_fixture_agg_pending", return_value=0):
            self.assertEqual(self.repair()["matches_merged"], 1)
        self.assertEqual(self.table(league)[home], (1, 3))
        self.assertEqual(self.repair()["matches_merged"], 0)
        self.assertEqual(self.table(league)[home], (1, 3))

    def test_partial_table_survives_a_fixture_merge_and_its_recovery(self):
        from vega.panna import reconcile

        unseen = self.partial_table()
        self.x("UPDATE core.teams SET name='Town' WHERE id=%s", self.extra)
        for provider in ("pitchapi", "opta"):
            self.match(self.league_id, self.kept, self.rival, DAY, (2, 1), provider)
        with patch.object(reconcile, "_drain_fixture_agg_pending", return_value=0):
            self.assertEqual(self.repair()["matches_merged"], 1)
        self.assertEqual(self.one("SELECT count(*) FROM ops.panna_sync_state WHERE release_tag=%s",
                                  reconcile._FIXTURE_AGG_PENDING_TAG), 1)
        with self.subTest(stage="commit"):
            self.assertEqual(self.table(self.league_id), {unseen: (7, 15)})
        self.assertEqual(self.repair()["matches_merged"], 0)
        self.assertEqual(self.one("SELECT count(*) FROM ops.panna_sync_state WHERE release_tag=%s",
                                  reconcile._FIXTURE_AGG_PENDING_TAG), 0)
        self.assertEqual(self.table(self.league_id), {unseen: (7, 15)})

    def test_fixture_merge_counts_the_deleted_grade_marker_on_the_survivor(self):
        self.x("UPDATE core.teams SET name='Town' WHERE id=%s", self.extra)
        keeper = self.match(self.league_id, self.kept, self.rival, DAY, (2, 1), "pitchapi")
        self.match(self.league_id, self.kept, self.rival, DAY, (2, 1), "opta")
        run = self.one("""INSERT INTO agg.power_runs(kind,season_id,method_version,status)
                          VALUES ('elo',2025,'test','published') RETURNING id""")
        self.x("""INSERT INTO agg.match_grade_arrivals(season_id,match_id,stats_at,run_id,players)
                  VALUES (2025,%s,now(),%s,22)""", keeper, run)
        result = self.repair()
        self.assertEqual(result["matches_merged"], 1)
        self.assertEqual(self.one("SELECT count(*) FROM agg.match_grade_arrivals"), 0)
        self.assertEqual(result["agg_rows_deleted"], 1)
        self.assertEqual(self.repair()["agg_rows_deleted"], 0)

    def test_partial_table_keeps_unseen_rows_and_refreshes_match_links(self):
        unseen = self.partial_table()
        game = self.match(self.league_id, self.rival, self.extra, DAY, (2, 1), "opta")
        revision = self.one("SELECT revision FROM core.matches WHERE id=%s", game)
        self.assertEqual(self.repair()["teams_merged"], 1)
        with self.subTest(check="published standings"):
            self.assertEqual(self.table(self.league_id), {unseen: (7, 15)})
        self.assertTrue(self.one("""SELECT version FROM ops.resource_versions WHERE resource_kind='competition_season'
                                    AND resource_id=%s""", self.league_id))
        self.assertEqual(self.repair()["teams_merged"], 0)
        self.assertEqual(self.x("SELECT away_team_id,revision FROM core.matches WHERE id=%s", game).fetchone(),
                         (self.kept, revision + 1))

    def test_complete_table_rebuilds_after_repointing_a_home_team(self):
        game = self.match(self.league_id, self.extra, self.rival, DAY, (2, 1), "opta")
        revision = self.one("SELECT revision FROM core.matches WHERE id=%s", game)
        self.assertEqual(self.repair()["teams_merged"], 1)
        self.assertEqual(self.table(self.league_id), {self.kept: (1, 3), self.rival: (1, 0)})
        self.assertEqual(self.x("SELECT home_team_id,revision FROM core.matches WHERE id=%s", game).fetchone(),
                         (self.kept, revision + 1))


class HistoricalEvidence(Base):
    def test_postponed_return_leg_is_not_proof_a_missing_home_result_was_counted_twice(self):
        from vega.panna import fixture_doubles
        edition = self.league("Old league", 2021)
        home, away = [self.club(name) for name in ("North", "South")]
        old = self.match(edition, home, away, date(2021, 9, 15), (2, 1), "pitchapi")
        self.dirty(edition)
        prior = self.table(edition)
        self.assertEqual(prior, {home: (1, 3), away: (1, 0)})
        self.x("DELETE FROM core.provider_ids WHERE entity_type='match' AND entity_id=%s", old)
        self.x("DELETE FROM core.matches WHERE id=%s", old)
        self.assertEqual(self.settle(dry_run=True)["tables"], [])
        ids = []
        for source in ("pitchapi", "opta"):
            mid = self.one("""INSERT INTO core.matches(competition_season_id,season_id,match_date,home_team_id,away_team_id,status,source)
                             VALUES (%s,2021,%s,%s,%s,'postponed',%s) RETURNING id""", edition, date(2021, 11, 12), away, home, source)
            self.key("match", source, mid)
            ids.append(mid)
        with self.roles() as calc:
            self.assertEqual(fixture_doubles.settle_fixture_doubles(self.db, calc)["merged"], 1)
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id=%s", ids[1]), ids[0])
        self.assertEqual(self.settle()["tables"], [])
        self.assertEqual(self.table(edition), prior)


class NightlyCommand:
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"V2_FIXTURE_DOUBLES": ""}))

    def run_cli(self, *argv, result=None):
        from vega.panna import __main__ as cli
        out = io.StringIO()
        summary = result or {"status": "ok", "errors": 0, "identity_source": "disabled", "assets_processed": 1, "calendar_ready": True}
        with patch.object(cli, "run_sync", return_value=dict(summary)):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(["--database-url", DSN, "--calc-database-url", DSN, *argv])
        lines = [line for line in out.getvalue().splitlines() if line.startswith("{")]
        return code, out.getvalue(), json.loads(lines[-1]) if lines and lines[-1].endswith("}") else None


class Nightly(NightlyCommand, Rovers):
    """CD-10 to CD-12: the night's own command."""

    def setUp(self):
        super().setUp()
        self.pairs = self.games()

    def test_cd10_after_the_import(self):
        from vega.normalize import EntityRef, NormalizedFamily
        from vega.store import Store
        before = self.state()
        with patch("vega.panna.club_doubles.AT_MOST", 0):
            code, out, result = self.run_cli("--mode", "sync")
        self.assertEqual((code, result["errors"], result["club_doubles"]["status"], self.state()), (1, 1, "too_many", before), out)
        code, out, result = self.run_cli("--mode", "sync")
        self.assertEqual((code, result["errors"], result["club_doubles"]), (0, 0, {"status": "ok", "found": 1, "joined": 1, "matches": 6, "held": 0, "tables": 0}), out)
        self.assertIn('"event": "club_doubles"', out)
        before = self.state()
        self.assertEqual(self.run_cli("--mode", "sync")[2]["club_doubles"]["found"], 0)
        self.assertEqual(self.state(), before)
        # A later calendar still names the former key. It must not recreate its club.
        clubs = self.one("SELECT count(*) FROM core.teams")
        with self.db.transaction():
            row = {"id": "m_next01", "home_team_id": "t_03vYx2", "away_team_id": "t_club5", "match_date": date(2026, 2, 19), "status": "not_started"}
            Store(self.db).save_matches(NormalizedFamily(rows={"core.matches": [row]}, references=[EntityRef("team", "t_03vYx2", {"name": "Shamrock Rovers"}), EntityRef("team", "t_club5", {"name": "Club 5"})]), self.cup)
        self.assertEqual(self.one("SELECT count(*) FROM core.teams"), clubs)
        self.assertEqual(self.one("SELECT m.home_team_id FROM core.matches m JOIN core.provider_ids p ON p.entity_id = m.id AND p.entity_type = 'match' WHERE p.provider_key = 'm_next01'"), self.stays)
        self.assertEqual(self.one("SELECT is_current FROM core.provider_ids WHERE entity_type = 'team' AND provider_key = 't_4YIcUe'"), True)

    def test_a_database_failure_before_the_club_commit_counts_as_an_error(self):
        before = self.state()
        with patch("vega.panna.club_doubles.rotate_team_key", side_effect=psycopg.errors.LockNotAvailable):
            code, out, result = self.run_cli("--mode", "sync")
        self.assertEqual((code, result["errors"], result["status"], self.state()), (1, 1, "partial", before), out)
        self.assertEqual((result["club_doubles"]["joined"], result["club_doubles"]["held"]), (0, 1))

    def test_cd10_the_switch_the_access_and_an_error(self):
        before = self.state()
        with patch.dict(os.environ, {"V2_FIXTURE_DOUBLES": "off"}):
            self.assertEqual(self.run_cli("--mode", "sync")[2]["club_doubles"], {"status": "off"})
        with patch("vega.panna.fixture_doubles._can_delete_agg", return_value=False):
            self.assertEqual(self.run_cli("--mode", "sync")[2]["club_doubles"], {"status": "no_calculator_access"})
        with patch("vega.panna.club_doubles.find_club_doubles", side_effect=psycopg.OperationalError("lost")):
            code, out, result = self.run_cli("--mode", "sync")
        self.assertEqual((code, result["errors"], result["status"], result["fixture_doubles"]["status"], self.state()), (1, 1, "partial", "ok", before), out)

    def test_cd12_the_command(self):
        before = self.state()
        code, out, _ = self.run_cli("--mode", "repair-club-doubles", "--dry-run")
        plan = json.loads(out)
        self.assertEqual((code, plan["found"], plan["joined"], plan["matches"], self.state()), (0, 1, 0, 6, before), out)
        self.assertEqual({k: plan["pairs"][0][k] for k in ("gone", "stays", "matches")}, {"gone": self.gone, "stays": self.stays, "matches": 6})
        code, out, _ = self.run_cli("--mode", "repair-club-doubles")
        self.assertEqual((code, json.loads(out)["joined"]), (0, 1), out)


if __name__ == "__main__":
    unittest.main()
