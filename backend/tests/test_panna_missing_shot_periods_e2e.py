"""Replay the operator's command against stored Opta shots and actions, on a disposable PostgreSQL 18."""

import json
import os
import subprocess
import sys
from datetime import date

from test_panna_halves_e2e import A, DSN, H, MISS, SAVED, OptaFilesCase


class MissingShotPeriods(OptaFilesCase):
    def command(self, *args, status="ok"):
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
                   V2_CALC_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_calc")
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        result = subprocess.run(
            [sys.executable, "-m", "vega.panna", "--mode", "repair-missing-shot-periods", *args],
            env=env, capture_output=True, text=True, timeout=30)
        self.assertFalse(DSN in result.stdout + result.stderr, "The command printed a database address")
        self.assertEqual(result.returncode, 0 if status == "ok" else 1, result.stderr.partition("invalid choice:")[2][:100] or result.stderr[-350:])
        summary = json.loads(result.stdout)
        self.assertEqual(summary["status"], status, summary)
        return summary

    def seed(self, key, *, season=None, period=3, **kwargs):
        x = self.db.execute
        if season is None:
            season = x("SELECT season_id FROM core.competition_seasons WHERE id=%s", (self.ed,)).fetchone()[0]
            mid = self.match(key, **kwargs)
        else:
            x("INSERT INTO core.seasons(id,label) VALUES (%s,%s) ON CONFLICT DO NOTHING", (season, f"{season}/{season + 1}"))
            x("SELECT core.ensure_season_partitions(%s)", (season,))
            ed = x("""INSERT INTO core.competition_seasons(competition_id, season_id)
                      SELECT competition_id, %s FROM core.competition_seasons WHERE id=%s RETURNING id""", (season, self.ed)).fetchone()[0]
            mid = x("""INSERT INTO core.matches(competition_season_id,season_id,status,home_team_id,away_team_id,home_score,away_score,source)
                       VALUES (%s,%s,'finished',%s,%s,1,1,'opta') RETURNING id""", (ed, season, self.team[H], self.team[A])).fetchone()[0]
            self.key("match", key, mid)
        x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'shots','opta')", (mid,))
        x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,provider_shot_key,minute,outcome,xg,situation)
             VALUES (%s,%s,1,%s,%s,'18',91,'miss',0.2,%s)""",
          (season, mid, self.team[H], self.player["h1"], "penalty" if period == 5 else "regular_play"))
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,minute,type_code,period_code)
             VALUES (%s,%s,1,18,%s,%s,91,13,%s)""", (season, mid, self.team[H], self.player["h1"], period))
        return mid

    def test_only_the_requested_match_changes_and_the_second_run_writes_nothing(self):
        final, other = self.match("final"), self.match("other", days=11)
        shots = [("final", 1, 95, 31, H, "h1", SAVED), ("final", 2, 91, 4, A, "a1", MISS),
                 ("final", 3, 47, 5, H, "h1", MISS), ("other", 2, 91, 4, A, "a1", MISS)]
        raw = [(m, key, kind, half, minute, second, team, player)
               for (m, key, minute, second, team, player, kind), half in zip(shots, (2, 3, 1, 3))]
        self.sync(shots=shots, raw=raw, events=[("final", "yellow_card", 98, 1, A, "a2", None)])
        x = self.db.execute
        x("UPDATE core.shots SET period=CASE WHEN provider_shot_key='3' THEN 'second_half'::core.period END")
        x("DELETE FROM ops.dirty_scopes")

        def metadata():
            return (x("""SELECT to_jsonb(s) - 'period' - 'updated_at' FROM core.shots s
                         ORDER BY s.match_id,s.shot_no""").fetchall(),
                    x("SELECT to_jsonb(m) - 'revision' - 'updated_at' FROM core.matches m ORDER BY id").fetchall(),
                    x("SELECT xmin::text,* FROM core.match_actions ORDER BY match_id,ordinal").fetchall(),
                    x("SELECT xmin::text,* FROM core.match_events ORDER BY match_id,seq").fetchall(),
                    x("SELECT xmin::text,* FROM core.shots WHERE match_id=%s OR provider_shot_key='3' ORDER BY match_id", (other,)).fetchall())

        kept, before = metadata(), self.state(final, other)
        args = ("--provider-key", "final")
        preview = self.command(*args, "--dry-run")
        self.assertEqual(self.command(*args, "--dry-run"), preview)
        self.assertEqual((preview["matches"], preview["shots"], preview["updated"]), (1, 2, 0))
        self.assertEqual(self.state(final, other), before)
        applied = self.command(*args)
        self.assertEqual((applied["matches"], applied["shots"], applied["updated"]), (1, 2, 2))
        self.assertEqual({key: half for key, (_, half) in self.shots(final).items()},
                         {1: "second_half", 2: "extra_time", 3: "second_half"})
        self.assertIsNone(self.shots(other)[2][1])
        self.assertEqual(metadata(), kept)
        self.assertEqual(x("SELECT count(*) FROM ops.dirty_scopes").fetchone()[0], 0)
        after = self.state(final, other)
        self.assertEqual(after[2], [before[2][0] + 1, before[2][1]])
        self.assertNotEqual(after[3], before[3])
        self.assertEqual(self.command(*args)["updated"], 0)
        self.assertEqual(self.state(final, other), after)

    def test_a_repair_cannot_override_the_timing_conflict_that_blocked_the_import(self):
        mid = self.match("final", score=(0, 0))
        shots = [("final", n, 47, sec, H, "h1", MISS) for n, sec in enumerate((19, None, 0, 2), 1)]
        raw = [("final", n, MISS, 1, 47, 2, H, "h1") for n in range(1, 5)]
        self.sync(shots=shots, raw=raw)
        self.db.execute("UPDATE core.shots SET period=NULL WHERE season_id=2026 AND match_id=%s", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 2)
        self.assertEqual(self.command("--at-most", "2")["updated"], 2)
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()}, {1: None, 2: "first_half", 3: None, 4: "first_half"})
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_every_match_needs_an_undisputed_owner_and_every_shot_a_unique_witness(self):
        x = self.db.execute
        held = self.seed("held")
        x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
             VALUES ('match','pitchapi','review','unknown',%s,'duplicate')""", ([held],))
        self.seed("conflict", days=11)
        x("""INSERT INTO ops.native_identity_conflicts(entity_type,provider,provider_key,batch,proposal)
             VALUES ('match','opta','conflict',gen_random_uuid(),'{}')""")
        self.seed("retired", days=12)
        x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND provider_key='retired'")
        pitch = self.seed("pitch", days=13)
        x("UPDATE ops.family_provenance SET provider='pitchapi' WHERE match_id=%s", (pitch,))
        archived = self.seed("archive", days=14, archive_key="r:old")
        x("""INSERT INTO core.archive_match_attestations(season_id,match_id,canonical_key,canonical_date,authority_key,proof_sha256,proof)
             SELECT season_id,id,'r:old',match_date,'proof',repeat('0',64),'{}' FROM core.matches WHERE id=%s""", (archived,))
        unproven = self.seed("unproven", days=15)
        x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,provider_shot_key,minute,outcome)
             SELECT season_id,match_id,k,team_id,player_id,k::text,minute,outcome FROM core.shots,generate_series(2,10) k
             WHERE match_id=%s""", (unproven,))
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,minute,type_code,period_code)
             SELECT season_id,match_id,k,CASE WHEN k=11 THEN 18 ELSE k END,
                    CASE WHEN k=2 THEN %s WHEN k<>3 THEN team_id END,
                    CASE WHEN k=4 THEN %s WHEN k<>5 THEN player_id END,
                    CASE WHEN k=6 THEN 92 ELSE minute END,CASE WHEN k=7 THEN 16 ELSE 13 END,
                    CASE WHEN k=8 THEN 10 ELSE 3 END
             FROM core.match_actions,generate_series(2,11) k WHERE match_id=%s AND k<>10""",
          (self.team[A], self.player["h2"], unproven))
        x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,provider_shot_key,minute,outcome,period)
             SELECT season_id,match_id,11,team_id,player_id,'9',minute,outcome,'second_half'
             FROM core.shots WHERE match_id=%s AND shot_no=9""", (unproven,))
        mids = [row[0] for row in x("SELECT id FROM core.matches")]
        before = self.state(*mids)
        self.assertEqual(self.command("--at-most", "20")["shots"], 0)
        self.assertEqual(self.state(*mids), before)

    def test_every_season_counts_towards_one_write_limit_and_the_sync_lock_is_respected(self):
        first = self.seed("first")
        sid = self.db.execute("SELECT season_id FROM core.matches WHERE id=%s", (first,)).fetchone()[0]
        second = self.seed("second", season=sid + 1, period=4)
        before = self.state(first, second)
        for args in ((), ("--provider-key", ""), ("--at-most", "-1"), ("--at-most", "10000000")):
            self.command(*args, status="invalid_scope")
        self.assertEqual(self.command("--at-most", "1", status="too_many")["shots"], 2)
        report = self.command("--dry-run")
        self.assertEqual(report["shots"], 2)
        self.assertEqual(report["shots_by_season"], {str(sid): 1, str(sid + 1): 1})
        with self.db.transaction():
            self.db.execute("SELECT pg_advisory_xact_lock(hashtextextended('vega_v2_panna_sync',0))")
            self.command("--at-most", "2", status="locked")
        with self.db.transaction():
            self.db.execute("SELECT id FROM core.matches WHERE id=%s FOR UPDATE", (second,))
            self.command("--at-most", "2", status="locked")
        self.assertEqual(self.state(first, second), before)
        self.assertEqual(self.command("--at-most", "2")["updated"], 2)
        self.assertEqual(self.db.execute("SELECT period::text FROM core.shots ORDER BY season_id").fetchall(),
                         [("extra_time",), ("extra_time",)])

    def test_a_shot_without_a_player_needs_the_named_action_and_its_exact_location_and_outcome(self):
        x = self.db.execute
        mid = self.seed("final")
        # A shot at the penalty spot is stored in metres. The raw action uses Opta's 0-100 frame.
        x("UPDATE core.shots SET player_id=NULL,x=94,y=34 WHERE match_id=%s", (mid,))
        x("UPDATE core.match_actions SET x=88.5,y=50 WHERE match_id=%s", (mid,))
        x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,provider_shot_key,minute,outcome,x,y)
             SELECT season_id,match_id,n,team_id,CASE WHEN n=8 THEN %s END,n::text,minute,
                    CASE WHEN n=4 THEN 'saved'::core.shot_outcome ELSE outcome END,
                    CASE WHEN n=2 THEN 93 WHEN n<>3 THEN x END, y
             FROM core.shots,generate_series(2,10) n WHERE match_id=%s""", (self.player["h2"], mid))
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,minute,type_code,period_code,x,y)
             SELECT season_id,match_id,n,CASE WHEN n=11 THEN 9 ELSE n END,team_id,
                    CASE WHEN n<>5 THEN player_id END,minute,type_code,CASE WHEN n=6 THEN 5 ELSE period_code END,
                    CASE WHEN n=7 THEN 0 ELSE x END,CASE WHEN n=7 THEN 0 WHEN n<>10 THEN y END
             FROM core.match_actions,generate_series(2,11) n WHERE match_id=%s""", (mid,))
        before = self.state(mid)
        preview = self.command("--dry-run")
        self.assertEqual(preview["periods"], {"extra_time": 1})
        self.assertEqual(self.state(mid), before)
        self.assertEqual(self.command("--at-most", "1")["updated"], 1)
        self.assertEqual(x("SELECT provider_shot_key,player_id,period::text FROM core.shots WHERE period IS NOT NULL").fetchall(),
                         [("18", None, "extra_time")])
        after = self.state(mid)
        self.assertEqual(self.command("--at-most", "1")["updated"], 0)
        self.assertEqual(self.state(mid), after)

    def test_reviewed_halves_only_fill_the_exact_missing_attempts_without_an_action(self):
        x = self.db.execute
        # The clock never runs backwards here. 46:34 is added time, 47:27 is after the restart.
        key = "4cw5oqbgauof9nl4rw7t50v10"
        mid = self.match(key, match_date=date(2021, 8, 14), score=(1, 3))
        x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'shots','opta')", (mid,))
        x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,provider_shot_key,minute,outcome,x,y)
             SELECT 2026,%s,n,%s,%s,k,m,'saved',u,v FROM (VALUES
                (1,'2318549551',46,99.5,19.7954),(2,'2318571917',47,96.7018,23.2285),
                (3,'2318587683',55,100.5431,41.1957),(4,'unknown',46,99.5,19.7954)) t(n,k,m,u,v)""",
          (mid, self.team[H], self.player["h1"]))
        for change in ("match_date=match_date+1", "away_score=1"):
            x(f"UPDATE core.matches SET {change} WHERE id=%s", (mid,))
            self.assertEqual(self.command("--dry-run")["shots"], 0)
            x("UPDATE core.matches SET match_date=%s,away_score=3 WHERE id=%s", (date(2021, 8, 14), mid))
        for change in ("minute=minute+1", "outcome='post'", "x=x-1", "y=NULL", "player_id=NULL",
                       f"team_id={self.team[A]}"):
            x(f"UPDATE core.shots SET {change} WHERE match_id=%s AND shot_no=1", (mid,))
            self.assertEqual(self.command("--dry-run")["shots"], 2, change)
            x("""UPDATE core.shots SET minute=46,outcome='saved',x=99.5,y=19.7954,team_id=%s,player_id=%s
                 WHERE match_id=%s AND shot_no=1""", (self.team[H], self.player["h1"], mid))
        # A conflicting action, including a non-shot reusing the key, vetoes the fallback.
        x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,minute,type_code,period_code)
             SELECT season_id,match_id,shot_no,provider_shot_key::bigint,team_id,player_id,minute,
                    CASE WHEN shot_no=2 THEN 13 ELSE 17 END,1
             FROM core.shots WHERE match_id=%s AND shot_no IN (2,3)""", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 1)
        x("DELETE FROM core.match_actions WHERE match_id=%s", (mid,))
        before = self.state(mid)
        preview = self.command("--dry-run")
        self.assertEqual(preview["periods"], {"first_half": 1, "second_half": 2})
        self.assertEqual(preview["reviewed"], 3)
        self.assertEqual(self.state(mid), before)
        self.assertEqual(self.command("--at-most", "3")["updated"], 3)
        self.assertEqual(x("SELECT period::text FROM core.shots ORDER BY shot_no").fetchall(),
                         [("first_half",), ("second_half",), ("second_half",), (None,)])
        after = self.state(mid)
        self.assertEqual(self.command("--at-most", "3")["updated"], 0)
        self.assertEqual(self.state(mid), after)

    def test_a_missing_key_and_an_unrelated_filter_cannot_silently_change_the_scope(self):
        mid = self.seed("opta")
        before = self.state(mid)
        for args in (("--provider", "pitchapi"), ("--only", "other"), ("--recent-days", "1"), ("--limit", "1")):
            with self.subTest(args=args):
                self.command(*args, "--at-most", "2", status="invalid_scope")
                self.assertEqual(self.state(mid), before)
        self.command("--provider-key", "unknown", status="not_found")
        self.assertEqual(self.state(mid), before)

    def test_the_shoot_out_invalidates_its_calculations_only(self):
        from vega import xg

        mid = self.seed("kicks", period=5, home_penalty_score=4, away_penalty_score=3)
        other = self.seed("other", days=11)
        x = self.db.execute
        model = x("""INSERT INTO agg.xg_models(version,shots,goals,penalty,intercept,angle,distance,distance_sq,angle_distance,
                         header,other_body,from_corner,set_piece,fast_break,free_kick,throw_in,individual_play,header_distance)
                     VALUES (%s,100,10,0.75,0,0,0,0,0,0,0,0,0,0,0,0,0,0) RETURNING id""", (xg.MODEL_VERSION,)).fetchone()[0]
        x("INSERT INTO agg.shot_xg SELECT season_id,match_id,shot_no,0.5,%s FROM core.shots", (model,))
        x("""INSERT INTO ops.panna_sync_state(release_tag, asset_name, status, checkpoint)
             VALUES ('_shots_agg_pending','unrelated','pending','{}')""")
        before = self.state(mid, other)
        self.command("--provider-key", "kicks", status="pending_calculations")
        self.assertEqual(self.state(mid, other), before)
        self.assertEqual(x("DELETE FROM ops.panna_sync_state WHERE asset_name='unrelated'").rowcount, 1)
        self.assertEqual(self.command("--provider-key", "kicks", "--dry-run")["shoot_outs"], 1)
        self.assertEqual(x("SELECT count(*) FROM agg.shot_xg").fetchone(), (2,))
        self.assertEqual(self.command("--provider-key", "kicks")["updated"], 1)
        self.assertEqual(self.shots(mid)[18][1], "penalties")
        self.assertEqual(x("SELECT match_id FROM agg.shot_xg").fetchall(), [(other,)])
        self.assertEqual({r[0] for r in x("SELECT team_id FROM ops.dirty_scopes WHERE scope_kind='team_season'")}, set(self.team.values()))
        self.assertEqual(x("SELECT count(*) FROM ops.panna_sync_state WHERE release_tag='_shots_agg_pending'").fetchone(), (0,))

    def test_plan_probes_one_season_without_disk_writes(self):
        mid = self.seed("plan")
        sid = self.db.execute("SELECT season_id FROM core.matches WHERE id=%s", (mid,)).fetchone()[0]
        self.seed("next", season=sid + 1)
        self.assertEqual(self.command("--provider-key", "plan", "--dry-run")["shots"], 1)
        from vega.panna.missing_shot_periods import ACTIONS_SQL, MISSING_SQL, SHOTS_SQL

        self.assertGreaterEqual(self.db.info.server_version, 180000)
        for query, params in ((MISSING_SQL, (sid,)), (SHOTS_SQL, (sid, [mid])), (ACTIONS_SQL, (sid, [mid], ["18"]))):
            relation = "match_actions_" if query == ACTIONS_SQL else "shots_"
            root = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, params).fetchone()[0][0]["Plan"]
            self.assertEqual(root["Temp Written Blocks"], 0)
            todo, seen = [root], set()
            while todo:
                node = todo.pop()
                todo.extend(node.get("Plans", []))
                if node.get("Relation Name", "").startswith(relation) and node["Actual Loops"]:
                    seen.add(node["Relation Name"])
                    self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 1)
            self.assertEqual(seen, {f"{relation}s{sid}"})

    def test_the_kick_is_untouched_when_the_calculator_cannot_lock_shot_estimates(self):
        mid = self.seed("kicks", period=5, home_penalty_score=4, away_penalty_score=3)
        self.db.execute("REVOKE UPDATE ON agg.shot_xg FROM vega_calc")
        before = self.state(mid)
        self.command("--provider-key", "kicks", status="calculation_access_required")
        self.assertEqual(self.state(mid), before)
