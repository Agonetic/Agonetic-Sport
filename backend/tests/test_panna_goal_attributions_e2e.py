"""Exercise the operator and the public views. Two identical clocks or surnames are never a decision.

No inferred links, no mutation of original events, no application if the score, provenance, period,
ownership or report changed. Replay must be a no-op. Unrelated cards and seasons remain untouched.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn


DSN = os.getenv("VEGA_V2_SOURCES_TEST_DSN")
ROOT = Path(__file__).resolve().parents[1]
LAGO = "ba0unfmc067922evykkfrut5g"
EJIKE = "bgy5os106vd85o91q4qs43sb8"
OMRI = "6khv8876ihwy551be5372ubys"
FRANCA = "bnu1cr06qtywwavrkvkosjdas"
ZARZIS = "6zabn41l3bcm4l5dx82rjvgus"


@unittest.skipUnless(DSN, "local test database")
class GoalAttributions(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError("local test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.x("INSERT INTO core.seasons(id,label) VALUES (2026,'2026/2027'),(2027,'2027/2028') ON CONFLICT DO NOTHING")
        for year in (2026, 2027):
            self.x("SELECT core.ensure_season_partitions(%s)", (year,))

    def link(self, kind, key, ident):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES (%s,'opta',%s,%s)""", (kind, key, ident))
        return ident

    def seed(self, key=LAGO):
        self.key = key
        day, clubs, final, half, goals = {
            LAGO: ("09-19", ("8m135k5lrfhwtx9dxxxf56cq", "1xbvyokv7i6retzwi0gyp5zx0"), (1, 1), (0, 0), [
                (1, 95, "C. Lago", "9qss96d865ohcn9dtw7w43dg"), (1, 96, "H. Minasyan", "7notfbojvxu09xfpyjk2fe4no")]),
            EJIKE: ("10-24", ("5xry5ba4p6an2karmgh1ma3yc", "6vx5338870hj9h2pek3c44phd"), (0, 1), (0, 0), [
                (None, 86, "P. Ejike", "bjtr35t49epv2yed1uavi4vf8")]),
            OMRI: ("10-10", ("9h6b0x2q2pon2kcm65pjz73ry", "1owjf2cxeccbbsfcus5g9nsqr"), (1, 0), (1, 0), [
                (0, 30, "M. Omri", "bnpdikngtsfjkcgi3pfdelpg4"), (0, 30, "M. Omri", "b1ba2youltc8il80sorzf5xxw")]),
            ZARZIS: ("12-22", ("3s830ae09zdviu2cnqxixflq1", "25ts9gzqoq19m95udz7hjz1d7"), (3, 0), (2, 0), [
                (0, 8, "Y. Belaïli", "dfdq5f5mrzq9zaj1mrfhk5905"), (0, 46, None, None),
                (0, 77, "A. Alilet", "6h2ook9hxtzchc47twwn4ipnu")]),
            FRANCA: ("11-30", ("1xbvyokv7i6retzwi0gyp5zx0", "e3c3aotjsfoewbuow17vqm0kq"), (0, 4), (0, 2), [
                (1, 44, "Sandro Lima", "7v3gbz56454fadpqntuay5l91"), (1, 47, "Sandro Lima", "7v3gbz56454fadpqntuay5l91"),
                (1, 50, "Zidane Banjaqui", "6l3qxy394ay9e61daa1j6h42x"), (1, 88, None, None)]),
        }[key]
        code = "Tunisian_Ligue_1" if key in (OMRI, ZARZIS) else "Armenian_Premier"
        cid = self.link("competition", code, self.x(
            "INSERT INTO core.competitions(name,kind) VALUES ('Test','league') RETURNING id").fetchone()[0])
        self.ed = self.x("""INSERT INTO core.competition_seasons(competition_id, season_id)
                            VALUES (%s,2026) RETURNING id""", (cid,)).fetchone()[0]
        self.ids = []
        for club in clubs:
            team = self.link("team", club, self.x("INSERT INTO core.teams(name) VALUES(%s) RETURNING id", (club,)).fetchone()[0])
            self.ids.append(team)
            self.x("INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)", (team, self.ed))
        self.mid = self.link("match", key, self.x("""
            INSERT INTO core.matches(competition_season_id,season_id,match_date,status,source,home_team_id,away_team_id,
                home_score_ht,away_score_ht,home_score,away_score)
            VALUES(%s,2026,%s,'finished','opta',%s,%s,%s,%s,%s,%s) RETURNING id""",
            (self.ed, "2026-" + day, *self.ids, *half, *final)).fetchone()[0])
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES(%s,'events','opta')", (self.mid,))
        self.x("""INSERT INTO core.match_coverage(season_id,match_id,events) VALUES(2026,%s,'ok')
                  ON CONFLICT(season_id,match_id) DO UPDATE SET events='ok'""", (self.mid,))
        players = {}
        for i, (side, minute, name, player) in enumerate(goals):
            if player and player not in players:
                players[player] = self.link("player", player, self.x(
                    "INSERT INTO core.players(name) VALUES (%s) RETURNING id", (name,)).fetchone()[0])
            stoppage = (key, minute) in ((FRANCA, 47), (ZARZIS, 46))
            phase = "first_half" if minute <= 45 or stoppage else "second_half"
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,minute,period,event_type,
                         player_id,is_own_goal,is_penalty) VALUES(2026,%s,%s,%s,%s,%s,'goal',%s,false,false)""",
                   (self.mid, 2*i+1, self.ids[side] if side is not None else None, minute, phase, players.get(player)))
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,minute,period,event_type)
                  VALUES(2026,%s,0,%s,14,'first_half','yellow_card')""", (self.mid, self.ids[0]))

    def run_report(self, *args, status="ok", year=2026):
        env = dict(os.environ, V2_DATABASE_URL=DSN+"?options=-c%20role%3Dvega_collect")
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        res = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "restore-goal-attributions", "--season",
                              str(year), "--provider-key", self.key, *args], cwd=ROOT, env=env, text=True,
                             capture_output=True, timeout=30)
        self.assertNotIn(DSN, res.stdout + res.stderr)
        self.assertEqual(res.returncode, 0 if status == "ok" else 1, res.stderr[-360:] or res.stdout[-240:])
        result = json.loads(res.stdout)
        self.assertEqual(result["status"], status, result)
        return result

    def original(self):
        return self.x("""SELECT xmin::text,to_jsonb(e) FROM core.match_events e
                         WHERE season_id=2026 AND match_id=%s ORDER BY seq""", (self.mid,)).fetchall()

    def views(self):
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            out = []
            for view, key, fields in [
                ("match_event_rows", "match_id", "seq,minute,team_id,player_name,player_id,is_own_goal,event_type"),
                ("match_goals", "match_id", "seq,scorer,player_id,team_id,is_own_goal"),
                ("match_inplay_events", "match_key", "seq,side"),
            ]:
                out.append(self.x(f"SELECT {fields} FROM api.{view} WHERE season_id=2026 AND {key}=%s ORDER BY seq",
                                  (self.mid,)).fetchall())
            return out

    def publish(self, key):
        self.seed(key)
        raw, old = self.original(), self.views()
        preview = self.run_report("--dry-run")
        self.assertEqual((preview["matches"], preview["updated"]), (1, 0))
        self.assertEqual(self.views(), old)
        args = ("--at-most", "1", "--plan-sha256", preview["plan_sha256"])
        self.assertEqual(self.run_report(*args)["updated"], 1)
        self.assertEqual(self.original(), raw)
        after = self.views()
        self.assertEqual(after[0][0], old[0][0])
        stamp = self.x("SELECT version,updated_at,xmin::text FROM ops.resource_versions WHERE resource_kind='match' AND resource_id=%s",
                       (self.mid,)).fetchone()
        self.assertTrue(stamp)
        none = self.run_report("--dry-run")
        self.assertEqual(none["matches"], 0)
        self.assertEqual(self.run_report("--at-most", "1", "--plan-sha256", none["plan_sha256"])["updated"], 0)
        self.assertEqual(self.x("SELECT version,updated_at,xmin::text FROM ops.resource_versions WHERE resource_kind='match' AND resource_id=%s",
                                (self.mid,)).fetchone(), stamp)
        return after

    def test_credit_an_own_goal_without_swapping_the_player(self):
        events, goals, live = self.publish(LAGO)
        self.assertEqual([x[1] for x in live], ["home", "away"])
        self.assertEqual([x[3:] for x in goals], [(self.ids[0], True), (self.ids[1], False)])
        self.assertEqual([(x[3], x[5]) for x in events[1:]], [("C. Lago", True), ("H. Minasyan", False)])
        self.assertTrue(events[1][4])

    def test_confirm_side_with_missing_team(self):
        events, goals, live = self.publish(EJIKE)
        self.assertEqual(goals[0][3], self.ids[1])
        self.assertEqual(live, [(1, "away")])
        self.assertTrue(events[1][2])

    def test_same_scorer_label_two_keys_one_public_goal_restore_on_change(self):
        events, goals, live = self.publish(OMRI)
        self.assertEqual(len(events), 2)
        self.assertEqual(len(goals), 1)
        self.assertEqual(goals[0][1:3], ("M. Omri", None))
        self.assertEqual(events[1][3:5], ("M. Omri", None))
        self.assertEqual(len(live), 1)
        self.x("UPDATE core.matches SET home_score=2,home_score_ht=2 WHERE id=%s", (self.mid,))
        self.assertEqual(len(self.views()[1]), 2)
        self.run_report("--dry-run", status="conflict")

    def test_reported_name_never_claims_an_identity_and_disappears_on_changed_goal_list(self):
        events, goals, _ = self.publish(FRANCA)
        self.assertEqual(events[-1][3:5], ("França", None))
        self.assertEqual(goals[-1][1:3], ("França", None))
        self.x("UPDATE core.match_events SET minute=43 WHERE season_id=2026 AND match_id=%s AND seq=1", (self.mid,))
        self.assertIsNone(self.views()[0][-1][3])

    def test_stale_preview_and_partial_feed_cannot_publish(self):
        self.seed()
        p = self.run_report("--dry-run")
        self.run_report("--dry-run", year=2027, status="invalid_scope")
        self.run_report("--at-most", "1", "--plan-sha256", "0"*64, status="plan_changed")
        self.x("UPDATE ops.family_provenance SET provider='pitchapi' WHERE match_id=%s", (self.mid,))
        self.run_report("--at-most", "1", "--plan-sha256", p["plan_sha256"], status="conflict")
        self.assertEqual(self.views()[2], [(1, "away"), (3, "away")])

    def test_unrelated_same_minute_cannot_be_collapsed(self):
        self.seed(OMRI)
        self.x("UPDATE core.match_events SET period='second_half' WHERE season_id=2026 AND match_id=%s AND seq=3", (self.mid,))
        self.run_report("--dry-run", status="conflict")
        self.assertEqual(len(self.views()[1]), 2)

    def test_review_ends_on_team_or_authority_change_and_never_grants_new_link(self):
        self.publish(EJIKE)
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND entity_id=%s", (self.ids[1],))
        self.assertIsNone(self.views()[0][-1][2])
        self.run_report("--dry-run", status="conflict")

    def test_new_shot_evidence_ends_a_previous_scorer_decision(self):
        self.publish(OMRI)
        self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,minute,period,outcome)
                  VALUES (2026,%s,%s,1,30,'first_half','goal')""", (self.mid, self.ids[0]))
        self.run_report("--dry-run", status="conflict")
        self.assertEqual(len(self.views()[1]), 2)

    def test_merged_fixture_can_no_longer_rely_on_the_old_evidence(self):
        self.publish(LAGO)
        self.x("INSERT INTO core.match_redirects(old_match_id,match_id) VALUES (5002,%s)", (self.mid,))
        self.run_report("--dry-run", status="conflict")
        self.assertEqual(self.views()[2], [(1, "away"), (3, "away")])

    def test_league_key_is_part_of_the_public_proof(self):
        self.publish(EJIKE)
        self.x("""UPDATE core.provider_ids SET is_current=false
                  WHERE entity_type='competition' AND provider='opta' AND provider_key='Armenian_Premier'""")
        self.run_report("--dry-run", status="conflict")
        self.assertIsNone(self.views()[0][-1][2])
        self.assertIsNone(self.views()[1][0][3])
        self.assertIsNone(self.views()[2][0][1])

    def test_one_withdrawn_scorer_key_restores_the_original_pair(self):
        self.publish(OMRI)
        self.x("""UPDATE core.provider_ids SET is_current=false
                  WHERE entity_type='player' AND provider='opta' AND provider_key='b1ba2youltc8il80sorzf5xxw'""")
        self.run_report("--dry-run", status="conflict")
        events, goals, live = self.views()
        self.assertEqual((len(events), len(goals), len(live)), (3, 2, 2))
        self.assertTrue(all(row[2] for row in goals))

    def test_scorer_merged_since_the_review_cancels_the_repeated_entry_decision(self):
        _, goals, _ = self.publish(OMRI)
        self.assertEqual(len(goals), 1)
        ids = [row[1]["player_id"] for row in self.original()[1:]]
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", tuple(ids))
        self.assertEqual(len(self.views()[1]), 2)
        self.run_report("--dry-run", status="conflict")

    def test_regulation_penalty_belongs_to_the_reported_goal_only(self):
        events, _, live = self.publish(ZARZIS)
        self.assertEqual(events[2][3:5], ("R. Chikhaoui", None))
        self.assertEqual(live, [(1, "home"), (3, "home"), (5, "home")])
        for view in ("match_goals", "match_event_rows"):
            with self.db.transaction():
                self.x("SET LOCAL ROLE vega_read")
                flags = self.x(f"""SELECT seq,is_penalty FROM api.{view}
                                     WHERE season_id=2026 AND match_id=%s AND seq>0 ORDER BY seq""",
                               (self.mid,)).fetchall()
                self.assertEqual(flags, [(1, True), (3, False), (5, False)])
        self.x("UPDATE core.match_events SET is_penalty=true WHERE season_id=2026 AND match_id=%s AND seq=3", (self.mid,))
        self.assertIsNone(self.views()[0][2][3])
        self.run_report("--dry-run", status="conflict")

    def test_untouched_events_keep_values_and_partition_pruning(self):
        self.publish(LAGO)
        other = self.x("""INSERT INTO core.matches(competition_season_id,season_id,match_date,status,source,
                          home_team_id,away_team_id,home_score,away_score)
                          VALUES (%s,2026,'2026-09-26','finished','opta',%s,%s,1,1) RETURNING id""",
                       (self.ed, *self.ids)).fetchone()[0]
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,minute,period,event_type)
                  SELECT 2026,%s,n,%s,10,'first_half','yellow_card' FROM generate_series(1,12000) n""",
               (other, self.ids[0]))
        for src, dst in (("core.match_events", "core.published_match_events"),):
            fields = """season_id,match_id,seq,team_id,minute,minute_added,period,event_type,player_id,
                        player_name,related_player_id,is_own_goal,is_penalty,score_home,score_away"""
            old, new = [f"SELECT {fields} FROM {table} WHERE season_id=2026 AND match_id=%s"
                        for table in (src, dst)]
            self.assertEqual(self.x(f"({old} EXCEPT ALL {new}) UNION ALL ({new} EXCEPT ALL {old})",
                                    (other,)*4).fetchall(), [])
        self.x("ANALYZE core.match_events")
        for view, key in [("match_event_rows", "match_id"), ("match_goals", "match_id"), ("match_inplay_events", "match_key")]:
            with self.db.transaction():
                self.x("SET LOCAL ROLE vega_read")
                plan = self.x(f"""EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
                    SELECT * FROM api.{view} WHERE season_id=%s::smallint AND {key}=%s""",
                              (2026, self.mid)).fetchone()[0][0]["Plan"]
                self.assertEqual(plan["Temp Written Blocks"], 0)
                pending = [plan]
                found = False
                while pending:
                    node = pending.pop()
                    pending.extend(node.get("Plans", []))
                    if "match_events" not in node.get("Relation Name", "") or not node["Actual Loops"]:
                        continue
                    found = True
                    self.assertIn("2026", node["Relation Name"])
                    self.assertLess(node["Actual Rows"] + node.get("Rows Removed by Filter", 0), 30)
                self.assertTrue(found)
