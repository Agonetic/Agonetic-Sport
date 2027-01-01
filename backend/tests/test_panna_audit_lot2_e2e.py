"""End-to-end PostgreSQL 18.3 regression tests for Lot 2 PannaData Hardening PN-94..PN-98 (GH #384 / VI-202).

Written FIRST (RED before implementation) per AGENTS.md testing discipline:
  - PN-94: Opta substitution polarity (`player_id = player_off_id`, `related_player_id = player_on_id`),
    non-substitution `related_player_id IS NULL` (goal `assist_player_id` never rendered as `sub_in_player`),
    `_map_event_type("second_yellow") -> "second_yellow"`, ET/NULL `period` via `infer_opta_shot_period`,
    aligned `PN-92B` substitution-on demotion in `load_events` & `repair_opta_over11_starters`,
    and idempotent `--mode repair-opta-events` (`repair_opta_events`) backfill.
  - PN-95: `merge_reep_zero_fact_stubs` cleans ALL `agg.player_*` tables dynamically before clearing
    `_ownership_agg_pending` and uses `FOR UPDATE` during player merge.
  - PN-96: Lazy `calc_conn` in `panna/__main__.py` (zero `calc_conn` opened on `--dry-run` or no-agg runs)
    and no persistent idle `calc_conn` in `worker.py` `WorkerTask` (`--side-work ecs --calc-work process`).
  - PN-97: `deploy.yml` `PANNA_SCHEDULE_STATE` passthrough & `ci.yml` pyarrow regex covering all panna/reep E2E suites.
  - PN-98: `PN-87` Case B surviving-PMS orphan protection, `PN-86`/`PN-87` post-purge `dirty_scopes` ordering,
    `repair_phase3_cleanup` advisory lock, `OP-04` `awarded`/`canceled` forward transitions,
    and `PN-88` Upgrade B `matches.revision` bump on actions-only separation.

Run against disposable PG 18.3:
  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres:postgres@127.0.0.1:55483/vega_v2_panna_lot2_test \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_panna_audit_lot2_e2e
"""

from datetime import date, datetime, timezone
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    import psycopg
except ImportError:
    psycopg = None

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    pa = None
    pq = None

from cli_signals import run_cli  # noqa: E402
from template_base import fresh, is_disposable_local_dsn  # noqa: E402

DSN = os.environ.get("VEGA_V2_PANNADATA_E2E_DSN") or os.environ.get("VEGA_V2_PANNA_TEST_DSN")


def _write_parquet(path: Path, columns: dict) -> Path:
    table = pa.table(columns)
    pq.write_table(table, path)
    return path


class Lot2StaticContractTest(unittest.TestCase):
    """Non-DB contract checks for PN-94 (_map_event_type), PN-96 (lazy calc_conn), PN-97 (deploy/ci), PN-98 (OP-04)."""

    def test_pn94_map_event_type_second_yellow(self):
        from vega.panna.ingest import _map_event_type

        for raw in ("second_yellow", "Second_Yellow", "second yellow", "Second Yellow Card", "2nd_yellow"):
            ev, og, pen = _map_event_type(raw)
            self.assertEqual((ev, og, pen), ("second_yellow", False, False), f"PN-94: {raw!r} -> {ev!r}")
        self.assertEqual(_map_event_type("yellow_card"), ("yellow_card", False, False))
        self.assertEqual(_map_event_type("red_card"), ("red_card", False, False))
        self.assertEqual(_map_event_type("substitution"), ("substitution", False, False))
        self.assertEqual(_map_event_type("penalty_goal"), ("goal", False, True))
        self.assertEqual(_map_event_type("own_goal"), ("goal", True, False))

    def test_pn96_panna_cli_lazy_calc_conn_not_opened_on_dry_run(self):
        """PN-96: panna/__main__.py must expose _LazyCalcConn and NOT open calc_conn during --dry-run."""
        from vega.panna import __main__ as panna_main

        self.assertTrue(hasattr(panna_main, "_LazyCalcConn"), "PN-96: panna.__main__ must provide _LazyCalcConn")
        opened = []

        def _fake_connect(url, **kw):
            opened.append(url)
            raise AssertionError("PN-96: _LazyCalcConn must NOT connect before an actual agg access!")

        lazy = panna_main._LazyCalcConn("postgresql://fake/calc", connect_fn=_fake_connect)
        try:
            self.assertIsNone(lazy._conn)
            self.assertEqual(opened, [])
        finally:
            lazy.close()

    def test_pn96_worker_ecs_process_does_not_hold_persistent_parent_calc_conn(self):
        """PN-96: WorkerTask parent (--side-work ecs --calc-work process) opens 0 persistent calc_conn and uses transient _scoped_calc_conn()."""
        from vega import worker as worker_mod

        opened = []
        closed = []

        class FakeCur:
            def fetchone(self):
                return (0,)

            def fetchall(self):
                return []

            def __iter__(self):
                return iter(())

        class FakeConn:
            def __init__(self, dsn):
                self.dsn = dsn
                self.closed = False

            def execute(self, sql, params=None):
                return FakeCur()

            def close(self):
                if not self.closed:
                    self.closed = True
                    closed.append(self.dsn)

        class FakeSideProcess:
            def __init__(self, command, **kw):
                self.command = list(command)
                self.process = None

            def tick(self):
                pass

        env_ecs_proc = {
            "V2_DATABASE_URL": "postgresql://vega_v2_collect:x@127.0.0.1:5432/vega_v2",
            "V2_CALC_DATABASE_URL": "postgresql://vega_v2_calc:y@127.0.0.1:5432/vega_v2",
            "PITCHAPI_API_KEY": "pk_test_synthetic",
            "VEGA_DAILY_CLUSTER": "vega-v2",
            "VEGA_DAILY_TASK_DEFINITION": "arn:aws:ecs:us-east-2:123:task-definition/vega-v2-daily:1",
            "VEGA_DAILY_SUBNETS": "subnet-1",
            "VEGA_DAILY_SECURITY_GROUPS": "sg-1",
        }
        captured = []

        def fake_run(self_w, **kw):
            captured.append(self_w)
            # Parent has NOT opened V2_CALC_DATABASE_URL at startup!
            self.assertEqual(opened, [env_ecs_proc["V2_DATABASE_URL"]])
            # Using _scoped_calc_conn opens and closes a transient calc connection!
            with self_w._scoped_calc_conn() as cc:
                self.assertEqual(cc.dsn, env_ecs_proc["V2_CALC_DATABASE_URL"])
                self.assertFalse(cc.closed)
            self.assertIn(env_ecs_proc["V2_CALC_DATABASE_URL"], closed)
            return 0

        with patch.dict(os.environ, env_ecs_proc, clear=True), \
             patch.object(worker_mod, "connect", side_effect=lambda d: (opened.append(d), FakeConn(d))[1]), \
             patch.object(worker_mod, "SideProcess", FakeSideProcess), \
             patch.object(worker_mod.Worker, "run", fake_run):
            rc = run_cli(worker_mod.main, ["--side-work", "ecs", "--calc-work", "process"])
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured), 1)
        self.assertIsNone(captured[0]._calc_conn)
        self.assertEqual(captured[0]._calc_dsn, env_ecs_proc["V2_CALC_DATABASE_URL"])

    def test_pn96_r1_ecs_daily_dispatcher_transient_53300_does_not_crash_worker(self):
        """PN-96 R1 P1: transient OperationalError on _scoped_calc_conn() (e.g. 53300) while worker.conn is healthy must back off, not kill WorkerTask."""
        from contextlib import contextmanager
        from vega import worker as worker_mod

        class FakeCur:
            def fetchone(self):
                return (1,)

        class FakeHealthyConn:
            closed = False

            def execute(self, _sql, _params=None):
                return FakeCur()

        class FakeWorker:
            conn = FakeHealthyConn()
            _calc_conn = None
            source_get = None

            def clock(self):
                return datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)

            @contextmanager
            def _scoped_calc_conn(self):
                raise psycopg.OperationalError('FATAL: too many connections for role "vega_v2_calc"')
                yield  # pragma: no cover

        t_now = [1000.0]
        disp = worker_mod.EcsDailyDispatcher(
            cluster="vega-v2",
            task_definition="arn:aws:ecs:us-east-2:123:task-definition/vega-v2-daily:1",
            subnets=("subnet-1",),
            security_groups=("sg-1",),
            clock=lambda: t_now[0],
        )
        with patch.object(disp, "_dispatch_error", wraps=disp._dispatch_error) as failed:
            outcome = disp.tick(FakeWorker())
        failed.assert_called_once()
        self.assertIsInstance(failed.call_args.args[1], psycopg.OperationalError)
        self.assertEqual(outcome, "error", "Transient 53300 on scoped calc_conn must return 'error' with backoff, not raise!")
        self.assertGreater(disp._next_retry, t_now[0])

    def test_pn98_op04_lifecycle_forward_includes_awarded_and_canceled(self):
        from vega.store import _LIFECYCLE_FORWARD

        for src in ("not_started", "in_play", "postponed", "suspended"):
            self.assertIn((src, "awarded"), _LIFECYCLE_FORWARD, f"PN-98 OP-04: missing ({src}, awarded)")
            self.assertIn((src, "canceled"), _LIFECYCLE_FORWARD, f"PN-98 OP-04: missing ({src}, canceled)")


@unittest.skipUnless(
    DSN and psycopg is not None and pa is not None,
    "Set VEGA_V2_PANNADATA_E2E_DSN with psycopg+pyarrow installed to run Lot 2 PG 18.3 E2E",
)
class Lot2PannaDataPostgresE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError(f"Refusing non-disposable DSN: {DSN}")
        cls.db = fresh(DSN)
        cls.calc_db = psycopg.connect(DSN, autocommit=True)
        cls.calc_db.execute("SET ROLE vega_calc")

    @classmethod
    def tearDownClass(cls):
        try:
            cls.calc_db.close()
        except Exception:
            pass
        try:
            cls.db.execute("RESET ROLE")
            cls.db.execute("DROP SCHEMA IF EXISTS api, ops, agg, core CASCADE")
            cls.db.close()
        except Exception:
            pass

    def _reset(self):
        self.db.execute("RESET ROLE")
        self.db.execute(
            """TRUNCATE
                 core.match_events, core.shots, core.match_actions,
                 core.lineup_players, core.opta_lineup_details,
                 core.player_match_stats, core.opta_player_match_extra,
                 core.opta_player_xmetrics, core.opta_shot_aggregates,
                 core.player_match_advanced, core.player_match_half_stats,
                 core.matches, core.competition_seasons, core.competitions,
                 core.teams, core.players, core.provider_ids, core.entity_names,
                 ops.family_provenance, ops.dirty_scopes, ops.resource_versions,
                 ops.panna_sync_state, ops.identity_review, ops.reep_links, ops.provider_links,
                 ops.player_round_displacements,
                 agg.player_match_grades, agg.player_grade_exclusions, agg.player_grade_editions,
                 agg.player_season_stats, agg.player_power, agg.power_runs
               RESTART IDENTITY CASCADE"""
        )
        self.db.execute("INSERT INTO core.countries(code) VALUES ('FRA') ON CONFLICT DO NOTHING")
        self.db.execute("INSERT INTO core.seasons(id, label) VALUES (2025, '2025/2026') ON CONFLICT DO NOTHING")
        self.db.execute("SELECT core.ensure_season_partitions(2025)")

    def _seed_comp_teams_match(self, *, omid="om_ev1", has_et=False, pitch_key=None):
        cid = self.db.execute(
            "INSERT INTO core.competitions(name, country_code, kind) VALUES ('Test League', 'FRA', 'league') RETURNING id"
        ).fetchone()[0]
        self.db.execute(
            "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('competition', 'opta', 'Ligue_1', %s, true)",
            (cid,),
        )
        ed = self.db.execute(
            "INSERT INTO core.competition_seasons(competition_id, season_id, is_current) VALUES (%s, 2025, true) RETURNING id",
            (cid,),
        ).fetchone()[0]
        th = self.db.execute("INSERT INTO core.teams(name, country_code) VALUES ('Home FC', 'FRA') RETURNING id").fetchone()[0]
        ta = self.db.execute("INSERT INTO core.teams(name, country_code) VALUES ('Away FC', 'FRA') RETURNING id").fetchone()[0]
        self.db.execute(
            "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('team','opta','ot_h',%s,true),('team','opta','ot_a',%s,true)",
            (th, ta),
        )
        mid = self.db.execute(
            """INSERT INTO core.matches(competition_season_id, season_id, home_team_id, away_team_id, match_date,
                                        status, source, home_score, away_score, home_score_et, away_score_et)
               VALUES (%s, 2025, %s, %s, %s, 'finished', 'opta', 2, 1, %s, %s) RETURNING id""",
            (ed, th, ta, date(2025, 11, 10), 2 if has_et else None, 1 if has_et else None),
        ).fetchone()[0]
        self.db.execute(
            "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match','opta',%s,%s,true)",
            (omid, mid),
        )
        if pitch_key:
            self.db.execute(
                "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match','pitchapi',%s,%s,true)",
                (pitch_key, mid),
            )
        return cid, ed, th, ta, mid

    def _mk_player(self, name, okey=None, pitch_key=None, tm_key=None, dob=date(1998, 5, 10), country="FRA"):
        pid = self.db.execute(
            "INSERT INTO core.players(name, birth_date, country_code) VALUES (%s, %s, %s) RETURNING id",
            (name, dob, country),
        ).fetchone()[0]
        for prov, key in (("opta", okey), ("pitchapi", pitch_key), ("transfermarkt", tm_key)):
            if key:
                self.db.execute(
                    "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('player',%s,%s,%s,true)",
                    (prov, key, pid),
                )
        return pid

    def test_pn94_load_events_polarity_second_yellow_et_period_and_repair_backfill(self):
        """PN-94: load_events & repair_opta_events store player_id=off, related_player_id=on, goal related=None, second_yellow, ET/NULL period, and PN-92B flips subbed-on starter."""
        from vega.panna.ingest import load_events, repair_opta_events

        self._reset()
        _, ed, th, ta, mid = self._seed_comp_teams_match(omid="om_et94", has_et=True)
        # Seed 11 starters + 1 extra starter who actually came ON as sub (`p_on`)!
        starters = [self._mk_player(f"Starter {i}", okey=f"op_st_{i}") for i in range(11)]
        p_off = starters[0]
        p_on = self._mk_player("Super Sub", okey="op_sub_on")
        p_assist = self._mk_player("Play Maker", okey="op_assist")
        for idx, sp in enumerate(starters):
            self.db.execute(
                "INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (2025, %s, %s, %s, true)",
                (mid, th, sp),
            )
            self.db.execute(
                "INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, minutes_played, formation_place, opta_player_key) VALUES (2025, %s, %s, %s, 90, %s, %s)",
                (mid, th, sp, idx + 1, f"op_st_{idx}"),
            )
        # p_on mistakenly marked is_starter=true with NULL formation_place (>11 starters)
        self.db.execute(
            "INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (2025, %s, %s, %s, true)",
            (mid, th, p_on),
        )
        self.db.execute(
            "INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, minutes_played, formation_place, opta_player_key) VALUES (2025, %s, %s, %s, 20, NULL, 'op_sub_on')",
            (mid, th, p_on),
        )

        with tempfile.TemporaryDirectory() as td:
            ev_path = _write_parquet(
                Path(td) / "opta_events.parquet",
                {
                    "match_id": ["om_et94"] * 4,
                    "team_id": ["ot_h"] * 4,
                    "event_id": ["e1", "e2", "e3", "e4"],
                    "event_type": ["goal", "substitution", "second_yellow", "yellow_card"],
                    "minute": [30.0, 70.0, 105.0, None],
                    "second": [0.0, 0.0, 0.0, 0.0],
                    "player_id": ["op_st_1", None, "op_st_2", "op_st_3"],
                    "assist_player_id": ["op_assist", None, None, None],
                    "player_on_id": [None, "op_sub_on", None, None],
                    "player_off_id": [None, "op_st_0", None, None],
                },
            )
            load_events(self.db, ev_path)
            rows = self.db.execute(
                """SELECT event_type::text, minute, period::text, player_id, related_player_id
                   FROM core.match_events WHERE season_id=2025 AND match_id=%s ORDER BY seq""",
                (mid,),
            ).fetchall()
            by_type = {r[0]: r for r in rows}
            # 1) Goal: related_player_id MUST be NULL (assist_player_id never leaks as sub_in_player!)
            self.assertEqual(by_type["goal"], ("goal", 30, "first_half", starters[1], None))
            # 2) Substitution: player_id = player_off_id (p_off), related_player_id = player_on_id (p_on)!
            self.assertEqual(by_type["substitution"], ("substitution", 70, "second_half", p_off, p_on))
            # 3) Second yellow in ET (105'): event_type = 'second_yellow', period = 'extra_time'!
            self.assertIn("second_yellow", by_type, f"PN-94: second_yellow missing from {rows}")
            self.assertEqual(by_type["second_yellow"], ("second_yellow", 105, "extra_time", starters[2], None))
            # 4) NULL minute yellow card: period MUST be NULL (not 'first_half')!
            self.assertEqual(by_type["yellow_card"], ("yellow_card", None, None, starters[3], None))
            # 5) PN-92B preventive guard in load_events: p_on (subbed ON) flipped to is_starter=FALSE, p_off stays TRUE!
            st_map = dict(
                self.db.execute(
                    "SELECT player_id, is_starter FROM core.lineup_players WHERE season_id=2025 AND match_id=%s AND player_id = ANY(%s)",
                    (mid, [p_off, p_on]),
                ).fetchall()
            )
            self.assertTrue(st_map[p_off], "PN-94: subbed-OFF starter must remain is_starter=True")
            self.assertFalse(st_map[p_on], "PN-94: subbed-ON player (related_player_id) must flip to is_starter=False")

            # 6) Corrupt DB rows to legacy broken format (inverted sub, yellow_card at 105' second_half, goal assist in related, NULL min first_half)
            #    and verify repair_opta_events dry-run -> apply -> idempotent 2nd run!
            self.db.execute("DELETE FROM core.match_events WHERE season_id=2025 AND match_id=%s", (mid,))
            self.db.execute(
                """INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period, player_id, related_player_id, is_own_goal, is_penalty)
                   VALUES
                     (2025, %s, %s, 1, 'goal', 30, 'first_half', %s, %s, false, false),
                     (2025, %s, %s, 2, 'substitution', 70, 'second_half', %s, %s, false, false),
                     (2025, %s, %s, 3, 'yellow_card', 105, 'second_half', %s, NULL, false, false),
                     (2025, %s, %s, 4, 'yellow_card', NULL, 'first_half', %s, NULL, false, false)""",
                (mid, th, starters[1], p_assist, mid, th, p_on, p_off, mid, th, starters[2], mid, th, starters[3]),
            )
            dry = repair_opta_events(self.db, ev_path, dry_run=True)
            self.assertEqual(dry["matches_needing_repair"], 1, dry)
            rev_before = self.db.execute("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone()[0]
            applied = repair_opta_events(self.db, ev_path, dry_run=False)
            self.assertEqual(applied["matches_repaired"], 1, applied)
            rev_after = self.db.execute("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone()[0]
            self.assertGreater(rev_after, rev_before)
            repaired_rows = self.db.execute(
                "SELECT event_type::text, minute, period::text, player_id, related_player_id FROM core.match_events WHERE season_id=2025 AND match_id=%s ORDER BY seq",
                (mid,),
            ).fetchall()
            self.assertEqual({r[0]: r for r in repaired_rows}, by_type)
            # Idempotent second run: 0 matches repaired, revision unchanged!
            second = repair_opta_events(self.db, ev_path, dry_run=False)
            self.assertEqual(second["matches_repaired"], 0, second)
            self.assertEqual(self.db.execute("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone()[0], rev_after)

    def _overfull_side(self, *, duplicates):
        self._reset()
        x = self.db.execute
        _, _, team, _, mid = self._seed_comp_teams_match(omid="om_overfull")
        x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'lineups','opta')", (mid,))
        ids = []
        for i in range(13):
            label = ("David Marin", "Jules Morel")[(i % 11) % 2]
            key = f"op_over_{i}"
            if i >= 11 and duplicates:
                pid = self._mk_player(label, pitch_key=f"p_over{i}")
            else:
                pid = self._mk_player(label, okey=key)
                x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, minutes_played,
                     formation_place, opta_player_key) VALUES (2025,%s,%s,%s,%s,%s,%s)""",
                  (mid, team, pid, 90 if i < 11 else 20, i + 1 if duplicates or i < 10 else None, key))
            x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number)
                 VALUES (2025,%s,%s,%s,true,%s)""", (mid, team, pid, i % 11 + 1 if duplicates else i + 1))
            ids.append(pid)
        return mid, ids

    def test_duplicate_starter_query_preserves_candidates_and_scopes_the_locked_check(self):
        from vega.panna.ownership import _pitch_duplicate_starters_sql, repair_pitchapi_lineup_duplicates

        mid, ids = self._overfull_side(duplicates=True)
        for locked in (False, True):
            query = _pitch_duplicate_starters_sql(locked=locked)
            args = dict(seasons=[2025] if locked else None, mids=[mid] if locked else None,
                        pitch=ids[11] if locked else None, opta=ids[0] if locked else None,
                        pitch_ids=ids[11:12] if locked else ids[11:], opta_ids=ids[:1] if locked else ids[:2])
            self.assertEqual(self.db.execute(
                f"""WITH actual AS ({query}), wanted AS (
                     SELECT p,o,1 FROM unnest(%(pitch_ids)s::int[],%(opta_ids)s::int[]) AS t(p,o))
                    (TABLE actual EXCEPT ALL TABLE wanted) UNION ALL (TABLE wanted EXCEPT ALL TABLE actual)""",
                args,
            ).fetchall(), [])
        plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query,
                               args).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Temp Written Blocks"], 0)
        pending = [plan]
        while pending:
            node = pending.pop()
            relation = node.get("Relation Name", "")
            if node["Actual Loops"] and relation.startswith(("lineup_players", "opta_lineup_details")):
                self.assertIn("2025", relation)
                self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 13)
            pending.extend(node.get("Plans", []))
        self.assertEqual(repair_pitchapi_lineup_duplicates(self.db, calc_conn=self.calc_db)["pairs_merged"], 2)
        stamp = "SELECT xmin::text,updated_at FROM core.lineup_players WHERE season_id=2025 AND match_id=%s ORDER BY player_id"
        before = self.db.execute(stamp, (mid,)).fetchall()
        self.assertEqual(repair_pitchapi_lineup_duplicates(self.db, calc_conn=self.calc_db)["pairs_merged"], 0)
        self.assertEqual(self.db.execute(stamp, (mid,)).fetchall(), before)

    def test_pitch_duplicate_needs_its_own_opta_starter_and_key(self):
        from vega.panna import ownership

        repair = ownership.repair_pitchapi_lineup_duplicates
        for reason in ("bench", "key", "changed key", "changed starter"):
            with self.subTest(reason=reason):
                mid, ids = self._overfull_side(duplicates=True)
                x = self.db.execute
                x("UPDATE core.matches SET source='pitchapi' WHERE id=%s", (mid,))
                if reason == "bench":
                    # The other eleven places still make a complete team.
                    extra = self._mk_player("New Keeper", okey="op_extra")
                    x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number)
                         SELECT season_id, match_id, team_id, %s,true,51 FROM core.lineup_players WHERE player_id=%s""",
                      (extra, ids[0]))
                    x("""INSERT INTO core.opta_lineup_details(season_id,match_id,team_id,player_id,formation_place,opta_player_key)
                         SELECT season_id,match_id,team_id,%s,1,'op_extra' FROM core.opta_lineup_details WHERE player_id=%s""",
                      (extra, ids[0]))
                    x("UPDATE core.opta_lineup_details SET position='Substitute',formation_place=NULL WHERE player_id=%s", (ids[0],))
                elif reason == "key":
                    x("UPDATE core.opta_lineup_details SET opta_player_key='op_over_9' WHERE player_id=%s", (ids[0],))

                changed = False
                original = ownership._collect_player_sid_mids

                def change_before_lock(conn, pid):
                    nonlocal changed
                    matched = original(conn, pid)
                    if reason.startswith("changed") and pid == ids[11] and not changed:
                        changed = True
                        with psycopg.connect(DSN, autocommit=True) as operator:
                            if reason == "changed key":
                                operator.execute("UPDATE core.opta_lineup_details SET opta_player_key='op_over_9' WHERE player_id=%s", (ids[0],))
                            else:
                                operator.execute("UPDATE core.opta_lineup_details SET sub_on_minute=30 WHERE player_id=%s", (ids[0],))
                    return matched

                self.assertEqual(repair(self.db, dry_run=True)["pairs_merged"], 2 if reason.startswith("changed") else 1)
                with patch.object(ownership, "_collect_player_sid_mids", change_before_lock):
                    result = repair(self.db, calc_conn=self.calc_db)
                self.assertEqual(changed, reason.startswith("changed"))
                self.assertEqual(x("SELECT merged_into FROM core.players WHERE id=%s", (ids[11],)).fetchone(), (None,), result)
                self.assertEqual(x("SELECT merged_into FROM core.players WHERE id=%s", (ids[0],)).fetchone(), (None,), result)
                self.assertEqual(result["pairs_merged"], 0 if reason == "changed starter" else 1, result)

    def test_duplicates_require_live_starter_shirt_and_lineup_provenance(self):
        from vega.panna import ownership

        mutations = {
            "different shirt": "UPDATE core.lineup_players SET shirt_number=23",
            "unknown shirt": "UPDATE core.lineup_players SET shirt_number=NULL",
            "zero shirt": "UPDATE core.lineup_players SET shirt_number=0",
            "substitute": "UPDATE core.lineup_players SET is_starter=false",
            "absent": "DELETE FROM core.lineup_players",
            "provider": "DELETE FROM ops.family_provenance WHERE family='lineups' AND match_id=%s",
        }
        repair = ownership.repair_pitchapi_lineup_duplicates
        original = ownership._collect_player_sid_mids
        for reason, sql in mutations.items():
            with self.subTest(reason=reason):
                mid, ids = self._overfull_side(duplicates=True)
                self.assertEqual(repair(self.db, dry_run=True)["pairs_merged"], 2)
                changed = []

                def change_before_lock(conn, pid):
                    matched = original(conn, pid)
                    if pid == ids[11] and not changed:
                        with psycopg.connect(DSN, autocommit=True) as other:
                            if reason == "provider":
                                change = other.execute(sql, (mid,))
                            else:
                                change = other.execute(sql + " WHERE season_id=2025 AND match_id=%s AND player_id=%s", (mid, pid))
                            changed.append(change.rowcount)
                    return matched

                with patch.object(ownership, "_collect_player_sid_mids", change_before_lock):
                    result = repair(self.db, calc_conn=self.calc_db)
                self.assertEqual(changed, [1])
                expected = [] if reason == "provider" else [ids[12]]
                self.assertEqual(self.db.execute("SELECT id,merged_into FROM core.players WHERE id=ANY(%s) ORDER BY id",
                                                 (ids[11:],)).fetchall(), [(ids[11], None), (ids[12], ids[1] if expected else None)])
                self.assertEqual([item["dup_pid"] for item in result["merged_pairs"]], expected)
                self.assertEqual((result["candidate_pairs"], result["pairs_merged"], result["pairs_skipped_guard"]),
                                 (2, len(expected), 2 - len(expected)))
                self.assertEqual(repair(self.db, calc_conn=self.calc_db)["candidate_pairs"], 0)

    def test_duplicate_shirt_alias_does_not_override_conflicting_given_names(self):
        from vega.panna import ownership

        _, ids = self._overfull_side(duplicates=True)
        self.db.execute("UPDATE core.players SET name='Tolu Arokodare' WHERE id=%s", (ids[0],))
        self.db.execute("UPDATE core.players SET name='Freddie Arokodare' WHERE id=%s", (ids[11],))
        self.db.execute("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source)
                         VALUES ('player',%s,'Tolu Arokodare','tolu arokodare','source_spelling','pitchapi')""", (ids[11],))
        result = ownership.repair_pitchapi_lineup_duplicates(self.db, calc_conn=self.calc_db)
        self.assertEqual([item["dup_pid"] for item in result["merged_pairs"]], [ids[12]])
        self.assertIsNone(self.db.execute("SELECT merged_into FROM core.players WHERE id=%s", (ids[11],)).fetchone()[0])

    def test_starter_repair_accounts_for_each_unapplied_row_on_lost_provenance(self):
        from vega.panna import reconcile

        for reason in ("match", "lineups", "club", "changed XI", "unchanged"):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as td:
                mid, ids = self._overfull_side(duplicates=False)
                lu = _write_parquet(Path(td) / "opta_lineups.parquet", {
                    "match_id": ["om_overfull"] * 13, "team_id": ["ot_h"] * 13,
                    "player_id": [f"op_over_{i}" for i in range(13)],
                    "is_starter": [True] * 11 + [False] * 2,
                    "position": ["Defender"] * 11 + ["Substitute"] * 2,
                    "formation_place": list(range(1, 12)) + [None, None],
                    "minutes_played": [90.] * 11 + [20.] * 2,
                    "sub_on_minute": [None] * 11 + [70., 70.],
                })
                stats = _write_parquet(Path(td) / "opta_player_stats.parquet", {
                    "match_id": ["om_overfull"] * 13, "team_id": ["ot_h"] * 13,
                    "player_id": [f"op_over_{i}" for i in range(13)],
                    "gameStarted": [1] * 11 + [0] * 2, "minsPlayed": [90.] * 11 + [20.] * 2,
                })
                repair = reconcile.repair_opta_over11_starters
                planned = repair(self.db, opta_lineups_path=lu, opta_player_stats_path=stats, calc_conn=self.calc_db, dry_run=True)
                self.assertEqual(planned["rows_flipped"], 2, planned)
                execute = psycopg.Cursor.execute
                changed = []
                def before_write(cursor, query, *args, **kwargs):
                    if (reason != "unchanged" and not changed and cursor.connection is self.db
                            and "FROM core.matches WHERE id = %s FOR NO KEY UPDATE" in str(query)):
                        with psycopg.connect(DSN, autocommit=True) as other:
                            sql = ("""UPDATE core.provider_ids SET is_current=false
                                      WHERE entity_type='match' AND provider='opta' AND entity_id=%s""" if reason == "match" else
                                   """UPDATE ops.family_provenance SET provider='pitchapi'
                                      WHERE family='lineups' AND match_id=%s""")
                            if reason == "club":
                                sql = """WITH replacement AS (INSERT INTO core.teams(name) VALUES ('Replacement') RETURNING id)
                                         UPDATE core.matches SET home_team_id=(SELECT id FROM replacement) WHERE id=%s"""
                            if reason == "changed XI":
                                sql = """UPDATE core.lineup_players SET is_starter=false
                                         WHERE season_id=2025 AND match_id=%s AND shirt_number=2"""
                            changed.append(other.execute(sql, (mid,)).rowcount)
                    return execute(cursor, query, *args, **kwargs)
                with patch.object(psycopg.Cursor, "execute", before_write):
                    outcome = repair(self.db, opta_lineups_path=lu, opta_player_stats_path=stats, calc_conn=self.calc_db)
                self.assertEqual(outcome["status"], "ok", outcome)
                kept = self.db.execute("""SELECT count(*) FROM core.lineup_players WHERE season_id=2025
                                         AND match_id=%s AND player_id=ANY(%s) AND is_starter""", (mid, ids[11:])).fetchone()[0]
                self.assertEqual(changed, [] if reason == "unchanged" else [1])
                self.assertEqual(kept, 0 if reason == "unchanged" else 2)
                self.assertEqual((outcome["matches_updated"], outcome["rows_flipped"], outcome["skipped_unattested"]),
                                 (1, 2, 0) if reason == "unchanged" else (0, 0, 2))

    def test_reassigning_only_one_actor_invalidates_the_match_and_its_shots(self):
        from vega.panna.ownership import _apply_joint_unused_sub_tx

        self._reset()
        _, _, home, _, mid = self._seed_comp_teams_match()
        src, dst = self._mk_player("First Player"), self._mk_player("Other Player")
        self.db.execute("SET ROLE vega_collect")
        for table, actor in (("shots", "player_id"), ("shots", "keeper_id"),
                             ("match_events", "player_id"), ("match_events", "related_player_id")):
            with self.subTest(table=table, actor=actor), self.db.transaction(force_rollback=True), self.db.cursor() as cur:
                shot = table == "shots"
                number = "shot_no, provider_shot_key" if shot else "seq"
                value = "1, '12'" if shot else "1"
                cur.execute(f"""INSERT INTO core.{table}(season_id,match_id,team_id,{actor},{number})
                                VALUES (2025,%s,%s,%s,{value})""", (mid, home, src))
                plan = dict(mode="unused_sub_side", unused_side="kv", needs_ma=False, needs_ev=not shot, needs_sh=shot)
                revision = cur.execute("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone()[0]
                for retry in (False, True):
                    changed = set()
                    _apply_joint_unused_sub_tx(cur, [(2025, mid, plan)], src, dst, shots_touched_out=changed)
                    self.assertEqual(cur.execute(f"SELECT {actor} FROM core.{table} WHERE season_id=2025 AND match_id=%s",
                                                 (mid,)).fetchall(), [(dst,)])
                    self.assertEqual(cur.execute("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                                     (revision + 1,))
                    self.assertEqual(changed, {(2025, mid)} if shot and not retry else set())

    def test_sweeping_merged_siblings_preserves_complementary_stats_by_half(self):
        from vega.panna import ownership

        self._reset()
        _, _, team, _, mid = self._seed_comp_teams_match()
        a, b, survivor = [self._mk_player(name) for name in ("Sibling A", "Sibling B", "Survivor")]
        x = self.db.execute
        x("SET ROLE vega_collect")
        x("UPDATE core.players SET merged_into=%s WHERE id=ANY(%s)", (survivor, [a, b]))
        for first, other in ((a, b), (b, a), (survivor, a)):
            with self.subTest(first=first, other=other), self.db.transaction(force_rollback=True):
                x("""INSERT INTO core.player_match_advanced(season_id,match_id,team_id,player_id,minutes_played,actions,assists)
                     VALUES (2025,%s,%s,%s,90,56,NULL),(2025,%s,%s,%s,90,NULL,1)""", (mid, team, first, mid, team, other))
                x("""INSERT INTO core.player_physical_match(season_id,match_id,team_id,player_id,distance_m,top_speed_kmh,source,as_of)
                     VALUES (2025,%s,%s,%s,9000,NULL,'pitchapi',current_date),
                            (2025,%s,%s,%s,NULL,32,'pitchapi',current_date)""", (mid, team, first, mid, team, other))
                x("""INSERT INTO core.player_match_half_stats(season_id,match_id,team_id,player_id,period,goals,assists)
                     VALUES (2025,%s,%s,%s,'first_half',0,NULL), (2025,%s,%s,%s,'first_half',NULL,1),
                            (2025,%s,%s,%s,'second_half',2,0)""", (mid, team, first, mid, team, other, mid, team, first))
                result = ownership._sweep_residual_unindexed_refs(self.db, [])
                self.assertEqual((result["errors"], result["mids"]), (0, {mid}))
                self.assertEqual(x("""SELECT player_id,actions,assists FROM core.player_match_advanced
                                     WHERE season_id=2025 AND match_id=%s""", (mid,)).fetchall(), [(survivor, 56, 1)])
                self.assertEqual(x("""SELECT player_id,distance_m,top_speed_kmh FROM core.player_physical_match
                                     WHERE season_id=2025 AND match_id=%s""", (mid,)).fetchall(), [(survivor, 9000, 32)])
                self.assertEqual(x("""SELECT player_id,period,goals,assists FROM core.player_match_half_stats
                                     WHERE season_id=2025 AND match_id=%s ORDER BY period""", (mid,)).fetchall(),
                                 [(survivor, "first_half", 0, 1), (survivor, "second_half", 2, 0)])
                self.assertEqual(ownership._sweep_residual_unindexed_refs(self.db, [])["mids"], set())

    def test_delete_only_sweep_records_the_change_once(self):
        from vega.panna import ownership

        self._reset()
        _, _, team, _, mid = self._seed_comp_teams_match()
        src, dst = self._mk_player("Old"), self._mk_player("Current")
        x = self.db.execute
        x("SET ROLE vega_collect")
        x("UPDATE core.players SET merged_into=%s WHERE id=%s", (dst, src))
        x("""INSERT INTO core.player_match_advanced(season_id,match_id,team_id,player_id,minutes_played,actions)
             VALUES (2025,%s,%s,%s,90,56),(2025,%s,%s,%s,90,56)""", (mid, team, src, mid, team, dst))
        before = x("""SELECT xmin::text FROM core.player_match_advanced
                      WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, dst)).fetchone()
        self.assertEqual(ownership._sweep_residual_unindexed_refs(self.db, [])["mids"], {mid})
        self.assertEqual(ownership._sweep_residual_unindexed_refs(self.db, [])["mids"], set())
        self.assertEqual(x("""SELECT player_id,xmin::text FROM core.player_match_advanced
                             WHERE season_id=2025 AND match_id=%s""", (mid,)).fetchall(), [(dst, *before)])
        self.assertEqual(x("""SELECT count(*) FROM ops.panna_sync_state
                             WHERE release_tag=%s AND asset_name LIKE 'sweep:%%'""", (ownership._AGG_PENDING_TAG,)).fetchone(), (1,))

    def _stub_repair(self, *, deferred=False):
        from vega.panna import ownership

        self._reset()
        _, _, team, _, mid = self._seed_comp_teams_match(omid="om_race")
        source = self._mk_player("Kylian Stub", okey="op_stub_race")
        target = self._mk_player("Kylian Stub", pitch_key="p_race01", tm_key="tm_race01")

        class Index:
            def resolve_1to1_detailed(self, kind, provider, key, destination):
                if (kind, provider, key, destination) == ("player", "opta", "op_stub_race", "transfermarkt"):
                    return "reep_race", "tm_race01", None
                return None, None, "miss"

        def run(**kwargs):
            kwargs.setdefault("calc_conn", None if deferred else self.calc_db)
            return ownership.merge_reep_zero_fact_stubs(self.db, reep_index=Index(), **kwargs)
        return run, source, target, mid, team

    def test_cached_action_owner_is_safe_when_a_stub_repair_interleaves(self):
        from vega.panna import ingest

        repair, source, target, mid, _ = self._stub_repair()
        original = ingest._opta_player_map
        results = []
        def after_read(conn):
            ids = original(conn)
            self.assertEqual(ids["op_stub_race"], source)
            results.append(repair())
            return ids

        with tempfile.TemporaryDirectory() as td, psycopg.connect(DSN, autocommit=True) as importer:
            importer.execute("SET ROLE vega_collect")
            self.assertTrue(importer.execute("SELECT pg_try_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0])
            self.assertEqual(repair(dry_run=True)["merged"], 1)
            raw = _write_parquet(Path(td) / "actions.parquet", {
                "match_id": ["om_race"], "team_id": ["ot_h"], "player_id": ["op_stub_race"], "event_id": [20],
                "type_id": [1], "period_id": [1], "minute": [14], "second": [2], "outcome": [1],
            })
            with patch.object(ingest, "_opta_player_map", after_read):
                self.assertEqual(ingest.load_match_actions(importer, raw), (1, 1))
            self.assertTrue(importer.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0])
        def actor():
            return self.db.execute("""SELECT a.player_id, p.merged_into FROM core.match_actions a
                               JOIN core.players p ON p.id=a.player_id WHERE a.season_id=2025 AND a.match_id=%s""", (mid,)).fetchall()
        with self.subTest("the imported action must never point to a retired owner"):
            self.assertEqual(actor(), [(source, None)])
        self.assertEqual(results[0]["status"], "locked")
        self.assertEqual(repair()["merged"], 1)
        self.assertEqual(actor(), [(target, None)])
        self.assertEqual(repair()["merged"], 0)

    def test_conflicting_opta_birth_dates_do_not_admit_a_stub_in_either_file_order(self):
        for years in ((1988, 1998), (1998, 1988), (1998, 1998)):
            with self.subTest(years=years), tempfile.TemporaryDirectory() as td:
                repair, source, target, _, _ = self._stub_repair()
                path = _write_parquet(Path(td) / "opta_players.parquet", {
                    "player_id": ["op_stub_race"] * 2, "player_name": ["Kylian Stub"] * 2,
                    "dob": [f"{year}-05-10" for year in years],
                })
                for dry in (True, False):
                    result = repair(opta_players_path=path, dry_run=dry)
                    self.assertEqual(result["merged"], int(years[0] == years[1]))
                self.assertEqual(self.db.execute("SELECT merged_into FROM core.players WHERE id=%s", (source,)).fetchone(),
                                 (target if years[0] == years[1] else None,))

    def test_a_changed_birth_date_drops_the_old_source_but_unchanged_dates_keep_theirs(self):
        from vega.panna.ownership import repair_player_ownership

        self._reset()
        x = self.db.execute
        changed = self._mk_player("Alex Green", okey="p_a", tm_key="101", dob=date(1987, 2, 3))
        same = self._mk_player("Other Name", okey="p_b", tm_key="102", dob=date(1999, 2, 3))
        x("""INSERT INTO core.provider_players(provider,provider_key,name,birth_date,read_on) VALUES
                 ('transfermarkt','101','Alex Green','1999-02-03','2026-07-07'),
                 ('transfermarkt','102','Other Name','1999-02-03','2026-07-07')""")
        x("UPDATE core.players SET birth_date_source_url='https://club.example' WHERE id=ANY(%s)", ([changed, same],))
        with tempfile.TemporaryDirectory() as td:
            bios = _write_parquet(Path(td) / "opta_players.parquet", {
                "player_id": ["p_a", "p_b"], "player_name": ["Alex Green", "Other Name"], "dob": ["1999-02-03"] * 2})
            lineups = _write_parquet(Path(td) / "opta_lineups.parquet", {
                k: [] for k in ("match_id", "player_id", "team_id", "is_starter", "shirt_number")})
            repair_player_ownership(self.db, calc_conn=self.calc_db, opta_players_path=bios, opta_lineups_path=lineups)
        self.assertEqual(x("SELECT birth_date,birth_date_source_url FROM core.players WHERE id=ANY(%s) ORDER BY id",
                           ([changed, same],)).fetchall(),
                         [(date(1999, 2, 3), None), (date(1999, 2, 3), "https://club.example")])

    def test_a_late_womens_match_still_vetoes_a_mens_appearance(self):
        from vega.panna.reep import _match_ids_gender_signal_from_db, _player_gender_signal_from_db

        self._reset()
        x = self.db.execute
        _, ed, home, away, mid = self._seed_comp_teams_match()
        women = x("INSERT INTO core.teams(name,country_code) VALUES ('Red Women','FRA') RETURNING id").fetchone()[0]
        more = [m for m, in x("""INSERT INTO core.matches(competition_season_id,season_id,home_team_id,away_team_id,
                  match_date,status,source,home_score,away_score)
                  SELECT %s,2025,CASE WHEN n=500 THEN %s ELSE %s END,%s,'2025-01-01'::date+n,'finished','opta',0,0
                  FROM generate_series(1,500) n RETURNING id""", (ed, women, home, away))]
        ids = [mid, *more]
        self.assertEqual(_match_ids_gender_signal_from_db(self.db, ids[:-1]), "men")
        for order in (ids, ids[::-1]):
            self.assertEqual(_match_ids_gender_signal_from_db(self.db, order), "women")
        pid = self._mk_player("Alex Green")
        self.assertIsNone(_player_gender_signal_from_db(self.db, pid))
        x("""INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,shirt_number)
             SELECT season_id,id,home_team_id,%s,true,14 FROM core.matches WHERE id=ANY(%s)""", (pid, ids))
        self.assertEqual(_player_gender_signal_from_db(self.db, pid), "women")

    def test_restored_display_name_needs_corroboration_before_length(self):
        from vega.panna.ownership import _best_canonical_name

        names = ["Alex Green", "Christopher Oldalias"]
        for aliases in (names, names[::-1]):
            self.assertEqual(_best_canonical_name({"pa_names": aliases}, {"full_name": "Alex Green"}), "Alex Green")

    def test_a_published_list_cannot_absorb_titles_from_another_revision(self):
        from vega.panna.ownership import repair_pitchapi_lineup_duplicates

        mid, ids = self._overfull_side(duplicates=True)
        for player, revision, years in ((ids[0], 102, ["2024", "2025"]), (ids[11], 101, ["2024"]), (ids[12], 103, ["2023"])):
            self.db.execute("""UPDATE core.players SET honours_revision=%s, honours_fetched_at=now(),
                               honours_source_url='https://en.wikipedia.org/wiki/Club' WHERE id=%s""", (revision, player))
            self.db.execute("""INSERT INTO core.player_honour_titles(player_id,seq,category,name,team,seasons)
                               VALUES (%s,0,'team','Cup','Club',%s)""", (player, years))
        for dry in (True, False):
            result = repair_pitchapi_lineup_duplicates(self.db, calc_conn=self.calc_db, dry_run=dry)
            self.assertEqual(result["pairs_merged"], 1)
        self.assertEqual(self.db.execute("""SELECT p.id,p.honours_revision,t.seasons FROM core.players p
                                           JOIN core.player_honour_titles t ON t.player_id=p.id
                                           ORDER BY p.honours_revision""").fetchall(),
                         [(ids[11], 101, ["2024"]), (ids[0], 102, ["2024", "2025"]), (ids[1], 103, ["2023"])])

    def test_stub_losing_its_only_current_pitchapi_key_stays_independent(self):
        from vega.panna import ownership

        repair, source, target, _, _ = self._stub_repair()
        original = ownership._collect_player_sid_mids
        self.assertEqual(repair(dry_run=True)["merged"], 1)
        retired = []

        def retire_key(conn, pid):
            if not retired:
                with psycopg.connect(DSN, autocommit=True) as writer:
                    retired.append(writer.execute("""UPDATE core.provider_ids SET is_current=false
                        WHERE entity_type='player' AND provider='pitchapi' AND entity_id=%s AND is_current""", (target,)).rowcount)
            return original(conn, pid)

        with patch.object(ownership, "_collect_player_sid_mids", retire_key):
            result = repair()
        self.assertEqual(retired, [1])
        self.assertEqual(result["merged"], 0)
        self.assertIsNone(self.db.execute("SELECT merged_into FROM core.players WHERE id=%s", (source,)).fetchone()[0])

    def test_a_stub_with_facts_arriving_between_checks_stays_independent(self):
        from vega.panna import ownership

        repair, source, target, mid, team = self._stub_repair()
        original = ownership._collect_player_sid_mids
        calls = []
        def arriving(conn, pid):
            if not calls:
                with psycopg.connect(DSN, autocommit=True) as writer:
                    writer.execute("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played)
                                      VALUES (2025,%s,%s,%s,90)""", (mid, team, target))
            calls.append(pid)
            return original(conn, pid)
        with patch.object(ownership, "_collect_player_sid_mids", arriving):
            self.assertEqual(repair()["merged"], 0)
        self.assertTrue(calls)
        self.assertIsNone(self.db.execute("SELECT merged_into FROM core.players WHERE id=%s", (source,)).fetchone()[0])
        self.assertEqual(self.db.execute("SELECT minutes_played FROM core.player_match_stats WHERE season_id=2025 AND match_id=%s", (mid,)).fetchall(), [(90,)])

    def test_dated_appearance_remains_complete_when_rebuilt_either_side_of_cleanup(self):
        from vega import dated_players
        from vega.panna import ownership

        for rebuilt_first in (True, False):
            with self.subTest(rebuilt_first=rebuilt_first), tempfile.TemporaryDirectory() as td:
                self._reset()
                x = self.db.execute
                _, edition, team, opponent, mid = self._seed_comp_teams_match()
                player = self._mk_player("Forward", pitch_key="p_test96")
                history = x("""INSERT INTO core.matches(competition_season_id, season_id, home_team_id, away_team_id,
                              match_date, status, source) VALUES (%s,2025,%s,%s,'2025-08-03','finished','pitchapi') RETURNING id""",
                            (edition, team, opponent)).fetchone()[0]
                x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,goals)
                  VALUES (2025,%s,%s,%s,81,1),(2025,%s,%s,%s,59,0)""", (mid, team, player, history, team, player))
                self.assertEqual(dated_players._refresh(self.calc_db, 2025, [mid, history]), 2)
                past = lambda: x("""SELECT xmin::text,* FROM agg.dated_player_facts
                                  WHERE season_id=2025 AND match_id=%s""", (history,)).fetchall()
                before = past()
                self.assertEqual(len(before), 1)
                ready = lambda: x("SELECT match_id FROM api.dated_player_ready WHERE season_id=2025 ORDER BY match_id").fetchall()
                with self.db.transaction():
                    x("UPDATE core.player_match_stats SET minutes_played=71,goals=2 WHERE season_id=2025 AND match_id=%s", (mid,))
                    ownership._record_agg_pending_tx(self.db, "p2:interrupted", pids={player}, mids={mid}, eds={edition},
                                                       seasons={2025}, changed_pm={(2025, mid, player)}, pid_mids={(player, mid)})
                self.assertEqual(ready(), [(history,)])
                if rebuilt_first:
                    self.assertEqual(dated_players._refresh(self.calc_db, 2025, [mid]), 1)
                bios = _write_parquet(Path(td)/"opta_players.parquet", {"player_id": ["unrelated"], "player_name": ["Other"]})
                lineups = _write_parquet(Path(td)/"opta_lineups.parquet", {col: [] for col in (
                    "match_id", "team_id", "player_id", "player_name", "shirt_number", "is_starter", "minutes_played", "formation_place")})
                for _ in range(2):
                    result = ownership.repair_player_ownership(self.db, opta_players_path=bios, opta_lineups_path=lineups, calc_conn=self.calc_db)
                    self.assertEqual(result["status"], "ok", result)
                    if (mid,) not in ready():
                        self.assertEqual(dated_players._refresh(self.calc_db, 2025, [mid]), 1)
                    self.assertEqual(ready(), [(mid,), (history,)])
                    self.assertEqual(x("""SELECT player_id,minutes,goals FROM api.dated_player_facts
                                      WHERE season_id=2025 AND match_id=%s""", (mid,)).fetchall(), [(player, 71, 2)])
                    self.assertEqual(past(), before)
                    self.assertFalse(x("SELECT 1 FROM ops.panna_sync_state WHERE asset_name='p2:interrupted'").fetchone())

    def _collision(self, td, *, conflict=None, sub=False, shirt_owner=None):
        self._reset()
        x = self.db.execute
        _, _, home, away, mid = self._seed_comp_teams_match()
        players = {"w": "Original Forward", "c": "Other Person"}
        if conflict == "witness":
            players["w2"] = "Second Forward"
        ids = {}
        for key, name in players.items():
            pid = ids[key] = self._mk_player(name, okey=key)
            x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number)
                 VALUES (2025,%s,%s,%s,%s,14)""", (mid, home, pid, not sub))
            x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id)
                 VALUES (2025,%s,%s,%s)""", (mid, home, pid))
        if conflict in ("action", "witness", "unmapped witness"):
            actor = None if sub else ids["c"]
            x("""INSERT INTO core.match_actions(season_id,match_id,team_id,ordinal,type_code,player_id,source_player_key)
                 VALUES (2025,%s,%s,0,1,%s,'c')""", (mid, home, actor))
        rows = [("ot_h", "w", 14, not sub, 1)]
        for team in ("ot_h", "ot_a"):
            for number in range(2 if team == "ot_h" and not sub else 1, 12):
                key = "w2" if team == "ot_h" and number == 2 and conflict in ("witness", "unmapped witness") else f"{team}{number}"
                rows.append((team, key, 14 if key == "w2" else number, True, number))
        if shirt_owner:
            rows[1] = ("ot_h", shirt_owner, 13, True, 2)
        if conflict in ("starter first", "bench first"):
            rows.insert(0 if conflict == "bench first" else len(rows), ("ot_h", "ot_h11", 11, False, None))
        elif conflict in ("unlinked", "null"):
            rows.append(("other" if conflict == "unlinked" else None, "c", 7, True, 2))
        lu = _write_parquet(Path(td) / "opta_lineups.parquet", {
            "match_id": ["om_ev1"] * len(rows),
            **dict(zip(("team_id", "player_id", "shirt_number", "is_starter", "formation_place"), zip(*rows))),
        })
        bios = _write_parquet(Path(td) / "opta_players.parquet", {
            "player_id": list(players), "player_name": list(players.values()),
            "dob": [date(1998, 5, 10) if key == "c" else date(2003, 10, 4) for key in players],
        })
        return mid, away, ids, dict(opta_players_path=bios, opta_lineups_path=lu, calc_conn=self.calc_db)

    def test_shirt_repair_rechecks_the_historical_alias_and_biography_after_planning(self):
        from vega.panna.ownership import repair_player_ownership

        for change in ("alias", "biography", "none"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as td:
                mid, _, players, files = self._collision(td, shirt_owner="old")
                owner = players["c"]
                other = self._mk_player("Another Player")
                self.db.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                                   VALUES ('player','opta','old',%s,false)""", (owner,))
                self.db.execute("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source)
                                   VALUES ('player',%s,'Other Person','otherperson','source_spelling','pitchapi')""", (owner,))
                execute = psycopg.Cursor.execute
                reached = False

                def correct(cur, query, *args, **kw):
                    nonlocal reached
                    if cur.connection is self.db and not reached and "SELECT id, merged_into FROM core.players WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE" in str(query):
                        reached = True
                        with psycopg.connect(DSN) as operator:
                            operator.execute("SET ROLE vega_collect")
                            operator.execute("SET lock_timeout='2s'")
                            if change == "alias":
                                operator.execute("""UPDATE core.provider_ids SET entity_id=%s
                                                    WHERE provider='opta' AND entity_type='player' AND provider_key='old'""", (other,))
                            elif change == "biography":
                                operator.execute("""INSERT INTO core.provider_players(provider,provider_key,name,birth_date,read_on)
                                                    VALUES ('transfermarkt','829187','Alex Hermans','1998-05-10','2026-10-12')
                                                    ON CONFLICT DO NOTHING""")
                                operator.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                                                    VALUES ('player','transfermarkt','829187',%s,true)""", (owner,))
                    return execute(cur, query, *args, **kw)

                with patch.object(psycopg.Cursor, "execute", correct):
                    result = repair_player_ownership(self.db, **files)
                self.assertTrue(reached, result)
                self.assertEqual(self.db.execute("SELECT shirt_number FROM core.lineup_players WHERE match_id=%s AND player_id=%s",
                                                 (mid, owner)).fetchone(), (13 if change == "none" else 14,))

    def test_a_pitch_lineup_without_a_team_cannot_block_a_verified_shirt_correction(self):
        from vega.panna.ownership import repair_player_ownership

        with tempfile.TemporaryDirectory() as td:
            mid, _, players, files = self._collision(td, shirt_owner="c")
            owner = players["c"]
            x = self.db.execute
            history = x("""INSERT INTO core.matches(competition_season_id, season_id, home_team_id, away_team_id,
                           match_date, status, source) SELECT competition_season_id, season_id, home_team_id,
                           away_team_id,'2025-08-03','finished','pitchapi' FROM core.matches WHERE id=%s RETURNING id""",
                        (mid,)).fetchone()[0]
            x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                 VALUES ('player','pitchapi','p_029',%s,true),('match','pitchapi','m_029',%s,true)""", (owner, history))
            x("""INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,shirt_number)
                 VALUES (2025,%s,NULL,%s,true,14)""", (history, owner))
            for preview in (True, False):
                repair_player_ownership(self.db, **files, dry_run=preview)
                self.assertEqual(x("SELECT shirt_number FROM core.lineup_players WHERE match_id=%s AND player_id=%s",
                                   (mid, owner)).fetchone(), (14 if preview else 13,))
                self.assertEqual(x("SELECT team_id,shirt_number FROM core.lineup_players WHERE match_id=%s AND player_id=%s",
                                   (history, owner)).fetchone(), (None, 14))

    def test_appearance_evidence_is_season_scoped_and_skips_pitch_only_details(self):
        from vega.panna.ownership import _APPEARANCE_TEAMS

        with tempfile.TemporaryDirectory() as td:
            mid, away, ids, _ = self._collision(td)
        x = self.db.execute
        x("INSERT INTO core.seasons(id,label) VALUES (2027,'2027/2028') ON CONFLICT DO NOTHING")
        x("SELECT core.ensure_season_partitions(2027)")
        home = x("SELECT home_team_id FROM core.matches WHERE id=%s", (mid,)).fetchone()[0]
        x("""INSERT INTO core.player_match_stats(season_id, match_id, player_id, team_id)
             VALUES (2025,%s,%s,%s)""", (mid, ids["w"], away))
        for source in ("opta", "pitchapi"):
            params = dict(sid=2025, mids=[mid], sources=[source], pids=[ids["w"]])
            expected = [(ids["w"], mid, away)] + [(ids["w"], mid, home)] * (2 if source == "opta" else 1)
            self.assertCountEqual(x(_APPEARANCE_TEAMS, params).fetchall(), expected)
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + _APPEARANCE_TEAMS, params).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            pending = [plan]
            while pending:
                node = pending.pop()
                pending.extend(node.get("Plans", []))
                table = node.get("Relation Name", "")
                if table and node["Actual Loops"]:
                    self.assertTrue(table.endswith("2025"), table)
                    self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 1)
                    if source == "pitchapi":
                        self.assertFalse(table.startswith("opta_lineup_details"), table)

    def test_preview_counts_only_compatible_lineup_witnesses(self):
        from vega.panna.ownership import repair_player_ownership

        for case in ("team", "role", "key", "action", "agree"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as td:
                mid, away, ids, files = self._collision(td, conflict=case, sub=case == "action")
                if case == "team":
                    self.db.execute("""UPDATE core.lineup_players SET team_id=%s
                                       WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (away, mid, ids["w"]))
                elif case == "role":
                    self.db.execute("""UPDATE core.lineup_players SET is_starter=false
                                       WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids["w"]))
                elif case == "key":
                    self.db.execute("""UPDATE core.opta_lineup_details SET opta_player_key='other'
                                       WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids["w"]))
                preview = repair_player_ownership(self.db, **files, dry_run=True)
                acted = repair_player_ownership(self.db, **files)
                expected = int(case == "agree")
                self.assertEqual(acted["contaminated_rows_purged"], expected)
                self.assertEqual(preview["contaminated_rows_found"], expected)
                self.assertEqual(sum(r["matches_to_purge"] for r in preview["sample_contaminated"]), expected)

    def test_conflicting_lineups_preserve_the_appearance_and_actor(self):
        from vega.panna.ownership import repair_player_ownership

        for case in ("starter first", "bench first", "unlinked", "null", "witness", "unmapped witness", "action", "starter", "sub"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as td:
                mid, _, ids, files = self._collision(td, conflict=case, sub=case in ("sub", "action"))
                genuine_copy = case in ("starter", "sub")
                result = repair_player_ownership(self.db, **files)
                self.assertEqual(result["status"], "ok", result)
                rows = self.db.execute("""SELECT lp.player_id,d.opta_player_key FROM core.lineup_players lp
                       JOIN core.opta_lineup_details d USING (season_id,match_id,player_id)
                       WHERE lp.season_id=2025 AND lp.match_id=%s ORDER BY lp.player_id""", (mid,)).fetchall()
                self.assertEqual(rows, [(ids["w"], "w")] if genuine_copy else [(pid, None) for pid in ids.values()])
                self.assertEqual(result["contaminated_rows_purged"], int(genuine_copy))
                if genuine_copy:
                    check = """SELECT xmin::text,updated_at,opta_player_key FROM core.opta_lineup_details
                               WHERE season_id=2025 AND match_id=%s"""
                    before = self.db.execute(check, (mid,)).fetchall()
                    self.assertEqual(repair_player_ownership(self.db, **files)["contaminated_rows_purged"], 0)
                    self.assertEqual(self.db.execute(check, (mid,)).fetchall(), before)
                if case in ("witness", "unmapped witness", "action"):
                    self.assertEqual(self.db.execute("""SELECT player_id,source_player_key FROM core.match_actions
                         WHERE season_id=2025 AND match_id=%s""", (mid,)).fetchall(), [(None if case == "action" else ids["c"], "c")])

    def test_witness_stamp_cannot_outlive_the_verified_lineup(self):
        from contextlib import contextmanager
        from vega.panna.ownership import repair_player_ownership

        with tempfile.TemporaryDirectory() as td:
            mid, away, ids, files = self._collision(td)
            transaction = type(self.db).transaction
            replaced = []

            @contextmanager
            def replace_after_commit(db, *args, **kwargs):
                with transaction(db, *args, **kwargs) as tx:
                    yield tx
                if db is self.db and not replaced and not db.execute("""SELECT 1 FROM core.lineup_players
                           WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids["c"])).fetchone():
                    with psycopg.connect(DSN) as other:
                        other.execute("SELECT id FROM core.matches WHERE id=%s FOR NO KEY UPDATE", (mid,))
                        other.execute("""UPDATE core.lineup_players SET team_id=%s,shirt_number=41
                                WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (away, mid, ids["w"]))
                        replaced.append(other.execute("""UPDATE core.opta_lineup_details SET team_id=%s,opta_player_key=NULL
                                WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (away, mid, ids["w"])).rowcount)

            with patch.object(type(self.db), "transaction", replace_after_commit):
                self.assertEqual(repair_player_ownership(self.db, **files)["contaminated_rows_purged"], 1)
            self.assertEqual(replaced, [1])
            self.assertEqual(self.db.execute("""SELECT team_id,opta_player_key FROM core.opta_lineup_details
                         WHERE season_id=2025 AND match_id=%s""", (mid,)).fetchall(), [(away, None)])

    def _grade(self, mid, pid, z, day=1):
        x = self.calc_db.execute
        run = x("""INSERT INTO agg.power_runs(kind,season_id,method_version,status)
                   VALUES ('players',2025,'test-v1','published') RETURNING id""").fetchone()[0]
        x("""INSERT INTO agg.player_match_grades
                  (season_id,match_id,player_id,award_season,team_id,role,minutes,z,first_z,run_id,graded_at)
             SELECT 2025,id,%s,2025,home_team_id,'midfielder',80,%s,%s,%s,%s
             FROM core.matches WHERE season_id=2025 AND id=%s""", (pid, z, z, run, date(2025, 11, day), mid))

    def _grades(self, mid):
        return self.calc_db.execute("""SELECT player_id,first_z::float,z::float FROM agg.player_match_grades
              WHERE season_id=2025 AND match_id=%s ORDER BY player_id""", (mid,)).fetchall()

    def _replay_grades(self):
        from vega.panna import ownership

        with tempfile.TemporaryDirectory() as td:
            result = ownership.repair_player_ownership(
                self.db, calc_conn=self.calc_db,
                opta_players_path=_write_parquet(Path(td) / "opta_players.parquet",
                                                 {"player_id": ["other"], "player_name": ["Other"]}),
                opta_lineups_path=_write_parquet(Path(td) / "opta_lineups.parquet", {
                    k: [] for k in ("match_id", "player_id", "team_id", "is_starter", "shirt_number")
                }),
            )
        self.assertEqual(result["status"], "ok", result)
        self.assertFalse(self.db.execute("SELECT 1 FROM ops.panna_sync_state WHERE release_tag=%s",
                                         (ownership._AGG_PENDING_TAG,)).fetchone())

    def _split_grades(self, *, dob=False):
        from vega.panna import ownership

        self._reset()
        _, ed, team, _, mid = self._seed_comp_teams_match()
        src, dst = self._mk_player("Source Player"), self._mk_player("Target Player")
        self.db.execute("""INSERT INTO core.player_match_stats(season_id,match_id,player_id,team_id)
                          VALUES (2025,%s,%s,%s)""", (mid, dst, team))
        self._grade(mid, src, 2.5)
        self.db.execute("SET ROLE vega_collect")
        ownership._record_agg_pending_tx(
            self.db, f"dob_unmerge:{dst}:{src}:test" if dob else f"p1:{src}:{dst}:test",
            pids={src} if dob else {src, dst}, eds={ed}, mids={mid}, seasons={2025},
            migrated_pm={(2025, mid, src, dst)}, changed_pm={(2025, mid, src)} if dob else set(),
            scoped_only=dob, player_scopes={(ed, src, team), (ed, dst, team)},
        )
        return mid, src, dst

    def _round_slots(self, mid, occupants, *, race=False):
        x = self.calc_db.execute
        ed = x("""INSERT INTO agg.league_rounds(competition_season_id,round_key,season_id,label,window_start,window_end,
                      matches,played,excused,last_match_at,status,closed_at)
                  SELECT competition_season_id,'r1',2025,'Round 1',now(),now(),1,1,0,now(),'closed',now()
                  FROM core.matches WHERE id=%s RETURNING competition_season_id""", (mid,)).fetchone()[0]
        for slot, pid in enumerate(occupants, 1):
            x("""INSERT INTO agg.round_teams(competition_season_id,round_key,slot,line,slot_role,formation,
                       player_id,match_id,season_id,role,minutes,z)
                 VALUES (%s,'r1',%s,2,'midfielder','4-3-3',%s,%s,2025,'midfielder',90,%s)""",
              (ed, slot, pid, mid, slot))
            if race:
                x("""INSERT INTO agg.round_season_race(competition_season_id,round_key,rank,player_id,z,matches,minutes)
                     VALUES (%s,'r1',%s,%s,%s,1,90)""", (ed, slot, pid, slot))
        return ed

    def _round_displacements(self):
        return self.db.execute("""SELECT context,candidate_entity_ids FROM ops.identity_review
                              WHERE reason='FROZEN_ROUND_SIBLING_COLLISION' ORDER BY context""").fetchall()

    def test_round_collision_records_each_displaced_ordinal(self):
        from vega.panna import ownership

        mid, ids = self._overfull_side(duplicates=True)
        dst, src = ids[0], ids[11]
        ed = self._round_slots(mid, [dst, src, src], race=True)
        self.db.execute("SET ROLE vega_collect")
        self.assertEqual(ownership.repair_pitchapi_lineup_duplicates(self.db, calc_conn=self.calc_db)["pairs_merged"], 2)
        expected = [(f"table=agg.{table};edition={ed};round=r1;dropped_ord={slot}", sorted((dst, src)))
                    for table in ("round_season_race", "round_teams") for slot in (2, 3)]
        self.assertEqual(self._round_displacements(), expected)
        self.assertEqual(self.calc_db.execute("SELECT slot,player_id FROM agg.round_teams").fetchall(), [(1, dst)])
        self.assertEqual(self.calc_db.execute("SELECT rank,player_id FROM agg.round_season_race").fetchall(), [(1, dst)])

    def test_dob_split_reviews_both_frozen_conflicts_on_direct_and_batch_retry(self):
        from vega.panna import ownership

        for direct in (True, False):
            with self.subTest(direct=direct):
                mid, src, dst = self._split_grades(dob=True)
                ed = self._round_slots(mid, [src, dst, src], race=True)
                if direct:
                    self.assertEqual(ownership.repair_false_dob_merges(self.db, calc_conn=self.calc_db)["status"], "ok")
                else:
                    self._replay_grades()
                expected = [(1, src), (2, dst), (3, src)]
                self.assertEqual(self.calc_db.execute("SELECT slot,player_id FROM agg.round_teams ORDER BY slot").fetchall(), expected)
                self.assertEqual(self.calc_db.execute("SELECT rank,player_id FROM agg.round_season_race ORDER BY rank").fetchall(), expected)
                rows = self.db.execute("""SELECT reason,context,candidate_entity_ids FROM ops.identity_review
                                       WHERE reason LIKE 'FROZEN_ROUND_SPLIT%' ORDER BY reason""").fetchall()
                scope = f"edition={ed};round=r1;match_id={mid}"
                self.assertEqual(rows, [
                    ("FROZEN_ROUND_SPLIT_CONFLICT", f"table=agg.round_teams;{scope};slot=1,3", sorted((src, dst))),
                    ("FROZEN_ROUND_SPLIT_RACE_REVIEW", f"table=agg.round_season_race;{scope};rank=1,3", sorted((src, dst))),
                ])
                self.assertFalse(self.db.execute("SELECT 1 FROM ops.panna_sync_state WHERE release_tag=%s",
                                                 (ownership._AGG_PENDING_TAG,)).fetchone())

    def test_missing_index_still_serializes_replay_with_the_importer(self):
        from vega.panna import ownership

        begin, src, dst, mid, _ = self._stub_repair(deferred=True)
        self._grade(mid, src, 2.5)
        self.db.execute("SET ROLE vega_collect")
        self.assertEqual(begin()["merged"], 1)

        def replay(**kwargs):
            return ownership.merge_reep_zero_fact_stubs(self.db, reep_index=None, calc_conn=self.calc_db, **kwargs)["status"]

        with psycopg.connect(DSN, autocommit=True) as importer:
            importer.execute("SET ROLE vega_collect")
            self.assertTrue(importer.execute("SELECT pg_try_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0])
            self.assertEqual(replay(dry_run=True), "ok")
            self.assertEqual(replay(), "locked")
            self.assertEqual(self._grades(mid), [(src, 2.5, 2.5)])
            self.assertTrue(self.db.execute("SELECT 1 FROM ops.panna_sync_state WHERE release_tag=%s",
                                            (ownership._AGG_PENDING_TAG,)).fetchone())
            self.assertTrue(importer.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0])
        self.assertEqual(replay(), "ok")
        self.assertEqual(self._grades(mid), [(dst, 2.5, 2.5)])

    def test_round_displacements_are_identical_for_direct_merge_and_recovery(self):
        from vega.panna import ownership

        for deferred in (False, True):
            with self.subTest(deferred=deferred):
                mid, ids = self._overfull_side(duplicates=True)
                root, dup, other = ids[0], ids[11], ids[2]
                ed = self._round_slots(mid, [root, dup, other], race=True)
                self.db.execute("SET ROLE vega_collect")
                result = ownership.repair_pitchapi_lineup_duplicates(self.db, calc_conn=None if deferred else self.calc_db)
                self.assertEqual(result["pairs_merged"], 2, result)
                if deferred:
                    self._replay_grades()
                expected = [(f"table=agg.{table};edition={ed};round=r1;dropped_ord=2", sorted((root, dup)))
                            for table in ("round_season_race", "round_teams")]
                self.assertEqual(self._round_displacements(), expected)
                read = """SELECT provider_key,xmin::text,updated_at FROM ops.identity_review
                          WHERE reason='FROZEN_ROUND_SIBLING_COLLISION' ORDER BY provider_key"""
                before = self.db.execute(read).fetchall()
                self._replay_grades()
                self.assertEqual(self.db.execute(read).fetchall(), before)
                for query in ("SELECT slot,player_id FROM agg.round_teams ORDER BY slot",
                              "SELECT rank,player_id FROM agg.round_season_race ORDER BY rank"):
                    self.assertEqual(self.calc_db.execute(query).fetchall(), [(1, root), (3, other)])

    def test_surviving_slots_after_a_split_are_never_reported_as_lost(self):
        mid, root, dst = self._split_grades()
        self.db.execute("RESET ROLE")
        dup = self._mk_player("Former Duplicate")
        self.db.execute("UPDATE core.players SET merged_into=%s WHERE id=%s", (root, dup))
        self._round_slots(mid, [root, dup])
        self.db.execute("SET ROLE vega_collect")
        self._replay_grades()
        self.assertEqual(self.calc_db.execute("SELECT slot,player_id FROM agg.round_teams ORDER BY slot").fetchall(),
                         [(1, dst), (2, root)])
        self.assertEqual(self._round_displacements(), [])

    def test_a_late_displacement_survives_an_interrupted_repair(self):
        from vega.panna import ownership

        mid, ids = self._overfull_side(duplicates=True)
        self.db.execute("SET ROLE vega_collect")
        result = ownership.repair_pitchapi_lineup_duplicates(self.db)
        self.assertEqual(result["pairs_merged"], 2, result)
        run = ownership._run_agg_tx_with_retry
        inserted = []

        def interrupt_after_delete(agg, fn, *, label, **kwargs):
            if not inserted and "round_teams" in label:
                inserted.append(self._round_slots(mid, [ids[0], ids[11]]))
                self.assertTrue(run(agg, fn, label=label, **kwargs)[0])
                raise InterruptedError("calculator committed")
            return run(agg, fn, label=label, **kwargs)

        with patch.object(ownership, "_run_agg_tx_with_retry", interrupt_after_delete):
            with self.assertRaises(InterruptedError):
                self._replay_grades()
        counts = "SELECT count(*) FROM ops.player_round_displacements"
        self.assertEqual(self.db.execute(counts).fetchone(), (1,))
        self.assertEqual(self._round_displacements(), [])
        self._replay_grades()
        self.assertEqual(self.db.execute(counts).fetchone(), (0,))
        self.assertEqual(self._round_displacements(),
                         [(f"table=agg.round_teams;edition={inserted[0]};round=r1;dropped_ord=2", sorted((ids[0], ids[11])))])

    def test_only_a_dated_projection_does_not_reopen_the_finished_match(self):
        self._reset()
        _, _, home, _, mid = self._seed_comp_teams_match()
        dup, root = self._mk_player("Duplicate"), self._mk_player("Current")
        self.db.execute("UPDATE core.players SET merged_into=%s WHERE id=%s", (root, dup))
        self.calc_db.execute("""INSERT INTO agg.dated_player_facts(season_id,match_id,player_id,team_id,has_stats)
                                VALUES(2025,%s,%s,%s,true)""", (mid, dup, home))
        self.db.execute("SET ROLE vega_collect")
        read = "SELECT revision,updated_at FROM core.matches WHERE id=%s"
        expected = self.db.execute(read, (mid,)).fetchone()
        for _ in range(2):
            self._replay_grades()
            self.assertEqual(self.db.execute(read, (mid,)).fetchone(), expected)

    def test_a_changed_redirect_keeps_the_pending_repair_and_original_grade(self):
        from vega.panna import ownership

        mid, ids = self._overfull_side(duplicates=True)
        self._grade(mid, ids[11], 1.5)
        self.db.execute("SET ROLE vega_collect")
        self.assertEqual(ownership.repair_pitchapi_lineup_duplicates(self.db)["pairs_merged"], 2)
        self.db.execute("UPDATE core.players SET merged_into=NULL WHERE id=%s", (ids[11],))
        self.assertEqual(ownership.repair_pitchapi_lineup_duplicates(self.db, calc_conn=self.calc_db)["status"], "incomplete")
        self.assertEqual(self._grades(mid), [(ids[11], 1.5, 1.5)])
        self.assertEqual(self.db.execute("""SELECT count(*) FROM ops.panna_sync_state WHERE status='pending'
                                           AND starts_with(asset_name,'pa_dup_merge:')""").fetchone(), (2,))

    def test_frozen_round_projection_records_only_committed_slots_without_spilling(self):
        from psycopg import sql
        from vega.panna import ownership

        mid, ids = self._overfull_side(duplicates=True)
        root, dup, other = ids[0], ids[11], ids[2]
        self._round_slots(mid, [root, dup, other])
        self.db.execute("SET ROLE vega_collect")
        permissions = """SELECT has_table_privilege('ops.player_round_displacements', 'INSERT'),
                                has_table_privilege('ops.player_round_displacements', 'DELETE')"""
        self.assertEqual(self.db.execute(permissions).fetchone(), (False, True))
        self.assertEqual(self.calc_db.execute(permissions).fetchone(), (True, False))
        x = self.calc_db.execute
        plans = []

        class Inspect:
            def execute(_, stmt, params=None):
                if "WITH all_proj" in stmt.as_string():
                    plan = x(sql.SQL("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ") + stmt, params)
                    plans.append(plan.fetchone()[0][0]["Plan"])
                    return plan
                return x(stmt, params)

        before = x("SELECT slot,xmin::text FROM agg.round_teams ORDER BY slot").fetchall()
        with self.calc_db.transaction(force_rollback=True):
            x("CREATE TEMP TABLE _agg_merge_map(dup_pid integer, canon_pid integer) ON COMMIT DROP")
            x("INSERT INTO _agg_merge_map VALUES (%s,%s)", (dup, root))
            x("CREATE TEMP TABLE wanted ON COMMIT DROP AS SELECT * FROM agg.round_teams WHERE slot<>2")
            ownership._project_player_rounds(Inspect(), [dup, root], "round_teams", sql.Identifier("slot"),
                                             ownership._pk_order_sql(["competition_season_id", "round_key", "slot"], "t"))
            self.assertEqual(x("""(TABLE wanted EXCEPT ALL TABLE agg.round_teams)
                                  UNION ALL (TABLE agg.round_teams EXCEPT ALL TABLE wanted)""").fetchall(), [])
        self.assertTrue(plans)
        while plans:
            node = plans.pop()
            plans.extend(node.get("Plans", []))
            self.assertEqual(node["Temp Written Blocks"], 0)
            if node.get("Relation Name", "").startswith("round_teams"):
                self.assertEqual(node["Relation Name"], "round_teams")
                self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 6)
        self.assertEqual(before, x("SELECT slot,xmin::text FROM agg.round_teams ORDER BY slot").fetchall())
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.player_round_displacements").fetchone(), (0,))

    def test_idle_repairs_replay_their_own_calculator_work_only(self):
        from functools import partial
        from vega.panna import ownership

        for kind in ("reep_stub", "pa_dup_merge", "phantom_pms", "dob_unmerge"):
            with self.subTest(kind=kind):
                if kind == "reep_stub":
                    first, src, dst, mid, team = self._stub_repair(deferred=True)
                    self._grade(mid, src, 2.5)
                    self._round_slots(mid, [dst, src])
                    self.db.execute("SET ROLE vega_collect")
                    self.assertEqual(first()["merged"], 1)
                    retry = first
                elif kind == "pa_dup_merge":
                    mid, ids = self._overfull_side(duplicates=True)
                    src, dst = ids[11], ids[0]
                    self._grade(mid, src, 2.5)
                    self._grade(mid, dst, 1.5, day=2)
                    self.db.execute("SET ROLE vega_collect")
                    self.assertEqual(ownership.repair_pitchapi_lineup_duplicates(self.db)["pairs_merged"], 2)
                    retry = partial(ownership.repair_pitchapi_lineup_duplicates, self.db)
                elif kind == "dob_unmerge":
                    mid, src, dst = self._split_grades(dob=True)
                    self._round_slots(mid, [src])
                    retry = partial(ownership.repair_false_dob_merges, self.db)
                else:
                    self._reset()
                    _, ed, team, _, mid = self._seed_comp_teams_match()
                    src = self._mk_player("Unused Substitute")
                    self._grade(mid, src, 2.5)
                    self.db.execute("SET ROLE vega_collect")
                    ownership._record_agg_pending_tx(self.db, f"phantom_pms:2025:{mid}:test", scoped_only=True,
                                                     pids={src}, eds={ed}, changed_pm={(2025, mid, src)},
                                                     player_scopes={(ed, src, team)})
                    retry = partial(ownership.purge_phantom_pms, self.db)

                ownership._record_agg_pending_tx(self.db, "unrelated:test")
                pending = "SELECT asset_name FROM ops.panna_sync_state WHERE status='pending' AND release_tag=%s"
                def read():
                    return self.db.execute(pending, (ownership._AGG_PENDING_TAG,)).fetchall()

                self.assertGreater(len(read()), 1)
                before = self._grades(mid)
                self.assertEqual(retry()["status"], "incomplete")
                self.assertEqual(retry(calc_conn=self.calc_db, dry_run=True)["status"], "ok")
                self.assertEqual(self._grades(mid), before)
                self.assertGreater(len(read()), 1)
                for _ in range(2):
                    self.assertEqual(retry(calc_conn=self.calc_db)["status"], "ok")
                    self.assertEqual(read(), [("unrelated:test",)])
                    if kind == "reep_stub":
                        self.assertEqual(self._grades(mid), [(dst, 2.5, 2.5)])
                        self.assertEqual(len(self._round_displacements()), 1)
                    elif kind == "pa_dup_merge":
                        self.assertEqual(self._grades(mid), [(dst, 2.5, 1.5)])
                    elif kind == "dob_unmerge":
                        self.assertEqual(self._grades(mid), [])
                        self.assertEqual(self.calc_db.execute("SELECT player_id FROM agg.round_teams").fetchall(), [(dst,)])
                    else:
                        self.assertEqual(self._grades(mid), [])
                        self.assertEqual(self.db.execute("""SELECT competition_season_id,player_id,team_id
                                 FROM ops.dirty_scopes WHERE scope_kind='player_season'""").fetchall(), [(ed, src, team)])

    def test_interrupted_birth_date_correction_invalidates_the_old_grade(self):
        for published in (False, True):
            with self.subTest(published=published):
                mid, _, dst = self._split_grades(dob=True)
                if published:
                    self._grade(mid, dst, 1.5)
                self._replay_grades()
                self.assertEqual(self._grades(mid), [(dst, 1.5, 1.5)] if published else [])
                self.assertFalse(self.db.execute("""SELECT 1 FROM ops.identity_review
                                  WHERE reason='CONFLICTING_FIRST_Z_GRADE'""").fetchone())

    def test_late_publication_and_redirects_preserve_the_disputed_split(self):
        from vega.panna import ownership

        for late in (True, False):
            with self.subTest(late=late):
                mid, src, dst = self._split_grades()
                original = ownership._run_agg_tx_with_retry
                if not late:
                    self._grade(mid, dst, 1.5)

                def publish(conn, fn, *, label):
                    if late and label.startswith("player_match_grades:mig:"):
                        self._grade(mid, dst, 1.5)
                    return original(conn, fn, label=label)

                with patch.object(ownership, "_run_agg_tx_with_retry", publish):
                    self._replay_grades()
                x = self.db.execute
                self.assertEqual(x("""SELECT provider_key FROM ops.identity_review
                                      WHERE reason='CONFLICTING_FIRST_Z_GRADE' AND status='pending'""").fetchall(),
                                 [(f"grade_first_z_split_conflict:2025:{mid}:{src}:{dst}",)])
                self.assertEqual(self._grades(mid), [(src, 2.5, 2.5), (dst, 1.5, 1.5)])
                dest = self._mk_player("Redirected Target")
                x("UPDATE core.players SET merged_into=%s WHERE id=%s", (dest, dst))
                x("""UPDATE core.player_match_stats SET player_id=%s
                     WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (dest, mid, dst))
                self._replay_grades()
                x("UPDATE core.players SET merged_into=%s WHERE id=%s", (self._mk_player("Redirected Source"), src))
                self._replay_grades()
                self._replay_grades()
                self.assertEqual(self._grades(mid), [(src, 2.5, 2.5), (dest, 1.5, 1.5)])

    def test_pass_two_keeps_an_opening_grade_while_the_pitch_lineup_survives(self):
        from vega.panna import ownership

        for provider in ("pitchapi", "opta"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as td:
                mid, _, ids, files = self._collision(td)
                x = self.db.execute
                x("""INSERT INTO ops.family_provenance(match_id,family,provider)
                     VALUES (%s,'lineups',%s),(%s,'player_stats','opta')""", (mid, provider, mid))
                x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id)
                     SELECT season_id,match_id,team_id,player_id FROM core.lineup_players
                     WHERE season_id=2025 AND match_id=%s""", (mid,))
                pid = ids["c"]
                self._grade(mid, pid, 2.5)
                self.assertEqual(ownership.repair_player_ownership(self.db, **files)["status"], "ok")
                self.assertFalse(x("""SELECT 1 FROM core.player_match_stats
                      WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, pid)).fetchone())
                self.assertEqual(bool(x("""SELECT 1 FROM core.lineup_players WHERE season_id=2025
                      AND match_id=%s AND player_id=%s""", (mid, pid)).fetchone()), provider == "pitchapi")
                self._replay_grades()
                self.assertEqual(self._grades(mid), [(pid, 2.5, 2.5)] if provider == "pitchapi" else [])

    def _grade_dispute(self, mid, src, dst):
        from vega.panna import ownership

        ownership.record_review(self.db, "player", "opta", f"grade_first_z_split_conflict:2025:{mid}:{src}:{dst}",
                                f"player:{dst}", [src, dst], "CONFLICTING_FIRST_Z_GRADE")

    def test_reep_transfer_respects_an_open_split_even_without_live_stats(self):
        for held, deferred in ((True, False), (False, False), (True, True), (False, True)):
            with self.subTest(held=held, deferred=deferred):
                repair, src, dst, mid, _ = self._stub_repair(deferred=deferred)
                recipient = self._mk_player("Split Recipient")
                self._grade(mid, src, 2.5)
                self._grade(mid, recipient, 1.5)
                self.db.execute("SET ROLE vega_collect")
                if held:
                    self._grade_dispute(mid, src, recipient)
                self.assertEqual(repair()["merged"], 0 if held else 1)
                self._replay_grades()
                self.assertEqual(self._grades(mid), [(src if held else dst, 2.5, 2.5), (recipient, 1.5, 1.5)])

    def test_duplicate_merge_respects_disputes_and_first_publication_on_retry(self):
        from vega.panna import ownership

        for deferred, earlier in ((False, True), (True, True), (True, False)):
            with self.subTest(deferred=deferred, earlier=earlier):
                mid, ids = self._overfull_side(duplicates=True)
                dst, dup, contested = ids[0], ids[11], ids[12]
                self._grade(mid, dup, 2.5, day=1 if earlier else 3)
                self._grade(mid, dst, 1.5, day=2)
                self._grade(mid, contested, 3.5)
                self._grade(mid, ids[2], 0.5)
                x = self.db.execute
                x("SET ROLE vega_collect")
                self._grade_dispute(mid, contested, ids[2])
                result = ownership.repair_pitchapi_lineup_duplicates(self.db, calc_conn=None if deferred else self.calc_db)
                self.assertEqual(result["pairs_merged"], 2, result)
                self._replay_grades()
                expected = [(dst, 2.5 if earlier else 1.5, 1.5), (ids[2], 0.5, 0.5), (contested, 3.5, 3.5)]
                self.assertEqual(self._grades(mid), expected)
                before = self.calc_db.execute("""SELECT player_id,xmin::text FROM agg.player_match_grades
                                              WHERE season_id=2025 AND match_id=%s ORDER BY player_id""", (mid,)).fetchall()
                other = self._mk_player("Ordinary duplicate")
                self._grade(mid, other, 4.5)
                x("UPDATE core.players SET merged_into=%s WHERE id=%s", (dst, other))
                self._replay_grades()
                self.assertEqual(self._grades(mid), expected)
                self.assertEqual(before, self.calc_db.execute("""SELECT player_id,xmin::text FROM agg.player_match_grades
                                 WHERE season_id=2025 AND match_id=%s ORDER BY player_id""", (mid,)).fetchall())

    def test_grade_merge_keeps_the_canonical_publication_and_limits_stats_probes(self):
        from vega.panna import ownership

        self._reset()
        x = self.db.execute
        _, _, home, _, mid = self._seed_comp_teams_match()
        x("INSERT INTO core.seasons(id,label) VALUES (2027,'2027/2028') ON CONFLICT DO NOTHING")
        x("SELECT core.ensure_season_partitions(2027)")
        a, b, survivor, redirect, held = (self._mk_player(name) for name in ("A", "B", "C", "D", "E"))
        self._grade(mid, a, 2.5)
        self._grade(mid, b, 0.5)
        self._grade(mid, held, 3.5)
        self._grade(mid, survivor, 1.5, day=2)
        x("""INSERT INTO core.player_match_stats(season_id, match_id, player_id, team_id)
             VALUES (2025,%s,%s,%s)""", (mid, redirect, home))
        plans = []

        class Inspect:
            def execute(_, stmt, params=None):
                if isinstance(stmt, str) and stmt.lstrip().startswith(("WITH", "DELETE")):
                    result = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + stmt, params)
                    plans.append(result.fetchone()[0][0]["Plan"])
                    return result
                return x(stmt, params)

        with self.db.transaction():
            x("""CREATE TEMP TABLE expected ON COMMIT DROP AS
                 SELECT * FROM agg.player_match_grades WHERE season_id=2025 AND match_id=%s AND player_id<>%s""", (mid, a))
            x("UPDATE expected SET player_id=%s WHERE player_id=%s", (redirect, b))
            ownership._merge_player_grades_tx(
                Inspect(), [a, b, held], {a: survivor, b: redirect, held: survivor}, {held: {(2025, mid)}}, {},
                {"first_z", "graded_at"}, ownership._pk_order_sql(["season_id", "match_id", "player_id"], "g"),
            )
            self.assertEqual(x("""(TABLE expected EXCEPT ALL TABLE agg.player_match_grades)
                                  UNION ALL (TABLE agg.player_match_grades EXCEPT ALL TABLE expected)""").fetchall(), [])
        self.assertTrue(plans)
        while plans:
            node = plans.pop()
            plans.extend(node.get("Plans", []))
            self.assertEqual(node["Temp Written Blocks"], 0)
            table = node.get("Relation Name", "")
            if table.startswith("player_match_stats") and node["Actual Loops"]:
                self.assertTrue(table.endswith("2025"), table)
                self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 3)

    def test_pn95_merge_reep_zero_fact_stubs_cleans_all_agg_player_tables(self):
        """PN-95: merge_reep_zero_fact_stubs must delete loser rows from ALL agg.player_* tables (incl. player_power, player_style, player_form) before clearing journal."""
        from vega.panna import ownership

        self._reset()
        _, ed, th, _ta, _mid = self._seed_comp_teams_match(omid="om_stub95")
        p_opta = self._mk_player("Kylian Stub", okey="op_stub_1", dob=date(1998, 12, 20), country="FRA")
        p_stub = self._mk_player("Kylian Stub", pitch_key="p_stub01", tm_key="tm_stub01", dob=date(1998, 12, 20), country="FRA")

        # Seed loser rows in agg tables previously omitted by merge_reep_zero_fact_stubs
        run_id = self.calc_db.execute(
            "INSERT INTO agg.power_runs(kind, season_id, method_version, status) VALUES ('players', 2025, 'test-v1', 'published') RETURNING id"
        ).fetchone()[0]
        self.calc_db.execute(
            """INSERT INTO agg.player_power(season_id, player_id, role, team_id, matches, minutes, total, rate, eligible, score, run_id)
               VALUES (2025, %s, 'FW', %s, 10, 900, 1.0, 0.5, true, 75.0, %s)""",
            (p_opta, th, run_id),
        )
        self.calc_db.execute(
            "INSERT INTO agg.player_grade_editions(season_id, competition_season_id, player_id, grade_count, grade_minutes, zm_sum) VALUES (2025, %s, %s, 5, 450, 1.5)",
            (ed, p_opta),
        )

        class FakeReepIndex:
            def resolve_1to1_detailed(self, et, src_prov, src_key, dst_prov):
                if et == "player" and src_prov == "opta" and src_key == "op_stub_1" and dst_prov == "transfermarkt":
                    return ("reep_95", "tm_stub01", None)
                return (None, None, "miss")

        res = ownership.merge_reep_zero_fact_stubs(
            self.db, reep_index=FakeReepIndex(), calc_conn=self.calc_db, dry_run=False,
        )
        self.assertEqual(res["merged"], 1, res)
        self.assertEqual(
            self.calc_db.execute("SELECT count(*) FROM agg.player_power WHERE player_id=%s", (p_opta,)).fetchone()[0],
            0,
            "PN-95: agg.player_power loser row must be purged by merge_reep_zero_fact_stubs",
        )
        self.assertEqual(
            self.calc_db.execute("SELECT count(*) FROM agg.player_grade_editions WHERE player_id=%s", (p_opta,)).fetchone()[0],
            0,
            "PN-95: agg.player_grade_editions loser row must be purged by merge_reep_zero_fact_stubs",
        )

    def test_phantom_minutes_require_the_current_player_and_action(self):
        from vega.panna import ownership

        for case in ("played", "new stamp", "lost raw alias", "lost action alias",
                     "unverified card", "unverified deletion", "card", "unknown action", "known action",
                     "withdrawn after review", "withdrawn and played"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as td:
                self._reset()
                x = self.db.execute
                _, _, home, _, mid = self._seed_comp_teams_match()
                pid = self._mk_player("First Name", okey="p")
                other = self._mk_player("Other Name", okey="w")
                x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                     VALUES ('player','opta','old',%s,false)""", (pid,))
                x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number)
                     VALUES (2025,%s,%s,%s,false,14)""", (mid, home, pid))
                x("""INSERT INTO core.opta_lineup_details(season_id,match_id,team_id,player_id,minutes_played,opta_player_key)
                     VALUES (2025,%s,%s,%s,0,'p')""", (mid, home, pid))
                x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played)
                     VALUES (2025,%s,%s,%s,75)""", (mid, home, pid))
                raw_played = case in ("played", "new stamp", "lost raw alias")
                if not raw_played:
                    code, key = {"lost action alias": (1, "old"), "unverified deletion": (43, None), "card": (17, "p"),
                                 "withdrawn after review": (84, "p"), "withdrawn and played": (84, "p"),
                                 "unknown action": (None, "p"), "known action": (1, "p"), "unverified card": (17, None)}[case]
                    x("""INSERT INTO core.match_actions(season_id,match_id,team_id,ordinal,player_id,type_code,source_player_key)
                         VALUES (2025,%s,%s,1,%s,%s,%s)""", (mid, home, pid, code, key))
                    if case == "withdrawn and played":
                        x("""INSERT INTO core.match_actions(season_id,match_id,team_id,ordinal,player_id,type_code,source_player_key)
                             VALUES (2025,%s,%s,2,%s,1,'p')""", (mid, home, pid))
                base = dict(match_id=["om_ev1"]*2, team_id=["ot_h"]*2, player_id=["p","w"])
                lu = _write_parquet(Path(td)/"opta_lineups.parquet", dict(base, minutes_played=[0,90],
                      is_starter=[False,True], sub_on_minute=[None,None], sub_off_minute=[None,None]))
                ps = _write_parquet(Path(td)/"opta_player_stats.parquet", dict(base,
                      player_id=["old" if case == "lost raw alias" else "p","w"],
                      minsPlayed=[65 if raw_played else None,90], touches=[35 if raw_played else 0,102]))
                scan = ownership._scan_opta_player_stats_presence

                def change_during_scan(*args, **kwargs):
                    with psycopg.connect(DSN) as writer:
                        if case == "new stamp":
                            writer.execute("""UPDATE core.opta_lineup_details SET opta_player_key='w'
                                  WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, pid))
                        if case.startswith("lost"):
                            writer.execute("""UPDATE core.provider_ids SET entity_id=%s
                                  WHERE entity_type='player' AND provider='opta' AND provider_key='old'""", (other,))
                    return scan(*args, **kwargs)

                with patch.object(ownership, "_scan_opta_player_stats_presence", change_during_scan):
                    result = ownership.purge_phantom_pms(self.db, ps, opta_lineups_path=lu, require_lineups=True,
                                                         calc_conn=self.calc_db, scratch_dir=Path(td))
                self.assertEqual(result["status"], "ok", result)
                self.assertEqual(x("""SELECT minutes_played FROM core.opta_lineup_details
                           WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, pid)).fetchone(),
                           ({"played": 65, "known action": 75, "withdrawn and played": 75}.get(case, 0),))
                self.assertEqual(x("""SELECT minutes_played FROM core.player_match_stats
                           WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, pid)).fetchone(),
                           None if case == "card" else (75,))

    def _over11(self, *, slots=False, forecast=False, reserve=False):
        self._reset()
        _, ed, home, _, mid = self._seed_comp_teams_match(omid="om_xi", pitch_key="m_xi")
        self.db.execute("""INSERT INTO ops.family_provenance(match_id,family,provider)
                           VALUES (%s,'lineups','opta'),(%s,'player_stats','opta')""", (mid, mid))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        files = dict(opta_lineups_path=root / "lineups.parquet", opta_player_stats_path=root / "stats.parquet",
                     scratch_dir=root, calc_conn=self.calc_db)
        ids, lineup, stats = [], [], []
        for i in range(13 if reserve else 12):
            key = f"op_{i}"
            pid = self._mk_player(f"Player {i}", okey=key)
            ids.append(pid)
            self.db.execute("""INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter)
                               VALUES (2025,%s,%s,%s,%s)""", (mid, home, pid, not reserve or i != 10))
            if i < 11 or not forecast:
                self.db.execute("""INSERT INTO core.opta_lineup_details
                                    (season_id,match_id,team_id,player_id,minutes_played,formation_place,opta_player_key)
                                   VALUES (2025,%s,%s,%s,%s,%s,%s)""",
                                (mid, home, pid, 90 if i < 11 else 0, i + 1 if slots and i < 11 else None, key))
            if i < 11:
                row = dict(match_id="om_xi", team_id="ot_h", player_id=key)
                lineup.append(dict(row, is_starter=True, formation_place=i + 1, position="Defender",
                                   minutes_played=90, sub_on_minute=None))
                stats.append(dict(row, minsPlayed=90, touches=40, gameStarted=1))
        pq.write_table(pa.Table.from_pylist(lineup), files["opta_lineups_path"])
        pq.write_table(pa.Table.from_pylist(stats), files["opta_player_stats_path"])
        return ed, home, mid, ids, files, lineup

    def _repair_lineup(self, files, *, conn=None, **options):
        from vega.panna.reconcile import repair_opta_over11_starters

        self.db.execute("SET ROLE vega_collect")
        try:
            return repair_opta_over11_starters(conn or self.db, **files, **options)
        finally:
            self.db.execute("RESET ROLE")

    def _starters(self, mid, team):
        return [r[0] for r in self.db.execute("""SELECT player_id FROM core.lineup_players
                WHERE season_id=2025 AND match_id=%s AND team_id=%s AND is_starter ORDER BY player_id""", (mid, team))]

    def test_lineup_retired_pitch_key_requires_positive_opta_ownership(self):
        _, home, mid, ids, files, _ = self._over11(slots=True)
        self.db.execute("UPDATE core.matches SET source='pitchapi' WHERE id=%s", (mid,))
        self.db.execute("DELETE FROM ops.family_provenance WHERE family='lineups' AND match_id=%s", (mid,))
        self.db.execute("""UPDATE core.provider_ids SET is_current=false
                           WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s""", (mid,))
        for dry in (True, False):
            self.assertEqual(self._repair_lineup(files, dry_run=dry)["rows_flipped"], 0)
            self.assertEqual(self._starters(mid, home), ids)
        self.db.execute("""INSERT INTO ops.family_provenance(match_id,family,provider)
                           VALUES (%s,'lineups','opta')""", (mid,))
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 1)
        self.assertEqual(self._starters(mid, home), ids[:11])

    def test_lineup_retired_match_key_is_not_consent_to_remove_stats(self):
        _, home, mid, ids, files, _ = self._over11()
        self.db.execute("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played)
                           VALUES (2025,%s,%s,%s,15)""", (mid, home, ids[-1]))
        self.db.execute("DELETE FROM ops.family_provenance WHERE family='player_stats' AND match_id=%s", (mid,))
        self.db.execute("""UPDATE core.provider_ids SET is_current=false
                           WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s""", (mid,))
        for dry in (True, False):
            result = self._repair_lineup(files, dry_run=dry)
            self.assertEqual(result["ghost_rows_purged"], 0)
            self.assertEqual(result["rows_flipped"], 1)
            self.assertEqual(self.db.execute("""SELECT minutes_played FROM core.player_match_stats
                WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids[-1])).fetchone(), (15,))
        self.assertEqual(self.db.execute("""SELECT is_starter FROM core.lineup_players
                WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids[-1])).fetchone(), (False,))

    def test_temporary_file_failure_releases_the_shared_lock_for_both_raw_repairs(self):
        from vega.panna import ownership

        self._reset()
        x = self.db.execute
        _, _, home, _, mid = self._seed_comp_teams_match()
        player = self._mk_player("First Name", okey="p")
        loser = self._mk_player("Other Name", dob=date(2002, 1, 23))
        x("UPDATE core.players SET merged_into=%s WHERE id=%s", (player, loser))
        x("""INSERT INTO core.opta_lineup_details(season_id,match_id,team_id,player_id,minutes_played)
             VALUES (2025,%s,%s,%s,0)""", (mid, home, player))
        x("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played)
             VALUES (2025,%s,%s,%s,75)""", (mid, home, player))
        for repair in (ownership.repair_false_dob_merges, ownership.purge_phantom_pms):
            with self.subTest(repair=repair.__name__), tempfile.TemporaryDirectory() as td:
                with (
                    patch.object(ownership, "_materialize_asset_if_needed", return_value=(Path(td) / "missing", True)),
                    patch.object(Path, "unlink", side_effect=PermissionError("cleanup failed")),
                ):
                    with self.assertRaisesRegex(PermissionError, "cleanup failed"):
                        repair(self.db, scratch_dir=Path(td))
                # Release the probe at statement end, before the next repair tries the lock.
                with psycopg.connect(DSN, autocommit=True) as other:
                    self.assertTrue(other.execute(
                        "SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))"
                    ).fetchone()[0])

    def test_lineup_cleanup_error_does_not_hold_the_import_lock(self):
        from vega.panna import ownership

        _, _, _, _, files, _ = self._over11()
        scratch = files.pop("opta_lineups_path")
        with (
            patch.object(ownership, "_materialize_asset_if_needed", return_value=(scratch, True)),
            patch.object(Path, "unlink", side_effect=PermissionError("cleanup failed")),
        ):
            with self.assertRaisesRegex(PermissionError, "cleanup failed"):
                self._repair_lineup(files)
        with psycopg.connect(DSN, autocommit=True) as other:
            self.assertTrue(other.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))"
            ).fetchone()[0])

    def test_lineup_substitute_on_other_team_preserves_starter(self):
        _, home, mid, ids, files, _ = self._over11()
        self.db.execute("DELETE FROM core.opta_lineup_details WHERE player_id=%s", (ids[-1],))
        self.db.execute("DELETE FROM core.lineup_players WHERE player_id=%s", (ids[-1],))
        self.db.execute("""UPDATE core.opta_lineup_details
                           SET position='Substitute', team_id=(SELECT away_team_id FROM core.matches WHERE id=%s)
                           WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, mid, ids[-2]))
        for dry in (True, False):
            self.assertEqual(self._repair_lineup(files, dry_run=dry)["rows_flipped"], 0)
            self.assertEqual(self._starters(mid, home), ids[:11])

    def test_lineup_candidate_scan_and_locked_recheck_agree_without_spills(self):
        from vega.panna.reconcile import _lineup_corrections_sql

        edition, home, mid, ids, files, _ = self._over11(slots=True)
        args = dict(seasons=[2025], mids=[mid], season=2025, mid=mid, edition=edition, home=home, pid=ids[-1])
        for locked in (True, False):
            statement = _lineup_corrections_sql(locked=locked)
            differences = self.db.execute(
                f"""WITH actual AS ({statement}),
                         wanted AS (VALUES (%(season)s::smallint, %(mid)s::int, %(pid)s::int, %(home)s::int, %(edition)s::int))
                    (SELECT * FROM actual EXCEPT ALL SELECT * FROM wanted)
                    UNION ALL (SELECT * FROM wanted EXCEPT ALL SELECT * FROM actual)""",
                args,
            ).fetchall()
            self.assertEqual(differences, [])
        plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + _lineup_corrections_sql(locked=True),
                               args).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Temp Written Blocks"], 0)
        pending = [plan]
        while pending:
            node = pending.pop()
            if node.get("Relation Name", "").startswith(("lineup_players", "opta_lineup_details")):
                self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 12)
            pending.extend(node.get("Plans", []))
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 1)
        stamp = "SELECT xmin::text,updated_at FROM core.lineup_players WHERE season_id=2025 AND match_id=%s ORDER BY player_id"
        before = self.db.execute(stamp, (mid,)).fetchall()
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 0)
        self.assertEqual(self.db.execute(stamp, (mid,)).fetchall(), before)

    def test_exact_xi_requires_eleven_placed_starters(self):
        _, home, mid, ids, files, _ = self._over11(slots=True, reserve=True)
        for size in (1, 200):
            for dry in (True, False):
                self.assertEqual(self._repair_lineup(files, dry_run=dry, chunk_size=size)["rows_flipped"], 0)
                self.assertEqual(self._starters(mid, home), ids[:10] + ids[11:])
        self.db.execute("UPDATE core.lineup_players SET is_starter=true WHERE match_id=%s AND player_id=%s", (mid, ids[10]))
        for dry in (True, False):
            self.assertEqual(self._repair_lineup(files, dry_run=dry, chunk_size=1)["rows_flipped"], 2)
        self.assertEqual(self._starters(mid, home), ids[:11])

    def test_lineup_conflicting_starter_flag_needs_eleven_game_started_flags(self):
        _, home, mid, ids, files, rows = self._over11()
        self.db.execute("""DELETE FROM core.provider_ids WHERE entity_type='match'
                           AND provider='pitchapi' AND entity_id=%s""", (mid,))
        self.db.execute("""INSERT INTO core.match_events
                      (season_id,match_id,team_id,seq,player_id,related_player_id,event_type,minute)
                      VALUES (2025,%s,%s,1,%s,%s,'substitution',67)""", (mid, home, ids[0], ids[-1]))
        event = dict(match_id="om_xi", team_id="ot_h", event_type="Substitution", minute=67, second=30,
                     player_id=None, assist_player_id=None, player_on_id="op_11", event_id="734552",
                     player_off_id="op_0")
        pq.write_table(pa.Table.from_pylist([event]), files["scratch_dir"] / "opta_events.parquet")
        rows.append(dict(rows[0], player_id="op_11", formation_place=2, sub_on_minute=68, minutes_played=22))
        pq.write_table(pa.Table.from_pylist(rows), files["opta_lineups_path"])
        stats = pq.read_table(files["opta_player_stats_path"])
        pq.write_table(stats.slice(0, 10), files["opta_player_stats_path"])
        for dry in (True, False):
            result = self._repair_lineup(files, dry_run=dry)
            self.assertEqual(result["rows_flipped"], 0)
            self.assertEqual(self._starters(mid, home), ids)
        pq.write_table(stats, files["opta_player_stats_path"])
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 1)
        self.assertEqual(self._starters(mid, home), ids[:11])

    def test_lineup_conflicting_substitution_evidence(self):
        _, home, mid, ids, files, rows = self._over11()
        sub = dict(rows[0], player_id="op_11", is_starter=False, position="Substitute",
                   formation_place=None, sub_on_minute=65, minutes_played=25)
        other = dict(sub, sub_on_minute=20, minutes_played=70)
        for pair in ([sub, other], [other, sub], [sub, dict(rows[0], player_id="op_11", team_id="ot_a")]):
            with self.subTest(rows=pair):
                pq.write_table(pa.Table.from_pylist(rows + pair), files["opta_lineups_path"])
                self.assertEqual(self._repair_lineup(files, dry_run=True)["rows_flipped"], 0)
                self.assertEqual(self._repair_lineup(files)["rows_flipped"], 0)
                self.assertEqual(self._starters(mid, home), ids)
        pq.write_table(pa.Table.from_pylist(rows + [sub, sub]), files["opta_lineups_path"])
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 1)
        self.assertEqual(self.db.execute("""SELECT sub_on_minute,minutes_played FROM core.opta_lineup_details
                       WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids[-1])).fetchone(), (65, 25))

    def test_lineup_rechecks_alias_and_details_under_lock(self):
        from vega.panna.identity_cli import manage_entity_alias

        for correction in ("alias", "minutes", "quarantine"):
            with self.subTest(correction=correction):
                _, home, mid, ids, files, rows = self._over11()
                rows.append(dict(rows[0], player_id="op_11", is_starter=False, formation_place=None,
                                 position="Substitute", sub_on_minute=65, minutes_played=25))
                rows.append(dict(rows[0], player_id="op_other", team_id="ot_a"))
                pq.write_table(pa.Table.from_pylist(rows), files["opta_lineups_path"])
                def during_scan(other):
                    if correction == "alias":
                        manage_entity_alias(other, entity_type="player", target_id=ids[-1],
                                            add_old_ids=["opta:op_other"])
                    elif correction == "quarantine":
                        other.execute("""INSERT INTO ops.provider_links
                                      (entity_type,provider,provider_key,entity_id,rule,quarantined_at)
                                      VALUES ('player','opta','op_11',%s,'club_name_birth',now())""", (ids[-1],))
                    else:
                        other.execute("""UPDATE core.opta_lineup_details SET minutes_played=90
                                  WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids[-1]))

                self.assertEqual(self._change_before_lock(files, during_scan)["rows_flipped"], 0)
                self.assertEqual(self._starters(mid, home), ids)
                self.assertEqual(self.db.execute("""SELECT minutes_played FROM core.opta_lineup_details
                                 WHERE match_id=%s AND player_id=%s""", (mid, ids[-1])).fetchone(),
                                 (90 if correction == "minutes" else 0,))

    def test_lineup_retained_keys_and_places_are_still_current_under_lock(self):
        from vega.panna.identity_cli import manage_entity_alias

        for correction in ("starter", "forecast starter", "lost place"):
            with self.subTest(correction=correction):
                forecast = correction != "starter"
                _, home, mid, ids, files, _ = self._over11(slots=forecast, forecast=forecast)
                if correction == "lost place":
                    ids.append(self._mk_player("Extra", okey="op_12"))
                    self.db.execute("""INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter)
                                       VALUES (2025,%s,%s,%s,true)""", (mid, home, ids[-1]))
                count = len(ids) - 11
                metric = "dual_forecasts_purged" if forecast else "ghost_rows_purged"
                self.assertEqual(self._repair_lineup(files, dry_run=True)[metric], count)

                def during_scan(other):
                    if correction == "lost place":
                        other.execute("""UPDATE core.opta_lineup_details SET formation_place=NULL
                                         WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids[10]))
                    else:
                        manage_entity_alias(other, entity_type="player", target_id=ids[0],
                                            set_provider_ids=["opta:op_swapped"])
                result = self._change_before_lock(files, during_scan)
                self.assertEqual(result[metric], 0)
                self.assertEqual(self._starters(mid, home), ids)
                self.assertEqual(result["skipped_unattested"], count)

    def _change_before_lock(self, files, change):
        db = self.db

        class Changed:
            done = False

            def __getattr__(self, name):
                return getattr(db, name)

            def transaction(self):
                if not self.done:
                    self.done = True
                    with psycopg.connect(DSN, autocommit=True) as other:
                        other.execute("SET ROLE vega_collect")
                        other.execute("SET lock_timeout='2s'")
                        change(other)
                return db.transaction()

        conn = Changed()
        result = self._repair_lineup(files, conn=conn)
        self.assertTrue(conn.done)
        return result

    def test_forecast_needs_stats_for_this_match(self):
        _, home, mid, ids, files, _ = self._over11(slots=True, forecast=True)
        path = files["opta_player_stats_path"]
        stats = pq.read_table(path)
        pq.write_table(stats.set_column(0, "match_id", pa.array(["other"] * 11)), path)
        for dry in (True, False):
            self.assertEqual(self._repair_lineup(files, dry_run=dry)["dual_forecasts_purged"], 0)
            self.assertEqual(self._starters(mid, home), ids)
        pq.write_table(stats, path)
        self.assertEqual(self._repair_lineup(files)["dual_forecasts_purged"], 1)
        self.assertEqual(self._starters(mid, home), ids[:11])

    def test_lineup_preserves_player_with_pitchapi_advanced_stats(self):
        _, home, mid, ids, files, _ = self._over11()
        self.db.execute("""INSERT INTO ops.family_provenance(match_id,family,provider)
                           VALUES (%s,'advanced_players','pitchapi')""", (mid,))
        self.db.execute("""INSERT INTO core.player_match_advanced
                           (season_id,match_id,team_id,player_id,minutes_played,actions,progressive_passes)
                           VALUES (2025,%s,%s,%s,75,47,9)""", (mid, home, ids[-1]))
        self.db.execute("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played)
                           VALUES (2025,%s,%s,%s,15)""", (mid, home, ids[-1]))
        self._grade(mid, ids[-1], 1.25)
        for dry in (True, False, False):
            result = self._repair_lineup(files, dry_run=dry)
            self.assertEqual((result["deferred_has_actions"], result["ghost_rows_purged"]), (1, 0))
            self.assertEqual(self._starters(mid, home), ids)
            self.assertEqual(self.db.execute("""SELECT minutes_played FROM core.player_match_stats
                             WHERE match_id=%s AND player_id=%s""", (mid, ids[-1])).fetchone(), (15,))
            self.assertEqual(self._grades(mid), [(ids[-1], 1.25, 1.25)])

    def test_lineup_retry_rescores_only_its_own_interrupted_shootout_replay(self):
        from vega import xg
        from vega.panna.ingest import _publish_shot_changes_tx, _SHOTS_AGG_PENDING_TAG
        from vega.panna.missing_shot_periods import _pending

        _, team, mid, ids, files, _ = self._over11(slots=True)
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 1)
        self.db.execute("""INSERT INTO core.shots(season_id, match_id, shot_no, team_id, player_id, x, y, outcome, period)
             VALUES (2025,%s,1,%s,%s,90,50,'goal','extra_time'),(2025,%s,2,%s,%s,90,50,'goal','penalties')""",
                        (mid,team,ids[0],mid,team,ids[1]))
        x = self.calc_db.execute
        model = x(f"""INSERT INTO agg.xg_models(version,shots,goals,penalty,{','.join(xg.TERMS)})
                      VALUES (%s,100,10,0.75,{','.join('0' for _ in xg.TERMS)}) RETURNING id""",
                  (xg.MODEL_VERSION,)).fetchone()[0]
        x("INSERT INTO agg.shot_xg VALUES (2025,%s,2,0.75,%s)", (mid, model))
        pair = {(2025,mid)}
        for source in ("load_shots","replay_shots"):
            with self.db.transaction():
                _publish_shot_changes_tx(self.db, pair, pair, set(), asset_prefix=source, period_changes=pair)
        self.assertTrue(_pending(self.db, periods_only=True))
        self.assertEqual(self._repair_lineup({**files, "calc_conn": None})["status"], "incomplete")
        self.assertEqual(self._repair_lineup(files)["status"], "ok")
        self.assertEqual(x("SELECT shot_no,xg FROM agg.shot_xg WHERE season_id=2025 AND match_id=%s", (mid,)).fetchall(),
                         [(1,0.5)])
        self.assertEqual(self.db.execute("""SELECT split_part(asset_name, ':', 1) FROM ops.panna_sync_state
                                      WHERE release_tag=%s AND status='pending'""", (_SHOTS_AGG_PENDING_TAG,)).fetchall(),
                         [("load_shots",)])
        self.assertTrue(_pending(self.db, periods_only=True))

    def test_idle_lineup_repair_completes_an_interrupted_shot_replay(self):
        from vega import xg
        from vega.panna.ingest import _journal_shots_agg_tx, _SHOTS_AGG_PENDING_TAG

        _, team, mid, ids, files, _ = self._over11(slots=True)
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 1)
        self.db.execute("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,x,y,outcome)
                           VALUES (2025,%s,1,%s,%s,90,50,'goal')""", (mid, team, ids[0]))
        x = self.calc_db.execute
        model = x("""INSERT INTO agg.xg_models(version,shots,goals,penalty,intercept,angle,distance,distance_sq,angle_distance,
                         header,other_body,from_corner,set_piece,fast_break,free_kick,throw_in,individual_play,header_distance)
                     VALUES (%s,100,10,0.75,0,0,0,0,0,0,0,0,0,0,0,0,0,0) RETURNING id""", (xg.MODEL_VERSION,)).fetchone()[0]
        x("INSERT INTO agg.shot_xg(season_id,match_id,shot_no,xg,model_id) VALUES (2025,%s,1,0.25,%s)", (mid, model))
        for prefix in ("replay_shots", "load_shots"):
            _journal_shots_agg_tx(self.db, [(2025, mid)], asset_prefix=prefix)
        pending = """SELECT split_part(asset_name, ':', 1) FROM ops.panna_sync_state
                     WHERE release_tag=%s AND status='pending' ORDER BY asset_name"""
        self.assertEqual(self._repair_lineup(files, dry_run=True)["status"], "ok")
        self.assertEqual(self.db.execute(pending, (_SHOTS_AGG_PENDING_TAG,)).fetchall(), [("load_shots",), ("replay_shots",)])
        with self.subTest("no calculator access"):
            self.assertEqual(self._repair_lineup({**files, "calc_conn": None})["status"], "incomplete")
        self.assertEqual(self._repair_lineup(files)["status"], "ok")
        self.assertEqual(self.db.execute(pending, (_SHOTS_AGG_PENDING_TAG,)).fetchall(), [("load_shots",)])
        self.assertFalse(x("SELECT 1 FROM agg.shot_xg WHERE season_id=2025 AND match_id=%s", (mid,)).fetchone())

    def test_lineup_retry_finishes_grade_cleanup_without_an_overfull_team(self):
        from vega.panna import ownership, reconcile

        ed, home, mid, ids, files, _ = self._over11()
        self._grade(mid, ids[-1], 1.25)
        with patch.object(ownership, "_run_agg_tx_with_retry", return_value=(False, 0)):
            self.assertEqual(self._repair_lineup(files)["status"], "incomplete")
        self.assertEqual(self._starters(mid, home), ids[:11])
        self.assertTrue(self._grades(mid))
        self.assertFalse(self.db.execute("SELECT 1 FROM ops.dirty_scopes").fetchall())
        pending = "SELECT 1 FROM ops.panna_sync_state WHERE status='pending' AND starts_with(asset_name,'over11_ghost:')"
        self.assertTrue(self.db.execute(pending).fetchall())
        self.db.execute("SET ROLE vega_collect")
        try:
            result = reconcile.repair_phase3_cleanup(self.db, **files, run_phantom_pms=False)
        finally:
            self.db.execute("RESET ROLE")
        self.assertEqual(result["status"], "ok")
        self.assertFalse(self._grades(mid))
        self.assertFalse(self.db.execute(pending).fetchall())
        self.assertEqual(self.db.execute("""SELECT competition_season_id,player_id,team_id FROM ops.dirty_scopes
                      WHERE scope_kind='player_season'""").fetchall(), [(ed, ids[-1], home)])

    def test_lineup_ingest_never_promotes_a_reserve_with_a_formation_place(self):
        from vega.panna.ingest import load_lineups, load_player_stats

        self._reset()
        _, _, home, _, mid = self._seed_comp_teams_match(omid="om_xi")
        ids, rows, stats = [], [], []
        for i in range(24):
            key = f"op_{i}"
            ids.append(self._mk_player(f"Player {i}", okey=key))
            row = dict(match_id="om_xi", team_id="ot_h" if i < 13 else "ot_a", player_id=key)
            active = i not in (10, 12)
            rows.append(dict(row, is_starter=i != 10, player_name=f"Player {i}", position="Defender",
                             team_position="Home" if i < 13 else "Away", team_formation="442", shirt_number=i+1,
                             formation_place=i+1 if i < 11 else (i-12 if i >= 13 else None),
                             minutes_played=90 if active else 0, sub_on_minute=None))
            stats.append(dict(row, minsPlayed=90 if active else None, touches=40 if active else None, gameStarted=int(active)))
        with tempfile.TemporaryDirectory() as td:
            lu, ps = Path(td) / "lineups.parquet", Path(td) / "stats.parquet"
            pq.write_table(pa.Table.from_pylist(rows), lu)
            pq.write_table(pa.Table.from_pylist(stats), ps)
            self.db.execute("SET ROLE vega_collect")
            try:
                for _ in range(2):
                    load_lineups(self.db, lu, {}, set())
                    load_player_stats(self.db, ps, {}, set())
                    self.assertEqual(self._starters(mid, home), ids[:10] + [ids[11]])
            finally:
                self.db.execute("RESET ROLE")

    def test_lineup_replay_requires_a_substitution_for_the_same_team(self):
        _, home, mid, ids, files, _ = self._over11()
        self.db.execute("""DELETE FROM core.provider_ids WHERE entity_type='match'
                           AND provider='pitchapi' AND entity_id=%s""", (mid,))
        self._mk_player("Away Player", okey="op_away")
        self.db.execute("""INSERT INTO core.match_events
                      (season_id,match_id,team_id,seq,player_id,related_player_id,event_type,minute)
                      VALUES (2025,%s,%s,1,%s,%s,'substitution',67)""", (mid, home, ids[0], ids[-1]))
        for side, expected in (("ot_a", 0), ("ot_h", 1)):
            event = dict(match_id="om_xi", team_id=side, event_type="Substitution", minute=67, second=30,
                         player_id=None, assist_player_id=None, player_on_id="op_11", event_id="734552",
                         player_off_id="op_0" if expected else "op_away")
            pq.write_table(pa.Table.from_pylist([event]), files["scratch_dir"] / "opta_events.parquet")
            for dry in (True, False):
                self.assertEqual(self._repair_lineup(files, dry_run=dry)["sub_on_event_flipped"], expected)
            self.assertEqual(self._starters(mid, home), ids[:11] if expected else ids)
            self.assertEqual(self.db.execute("""SELECT sub_on_minute FROM core.opta_lineup_details WHERE
                             season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids[-1])).fetchone(),
                             (67 if expected else None,))

    def test_lineup_repair_respects_quarantined_teams_starters_and_substitutes(self):
        _, home, mid, ids, files, rows = self._over11()
        rows.append(dict(rows[0], player_id="op_11", is_starter=False, formation_place=None,
                         position="Substitute", sub_on_minute=65, minutes_played=25))
        pq.write_table(pa.Table.from_pylist(rows), files["opta_lineups_path"])
        for kind, key, target in (("team", "ot_h", home), ("player", "op_0", ids[0]), ("player", "op_11", ids[-1])):
            self.db.execute("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
                               VALUES (%s,'opta',%s,%s,'club_name_birth',now())""", (kind, key, target))
            with self.subTest(key=key):
                for dry in (True, False):
                    self.assertEqual(self._repair_lineup(files, dry_run=dry)["rows_flipped"], 0)
                    self.assertEqual(self._starters(mid, home), ids)
            self.db.execute("DELETE FROM ops.provider_links WHERE provider='opta' AND provider_key=%s", (key,))
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 1)

    def test_placed_starters_need_clear_keys_before_demoting_an_extra(self):
        _, home, mid, ids, files, _ = self._over11(slots=True)
        self.db.execute("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
                           VALUES ('player','opta','op_0',%s,'club_name_birth',now())""", (ids[0],))
        for dry in (True, False):
            self.assertEqual(self._repair_lineup(files, dry_run=dry)["rows_flipped"], 0)
            self.assertEqual(self._starters(mid, home), ids)

    def test_pn98_case_b_surviving_pms_guard_and_phase3_advisory_lock(self):
        """PN-98: PN-87 Case B must demote (not delete) lineup_players when surviving PMS cannot be purged; repair_phase3_cleanup must respect vega_v2_panna_sync lock."""
        from vega.panna import reconcile

        _, home, mid, ids, files, _ = self._over11()
        self.db.execute("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played)
                           VALUES (2025,%s,%s,%s,15)""", (mid, home, ids[-1]))
        self.db.execute("UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='player_stats' AND match_id=%s", (mid,))
        self.assertEqual(self._repair_lineup(files)["rows_flipped"], 1)
        self.assertEqual(self.db.execute("""SELECT is_starter FROM core.lineup_players
                              WHERE season_id=2025 AND match_id=%s AND player_id=%s""", (mid, ids[-1])).fetchone(), (False,))

        # Verify repair_phase3_cleanup respects vega_v2_panna_sync advisory lock when held by another session
        with psycopg.connect(DSN, autocommit=True) as locker:
            self.assertTrue(locker.execute("SELECT pg_try_advisory_lock(hashtextextended('vega_v2_panna_sync', 0))").fetchone()[0])
            try:
                locked_out = reconcile.repair_phase3_cleanup(self.db, calc_conn=self.calc_db, dry_run=False, run_phantom_pms=False)
                self.assertEqual(locked_out.get("status"), "skipped_locked", f"PN-98: repair_phase3_cleanup must skip when vega_v2_panna_sync lock is held: {locked_out}")
            finally:
                locker.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync', 0))")

    def test_event_repair_releases_the_session_lock_even_when_cleanup_fails(self):
        from vega.panna import catalog, ingest, sync

        self._reset()
        asset = {"release_tag": "opta-latest", "name": "opta_events.parquet"}
        locks = "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND pid=pg_backend_pid()"
        before = self.db.execute(locks).fetchone()
        with tempfile.TemporaryDirectory() as root:
            tmp = _write_parquet(Path(root) / "download.tmp", {"match_id": []})
            with (patch.object(catalog, "discover_github_assets", return_value=[asset]),
                  patch.object(sync, "_materialize_ephemeral", return_value=(tmp, True, "", 0)),
                  patch.object(Path, "unlink", side_effect=PermissionError("read only"))):
                for dry in (True, False):
                    with self.assertRaisesRegex(PermissionError, "read only"):
                        ingest.repair_opta_events(self.db, scratch_dir=Path(root), dry_run=dry)
                    self.assertEqual(self.db.execute(locks).fetchone(), before)

    def test_shot_repair_retains_local_files_and_cleans_failed_downloads(self):
        from vega.panna import catalog, ingest, sync

        self._reset()
        asset = {"release_tag": "opta-latest", "name": "opta_shot_events.parquet"}
        with tempfile.TemporaryDirectory() as root, patch.object(catalog, "discover_github_assets", return_value=[asset]):
            for repair in (ingest.repair_shot_coords, ingest.repair_shot_situations):
                with self.subTest(repair.__name__):
                    local = _write_parquet(Path(root) / asset["name"], {"match_id": []})
                    with self.assertRaisesRegex(ValueError, "MISSING_REQUIRED_COLUMNS"):
                        repair(self.db, local, dry_run=True)
                    self.assertTrue(local.exists())
                    download = _write_parquet(Path(root) / "download.tmp", {"match_id": []})
                    with patch.object(sync, "_materialize_ephemeral", return_value=(download, True, "", 0)):
                        with self.assertRaisesRegex(ValueError, "MISSING_REQUIRED_COLUMNS"):
                            repair(self.db, scratch_dir=Path(root), dry_run=True)
                    self.assertFalse(download.exists())
                    self.assertTrue(local.exists())

    def test_r1_p0_p1_repair_opta_events_download_guards_schema_and_old_player_versions(self):
        """R1 P0/P1/P2: repair_opta_events without path uses catalog+sync (no .github_release), protects retired PitchAPI & archive matches, validates schema, marks provenance, bumps old assist player version."""
        from vega.panna import catalog as panna_catalog
        from vega.panna import ingest

        self._reset()
        cid, ed, th, ta, mid_opta = self._seed_comp_teams_match(omid="om_ok_r1")
        # 1) Retired PitchAPI match (no family_provenance, source='pitchapi', is_current=false pitchapi key) -> MUST be skipped!
        mid_ret_pitch = self.db.execute(
            """INSERT INTO core.matches(competition_season_id, season_id, home_team_id, away_team_id, match_date, status, source, home_score, away_score)
               VALUES (%s, 2025, %s, %s, %s, 'finished', 'pitchapi', 1, 0) RETURNING id""",
            (ed, th, ta, date(2025, 11, 11)),
        ).fetchone()[0]
        self.db.execute(
            "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match','opta','om_ret_pitch',%s,true), ('match','pitchapi','m_ret_pitch',%s,false)",
            (mid_ret_pitch, mid_ret_pitch),
        )
        # 2) Archive / open_matchday match linked to Opta key without PitchAPI key -> MUST be skipped!
        mid_arch = self.db.execute(
            """INSERT INTO core.matches(competition_season_id, season_id, home_team_id, away_team_id, match_date, status, source, home_score, away_score)
               VALUES (%s, 2025, %s, %s, %s, 'finished', 'open_matchday', 1, 0) RETURNING id""",
            (ed, th, ta, date(2025, 11, 12)),
        ).fetchone()[0]
        self.db.execute(
            "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match','opta','om_arch_r1',%s,true)",
            (mid_arch, ),
        )
        p1 = self._mk_player("Scorer R1", okey="op_sc_r1")
        p_assist = self._mk_player("Old Assist R1", okey="op_as_r1")
        # Seed legacy Opta goal with leaked assist_player_id on mid_opta AND existing PitchAPI/archive events on protected matches
        self.db.execute(
            """INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period, player_id, related_player_id, is_own_goal, is_penalty)
               VALUES
                 (2025, %s, %s, 1, 'goal', 15, 'first_half', %s, %s, false, false),
                 (2025, %s, %s, 1, 'goal', 20, 'first_half', %s, NULL, false, false),
                 (2025, %s, %s, 1, 'goal', 25, 'first_half', %s, NULL, false, false)""",
            (mid_opta, th, p1, p_assist, mid_ret_pitch, th, p1, mid_arch, th, p1),
        )
        with tempfile.TemporaryDirectory() as td:
            good_pq = _write_parquet(
                Path(td) / "opta_events.parquet",
                {
                    "match_id": ["om_ok_r1", "om_ret_pitch", "om_arch_r1"],
                    "team_id": ["ot_h", "ot_h", "ot_h"],
                    "event_id": ["e1", "e2", "e3"],
                    "event_type": ["goal", "goal", "goal"],
                    "minute": [15.0, 99.0, 88.0],
                    "second": [0.0, 0.0, 0.0],
                    "player_id": ["op_sc_r1", "op_sc_r1", "op_sc_r1"],
                    "player_off_id": [None, None, None],
                    "player_on_id": [None, None, None],
                },
            )
            # P0: calling repair_opta_events with opta_events_path=None MUST NOT import non-existent .github_release
            # AND must correctly unpack real _materialize_ephemeral's 4-tuple (local_p, should_delete, sha256, size)!
            fake_assets = [{"release_tag": "opta-latest", "name": "opta_events.parquet", "path": str(good_pq)}]
            with patch.object(panna_catalog, "discover_github_assets", return_value=fake_assets):
                res = ingest.repair_opta_events(self.db, None, dry_run=False)
            self.assertEqual(res["matches_repaired"], 1, res)
            self.assertGreaterEqual(res["skipped_non_opta"], 2, res)
            # Protected PitchAPI & archive matches kept their original minute (20, 25), NOT overwritten with 99/88!
            self.assertEqual(
                self.db.execute("SELECT minute FROM core.match_events WHERE season_id=2025 AND match_id=%s", (mid_ret_pitch,)).fetchone()[0],
                20,
            )
            self.assertEqual(
                self.db.execute("SELECT minute FROM core.match_events WHERE season_id=2025 AND match_id=%s", (mid_arch,)).fetchone()[0],
                25,
            )
            # Provenance recorded on repaired Opta match!
            self.assertEqual(
                self.db.execute("SELECT provider::text FROM ops.family_provenance WHERE match_id=%s AND family='events'", (mid_opta,)).fetchone(),
                ("opta",),
            )
            # Old assist player got its ops.resource_versions bumped!
            self.assertIsNotNone(
                self.db.execute("SELECT version FROM ops.resource_versions WHERE resource_kind='player' AND resource_id=%s", (p_assist,)).fetchone(),
                "PN-94 R1 P2: stripped old assist_player_id must get ops.resource_versions bumped",
            )
            # P1: missing required column (player_off_id) raises ValueError instead of silently wiping sub actors
            bad_pq = _write_parquet(
                Path(td) / "bad_events.parquet",
                {"match_id": ["om_ok_r1"], "team_id": ["ot_h"], "event_type": ["substitution"], "minute": [60.0], "second": [0.0], "player_id": [None]},
            )
            with self.assertRaises(ValueError):
                ingest.repair_opta_events(self.db, bad_pq, dry_run=True)

    def test_r1_p1_stub_merge_probable_lineups_cascade_and_unprivileged_incomplete(self):
        """R1 P1: merge_reep_zero_fact_stubs deletes parent agg.match_probable_lineups (no 10-man side, incl. replaces_player_id) and marks status='incomplete' when unprivileged."""
        from vega.panna import ownership

        self._reset()
        _, _ed, th, _ta, mid = self._seed_comp_teams_match(omid="om_mpl95")
        p_opta = self._mk_player("Prob Loser", okey="op_mpl_1", dob=date(1999, 1, 5), country="FRA")
        p_stub = self._mk_player("Prob Loser", pitch_key="p_mpl01", tm_key="tm_mpl01", dob=date(1999, 1, 5), country="FRA")
        p_mate = self._mk_player("Prob Mate", okey="op_mpl_2", dob=date(1999, 2, 5), country="FRA")
        # Seed probable lineup with p_mate replacing p_opta (`replaces_player_id = p_opta`)!
        self.calc_db.execute(
            """INSERT INTO agg.match_probable_lineups(match_id, season_id, team_id, side, method, computed_at, basis_lineups, basis_from, basis_to, formation)
               VALUES (%s, 2025, %s, 'home', 'probable-v1', now(), 5, %s, %s, '4-3-3')""",
            (mid, th, date(2025, 10, 1), date(2025, 11, 1)),
        )
        self.calc_db.execute(
            """INSERT INTO agg.match_probable_lineup_players(match_id, team_id, player_id, role, ord, share, replaces_player_id)
               VALUES (%s, %s, %s, 'starter', 1, 0.8, %s)""",
            (mid, th, p_mate, p_opta),
        )

        class FakeReepIndex:
            def resolve_1to1_detailed(self, et, src_prov, src_key, dst_prov):
                if et == "player" and src_prov == "opta" and src_key == "op_mpl_1" and dst_prov == "transfermarkt":
                    return ("reep_mpl", "tm_mpl01", None)
                return (None, None, "miss")

        res = ownership.merge_reep_zero_fact_stubs(self.db, reep_index=FakeReepIndex(), calc_conn=self.calc_db, dry_run=False)
        self.assertEqual(res["merged"], 1, res)
        self.assertEqual(
            self.calc_db.execute("SELECT count(*) FROM agg.match_probable_lineups WHERE match_id=%s AND team_id=%s", (mid, th)).fetchone()[0],
            0,
            "R1 P1: parent agg.match_probable_lineups must be cascade-deleted when loser is referenced via replaces_player_id or player_id",
        )
        # Unprivileged call (vega_collect role, no calc_conn) must return status='incomplete'!
        p_opta2 = self._mk_player("NoPriv Loser", okey="op_np_1", dob=date(1999, 3, 5), country="FRA")
        p_stub2 = self._mk_player("NoPriv Loser", pitch_key="p_np01", tm_key="tm_np01", dob=date(1999, 3, 5), country="FRA")

        class FakeReepIndex2:
            def resolve_1to1_detailed(self, et, src_prov, src_key, dst_prov):
                if et == "player" and src_prov == "opta" and src_key == "op_np_1" and dst_prov == "transfermarkt":
                    return ("reep_np", "tm_np01", None)
                return (None, None, "miss")

        with psycopg.connect(DSN, autocommit=True) as collect_conn:
            collect_conn.execute("SET ROLE vega_collect")
            res_np = ownership.merge_reep_zero_fact_stubs(collect_conn, reep_index=FakeReepIndex2(), calc_conn=None, dry_run=False)
        self.assertEqual(res_np["status"], "incomplete", f"R1 P1: unprivileged merge_reep_zero_fact_stubs must return incomplete: {res_np}")

    def test_r1_p1_lazy_calc_conn_not_opened_on_repair_duplicate_entities_dry_run(self):
        """R1 P1: repair_duplicate_entities(..., dry_run=True) must NOT eagerly activate _LazyCalcConn."""
        from vega.panna import __main__ as panna_main
        from vega.panna import reconcile

        self._reset()
        opened = []
        lazy = panna_main._LazyCalcConn("postgresql://fake/calc", connect_fn=lambda u, **k: opened.append(u))
        try:
            reconcile.repair_duplicate_entities(self.db, calc_conn=lazy, dry_run=True)
            self.assertIsNone(lazy._conn, "R1 P1: repair_duplicate_entities(dry_run=True) must NOT open _LazyCalcConn")
            self.assertEqual(opened, [])
        finally:
            lazy.close()


if __name__ == "__main__":
    unittest.main()
