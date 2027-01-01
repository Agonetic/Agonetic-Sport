"""Apply the event, shot and action files to the same disposable Opta matches."""

from test_panna_extra_time_e2e import CupFilesCase, card, goal, shot
from test_panna_halves_e2e import A, CARD, H, MISS, events_file, figures_file, raw_file, shots_file


class EventEvidence(CupFilesCase):
    def test_an_unclocked_or_ambiguous_kick_cannot_erase_a_reported_duration(self):
        from vega.panna.extra_time import repair_opta_extra_time

        for i, minute in enumerate((None, 110)):
            key = f"unknown{i}"
            mid = self.match(key, days=i + 2, competition_season_id=self.ed,
                             home_score_90=1, away_score_90=1, home_score_et=1, away_score_et=1)
            self.sync(events=[goal(key, 30, H, "h1"), goal(key, 80, A, "a1")])
            self.db.execute("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, period, minute, outcome, situation)
                               VALUES (2026, %s, %s, 1, 'penalties', %s, 'miss', 'penalty')""",
                            (mid, self.team[H], minute))
            before = self.state(mid)
            with self.subTest(minute=minute):
                for preview in (True, False):
                    self.assertEqual(repair_opta_extra_time(self.db, dry_run=preview)["matches"], 0)
                self.assertEqual(self.state(mid), before)
                self.assertEqual(self.scores(mid), ((1, 1),) * 3)

    def test_repair_after_a_historical_deletion_revisits_the_card_and_attempt(self):
        from vega.panna.extra_time import repair_opta_extra_time

        mid = self.match("gone", days=2, competition_season_id=self.ed)
        self.sync(events=[goal("gone", 30, H, "h1"), goal("gone", 80, A, "a1"), card("gone", 104)],
                  raw=[("gone", 4, CARD, 3, 104, 0, H, "h4")], shots=[shot("gone", 203, 104, H, "h3", MISS)])
        self.assertEqual(self.scores(mid), ((1, 1),) * 3)
        self.assertEqual((self.events(mid)[-1][2], self.shots(mid)[203][1]), ("extra_time",) * 2)
        self.db.execute("UPDATE core.match_actions SET type_code=43 WHERE season_id=2026 AND match_id=%s", (mid,))
        before = self.state(mid)
        self.assertEqual(repair_opta_extra_time(self.db, dry_run=True)["matches"], 1)
        self.assertEqual(self.state(mid), before)
        self.assertEqual(repair_opta_extra_time(self.db)["matches"], 1)
        self.assertEqual(self.scores(mid), self.as_filed(1, 1))
        self.assertNotEqual(self.events(mid)[-1][2], "extra_time")
        self.assertNotEqual(self.shots(mid)[203][1], "extra_time")
        self.assertEqual(repair_opta_extra_time(self.db, dry_run=True)["matches"], 0)

    def test_a_withdrawn_row_does_not_make_an_ambiguous_late_card_proof_of_extra_time(self):
        from vega.panna.extra_time import repair_opta_extra_time

        cases = {"deleted": 43, "withdrawn": 84, "unknown": None, "earlypass": 1}
        mids = {key: self.match(key, days=i + 2, competition_season_id=self.ed) for i, key in enumerate(cases)}
        events = [event for key in cases for event in (goal(key, 30, H, "h1"), goal(key, 80, A, "a1"), card(key, 108))]
        self.sync(events=events, raw=[(key, 10 + i, kind, 2 if key == "earlypass" else 3, 91, 0, H, "h2")
                                      for i, (key, kind) in enumerate(cases.items())])
        for key, mid in mids.items():
            with self.subTest(key=key):
                self.assertEqual(self.scores(mid), self.as_filed(1, 1))
        self.assertEqual(repair_opta_extra_time(self.db, dry_run=True)["matches"], 0)

    def test_withdrawal_of_the_only_extra_play_revisits_inferred_but_not_reported_duration(self):
        from vega.panna.extra_time import repair_opta_extra_time

        cases = {"pass": 1, "card": CARD, "other": 1, "given": CARD, "late": 1}
        mids = {key: self.match(key, days=i + 2, competition_season_id=self.ed,
                                **(dict(home_score_90=1, away_score_90=1, home_score_et=1, away_score_et=1)
                                   if key == "given" else {})) for i, key in enumerate(cases)}
        events = [event for key in cases for event in (goal(key, 30, H, "h1"), goal(key, 80, A, "a1"))]
        events.extend(card(key, 104) for key in ("card", "given"))
        events.append(card("late", 118))
        raw = [(key, 100 + i, kind, 3, 104, 0, H, "h4") for i, (key, kind) in enumerate(cases.items())]
        other = ("other", 222, 1, 4, 113, 0, H, "h2")
        self.sync(events=events, raw=[*raw, other])
        for mid in mids.values():
            self.assertEqual(self.scores(mid), ((1, 1),) * 3)
        self.assertIsNone(self.db.execute("SELECT computed_extra_time FROM core.matches WHERE id=%s",
                                         (mids["given"],)).fetchone()[0])
        removed = [(k, eid, 84 if k == "pass" else 43, *rest) for k, eid, _, *rest in raw]
        self.sync(raw=[*removed, other])
        for key, mid in mids.items():
            with self.subTest(key=key):
                expected = self.as_filed(1, 1) if key in ("pass", "card") else ((1, 1),) * 3
                self.assertEqual(self.scores(mid), expected)
        self.assertNotEqual(self.events(mids["card"])[-1][2], "extra_time")
        self.assertEqual(self.events(mids["given"])[-1][2], "extra_time")
        self.assertEqual(self.events(mids["late"])[-1][2], "extra_time")
        self.assertEqual(repair_opta_extra_time(self.db, dry_run=True)["matches"], 0)
        before = self.state(*mids.values())
        self.sync(raw=[*removed, other])
        self.assertEqual(self.state(*mids.values()), before)

    def test_deleted_raw_actions_do_not_turn_added_time_into_extra_time(self):
        from vega.panna.extra_time import repair_opta_extra_time
        from vega.panna.halves import repair_opta_halves

        # A withdrawn event retains its original clock and phase. A straight
        # shoot-out may be reported in a separate file that arrives later.
        cases = {"deleted": 43, "otherhalf": 43, "reviewed": 84, "played": 1, "unknown": None}
        mids = {key: self.match(key, days=i + 2, competition_season_id=self.ed) for i, key in enumerate(cases)}
        events = [event for key in cases for event in (goal(key, 30, H, "h1"), goal(key, 80, A, "a1"))]
        raw = [(key, 100 + i, kind, 4 if key == "otherhalf" else 3, 91, 0, H, "h2")
               for i, (key, kind) in enumerate(cases.items())]
        raw.append(("played", 111, 43, 3, 90, 0, H, "h1"))
        shots = [shot(key, 200, 104 if key == "played" else 94, H, "h2", MISS) for key in cases]
        self.sync(events=events, shots=shots, raw=raw)
        for key, mid in mids.items():
            with self.subTest(key=key):
                real = key == "played"
                self.assertEqual(self.scores(mid), ((1, 1),) * 3 if real else self.as_filed(1, 1))
                self.assertEqual(self.shots(mid)[200][1], "extra_time" if real else "second_half")
        before = self.state(*mids.values())
        absent = raw_file(self.dir / "new.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        for preview in (True, False):
            self.assertEqual(repair_opta_extra_time(self.db, dry_run=preview)["matches"], 0)
            self.assertEqual(repair_opta_halves(self.db, [absent], dry_run=preview)["matches"], 0)
        self.assertEqual(self.state(*mids.values()), before)

    def test_one_sync_publishes_extra_time_proven_by_a_raw_card_shot_or_pass(self):
        from vega.panna.extra_time import _TO_READ, repair_opta_extra_time
        from vega.panna.halves import _EXTRA_PLAY, repair_opta_halves

        # In a cup as in a league, 97 on its own could still be added time.
        cases = {"pass": 1, "attempt": MISS, "card": CARD, "late": 1, "league": 1}
        mids = {key: self.match(key, days=i + 2, competition_season_id=self.league if key == "league" else self.ed)
                for i, key in enumerate(cases)}
        events = [event for key in cases for event in (goal(key, 30, H, "h1"), goal(key, 80, A, "a1"))]
        events.append(card("card", 97, H, "h2"))
        raw = [(key, 100 + i, kind, 2 if key == "late" else 3, 97, 0, H, "h2")
               for i, (key, kind) in enumerate(cases.items())]
        shots = [shot("attempt", 101, 97, H, "h2", MISS)]
        shots.extend(shot(key, 200, 104, H, "h2", MISS) for key in ("pass", "league"))
        self.sync(events=events, shots=shots, raw=raw)
        self.assertEqual(self.events(mids["card"])[-1][2], "extra_time")
        for key, mid in mids.items():
            with self.subTest(key=key):
                self.assertEqual(self.scores(mid), self.as_filed(1, 1) if key == "late" else ((1, 1),) * 3)
                if key in ("pass", "league"):
                    self.assertEqual(self.shots(mid)[200][1], "extra_time")
        params = dict(sid=2026, mids=list(mids.values()), extra=[m for k, m in mids.items() if k != "late"], projected=[])
        self.assertEqual(self.db.execute(
            f"""WITH actual AS ({_TO_READ}), wanted AS (SELECT unnest(%(extra)s::int[]) AS id)
                (SELECT id FROM actual WHERE extra EXCEPT ALL TABLE wanted)
                UNION ALL (TABLE wanted EXCEPT ALL SELECT id FROM actual WHERE extra)""", params,
        ).fetchall(), [])
        args = (params["mids"], 2026)
        self.assertCountEqual([mid for mid, in self.db.execute(_EXTRA_PLAY, args)], params["extra"])
        pending = []
        for query, values in ((_TO_READ, params), (_EXTRA_PLAY, args)):
            plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, values).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            pending.append(plan)
        while pending:
            node = pending.pop()
            name = node.get("Relation Name", "")
            if node["Actual Loops"] and name.startswith(("match_actions_", "match_events_", "shots_")):
                self.assertIn("2026", name)
                self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], len(events) * len(mids))
            pending.extend(node.get("Plans", []))
        before = self.state(*mids.values())
        self.assertEqual(repair_opta_extra_time(self.db)["matches"], 0)
        absent = raw_file(self.dir / "new.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        self.assertEqual(repair_opta_halves(self.db, [absent])["matches"], 0)
        self.assertEqual(self.state(*mids.values()), before)

        # A repair previews the card and the result together, and writes nothing in dry run.
        mid = mids["card"]
        self.db.execute("UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL,home_score_et=NULL,away_score_et=NULL,computed_extra_time=NULL WHERE id=%s", (mid,))
        self.db.execute("UPDATE core.match_events SET period=NULL WHERE season_id=2026 AND match_id=%s AND minute=97", (mid,))
        before = self.state(mid)
        for dry_run in (True, False):
            report = repair_opta_halves(self.db, [absent], dry_run=dry_run)
            self.assertEqual((report["matches"], report["events"], report["calculated"]), (1, 1, 1))
            if dry_run:
                self.assertEqual(self.state(mid), before)
        self.assertEqual(self.scores(mid), ((1, 1),) * 3)

    def test_partial_actions_do_not_overrule_a_known_extra_time_score(self):
        mid = self.match("confirmed", source="pitchapi", home_score_90=1, away_score_90=1, home_score_et=1, away_score_et=1)
        self.sync(shots=[shot("confirmed", 42, 118, H, "h2", MISS)], raw=[("confirmed", 3, CARD, 1, 8, 0, A, "a1")])
        self.assertEqual(self.shots(mid)[42][1], "extra_time")

    def test_a_missing_action_file_still_reseats_a_pass_only_match(self):
        from vega.panna.halves import repair_opta_halves

        mid = self.match("only")
        self.sync(events=[card("only", 20)], raw=[("only", 1, 1, 1, 17, 0, H, "h1")])
        self.db.execute("UPDATE core.match_events SET period=NULL WHERE season_id=2026 AND match_id=%s", (mid,))
        absent = raw_file(self.dir / "other.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        preview = repair_opta_halves(self.db, [absent], dry_run=True)
        self.assertEqual((preview["from_stored_actions"], preview["events"]), (1, 1))
        self.assertIsNone(self.events(mid)[0][2])
        self.assertEqual(repair_opta_halves(self.db, [absent])["events"], 1)
        self.assertEqual(self.events(mid)[0][2], "first_half")

    def test_repair_uses_the_same_substitution_spelling_as_the_import(self):
        from vega.panna.halves import repair_opta_halves

        labels = ["substitution", " Substitution ", "SUBSTITUTION"]
        mids = [self.match(str(i), days=i + 3) for i in range(len(labels))]
        events = [(str(i), label, 45, 0, A, "a1", "a2") for i, label in enumerate(labels)]
        self.sync(events=events)
        self.assertEqual([self.events(mid)[0][2] for mid in mids], ["second_half"] * 3)
        # A stored pass says nothing about when the coach made the change.
        self.db.execute("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute,second)
                           VALUES (2026,%s,0,1,1,18,0)""", (mids[1],))
        raw = raw_file(self.dir / "other.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        path = events_file(self.dir / "events.parquet", events)
        result = repair_opta_halves(self.db, [raw], events_path=path)
        self.assertEqual((result["events"], [self.events(mid)[0][2] for mid in mids]), (0, ["second_half"] * 3))
        self.db.execute("UPDATE core.match_events SET period=NULL WHERE season_id=2026 AND match_id=%s", (mids[1],))
        self.assertEqual(repair_opta_halves(self.db, [raw], events_path=path)["events"], 1)
        self.assertEqual(self.events(mids[1])[0][2], "second_half")

    def test_replacement_does_not_take_a_surviving_players_booking_period(self):
        from vega.panna.halves import KeptHalves

        mid = self.match("om")
        self.sync(events=[card("om", 48, H, "h1")], raw=[("om", 1, CARD, 1, 48, 0, H, "h1")])
        kept = KeptHalves(self.db, [(2026, mid)], "match_events")
        self.assertEqual(kept.event(mid, "yellow_card", 48, 0, self.player["h1"]), "first_half")
        self.assertIsNone(kept.event(mid, "yellow_card", 48, 0, self.player["h2"]))

    def test_a_raw_booking_cannot_time_two_teammates(self):
        from vega.panna.halves import repair_opta_halves

        cases = {
            "known": ({"h1": 48, "h2": 48}, "h1", {"h1": "first_half", "h2": None}),
            "adjacent": ({"h1": 48, "h2": 49}, "h1", {"h1": "first_half", "h2": None}),
            "anonymous": ({"h1": 48, "h2": 48}, None, {"h1": None, "h2": None}),
            "single": ({"h1": 48}, None, {"h1": "first_half"}),
            "rounded": ({"h1": 49}, None, {"h1": "first_half"}),
        }
        mids = {key: self.match(key, days=i + 2) for i, key in enumerate(cases)}
        events = [card(key, minute, H, name) for key, (bookings, _, _) in cases.items() for name, minute in bookings.items()]
        self.sync(events=events)
        raw = raw_file(self.dir / "bookings.parquet", [
            (key, 1, CARD, 1, 48, 0, H, actor) for key, (_, actor, _) in cases.items()
        ])
        repair_opta_halves(self.db, [raw])
        for key, (_, _, expected) in cases.items():
            with self.subTest(key=key):
                self.assertEqual({name: period for _, _, period, name in self.events(mids[key])}, expected)
        self.assertEqual(repair_opta_halves(self.db, [raw])["events"], 0)

    def test_the_same_match_id_can_add_and_retract_a_scorer(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        from vega.panna.goal_figures import load_goal_figures

        other = self.match("other", days=11)
        path = figures_file(self.dir / "figures.parquet", [("other", A, "a1", 1, 0)])
        load_goal_figures(self.db, path)
        for index, key in enumerate((345, " 346 ")):
            with self.subTest(key=key):
                mid = self.match(str(key).strip(), days=index + 3)
                for goals in (1, 0):
                    figures_file(path, [(str(key).strip(), H, "h1", goals, 0)])
                    data = pq.read_table(path)
                    pq.write_table(data.set_column(0, "match_id", pa.array([key])), path)
                    result, changed = load_goal_figures(self.db, path)
                    self.assertEqual(changed, {(2026, mid)})
                    self.assertEqual(result["written" if goals else "removed"], 1)
                    self.assertEqual(load_goal_figures(self.db, path)[1], set())
                self.assertEqual(self.db.execute("SELECT match_id FROM ops.opta_goal_figures").fetchall(), [(other,)])

    def test_last_appearance_replaces_the_whole_goal_figure(self):
        import pyarrow.parquet as pq

        from vega.panna.goal_figures import load_goal_figures

        mid = self.match("345")
        path = self.dir / "figures.parquet"
        for last in ((0, 0), (0, 1), (1, 0)):
            with self.subTest(last=last):
                figures_file(path, [("345", H, "h1", 1, 0), (" 345 ", H, "h1", *last)])
                pq.write_table(pq.read_table(path), path, row_group_size=1)
                load_goal_figures(self.db, path)
                values = self.db.execute("SELECT goals, own_goals FROM ops.opta_goal_figures WHERE match_id=%s", (mid,)).fetchall()
                self.assertEqual(values, [last] if any(last) else [])
                self.assertEqual(load_goal_figures(self.db, path)[1], set())

    def test_a_repair_previews_the_new_card_period_in_both_directions(self):
        from vega.panna.extra_time import repair_opta_extra_time
        from vega.panna.halves import repair_opta_halves

        confirmed = None
        for period in (3, 2):
            with self.subTest(period=period):
                key = str(period)
                mid = self.match(key, days=period + 2)
                self.sync(events=[goal(key, 30, H, "h1"), goal(key, 80, A, "a1"), card(key, 97)],
                          raw=[(key, 1, 1, 2, 88, 0, A, "a1")])
                if period == 2:
                    self.db.execute("UPDATE core.match_events SET period='extra_time' WHERE season_id=2026 AND match_id=%s AND minute=97", (mid,))
                raw = raw_file(self.dir / "card.parquet", [(key, 7, CARD, period, 97, 0, H, "h4")])
                before = self.state(mid)
                preview = repair_opta_halves(self.db, [raw], dry_run=True)
                self.assertEqual(self.state(mid), before)
                applied = repair_opta_halves(self.db, [raw])
                self.assertEqual(applied["calculated"], int(period == 3))
                self.assertEqual(preview["calculated"], applied["calculated"])
                self.assertEqual(self.scores(mid), ((1, 1),) * 3 if period == 3 else self.as_filed(1, 1))
                if period == 3:
                    confirmed = mid
                self.assertEqual(self.events(confirmed)[-1][2], "extra_time")
                before = self.state(mid)
                for preview_only in (True, False):
                    self.assertEqual(repair_opta_extra_time(self.db, dry_run=preview_only)["matches"], 0)
                self.assertEqual(self.state(mid), before)

    def test_historical_shot_order_uses_trimmed_match_ids_in_both_passes(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        from vega.panna.halves import settle_shots_by_order

        for index, key in enumerate((" 345 ", 346, 347.0)):
            with self.subTest(key=key):
                name = str(key).strip()
                mid = self.match(name, days=index+3)
                attempts = [shot(name, 21, 48, H, "h1", MISS), shot(name, 22, 46, A, "a1", MISS)]
                self.sync(shots=attempts)
                self.db.execute("UPDATE core.shots SET period=NULL WHERE season_id=2026 AND match_id=%s", (mid,))
                path = shots_file(self.dir / "shots.parquet", attempts)
                data = pq.read_table(path)
                pq.write_table(data.set_column(0, "match_id", pa.array([key, key])), path)
                self.assertEqual(settle_shots_by_order(self.db, path)["shots"], 2)
                self.assertEqual([self.shots(mid)[k][1] for k in (21, 22)], ["first_half", "second_half"])
                self.assertEqual(settle_shots_by_order(self.db, path)["shots"], 0)
