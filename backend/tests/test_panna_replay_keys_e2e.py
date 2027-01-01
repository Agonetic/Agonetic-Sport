"""On PostgreSQL 18, a replay must never choose one of two attempts sharing a provider key."""

from test_panna_halves_e2e import A, H, MISS, SAVED, OptaFilesCase, raw_file, shots_file


class ReplayKeys(OptaFilesCase):
    def setUp(self):
        super().setUp()
        self.mid = self.match("om", score=(0, 0))
        self.attempt = ("om", 1, 47, 2, H, "h1", MISS)
        self.rebound = ("om", 1, 47, 3, H, "h1", SAVED)
        self.action = ("om", 1, MISS, 1, 47, 2, H, "h1")
        self.files = self.dir / "run1"

    def snapshot(self):
        # Do not key by event ID. The two attempts we must preserve can have the same ID.
        rows = [self.db.execute(
            f"SELECT xmin::text, * FROM core.{name} WHERE season_id = 2026 AND match_id = %s ORDER BY {order}",
            (self.mid,)).fetchall() for name, order in (("shots", "shot_no"), ("match_actions", "ordinal"), ("match_events", "seq"))]
        return rows, self.db.execute("SELECT revision, updated_at FROM core.matches WHERE id=%s", (self.mid,)).fetchone()

    def replay(self, family, dry, *others):
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets
        return _replay_opta_match_facts_from_parquets(
            self.db, [(2026, self.mid, "om"), *others], replay_actions=family == "actions", replay_events=family == "events",
            replay_shots=family == "shots", allow_remote=False, dry_run=dry, scratch_dir=self.files)

    def rejected(self, family):
        before = self.snapshot(), self.state(self.mid)
        preview = self.replay(family, True)
        result = self.replay(family, False)
        with self.subTest(stage="stored facts"):
            self.assertEqual((self.snapshot(), self.state(self.mid)), before)
        with self.subTest(stage="preview"):
            self.assertEqual(preview[f"replayed_{family}_mids"], set())
            self.assertEqual(preview[f"simulated_{family}_by_sm"], {})
        with self.subTest(stage="applied"):
            self.assertEqual(result[f"replayed_{family}_mids"], set())

    def plan(self, *families):
        from vega.panna import ownership
        watch = {"om": {"h1", "h2"}}
        pq = ownership._load_joint_opta_parquets(
            scratch=self.files, allow_remote=False, needed_ev_omids=watch if "events" in families else {},
            needed_sh_omids=watch if "shots" in families else {},
            needed_ma_omids_by_comp={"Ligue_1": watch} if "actions" in families else {})
        return ownership._classify_joint_match_separation(
            self.db, 2026, self.mid, self.player["h1"], self.player["h2"], "h1", ["h2"], {}, {},
            self.team[H], self.team[A], {"om"}, "opta", {}, set(), joint_pq_data=pq)

    def apply_pair(self, plan):
        from vega.panna import ownership
        touched = set()
        with self.db.transaction(), self.db.cursor() as cur:
            result = ownership._apply_joint_opta_parquet_tx(
                cur, [(2026, self.mid, plan)], self.player["h1"], self.player["h2"], self.player["h1"],
                "h1", ["h2"], self.team, is_po_vs_po=True, shots_touched_out=touched)
        return result, touched

    def test_pair_split_preserves_unique_joined_details_without_lending_them(self):
        self.sync(events=[("om", "yellow_card", 52, 4, H, "h1", None)], shots=[("om", 2, 52, 6, H, "h1", SAVED)])
        old = self.match("old", days=11)
        self.key("match", "pitch-final", self.mid, provider="pitchapi")
        x = self.db.execute
        x("INSERT INTO core.match_redirects(old_match_id,match_id) VALUES (%s,%s)", (old, self.mid))
        x("UPDATE core.match_events SET minute_added=7 WHERE season_id=2026 AND match_id=%s", (self.mid,))
        x("UPDATE core.shots SET minute_added=7,is_inside_box=true WHERE season_id=2026 AND match_id=%s", (self.mid,))
        plan = self.plan("events", "shots")
        self.assertEqual(plan["mode"], "opta_parquet", plan)
        self.assertEqual(self.apply_pair(plan), ([(2026, self.mid)], {(2026, self.mid)}))
        self.assertEqual(x("SELECT minute_added FROM core.match_events WHERE season_id=2026 AND match_id=%s",
                           (self.mid,)).fetchall(), [(7,)])
        extras = "SELECT minute_added,is_inside_box,second FROM core.shots WHERE season_id=2026 AND match_id=%s"
        self.assertEqual(x(extras, (self.mid,)).fetchall(), [(7, True, 6)])
        shots_file(self.files / "opta_shot_events.parquet", [("om", 2, 52, 6, H, "h2", SAVED)])
        self.assertEqual(self.apply_pair(self.plan("events", "shots")), ([(2026, self.mid)], {(2026, self.mid)}))
        self.assertEqual(x(extras, (self.mid,)).fetchall(), [(None, None, 6)])

    def test_unchanged_replay_is_attested_without_invalidating_any_versions(self):
        self.sync(events=[("om", "substitution", 67, 0, H, "h1", "h2")])
        self.assertEqual(self.replay("events", False)["replayed_events_mids"], {self.mid})
        before = self.state(self.mid)
        self.assertEqual(self.replay("events", False)["replayed_events_mids"], {self.mid})
        self.assertEqual(self.state(self.mid), before)

    def test_a_replay_cannot_restore_an_opta_team_key_held_by_the_importer(self):
        from vega.panna.ingest import _opta_team_map
        from vega.panna.reconcile import record_review

        self.sync(shots=[self.attempt], raw=[self.action], events=[("om", "yellow_card", 47, 2, H, "h1", None)])
        record_review(self.db, "team", "opta", H, "Held", [self.team[H]], "REEP_KEY_CONFLICT")
        self.assertNotIn(H, _opta_team_map(self.db))
        self.db.execute("UPDATE core.shots SET x=80 WHERE match_id=%s", (self.mid,))
        for family in ("shots", "events", "actions"):
            with self.subTest(family=family):
                self.rejected(family)

    def test_an_operator_changing_the_player_during_the_scan_defers_the_replay(self):
        from unittest.mock import patch
        import psycopg
        from test_panna_halves_e2e import DSN
        from vega.panna.identity_cli import manage_entity_alias

        self.sync(shots=[self.attempt], raw=[self.action], events=[("om", "yellow_card", 47, 2, H, "h1", None)])
        original = psycopg.Cursor.execute
        owner = self.player["h1"]
        with psycopg.connect(DSN, autocommit=True) as operator:
            operator.execute("SET ROLE vega_collect")
            operator.execute("SET lock_timeout='2s'")
            for family, table in (("actions", "match_actions"), ("events", "match_events"), ("shots", "shots")):
                new = self.db.execute("INSERT INTO core.players(name) VALUES (%s) RETURNING id", (family,)).fetchone()[0]
                before = self.snapshot()
                changed = False

                def reassign(cur, query, *args, **kw):
                    nonlocal changed
                    if cur.connection is self.db and not changed and "FROM core.matches WHERE id = %s FOR NO KEY UPDATE" in str(query):
                        changed = True
                        manage_entity_alias(operator, entity_type="player", target_id=owner, replace_wrong_keys=["opta:h1"])
                        manage_entity_alias(operator, entity_type="player", target_id=new, set_provider_ids=["opta:h1"])
                    return original(cur, query, *args, **kw)

                with self.subTest(family=family), patch.object(psycopg.Cursor, "execute", reassign):
                    result = self.replay(family, False)
                    self.assertTrue(changed)
                    self.assertEqual(result[f"replayed_{family}_mids"], set())
                    self.assertEqual(self.snapshot(), before)
                owner = new
                self.assertEqual(self.replay(family, False)[f"replayed_{family}_mids"], {self.mid})
                self.assertEqual(self.db.execute(f"SELECT player_id FROM core.{table} WHERE match_id=%s", (self.mid,)).fetchall(),
                                 [(owner,)])

    def test_whole_replay_reads_the_original_order_before_sorting(self):
        self.sync(shots=[("om", 1, 49, 1, H, "h1", MISS), ("om", 2, 46, 2, H, "h2", SAVED)])
        before = {1: (2, "first_half"), 2: (1, "second_half")}
        self.assertEqual(self.shots(self.mid), before)
        self.assertEqual(self.replay("shots", False)["replayed_shots_mids"], {self.mid})
        self.assertEqual(self.shots(self.mid), before)

    def test_a_matching_key_or_minute_cannot_clear_a_known_actor(self):
        from test_panna_halves_e2e import events_file

        sub = ("om", "substitution", 60, 2, H, "h1", "h3")
        self.sync(shots=[self.attempt], raw=[self.action], events=[sub])
        self.assertEqual(self.db.execute("""SELECT related_player_id FROM core.match_events
                        WHERE season_id=2026 AND match_id=%s""", (self.mid,)).fetchall(), [(self.player["h3"],)])
        valid = self.plan("events", "actions", "shots")
        self.assertEqual(valid["mode"], "opta_parquet")
        for actor in (None, "not-linked"):
            with self.subTest(actor=actor), self.db.transaction(force_rollback=True):
                shots_file(self.files / "opta_shot_events.parquet", [(*self.attempt[:5], actor, MISS)])
                raw_file(self.files / "events_Ligue_1.parquet", [(*self.action[:-1], actor)])
                events_file(self.files / "opta_events.parquet", [(*sub[:-1], actor)])
                for family in ("events", "shots", "actions"):
                    with self.db.transaction(force_rollback=True):
                        self.rejected(family)
                shots_file(self.files / "opta_shot_events.parquet", [self.attempt])
                raw_file(self.files / "events_Ligue_1.parquet", [self.action])
                self.assertEqual(self.plan("events", "actions", "shots")["mode"], "unseparable")
                row = valid["pq_ev"][0]
                before = self.snapshot()
                self.assertEqual(self.apply_pair(dict(valid, pq_ev=[(*row[:7], actor, *row[8:])])), ([], set()))
                self.assertEqual(self.snapshot(), before)
        shots_file(self.files / "opta_shot_events.parquet", [(*self.attempt[:5], "h2", MISS)])
        raw_file(self.files / "events_Ligue_1.parquet", [(*self.action[:-1], "h2")])
        events_file(self.files / "opta_events.parquet", [(*sub[:-1], "h2")])
        for family in ("events", "shots", "actions"):
            self.assertEqual(self.replay(family, False)[f"replayed_{family}_mids"], {self.mid})
        self.assertEqual(self.db.execute("""SELECT e.related_player_id,s.player_id,a.player_id FROM core.match_events e
                 JOIN core.shots s USING(season_id, match_id) JOIN core.match_actions a USING(season_id, match_id)
                 WHERE e.season_id=2026 AND e.match_id=%s""", (self.mid,)).fetchall(), [(self.player["h2"],)*3])

    def test_a_pair_repair_needs_more_than_identity_and_event_keys(self):
        import pyarrow.parquet as pq

        self.sync(shots=[self.attempt], raw=[self.action])
        full = self.plan("actions", "shots")
        self.assertEqual(full["mode"], "opta_parquet")
        for path, target, fields in (
            ("events_Ligue_1.parquet", "pq_ma", {"team_id": 1, "minute": 9, "type_id": 7}),
            ("opta_shot_events.parquet", "pq_sh", {"team_id": 3, "minute": 5, "type_id": 14, "xg": 9}),
        ):
            file = self.files / path
            table = pq.read_table(file)
            for field, column in fields.items():
                with self.subTest(path=path, field=field), self.db.transaction(force_rollback=True):
                    pq.write_table(table.drop_columns([field]), file)
                    plan = self.plan("actions", "shots")
                    row = list(full[target][0])
                    row[column] = None
                    before = self.snapshot()
                    self.assertEqual(self.apply_pair({**full, target: [tuple(row)]}), ([], set()))
                    self.assertEqual(self.snapshot(), before)
                    self.assertEqual(plan["mode"], "unseparable")
            pq.write_table(table, file)

    def test_competition_alias_files_must_agree_before_reassigning_an_action(self):
        from vega.panna.ownership import _load_joint_opta_parquets

        self.sync(raw=[self.action])
        self.db.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                        SELECT 'competition','opta','Earlier',competition_id,false
                        FROM core.competition_seasons WHERE id=%s""", (self.ed,))
        watch = {"om": {"h1", "h2"}}

        def joint_rows():
            return _load_joint_opta_parquets(scratch=self.files, allow_remote=False, needed_ev_omids={},
                       needed_sh_omids={}, needed_ma_omids_by_comp={"Earlier": watch,"Ligue_1": watch})["ma_rows"].get("om", [])

        old = self.files / "events_Earlier.parquet"
        current = self.files / "events_Ligue_1.parquet"
        corrected = (*self.action[:-1], "h2")
        for early, later in ((corrected, self.action), (self.action, corrected)):
            with self.subTest(early=early[-1]):
                raw_file(old, [early])
                raw_file(current, [later])
                self.rejected("actions")
                self.assertEqual(joint_rows(), [])
        raw_file(old, [corrected])
        for fallback in (False, True):
            if fallback:
                current.unlink()
            self.assertEqual(len(joint_rows()), 1)
            self.assertEqual(self.replay("actions", False)["replayed_actions_mids"], {self.mid})
            self.assertEqual(self.db.execute("""SELECT player_id FROM core.match_actions
                    WHERE season_id=2026 AND match_id=%s""", (self.mid,)).fetchall(), [(self.player["h2"],)])

    def test_joint_order_includes_the_other_teams_shots(self):
        self.sync(shots=[("om", 1, 49, 1, H, "h1", MISS), ("om", 2, 46, 2, A, "a1", SAVED)])
        before = {1: (2, "first_half"), 2: (1, "second_half")}
        self.assertEqual(self.shots(self.mid), before)
        self.assertEqual(self.apply_pair(self.plan("shots")), ([(2026, self.mid)], {(2026, self.mid)}))
        self.assertEqual(self.shots(self.mid), before)

    def test_a_joint_replay_keeps_the_shootout_sequence_and_its_kicks(self):
        from test_panna_shoot_outs_e2e import kicks

        self.sync(shots=kicks("om", "H+ A- H+ A- H+ A-"))
        expected = {50 + pos: (pos + 1, "penalties") for pos in range(6)}
        self.assertEqual(self.shots(self.mid), expected)
        for _ in range(2):
            self.assertEqual(self.apply_pair(self.plan("shots"))[0], [(2026, self.mid)])
            self.assertEqual(self.shots(self.mid), expected)

    def legacy_shootout(self, *withheld):
        from test_panna_shoot_outs_e2e import kicks

        self.db.execute("""UPDATE core.matches SET home_penalty_score=3, away_penalty_score=0,
                           home_score_et=0, away_score_et=0, home_score_90=0, away_score_90=0
                           WHERE season_id=2026 AND id=%s""", (self.mid,))
        shots = kicks("om", "H+ A- H+ A- H+ A-")
        shots[2] = (*shots[2][:5], "h4", *shots[2][6:])
        self.sync(shots=shots)
        # A database rollback does not undo a previous subtest's Parquet edit.
        self.files = self.dir / f"run{self.run_number}"
        for i, (_, key, minute, second, side, actor, kind, *_) in enumerate(shots, 1):
            held = key in withheld
            self.db.execute("""INSERT INTO core.match_actions(season_id, match_id, ordinal,
                event_id, team_id, player_id, source_player_key, minute, second, type_code, period_code, x, y)
                VALUES (2026,%s,%s,%s,%s,%s,%s,%s,%s,%s,5,90,50)""",
                (self.mid, i, key, self.team[side], None if held else self.player[actor], actor if held else None,
                 minute, second, kind))
        self.db.execute("UPDATE core.shots SET second=NULL WHERE season_id=2026 AND match_id=%s", (self.mid,))
        return shots

    def test_player_correction_keeps_verified_kicks_with_legacy_seconds_and_unlinked_actions(self):
        for held in ((50,), (50, 51)):
            with self.subTest(held=held), self.db.transaction(force_rollback=True):
                self.legacy_shootout(*held)
                expected = {50 + pos: (pos + 1, "penalties") for pos in range(6)}
                self.assertEqual(self.shots(self.mid), expected)
                before, _ = self.snapshot()
                for _ in range(2):
                    plan = self.plan("shots")
                    self.assertEqual(plan["mode"], "opta_parquet", plan)
                    self.assertEqual(self.apply_pair(plan), ([(2026, self.mid)], {(2026, self.mid)}))
                    self.assertEqual(self.shots(self.mid), expected)
                    after, _ = self.snapshot()
                    self.assertEqual(after[0][1:], before[0][1:])
                    self.assertEqual(after[1:], before[1:])

    def test_legacy_replay_cannot_borrow_a_kick_from_a_different_shot_or_taker(self):
        shots = self.legacy_shootout(50, 51)
        self.db.execute("""UPDATE core.shots SET period='extra_time' WHERE season_id=2026
                           AND match_id=%s AND provider_shot_key='50'""", (self.mid,))
        original = self.shots(self.mid)
        for field, value in ((2, 122), (3, 10), (4, H), (5, "a3"), (6, SAVED), (7, "OpenPlay"), (8, True)):
            with self.subTest(field=field), self.db.transaction(force_rollback=True):
                attempts = list(shots)
                attempts[1] = (*shots[1][:field], value, *shots[1][field + 1:])
                shots_file(self.files / "opta_shot_events.parquet", attempts)
                self.assertEqual(self.apply_pair(self.plan("shots"))[0], [(2026, self.mid)])
                self.assertEqual(self.shots(self.mid), original)
        shots_file(self.files / "opta_shot_events.parquet", shots)
        for conflict in ("second=10", "type_code=15", "x=30", "source_player_key='a3'"):
            with self.subTest(conflict=conflict), self.db.transaction(force_rollback=True):
                self.db.execute("UPDATE core.match_actions SET " + conflict + " WHERE event_id=51")
                self.assertEqual(self.apply_pair(self.plan("shots"))[0], [(2026, self.mid)])
                self.assertEqual(self.shots(self.mid), original)
        self.assertEqual(self.apply_pair(self.plan("shots"))[0], [(2026, self.mid)])
        self.assertEqual(self.shots(self.mid)[50], (1, "penalties"))

    def test_player_correction_neither_invents_nor_loses_a_kick_when_a_teammate_is_disputed(self):
        for held, change in (
            ((50,), "other_taker"), ((50,), "no_taker"), ((50,), "different_location"), ((50,), "other_action"),
            ((50, 51), "other_profile"), ((50, 51), "other_second"), ((50, 51), "other_action"),
            ((50, 51, 52, 53, 54), "other_action"), ((50, 51, 52, 53, 54), "other_second"),
        ):
            for prior in ("penalties", "extra_time"):
                with self.subTest(change=change, prior=prior), self.db.transaction(force_rollback=True):
                    shots = self.legacy_shootout(*held)
                    self.db.execute("""UPDATE core.shots SET period=%s WHERE season_id=2026
                                     AND match_id=%s AND provider_shot_key='50'""", (prior, self.mid))
                    if change in ("other_taker", "no_taker"):
                        shots[1] = (*shots[1][:5], "a3" if change == "other_taker" else None, *shots[1][6:])
                        shots_file(self.files / "opta_shot_events.parquet", shots)
                    elif change == "other_profile":
                        self.db.execute("""UPDATE core.shots SET player_id=%s WHERE season_id=2026
                            AND match_id=%s AND provider_shot_key='51'""", (self.player["a3"], self.mid))
                    else:
                        correction = {"different_location": "x=30", "other_second": "second=10",
                                      "other_action": "source_player_key='a3'"}[change]
                        self.db.execute("UPDATE core.match_actions SET " + correction + " WHERE event_id=51")
                    expected = self.shots(self.mid)
                    before, _ = self.snapshot()
                    self.apply_pair(self.plan("shots"))
                    self.assertEqual(self.shots(self.mid), expected)
                    after, _ = self.snapshot()
                    self.assertEqual(after[0][1:], before[0][1:])
                    self.assertEqual(after[1:], before[1:])

    def test_a_partial_replay_never_replaces_a_kick_that_conflicts_with_its_own_action(self):
        shots = self.legacy_shootout(50, 51)
        for field, value in ((2, 127), (3, 10), (4, A), (6, MISS), (7, "OpenPlay"), (8, True)):
            with self.subTest(field=field), self.db.transaction(force_rollback=True):
                attempts = list(shots)
                attempts[0] = (*shots[0][:field], value, *shots[0][field + 1:])
                shots_file(self.files / "opta_shot_events.parquet", attempts)
                before = self.snapshot()
                plan = self.plan("shots")
                self.assertEqual(plan["mode"], "unseparable", plan)
                self.assertEqual(self.snapshot(), before)
        shots_file(self.files / "opta_shot_events.parquet", shots)
        plan = self.plan("shots")
        for table, assignment in (("shots", "second=7"), ("shots", "situation='regular_play'"),
                                  ("shots", "is_own_goal=true"), ("shots", "is_blocked=true"),
                                  ("match_actions", "second=7"), ("match_actions", "x=72"),
                                  ("match_actions", "source_player_key='h2'")):
            with self.subTest(table=table, change=assignment), self.db.transaction(force_rollback=True):
                selector = "event_id=50" if table == "match_actions" else "provider_shot_key='50'"
                self.db.execute(f"UPDATE core.{table} SET {assignment} WHERE season_id=2026 AND {selector}")
                before = self.snapshot()
                self.assertEqual(self.apply_pair(plan), ([], set()))
                self.assertEqual(self.snapshot(), before)

    def test_a_partial_action_sheet_cannot_downgrade_or_guess_a_missing_kicker(self):
        for held, prior in (((50, 51), "penalties"), ((50, 51, 52, 53, 54), "extra_time")):
            for collision in (False, True):
                with self.subTest(prior=prior, collision=collision), self.db.transaction(force_rollback=True):
                    self.legacy_shootout(*held)
                    self.db.execute("""UPDATE core.shots SET period=%s WHERE season_id=2026
                                     AND match_id=%s AND provider_shot_key='50'""", (prior, self.mid))
                    plan = self.plan("shots")
                    if collision:
                        self.db.execute("""INSERT INTO core.match_actions(season_id, match_id, ordinal,
                                event_id, team_id, minute, second, type_code, period_code)
                            VALUES (2026,%s,100,50,%s,120,0,1,5)""", (self.mid, self.team[H]))
                    else:
                        self.db.execute("DELETE FROM core.match_actions WHERE season_id=2026 AND event_id=50")
                    before = self.snapshot()
                    self.assertEqual(self.plan("shots")["mode"], "unseparable")
                    self.assertEqual(self.apply_pair(plan), ([], set()))
                    self.assertEqual(self.snapshot(), before)

    def test_a_missing_or_reassigned_raw_taker_cannot_move_a_kick_between_phases(self):
        for held, prior in (((50, 51), "penalties"), ((50, 51, 52, 53, 54), "extra_time")):
            with self.subTest(prior=prior), self.db.transaction(force_rollback=True):
                attempts = self.legacy_shootout(*held)
                self.db.execute("""UPDATE core.shots SET period=%s WHERE season_id=2026
                                  AND match_id=%s AND provider_shot_key='50'""", (prior, self.mid))
                plan = self.plan("shots")
                actor = self.player[attempts[0][5]]
                for pid, source, tick, coord in ((None, None, 0, 90), (self.player["h3"], None, 0, 90),
                                                  (actor, "h3", 0, 90), (actor, None, 7, 90), (actor, None, 0, 62)):
                    with self.subTest(pid=pid, source=source, tick=tick, x=coord), self.db.transaction(force_rollback=True):
                        self.db.execute("""UPDATE core.match_actions SET player_id=%s, source_player_key=%s, second=%s, x=%s
                                          WHERE season_id=2026 AND match_id=%s AND event_id=50""",
                                        (pid, source, tick, coord, self.mid))
                        before = self.snapshot()
                        self.assertEqual(self.plan("shots")["mode"], "unseparable")
                        self.assertEqual(self.apply_pair(plan), ([], set()))
                        self.assertEqual(self.snapshot(), before)
                self.db.execute("""UPDATE core.match_actions SET player_id=%s, source_player_key=NULL
                                  WHERE season_id=2026 AND match_id=%s AND event_id=50""", (actor, self.mid))
                self.assertEqual(self.apply_pair(plan)[0], [(2026, self.mid)])
                self.assertEqual(self.shots(self.mid)[50][1], "penalties")

    def test_a_player_link_does_not_override_a_disputed_shootout_club(self):
        attempts = self.legacy_shootout(50, 51)
        plan = self.plan("shots")
        for actor in (None, self.player[attempts[0][5]]):
            with self.subTest(actor=actor), self.db.transaction(force_rollback=True):
                self.db.execute("""UPDATE core.match_actions SET player_id=%s, source_player_key=%s,
                     source_team_key='other' WHERE season_id=2026 AND match_id=%s AND event_id=50""",
                     (actor, attempts[0][5] if actor is None else None, self.mid))
                before = self.snapshot()
                self.assertEqual(self.apply_pair(plan), ([], set()))
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.plan("shots")["mode"], "unseparable")
        self.assertEqual(self.apply_pair(plan)[0], [(2026, self.mid)])

    def test_a_partial_replay_cannot_borrow_a_clock_from_another_disputed_club(self):
        self.legacy_shootout(50, 51)
        self.db.execute("""UPDATE core.shots SET period='extra_time' WHERE season_id=2026
                        AND match_id=%s AND provider_shot_key='50'""", (self.mid,))
        plan = self.plan("shots")
        with self.db.transaction(force_rollback=True):
            self.db.execute("""UPDATE core.match_actions SET source_team_key='other'
                            WHERE season_id=2026 AND match_id=%s AND event_id=51""", (self.mid,))
            self.apply_pair(plan)
            self.assertEqual(self.shots(self.mid)[50][1], "extra_time")
        self.assertEqual(self.apply_pair(plan)[0], [(2026, self.mid)])
        self.assertEqual(self.shots(self.mid)[50][1], "penalties")

    def test_replays_distinguish_unknown_seconds_from_the_start_of_a_minute(self):
        self.sync(shots=[("om", 1, 47, None, H, "h1", MISS), ("om", 2, 47, 0, H, "h2", MISS)],
                  raw=[self.action, ("om", 2, MISS, 1, 47, 2, H, "h2")])
        self.assertEqual(self.replay("shots", False)["replayed_shots_mids"], {self.mid})
        with self.subTest(replay="whole"):
            self.assertEqual(self.shots(self.mid), {1: (1, "first_half"), 2: (2, None)})
        self.assertEqual(self.apply_pair(self.plan("shots", "actions"))[0], [(2026, self.mid)])
        self.assertEqual(self.shots(self.mid), {1: (1, "first_half"), 2: (2, None)})

    def test_joint_order_never_creates_false_periods_by_omitting_a_second_clock_reset(self):
        self.sync(shots=[("om", 1, 49, 1, H, "h1", MISS), ("om", 2, 47, 2, A, "a1", SAVED),
                         ("om", 3, 46, 1, H, "h2", SAVED)])
        self.assertEqual(self.apply_pair(self.plan("shots"))[0], [(2026, self.mid)])
        self.assertEqual([half for _, half in self.shots(self.mid).values()], [None, None, None])

    def test_duplicate_in_a_new_file_never_overwrites_a_unique_stored_attempt(self):
        self.sync(shots=[self.attempt])
        shots_file(self.files / "opta_shot_events.parquet", [self.attempt, self.rebound])
        self.rejected("shots")

    def test_unkeyed_shot_file_is_not_proof_of_a_replacement(self):
        self.sync(shots=[self.attempt])
        shots_file(self.files / "opta_shot_events.parquet", [("om", None, 47, 3, H, "h1", SAVED)])
        with self.subTest(path="joint"):
            self.assertEqual(self.plan("shots")["mode"], "unseparable")
        self.rejected("shots")

    def test_incoming_foreign_shot_key_does_not_make_the_match_unreplayable(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        self.sync(shots=[self.attempt])
        path = self.files / "opta_shot_events.parquet"
        shots_file(path, [self.attempt, ("om", 2, 48, 3, H, "h2", SAVED)])
        rows = pq.read_table(path)
        pq.write_table(rows.set_column(rows.schema.get_field_index("event_id"), "event_id", pa.array(["1", "s_2"])), path)
        with self.subTest(path="joint"):
            self.assertEqual(self.plan("shots")["mode"], "unseparable")
        self.rejected("shots")

    def test_unkeyed_raw_actions_keep_separate_ordinals_on_a_whole_replay(self):
        self.sync(raw=[self.action, ("om", None, SAVED, 1, 48, 3, H, "h2"), ("om", None, MISS, 2, 62, 3, A, "a1")])
        for dry in (True, False):
            self.assertEqual(self.replay("actions", dry)["replayed_actions_mids"], {self.mid})
        self.assertEqual(self.db.execute(
            "SELECT event_id, minute FROM core.match_actions WHERE season_id=2026 AND match_id=%s ORDER BY ordinal",
            (self.mid,)).fetchall(), [(1, 47), (None, 48), (None, 62)])

    def test_whole_replay_cannot_silently_drop_unkeyed_raw_actions(self):
        self.sync(raw=[self.action, ("om", None, SAVED, 1, 48, 3, H, "h2")])
        self.assertEqual(len(self.snapshot()[0][1]), 2)
        raw_file(self.files / "events_Ligue_1.parquet", [self.action])
        self.rejected("actions")

    def test_joint_planning_rejects_a_duplicate_before_touching_other_families(self):
        self.sync(shots=[self.attempt, self.rebound], raw=[self.action])
        plan = self.plan("shots", "actions")
        before = self.snapshot()
        if plan["mode"] == "opta_parquet":
            self.apply_pair(plan)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(plan["mode"], "unseparable")

    def test_incomplete_event_plan_cannot_delete_a_card_or_rewrite_the_other_families(self):
        self.sync(shots=[self.attempt], raw=[self.action], events=[("om", "yellow_card", 22, 1, H, "h1", None)])
        plan = self.plan("shots", "actions", "events")
        self.assertEqual(plan["mode"], "opta_parquet")
        self.assertTrue(plan["pq_ev"])
        before = self.snapshot()
        self.assertEqual(self.apply_pair(dict(plan, pq_ev=[])), ([], set()))
        self.assertEqual(self.snapshot(), before)

    def test_a_partial_nonempty_event_file_cannot_erase_the_other_players_card(self):
        from test_panna_halves_e2e import events_file

        cards = [("om", "yellow_card", 22, 1, H, "h1", None), ("om", "yellow_card", 68, 3, H, "h2", None)]
        self.sync(shots=[self.attempt], raw=[self.action], events=cards)
        plan = self.plan("shots", "actions", "events")
        self.assertEqual(plan["mode"], "opta_parquet")
        self.assertEqual(len(plan["pq_ev"]), 2)
        before = self.snapshot()
        for incomplete in (plan["pq_ev"][:1], plan["pq_ev"][:1] * 2):
            with self.subTest(length=len(incomplete)):
                self.assertEqual(self.apply_pair(dict(plan, pq_ev=incomplete)), ([], set()))
                self.assertEqual(self.snapshot(), before)
        events_file(self.files / "opta_events.parquet", cards[:1])
        with self.subTest(stage="plan"):
            self.assertEqual(self.plan("shots", "actions", "events")["mode"], "unseparable")
        self.rejected("events")

    def test_an_incorrect_assist_link_does_not_make_a_teammates_goal_part_of_the_replacement(self):
        self.sync(events=[("om", "yellow_card", 22, 1, H, "h1", None), ("om", "goal", 68, 3, H, "h3", None)])
        self.assertEqual(self.db.execute(
            """UPDATE core.match_events SET related_player_id=%s
               WHERE season_id=2026 AND match_id=%s AND event_type='goal' AND player_id=%s""",
            (self.player["h1"], self.mid, self.player["h3"])).rowcount, 1)
        plan = self.plan("events")
        self.assertEqual(plan["mode"], "opta_parquet")
        self.assertEqual(self.apply_pair(plan), ([(2026, self.mid)], set()))
        self.assertEqual(self.db.execute(
            """SELECT event_type::text, minute, player_id, related_player_id FROM core.match_events
               WHERE season_id=2026 AND match_id=%s ORDER BY minute""", (self.mid,)).fetchall(),
            [("yellow_card", 22, self.player["h1"], None), ("goal", 68, self.player["h3"], None)])

    def test_joint_replay_must_not_add_an_unkeyed_action_that_blocks_the_next_replay(self):
        self.sync(raw=[self.action])
        raw_file(self.files / "events_Ligue_1.parquet", [self.action, ("om", None, SAVED, 1, 48, 3, H, "h2")])
        self.assertEqual(self.plan("actions")["mode"], "unseparable")

    def test_joint_action_collision_with_a_third_party_is_rejected(self):
        self.sync(raw=[self.action, ("om", 2, SAVED, 2, 55, 11, A, "a1")])
        raw_file(self.files / "events_Ligue_1.parquet", [self.action, ("om", 2, SAVED, 2, 55, 11, H, "h2")])
        self.assertEqual(self.plan("actions")["mode"], "unseparable")

    def test_whole_replay_never_collapses_two_attempts(self):
        self.sync(shots=[self.attempt, self.rebound], raw=[self.action])
        self.assertEqual(self.db.execute(
            "SELECT outcome::text, period FROM core.shots WHERE season_id=2026 AND match_id=%s ORDER BY shot_no",
            (self.mid,)).fetchall(), [("miss", None), ("saved", None)])
        self.rejected("shots")

    def test_joint_writer_never_deletes_the_pair_before_checking_its_plan(self):
        from vega.panna.ownership import _scan_opta_shots_for_omids
        self.sync(shots=[self.attempt, self.rebound], raw=[self.action])
        path = self.files / "opta_shot_events.parquet"
        _, by_match, _ = _scan_opta_shots_for_omids(path, {"om": {"h1", "h2"}})
        before = self.snapshot()
        result = self.apply_pair(dict(mode="opta_parquet", needs_ma=False, needs_ev=False, needs_sh=True, pq_sh=by_match["om"]))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(result, ([], set()))

    def test_repeated_key_outside_the_two_players_cannot_be_hidden_by_filtering(self):
        self.sync(shots=[self.attempt])
        # Include the third player's row first, so that last-owner-wins would accept the pair.
        shots_file(self.files / "opta_shot_events.parquet", [("om", 1, 93, 10, A, "a1", SAVED), self.attempt])
        self.assertEqual(self.plan("shots")["mode"], "unseparable")

    def test_stored_duplicate_is_not_an_authorization_to_delete_an_attempt(self):
        self.sync(shots=[self.attempt, self.rebound])
        shots_file(self.files / "opta_shot_events.parquet", [self.attempt])
        with self.subTest(path="joint"):
            self.assertEqual(self.plan("shots")["mode"], "unseparable")
        self.rejected("shots")

    def test_partial_file_cannot_erase_a_distinct_stored_shot(self):
        self.sync(shots=[self.attempt, ("om", 2, 48, 3, H, "h2", SAVED)])
        shots_file(self.files / "opta_shot_events.parquet", [self.attempt])
        with self.subTest(path="joint"):
            self.assertEqual(self.plan("shots")["mode"], "unseparable")
        self.rejected("shots")

    def test_partial_file_cannot_erase_a_distinct_stored_action(self):
        self.sync(raw=[self.action, ("om", 2, SAVED, 1, 48, 3, H, "h2")])
        raw_file(self.files / "events_Ligue_1.parquet", [self.action])
        with self.subTest(path="joint"):
            self.assertEqual(self.plan("actions")["mode"], "unseparable")
        self.rejected("actions")

    def test_joint_action_without_a_player_is_not_a_replacement_for_a_players_action(self):
        self.sync(raw=[self.action, ("om", 2, SAVED, 1, 48, 3, H, "h2")])
        raw_file(self.files / "events_Ligue_1.parquet", [self.action, ("om", 2, SAVED, 1, 48, 3, H, None)])
        self.assertEqual(self.plan("actions")["mode"], "unseparable")

    def test_joint_writer_preserves_a_duplicate_shot_that_arrived_after_collection(self):
        self.sync(shots=[self.attempt])
        plan = self.plan("shots")
        self.assertEqual(plan["mode"], "opta_parquet")
        self.sync(shots=[self.attempt, self.rebound])
        before = self.snapshot()
        self.assertEqual(len(before[0][0]), 2)
        self.assertEqual(self.apply_pair(plan), ([], set()))
        self.assertEqual(self.snapshot(), before)

    def test_joint_writer_preserves_a_duplicate_action_that_arrived_after_collection(self):
        self.sync(raw=[self.action])
        plan = self.plan("actions")
        self.assertEqual(plan["mode"], "opta_parquet")
        self.sync(raw=[self.action, ("om", 1, SAVED, 1, 48, 3, H, "h2")])
        before = self.snapshot()
        self.assertEqual(len(before[0][1]), 2)
        self.assertEqual(self.apply_pair(plan), ([], set()))
        self.assertEqual(self.snapshot(), before)

    def test_a_replacement_cannot_take_a_third_players_key(self):
        self.sync(shots=[self.attempt, ("om", 2, 67, 1, A, "a1", MISS)])
        shots_file(self.files / "opta_shot_events.parquet", [("om", 2, 47, 2, H, "h1", MISS)])
        self.assertEqual(self.plan("shots")["mode"], "unseparable")

    def test_duplicate_raw_action_cannot_supply_a_replay_or_a_joint_owner(self):
        self.sync(raw=[self.action])
        raw_file(self.files / "events_Ligue_1.parquet", [("om", 1, SAVED, 2, 47, 3, A, "a1"), self.action])
        with self.subTest(path="joint"):
            self.assertEqual(self.plan("actions")["mode"], "unseparable")
        self.rejected("actions")

    def test_stored_action_collision_is_preserved_in_preview_and_write(self):
        self.sync(raw=[self.action, ("om", 1, SAVED, 2, 47, 3, H, "h1")])
        self.assertEqual(len(self.snapshot()[0][1]), 2)
        raw_file(self.files / "events_Ligue_1.parquet", [self.action])
        with self.subTest(path="joint"):
            self.assertEqual(self.plan("actions")["mode"], "unseparable")
        self.rejected("actions")

    def test_duplicate_in_one_match_does_not_block_another_match_with_that_key(self):
        other = self.match("other", score=(0, 0), days=5)
        self.sync(shots=[self.attempt, ("other", 1, 65, 0, A, "a1", SAVED), self.rebound],
                  events=[("om", "yellow_card", 22, 1, H, "h1", None)], raw=[self.action])
        before = self.snapshot()
        for dry in (True, False):
            with self.subTest(dry=dry):
                replay = self.replay("shots", dry, (2026, other, "other"))
                self.assertEqual(replay["replayed_shots_mids"], {other})
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.shots(other), {1: (1, "second_half")})

    def test_a_valid_joint_replay_reattributes_only_the_selected_player(self):
        self.sync(shots=[self.attempt, ("om", 2, 67, 1, A, "a1", MISS)])
        shots_file(self.files / "opta_shot_events.parquet", [("om", 1, 47, 2, H, "h2", MISS), ("om", 2, 67, 1, A, "a1", MISS)])
        plan = self.plan("shots")
        self.assertEqual(plan["mode"], "opta_parquet")
        self.assertEqual(self.apply_pair(plan), ([(2026, self.mid)], {(2026, self.mid)}))
        self.assertEqual(self.db.execute(
            "SELECT provider_shot_key, player_id FROM core.shots WHERE season_id=2026 AND match_id=%s ORDER BY provider_shot_key",
            (self.mid,)).fetchall(), [("1", self.player["h2"]), ("2", self.player["a1"])])
