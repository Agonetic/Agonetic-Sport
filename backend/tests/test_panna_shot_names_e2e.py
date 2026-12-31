"""An unlinked shot may still have the reporter's name. Never use that label to choose a profile."""

import json
import os
import subprocess
import sys
from datetime import date

import pyarrow as pa
import pyarrow.parquet as pq

from test_panna_halves_e2e import A, DSN, GOAL, H, MISS, SAVED, OptaFilesCase, shots_file


class ReportedShotNames(OptaFilesCase):
    def test_legacy_default_for_an_omitted_block_marker_keeps_the_reported_name(self):
        mid = self.match("final", score=(0, 0))
        rows = [("final", 811, 98, 1, H, "outside", MISS, "Recorded name")]
        self.sync(shots=[r[:-1] for r in rows])
        path = self.file(rows)
        pq.write_table(pq.read_table(path).drop(["is_blocked"]), path)
        update = "UPDATE core.shots SET is_blocked=%s WHERE season_id=2026 AND match_id=%s"
        self.db.execute(update, (True, mid))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.db.execute(update, (False, mid))
        plan = self.command("--dry-run")
        self.assertEqual(plan["shots"], 1)
        self.db.execute(update, (None, mid))
        self.command("--at-most", "1", "--plan-sha256", plan["plan"], status="changed")
        plan = self.command("--dry-run")
        self.assertEqual(plan["shots"], 1)
        self.command("--at-most", "1", "--plan-sha256", plan["plan"])
        self.assertEqual(self.labels(mid)[0][1:], (None, "Recorded name", None, "Recorded name"))
        self.assertEqual(self.db.execute("SELECT is_blocked FROM core.shots WHERE match_id=%s", (mid,)).fetchall(),
                         [(None,)])

    def replay(self, mid, path, *, preview=False):
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets
        return _replay_opta_match_facts_from_parquets(
            self.db, [(2026, mid, "final")], replay_actions=False, replay_events=False, replay_shots=True,
            allow_remote=False, opta_shot_events_path=path, dry_run=preview)

    def test_replaying_a_disputed_player_keeps_an_unlinked_attempt_unlinked(self):
        mid = self.match("final", score=(0, 0))
        rows = [("final", 811, 98, 1, H, "h1", MISS, "A. McEneff"),
                ("final", 812, 99, 2, H, "h2", MISS, "Unrelated")]
        self.db.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
                           VALUES ('player','opta','h1','N','AMBIGUOUS',ARRAY[%s]::int[])""", (self.player["h1"],))
        self.db.execute("SET vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
        from vega.panna.ingest import load_shot_events
        path = self.file(rows)
        load_shot_events(self.db, path)
        self.assertEqual(self.labels(mid)[0][1:], (None, "A. McEneff", None, "A. McEneff"))
        self.db.execute("RESET vega.native_identity_batch")
        before = self.snapshot()
        simulated = self.replay(mid, path, preview=True)
        self.assertEqual(self.snapshot(), before)
        self.replay(mid, path)
        self.assertEqual(simulated["simulated_shots_by_sm"][2026, mid], {self.player["h2"]})
        self.assertEqual(before, self.snapshot())
        load_shot_events(self.db, path)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.labels(mid)[0][1:], (None, "A. McEneff", None, "A. McEneff"))

    def test_correcting_only_a_reported_name_does_not_replace_other_shots_or_recompute_stats(self):
        mid = self.match("final", score=(0, 0))
        rows = [("final", 61, 88, 12, H, "outside", MISS, "Original"),
                ("final", 62, 89, 49, A, "a1", MISS, "Linked")]
        self.load(rows)
        for replay, name in [(False, "Revised"), (True, "Final")]:
            with self.subTest(replay=replay):
                rows[0] = (*rows[0][:-1], name)
                self.db.execute("DELETE FROM ops.dirty_scopes")
                prior = self.snapshot()
                fingerprint = lambda: self.db.execute(
                    "SELECT fingerprint FROM ops.match_observations WHERE match_id=%s AND provider='opta' AND family='shots'",
                    (mid,)).fetchone()
                original = fingerprint()
                self.assertIsNotNone(original)
                run = lambda: self.replay(mid, self.file(rows)) if replay else self.load(rows)
                run()
                after = self.snapshot()
                self.assertEqual(self.labels(mid)[0][2], name)
                self.assertNotEqual(prior[1], after[1])
                self.assertEqual(prior[0][1], after[0][1])
                self.assertEqual(fingerprint(), original)
                self.assertFalse(self.db.execute("SELECT 1 FROM ops.dirty_scopes").fetchall())
                run()
                self.assertEqual(after, self.snapshot())

    def test_a_held_key_may_keep_its_existing_credit_but_cannot_claim_a_new_attempt(self):
        mid = self.match("final", score=(0, 0))
        rows = [("final", 811, 76, 1, H, "h1", MISS, "Existing"),
                ("final", 812, 81, 2, H, "other", MISS, "Another")]
        self.load(rows)
        original = self.labels(mid)
        self.assertTrue(original[0][1])
        self.assertIsNone(original[1][1])
        self.db.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,candidate_entity_ids)
                           VALUES ('player','opta','h1','N','AMBIGUOUS',ARRAY[%s]::int[])""", (self.player["h1"],))
        rows[1] = (*rows[1][:5], "h1", MISS, "Another")
        self.replay(mid, self.file(rows))
        self.assertEqual(self.labels(mid), original)
        from vega.panna.ingest import load_shot_events
        self.db.execute("SET vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
        load_shot_events(self.db, self.file(rows))
        self.assertEqual(self.labels(mid), original)
        self.db.execute("RESET vega.native_identity_batch")
        load_shot_events(self.db, self.file(rows))
        self.assertEqual(self.labels(mid), original)

    def test_omitting_a_column_preserves_only_the_unchanged_unlinked_attempt(self):
        from vega.panna.ingest import load_shot_events
        mid = self.match("final", score=(0, 0))
        rows = [("final", 521, 66, 12, H, None, MISS, "One"),
                ("final", 522, 67, 1, H, None, MISS, "Two")]
        for replay in [False, True]:
            with self.subTest(replay=replay):
                self.load(rows)
                path = self.file([rows[0], ("final", 522, 68, 1, H, None, MISS, "Changed")])
                pq.write_table(pq.read_table(path).drop(["player_name"]), path)
                if replay:
                    self.replay(mid, path)
                else:
                    load_shot_events(self.db, path)
                self.assertEqual([r[2] for r in self.labels(mid)], ["One", None])
        self.load([(*r[:-1], "") for r in rows])
        self.assertEqual([r[2] for r in self.labels(mid)], [None, None])

    def test_an_earlier_attempt_does_not_detach_an_unchanged_name_or_copy_it_to_a_duplicate(self):
        from vega.panna.ingest import load_shot_events
        mid = self.match("final", score=(0, 0))
        existing = ("final", 571, 66, 12, H, None, MISS, "One")
        for replay in (False, True):
            with self.subTest(replay=replay):
                self.load([existing])
                path = self.file([("final", 570, 12, 0, A, None, MISS, ""), existing])
                pq.write_table(pq.read_table(path).drop(["player_name"]), path)
                self.replay(mid, path) if replay else load_shot_events(self.db, path)
                self.assertEqual([r[2] for r in self.labels(mid)], [None, "One"])
        self.load([existing])
        path = self.file([existing, existing])
        pq.write_table(pq.read_table(path).drop(["player_name"]), path)
        load_shot_events(self.db, path)
        self.assertEqual([r[2] for r in self.labels(mid)], [None, None])

    def test_a_partial_file_cannot_reassign_a_name_to_another_unresolved_actor_or_drop_a_shot(self):
        from vega.panna.ingest import load_shot_events
        mid = self.match("final", score=(0, 0))
        shots = [("final", 571, 66, 12, H, "external-a", MISS, "One"),
                 ("final", 572, 68, 0, A, "external-c", MISS, "Two")]
        def partial(rows):
            path = self.file(rows)
            pq.write_table(pq.read_table(path).drop(["player_name"]), path)
            return path
        for replay in (False, True):
            with self.subTest(replay=replay):
                self.load(shots)
                path = partial([(*shots[0][:5], "external-b", MISS, ""), shots[1]])
                self.replay(mid, path) if replay else load_shot_events(self.db, path)
                self.assertEqual([r[2] for r in self.labels(mid)], [None, "Two"])
                self.assertTrue(all(not r[1] for r in self.labels(mid)))
                self.file(shots)
                self.assertEqual(self.command("--dry-run")["shots"], 0)
        for rows in [shots[:-1], [shots[0], ("final", 573, 71, 0, H, None, MISS, "Three")]]:
            with self.subTest(truncated=rows):
                self.load(shots)
                original = self.snapshot()
                load_shot_events(self.db, partial(rows))
                self.assertEqual(original, self.snapshot())

    def file(self, rows, *, blank_position=False):
        path = self.dir / "opta_shot_events.parquet"
        shots_file(path, [r[:-1] for r in rows])
        data = pq.read_table(path)
        fields = {"player_name": [r[-1] for r in rows]}
        if blank_position:
            fields.update(x=[0.] * len(rows), y=[0.] * len(rows), thin_feed=[True] * len(rows))
        for field, column in fields.items():
            idx = data.schema.get_field_index(field)
            data = data.set_column(idx, field, pa.array(column, type=data.schema.field(idx).type))
        pq.write_table(data, path)
        return path

    def load(self, rows, **kwargs):
        from vega.panna.sync import run_sync
        self.run += 1
        path = self.file(rows, **kwargs)
        asset = dict(release_tag="opta-latest", name=path.name, path=str(path), size=path.stat().st_size,
                     sha256=None, updated_at=f"2026-11-{self.run:02d}T00:00:00Z")
        result = run_sync(self.db, assets=[asset], scratch_dir=self.dir / f"load-{self.run}", recent_days=0)
        self.assertEqual((result["status"], result["errors"]), ("ok", 0), result)

    def labels(self, mid):
        return self.db.execute("""SELECT s.id,s.player_id,s.player_name,x.player_public_id,x.player_name
            FROM api.match_shot_rows s JOIN api.match_shots x USING(season_id, match_id, shot_no)
            WHERE s.season_id=2026 AND s.match_id=%s ORDER BY s.shot_no""", (mid,)).fetchall()

    def snapshot(self):
        return [self.db.execute("SELECT xmin::text,* FROM " + table + " ORDER BY " + order).fetchall()
                for table, order in (("core.shots", "match_id,shot_no"), ("core.matches", "id"),
                                     ("core.provider_ids", "entity_type,provider,provider_key"),
                                     ("core.players", "id"), ("ops.resource_versions", "resource_kind,resource_id"))]

    def command(self, *args, status="ok"):
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect")
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        proc = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-shot-names",
                               "--opta-shot-events", str(self.dir / "opta_shot_events.parquet"), *args],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0 if status == "ok" else 1, proc.stderr[-370:])
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], status, result)
        return result

    def test_other_match_sheet_keeps_the_reported_name_even_without_a_profile_key(self):
        from vega.normalize import normalize_family
        from vega.store import Store
        mid = self.match("other", source="pitchapi", score=(0, 0))
        self.key("match", "m_aaaaa1", mid, provider="pitchapi")
        self.key("team", "t_aaaaa1", self.team[H], provider="pitchapi")
        names = ["  A. McEneff  ", "", "NULL", "N/A", "unknown", "\x00", 123, "X" * 150]
        rows = [dict(id=f"s_{n:06}", player=dict(id="", name=name), team_id="t_aaaaa1", minute=98, event_type="AttemptSaved")
                for n, name in enumerate(names)]
        body = {"match_id": "m_aaaaa1", "periods": [{"period": "ExtraTime", "shots": rows}]}
        store = Store(self.db)
        store.save_family(mid, "shots", normalize_family("shots", body, match_id="m_aaaaa1"))
        self.assertEqual(self.labels(mid)[0], ("s_000000", None, "A. McEneff", None, "A. McEneff"))
        self.assertTrue(all(r[1:] == (None,) * 4 for r in self.labels(mid)[1:]))
        before = self.snapshot()
        store.save_family(mid, "shots", normalize_family("shots", body, match_id="m_aaaaa1"))
        self.assertEqual(before, self.snapshot())
        self.db.execute("DELETE FROM ops.dirty_scopes")
        rows[0]["player"]["name"] = "Updated name"
        store.save_family(mid, "shots", normalize_family("shots", body, match_id="m_aaaaa1"))
        self.assertEqual(self.labels(mid)[0][2], "Updated name")
        self.assertEqual(before[0][1:], self.snapshot()[0][1:])
        self.assertFalse(self.db.execute("SELECT 1 FROM ops.dirty_scopes").fetchall())
        rows[0]["player"]["name"] = ""
        store.save_family(mid, "shots", normalize_family("shots", body, match_id="m_aaaaa1"))
        self.assertIsNone(self.labels(mid)[0][2])
        self.assertFalse(self.db.execute("SELECT 1 FROM ops.dirty_scopes").fetchall())
        rows[0]["minute"] = 102
        store.save_family(mid, "shots", normalize_family("shots", body, match_id="m_aaaaa1"))
        self.assertTrue(self.db.execute("SELECT 1 FROM ops.dirty_scopes").fetchall())

    def test_import_only_gives_an_unlinked_attempt_a_label_never_an_identity(self):
        mid = self.match("final", score=(0, 0))
        rows = [("final", 1, 98, 28, H, "away-from-roster", SAVED, "  A. McEneff  "),
                ("final", 2, 99, 4, H, "away-from-roster", SAVED, "A. McEneff"),
                ("final", 3, 101, 2, H, "h1", MISS, "Wrong label"),
                ("final", 4, 107, 6, A, None, MISS, None),
                ("final", 5, 116, 22, A, "new", MISS, "unknown"),
                ("final", 6, 117, 1, A, None, MISS, "  Zoë O’Neil ")]
        before = self.snapshot()
        self.load(rows)
        got = self.labels(mid)
        self.assertEqual(got[0], ("1", None, "A. McEneff", None, "A. McEneff"))
        self.assertEqual(got[1][1:], got[0][1:])
        self.assertTrue(got[2][1])
        self.assertEqual(got[2][1], got[2][3])
        self.assertEqual((got[2][2], got[2][4]), ("h1", "h1"))
        self.assertEqual(got[3][1:], (None,) * 4)
        self.assertEqual(got[4][1:], (None,) * 4)
        self.assertEqual(got[5][1:], (None, "Zoë O’Neil", None, "Zoë O’Neil"))
        stored = self.snapshot()
        self.assertEqual(before[2:4], stored[2:4])
        self.load(rows)
        self.assertEqual(self.snapshot(), stored)
        self.db.execute("UPDATE core.provider_ids SET provider_key='away-from-roster' WHERE entity_type='player' AND provider_key='h2'")
        self.load(rows)
        self.assertEqual(self.labels(mid)[0][2], "h2")
        self.assertTrue(self.labels(mid)[0][1])
        self.assertEqual(self.db.execute("SELECT reported_player_name FROM core.shots WHERE provider_shot_key='1'").fetchone(), (None,))

    def test_full_replay_recovers_only_a_valid_reported_label(self):
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets
        mid = self.match("final", score=(0, 0))
        names = ["  A. McEneff  ", "stray", "123", "https://example.org", "A\nB", "nAn"]
        rows = [("final", i, 98, i, H, "h1" if i == 2 else None, MISS, label)
                for i, label in enumerate(names, 1)]
        self.sync(shots=[r[:-1] for r in rows])
        path = self.file(rows)
        result = _replay_opta_match_facts_from_parquets(
            self.db, [(2026, mid, "final")], replay_actions=False, replay_events=False, replay_shots=True,
            allow_remote=False, opta_shot_events_path=path)
        self.assertIn(mid, result["replayed_shots_mids"])
        self.assertEqual([r[2] for r in self.labels(mid)], ["A. McEneff", "h1", None, None, None, None])
        self.assertEqual(self.labels(mid)[0][1::2], (None, None))
        before = self.snapshot()[0]
        self.load(rows)
        self.assertEqual(self.snapshot()[0], before)

    def test_the_plan_covers_the_source_and_the_verified_current_shot(self):
        mid = self.match("final", score=(0, 0))
        rows = [("final", 123, 98, 1, H, "outside", MISS, "A. McEneff")]
        self.sync(shots=[r[:-1] for r in rows])
        self.file(rows)
        plan = self.command("--dry-run")
        self.assertEqual(plan["shots"], 1)
        args = ("--at-most", "1", "--plan-sha256", plan["plan"])
        self.file([(*rows[0][:5], "different", MISS, "A. McEneff")])
        self.command(*args, status="changed")
        self.file(rows)
        self.db.execute("UPDATE core.shots SET period='extra_time' WHERE match_id=%s", (mid,))
        self.command(*args, status="changed")
        self.assertIsNone(self.labels(mid)[0][2])
        self.db.execute("UPDATE core.shots SET reported_player_name='Reviewed' WHERE match_id=%s", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.assertEqual(self.labels(mid)[0][2], "Reviewed")

    def test_new_provider_file_and_count_must_match_the_reviewed_plan(self):
        mid, other = self.match("final", score=(0, 0)), self.match("other", days=14)
        rows = [("final", 11, 98, 28, H, "outside", SAVED, "A. McEneff"),
                ("final", 12, 99, 4, H, "outside", SAVED, "A. McEneff"),
                ("other", 11, 98, 28, A, "a1", MISS, "Not a1")]
        self.sync(shots=[r[:-1] for r in rows])
        x = self.db.execute
        x("UPDATE core.shots SET period='extra_time' WHERE match_id=%s", (mid,))
        x("DELETE FROM ops.dirty_scopes")
        self.file(rows)
        before = self.snapshot()
        first = self.command("--dry-run")
        self.assertEqual((first["shots"], first["matches"], first["updated"]), (2, 1, 0))
        self.assertEqual(first["periods"], {"extra_time": 2})
        self.assertEqual(self.command("--dry-run"), first)
        token = ("--plan-sha256", first["plan"])
        self.command("--at-most", "1", *token, status="too_many")
        self.command("--at-most", "2", status="invalid_scope")
        self.command(*token, status="invalid_scope")
        self.command("--dry-run", "--season", "2026", status="invalid_scope")
        self.file([(*r[:-1], "Different player") for r in rows])
        self.command("--at-most", "2", *token, status="changed")
        self.assertEqual(self.snapshot(), before)
        self.file(rows)
        self.assertEqual(self.command("--at-most", "2", *token)["updated"], 2)
        self.assertEqual([r[2] for r in self.labels(mid)], ["A. McEneff"] * 2)
        self.assertEqual(self.labels(other)[0][2], "a1")
        self.assertFalse(x("SELECT 1 FROM ops.dirty_scopes").fetchall())
        self.assertFalse(x("SELECT 1 FROM core.shots WHERE match_id=%s AND player_id IS NOT NULL", (mid,)).fetchall())
        after = self.snapshot()
        self.assertEqual(before[2:4], after[2:4])
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.load(rows)
        self.assertEqual([r[2] for r in self.labels(mid)], ["A. McEneff"] * 2)

    def test_unmatched_duplicate_reassigned_or_changed_shots_keep_their_original_state(self):
        mid = self.match("final", score=(0, 0))
        rows = [("final", i, 98, i, H, None, MISS, "M. Example") for i in range(1, 10)]
        self.sync(shots=[r[:-1] for r in rows])
        x = self.db.execute
        for num, change in [(1, "minute=97"), (2, "second=45"), (3, "outcome='goal'"), (4, "x=3"),
                            (5, f"team_id={self.team[A]}"), (6, "is_own_goal=true")]:
            x("UPDATE core.shots SET " + change + " WHERE match_id=%s AND provider_shot_key=%s", (mid, str(num)))
        self.file(rows[:-2] + [rows[6], (*rows[7][:-1], "   ")])
        stored = self.snapshot()
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        self.file(rows)
        x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=%s", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)
        x("UPDATE core.provider_ids SET is_current=true WHERE entity_type='match' AND entity_id=%s", (mid,))
        self.assertEqual(self.snapshot()[0], stored[0])
        x("UPDATE ops.family_provenance SET provider='pitchapi' WHERE match_id=%s AND family='shots'", (mid,))
        self.assertEqual(self.command("--dry-run")["shots"], 0)

    def test_read_only_plan_reads_one_partition_and_does_not_spill(self):
        mid = self.match("final")
        x = self.db.execute
        x("INSERT INTO core.seasons(id,label) VALUES (2027, '2027/2028') ON CONFLICT DO NOTHING")
        x("SELECT core.ensure_season_partitions(2027)")
        ed = x("""INSERT INTO core.competition_seasons(competition_id, season_id)
                  SELECT competition_id, 2027 FROM core.competition_seasons WHERE id=%s RETURNING id""", (self.ed,)).fetchone()[0]
        other = x("""INSERT INTO core.matches(competition_season_id,season_id,status,home_team_id,away_team_id,home_score,away_score,source)
                     VALUES (%s,2027,'finished',%s,%s,1,1,'opta') RETURNING id""", (ed, self.team[H], self.team[A])).fetchone()[0]
        self.key("match", "next", other)
        rows = [("final", 211, 98, 28, H, None, MISS, "A. McEneff"),
                ("next", 211, 98, 28, H, None, MISS, "Another Name")]
        self.sync(shots=[r[:-1] for r in rows])
        self.file(rows)
        before = self.snapshot()
        self.assertEqual(self.command("--dry-run")["shots"], 2)
        self.assertEqual(before, self.snapshot())
        from vega.panna.shot_names import MISSING_SQL, SHOTS_SQL
        self.assertGreaterEqual(self.db.info.server_version, 180000)
        for sid, match in [(2026, mid), (2027, other)]:
            for sql, params in [(MISSING_SQL, (sid,)), (SHOTS_SQL, (sid, [match]))]:
                root = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]["Plan"]
                self.assertEqual(root["Temp Written Blocks"], 0)
                todo, seen = [root], set()
                while todo:
                    node = todo.pop()
                    todo.extend(node.get("Plans", []))
                    if node.get("Relation Name", "").startswith("shots_") and node["Actual Loops"]:
                        seen.add(node["Relation Name"])
                        self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 1)
                self.assertEqual(seen, {f"shots_s{sid}"})

    def test_late_action_file_cannot_merge_two_goals_on_the_same_clock(self):
        key, team = "2m27tjy1o1v3xz13y7lt3pmok", "7dzfjinlt32jdfda6jn4marhc"
        mid = self.match(key, score=(3, 1), match_date=date(2023, 10, 17))
        self.db.execute("UPDATE core.provider_ids SET provider_key=%s WHERE entity_type='team' AND entity_id=%s",
                        (team, self.team[H]))
        rows = [(key, 2605030401, 44, 0, A, "a1", GOAL, "A. Blair"),
                (key, 2605055899, 94, 0, team, "h1", GOAL, "K. Murphy"),
                (key, 2605057159, 94, 0, team, None, GOAL, ""),
                (key, 2605061147, 124, 0, team, "h2", GOAL, "Z. Joseph")]
        actions = [(k, event, kind, half, minute, sec, club, who)
                   for (k, event, minute, sec, club, who, kind, _), half in zip(rows, (1, 2, 3, 4))]
        self.load(rows, blank_position=True)
        self.sync(raw=actions)
        periods = lambda: self.db.execute("""SELECT period::text FROM core.shots WHERE season_id=2026
                                             AND match_id=%s ORDER BY shot_no""", (mid,)).fetchall()
        expected = [("first_half",), ("second_half",), ("extra_time",), ("extra_time",)]
        self.assertEqual(periods(), expected)
        self.load(rows, blank_position=True)
        self.assertEqual(periods(), expected)
        self.assertEqual(self.labels(mid)[2][2], "L. Sinclair")
        # A conflicting explicit action cannot be papered over by an old match report.
        # Replay the historical file explicitly. The daily scan skips settled older matches.
        from test_panna_halves_e2e import raw_file
        from vega.panna.ingest import load_match_actions
        replacement = raw_file(self.dir / "events_Ligue_1.parquet",
                               [(*a[:3], 2, *a[4:]) if a[1] == 2605057159 else a for a in actions])
        from collections import defaultdict
        from vega.panna.halves import RawHalves, settle_opta_halves
        def replay(file):
            halves = defaultdict(RawHalves)
            load_match_actions(self.db, file, halves=halves)
            settle_opta_halves(self.db, halves)
        replay(replacement)
        self.assertEqual(self.db.execute("""SELECT period_code FROM core.match_actions WHERE season_id=2026
                                            AND match_id=%s AND event_id=2605057159""", (mid,)).fetchone(), (2,))
        self.assertIsNone(self.labels(mid)[2][2])
        self.load(rows, blank_position=True)
        self.assertIsNone(self.labels(mid)[2][2])
        self.assertNotEqual(periods()[2], ("extra_time",))
        replay(raw_file(replacement, actions))
        self.assertEqual(self.labels(mid)[2][2], "L. Sinclair")
        self.assertEqual(periods(), expected)
        # A player-ownership replay may replace just the actions, even when today's shot file is absent.
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets
        def replay_actions(*, dry_run):
            proof = _replay_opta_match_facts_from_parquets(
                self.db, [(2026, mid, key)], replay_actions=True, replay_events=False, replay_shots=False,
                allow_remote=False, opta_actions_dir=self.dir, dry_run=dry_run)
            self.assertEqual(proof["replayed_actions_mids"], {mid})
        raw_file(replacement, [(*a[:3], 2, *a[4:]) if a[1] == 2605057159 else a for a in actions])
        before = self.snapshot()
        replay_actions(dry_run=True)
        self.assertEqual(before, self.snapshot())
        replay_actions(dry_run=False)
        self.assertIsNone(self.labels(mid)[2][2])
        self.assertNotEqual(periods()[2], ("extra_time",))
        raw_file(replacement, actions)
        replay_actions(dry_run=False)
        self.assertEqual(self.labels(mid)[2][2], "L. Sinclair")
        self.assertEqual(periods(), expected)

    def test_reviewed_goal_cannot_override_a_conflict_or_duplicate_with_an_inferred_period(self):
        from test_panna_halves_e2e import raw_file
        from vega.panna.ingest import load_match_actions
        key, team = "2m27tjy1o1v3xz13y7lt3pmok", "7dzfjinlt32jdfda6jn4marhc"
        mid = self.match(key, score=(3, 1), match_date=date(2023, 10, 17))
        x = self.db.execute
        x("UPDATE core.provider_ids SET provider_key=%s WHERE entity_type='team' AND entity_id=%s", (team, self.team[H]))
        rows = [(key, 2605057159, 94, 0, team, None, GOAL, "")]
        x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period)
                 VALUES (2026,%s,%s,1,'goal',94,'extra_time')""", (mid, self.team[H]))
        with self.subTest(duplicate_shot=True):
            self.load(rows * 2, blank_position=True)
            self.assertFalse(any(r[2] for r in self.labels(mid)))
        self.load(rows, blank_position=True)
        self.assertEqual(self.labels(mid)[0][2], "L. Sinclair")
        event = (key, 2605057159, GOAL, 3, 94, 0, team, None)
        for actions in [[event, event], [(*event[:3], 2, *event[4:])], [(*event[:2], 1, *event[3:])],
                        [(*event[:5], 5, team, None)], [(*event[:6], A, None)], [(*event[:-1], "outside")]]:
            with self.subTest(actions=actions):
                load_match_actions(self.db, raw_file(self.dir / "events_Ligue_1.parquet", actions))
                x("UPDATE core.shots SET reported_player_name=NULL, period='extra_time' WHERE match_id=%s", (mid,))
                preview = self.command("--dry-run")["shots"]
                self.load(rows, blank_position=True)
                self.assertEqual((preview, self.labels(mid)[0][2]), (0, None))
        # A specific name on the shot itself takes precedence over a stale report.
        load_match_actions(self.db, raw_file(self.dir / "events_Ligue_1.parquet", [event]))
        self.load([(*rows[0][:-1], "Different scorer")], blank_position=True)
        self.assertEqual(self.labels(mid)[0][2], "Different scorer")
        from vega.panna.ingest import load_shot_events
        path = self.file(rows, blank_position=True)
        pq.write_table(pq.read_table(path).drop(["player_name"]), path)
        load_shot_events(self.db, path)
        self.assertEqual(self.labels(mid)[0][2], "Different scorer")
        self.assertIsNone(x("SELECT reviewed_scorer FROM core.shots WHERE match_id=%s", (mid,)).fetchone()[0])

    def test_rechecking_a_repaired_legacy_goal_without_seconds_needs_the_verified_tick(self):
        from test_panna_halves_e2e import raw_file
        from vega.panna.halves import repair_opta_halves
        key, team = "2m27tjy1o1v3xz13y7lt3pmok", "7dzfjinlt32jdfda6jn4marhc"
        mid = self.match(key, score=(3, 1), match_date=date(2023, 10, 17))
        x = self.db.execute
        x("UPDATE core.provider_ids SET provider_key=%s WHERE entity_type='team' AND entity_id=%s", (team, self.team[H]))
        self.load([(key, 2605057159, 94, 0, team, None, GOAL, "")], blank_position=True)
        x("UPDATE core.shots SET second=NULL WHERE match_id=%s", (mid,))
        self.assertEqual(self.labels(mid)[0][2], "L. Sinclair")
        for player, tick, name in [(None, 0, "L. Sinclair"), ("outside", 0, None), (None, 5, None), (None, 0, "L. Sinclair")]:
            with self.subTest(player=player, tick=tick):
                path = raw_file(self.dir / "events_Ligue_1.parquet", [(key, 2605057159, GOAL, 3, 94, tick, team, player)])
                repair_opta_halves(self.db, [path])
                self.assertEqual(self.labels(mid)[0][2], name)
                self.assertIsNone(x("SELECT second FROM core.shots WHERE match_id=%s", (mid,)).fetchone()[0])

    def test_a_reviewed_goal_just_after_the_break_keeps_its_half_on_a_full_reload(self):
        key, team = "eamx14v7n4g79olilllr160pg", "cusaf2eucataedxg4xe63d74u"
        mid = self.match(key, score=(1, 2), match_date=date(2023, 4, 26))
        self.db.execute("UPDATE core.provider_ids SET provider_key=%s WHERE entity_type='team' AND entity_id=%s",
                        (team, self.team[H]))
        self.load([(key, 2539539657, 47, 0, team, None, GOAL, "")], blank_position=True)
        self.assertEqual(self.labels(mid)[0][2], "J. Partanen")
        self.assertEqual(self.db.execute("SELECT period::text FROM core.shots WHERE match_id=%s", (mid,)).fetchone(),
                         ("second_half",))

    def test_two_goals_share_94_but_only_the_second_one_was_in_extra_time(self):
        key = "2m27tjy1o1v3xz13y7lt3pmok"
        mid = self.match(key, score=(3, 1), match_date=date(2023, 10, 17))
        self.db.execute("UPDATE core.provider_ids SET provider_key='7dzfjinlt32jdfda6jn4marhc' WHERE entity_type='team' AND entity_id=%s", (self.team[H],))
        team = "7dzfjinlt32jdfda6jn4marhc"
        rows = [(key, 2605055899, 94, 0, team, None, GOAL, "K. Murphy"), (key, 2605057159, 94, 0, team, None, GOAL, "")]
        self.load(rows, blank_position=True)
        self.assertEqual([r[2] for r in self.labels(mid)], ["K. Murphy", "L. Sinclair"])
        self.db.execute("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (mid,))
        self.load(rows, blank_position=True)
        self.assertEqual([r[2] for r in self.labels(mid)], ["K. Murphy", None])
        self.db.execute("UPDATE core.matches SET match_date=match_date-1 WHERE id=%s", (mid,))
        self.load([rows[0], (*rows[1][0:2], 96, *rows[1][3:])], blank_position=True)
        self.assertIsNone(self.labels(mid)[1][2])
