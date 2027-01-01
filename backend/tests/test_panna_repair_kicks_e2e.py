"""Verify the bounded correction from the provider's shot sheet through the API views."""

import json
import os
import subprocess
import sys

from test_panna_halves_e2e import A, DSN, H, GOAL, SAVED, OptaFilesCase, shots_file
from test_panna_kick_periods_e2e import conversion_match, conversions, series


class RepairKicks(OptaFilesCase):
    def test_missing_block_information_does_not_exclude_a_whole_legacy_decision(self):
        import pyarrow.parquet as pq

        mid = self.seed()
        path = self.dir / "opta_shot_events.parquet"
        baseline = self.command("--dry-run")
        self.assertEqual(baseline["shots"], 3)
        pq.write_table(pq.read_table(path).drop(["is_blocked"]), path)
        previous = self.state()
        absent = self.command("--dry-run")
        self.assertEqual(self.state(), previous)
        self.assertEqual(absent["moves"], baseline["moves"])
        change = "UPDATE core.shots SET is_blocked=%s WHERE season_id=2026 AND match_id=%s AND provider_shot_key='104'"
        self.db.execute(change, (None, mid))
        unknown = self.command("--dry-run")
        self.assertEqual(unknown["moves"], baseline["moves"])
        self.assertNotEqual(absent["plan"], unknown["plan"])
        self.db.execute(change, (True, mid))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.apply(unknown, status="changed")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM core.shots WHERE is_blocked").fetchone()[0], 1)

    def held_actions(self, *withheld, extra=False):
        mid = self.seed(extra=extra)
        # The equaliser and the second kick are at 91:45. Only the latter
        # has a raw period-five action with a withheld local player link.
        for i, (_, key, minute, second, side, actor, kind, *_) in enumerate(self.file, 1):
            held = key in withheld
            self.db.execute("""INSERT INTO core.match_actions(season_id, match_id, ordinal,
                event_id, team_id, player_id, source_player_key, minute, second, type_code, period_code, x, y)
                VALUES (2026,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,90,50)""",
                (mid, i, key, self.team[side], None if held else self.player[actor], actor if held else None,
                 minute, second, kind, 5 if key >= 100 else 4 if extra else 2))
        return mid

    def test_a_legacy_save_and_conversion_need_both_raw_sources_not_a_new_player_link(self):
        mid = self.held_actions(102, 104)
        self.db.execute("""UPDATE core.shots SET player_id=NULL, reported_player_key=NULL,
                           period='second_half', second=NULL
                           WHERE season_id=2026 AND match_id=%s AND provider_shot_key='102'""", (mid,))
        self.db.execute("""UPDATE core.shots SET period='penalties' WHERE season_id=2026
                           AND match_id=%s AND provider_shot_key IN ('107')""", (mid,))
        old = self.state()
        plan = self.command("--dry-run")
        self.assertEqual(self.state(), old)
        self.assertEqual(plan["moves"], [["5", "penalties", "second_half"], ["102", "second_half", "penalties"],
                                         ["104", "second_half", "penalties"]])
        for change in ("source_player_key=NULL", "source_player_key='a3'", "type_code=14",
                       "second=9", "x=0", "y=NULL", "team_id=NULL", "period_code=2"):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                from vega.panna.kick_periods import repair
                self.db.execute("UPDATE core.match_actions SET " + change + " WHERE event_id=104")
                self.assertEqual(repair(self.db, path=self.dir / "opta_shot_events.parquet", dry_run=True)["shots"], 0)
        self.db.execute("""UPDATE core.shots SET reported_player_key='wrong' WHERE season_id=2026
                           AND match_id=%s AND provider_shot_key='102'""", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.db.execute("""UPDATE core.shots SET reported_player_key=NULL WHERE season_id=2026
                           AND match_id=%s AND provider_shot_key='102'""", (mid,))
        self.db.execute("""INSERT INTO core.match_actions(season_id, match_id, ordinal,
            event_id, team_id, source_player_key, minute, second, type_code, period_code, x, y)
            SELECT season_id, match_id, 98, event_id, team_id, source_player_key, minute, second, 1, 5, x, y
            FROM core.match_actions WHERE season_id=2026 AND match_id=%s AND event_id=104""", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.db.execute("DELETE FROM core.match_actions WHERE season_id=2026 AND match_id=%s AND ordinal=98", (mid,))
        current = self.command("--dry-run")
        self.assertEqual(current["moves"], plan["moves"])
        self.assertEqual(self.apply(current)["updated"], 3)
        self.assertEqual(self.db.execute("""SELECT player_id, reported_player_key,period::text FROM core.shots
                  WHERE season_id=2026 AND match_id=%s AND provider_shot_key='102'""", (mid,)).fetchall(),
                         [(None, None, "penalties")])
        # A later replay may only have the stored action sheet. It must not
        # demote this verified attempt or backfill a name or key.
        self.rebuild()
        self.assertEqual(self.db.execute("""SELECT player_id,reported_player_key,period::text,second FROM core.shots
                  WHERE season_id=2026 AND match_id=%s AND provider_shot_key='102'""", (mid,)).fetchone(),
                         (None, None, "penalties", None))
        self.assertEqual(self.rebuild()["shots"], 0)

    def test_a_shot_refresh_keeps_the_held_action_clock_even_if_attempts_arrive_backwards(self):
        mid = self.held_actions(102, 104)
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.db.execute("UPDATE core.shots SET period='second_half' WHERE season_id=2026 AND match_id=%s", (mid,))
        self.publish_scores()
        for order in (self.file[::-1], self.file):
            self.sync(shots=order)
            self.assertEqual({key: attempt[1] for key, attempt in self.shots(mid).items()},
                             {4: "second_half", 5: "second_half", **dict.fromkeys(range(101,108), "penalties")})
            self.assertEqual(self.db.execute("""SELECT event_id,player_id FROM core.match_actions WHERE season_id=2026
               AND match_id=%s AND event_id IN (102,104) ORDER BY event_id""", (mid,)).fetchall(), [(102,None),(104,None)])
            self.assertEqual(self.db.execute("""SELECT id,vega_xg FROM api.match_shot_rows
                WHERE season_id=2026 AND match_id=%s AND vega_xg IS NOT NULL ORDER BY id""", (mid,)).fetchall(),
                [("4", 0.5), ("5", 0.75)])

    def publish_scores(self):
        from vega import xg
        x = self.db.execute
        model = x(f"""INSERT INTO agg.xg_models(version,shots,goals,penalty,{','.join(xg.TERMS)})
                      VALUES (%s,100,10,0.75,{','.join('0' for _ in xg.TERMS)}) RETURNING id""",
                  (xg.MODEL_VERSION,)).fetchone()[0]
        x("INSERT INTO agg.shot_xg SELECT season_id,match_id,shot_no,0.5,%s,shot_version FROM core.shots", (model,))
        return model

    def test_a_period_repair_with_unpublished_calculations_never_claims_completion(self):
        from vega import xg
        mid = self.held_actions(102, 104)
        model = self.publish_scores()
        x = self.db.execute
        x("UPDATE agg.xg_models SET version='other_version' WHERE id=%s", (model,))
        plan = self.command("--dry-run")
        self.assertEqual(self.apply(plan, status="incomplete")["updated"], 3)
        self.assertEqual(self.command("--dry-run", status="pending_calculations")["shots"], 0)
        self.rebuild(status="pending_calculations")
        x("UPDATE agg.xg_models SET version=%s WHERE id=%s", (xg.MODEL_VERSION,model))
        # A normal sync must recover the interrupted publication before
        # the repair reports the already corrected period as complete.
        self.sync(shots=self.file)
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.assertEqual(x("SELECT xg FROM agg.shot_xg WHERE season_id=2026 AND match_id=%s ORDER BY shot_no",
                           (mid,)).fetchall(), [(0.5,), (0.75,)])

    def rebuild(self, status="ok"):
        from test_panna_halves_e2e import CARD, raw_file

        raw = raw_file(self.dir / "events_Ligue_1.parquet", [("other", 99, CARD, 2, 70, 0, H, "h1")])
        cmd = [sys.executable, "-m", "vega.panna", "--mode", "repair-opta-halves", "--opta-actions", str(raw)]
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   V2_CALC_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_calc")
        now = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(now.returncode, 0 if status == "ok" else 1)
        out = json.loads(now.stdout)
        self.assertEqual(out["status"], status)
        return out

    def test_the_period_rebuild_checks_stored_raw_takers_when_no_shot_file_is_present(self):
        mid = self.held_actions(102, 104)
        self.db.execute("""UPDATE core.shots SET period='second_half'
                           WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('102','104')""", (mid,))
        # Neither the source player nor the corrected clock is to be linked or copied into the shot.
        self.db.execute("""UPDATE core.shots SET player_id=NULL, reported_player_key='a2'
                           WHERE season_id=2026 AND match_id=%s AND provider_shot_key='104'""", (mid,))
        for repeat in range(2):
            now = self.rebuild()
            self.assertEqual({k: v[1] for k, v in self.shots(mid).items()},
                             {4: "second_half", 5: "second_half", **dict.fromkeys(range(101,108), "penalties")})
            self.assertEqual(self.db.execute("""SELECT player_id,reported_player_key,second FROM core.shots
              WHERE season_id=2026 AND match_id=%s AND provider_shot_key='104'""", (mid,)).fetchone(),
                             (None, "a2", None))
            if repeat:
                self.assertEqual(now["shots"], 0)

    def test_a_period_five_goal_can_be_timed_without_resolving_its_player(self):
        mid = self.held_actions(102)
        self.db.execute("""UPDATE core.shots SET period=CASE WHEN provider_shot_key='102'
                           THEN 'second_half'::core.period ELSE 'penalties' END
                           WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('102','104','107')""", (mid,))
        self.db.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
                           VALUES ('player','opta','a1','N','AMBIGUOUS',ARRAY[%s]::int[])""", (self.player["a1"],))
        old = self.state()
        frozen = self.unchanged_fields(mid)
        preview = self.command("--dry-run")
        self.assertEqual(preview["moves"], [["5", "penalties", "second_half"], ["102", "second_half", "penalties"]])
        self.assertEqual(self.state(), old)
        for change in ("source_player_key=NULL", "source_player_key='a2'", "second=46", "x=31",
                       "period_code=3", "team_id=NULL", "type_code=15"):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                from vega.panna.kick_periods import repair
                self.db.execute("UPDATE core.match_actions SET " + change + " WHERE event_id=102")
                self.assertEqual(repair(self.db, path=self.dir / "opta_shot_events.parquet", dry_run=True)["shots"], 0)
        self.assertEqual(self.apply(preview)["updated"], 2)
        self.assertEqual(self.unchanged_fields(mid), frozen)
        self.assertEqual(self.shots(mid)[5][1], "second_half")
        self.assertEqual(self.shots(mid)[102][1], "penalties")
        self.assertEqual(self.db.execute("SELECT player_id,source_player_key FROM core.match_actions WHERE event_id=102").fetchone(),
                         (None, "a1"))
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_a_minute_only_file_and_an_event_clock_require_the_same_scorers_and_one_convention(self):
        owner = "clock"
        mid = self.match(owner, days=8, score=(2, 2), home_score_90=2, away_score_90=2, home_score_et=2,
                         away_score_et=2, home_penalty_score=6, away_penalty_score=7)
        game = [(2636726491, 64, 6, A, "a1"), (2636726541, 76, 42, A, "a2"),
                (2636726379, 88, 23, H, "h1"), (2636726453, 91, 41, H, "h2")]
        kicks = [2636726739, 2636726951, 2636727021, 2636727105, 2636728283, 2636728397, 2636728473,
                 2636728557, 2636728647, 2636728695, 2636728761, 2636728841, 2636728945]
        file = [(owner, key, m+1, 0, t, actor, GOAL) for key, m, _, t, actor in game]
        file.extend((owner, k, 121+i, 0, (A, H)[i%2], ("a1", "h2", "a2", "h1", "a3", "h3")[i%6], GOAL, "Penalty")
                    for i, k in enumerate(kicks))
        raw = [(owner, k, GOAL, 5 if k in kicks else 2, m, s, t, actor) for _, k, m, s, t, actor, *_ in file]
        self.sync(shots=file, raw=raw, events=[(owner, "goal", m, s, t, p, None) for _, m, s, t, p in game])
        self.replace(file)
        self.db.execute("""UPDATE core.shots SET period='extra_time' WHERE season_id=2026 AND match_id=%s
                           AND provider_shot_key='2636728397'""", (mid,))
        plan = self.command("--dry-run")
        self.assertEqual(plan["moves"], [["2636728397", "extra_time", "penalties"]])
        for sql in [
            "UPDATE core.match_events SET minute=65 WHERE minute=64",
            "UPDATE core.match_events SET player_id=NULL WHERE minute=64",
            "UPDATE core.match_events SET player_id=(SELECT max(id) FROM core.players) WHERE minute=64",
            "UPDATE core.match_actions SET player_id=NULL WHERE event_id=2636728397",
        ]:
            with self.subTest(sql=sql), self.db.transaction(force_rollback=True):
                from vega.panna.kick_periods import repair

                self.assertEqual(self.db.execute(sql).rowcount, 1)
                result = repair(self.db, path=self.dir / "opta_shot_events.parquet", dry_run=True)
                self.assertEqual(result["shots"], 0)
        self.db.execute("""UPDATE core.match_actions SET source_player_key='h3',player_id=NULL,x=90,y=50
                           WHERE event_id=2636728397""")
        unlinked = self.command("--dry-run")
        self.assertEqual(unlinked["moves"], plan["moves"])
        self.assertNotEqual(unlinked["plan"], plan["plan"])
        self.apply(plan, status="changed")
        plan = unlinked
        self.assertEqual(self.apply(plan)["updated"], 1)
        self.assertEqual(self.shots(mid)[2636726453][1], "second_half")

    def test_repair_only_conversions_with_a_matching_raw_action_and_independent_game_goals(self):
        files, keys, matches = [], [], []
        for case in ("cup-a", "cup-b", "cup-c"):
            mid = conversion_match(self, case)
            _, _, shots, raw = conversions(case)
            files.extend(shots)
            keys.extend(str(k) for _, k, *_ in raw)
            matches.append(mid)
        self.replace(files)
        self.db.execute("""UPDATE core.shots SET period=CASE WHEN match_id=%s THEN 'extra_time'::core.period
            ELSE 'second_half' END, second=NULL WHERE season_id=2026 AND minute>=121""", (matches[-1],))
        before = self.state()
        observations = [self.unchanged_fields(mid) for mid in matches]
        def scorecards():
            return self.db.execute("""SELECT to_jsonb(m) - 'revision' - 'updated_at', revision
                FROM core.matches m ORDER BY id""").fetchall()
        published = scorecards()
        plan = self.command("--dry-run")
        self.assertEqual(self.state(), before)
        self.assertEqual((plan["matches"], plan["shots"], plan["periods"]), (3, 19, {"penalties": 19}))
        self.assertCountEqual([k for k, _, _ in plan["moves"]], keys)
        self.assertEqual(self.apply(plan, limit=19)["updated"], 19)
        self.assertEqual(self.state()[2:4], before[2:4])
        self.assertEqual(scorecards(), [(card, version + 1) for card, version in published])
        self.assertEqual([self.unchanged_fields(mid) for mid in matches], observations)
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_missing_or_conflicting_proof_keeps_the_whole_conversions_sheet_out_of_the_plan(self):
        mid = conversion_match(self, "cup-a")
        self.replace(conversions("cup-a")[2])
        self.db.execute("""UPDATE core.shots SET period='second_half'
                           WHERE season_id=2026 AND match_id=%s AND minute>=121""", (mid,))
        plan = self.command("--dry-run")
        self.assertEqual(plan["shots"], 7)
        for sql in [
            "UPDATE core.matches SET away_penalty_score=5",
            "UPDATE core.matches SET home_score_90=0",
            "UPDATE core.matches SET away_score_90=NULL",
            "UPDATE core.matches SET source='pitchapi'",
            "UPDATE core.matches SET status='awarded'",
            "UPDATE core.matches SET computed_shootout=ARRAY[3,4]::smallint[]",
            "UPDATE core.matches SET home_penalty_score=NULL,away_penalty_score=NULL",
            "UPDATE core.match_actions SET period_code=2 WHERE event_id=2670660737",
            "UPDATE core.match_actions SET second=1 WHERE event_id=2670660737",
            "UPDATE core.match_actions SET type_code=13 WHERE event_id=2670660737",
            "UPDATE core.match_actions SET team_id=(SELECT away_team_id FROM core.matches) WHERE event_id=2670660737",
            "DELETE FROM core.match_actions WHERE event_id=2670660737",
            "UPDATE core.match_actions SET player_id=(SELECT min(id) FROM core.players) WHERE event_id=2670660737",
            "UPDATE core.match_actions SET event_id=2670660801 WHERE event_id=2670660737",
            "UPDATE core.shots SET is_own_goal=true WHERE provider_shot_key='2670660737'",
            "DELETE FROM core.match_events WHERE minute=50",
            "UPDATE core.match_events SET period='penalties' WHERE minute=50",
            "UPDATE core.match_events SET minute=121 WHERE minute=50",
            "UPDATE core.match_events SET team_id=(SELECT home_team_id FROM core.matches) WHERE minute=50",
            "UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='events'",
            "UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='shots'",
        ]:
            with self.subTest(sql=sql), self.db.transaction(force_rollback=True):
                from vega.panna.kick_periods import repair

                self.assertGreater(self.db.execute(sql).rowcount, 0)
                result = repair(self.db, path=self.dir / "opta_shot_events.parquet", dry_run=True)
                self.assertEqual(result["shots"], 0)

    def test_a_late_save_cannot_be_ignored_to_make_an_apparent_conversions_only_list(self):
        mid = conversion_match(self, "cup-a")
        _, _, file, _ = conversions("cup-a")
        file.insert(2, ("cup-a", 400, 120, 25, H, "h1", SAVED, "Penalty"))
        self.sync(shots=file)
        self.replace(file)
        self.db.execute("""UPDATE core.shots SET period='second_half'
                           WHERE season_id=2026 AND match_id=%s AND minute>=120""", (mid,))
        self.assertIn(400, self.shots(mid))
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def command(self, *args, status="ok"):
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   V2_CALC_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_calc")
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        proc = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-kick-periods",
                               "--opta-shot-events", str(self.dir / "opta_shot_events.parquet"), *args],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0 if status == "ok" else 1,
                         proc.stderr.partition("invalid choice:")[2][:100] or proc.stderr[-250:])
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], status, result)
        return result

    def seed(self, *, extra=False):
        owner = "decider"
        base = 120 if extra else 90
        split = dict(home_score_90=0, away_score_90=0, home_score_et=1, away_score_et=1) if extra else {}
        mid = self.match(owner, days=120, home_penalty_score=4, away_penalty_score=1, **split)
        start = 110 if extra else 68
        self.file = [(owner, 4, start, 8, H, "h2", GOAL),
                     (owner, 5, base+1, 45, A, "a3", GOAL, "Penalty"), *series(owner, base)]
        self.sync(events=[(owner, "goal", start, 8, H, "h2", None), (owner, "goal", base+1, 45, A, "a3", None)],
                  shots=self.file)
        self.replace(self.file)
        self.db.execute("""UPDATE core.shots SET period=CASE WHEN provider_shot_key='5' THEN 'penalties'
            ELSE %s::core.period END, second=NULL WHERE season_id=2026 AND match_id=%s
            AND provider_shot_key IN ('5','104','107')""", ("extra_time" if extra else "second_half", mid))
        return mid

    def replace(self, rows):
        shots_file(self.dir / "opta_shot_events.parquet", rows)

    def state(self):
        return [self.db.execute("SELECT xmin::text,* FROM " + table + " ORDER BY " + order).fetchall()
                for table, order in (("core.shots", "match_id,shot_no"), ("core.matches", "id"),
                                     ("core.match_events", "match_id,seq"),
                                     ("core.provider_ids", "entity_type,provider,provider_key"),
                                     ("ops.resource_versions", "resource_kind,resource_id"),
                                     ("agg.shot_xg", "match_id,shot_no"))]

    def unchanged_fields(self, mid):
        return self.db.execute("""SELECT to_jsonb(s) - 'period' - 'updated_at' FROM core.shots s
            WHERE s.season_id=2026 AND s.match_id=%s ORDER BY shot_no""", (mid,)).fetchall()

    def apply(self, plan, *, limit=3, status="ok"):
        return self.command("--at-most", str(limit), "--plan-sha256", plan["plan"], status=status)

    def test_only_the_proven_differences_change_and_a_repeat_has_no_writes(self):
        from vega import xg

        mid = self.seed()
        x = self.db.execute
        other = self.match("control", days=118)
        self.sync(shots=[("control", 7, 85, 7, H, "h1", SAVED)])
        model = x("""INSERT INTO agg.xg_models(version,shots,goals,penalty,intercept,angle,distance,distance_sq,angle_distance,
                         header,other_body,from_corner,set_piece,fast_break,free_kick,throw_in,individual_play,header_distance)
                     VALUES (%s,100,10,0.75,0,0,0,0,0,0,0,0,0,0,0,0,0,0) RETURNING id""", (xg.MODEL_VERSION,)).fetchone()[0]
        x("INSERT INTO agg.shot_xg SELECT season_id,match_id,shot_no,0.5,%s,shot_version FROM core.shots", (model,))
        before, fields = self.state(), self.unchanged_fields(mid)
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["shots"], plan["updated"]), (1, 3, 0))
        self.assertEqual(plan["periods"], {"penalties": 2, "second_half": 1})
        self.apply(plan, limit=2, status="too_many")
        self.command("--at-most", "3", status="invalid_scope")
        self.command("--plan-sha256", plan["plan"], status="invalid_scope")
        self.command("--dry-run", "--force", status="invalid_scope")
        self.assertEqual(self.state(), before)
        self.assertEqual(self.apply(plan)["updated"], 3)
        self.assertEqual(self.unchanged_fields(mid), fields)
        self.assertEqual(x("""SELECT m.match_id,m.id,m.vega_xg
                              FROM api.match_shot_rows m WHERE m.season_id=2026 AND m.vega_xg IS NOT NULL
                              ORDER BY 1,2""").fetchall(),
                         [(mid, "4", 0.5), (mid, "5", 0.75), (other, "7", 0.5)])
        # A phase-only change must not rewrite a fresh in-play probability.
        self.assertIn(next(r for r in before[5] if r[2] == mid and r[3] == 1), self.state()[5])
        self.assertEqual(x("SELECT home_score,away_score,home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s",
                           (mid,)).fetchone(), (1, 1, 4, 1))
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()},
                         {4: "second_half", 5: "second_half", **dict.fromkeys(range(101, 108), "penalties")})
        self.assertEqual(x("""SELECT count(*) FROM api.match_shots WHERE season_id=2026 AND match_id=%s""",
                           (mid,)).fetchone()[0], 9)
        self.assertEqual(self.state()[2:4], before[2:4])
        after = self.state()
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.apply(plan, status="changed")
        self.assertEqual(self.state(), after)

    def test_the_source_the_exact_shot_and_the_rest_of_the_series_are_checked_together(self):
        mid = self.seed(extra=True)
        plan = self.command("--dry-run")
        self.assertEqual(plan["periods"], {"penalties": 2, "extra_time": 1})
        before = self.state()
        for changed in [self.file[:-1], [*self.file, self.file[0]],
                        [self.file[0], (*self.file[1][:3], 12, *self.file[1][4:]), *self.file[2:]],
                        [*self.file[:-1], (*self.file[-1][:5], "h2", *self.file[-1][6:])]]:
            self.replace(changed)
            self.apply(plan, status="changed")
        self.assertEqual(self.state(), before)
        self.replace(self.file)
        self.db.execute("UPDATE core.shots SET second=28 WHERE season_id=2026 AND match_id=%s AND provider_shot_key='103'", (mid,))
        self.apply(plan, status="changed")
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.db.execute("UPDATE core.shots SET second=20 WHERE season_id=2026 AND match_id=%s AND provider_shot_key='103'", (mid,))
        self.assertEqual(self.apply(plan)["updated"], 3)
        self.assertEqual(self.shots(mid)[5][1], "extra_time")

    def test_competing_evidence_never_turns_a_played_kick_into_a_shootout(self):
        mid = self.seed()
        x = self.db.execute
        self.assertEqual(self.command("--dry-run")["shots"], 3)
        x("""CREATE TEMP TABLE saved AS SELECT * FROM core.shots WHERE season_id=2026 AND match_id=%s""", (mid,))
        for sql in [
            "UPDATE core.matches SET away_penalty_score=2 WHERE id=%s",
            "UPDATE core.matches SET away_score=2 WHERE id=%s",
            "UPDATE core.shots SET provider_shot_key='107' WHERE match_id=%s AND provider_shot_key='101'",
            "UPDATE core.shots SET x=x-1 WHERE match_id=%s AND provider_shot_key='107'",
            "UPDATE core.shots SET player_id=NULL,reported_player_key='other' WHERE match_id=%s AND provider_shot_key='107'",
            "UPDATE core.shots SET team_id=(SELECT home_team_id FROM core.matches WHERE id=match_id) WHERE match_id=%s AND provider_shot_key='104'",
            "UPDATE ops.family_provenance SET provider='pitchapi' WHERE match_id=%s AND family='shots'",
            "UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=%s",
            """INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,minute,type_code,period_code)
               SELECT season_id,match_id,1,104,team_id,player_id,minute,15,2 FROM core.shots
               WHERE season_id=2026 AND match_id=%s AND provider_shot_key='104'""",
        ]:
            with self.subTest(sql=sql[:48]):
                self.assertEqual(x(sql, (mid,)).rowcount, 1)
                self.assertEqual(self.command("--dry-run")["shots"], 0)
            x("DELETE FROM core.match_actions WHERE season_id=2026 AND match_id=%s", (mid,))
            x("UPDATE core.matches SET away_score=1,away_penalty_score=1 WHERE id=%s", (mid,))
            x("UPDATE ops.family_provenance SET provider='opta' WHERE match_id=%s AND family='shots'", (mid,))
            x("UPDATE core.provider_ids SET is_current=true WHERE entity_type='match' AND entity_id=%s", (mid,))
            x("""UPDATE core.shots s SET provider_shot_key=b.provider_shot_key, team_id=b.team_id, x=b.x,
                 player_id=b.player_id, reported_player_key=b.reported_player_key FROM saved b
                 WHERE s.season_id=2026 AND s.match_id=%s AND s.shot_no=b.shot_no""", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 3)

    def test_a_repair_never_drains_another_import_and_never_takes_over_its_lock(self):
        self.seed()
        plan = self.command("--dry-run")
        before = self.state()
        self.db.execute("SELECT pg_advisory_lock(hashtextextended('vega_v2_panna_sync',0))")
        try:
            self.apply(plan, status="locked")
        finally:
            self.db.execute("SELECT pg_advisory_unlock(hashtextextended('vega_v2_panna_sync',0))")
        self.db.execute("""INSERT INTO ops.panna_sync_state(release_tag, asset_name, status, checkpoint)
             VALUES ('_shots_agg_pending','another','pending','{}')""")
        self.apply(plan, status="pending_calculations")
        self.assertEqual(self.state(), before)

    def test_the_snapshot_reads_only_one_season_and_has_no_temporary_writes(self):
        mid = self.seed()
        self.assertEqual(self.command("--dry-run")["shots"], 3)
        from vega.panna.kick_periods import EVENTS_SQL, SHOTS_SQL

        x = self.db.execute
        x("SELECT core.ensure_season_partitions(2027)")
        for query, rel in ((SHOTS_SQL, "shots_"), (EVENTS_SQL, "match_events_")):
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, (2026, [mid])).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            self.assertIn(rel + "s2026", json.dumps(plan))
            self.assertNotIn(rel + "s2027", json.dumps(plan))
            self.assertLessEqual(plan["Actual Rows"], 9)

    def test_a_period_or_team_contradiction_blocks_the_entire_match(self):
        mid = self.seed()
        x = self.db.execute
        x("""UPDATE core.match_events SET period='extra_time' WHERE season_id=2026 AND match_id=%s AND minute=91""", (mid,))
        with self.subTest(evidence="event phase"):
            self.assertEqual(self.command("--dry-run")["shots"], 0)
        x("""UPDATE core.match_events SET period='second_half', team_id=%s
             WHERE season_id=2026 AND match_id=%s AND minute=91""", (self.team[H], mid))
        with self.subTest(evidence="scoring side"):
            self.assertEqual(self.command("--dry-run")["shots"], 0)
        x("""UPDATE core.match_events SET team_id=%s WHERE season_id=2026 AND match_id=%s AND minute=91""",
          (self.team[A], mid))
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,minute,second,type_code,period_code)
             VALUES (2026,%s,1,5,%s,%s,91,45,16,1)""", (mid, self.team[A], self.player["a3"]))
        with self.subTest(evidence="impossible raw period"):
            self.assertEqual(self.command("--dry-run")["shots"], 0)
        x("DELETE FROM core.match_actions WHERE season_id=2026 AND match_id=%s", (mid,))
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,minute,second,type_code,period_code)
             VALUES (2026,%s,1,800,%s,%s,94,50,15,5)""", (mid, self.team[A], self.player["a1"]))
        with self.subTest(evidence="another kick absent from both shot copies"):
            self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_the_actual_shot_permissions_are_checked_before_writing(self):
        self.seed()
        plan = self.command("--dry-run")
        before = self.state()
        self.db.execute("REVOKE DELETE ON agg.shot_xg FROM vega_calc")
        self.apply(plan, status="calculation_access_required")
        self.assertEqual(self.state(), before)

    def test_missing_right_to_restore_played_shots_stops_before_changing_a_period(self):
        self.seed()
        plan = self.command("--dry-run")
        before = self.state()
        self.db.execute("REVOKE INSERT ON agg.shot_xg FROM vega_calc")
        self.apply(plan, status="calculation_access_required")
        self.assertEqual(self.state(), before)

    def test_the_bulk_period_command_must_check_the_same_permissions(self):
        from test_panna_halves_e2e import CARD, raw_file

        self.seed()
        raw = raw_file(self.dir / "events_Ligue_1.parquet", [("decider", 99, CARD, 2, 70, 0, H, "h1")])
        cmd = [sys.executable, "-m", "vega.panna", "--mode", "repair-opta-halves", "--opta-actions", str(raw)]
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   V2_CALC_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_calc")
        self.db.execute("REVOKE DELETE ON agg.shot_xg FROM vega_calc")
        before = self.state()
        plan = subprocess.run([*cmd, "--dry-run"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(plan.returncode, 0)
        self.assertGreater(json.loads(plan.stdout)["shoot_outs"], 0)
        apply = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, apply.stdout + apply.stderr)
        self.assertEqual(apply.returncode, 1)
        self.assertEqual(json.loads(apply.stdout)["status"], "calculation_access_required")
        self.assertEqual(self.state(), before)

    def crossed_clocks(self, second, *, extra=False):
        mid = self.held_actions(104, extra=extra)
        if not extra:
            self.db.execute("UPDATE core.matches SET home_score_90=1,away_score_90=1 WHERE id=%s", (mid,))
        # Two complete feeds time the visitor's first kick just before
        # the home team's, or at the very same second. Keep both clocks.
        minute = 120 if extra else 90
        self.file[3] = (*self.file[3][:2], minute, second, *self.file[3][4:])
        self.file[2], self.file[3] = self.file[3], self.file[2]
        self.replace(self.file)
        self.db.execute("""UPDATE core.match_actions SET minute=%s,second=%s
            WHERE season_id=2026 AND match_id=%s AND event_id=102""", (minute, second, mid))
        self.db.execute("""UPDATE core.shots SET minute=%s,second=NULL
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key='102'""", (minute, mid))
        self.db.execute("""UPDATE core.shots SET period=CASE WHEN provider_shot_key='107'
            THEN 'penalties'::core.period ELSE %s::core.period END
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('5','107')""",
            ("extra_time" if extra else "second_half", mid))
        return mid

    def test_conflicting_duration_scores_invalidate_a_crossed_decision(self):
        mid = self.crossed_clocks(17, extra=True)
        plan = self.command("--dry-run")
        self.assertEqual(plan["moves"], [["104", "extra_time", "penalties"]])
        for field in ("away_score_et=NULL", "away_score_et=0", "away_score_90=1", "home_score_90=NULL"):
            with self.subTest(field=field):
                self.db.execute("UPDATE core.matches SET " + field + " WHERE id=%s", (mid,))
                self.assertEqual(self.command("--dry-run")["shots"], 0)
                self.db.execute("UPDATE core.matches SET home_score_90=0,away_score_90=0,away_score_et=1 WHERE id=%s", (mid,))
        self.db.execute("UPDATE core.matches SET away_score_et=NULL WHERE id=%s", (mid,))
        self.apply(plan, limit=1, status="changed")
        self.assertEqual(self.shots(mid)[104][1], "extra_time")

    def test_a_stored_rebuild_checks_linked_kicks_before_accepting_a_crossed_clock(self):
        mid = self.crossed_clocks(17)
        for field in ("source_player_key='a2'", "source_team_key='other'", "x=x-10"):
            with self.subTest(field=field):
                self.db.execute(f"UPDATE core.match_actions SET {field} WHERE season_id=2026 AND match_id=%s AND event_id=101", (mid,))
                self.rebuild()
                self.assertEqual(self.shots(mid)[104][1], "second_half")
                self.db.execute("""UPDATE core.match_actions SET source_player_key=NULL,source_team_key=NULL,x=90
                    WHERE season_id=2026 AND match_id=%s AND event_id=101""", (mid,))
        self.rebuild()
        self.assertEqual(self.shots(mid)[104][1], "penalties")

    def test_a_published_kick_with_an_unresolved_phase_blocks_the_entire_move(self):
        mid = self.crossed_clocks(17, extra=True)
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.file.insert(0, ("decider", 6, 99, 31, H, "h3", SAVED, "Penalty"))
        self.replace(self.file)
        self.sync(shots=self.file)
        self.db.execute("""UPDATE core.shots SET period=CASE WHEN provider_shot_key='6'
            THEN 'penalties'::core.period ELSE 'extra_time' END
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('6','104')""", (mid,))
        self.assertEqual(self.shots(mid)[6][1], "penalties")
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.db.execute("""UPDATE core.shots SET period='extra_time'
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key='6'""", (mid,))
        self.assertEqual(self.command("--dry-run")["moves"], [["104", "extra_time", "penalties"]])

    def test_tied_clocks_need_the_complete_keyed_decision_and_leave_every_tick_unchanged(self):
        mid = self.crossed_clocks(40)
        before = self.state()
        fields = self.unchanged_fields(mid)
        preview = self.command("--dry-run")
        self.assertEqual(preview["moves"], [["104", "second_half", "penalties"]])
        self.assertEqual(self.state(), before)
        self.assertEqual(self.apply(preview, limit=1)["updated"], 1)
        self.assertEqual(self.unchanged_fields(mid), fields)
        self.assertEqual(self.shots(mid)[5][1], "second_half")
        self.assertEqual(self.shots(mid)[104][1], "penalties")
        final = self.state()
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.assertEqual(self.rebuild()["shots"], 0)
        self.assertEqual(self.state(), final)

    def test_reversed_ticks_cannot_invent_a_missing_action_or_override_a_disagreement(self):
        mid = self.crossed_clocks(17)
        plan = self.command("--dry-run")
        self.assertEqual(plan["moves"], [["104", "second_half", "penalties"]])
        for change in ("period_code=2", "second=second+1", "source_player_key='a2'", "x=x-10",
                       "source_team_key='other'", "type_code=1", "event_id=999"):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                from vega.panna.kick_periods import repair
                self.db.execute("UPDATE core.match_actions SET " + change +
                                " WHERE season_id=2026 AND event_id=101")
                result = repair(self.db, path=self.dir / "opta_shot_events.parquet", dry_run=True)
                self.assertEqual((result["status"], result["shots"]), ("ok", 0))
        self.db.execute("UPDATE core.matches SET away_penalty_score=2 WHERE id=%s", (mid,))
        self.apply(plan, limit=1, status="changed")
        self.assertEqual(self.shots(mid)[104][1], "second_half")
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_a_crossed_clock_needs_a_legal_decision_after_the_end_of_play(self):
        mid = self.crossed_clocks(17)
        self.assertEqual(self.command("--dry-run")["shots"], 1)
        x = self.db.execute
        x("UPDATE core.matches SET home_score_et=1,away_score_et=1 WHERE id=%s", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        x("UPDATE core.matches SET home_score_et=NULL,away_score_et=NULL WHERE id=%s", (mid,))
        # All three sources still agree on the same seven attempts and score.
        # Moving the second key last would give the hosts two kicks in a row.
        self.replace([(match, 108 if key == 102 else key, *rest) for match, key, *rest in self.file])
        x("""UPDATE core.shots SET provider_shot_key='108'
             WHERE season_id=2026 AND match_id=%s AND provider_shot_key='102'""", (mid,))
        x("""UPDATE core.match_actions SET event_id=108
             WHERE season_id=2026 AND match_id=%s AND event_id=102""", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_shot_refresh_keeps_the_entire_confirmed_session_when_ticks_are_reversed(self):
        mid = self.crossed_clocks(17)
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.publish_scores()
        for entries in (self.file, self.file[::-1]):
            self.sync(shots=entries)
            self.assertEqual({key: attempt[1] for key, attempt in self.shots(mid).items()},
                             {4: "second_half", 5: "second_half", **dict.fromkeys(range(101,108), "penalties")})
            self.assertEqual(self.db.execute("""SELECT id,vega_xg FROM api.match_shot_rows
                WHERE season_id=2026 AND match_id=%s AND vega_xg IS NOT NULL ORDER BY id""", (mid,)).fetchall(),
                [("4", 0.5), ("5", 0.75)])

    def test_a_crossed_decision_is_not_replaced_by_a_short_or_disputed_reissue(self):
        mid = self.crossed_clocks(17)
        x = self.db.execute
        x("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.publish_scores()
        self.assertEqual(self.apply(self.command("--dry-run"), limit=1)["updated"], 1)
        prior = self.state()
        for field in ("source_player_key='a2'", "source_team_key='other'", "x=x-10"):
            with self.subTest(field=field):
                x(f"UPDATE core.match_actions SET {field} WHERE season_id=2026 AND match_id=%s AND event_id=101", (mid,))
                self.sync(shots=self.file)
                self.assertEqual(self.state(), prior)
                x("""UPDATE core.match_actions SET source_player_key=NULL,source_team_key=NULL,x=90
                     WHERE season_id=2026 AND match_id=%s AND event_id=101""", (mid,))
        for key in (101, 104, 107):
            with self.subTest(omitted=key):
                self.sync(shots=[s for s in self.file if s[1] != key])
                self.assertEqual(self.state(), prior)
        self.sync(shots=self.file)
        self.assertEqual(self.shots(mid)[104][1], "penalties")
        self.assertIsNotNone(x("""SELECT second FROM core.shots WHERE season_id=2026
            AND match_id=%s AND provider_shot_key='104'""", (mid,)).fetchone()[0])

    def test_a_reissue_still_needs_every_kick_after_the_last_player_is_identified(self):
        mid = self.crossed_clocks(17)
        x = self.db.execute
        x("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.assertEqual(self.apply(self.command("--dry-run"), limit=1)["updated"], 1)
        x("""UPDATE core.match_actions SET player_id=%s,source_player_key=NULL
             WHERE season_id=2026 AND match_id=%s AND event_id=104""", (self.player["a2"], mid))
        prior = self.state()
        for attempts in (self.file[:-1], [*self.file[:-1], self.file[-2]]):
            with self.subTest(last=attempts[-1][1]):
                self.sync(shots=attempts)
                self.assertEqual(self.state(), prior)
        self.sync(shots=self.file)
        self.assertEqual(self.shots(mid)[104][1], "penalties")
        self.assertIsNotNone(x("""SELECT second FROM core.shots WHERE season_id=2026
            AND match_id=%s AND provider_shot_key='104'""", (mid,)).fetchone()[0])

    def test_reordering_only_the_kicks_restores_incomplete_played_probabilities(self):
        mid = self.crossed_clocks(17)
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.publish_scores()
        self.assertEqual(self.apply(self.command("--dry-run"), limit=1)["updated"], 1)
        self.db.execute("DELETE FROM agg.shot_xg WHERE season_id=2026 AND match_id=%s AND shot_no=1", (mid,))
        self.sync(shots=self.file)
        self.assertEqual(self.db.execute("""SELECT id,vega_xg FROM api.match_shot_rows
            WHERE season_id=2026 AND match_id=%s AND vega_xg IS NOT NULL ORDER BY id""", (mid,)).fetchall(),
            [("4", 0.5), ("5", 0.75)])

    def test_a_changed_played_shot_still_requires_the_normal_full_recalculation(self):
        mid = self.crossed_clocks(17)
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.publish_scores()
        self.sync(shots=[(*r[:2], 67, *r[3:]) if r[1] == 4 else r for r in self.file])
        self.assertEqual(self.db.execute("""SELECT minute FROM core.shots WHERE season_id=2026
            AND match_id=%s AND provider_shot_key='4'""", (mid,)).fetchone()[0], 67)
        self.assertEqual(self.db.execute("""SELECT count(*) FROM agg.shot_xg
            WHERE season_id=2026 AND match_id=%s""", (mid,)).fetchone()[0], 0)

    def test_a_raw_kick_without_a_unique_identifier_can_hide_an_omitted_miss(self):
        mid = self.seed()
        for keys in [(None,), (800, 800), (104, 104)]:
            for n, key in enumerate(keys, 1):
                self.db.execute("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,
                                minute,second,type_code,period_code) VALUES (2026,%s,%s,%s,%s,%s,93,10,15,5)""",
                                (mid, n, key, self.team[A], self.player["a2"]))
            with self.subTest(keys=keys):
                self.assertEqual(self.command("--dry-run")["shots"], 0)
            self.db.execute("DELETE FROM core.match_actions WHERE season_id=2026 AND match_id=%s", (mid,))

    def test_only_a_sealed_club_can_keep_its_decision_when_another_key_mentions_it(self):
        mid = conversion_match(self, "cup-a")
        self.replace(conversions("cup-a")[2])
        x = self.db.execute
        x("""UPDATE core.shots SET period='second_half'
             WHERE season_id=2026 AND match_id=%s AND minute>=121""", (mid,))
        tid = self.team[H]
        x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
             VALUES ('team','uefa','unrelated','N','AMBIGUOUS',ARRAY[%s]::int[])""", (tid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        seal = """INSERT INTO ops.identity_baseline_keys(entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                  VALUES ('team','opta',%s,%s,%s,true,%s)"""
        for owner, current, redirected in ((self.team[A], True, False), (tid, False, False), (tid, True, True)):
            x(seal, (H, owner, current, redirected))
            self.assertEqual(self.command("--dry-run")["shots"], 0)
            x("DELETE FROM ops.identity_baseline_keys WHERE entity_type='team' AND provider_key=%s", (H,))
        x(seal, (H, tid, True, False))
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
             VALUES ('team','uefa','unrelated',%s,false)""", (tid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        x("DELETE FROM core.provider_ids WHERE provider='uefa' AND provider_key='unrelated'")
        x("UPDATE ops.identity_review SET resolved_entity_id=%s WHERE provider_key='unrelated'", (tid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        x("UPDATE ops.identity_review SET resolved_entity_id=NULL WHERE provider_key='unrelated'")
        x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
             VALUES ('team','opta',%s,'N','AMBIGUOUS',ARRAY[%s]::int[])""", (H, tid))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        x("DELETE FROM ops.identity_review WHERE provider='opta' AND provider_key=%s", (H,))
        unchanged = self.unchanged_fields(mid)
        review = "SELECT * FROM ops.identity_review WHERE provider_key='unrelated'"
        identities = x(review).fetchall()
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["shots"], plan["periods"]), (1, 7, {"penalties": 7}))
        self.assertEqual(self.apply(plan, limit=7)["updated"], 7)
        self.assertEqual(self.unchanged_fields(mid), unchanged)
        self.assertEqual(x(review).fetchall(), identities)
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_only_confirmed_clubs_and_goal_credits_can_separate_overlapping_attempts(self):
        self.seed()
        for kind, key, owner in (("team", H, self.team[H]), ("player", "a3", self.player["a3"])):
            self.db.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
                           VALUES (%s,'opta',%s,'N','AMBIGUOUS',ARRAY[%s]::int[])""", (kind, key, owner))
            with self.subTest(kind=kind):
                self.assertEqual(self.command("--dry-run")["shots"], 0)
            self.db.execute("DELETE FROM ops.identity_review WHERE entity_type=%s AND provider_key=%s", (kind, key))

    def held_equaliser(self, *, penalty=True):
        mid = self.held_actions(5, 102, 104, 106, 107)
        self.db.execute("UPDATE core.matches SET home_score_90=home_score,away_score_90=away_score WHERE id=%s", (mid,))
        # A player with an unresolved profile scored in stoppage time and
        # also took a kick. Only the shot sheet retains the existing credit.
        self.db.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
                           VALUES ('player','opta','a3','N','AMBIGUOUS',ARRAY[%s]::int[])""", (self.player["a3"],))
        self.db.execute("""UPDATE core.shots SET period='second_half'
                           WHERE season_id=2026 AND match_id=%s AND provider_shot_key='5'""", (mid,))
        if not penalty:
            self.file[1] = self.file[1][:7]
            self.replace(self.file)
            self.db.execute("""UPDATE core.shots SET situation='regular_play'
                               WHERE season_id=2026 AND match_id=%s AND provider_shot_key='5'""", (mid,))
        return mid

    def test_a_withheld_equaliser_stays_in_play_when_the_entire_session_has_raw_actions(self):
        from vega.panna.kick_periods import repair

        mid = self.held_equaliser()
        self.publish_scores()
        frozen = self.unchanged_fields(mid)
        before = self.state()
        preview = self.command("--dry-run")
        self.assertEqual(preview["moves"], [["104", "second_half", "penalties"], ["107", "second_half", "penalties"]])
        self.assertEqual(before, self.state())
        # Neither the published score nor a matching player-minute pair
        # can fill in a missing or contradictory action on either side.
        for change in (
            "UPDATE core.match_actions SET source_player_key='a1' WHERE event_id=5",
            "UPDATE core.match_actions SET source_player_key=NULL WHERE event_id=5",
            "UPDATE core.match_actions SET source_team_key='other' WHERE event_id=5",
            "UPDATE core.match_actions SET period_code=5 WHERE event_id=5",
            "UPDATE core.match_actions SET period_code=3 WHERE event_id=5",
            "UPDATE core.match_actions SET second=second-1 WHERE event_id=5",
            "UPDATE core.match_actions SET x=40 WHERE event_id=5",
            "UPDATE core.match_actions SET type_code=15 WHERE event_id=5",
            "UPDATE core.match_actions SET team_id=NULL WHERE event_id=5",
            "DELETE FROM core.match_actions WHERE event_id IN (102,104,106,107)",
            "DELETE FROM core.match_actions WHERE event_id=101",
            "DELETE FROM core.match_actions WHERE event_id=5",
            "DELETE FROM ops.family_provenance WHERE family='events'",
            "UPDATE core.match_events SET period='first_half' WHERE minute=91",
            "UPDATE core.provider_ids SET is_current=false WHERE entity_type='player' AND provider_key='a3'",
            "UPDATE core.shots SET period='penalties' WHERE season_id=2026 AND provider_shot_key='5'",
        ):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.db.execute(change)
                self.assertEqual(repair(self.db, path=self.dir / "opta_shot_events.parquet", dry_run=True)["shots"], 0)
        self.assertEqual(self.apply(preview)["updated"], 2)
        self.assertEqual(self.unchanged_fields(mid), frozen)
        self.assertEqual(self.shots(mid)[5][1], "second_half")
        self.assertEqual(self.db.execute("""SELECT id,vega_xg FROM api.match_shot_rows
            WHERE season_id=2026 AND match_id=%s AND vega_xg IS NOT NULL ORDER BY id""", (mid,)).fetchall(),
                         [("4", 0.5), ("5", 0.75)])
        self.assertEqual(self.db.execute("""SELECT event_id,player_id,source_player_key FROM core.match_actions
            WHERE event_id IN (5,106) ORDER BY event_id""").fetchall(), [(5, None, "a3"), (106, None, "a3")])
        done = self.state()
        empty = self.command("--dry-run")
        self.assertEqual(self.apply(empty)["updated"], 0)
        self.assertEqual(self.state(), done)

    def test_a_late_open_play_credit_need_not_resolve_a_player_to_time_the_following_kicks(self):
        mid = self.held_equaliser(penalty=False)
        before = self.unchanged_fields(mid)
        preview = self.command("--dry-run")
        self.assertEqual(preview["moves"], [["104", "second_half", "penalties"], ["107", "second_half", "penalties"]])
        self.assertEqual(self.apply(preview)["updated"], 2)
        self.assertEqual(self.unchanged_fields(mid), before)
        self.assertEqual(self.shots(mid)[5][1], "second_half")

    def test_a_held_goal_requires_consistent_credits_and_every_raw_kick_including_linked_ones(self):
        from vega.panna.kick_periods import repair

        self.held_equaliser(penalty=False)
        self.assertEqual(self.command("--dry-run")["shots"], 2)
        for change in (
            "UPDATE core.match_actions SET source_team_key='other' WHERE event_id=104",
            "UPDATE core.match_actions SET source_team_key='other' WHERE event_id=105",
            "UPDATE core.match_actions SET source_player_key='a2' WHERE event_id=105",
            "UPDATE core.match_actions SET x=47 WHERE event_id=105",
            "UPDATE core.match_actions SET y=10 WHERE event_id=105",
            "UPDATE core.match_actions SET second=NULL WHERE event_id=105",
            "UPDATE core.match_events SET is_own_goal=true WHERE minute=91",
            "UPDATE core.match_events SET player_id=NULL WHERE minute=91",
            "UPDATE core.match_events SET minute=92 WHERE minute=91",
            "DELETE FROM core.match_events WHERE minute=91",
        ):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.assertGreater(self.db.execute(change).rowcount, 0)
                self.assertEqual(repair(self.db, path=self.dir / "opta_shot_events.parquet", dry_run=True)["shots"], 0)

    def test_reimport_keeps_the_held_penalty_in_play_and_the_other_seven_in_the_decision(self):
        mid = self.held_equaliser()
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.db.execute("""UPDATE core.shots SET period='penalties'
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('104','107')""", (mid,))
        self.publish_scores()
        for order in (self.file[::-1], self.file):
            self.sync(shots=order)
            self.assertEqual({key: attempt[1] for key, attempt in self.shots(mid).items()},
                             {4: "second_half", 5: "second_half", **dict.fromkeys(range(101,108), "penalties")})
            self.assertEqual(self.db.execute("""SELECT player_id FROM core.match_actions WHERE season_id=2026
               AND match_id=%s AND event_id=5""", (mid,)).fetchone(), (None,))

    def test_an_identical_shot_file_can_lose_seconds_without_losing_the_confirmed_decision(self):
        mid = self.held_equaliser()
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.publish_scores()
        self.assertEqual(self.apply(self.command("--dry-run"))["updated"], 2)
        expected = {4: "second_half", 5: "second_half", **dict.fromkeys(range(101,108), "penalties")}
        for missing in ({101}, {104}, {5}, set(expected)):
            with self.subTest(missing=missing):
                attempts = [(*s[:3], None, *s[4:]) if s[1] in missing else s for s in reversed(self.file)]
                self.sync(shots=attempts)
                self.assertEqual({k: v[1] for k, v in self.shots(mid).items()}, expected)
                self.assertEqual(self.db.execute("""SELECT id,vega_xg FROM api.match_shot_rows
                    WHERE season_id=2026 AND match_id=%s AND vega_xg IS NOT NULL ORDER BY id""", (mid,)).fetchall(),
                                 [("4", 0.5), ("5", 0.75)])
        self.assertEqual(self.db.execute("""SELECT player_id FROM core.match_actions WHERE season_id=2026
           AND match_id=%s AND event_id=5""", (mid,)).fetchone(), (None,))

    def test_a_held_match_cannot_gain_new_shot_periods_on_either_kind_of_replay(self):
        mid = self.held_equaliser()
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.db.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
                           VALUES ('match','opta','decider','No name','AMBIGUOUS',ARRAY[%s]::int[])""", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        prior = {k: v[1] for k, v in self.shots(mid).items()}
        for mode in ("shots", "actions"):
            with self.subTest(mode=mode):
                if mode == "shots":
                    self.sync(shots=self.file)
                else:
                    self.rebuild()
                self.assertEqual({k: v[1] for k, v in self.shots(mid).items()}, prior)

    def test_a_missing_second_alone_cannot_erase_an_existing_credit_or_assign_a_new_one(self):
        mid = self.held_equaliser()
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.db.execute("""UPDATE core.shots SET period='penalties'
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('104','107')""", (mid,))
        self.publish_scores()
        credit = """SELECT provider_shot_key,player_id FROM core.shots WHERE season_id=2026
                    AND match_id=%s AND provider_shot_key IN ('5','106') ORDER BY provider_shot_key"""
        before = self.db.execute(credit, (mid,)).fetchall()
        self.assertEqual(before, [("106", self.player["a3"]), ("5", self.player["a3"])])
        self.sync(shots=[(*r[:3], None, *r[4:]) if r[1] == 106 else r for r in self.file])
        self.assertEqual(self.db.execute(credit, (mid,)).fetchall(), before)
        self.db.execute("""UPDATE core.shots SET player_id=NULL, reported_player_key='a3' WHERE season_id=2026
                           AND match_id=%s AND provider_shot_key='106'""", (mid,))
        self.sync(shots=[(*r[:3], None, *r[4:]) for r in self.file[::-1]])
        self.assertEqual(self.db.execute(credit, (mid,)).fetchall(), [("106", None), ("5", self.player["a3"])])

    def test_reordered_replay_of_conversion_only_files_keeps_the_independent_confirmation(self):
        for case in ("cup-a", "cup-b", "cup-c"):
            mid = conversion_match(self, case)
            score, _, file, _ = conversions(case)
            self.db.execute("""UPDATE core.shots SET period='penalties', second=NULL
                           WHERE season_id=2026 AND match_id=%s AND minute>=121""", (mid,))
            expected = {k: v[1] for k, v in self.shots(mid).items()}
            self.assertEqual(list(expected.values()).count("penalties"), sum(score))
            for order in (file[::-1], file[::2] + file[1::2], [(*r[:3], None, *r[4:]) for r in file[::-1]]):
                with self.subTest(case=case, first=order[0][1]):
                    self.sync(shots=order)
                    self.assertEqual({k: v[1] for k, v in self.shots(mid).items()}, expected)

    def test_a_linked_in_play_penalty_can_lose_seconds_too(self):
        mid = self.held_actions(102, 104)
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.publish_scores()
        self.assertEqual(self.apply(self.command("--dry-run"), limit=3)["updated"], 3)
        self.sync(shots=[(*r[:3], None, *r[4:]) for r in self.file[::-1]])
        self.assertEqual({k: v[1] for k, v in self.shots(mid).items()},
                         {4: "second_half", 5: "second_half", **dict.fromkeys(range(101,108), "penalties")})

    def test_an_import_must_not_move_the_kicks_around_a_contradictory_late_goal(self):
        mid = self.held_equaliser(penalty=False)
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.db.execute("UPDATE core.match_events SET is_own_goal=true WHERE minute=91 AND event_type='goal'")
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.sync(shots=self.file)
        self.assertEqual([self.shots(mid)[k][1] for k in (104,107)], ["second_half"]*2)

    def test_an_anonymous_in_play_goal_cannot_hide_a_contradictory_action_key(self):
        mid = self.held_equaliser(penalty=False)
        self.db.execute("""UPDATE core.shots SET player_id=NULL, reported_player_key='a3'
                           WHERE season_id=2026 AND match_id=%s AND provider_shot_key='5'""", (mid,))
        self.db.execute("UPDATE core.match_actions SET source_player_key='a1' WHERE event_id=5")
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_a_contradictory_shootout_club_blocks_the_import_as_well_as_the_repair(self):
        mid = self.held_equaliser()
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.db.execute("UPDATE core.match_actions SET source_team_key='other' WHERE event_id=104")
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.sync(shots=self.file)
        self.assertEqual([self.shots(mid)[k][1] for k in (104,107)], ["second_half"]*2)

    def test_a_contradictory_linked_taker_blocks_the_entire_decision_on_replay(self):
        mid = self.held_equaliser()
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.db.execute("UPDATE core.match_actions SET source_player_key='h4' WHERE event_id=101")
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.sync(shots=self.file)
        self.assertEqual([self.shots(mid)[k][1] for k in (104,107)], ["second_half"]*2)

    def test_conflict_and_missing_seconds_together_preserve_the_whole_published_shot_sheet(self):
        mid = self.held_equaliser()
        self.db.execute("UPDATE core.matches SET match_date=CURRENT_DATE-2 WHERE id=%s", (mid,))
        self.publish_scores()
        self.assertEqual(self.apply(self.command("--dry-run"))["updated"], 2)
        self.sync(shots=self.file)
        self.assertEqual(self.shots(mid)[104][1], "penalties")
        self.db.execute("UPDATE core.match_actions SET source_team_key='other' WHERE event_id=104")
        original = self.state()
        for lose_all in (False, True):
            with self.subTest(lose_all=lose_all):
                self.sync(shots=[(*r[:3], None, *r[4:]) if lose_all or r[1] == 104 else r for r in self.file[::-1]])
                self.assertEqual(self.state(), original)
        # A later consistent file is still processed.
        self.db.execute("UPDATE core.match_actions SET source_team_key=NULL WHERE event_id=104")
        self.sync(shots=[(*r[:3], None, *r[4:]) for r in self.file])
        self.assertEqual(self.shots(mid)[104][1], "penalties")
        self.assertEqual(self.db.execute("SELECT COUNT(second) FROM core.shots WHERE season_id=2026 AND match_id=%s",
                                         (mid,)).fetchone()[0], 0)

    def test_ordinary_shots_by_the_same_disputed_taker_keep_their_verified_credit_and_half(self):
        mid = self.match("clock", score=(0, 0), days=2)
        rows = [("clock", 701, 45, 28, A, "a3", SAVED), ("clock", 702, 66, 4, A, "a3", SAVED)]
        self.sync(shots=rows)
        self.db.execute("UPDATE core.shots SET period='first_half' WHERE season_id=2026 AND minute=45")
        for i, (_, key, minute, second, side, actor, kind) in enumerate(rows, 1):
            self.db.execute("""INSERT INTO core.match_actions(season_id, match_id, ordinal,
                event_id, team_id, source_player_key, minute, second, type_code, period_code, x, y)
                VALUES (2026,%s,%s,%s,%s,%s,%s,%s,%s,%s,90,50)""",
                (mid, i, key, self.team[side], actor, minute, second, kind, i))
        self.db.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
                           VALUES ('player','opta','a3','N','AMBIGUOUS',ARRAY[%s]::int[])""", (self.player["a3"],))
        prior = """SELECT provider_shot_key,player_id,period::text FROM core.shots
                   WHERE season_id=2026 AND match_id=%s ORDER BY provider_shot_key"""
        expected = [("701", self.player["a3"], "first_half"), ("702", self.player["a3"], "second_half")]
        self.assertEqual(self.db.execute(prior, (mid,)).fetchall(), expected)
        self.sync(shots=[(*s[:3], None, *s[4:]) for s in rows[::-1]])
        self.assertEqual(self.db.execute(prior, (mid,)).fetchall(), expected)
