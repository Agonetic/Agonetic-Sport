"""The competition purge under the production roles on this schema, written before the code: FAILURE_MODES.md §35
(35j–35k) and §36 (36e). The collection role (vega_collect) and the calculations' role (vega_calc) each on their own connection
(017_roles.sql), on a disposable local PostgreSQL (VEGA_V2_SCOPE_PURGE_TEST_DSN, database vega_v2_scope_purge_test).

Failure modes: a table the collection role may only read and insert into (the reviewed proofs of 142, 143 and 146)
blocks the deletion; main's purge sends its DELETE there anyway (42501), after its calculations' half has already
cleared agg and marked the rankings; or it gives up on every later competition. Expected: a competition such a proof
names is held whole (nothing removed, agg included) and reported with the table; the others are removed as on main;
no privilege is added.
"""

import contextlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vega import scope  # noqa: E402
from template_base import fresh  # noqa: E402

try:
    import psycopg
except ImportError:
    psycopg = None
DSN = os.environ.get("VEGA_V2_SCOPE_PURGE_TEST_DSN")
KEPT, NAMED = "l_purgeA", "l_purgeB"  # two removed PitchAPI leagues (scope.REMOVED in the test)


@unittest.skipUnless(DSN and psycopg, "requires a disposable local scope purge DB (VEGA_V2_SCOPE_PURGE_TEST_DSN) and psycopg")
class PurgeUnderRolesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_scope_purge_test":
            raise RuntimeError("dedicated local scope purge DB required")
        cls.db = fresh(DSN)

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE")
        cls.db.close()

    def setUp(self):
        from vega.store import connect_local

        self.x = self.db.execute
        self.x("""TRUNCATE core.matches, core.rounds, core.competition_seasons, core.competitions, core.provider_ids, core.teams,
                  core.assets, ops.provider_games, ops.family_provenance, core.match_actions, ops.fetch_jobs, ops.reference_state,
                  ops.independent_fixture_results, ops.native_squad_snapshots, ops.archive_removals, agg.team_season_stats, agg.power_runs RESTART IDENTITY CASCADE""")
        self.collect, self.calc = connect_local(DSN), connect_local(DSN)
        self.addCleanup(self.collect.close)
        self.addCleanup(self.calc.close)
        self.collect.execute("SET ROLE vega_collect")
        self.calc.execute("SET ROLE vega_calc")

    def privileges(self):
        return self.x("""SELECT table_schema, table_name, privilege_type FROM information_schema.role_table_grants
                         WHERE grantee IN ('vega_collect', 'vega_calc') ORDER BY 1, 2, 3""").fetchall()

    def league(self, key, season):
        """A removed league's competition, one edition, two finished matches between two teams, the calculations'
        season row of each team and a published player ranking of the season."""
        from vega.store import Store

        x = self.x
        season_id = Store(self.db).season(season)
        comp = x("INSERT INTO core.competitions(name) VALUES (%s) RETURNING id", (key,)).fetchone()[0]
        x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('competition', 'pitchapi', %s, %s)", (key, comp))
        edition = x("INSERT INTO core.competition_seasons(competition_id, season_id) VALUES (%s, %s) RETURNING id", (comp, season_id)).fetchone()[0]
        teams = [x("INSERT INTO core.teams(name) VALUES (%s) RETURNING id", (f"{key} {n}",)).fetchone()[0] for n in (1, 2)]
        for day, (home, away) in (("01", teams), ("08", teams[::-1])):
            x("""INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id, home_score, away_score, source)
                 VALUES (%s, %s, %s, 'finished', %s, %s, 1, 0, 'pitchapi')""", (edition, season_id, f"{season[:4]}-10-{day}", home, away))
        for team in teams:
            x("""INSERT INTO agg.team_season_stats(team_id, competition_season_id, season_id, matches, won, drawn, lost, goals_for, goals_against,
                                                   points, clean_sheets) VALUES (%s, %s, %s, 2, 1, 0, 1, 1, 1, 3, 1)""", (team, edition, season_id))
        x("INSERT INTO agg.power_runs(kind, season_id, method_version, status) VALUES ('players', %s, 'test', 'published')", (season_id,))
        return comp, edition, season_id

    def held_state(self, comp, edition, season_id):
        return (self.x("SELECT count(*) FROM core.competitions WHERE id = %s", (comp,)).fetchone()[0],
                self.x("SELECT count(*) FROM core.competition_seasons WHERE id = %s", (edition,)).fetchone()[0],
                self.x("SELECT count(*) FROM core.matches WHERE competition_season_id = %s", (edition,)).fetchone()[0],
                self.x("SELECT count(*) FROM agg.team_season_stats WHERE competition_season_id = %s", (edition,)).fetchone()[0],
                self.x("SELECT method_version FROM agg.power_runs WHERE season_id = %s", (season_id,)).fetchall(),
                self.x("SELECT count(*) FROM core.provider_ids WHERE entity_type = 'competition' AND entity_id = %s", (comp,)).fetchone()[0])

    def purge(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(scope, "REMOVED", {KEPT: "test", NAMED: "test"}):
            return scope.purge(self.collect, self.calc), out.getvalue()

    def test_removed_profiles_retire_outstanding_jobs_and_restart_on_a_real_fixture(self):
        from vega import jobs, profiles
        from vega.normalize import normalize_family
        from vega.store import Store, StoreError

        x, store = self.x, Store(self.collect)
        _, gone, year = self.league(NAMED, "2025/2026")
        _, kept, _ = self.league("l_steady", "2026/2027")
        x("UPDATE core.competition_seasons SET native_label='2026/2027' WHERE id=%s", (kept,))
        home, away, third = (team for team, in x("SELECT id FROM core.teams ORDER BY id LIMIT 3"))
        jobs.enqueue(self.collect, "reference", "team", entity_type="team", entity_id=away)
        done = jobs.claim(self.collect, "reference", family="team")
        jobs.ack(self.collect, done["id"], done["lease_token"])
        for key, team in (("t_000001", home), ("t_000003", third), ("t_000002", away)):
            x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES('team','pitchapi',%s,%s)", (key, team))
            profiles.queue_first_seen(self.collect, "team", team)
        played = x("SELECT min(id) FROM core.matches WHERE competition_season_id=%s", (gone,)).fetchone()[0]
        x("UPDATE core.matches SET away_team_id=%s WHERE competition_season_id=%s AND id<>%s", (third, gone, played))
        with self.collect.transaction():
            player = store.entity("player", "p_000004", {"name": "Absent"})
        x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id) VALUES (%s,%s,%s,%s)", (year, played, home, player))
        job = jobs.claim(self.collect, "reference", family="team")
        self.assertEqual(job["entity_id"], home)
        lease = (job["id"], job["lease_token"])
        shared = jobs.claim(self.collect, "reference", family="team")
        self.assertEqual(shared["entity_id"], third)
        existing = "SELECT id, state, lease_token, xmin::text FROM ops.fetch_jobs WHERE id = ANY(%s) ORDER BY id"
        retained = ([done["id"], shared["id"]],)
        before = x(existing, retained).fetchall()
        self.assertEqual(self.purge()[0]["matches"], 2)
        jobs_left = """SELECT entity_type, entity_id FROM ops.fetch_jobs WHERE lane='reference' AND state<>'done' ORDER BY 1, 2"""
        states = "SELECT entity_type, entity_id FROM ops.reference_state WHERE provider='pitchapi' ORDER BY 1, 2"
        with self.subTest("retire pending and leased profiles"):
            self.assertEqual(x(jobs_left).fetchall(), [("team", third)])
            self.assertEqual(x(existing, retained).fetchall(), before)
        with self.subTest("restart team and player only once"):
            fixture = {"id": "m_123456", "season": "2026/2027", "date": "2026-09-11", "league": {"id": "l_steady"},
                       "status": "finished", "score_home": 2, "score_away": 0,
                       "home_team": {"id": "t_000001", "name": f"{NAMED} 1"},
                       "away_team": {"id": "t_000003", "name": "l_steady 1"}}
            lineup = {"home_team": fixture["home_team"], "away_team": fixture["away_team"],
                      "home": {"starters": [{"player_id": "p_000004", "name": "Absent"}], "subs": []},
                      "away": {"starters": [], "subs": []}}
            for _ in range(2):
                mid, = store.save_matches(normalize_family("summary", fixture), kept)
                store.save_family(mid, "lineups", normalize_family("lineups", lineup, match_id="m_123456"))
                expected = [("player", player), ("team", home), ("team", third)]
                self.assertEqual(sorted(x(states)), sorted(expected))
                self.assertEqual(sorted(x(jobs_left)), sorted(expected))
                self.assertEqual(x(existing, retained).fetchall(), before)
        with self.subTest("a delayed write cannot take over the new job"):
            payload = normalize_family("team", {"id": "t_000001", "name": "Stale profile"})
            with self.assertRaisesRegex(StoreError, "LEASE_LOST"):
                profiles.save_profile(store, "team", "t_000001", payload, lease=lease)

    def test_partial_match_players_keep_exactly_the_profiles_still_in_coverage(self):
        from vega import jobs
        from vega.normalize import normalize_family
        from vega.store import Store

        x, store = self.x, Store(self.collect)
        _, gone, year = self.league(NAMED, "2025/2026")
        _, kept, later = self.league("l_steady", "2026/2027")

        def partial(edition):
            mid, home = x("""SELECT id, home_team_id FROM core.matches
                             WHERE competition_season_id=%s ORDER BY id LIMIT 1""", (edition,)).fetchone()
            match, team = f"m_{mid:06}", f"t_{home:06}"
            x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                 VALUES ('match','pitchapi',%s,%s), ('team','pitchapi',%s,%s)""", (match, mid, team, home))

            def player(n):
                return {"id": f"p_{mid * 100 + n:06}", "name": f"Player {mid}-{n}"}

            for family, data in (
                ("events", {"events": [
                    {"team_id": team, "event_type": "Goal", "player": player(1)},
                    {"team_id": team, "event_type": "YellowCard", "player": player(2)},
                    {"team_id": team, "event_type": "Substitution", "player": player(3), "sub_in_player": player(4)},
                ]}),
                ("shots", {"periods": [{"period": "FirstHalf", "shots": [
                    {"team_id": team, "player": player(5), "keeper": player(6), "event_type": "AttemptSaved"},
                ]}]}),
            ):
                store.save_family(mid, family, normalize_family(family, data, match_id=match))
            return mid, home, [store.resolve("player", player(i)["id"]) for i in range(1, 7)]

        # A retained fixture with no team sheet or player stats is still a sighting.
        _, _, shared = partial(kept)
        old, team, retired = partial(gone)
        x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
             SELECT %s,%s,%s,p,false FROM unnest(%s::integer[]) p""", (year, old, team, shared))
        claimed = jobs.claim(self.collect, "reference", family="player")
        self.assertIn(claimed["entity_id"], shared)

        def profiles():
            return x("""SELECT r.entity_id, r.xmin::text, r.updated_at, j.id, j.state, j.lease_token, j.xmin::text
                        FROM ops.reference_state r JOIN ops.fetch_jobs j USING (entity_type, entity_id)
                        WHERE r.provider='pitchapi' AND r.entity_type='player' AND j.lane='reference'
                        ORDER BY r.entity_id""").fetchall()

        before = profiles()
        self.assertCountEqual([row[0] for row in before], shared + retired)
        self.assertEqual(self.purge()[0]["matches"], 2)
        self.assertEqual(self.purge()[0], {})
        self.assertEqual(profiles(), [row for row in before if row[0] in shared])
        self.assertCountEqual([pid for pid, in x("SELECT entity_id FROM ops.reference_state WHERE entity_type='player'")], shared)
        self.assertCountEqual([pid for pid, in x("SELECT entity_id FROM ops.fetch_jobs WHERE entity_type='player'")], shared)
        self.assertEqual(x("SELECT count(*) FROM core.match_events WHERE season_id=%s", (later,)).fetchone(), (3,))

    def test_country_withdrawal_checks_every_match_role_before_removing_details(self):
        from vega.store import Store

        x, store = self.x, Store(self.collect)
        _, gone, year = self.league("l_gone01", "2024/2025")
        _, kept, later = self.league("l_steady", "2026/2027")
        x("UPDATE core.competition_seasons SET archive_country='Suède' WHERE id=%s", (gone,))
        # Each player has just one role in the match. The two ends of a pass
        # or a substitution need not have their own line-up or statistics.
        def partial(edition, season):
            mid = x("SELECT min(id) FROM core.matches WHERE competition_season_id=%s", (edition,)).fetchone()[0]
            people = []

            def player():
                key = f"p_{mid * 100 + len(people):06}"
                people.append(store.entity("player", key, {"name": key}))
                return people[-1]

            for table, fields in (
                ("lineup_players", {"is_starter": False}),
                ("player_match_stats", {}),
                ("player_match_half_stats", {"period": "second_half"}),
                ("player_match_advanced", {}),
                ("player_heatmaps", {}),
                ("player_physical_match", {"source": "pitchapi", "as_of": "2026-11-01"}),
                ("pass_network_nodes", {}),
                ("match_actions", {"ordinal": 1}),
                ("opta_lineup_details", {}),
                ("opta_player_match_extra", {}),
                ("opta_player_xmetrics", {}),
                ("opta_shot_aggregates", {}),
                ("fbref_player_match_stats", {"fbref_match_key": "test"}),
                ("fbref_shots", {"fbref_match_key": "test", "shot_no": 1}),
                ("understat_player_match_stats", {"understat_match_key": "test"}),
                ("understat_shots", {"shot_no": 1}),
            ):
                row = dict(season_id=season, match_id=mid, player_id=player(), **fields)
                x(f"INSERT INTO core.{table} ({','.join(row)}) VALUES ({','.join(['%s'] * len(row))})", list(row.values()))
                # Native details do not cascade with the reset of core.matches.
                self.addCleanup(x, f"DELETE FROM core.{table} WHERE season_id=%s AND match_id=%s", (season, mid))
            x("""INSERT INTO core.pass_network_edges(season_id, match_id, from_player_id, to_player_id)
                 VALUES (%s,%s,%s,%s)""", (season, mid, player(), player()))
            x("""INSERT INTO core.international_goals(match_id, position, side, own_goal, penalty, player_id)
                 VALUES (%s,1,'home',false,false,%s)""", (mid, player()))
            return mid, people

        old, retired = partial(gone, year)
        _, shared = partial(kept, later)
        x("""INSERT INTO core.player_match_stats(season_id, match_id, player_id)
             SELECT %s,%s,p FROM unnest(%s::integer[]) p""", (year, old, shared))
        # A detached row outside any live fixture cannot keep a profile alive.
        x("INSERT INTO core.opta_lineup_details(season_id, match_id, player_id) VALUES (%s,999999,%s)", (later, retired[0]))
        self.addCleanup(x, "DELETE FROM core.opta_lineup_details WHERE season_id=%s AND match_id=999999", (later,))
        removed = scope.purge(self.collect, self.calc, country_plan=scope.country_plan(self.collect))
        self.assertEqual(removed, {"matches": 2, "editions": 1, "competitions": 1})
        for table in ("ops.reference_state", "ops.fetch_jobs"):
            self.assertEqual(x(f"""WITH expected AS (SELECT unnest(%s::integer[]) AS player),
                                        actual AS (SELECT entity_id FROM {table} WHERE entity_type='player')
                                   (TABLE actual EXCEPT ALL TABLE expected)
                                   UNION ALL (TABLE expected EXCEPT ALL TABLE actual)""", (shared,)).fetchall(), [], table)

    def test_international_host_is_not_the_owner_and_unlinked_native_score_is_withdrawn(self):
        old = self.league("l_aaabbc", "2024/2025")
        cup = self.league("l_uuuefa", "2025/2026")
        self.x("INSERT INTO core.countries(code) VALUES('SWE') ON CONFLICT DO NOTHING")
        self.x("UPDATE core.competitions SET country_code='SWE',is_international=(id=%s)", (cup[0],))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'match','pitchapi','m_123456',min(id) FROM core.matches WHERE competition_season_id=%s""", (old[1],))
        self.x("""INSERT INTO ops.independent_fixture_results(match_key,status,family,observed_at,match_date,
                     home_key,away_key,home_name,away_name,home_score,away_score)
                  VALUES ('m_123456','finished','calendar',now(),current_date,'t_aaaaaa','t_bbbbbb','A','B',1,1)""")
        plan = scope.country_plan(self.collect)
        self.assertEqual([x["competition"] for x in plan], [old[0]])
        self.assertEqual(scope.purge(self.collect, self.calc, country_plan=plan)["matches"], 2)
        self.assertEqual(self.x("SELECT status,home_score,away_name FROM ops.independent_fixture_results").fetchall(),
                         [("withdrawn", None, None)])
        self.assertEqual(self.held_state(*cup)[:4], (1, 1, 2, 2))

    def test_a_protected_second_country_holds_the_whole_plan_including_rankings(self):
        old = self.league("l_gone", "2024/2025")
        held = self.league("l_held", "2025/2026")
        self.x("UPDATE core.competition_seasons SET archive_country='Chypre'")
        asset = self.x("INSERT INTO core.assets(kind, source_url) VALUES ('logo', 'https://media.test/logo.png') RETURNING id").fetchone()[0]
        self.x("""INSERT INTO core.family_artwork_qualifications(competition_id, asset_id, certificate, manifest_sha256)
                  VALUES (%s, %s, '{"asset_role":"competition_logo","competition_identity_only":"true"}'::jsonb, %s)""",
               (held[0], asset, "3" * 64))
        before = [self.held_state(*r) for r in (old, held)]
        with self.assertRaisesRegex(RuntimeError, "PROTECTED_COMPETITION"):
            scope.purge(self.collect, self.calc, country_plan=scope.country_plan(self.collect))
        self.assertEqual([self.held_state(*r) for r in (old, held)], before)

    def test_operator_withdrawal_only_accepts_the_exact_current_plan(self):
        self._withdraw_archive("Suède", "SWE")

    def test_withdraw_new_zealand_domestic_editions(self):
        self._withdraw_archive("Nouvelle-Zélande", "NZL")

    def _withdraw_archive(self, archive, code):
        import json
        import subprocess
        old = self.league("l_report", "2024/2025")
        kept = self.league("l_kept", "2025/2026")
        self.x("UPDATE core.competition_seasons SET archive_country=%s WHERE id=%s", (archive, old[1]))

        def run(*args, expected=0):
            env = dict(os.environ, V2_DATABASE_URL=DSN, V2_CALC_DATABASE_URL=DSN,
                       PYTHONPATH=os.pathsep.join(sys.path))
            if args[0] == "--country-plan":
                env["PGOPTIONS"] = "-c default_transaction_read_only=on"
            else:
                env["PGOPTIONS"] = "-c lock_timeout=1500 -c idle_in_transaction_session_timeout=5000"
            r = subprocess.run([sys.executable, "-m", "vega.worker", *args], env=env, text=True,
                               capture_output=True, timeout=40)
            self.assertNotIn(DSN, r.stdout + r.stderr)
            self.assertEqual(r.returncode, expected, (r.stderr + r.stdout)[-240:])
            return json.loads(r.stdout.splitlines()[-1])

        # A calculated zero queues a dated-player refresh on deletion.
        # Its foreign key checks the very fixture the collector has pinned.
        flags = [k for k, in self.x("""SELECT attname FROM pg_attribute
                 WHERE attrelid='agg.match_zeros'::regclass AND attnum>0 AND NOT attisdropped
                   AND atttypid='boolean'::regtype ORDER BY attnum""")]
        self.assertIn("goals", flags)
        self.x(f"""INSERT INTO agg.match_zeros(season_id, match_id, competition_season_id, {','.join(flags)})
                  SELECT season_id,id,competition_season_id,{','.join('false' for _ in flags)}
                  FROM core.matches WHERE competition_season_id IN (%s,%s)""", (old[1], kept[1]))
        preview = run("--country-plan")
        self.assertEqual(preview["targets"], [{"id": old[0], "name": "l_report", "country": code,
                                               "matches": 2, "editions": 1}])
        self.assertEqual(self.held_state(*old)[:4], (1, 1, 2, 2))
        self.x("UPDATE core.competitions SET name='New name' WHERE id=%s", (old[0],))
        self.assertEqual(run("--country-withdraw", preview["sha256"], expected=1)["status"], "changed")
        self.assertEqual(self.held_state(*old)[:4], (1, 1, 2, 2))
        token = run("--country-plan")["sha256"]
        self.assertEqual(run("--country-withdraw", token)["removed"], dict(matches=2, editions=1, competitions=1))
        self.assertEqual(run("--country-plan")["targets"], [])
        self.assertEqual(self.x("SELECT DISTINCT competition_season_id FROM agg.match_zeros").fetchall(), [(kept[1],)])
        self.assertEqual(self.x("SELECT count(*) FROM ops.dated_player_pending WHERE season_id=%s",
                                (old[2],)).fetchone()[0], 0)
        self.assertEqual(self.held_state(*kept)[:4], (1, 1, 2, 2))

    def test_archived_country_is_checked_before_either_role_deletes(self):
        old = self.league("l_archive", "2024/2025")
        kept = self.league("l_other", "2025/2026")
        self.x("UPDATE core.competition_seasons SET archive_country='Chypre' WHERE id=%s", (old[1],))
        plan = scope.country_plan(self.collect)
        self.assertEqual([r["competition"] for r in plan], [old[0]])
        mid = self.x("SELECT min(id) FROM core.matches WHERE competition_season_id=%s", (kept[1],)).fetchone()[0]
        self.x("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,
                     home_club,away_club,minutes,shoot_out,match_id)
                     VALUES ('200','ZYPA',2026,'2026-03-01','A','B',90,false,%s)""", (mid,))
        with self.assertRaisesRegex(RuntimeError, "SHARED_REPORT_CODE"):
            scope.purge(self.collect, self.calc, country_plan=plan)
        self.assertEqual(self.held_state(*old)[:4], (1, 1, 2, 2))
        self.x("DELETE FROM ops.provider_games WHERE game_key='200'")
        self.x("SELECT pg_advisory_lock(hashtextextended('vega_v2_panna_sync',0))")
        try:
            with self.assertRaisesRegex(RuntimeError, "BUSY"):
                scope.purge(self.collect, self.calc, country_plan=plan)
        finally:
            self.x("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync',0))")
        self.assertEqual(self.held_state(*old)[:4], (1, 1, 2, 2))
        self.assertEqual(scope.purge(self.collect, self.calc, country_plan=plan)["matches"], 2)

    def test_historical_memberships_and_snapshot_counts_use_the_same_scope_on_replay(self):
        self.x("""INSERT INTO ops.native_squad_snapshots(observed_at, asset_sha256, memberships, clubs)
                  VALUES ('2028-01-01',repeat('0',64),4,3),('2028-01-02',repeat('1',64),2,2)""")
        self.x("""INSERT INTO ops.native_squad_memberships(observed_at,player_key,club_key,league,
                        source_season,membership_type) VALUES
                        ('2028-01-01','p1','a','Allsvenskan','2027','club'),
                        ('2028-01-01','p2','b','EPL','2027','club'),
                        ('2028-01-01','p3','b','EPL','2027','club'),
                        ('2028-01-02','p4','c','Cyprus_First','2027','club'),
                        ('2028-01-01','p5','d','NZ_National_League','2027','club'),
                        ('2028-01-02','p6','e','NZ_Chatham_Cup','2027','club')""")
        grants = self.privileges()
        with self.db.transaction():
            self.x((ROOT / "sql/335_country_rosters.sql").read_text())
        for migration in (ROOT / "sql").glob("*_nz_rosters.sql"):
            for _ in range(2):
                with self.db.transaction():
                    self.x(migration.read_text())
        self.assertEqual(self.x("SELECT memberships,clubs FROM ops.native_squad_snapshots").fetchall(), [(2, 1)])
        self.assertEqual(self.x("SELECT DISTINCT league FROM ops.native_squad_memberships").fetchall(), [("EPL",)])
        self.assertEqual(self.privileges(), grants)

    def test_a_kept_club_calendar_cannot_restore_an_excluded_cup(self):
        from datetime import date, datetime, timezone
        from vega import match_reports
        game = match_reports.Game("133", date(2026, 5, 6), "100", "210", 1, 0, 90, False, None, "SLP")
        match_reports.write_games(self.collect, "club", 2026, [game, game._replace(key="135", code="ZYPA"),
                                                game._replace(key="136", code="NZP1"), game._replace(key="137", code="NZNL"),
                                                game._replace(key="139", code="NCL1"), game._replace(key="140", code="NNL1"),
                                                game._replace(key="141", code="NSL1"),
                                                game._replace(key="138", code="NNLP"), game._replace(key="134", code="CL")],
                                  datetime.now(timezone.utc), 2026)
        self.assertEqual(self.x("SELECT competition_code FROM ops.provider_games").fetchall(), [("CL",)])

    def test_country_purge_covers_uncoded_cups_without_following_clubs_into_europe(self):
        for code in ("SWE", "SCO"):
            self.x("INSERT INTO core.countries(code) VALUES (%s) ON CONFLICT DO NOTHING", (code,))
        league, cup, europe, scotland = [
            self.league("l_new00" + str(i), f"{year}/{year + 1}")
            for i, year in enumerate(range(2025, 2029))
        ]
        self.x("UPDATE core.competitions SET country_code='SWE' WHERE id=%s", (league[0],))
        self.x("UPDATE core.competitions SET country_code='SCO' WHERE id=%s", (scotland[0],))
        self.x("""UPDATE core.provider_ids SET provider='opta',provider_key='Svenska_Cupen'
                  WHERE entity_type='competition' AND entity_id=%s""", (cup[0],))
        self.x("UPDATE core.competitions SET kind='cup' WHERE id=ANY(%s)", ([cup[0], europe[0]],))
        team = self.x("SELECT home_team_id FROM core.matches WHERE competition_season_id=%s LIMIT 1", (league[1],)).fetchone()[0]
        self.x("UPDATE core.matches SET home_team_id=%s WHERE competition_season_id=%s", (team, europe[1]))
        from vega.panna.identity_guard import baseline_report
        self.x("""INSERT INTO core.match_redirects(old_match_id,match_id)
                  SELECT 5000+competition_season_id,min(id) FROM core.matches
                  WHERE competition_season_id=ANY(%s) GROUP BY competition_season_id""", ([cup[1], europe[1]],))
        self.assertTrue(baseline_report(self.db, create=True)["ok"])
        self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal)
                  SELECT season_id,id,1 FROM core.matches""")
        self.x("""INSERT INTO ops.family_provenance(match_id,family,provider)
                  SELECT id,'events','opta' FROM core.matches""")
        self.x("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,
                     home_club,away_club,minutes,shoot_out) VALUES
                     ('119','SEC',2026,'2026-03-01','A','B',90,false),
                     ('120','SFA',2026,'2026-03-01','A','B',90,false)""")
        before = scope.country_plan(self.collect)
        self.assertEqual(sorted(len(row["matches"]) for row in before), [2, 2])
        self.x("UPDATE core.competitions SET country_code='SCO' WHERE id=%s", (league[0],))
        with self.assertRaisesRegex(RuntimeError, "CHANGED"):
            scope.purge(self.collect, self.calc, country_plan=before)
        self.assertEqual(self.held_state(*league)[:4], (1, 1, 2, 2))
        self.assertEqual(self.held_state(*cup)[:4], (1, 1, 2, 2))
        self.x("UPDATE core.competitions SET country_code='SWE' WHERE id=%s", (league[0],))
        self.assertEqual(scope.purge(self.collect, self.calc, country_plan=before),
                         {"competitions": 2, "editions": 2, "matches": 4})
        for row in (league, cup):
            self.assertEqual(self.held_state(*row), (0, 0, 0, 0, [("purged",)], 0))
        for row in (europe, scotland):
            self.assertEqual(self.held_state(*row)[:4], (1, 1, 2, 2))
        self.assertEqual(self.x("SELECT count(*) FROM core.matches WHERE home_team_id=%s", (team,)).fetchone()[0], 2)
        self.assertEqual(self.x("SELECT count(*) FROM core.match_actions").fetchone()[0], 4)
        self.assertEqual(self.x("SELECT count(*) FROM ops.family_provenance").fetchone()[0], 4)
        self.assertEqual(self.x("SELECT competition_code FROM ops.provider_games").fetchall(), [("SFA",)])
        self.assertEqual(baseline_report(self.db)["decisions_changed"], 0)
        self.assertTrue(baseline_report(self.db)["ok"])
        self.x("DELETE FROM core.match_redirects WHERE old_match_id=%s", (5000 + europe[1],))
        self.assertEqual(baseline_report(self.db)["decisions_changed"], 1)
        self.assertEqual(scope.country_plan(self.collect), [])
        self.assertEqual(scope.purge(self.collect, self.calc, country_plan=[]), {})

    def test_35j_a_competition_without_proof_is_removed_under_the_roles(self):
        comp, edition, season_id = self.league(NAMED, "2025/2026")
        grants = self.privileges()  # after the seasons' partitions exist
        removed, _ = self.purge()
        self.assertEqual(removed, {"competitions": 1, "editions": 1, "matches": 2})
        self.assertEqual(self.held_state(comp, edition, season_id), (0, 0, 0, 0, [("purged",)], 0))
        self.assertEqual(self.purge()[0], {})
        self.assertEqual(self.privileges(), grants)

    def test_35ac_a_football_data_pair_does_not_hold_the_purge(self):
        # FAILURE_MODES.md §35.3: football-data.co.uk's pair names the match through ON DELETE SET NULL, never a blocking key.
        comp, edition, season_id = self.league(NAMED, "2019/2020")
        match = self.x("SELECT id FROM core.matches WHERE competition_season_id = %s ORDER BY id LIMIT 1", (edition,)).fetchone()[0]
        self.x("""INSERT INTO core.footballdata_matches(file_key, row_number, division, season_id, match_date, home_name, away_name,
                                                        home_goals, away_goals, match_id)
                  VALUES ('E0/2019', 2, 'E0', 2019, '2019-10-01', 'Witness Home', 'Witness Away', 1, 0, %s)""", (match,))
        grants = self.privileges()
        removed, printed = self.purge()
        self.assertEqual(removed, {"competitions": 1, "editions": 1, "matches": 2})
        self.assertNotIn("held", printed)
        self.assertEqual(self.held_state(comp, edition, season_id), (0, 0, 0, 0, [("purged",)], 0))
        self.assertEqual(self.x("SELECT row_number, match_id FROM core.footballdata_matches WHERE file_key = 'E0/2019'").fetchall(), [(2, None)])
        self.assertEqual(self.privileges(), grants)

    def test_35k_a_competition_an_artwork_proof_names_is_held_whole(self):
        held = self.league(KEPT, "2024/2025")
        gone = self.league(NAMED, "2025/2026")
        asset = self.x("INSERT INTO core.assets(kind, source_url) VALUES ('logo', 'https://media.test/logo.png') RETURNING id").fetchone()[0]
        self.x("""INSERT INTO core.family_artwork_qualifications(competition_id, asset_id, certificate, manifest_sha256)
                  VALUES (%s, %s, '{"asset_role": "competition_logo", "competition_identity_only": "true"}'::jsonb, %s)""",
               (held[0], asset, "3" * 64))
        before, grants = self.held_state(*held), self.privileges()
        removed, printed = self.purge()
        self.assertEqual(removed, {"competitions": 1, "editions": 1, "matches": 2, "held": 1})
        self.assertIn(f"scope purge held competition={held[0]} tables=core.family_artwork_qualifications", printed)
        self.assertEqual(self.held_state(*held), before)  # nothing removed, agg and the ranking untouched
        self.assertEqual(self.held_state(*gone), (0, 0, 0, 0, [("purged",)], 0))
        self.assertEqual(self.x("SELECT count(*) FROM core.family_artwork_qualifications").fetchone()[0], 1)
        self.assertEqual(self.purge()[0], {"held": 1})
        self.assertEqual(self.privileges(), grants)

    def test_36e_a_competition_a_match_attestation_names_is_held_whole(self):
        # FAILURE_MODES.md §36 (Fable's m2): 143's attestation names its match by (match_id, season_id).
        held = self.league(KEPT, "2024/2025")
        gone = self.league(NAMED, "2025/2026")
        match, day = self.x("SELECT id, match_date FROM core.matches WHERE competition_season_id = %s ORDER BY id LIMIT 1",
                            (held[1],)).fetchone()
        self.x("UPDATE core.matches SET archive_key = 'r:test-purge:1' WHERE id = %s", (match,))
        self.x("""INSERT INTO core.archive_match_attestations(season_id, match_id, canonical_key, canonical_date, authority_key,
                                                              proof_sha256, proof)
                  VALUES (%s, %s, 'r:test-purge:1', %s, 'test:purge-attested', %s, '{}'::jsonb)""", (held[2], match, day, "4" * 64))
        before, grants = self.held_state(*held), self.privileges()
        removed, printed = self.purge()
        self.assertEqual(removed, {"competitions": 1, "editions": 1, "matches": 2, "held": 1})
        self.assertIn(f"scope purge held competition={held[0]} tables=core.archive_match_attestations", printed)
        self.assertEqual(self.held_state(*held), before)  # the result, its edition, agg and the ranking stay
        self.assertEqual(self.x("SELECT archive_key, home_score, away_score FROM core.matches WHERE id = %s", (match,)).fetchone(),
                         ("r:test-purge:1", 1, 0))
        self.assertEqual(self.held_state(*gone), (0, 0, 0, 0, [("purged",)], 0))
        self.assertEqual(self.x("SELECT match_id, canonical_key FROM core.archive_match_attestations").fetchall(), [(match, "r:test-purge:1")])
        self.assertEqual(self.purge()[0], {"held": 1})
        self.assertEqual(self.privileges(), grants)

    def test_46l_a_competition_a_side_correction_names_is_held_whole(self):
        # FAILURE_MODES.md §46: 156's journal names its match by (match_id, season_id); the collection role only adds to it.
        held = self.league(KEPT, "2024/2025")
        gone = self.league(NAMED, "2025/2026")
        match, home = self.x("SELECT id, home_team_id FROM core.matches WHERE competition_season_id = %s ORDER BY id LIMIT 1",
                             (held[1],)).fetchone()
        self.x("""INSERT INTO core.team_side_corrections(match_id, season_id, side, from_team, to_team, from_key, to_key, correction, proof_sha256)
                  VALUES (%s, %s, 'home', %s, %s, 't_test01', 't_test02', 'test-side', %s)""", (match, held[2], home, home + 100000, "5" * 64))
        before, grants = self.held_state(*held), self.privileges()
        removed, printed = self.purge()
        self.assertEqual(removed, {"competitions": 1, "editions": 1, "matches": 2, "held": 1})
        self.assertIn(f"scope purge held competition={held[0]} tables=core.team_side_corrections", printed)
        self.assertEqual(self.held_state(*held), before)
        self.assertEqual(self.held_state(*gone), (0, 0, 0, 0, [("purged",)], 0))
        self.assertEqual(self.x("SELECT match_id, correction FROM core.team_side_corrections").fetchall(), [(match, "test-side")])
        self.assertEqual(self.purge()[0], {"held": 1})
        self.assertEqual(self.privileges(), grants)

    def test_GH173_b_scope_purge_prunes_player_partitions_by_season(self):
        # Create partitions across two seasons, purge only 2025/2026, and verify the player_match_stats and
        # lineup_players lookup filters by season_id so Postgres scans only the target season's partition.
        from vega.store import Store

        _, kept, previous = self.league("l_steady", "2024/2025")
        comp, edition, season_id = self.league(NAMED, "2025/2026")
        match = self.x("SELECT id FROM core.matches WHERE competition_season_id = %s ORDER BY id LIMIT 1", (edition,)).fetchone()[0]
        team = self.x("SELECT home_team_id FROM core.matches WHERE id = %s", (match,)).fetchone()[0]
        player = Store(self.collect).entity("player", "p_090001", {"name": "Prune Player"})
        self.x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played) VALUES (%s, %s, %s, %s, 90)",
               (season_id, match, team, player))
        self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (%s, %s, %s, %s, true)",
               (season_id, match, team, player))
        # A nonempty season with unrelated rows and one second actor. A
        # lookup per player or an unconstrained join would repeat these reads.
        other = self.x("SELECT min(id) FROM core.matches WHERE competition_season_id=%s", (kept,)).fetchone()[0]
        self.x("""INSERT INTO core.match_events(season_id, match_id, seq, related_player_id)
                  SELECT %s,%s,n,CASE WHEN n=1 THEN %s::integer END FROM generate_series(1,5000) n""", (previous, other, player))
        self.x("ANALYZE core.match_events")
        captured = []
        orig_execute = self.collect.execute

        def spy(sql, params=None, *args, **kwargs):
            text = str(sql)
            if text.lstrip().startswith("SELECT") and ("FROM core.player_match_stats" in text or "FROM core.match_events" in text):
                plan = orig_execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + text, params).fetchone()[0][0]["Plan"]
                captured.append(plan)
            return orig_execute(sql, params, *args, **kwargs)

        with patch.object(self.collect, "execute", side_effect=spy):
            removed, _ = self.purge()
        self.assertEqual(removed, {"competitions": 1, "editions": 1, "matches": 2})
        examined = set()
        for plan in captured:
            self.assertEqual(plan["Temp Written Blocks"], 0)
            nodes = [plan]
            partitions = set()
            for node in nodes:
                nodes.extend(node.get("Plans", []))
                name = node.get("Relation Name", "")
                if "_s20" in name:
                    partitions.add(name.rsplit("_s", 1)[1])
                    self.assertLessEqual(node["Actual Loops"], 1, name)
                    self.assertLessEqual(node["Actual Rows"] + node.get("Rows Removed by Filter", 0), 5000, name)
                    examined.add(name)
            self.assertEqual(len(partitions), 1, partitions)
        self.assertTrue({"lineup_players_s2025", "player_match_stats_s2025", "match_events_s2025", "match_events_s2024"} <= examined, examined)
        self.assertEqual(self.x("SELECT entity_id FROM ops.reference_state WHERE entity_type='player'").fetchall(), [(player,)])


if __name__ == "__main__":
    unittest.main()
