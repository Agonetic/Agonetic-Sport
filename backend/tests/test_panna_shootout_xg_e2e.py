"""Rebuild only missing in-game probabilities, under the two deployed roles."""

import json
import os
import subprocess
import sys

from test_panna_halves_e2e import A, DSN, H, GOAL, SAVED, OptaFilesCase
from test_panna_kick_periods_e2e import series


class RestoreScores(OptaFilesCase):
    def command(self, *args, status="ok"):
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   V2_CALC_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_calc")
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-shootout-xg", *args],
                                capture_output=True, text=True, timeout=30, env=env)
        self.assertNotIn(DSN, result.stderr + result.stdout)
        self.assertEqual(result.returncode, 0 if status == "ok" else 1, result.stderr[-275:])
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["status"], status, receipt)
        return receipt

    def seed(self):
        from vega import xg
        x = self.db.execute
        fixtures = []
        rows = []
        for i, key in enumerate(("cup", "published", "no-decision", "retired", "only-kicks")):
            mid = self.match(key, days=30+i, home_penalty_score=4, away_penalty_score=1,
                             home_score_90=0, away_score_90=0, home_score_et=1, away_score_et=1)
            fixtures.append(mid)
            if key != "only-kicks":
                rows.extend([(key, 1, 100, 0, H, "h1", GOAL), (key, 2, 112, 3, A, "a1", GOAL, "Penalty"),
                             (key, 3, 117, 12, H, "h2", SAVED)])
            rows.extend(series(key, 120))
        self.sync(shots=rows)
        x("""UPDATE core.shots SET period=CASE WHEN minute>=120 THEN 'penalties'::core.period
             ELSE 'extra_time'::core.period END WHERE season_id=2026""")
        x("UPDATE core.shots SET x=0,y=0 WHERE provider_shot_key='3'")
        x("UPDATE core.matches SET home_penalty_score=NULL,away_penalty_score=NULL WHERE id=%s", (fixtures[2],))
        x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=%s", (fixtures[3],))
        model = x(f"""INSERT INTO agg.xg_models(version,shots,goals,penalty,{','.join(xg.TERMS)})
                      VALUES (%s,50000,5000,0.75,{','.join('0' for _ in xg.TERMS)}) RETURNING id""",
                  (xg.MODEL_VERSION,)).fetchone()[0]
        x("""INSERT INTO agg.shot_xg SELECT season_id,match_id,shot_no,0.25,%s,shot_version
             FROM core.shots WHERE season_id=2026 AND match_id=%s AND shot_no=1""", (model, fixtures[1]))
        return fixtures, model

    def data(self):
        return [self.db.execute("SELECT xmin::text,* FROM " + table + " ORDER BY " + order).fetchall()
                for table, order in (("core.matches","id"), ("core.shots","match_id,shot_no"),
                                     ("agg.xg_models","id"), ("agg.shot_xg","match_id,shot_no"),
                                     ("ops.resource_versions","resource_kind,resource_id"))]

    def test_only_empty_decided_fixtures_are_filled_and_published_once(self):
        fixtures, model = self.seed()
        mid, other = fixtures[:2]
        before = self.data()
        preview = self.command("--dry-run")
        self.assertEqual((preview["shots"], preview["matches"], preview["updated"]), (2,1,0))
        self.assertEqual(self.data(), before)
        args = ["--at-most", "2", "--plan-sha256", preview["plan"]]
        self.command("--at-most","1", *args[2:], status="too_many")
        self.command("--at-most","2", status="invalid_scope")
        self.command("--dry-run","--force", status="invalid_scope")
        self.assertEqual(self.data(), before)
        self.assertEqual(self.command(*args)["updated"], 2)
        x = self.db.execute
        self.assertEqual(x("""SELECT match_id,id,vega_xg FROM api.match_shot_rows
                             WHERE season_id=2026 AND vega_xg IS NOT NULL ORDER BY match_id,id""").fetchall(),
                         [(mid,"1",0.5),(mid,"2",0.75),(other,"1",0.25)])
        self.assertEqual(x("SELECT DISTINCT model_id FROM agg.shot_xg").fetchall(), [(model,)])
        after = self.data()
        self.assertEqual(after[:3], before[:3])
        self.assertIn(before[3][0], after[3])
        self.assertEqual([r[2] for r in after[4] if r not in before[4]], [mid])
        self.command(*args, status="changed")
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.assertEqual(self.data(), after)

    def test_drift_pending_and_unpublished_models_fail_closed(self):
        fixtures, model = self.seed()
        mid = fixtures[0]
        x = self.db.execute
        preview = self.command("--dry-run")
        args = ["--at-most", "2", "--plan-sha256", preview["plan"]]
        x("UPDATE agg.xg_models SET penalty=0.8 WHERE id=%s", (model,))
        self.command(*args, status="changed")
        x("UPDATE agg.xg_models SET penalty=0.75 WHERE id=%s", (model,))
        x("UPDATE core.shots SET period='penalties' WHERE season_id=2026 AND match_id=%s AND provider_shot_key='1'", (mid,))
        self.command(*args, status="changed")
        x("""INSERT INTO ops.panna_sync_state(release_tag, asset_name, status, checkpoint)
             VALUES ('_shots_agg_pending','another','pending','{}')""")
        self.command("--dry-run", status="pending_calculations")
        x("DELETE FROM ops.panna_sync_state WHERE asset_name='another'")
        x("UPDATE agg.xg_models SET version='old' WHERE id=%s", (model,))
        self.command("--dry-run", status="model_unavailable")
        self.assertEqual(x("SELECT count(*) FROM agg.shot_xg").fetchone()[0], 1)

    def test_a_missing_model_lock_or_match_read_grant_is_reported_before_publication(self):
        self.seed()
        preview = self.command("--dry-run")
        before = self.data()
        for grant in ("UPDATE ON agg.xg_models", "SELECT ON core.matches", "UPDATE ON ops.resource_versions"):
            with self.subTest(grant=grant):
                self.db.execute(f"REVOKE {grant} FROM vega_calc")
                try:
                    self.command("--at-most","2","--plan-sha256",preview["plan"], status="calculation_access_required")
                    self.assertEqual(self.data(),before)
                finally:
                    self.db.execute(f"GRANT {grant} TO vega_calc")

    def test_a_reused_key_or_a_changed_kick_invalidates_an_equally_sized_preview(self):
        fixtures, _ = self.seed()
        mid = fixtures[0]
        x = self.db.execute
        for key in ("1","101"):
            with self.subTest(key=key):
                preview = self.command("--dry-run")
                self.assertEqual(preview["shots"], 2)
                self.assertEqual(x("""UPDATE core.shots SET provider_shot_key=provider_shot_key||'99'
                                      WHERE season_id=2026 AND match_id=%s AND provider_shot_key=%s""",
                                   (mid,key)).rowcount,1)
                before = self.data()
                self.command("--at-most","2","--plan-sha256", preview["plan"], status="changed")
                self.assertEqual(self.data(),before)

    def test_candidate_probe_stays_on_requested_keys_without_spill(self):
        fixtures, _ = self.seed()
        from vega.panna import shootout_xg

        model = shootout_xg.xg._latest(self.db)
        args = dict(season=2026, matches=fixtures[:2], model=model[0], penalty=model[2],
                    **dict(zip(shootout_xg.xg.TERMS, model[3:])))
        statement = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + shootout_xg.CANDIDATES
        plan = self.db.execute(statement, args).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Actual Rows"], 2)
        nodes, seen = [plan], set()
        while nodes:
            node = nodes.pop()
            nodes.extend(node.get("Plans", []))
            self.assertEqual(node.get("Temp Written Blocks", 0), 0)
            table = node.get("Relation Name", "")
            if table.startswith("shots_"):
                seen.add(table)
                self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 20)
        self.assertEqual(seen, {"shots_s2026"})
