"""An identity review must not erase the timing of the same provider attempt."""

from collections import defaultdict
from datetime import date
import json
import os
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq

from test_panna_halves_e2e import A, DSN, GOAL, H, MISS, SAVED, OptaFilesCase, raw_file, shots_file


class ShotClocks(OptaFilesCase):
    def cup(self):
        self.mid = self.match("cup", score=(0, 0), home_score_et=0, away_score_et=0, home_score_90=0, away_score_90=0)
        self.attempts = [("cup", 101, 47, 19, H, "h1", MISS), ("cup", 102, 60, 21, H, "h1", MISS),
                         ("cup", 103, 93, 14, H, "h1", SAVED), ("cup", 104, 50, 23, A, "a1", MISS)]
        self.source = shots_file(self.dir / "opta_shot_events.parquet", self.attempts)
        self.raw = [(key, ev, kind, phase, minute, tick, team, player)
                    for (key, ev, minute, tick, team, player, kind), phase in zip(self.attempts, (1, 2, 3, 2))]
        self.sync(shots=self.attempts, raw=self.raw)
        self.x = self.db.execute
        self.expected = ["first_half", "second_half", "extra_time", "second_half"]
        self.assertEqual(self.phases(), self.expected)

    def phases(self):
        return [v for v, in self.x("""SELECT period::text FROM core.shots WHERE season_id=2026 AND match_id=%s
                                     ORDER BY provider_shot_key""", (self.mid,))]

    def hold(self):
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason,status)
                  VALUES ('player','opta','h1','N',%s,'inconsistent','ignored')""", ([self.player["h1"]],))

    def publish(self, rows):
        from vega.panna import action_publications, halves, ingest

        path = raw_file(self.dir / "events_Ligue_1.parquet", rows)
        table = pq.read_table(path)
        # Match the shot file's actual coordinates. The generic fixture uses the centre of the field.
        pq.write_table(table.set_column(table.schema.get_field_index("x"), "x", pa.array([90.0] * len(rows))), path)
        selected, observed = action_publications.inspect(self.db, path, path.name, recent_days=None, started=None)
        loaded = defaultdict(halves.RawHalves)
        ingest.load_match_actions(self.db, path, selected=selected, halves=loaded)
        result = halves.settle_opta_halves(self.db, loaded)
        action_publications.remember(self.db, path.name, observed)
        return result

    def missing(self):
        self.x("""UPDATE core.match_actions SET player_id=NULL,source_player_key='h1',x=90
                  WHERE season_id=2026 AND match_id=%s AND player_id=%s""", (self.mid, self.player["h1"]))
        self.x("""UPDATE core.shots SET period=NULL,second=NULL
                  WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('101','103')""", (self.mid,))

    def command(self, *args, status="ok"):
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   V2_CALC_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_calc")
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        call = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-shot-clocks",
                               "--opta-shot-events", str(self.source), *args],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, call.stdout + call.stderr)
        self.assertEqual(call.returncode, 0 if status == "ok" else 1,
                         call.stderr.partition("invalid choice:")[2][:85] or call.stderr[-285:])
        response = json.loads(call.stdout)
        self.assertEqual(response["status"], status, response)
        return response

    def test_an_action_only_refresh_can_withhold_the_player_and_keep_the_clock(self):
        self.cup()
        self.hold()
        self.assertEqual(self.publish(self.raw)["unknown_shots"], 0)
        self.assertEqual(self.phases(), self.expected)
        self.assertEqual(self.x("""SELECT count(*) FROM core.match_actions WHERE season_id=2026 AND match_id=%s
                                   AND player_id IS NULL AND source_player_key='h1'""", (self.mid,)).fetchone()[0], 3)
        corrected = [(*self.raw[0][:3], 2, *self.raw[0][4:]), *self.raw[1:]]
        self.publish(corrected)
        self.assertEqual(self.phases(), ["second_half", *self.expected[1:]])

    def test_the_shot_import_and_both_ownership_and_clock_replays_use_the_same_source(self):
        from vega.panna import ingest, ownership

        self.cup()
        self.hold()
        self.missing()
        ingest.load_shot_events(self.db, self.source)
        self.assertEqual(self.phases(), self.expected)
        ownership._replay_opta_match_facts_from_parquets(
            self.db, [(2026, self.mid, "cup")], replay_actions=False, replay_events=False,
            replay_shots=True, allow_remote=False, opta_shot_events_path=self.source, scratch_dir=self.dir)
        self.assertEqual(self.phases(), self.expected)

    def test_repair_rechecks_both_files_limits_and_revision_without_assigning_anyone(self):
        self.cup()
        self.hold()
        self.missing()
        self.x("""UPDATE core.shots SET player_id=NULL WHERE season_id=2026 AND match_id=%s
                  AND provider_shot_key='103'""", (self.mid,))
        self.x("""UPDATE core.match_actions SET team_id=NULL,source_team_key=%s WHERE season_id=2026
                  AND match_id=%s AND event_id=101""", (H, self.mid))
        before = self.phases()
        self.x("""CREATE TEMP TABLE saved AS SELECT * FROM core.shots WHERE season_id=2026 AND match_id=%s""", (self.mid,))
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["shots"], plan["periods"]), (1, 2, {"first_half": 1, "extra_time": 1}))
        self.assertEqual(self.phases(), before)
        digest = ["--plan-sha256", plan["plan"]]
        self.command("--at-most", "1", *digest, status="too_many")
        self.command("--at-most", "2", "--plan-sha256", "0" * 64, status="changed")
        self.x("UPDATE core.match_actions SET second=28 WHERE season_id=2026 AND match_id=%s AND event_id=101", (self.mid,))
        self.command("--at-most", "2", *digest, status="changed")
        self.assertEqual(self.phases(), before)
        self.x("UPDATE core.match_actions SET second=19 WHERE season_id=2026 AND match_id=%s AND event_id=101", (self.mid,))
        self.assertEqual(self.command("--at-most", "2", *digest)["updated"], 2)
        self.assertEqual(self.phases(), self.expected)
        old = "SELECT to_jsonb(s)-'updated_at'-'period' FROM saved s"
        new = "SELECT to_jsonb(s)-'updated_at'-'period' FROM core.shots s WHERE season_id=2026 AND match_id=%s"
        for a, b in ((old, new), (new, old)):
            self.assertEqual(self.x(f"({a}) EXCEPT ALL ({b})", (self.mid,)).fetchall(), [])
        revision = self.x("SELECT revision FROM core.matches WHERE id=%s", (self.mid,)).fetchone()
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.assertEqual(self.x("SELECT revision FROM core.matches WHERE id=%s", (self.mid,)).fetchone(), revision)

    def test_withheld_local_links_never_authorize_a_new_identity_or_a_different_club(self):
        self.cup()
        self.missing()
        self.x("""UPDATE core.shots SET team_id=NULL,player_id=NULL
                  WHERE season_id=2026 AND match_id=%s AND provider_shot_key='101'""", (self.mid,))
        self.x("""UPDATE core.match_actions SET team_id=NULL,source_team_key=%s
                  WHERE season_id=2026 AND match_id=%s AND event_id=101""", (H, self.mid))
        plan = self.command("--dry-run")
        self.assertEqual(plan["shots"], 2)
        self.x("UPDATE core.match_actions SET source_team_key=%s WHERE season_id=2026 AND event_id=101", (A,))
        self.assertEqual(self.command("--dry-run")["shots"], 1)
        self.x("UPDATE core.match_actions SET source_team_key=%s WHERE season_id=2026 AND event_id=101", (H,))
        self.x("UPDATE core.shots SET reported_player_key='a1' WHERE season_id=2026 AND provider_shot_key='101'")
        self.assertEqual(self.command("--dry-run")["shots"], 1)
        self.x("UPDATE core.shots SET reported_player_key=NULL WHERE season_id=2026 AND provider_shot_key='101'")
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                  VALUES ('match','opta','cup','N',%s,'duplicate')""", ([self.mid],))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.x("DELETE FROM ops.identity_review WHERE entity_type='match' AND provider_key='cup'")
        self.assertEqual(self.command("--at-most", "2", "--plan-sha256", plan["plan"])["updated"], 2)
        self.assertEqual(self.x("""SELECT team_id,player_id,reported_player_key,second FROM core.shots
                                   WHERE season_id=2026 AND match_id=%s AND provider_shot_key='101'""",
                                (self.mid,)).fetchone(), (None, None, None, None))

    def test_a_withheld_shot_club_keeps_its_clock_when_the_action_still_has_the_club(self):
        from vega.panna import ingest

        self.cup()
        self.x("""UPDATE core.shots SET team_id=NULL,second=NULL
                  WHERE season_id=2026 AND match_id=%s AND team_id=%s""", (self.mid, self.team[H]))
        self.x("UPDATE core.match_actions SET x=90 WHERE season_id=2026 AND match_id=%s", (self.mid,))
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason,status)
                  VALUES ('team','opta',%s,'N',%s,'inconsistent','ignored')""", (H, [self.team[H]]))
        self.x("SET vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
        self.assertNotIn(H, ingest._opta_team_map(self.db))
        ingest.load_shot_events(self.db, self.source)
        self.assertEqual(self.x("""SELECT count(*) FROM core.shots WHERE season_id=2026 AND match_id=%s
                                 AND team_id IS NULL""", (self.mid,)).fetchone()[0], 3)
        with self.subTest("file refresh"):
            self.assertEqual(self.phases(), self.expected)
        self.x("RESET vega.native_identity_batch")
        self.x("""UPDATE core.shots SET period=CASE WHEN provider_shot_key='101' THEN 'first_half'::core.period
                   ELSE 'extra_time'::core.period END WHERE season_id=2026 AND match_id=%s
                   AND provider_shot_key IN ('101','103')""", (self.mid,))
        self.publish(self.raw)
        with self.subTest("action refresh"):
            self.assertEqual(self.phases(), self.expected)
        self.x("SET vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
        self.x("""INSERT INTO ops.identity_baseline_keys(entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                  VALUES ('team','opta',%s,%s,true,true,false)""", (H, self.team[A]))
        ingest.load_shot_events(self.db, self.source)
        self.assertIsNone(self.phases()[0], "the player alone cannot override a changed team key")

    def test_one_missing_clock_does_not_read_an_entire_season_of_fixture_revisions(self):
        from vega.panna import missing_shot_periods as prior, shot_clocks

        self.cup()
        self.missing()
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,home_team_id,away_team_id,status,
                         home_score,away_score,source)
                  SELECT %s+i,2026,%s,%s,%s,'finished',1,1,'opta' FROM generate_series(1,2700) i""",
               (self.mid, self.ed, self.team[H], self.team[A]))
        self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,provider_shot_key,minute,second,outcome,period)
                  SELECT 2026,%s+i,%s,j,(10000+j)::text,j,1,'miss','first_half'
                  FROM generate_series(1,2700) i CROSS JOIN generate_series(1,28) j""", (self.mid, self.team[H]))
        self.x("ANALYZE core.matches")
        self.x("ANALYZE core.shots_s2026")
        self.assertEqual(self.command("--dry-run", "--season", "2026")["shots"], 2)
        params = (2026, [self.mid])
        before = prior.SHOTS_SQL.replace("second, period", "second, period::text")
        after = ("SELECT match_id,shot_no,provider_shot_key,team_id,player_id,minute,outcome,x,y,second,period "
                 "FROM (" + shot_clocks.SHOTS_SQL + ") scoped")
        for a, b in ((before, after), (after, before)):
            self.assertEqual(self.x(f"({a}) EXCEPT ALL ({b})", params + params).fetchall(), [])
        plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + shot_clocks.SHOTS_SQL, params).fetchone()[0][0]
        nodes = [plan["Plan"]]
        seen = set()
        while nodes:
            node = nodes.pop()
            nodes.extend(node.get("Plans", []))
            self.assertEqual(node.get("Temp Written Blocks", 0), 0)
            table = node.get("Relation Name", "")
            if node["Actual Loops"] and (table == "matches" or table.startswith("shots_")):
                seen.add(table)
                self.assertLess(node["Actual Loops"] * (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)), 100)
        self.assertEqual(seen, {"matches", "shots_s2026"})

    def test_an_extra_time_penalty_on_the_field_is_not_part_of_the_decision(self):
        self.cup()
        self.missing()
        self.attempts[2] = (*self.attempts[2], "Penalty")
        self.x("""UPDATE core.shots SET situation='penalty' WHERE season_id=2026 AND match_id=%s
                  AND provider_shot_key='103'""", (self.mid,))
        self.hold()
        self.publish(self.raw)
        from vega.panna import ingest
        ingest.load_shot_events(self.db, shots_file(self.source, self.attempts))
        self.assertEqual(self.phases(), self.expected)

    def test_an_active_player_key_that_moved_since_the_seal_cannot_attest_a_legacy_shot(self):
        self.cup()
        self.missing()
        self.x("""INSERT INTO ops.identity_baseline_keys(entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                  VALUES ('player','opta','h1',%s,true,true,false)""", (self.player["a1"],))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.x("UPDATE ops.identity_baseline_keys SET entity_id=%s WHERE provider_key='h1'", (self.player["h1"],))
        self.assertEqual(self.command("--dry-run")["shots"], 2)

    def test_a_scorer_review_alone_or_a_contradictory_action_cannot_supply_a_clock(self):
        from test_panna_shot_names_e2e import ReportedShotNames

        self.x = self.db.execute
        sinclair, club = "2m27tjy1o1v3xz13y7lt3pmok", "7dzfjinlt32jdfda6jn4marhc"
        nariman, other = "f1xlev7y78kmmgaz2qxmjlb10", "5dkh5y35m9cmbvrs8qi6poewa"
        mid = self.match(sinclair, score=(3, 1), match_date=date(2023, 10, 17))
        opponent = self.x("INSERT INTO core.teams(name, country_code) VALUES ('Other','FRA') RETURNING id").fetchone()[0]
        second = self.match(nariman, score=(1, 4), match_date=date(2023, 4, 25), home_team_id=opponent)
        self.x("UPDATE core.provider_ids SET provider_key=%s WHERE entity_type='team' AND entity_id=%s",
               (club, self.team[H]))
        self.key("team", other, opponent)
        rows = [(sinclair, 2605057159, 94, 0, club, None, GOAL, ""),
                (nariman, 2539176411, 77, 0, other, None, GOAL, "")]
        self.source = ReportedShotNames.file(self, rows, blank_position=True)
        for game, side, (_, key, minute, *_) in zip((mid, second), (self.team[H], opponent), rows):
            self.x("""INSERT INTO ops.family_provenance(match_id,family,provider)
                      VALUES (%s,'shots','opta') ON CONFLICT DO NOTHING""", (game,))
            self.x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,provider_shot_key,minute,
                          outcome,situation,is_blocked,is_own_goal)
                      VALUES (2026,%s,1,%s,%s,%s,'goal','regular_play',false,false)""",
                   (game, side, str(key), minute))
            self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,type_code,
                          period_code,minute,second,x,y) VALUES(2026,%s,1,%s,%s,16,2,%s,0,0,0)""",
                   (game, key, side, minute))
        with self.subTest("neither a name nor a conflicting phase is evidence"):
            self.assertEqual(self.command("--dry-run")["periods"], {})
        self.x("UPDATE core.match_actions SET period_code=3 WHERE season_id=2026 AND match_id=%s", (mid,))
        self.assertEqual(self.command("--dry-run")["periods"], {"extra_time": 1})
        for substitution in ("second=5", "minute=95", "x=20"):
            with self.subTest(substitution=substitution):
                self.x(f"UPDATE core.match_actions SET {substitution} WHERE season_id=2026 AND match_id=%s", (mid,))
                self.assertEqual(self.command("--dry-run")["periods"], {})
            self.x("UPDATE core.match_actions SET second=0,minute=94,x=0 WHERE season_id=2026 AND match_id=%s", (mid,))

    def test_disputed_inputs_and_kicks_stay_out_of_a_clock_only_repair(self):
        self.cup()
        self.missing()
        for change in ("source_player_key='a1'", "team_id=NULL,source_team_key='other'", "minute=51",
                       "second=45", "second=NULL", "x=4", "type_code=14", "period_code=5", "period_code=10",
                       "period_code=3", "period_code=4"):
            with self.subTest(change=change):
                self.x(f"UPDATE core.match_actions SET {change} WHERE season_id=2026 AND match_id=%s AND event_id=101", (self.mid,))
                self.assertEqual(self.command("--dry-run")["periods"], {"extra_time": 1})
                self.x("""UPDATE core.match_actions SET source_player_key='h1',team_id=%s,source_team_key=NULL,minute=47,
                          second=19,x=90,type_code=13,period_code=1 WHERE season_id=2026 AND match_id=%s AND event_id=101""",
                       (self.team[H], self.mid))
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,type_code)
                  VALUES(2026,%s,999,101,17)""", (self.mid,))
        self.assertEqual(self.command("--dry-run")["periods"], {"extra_time": 1})
        shots_file(self.source, [*self.attempts, self.attempts[2]])
        self.assertEqual(self.command("--dry-run")["shots"], 0)
