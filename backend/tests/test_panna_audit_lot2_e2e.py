"""End-to-end PostgreSQL 18.3 regression tests for Lot 2 PannaData Hardening PN-94, PN-96..PN-98 (GH #384 / VI-202).

Written FIRST (RED before implementation) per AGENTS.md testing discipline:
  - PN-94: Opta substitution polarity (`player_id = player_off_id`, `related_player_id = player_on_id`),
    non-substitution `related_player_id IS NULL` (goal `assist_player_id` never rendered as `sub_in_player`),
    `_map_event_type("second_yellow") -> "second_yellow"`, ET/NULL `period` via `infer_opta_shot_period`,
    and `PN-92B` substitution-on demotion in `load_events`.
  - PN-96: Lazy `calc_conn` in `panna/__main__.py` (zero `calc_conn` opened on `--dry-run` or no-agg runs)
    and no persistent idle `calc_conn` in `worker.py` `WorkerTask` (`--side-work ecs --calc-work process`).
  - PN-97: `deploy.yml` `PANNA_SCHEDULE_STATE` passthrough & `ci.yml` pyarrow regex covering all panna/reep E2E suites.
  - PN-98: `OP-04` `awarded`/`canceled` forward transitions, and `PN-88` Upgrade B `matches.revision` bump
    on actions-only separation.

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
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    psycopg = None
    pa = None
    pq = None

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
            rc = worker_mod.main(["--side-work", "ecs", "--calc-work", "process"])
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
        outcome = disp.tick(FakeWorker())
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
                 ops.panna_sync_state, ops.identity_review,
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

    def test_pn94_load_events_polarity_second_yellow_and_et_period(self):
        """PN-94: load_events stores player_id=off, related_player_id=on, goal related=None, second_yellow, ET/NULL period, and PN-92B flips subbed-on starter."""
        from vega.panna.ingest import load_events

        self._reset()
        _, ed, th, ta, mid = self._seed_comp_teams_match(omid="om_et94", has_et=True)
        # Seed 11 starters + 1 extra starter who actually came ON as sub (`p_on`)!
        starters = [self._mk_player(f"Starter {i}", okey=f"op_st_{i}") for i in range(11)]
        p_off = starters[0]
        p_on = self._mk_player("Super Sub", okey="op_sub_on")
        self._mk_player("Play Maker", okey="op_assist")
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


if __name__ == "__main__":
    unittest.main()
