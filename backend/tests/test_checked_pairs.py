"""Only the pairs a person has checked are joined, and past seasons are counted again (docs/audits/2026-12-28/FAILURE_MODES_CHECKED_PAIRS.md).

A disposable PostgreSQL 18, the collector's and the calculator's own roles, and the calculator that makes the sums and the tables."""

from contextlib import contextmanager
from datetime import date
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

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

    def test_past_rankings_see_only_affected_finished_matches_once(self):
        pair = {self.left["I. Daf"]: self.kept["Ilan Daf"]}
        self.x("UPDATE core.matches SET updated_at='2025-01-01'")
        def versions():
            return self.x("""SELECT competition_season_id, updated_at, xmin::text
                             FROM core.matches ORDER BY id""").fetchall()

        self.repair(only=pair)
        repaired = versions()
        self.assertEqual({ed for ed, stamp, _ in repaired if stamp.date() != date(2025, 1, 1)}, set(self.cups.values()))
        self.repair(only=pair)
        self.assertEqual(versions(), repaired)

    def test_published_grade_and_round_selections_follow_the_merged_player(self):
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        run = self.one("""INSERT INTO agg.power_runs(kind, season_id, method_version, elo_initial, elo_k,
                       elo_home_advantage, regularisation_minutes, eligibility_minutes, total_weight,
                       rate_weight, min_reference_matches, status)
                       VALUES ('players',2025,'v9',1500,20,60,450,900,0.5,0.5,10,'published') RETURNING id""")
        self.x("""INSERT INTO agg.player_match_grades
                  (season_id, match_id, player_id, award_season, team_id, role, minutes, z, first_z, run_id)
                  VALUES (2025,%s,%s,2025,%s,'central_midfielder',90,1.1,1.25,%s)""", self.cup, gone, self.home, run)
        ed = self.cups[2025]
        self.x("""INSERT INTO agg.league_rounds
                  (competition_season_id, round_key, season_id, label, window_start, window_end,
                   matches, played, excused, last_match_at, status)
                  VALUES (%s,'T01',2025,'Final','2025-11-13','2025-11-17',1,1,0,'2025-11-15','closed')""", ed)
        self.x("""INSERT INTO agg.round_teams
                  (competition_season_id, round_key, slot, line, slot_role, formation, player_id, team_id,
                   match_id, season_id, role, minutes, z)
                  VALUES (%s,'T01',1,3,'midfielder','442',%s,%s,%s,2025,'midfielder',90,1.25)""",
               ed, gone, self.home, self.cup)
        self.x("""INSERT INTO agg.round_season_race
                  (competition_season_id, round_key, rank, player_id, team_id, z, matches, minutes)
                  VALUES (%s,'T01',1,%s,%s,1.25,1,90)""", ed, gone, self.home)
        for expected in [1, 0]:
            result = self.repair(only={gone: stays})
            self.assertEqual(result["merged"], expected)
            self.assertEqual(self.x("SELECT player_id,first_z FROM agg.player_match_grades").fetchall(), [(stays, 1.25)])
            self.assertEqual(self.x("SELECT player_id,z FROM agg.round_teams").fetchall(), [(stays, 1.25)])
            self.assertEqual(self.x("SELECT player_id,z FROM agg.round_season_race").fetchall(), [(stays, 1.25)])

    def test_correction_before_player_locks_stops_the_redirect_and_action_rewrite(self):
        from vega.panna import reconcile
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        self.x("INSERT INTO core.match_actions(season_id,match_id,player_id,ordinal) VALUES (2025,%s,%s,0)",
               self.cup, gone)
        self.x("UPDATE core.players SET birth_date='1995-02-02' WHERE id = ANY(%s)", [gone, stays])
        self.dirty(self.cups[2025])
        self.x("""INSERT INTO agg.player_grade_editions(season_id,competition_season_id,player_id,grade_count,grade_minutes,zm_sum)
                  VALUES (2025,%s,%s,1,90,90)""", self.cups[2025], stays)
        original = reconcile._load_player_fks

        def corrected(conn):
            self.x("UPDATE core.players SET birth_date='2000-01-01' WHERE id=%s", gone)
            return original(conn)

        with patch.object(reconcile, "_load_player_fks", side_effect=corrected):
            result = self.repair(only={gone: stays})
        self.assertEqual(result["merged"], 0)
        self.assertEqual(result["not_found"], [[gone, stays]])
        self.assertEqual(self.one("SELECT player_id FROM core.match_actions"), gone)
        self.assertEqual(self.merged(), {})
        self.assertEqual(self.one("SELECT grade_minutes FROM agg.player_grade_editions WHERE player_id=%s", stays), 90)

    def test_late_failure_after_action_move_rolls_back_the_whole_bulk_repair(self):
        from vega.panna import reconcile
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        self.x("INSERT INTO core.match_actions(season_id,match_id,player_id,ordinal) VALUES (2025,%s,%s,0)",
               self.cup, gone)

        def stop(cur, *args, **kwargs):
            self.assertEqual(cur.execute("SELECT player_id FROM core.match_actions").fetchone()[0], stays)
            raise InterruptedError

        with patch.object(reconcile, "_rebind_reep_links_safe", side_effect=stop), self.assertRaises(InterruptedError):
            self.repair()
        self.assertEqual(self.one("SELECT player_id FROM core.match_actions"), gone)
        self.assertEqual(self.merged(), {})

    def test_before_the_final_sweep_distinct_honour_revisions_do_not_mix(self):
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        for player, revision, title in ((gone, 33, "Cup"), (stays, 44, "League")):
            self.x("""UPDATE core.players SET honours_fetched_at=now(),honours_revision=%s,
                      honours_source_url='https://en.wikipedia.org/wiki/Daf' WHERE id=%s""", revision, player)
            self.x("""INSERT INTO core.player_honour_titles(player_id,seq,category,name,team,seasons)
                      VALUES (%s,0,'team',%s,'North',ARRAY['2024'])""", player, title)
        self.assertEqual(self.repair(only={gone: stays})["merged"], 0)
        self.assertEqual(self.x("""SELECT t.player_id,p.honours_revision,t.name FROM core.players p
                                   JOIN core.player_honour_titles t ON t.player_id=p.id
                                   ORDER BY p.honours_revision""").fetchall(),
                         [(gone, 33, "Cup"), (stays, 44, "League")])

    def test_late_provider_key_and_actions_survive_a_refused_bulk_merge(self):
        from vega.panna import reconcile
        gone = self.left["I. Daf"]
        self.x("INSERT INTO core.match_actions(season_id,match_id,player_id,ordinal) VALUES (2025,%s,%s,0)",
               self.cup, gone)
        original = reconcile._load_player_fks

        def corrected(conn):
            self.x("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id)
                      VALUES ('player','pitchapi','late_key',%s)""", gone)
            return original(conn)

        with patch.object(reconcile, "_load_player_fks", side_effect=corrected):
            self.repair()
        self.assertEqual(self.one("SELECT player_id FROM core.match_actions"), gone)
        self.assertNotIn(gone, self.merged())
        self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider_key='late_key' AND is_current"), gone)
        self.assertEqual(self.merged()[self.left["M. Demir"]], self.kept["Muhammet Demir"])

    def test_before_the_final_sweep_partial_starter_activity_survives(self):
        first = self.left["I. Daf"]
        self.x("""UPDATE core.player_match_stats SET minutes_played=NULL, goals=NULL, touches=NULL,
                  assists=2, total_shots=3 WHERE season_id=2025 AND match_id=%s AND player_id=%s""",
               self.cup, first)
        self.x("UPDATE core.players SET name = 'Unrelated' WHERE id = ANY(%s)", list(self.left.values()))
        preview = self.repair(dry_run=True)
        self.assertEqual(preview["pairs_found"], 0)
        self.repair()
        self.assertEqual(self.x("""SELECT assists,total_shots FROM core.player_match_stats
                                   WHERE season_id=2025 AND match_id=%s AND player_id=%s""",
                                self.cup, first).fetchall(), [(2, 3)])
        self.assertEqual(preview["phantom_pms_found"], 0)

    def test_before_the_final_sweep_shared_player_rows_keep_all_measured_values(self):
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        self.x("""UPDATE core.player_match_stats SET assists=2,total_shots=3,xg=0.25
                  WHERE season_id=2025 AND match_id=%s AND player_id=%s""", self.cup, gone)
        self.x("""INSERT INTO core.player_match_stats(season_id,match_id,player_id,team_id,goals,xg)
                  VALUES (2025,%s,%s,%s,0,0.82)""", self.cup, stays, self.home)
        self.repair(only={gone: stays})
        self.assertEqual(self.merged(), {gone: stays})
        self.assertEqual(self.x("""SELECT minutes_played,goals,assists,total_shots,round(xg::numeric,2)::float
                                   FROM core.player_match_stats
                                   WHERE season_id=2025 AND match_id=%s AND player_id=%s""",
                                self.cup, stays).fetchall(), [(90, 0, 2, 3, 0.82)])

    def test_before_the_final_sweep_historical_aliases_keep_their_dates(self):
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        self.x("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source,valid_from,valid_to)
                  VALUES ('player',%s,'Ilan Daff','ilan daff','source_spelling','opta','2016-01-01','2025-06-30')""", gone)
        for _ in range(2):
            self.repair(only={gone: stays})
            self.assertEqual(self.x("""SELECT entity_id,valid_from,valid_to FROM core.entity_names
                                       WHERE entity_type='player' AND normalized='ilan daff'""").fetchall(),
                             [(stays, date(2016, 1, 1), date(2025, 6, 30))])

    def _transfer_history(self, gone, stays):
        for month, player in enumerate([gone, stays], 1):
            transfer = self.one("""INSERT INTO core.player_transfers(player_id,transfer_date,to_team_id,
                                    kind,source,source_key,as_of,fee_eur)
                                    VALUES (%s,'2025-01-02',%s,'transfer','transfermarkt','70202',current_date,10)
                                    RETURNING id""", player, self.home)
            self.x("""INSERT INTO core.player_transfer_absences(transfer_id,source_key,absent_since,seen_again_on)
                      VALUES (%s,'70202',%s,'2026-03-01')""", transfer, date(2026,month,1))

    def _both_absences(self, stays):
        self.assertEqual(self.x("""SELECT t.player_id,a.absent_since
                                   FROM core.player_transfers t JOIN core.player_transfer_absences a
                                   ON t.id=a.transfer_id ORDER BY a.absent_since""").fetchall(),
                         [(stays,date(2026,1,1)),(stays,date(2026,2,1))])

    def test_before_the_final_sweep_same_transfer_keeps_both_absences(self):
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        self._transfer_history(gone, stays)
        self.repair(only={gone: stays})
        self._both_absences(stays)

    def test_before_the_final_sweep_ownership_preserves_relisted_transfers(self):
        from vega.panna.ownership import _merge_history_table_by_key
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        self._transfer_history(gone, stays)
        with self.roles(), self.db.transaction(), self.db.cursor() as cur:
            cur.execute("SET LOCAL vega.allow_history_delete = 'on'")
            _merge_history_table_by_key(
                cur, "core", "player_transfers", "player_id", gone, stays, ("source_key",),
                value_cols=("fee_eur",), extra_where="source='transfermarkt' AND source_key IS NOT NULL",
            )
        self._both_absences(stays)

    def test_before_the_final_sweep_the_only_honours_publication_moves_with_its_source(self):
        gone, stays = self.left["I. Daf"], self.kept["Ilan Daf"]
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('player','wikidata','Q1234',%s)""", gone)
        self.x("""UPDATE core.players SET honours_fetched_at=now(),honours_revision=33,
                  honours_source_url='https://en.wikipedia.org/wiki/Daf' WHERE id=%s""", gone)
        self.x("""INSERT INTO core.player_honour_titles(player_id,seq,category,name,team,seasons)
                  VALUES (%s,0,'team','Winner','North',ARRAY['2024'])""", gone)
        self.repair(only={gone: stays})
        self.assertEqual(self.x("SELECT player_id,revision,honours->0->>'name' FROM api.player_honours").fetchall(),
                         [(stays,33,'Winner')])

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

    def test_player_repairs_keep_partial_tables_even_after_a_recent_finish(self):
        for edition in self.cups.values():
            self.dirty(edition)
        self.calculate()
        one, kept = self.left["I. Daf"], self.kept["Ilan Daf"]
        unseen = self.club("Unreported club")
        self.x("UPDATE core.matches SET first_finished_at=now() WHERE competition_season_id=%s", self.cups[2021])
        for edition in self.cups.values():
            self.x("""INSERT INTO agg.standings(competition_season_id,team_id,position,played,won,drawn,lost,goals_for,goals_against,points)
                      VALUES (%s,%s,3,7,2,1,4,4,8,7)""", edition, unseen)
        before = self.x("SELECT xmin::text,* FROM agg.standings ORDER BY id").fetchall()
        self.assertEqual(self.repair(only={one: kept})["merged"], 1)
        self.calculate()
        self.calculate()  # A club pass used to request the whole edition on the next pass.
        self.assertEqual(self.sums(one), set())
        self.assertEqual(self.sums(kept), {(edition, 90) for edition in self.cups.values()})
        self.assertEqual(self.x("SELECT xmin::text,* FROM agg.standings ORDER BY id").fetchall(), before)
        self.assertTrue(self.one("""SELECT version FROM ops.resource_versions WHERE resource_kind='competition_season'
                                    AND resource_id=%s""", self.cups[2025]))

    def test_player_and_club_requests_together_still_update_the_table(self):
        from vega import calculator

        edition = self.cups[2025]
        self.dirty(edition)
        self.calculate()
        self.x("""UPDATE core.matches SET first_finished_at=now(),home_score=0,away_score=1
                  WHERE competition_season_id=%s""", edition)
        self.x("""INSERT INTO ops.dirty_scopes(scope_kind, competition_season_id, player_id, team_id)
                  VALUES ('player_season',%s,%s,%s), ('team_season',%s,NULL,%s), ('team_season',%s,NULL,%s)""",
               edition, self.left["I. Daf"], self.home, edition, self.home, edition, self.away)
        with self.roles() as calc:
            self.assertEqual(calculator.process_dirty(calc), 3)
        self.assertEqual(self.table(edition), {self.home: (1, 0), self.away: (1, 3)})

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
            calc.execute("SET lock_timeout='3s'")
            return repair_duplicate_entities(self.db, calc_conn=calc, dry_run=dry_run, **only)

    def edition(self, country, season):
        return self.one("SELECT id FROM core.competition_seasons WHERE competition_id = %s AND season_id = %s", self.kept[country], season)

    def add_appearance(self, season):
        edition, game, club = self.x(
            """SELECT cs.id, m.id, m.home_team_id
               FROM core.competition_seasons cs JOIN core.matches m ON m.competition_season_id=cs.id
               WHERE cs.competition_id=%s AND cs.season_id=%s ORDER BY m.id LIMIT 1""", self.left["IRL"], season,
        ).fetchone()
        player = self.one("INSERT INTO core.players(name) VALUES ('Scorer') RETURNING id")
        self.x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, touches)
                  VALUES (%s,%s,%s,%s,90,1,40)""", season, game, club, player)
        self.dirty(edition)
        self.table(edition)
        self.assertEqual(self.minutes(player), [(edition, 90)])
        return edition, player

    def minutes(self, player):
        return self.x("SELECT competition_season_id, minutes FROM agg.player_season_stats WHERE player_id=%s", player).fetchall()

    def test_preview_releases_the_calculator_before_scanning_clubs(self):
        from vega.panna import __main__ as cli, reconcile

        source = self.one("SELECT id FROM core.competition_seasons WHERE competition_id=%s AND season_id=2025", self.left["IRL"])
        self.assertEqual(self.x("UPDATE agg.standings SET points=points+1 WHERE competition_season_id=%s", source).rowcount, 4)
        before = self.state()
        for role, expected in (("owner", 0), ("vega_collect", 1)):
            opened = []

            def connect(dsn):
                calc = clubs.psycopg.connect(dsn, autocommit=True)
                calc.execute("SET ROLE vega_calc")
                opened.append(calc)
                return calc

            identities = reconcile._club_identities

            def clubs_after_leagues(*args, **kwargs):
                self.assertEqual(len(opened), expected)
                self.assertTrue(all(calc.closed for calc in opened))
                return identities(*args, **kwargs)

            with self.subTest(role=role), cli._LazyCalcConn(clubs.DSN, connect_fn=connect) as calc:
                if role == "vega_collect":
                    self.x("SET ROLE vega_collect")
                try:
                    with patch.object(reconcile, "_club_identities", side_effect=clubs_after_leagues) as scan:
                        result = reconcile.repair_duplicate_entities(self.db, calc_conn=calc, dry_run=True)
                    self.assertTrue(scan.called)
                    self.assertEqual(result["competitions_found"], 1)
                    self.assertEqual(result["held_competitions"], [[self.left["IRL"], self.kept["IRL"]]])
                finally:
                    self.x("RESET ROLE")
                self.assertEqual(self.state(), before)

    def test_interrupted_table_publication_can_finish_only_the_selected_pair(self):
        departing, retained = self.left["IRL"], self.kept["IRL"]
        source, player = self.add_appearance(2025)
        destination = self.edition("IRL", 2025)
        with patch("vega.calculator.make_table", side_effect=RuntimeError("publication interrupted")):
            with self.assertRaisesRegex(RuntimeError, "publication interrupted"):
                self.repair(only={departing: retained})
        self.assertEqual(self.one("SELECT count(*) FROM core.matches WHERE competition_season_id=%s", destination), 3)
        self.assertEqual(self.one("SELECT count(*) FROM agg.standings WHERE competition_season_id=%s", source), 4)
        self.assertEqual(self.repair(only={departing: self.kept["ISL"]})["competitions_merged"], 0)
        self.assertEqual(self.repair(True, only={departing: retained})["competitions_found"], 1)
        self.assertEqual(self.one("SELECT count(*) FROM agg.standings WHERE competition_season_id=%s", source), 4)
        self.x("UPDATE agg.standings SET points=points+1 WHERE competition_season_id=%s", source)
        self.assertEqual(self.repair(only={departing: retained})["competitions_merged"], 0)
        self.x("UPDATE agg.standings SET points=points-1 WHERE competition_season_id=%s", source)
        with patch("vega.panna.reconcile._rebind_provider_ids", side_effect=RuntimeError("retirement interrupted")):
            with self.assertRaisesRegex(RuntimeError, "retirement interrupted"):
                self.repair(only={departing: retained})
        self.assertEqual(self.one("SELECT count(*) FROM agg.standings WHERE competition_season_id=%s", source), 0)
        self.assertEqual(self.one("SELECT revision FROM ops.dirty_scopes WHERE competition_season_id=%s", destination), 1)
        self.assertEqual(self.repair(only={departing: retained})["competitions_merged"], 1)
        self.assertEqual(self.repair(only={departing: retained})["competitions_merged"], 0)
        self.assertEqual(self.one("SELECT count(*) FROM agg.standings WHERE competition_season_id=%s", source), 0)
        self.assertEqual(sorted(n for n, _ in self.table(destination).values()), [1, 1, 2, 2])
        self.assertEqual(self.minutes(player), [(destination, 90)])
        self.assertIsNone(self.edition("ISL", 2021))

    def test_retirement_commits_the_request_for_player_totals(self):
        from vega.panna.reconcile import repair_duplicate_entities

        departing, retained = self.left["IRL"], self.kept["IRL"]
        _, player = self.add_appearance(2025)
        destination = self.edition("IRL", 2025)
        db = self.db

        class StopAfterRetirement:
            def __getattr__(self, attr):
                return getattr(db, attr)

            @contextmanager
            def transaction(self, *args, **kwargs):
                with db.transaction(*args, **kwargs) as tx:
                    yield tx
                if not db.execute("SELECT id FROM core.competitions WHERE id=%s", (departing,)).fetchone():
                    raise RuntimeError("retired")

        with self.roles() as calc, self.assertRaisesRegex(RuntimeError, "retired"):
            calc.execute("SET lock_timeout='3s'")
            repair_duplicate_entities(StopAfterRetirement(), calc_conn=calc, only={departing: retained})
        self.assertEqual(self.repair(only={departing: retained})["competitions_merged"], 0)
        self.assertEqual(self.one("SELECT revision FROM ops.dirty_scopes WHERE competition_season_id=%s", destination), 1)
        self.table(destination)
        self.assertEqual(self.minutes(player), [(destination, 90)])

    def test_knockout_overlap_keeps_the_players_minutes_on_an_empty_peer(self):
        departing, retained = self.left["IRL"], self.kept["IRL"]
        source = self.one("SELECT id FROM core.competition_seasons WHERE competition_id=%s AND season_id=2021", departing)
        semi = self.one("""INSERT INTO core.rounds(competition_season_id,name,stage)
                           VALUES (%s,'Semi-finals','knockout') RETURNING id""", source)
        self.x("UPDATE core.matches SET round_id=%s WHERE competition_season_id=%s", semi, source)
        _, player = self.add_appearance(2021)
        self.assertEqual(self.table(source), {})
        target = self.one("""INSERT INTO core.competition_seasons(competition_id, season_id, native_label)
                             VALUES (%s,2021,'2021') RETURNING id""", retained)
        self.assertEqual(self.repair(only={departing: retained})["competitions_merged"], 1)
        self.assertEqual(self.table(target), {})
        self.assertEqual(self.minutes(player), [(target, 90)])

    def test_same_fixture_twice_cannot_award_two_wins(self):
        source, target = self.left["IRL"], self.kept["IRL"]
        edition = self.edition("IRL", 2025)
        self.x("UPDATE core.matches SET match_date='2025-09-20', home_score=2, away_score=1 WHERE competition_season_id=%s", edition)
        before = self.state()
        for dry in (True, False, False):
            result = self.repair(dry, only={source: target})
            self.assertEqual(result["competitions_found"], 0)
            self.assertEqual(result["held_competitions"], [[source, target]])
            self.assertEqual(self.state(), before)
        self.x("UPDATE core.matches SET match_date='2025-09-01' WHERE competition_season_id=%s", edition)
        self.assertEqual(self.repair(only={source: target})["competitions_merged"], 1)
        self.assertEqual(max(points for _, points in self.table(edition).values()), 6)

    def test_competition_rechecks_both_provider_keys_after_planning(self):
        from vega.panna import reconcile

        original = reconcile._rebuildable_overlap
        for country in ("IRL", "ISL"):
            departing, retained = self.left[country], self.kept[country]
            with self.subTest(country=country), clubs.psycopg.connect(clubs.DSN, autocommit=True) as concurrent:
                concurrent.execute("SET ROLE vega_collect")
                concurrent.execute("SET lock_timeout='2s'")
                changed = False

                def after_plan(*args):
                    nonlocal changed
                    result = original(*args)
                    if not changed:
                        if country == "IRL":
                            concurrent.execute(
                                """INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                                   VALUES ('competition','pitchapi','l_998877',%s)""", (departing,),
                            )
                        else:
                            concurrent.execute(
                                """UPDATE core.provider_ids SET is_current=false
                                   WHERE entity_type='competition' AND provider='pitchapi' AND entity_id=%s""", (retained,),
                            )
                        changed = True
                    return result

                with patch.object(reconcile, "_rebuildable_overlap", after_plan):
                    done = self.repair(only={departing: retained})
                self.assertTrue(changed)
                self.assertEqual(done["competitions_merged"], 0)
                self.assertEqual(self.one("SELECT count(*) FROM core.competition_seasons WHERE competition_id=%s", departing), 2)

    def test_competition_honours_a_cup_marker_added_after_reparenting(self):
        from vega.panna.reconcile import repair_duplicate_entities

        departing, retained = self.left["IRL"], self.kept["IRL"]
        ed = self.one("SELECT id FROM core.competition_seasons WHERE competition_id=%s AND season_id=2025", departing)
        db = self.db
        with self.roles() as calc, clubs.psycopg.connect(clubs.DSN, autocommit=True) as concurrent:
            concurrent.execute("SET ROLE vega_collect")
            concurrent.execute("SET lock_timeout='2s'")

            class ProtectAfterMove:
                def __getattr__(self, attr):
                    return getattr(db, attr)

                @contextmanager
                def transaction(self, *args, **kwargs):
                    with db.transaction(*args, **kwargs) as tx:
                        yield tx
                    concurrent.execute(
                        """UPDATE core.competition_seasons SET cup_key='open-cups:test:2025'
                           WHERE id=%s AND cup_key IS NULL
                           AND NOT EXISTS (SELECT 1 FROM core.matches WHERE competition_season_id=%s)""", (ed, ed),
                    )

            result = repair_duplicate_entities(ProtectAfterMove(), calc_conn=calc, only={departing: retained})
        self.assertEqual(self.one("SELECT cup_key FROM core.competition_seasons WHERE id=%s", ed), "open-cups:test:2025")
        self.assertEqual(result["competitions_merged"], 0)
        self.assertEqual(self.repair(only={departing: retained})["competitions_merged"], 0)

    def test_competition_cannot_discard_a_published_selection(self):
        departing, retained = self.left["IRL"], self.kept["IRL"]
        ed, mid, team = self.x(
            """SELECT cs.id,m.id,m.home_team_id FROM core.competition_seasons cs JOIN core.matches m ON m.competition_season_id=cs.id
               WHERE cs.competition_id=%s AND cs.season_id=2025 ORDER BY m.id LIMIT 1""", departing,
        ).fetchone()
        player = self.one("INSERT INTO core.players(name) VALUES ('Selected') RETURNING id")
        self.x("""INSERT INTO agg.league_rounds(competition_season_id,round_key,season_id,label,window_start,window_end,
                         matches,played,excused,last_match_at,status,closed_at)
                  VALUES (%s,'R1',2025,'First','2025-09-20','2025-09-21',1,1,0,'2025-09-20','closed',now())""", ed)
        self.x("""INSERT INTO agg.round_teams(competition_season_id,round_key,slot,line,slot_role,formation,
                         player_id,team_id,match_id,season_id,role,minutes,z)
                  VALUES (%s,'R1',1,3,'midfielder','442',%s,%s,%s,2025,'midfielder',90,1.6)""", ed, player, team, mid)
        for dry in (True, False, False):
            with self.subTest(dry=dry):
                result = self.repair(only={departing: retained}, dry_run=dry)
                self.assertEqual(self.x("SELECT player_id,match_id FROM agg.round_teams").fetchall(), [(player, mid)])
                self.assertEqual(result["competitions_found"], 0)

    def test_competition_keeps_a_unique_trophy_family_and_refreshes_match_tags_once(self):
        departing, retained = self.left["IRL"], self.kept["IRL"]
        self.x("""INSERT INTO core.competition_prestige(competition_id,prestige,family,source)
                  VALUES (%s,1.1,'national_title','reviewed')""", departing)
        versions = self.x("""SELECT m.id,m.revision FROM core.matches m
                              JOIN core.competition_seasons s ON m.competition_season_id=s.id
                              WHERE s.competition_id=%s ORDER BY m.id""", departing).fetchall()
        self.assertEqual(len(versions), 4)
        for _ in range(2):
            self.repair(only={departing: retained})
            with self.subTest("mapping"):
                self.assertEqual(self.x("SELECT competition_id,family,source FROM core.competition_prestige").fetchall(),
                                 [(retained, "national_title", "reviewed")])
            with self.subTest("tags"):
                self.assertEqual(self.x("SELECT id,revision FROM core.matches WHERE id=ANY(%s) ORDER BY id",
                                        [mid for mid, _ in versions]).fetchall(), [(mid, rev+1) for mid, rev in versions])

    def test_competition_holds_conflicting_trophy_families(self):
        departing, retained = self.left["IRL"], self.kept["IRL"]
        self.x("""INSERT INTO core.competition_prestige(competition_id,prestige,family)
                  VALUES (%s,1.1,'national_title'), (%s,1,'regional_title')""", departing, retained)
        self.assertEqual(self.repair(only={departing: retained})["competitions_merged"], 0)
        self.assertEqual(self.one("SELECT count(*) FROM core.competition_prestige"), 2)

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
