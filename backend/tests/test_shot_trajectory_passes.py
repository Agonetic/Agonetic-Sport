"""The nightly pass on the shots' trajectories: the whole season once in 14 days, else the matches changed since.

Failure modes ST1 to ST7: docs/audits/2026-12-27/FAILURE_MODES_SHOT_TAGS.md.
"""

import os
import unittest
from unittest import mock

from template_base import fresh, is_disposable_local_dsn

DSN = os.getenv("VEGA_V2_AGG_TEST_DSN")
MATCHES = range(1, 7)
KEPT = "SELECT match_id, shot_no, curve_label, technique, is_deflected, agonetic_xgot FROM agg.shot_trajectories ORDER BY 1, 2"


@unittest.skipUnless(DSN, "requires a disposable PostgreSQL calculator database")
class ShotTrajectoryPasses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from vega.store import Store

        if not is_disposable_local_dsn(DSN, exact=("vega_v2_agg_test",)):
            raise RuntimeError("local disposable database required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)
        Store(cls.db).season("2025/2026")
        cls.db.execute("""INSERT INTO core.competitions(id, name) VALUES (1, 'League');
            INSERT INTO core.competition_seasons(id, competition_id, season_id) VALUES (1, 1, 2025);
            INSERT INTO core.teams(id, name) VALUES (1, 'East'), (2, 'West')""")

    def setUp(self):
        self.db.execute("""RESET ROLE; TRUNCATE core.match_actions; DELETE FROM agg.shot_trajectories; DELETE FROM core.matches;
            DELETE FROM ops.daily_steps; DELETE FROM ops.resource_versions""")
        self.db.execute("""INSERT INTO core.matches(id, season_id, competition_season_id, source, status, match_date, home_team_id, away_team_id, home_score, away_score)
                           SELECT i, 2025, 1, 'pitchapi', 'finished', date '2025-08-01' + i, 1, 2, 1, 0 FROM generate_series(1, 6) i;
                           INSERT INTO core.match_actions(event_id, match_id, ordinal, season_id, type_code, qualifiers)
                           SELECT m * 100 + o, m, o, 2025, CASE WHEN o % 2 = 0 THEN 15 ELSE 1 END, '{"20": null, "120": null}'
                           FROM generate_series(1, 6) m, generate_series(0, 9) o;
                           INSERT INTO core.shots(season_id, match_id, shot_no, provider_shot_key, x, y, goal_crossed_y, goal_crossed_z, outcome, body_part, situation)
                           SELECT 2025, m, n, (m * 100 + (n - 1) * 2)::text, 90, 30, 35, 1, 'saved', 'right_foot', 'regular_play'
                           FROM generate_series(1, 6) m, generate_series(1, 5) n""")
        self.old()

    def old(self):
        """Every change so far was made long before the next one."""
        self.db.execute("UPDATE core.matches SET updated_at = now() - interval '60 days'; DELETE FROM ops.resource_versions")

    def refresh(self, **options):
        """As the calculator's role, which must hold every right the pass needs."""
        from vega import postshot_xgot

        self.db.execute("SET ROLE vega_calc")
        try:
            return postshot_xgot.refresh_season_trajectories(self.db, 2025, **options)
        finally:
            self.db.execute("RESET ROLE")

    def turn(self, match):
        """The first shot of a match is now curved the other way; nothing dates the match."""
        self.db.execute("UPDATE core.match_actions SET qualifiers = '{\"121\": null}' WHERE match_id = %s AND ordinal = 0", (match,))

    def curve(self, match):
        return self.db.execute("SELECT curve_label FROM agg.shot_trajectories WHERE match_id = %s AND shot_no = 1", (match,)).fetchone()[0]

    def whole_at(self, ago=None):
        if ago:
            self.db.execute("UPDATE ops.daily_steps SET last_success_at = now() - %s::interval", (ago,))
        return self.db.execute("SELECT step, last_success_at FROM ops.daily_steps").fetchall()

    def test_ST1_the_first_pass_reads_the_season_and_the_next_one_nothing(self):
        self.assertEqual(self.refresh(), (30, 0))
        self.assertEqual([step for step, _at in self.whole_at()], ["shot trajectories postshot-xgot-v1 2025"])
        self.turn(1)
        self.assertEqual(self.refresh(), (0, 0))
        self.assertEqual(self.curve(1), "swerve_left")  # not read: nothing said that the match had changed

    def test_ST2_a_changed_match_is_read_whichever_way_it_was_dated(self):
        self.refresh()
        for match in (1, 2, 3):
            self.turn(match)
        self.db.execute("UPDATE core.matches SET updated_at = now() WHERE id = 1")
        # As a merge of two matches does (panna/reconcile.py): the version alone.
        self.db.execute("INSERT INTO ops.resource_versions(resource_kind, resource_id) VALUES ('match', 2)")
        self.assertEqual(self.refresh(), (2, 0))
        self.assertEqual([self.curve(match) for match in (1, 2, 3)], ["swerve_right", "swerve_right", "swerve_left"])

    def test_ST3_a_write_begun_before_the_whole_pass_and_committed_after_it(self):
        self.refresh()
        self.turn(4)
        self.db.execute("UPDATE core.matches SET updated_at = now() - interval '20 hours' WHERE id = 4")
        self.assertEqual(self.refresh(), (1, 0))

    def test_ST4_a_change_that_nothing_dated_waits_for_the_next_whole_pass(self):
        self.refresh()
        self.turn(5)
        ((_step, before),) = self.whole_at("13 days")
        self.assertEqual(self.refresh(), (0, 0))
        self.assertEqual(self.whole_at()[0][1], before)  # a short pass does not put the whole one off
        self.whole_at("15 days")
        self.assertEqual(self.refresh(), (1, 0))
        self.assertGreater(self.whole_at()[0][1], before)

    def test_another_shot_at_the_same_number_cannot_keep_a_goals_trajectory(self):
        self.db.execute("UPDATE core.shots SET outcome='goal' WHERE season_id=2025 AND shot_no=1")
        self.db.execute("UPDATE core.match_actions SET type_code=16 WHERE season_id=2025 AND ordinal=0")
        self.refresh()
        old = self.db.execute("""SELECT match_id, curve_label, agonetic_xgot FROM api.match_shots
                                 WHERE season_id=2025 AND shot_no=1 AND match_id IN (1,2)""").fetchall()
        self.assertEqual(len(old), 2)
        self.assertTrue(all(label == "swerve_left" and probability > 0 for _, label, probability in old))

        self.db.execute("""UPDATE core.shots SET provider_shot_key=(8100+match_id)::text, outcome='miss'
                           WHERE season_id=2025 AND match_id IN (1,2) AND shot_no=1""")
        self.db.execute("UPDATE core.matches SET updated_at=now() WHERE id=1")
        for mid in (1, 2):
            with self.subTest(match=mid):
                if mid == 2:
                    self.whole_at("15 days")
                counts = self.refresh()
                for view in ("match_shots", "match_shot_rows"):
                    row = self.db.execute(f"""SELECT id, curve_label, agonetic_xgot FROM api.{view}
                                              WHERE season_id=2025 AND match_id=%s AND shot_no=1""", (mid,)).fetchone()
                    self.assertEqual(row, (str(8100 + mid), None, None))
                self.assertEqual(counts, (0, 1))
                self.assertEqual(self.refresh(), (0, 0))

        # A later action for the new key supports a trajectory, but a
        # missed attempt still has no post-shot scoring probability.
        self.db.execute("""UPDATE core.match_actions SET event_id=8101, type_code=13, qualifiers='{"121": null}'
                           WHERE season_id=2025 AND match_id=1 AND ordinal=0""")
        self.assertEqual(self.refresh(), (1, 0))
        self.assertEqual(self.db.execute("""SELECT curve_label, agonetic_xgot FROM api.match_shots
                                            WHERE season_id=2025 AND match_id=1 AND shot_no=1""").fetchone(),
                         ("swerve_right", None))

    def test_a_missing_origin_cannot_turn_into_a_shot_from_the_penalty_spot(self):
        x = self.db.execute
        x("""UPDATE core.shots SET x=CASE WHEN shot_no=3 THEN 94 END,
                                   y=CASE WHEN shot_no>1 THEN 34 END
             WHERE season_id=2025 AND match_id=1 AND shot_no<=3""")
        self.refresh()
        read = """SELECT curve_label,agonetic_xgot FROM api.match_shot_rows
                  WHERE season_id=2025 AND match_id=1 AND shot_no<=3 ORDER BY shot_no"""
        first, second, known = x(read).fetchall()
        self.assertEqual((first, second), (("swerve_left", None),) * 2)
        self.assertGreater(known[1], 0)
        x("""UPDATE core.shots SET y=NULL WHERE season_id=2025 AND match_id=1 AND shot_no=3;
             UPDATE core.matches SET updated_at=now() WHERE id=1""")
        self.assertEqual(self.refresh(), (1, 0))
        self.assertEqual(x(read).fetchall(), [("swerve_left", None)] * 3)
        self.assertEqual(self.refresh(), (0, 0))

    def test_one_action_cannot_supply_a_curve_to_both_teams_or_break_a_tie(self):
        x = self.db.execute
        x("""UPDATE core.match_actions SET team_id=1,minute=12 WHERE season_id=2025 AND match_id=1 AND ordinal=0;
             UPDATE core.shots SET provider_shot_key='100',team_id=shot_no,minute=12+60*(shot_no-1)
             WHERE season_id=2025 AND match_id=1 AND shot_no<=2""")
        self.refresh()
        read = """SELECT curve_label,agonetic_xgot IS NOT NULL FROM api.match_shots
                  WHERE season_id=2025 AND match_id=1 AND shot_no<=2 ORDER BY shot_no"""
        self.assertEqual(x(read).fetchall(), [("swerve_left", True), (None, False)])
        x("""UPDATE core.shots SET minute=12, team_id=1 WHERE season_id=2025 AND match_id=1 AND shot_no=2;
             UPDATE core.matches SET updated_at=now() WHERE id=1""")
        self.assertEqual(self.refresh(), (0, 1))
        self.assertEqual(x(read).fetchall(), [(None, False)] * 2)
        x("""UPDATE core.shots SET provider_shot_key='102' WHERE season_id=2025 AND match_id=1 AND shot_no=2;
             INSERT INTO core.match_actions(season_id, match_id, ordinal, event_id, team_id, minute, type_code, qualifiers)
             VALUES (2025, 1, 10, 100, 1, 12, 15, '{"121": null}')""")
        self.assertEqual(self.refresh(), (1, 0))
        self.assertEqual(x(read).fetchall(), [(None, False), ("swerve_left", True)])
        self.assertEqual(self.refresh(), (0, 0))
        # A fresh season rebuild must publish exactly the same observations as the short passes.
        current = "SELECT to_jsonb(t)-'updated_at' FROM agg.shot_trajectories t"
        x("CREATE TEMP TABLE incremental AS " + current)
        x("DELETE FROM agg.shot_trajectories")
        self.whole_at("15 days")
        self.assertEqual(self.refresh(), (29, 0))
        self.assertEqual(x(f"""(TABLE incremental EXCEPT ALL {current})
                               UNION ALL ({current} EXCEPT ALL TABLE incremental)""").fetchall(), [])

    def test_a_reused_action_key_cannot_override_observed_shot_details(self):
        x = self.db.execute
        x("""INSERT INTO core.players(id,name) VALUES(39,'Home');
             UPDATE core.shots SET team_id=1, player_id=39, minute=12, second=21, period='first_half'
             WHERE season_id=2025 AND shot_no=1;
             UPDATE core.match_actions SET team_id=2 WHERE season_id=2025 AND ordinal=0 AND match_id=1;
             UPDATE core.match_actions SET player_id=40 WHERE season_id=2025 AND ordinal=0 AND match_id=2;
             UPDATE core.match_actions SET minute=13 WHERE season_id=2025 AND ordinal=0 AND match_id=3;
             UPDATE core.match_actions SET second=22 WHERE season_id=2025 AND ordinal=0 AND match_id=4;
             UPDATE core.match_actions SET period_code=2 WHERE season_id=2025 AND ordinal=0 AND match_id=5;
             UPDATE core.match_actions SET type_code=13 WHERE season_id=2025 AND ordinal=0 AND match_id=6""")
        self.assertEqual(self.refresh(), (24, 0))
        self.assertEqual(x("SELECT DISTINCT shot_no FROM agg.shot_trajectories ORDER BY 1").fetchall(),
                         [(2,), (3,), (4,), (5,)])

    def test_measurements_survive_withdrawn_qualifiers(self):
        self.refresh()
        self.db.execute("""UPDATE agg.shot_trajectories SET swerve_signed_m=1.5, source=CASE shot_no
                               WHEN 1 THEN 'video_tracking' WHEN 2 THEN 'vlm_hybrid' ELSE source END
                           WHERE season_id=2025 AND match_id=1 AND shot_no<=3""")
        self.db.execute("""UPDATE core.match_actions SET qualifiers=NULL
                           WHERE season_id=2025 AND match_id=1 AND ordinal IN (0,2,4)""")
        self.db.execute("UPDATE core.matches SET updated_at=now() WHERE id=1")
        stamps = "SELECT shot_no, xmin::text, updated_at FROM agg.shot_trajectories WHERE season_id=2025 AND match_id=1 ORDER BY 1"
        self.assertEqual(self.refresh(), (1, 0))
        before = self.db.execute(stamps).fetchall()
        self.assertEqual(self.refresh(), (0, 0))
        self.assertEqual(self.db.execute(stamps).fetchall(), before)
        self.assertEqual(self.db.execute("""SELECT source, swerve_signed_m, curve_label, agonetic_xgot IS NULL
                                            FROM agg.shot_trajectories WHERE season_id=2025 AND match_id=1 AND shot_no<=3
                                            ORDER BY shot_no""").fetchall(),
                         [("video_tracking", 1.5, "swerve_left", False), ("vlm_hybrid", 1.5, "swerve_left", False),
                          ("opta_qualifiers", 1.5, None, True)])

    def test_both_refresh_plans_read_only_the_requested_season(self):
        from vega import postshot_xgot as model

        for query, options in ((model.REFRESH_SEASON_TRAJECTORIES_SQL, {}),
                               (model.REFRESH_MATCHES_TRAJECTORIES_SQL, {"matches": [1]})):
            with self.subTest(options=options):
                plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query,
                                       {**model.sql_params_for_season(2025), **options}).fetchone()[0][0]["Plan"]
                stack, scanned = [plan], set()
                while stack:
                    node = stack.pop()
                    self.assertEqual(node["Temp Written Blocks"], 0)
                    relation = node.get("Relation Name", "")
                    if relation.startswith(("match_actions_", "shots_")):
                        self.assertTrue(relation.endswith("2025"), relation)
                        scanned.add(relation.split("_")[0])
                        self.assertLessEqual(node["Actual Rows"], 10 * (1 if options else len(MATCHES)))
                    stack.extend(node.get("Plans", []))
                self.assertEqual(scanned, {"match", "shots"})

    def test_ST5_a_shot_that_is_gone_goes_at_the_next_pass(self):
        self.refresh()
        self.db.execute("DELETE FROM core.shots WHERE match_id = 6 AND shot_no = 5")
        self.old()
        self.assertEqual(self.refresh(), (0, 1))

    def test_ST6_other_coefficients_read_the_season_and_leave_no_date(self):
        from vega.postshot_xgot import FROZEN_COEFFICIENTS_V1

        self.assertEqual(self.refresh(coefficients={**FROZEN_COEFFICIENTS_V1, "intercept": 0.5}), (30, 0))
        self.assertEqual(self.whole_at(), [])
        self.assertEqual(self.refresh(), (30, 0))  # the model's own values are back

    def test_a_standard_pass_restores_every_shot_after_a_study_then_resumes_incremental_work(self):
        from vega.postshot_xgot import FROZEN_COEFFICIENTS_V1, MODEL_VERSION

        self.assertEqual(self.refresh(), (30, 0))
        original = self.db.execute(KEPT).fetchall()
        study = {**FROZEN_COEFFICIENTS_V1, "intercept": 0.5}
        self.assertEqual(self.refresh(coefficients=study), (30, 0))
        self.assertNotEqual(original, self.db.execute(KEPT).fetchall())
        with self.subTest("study is not labelled as the published model"):
            self.assertEqual(self.db.execute("SELECT count(*) FROM agg.shot_trajectories WHERE model_version = %s",
                                             (MODEL_VERSION,)).fetchone()[0], 0)
        with self.subTest("prior season marker invalidated"):
            self.assertEqual(self.whole_at(), [])
        self.assertEqual(self.refresh(), (30, 0))
        self.assertEqual(original, self.db.execute(KEPT).fetchall())
        self.turn(1)
        self.assertEqual(self.refresh(), (0, 0))

    def test_failed_study_keeps_both_the_standard_predictions_and_the_marker(self):
        import psycopg
        from vega.postshot_xgot import FROZEN_COEFFICIENTS_V1

        self.refresh()
        before = self.whole_at(), self.db.execute(KEPT).fetchall()
        with mock.patch("vega.postshot_xgot.PRUNE_SEASON_ORPHAN_TRAJECTORIES_SQL", "SELECT 1 / 0, %(sid)s::integer"), self.assertRaises(psycopg.Error):
            self.refresh(coefficients={**FROZEN_COEFFICIENTS_V1, "intercept": 0.5})
        self.assertEqual((self.whole_at(), self.db.execute(KEPT).fetchall()), before)

    def test_ST7_a_pass_that_fails_leaves_no_date(self):
        import psycopg

        with mock.patch("vega.postshot_xgot.PRUNE_SEASON_ORPHAN_TRAJECTORIES_SQL", "SELECT 1 / 0, %(sid)s::integer"), self.assertRaises(psycopg.Error):
            self.refresh()
        self.assertEqual(self.whole_at(), [])
        self.assertEqual(self.db.execute(KEPT).fetchall(), [])
        self.assertEqual(self.refresh(), (30, 0))


if __name__ == "__main__":
    unittest.main()
