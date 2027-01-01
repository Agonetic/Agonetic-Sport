"""Apply the event, shot and action files to the same disposable Opta matches."""

from test_panna_extra_time_e2e import CupFilesCase, card, goal, shot
from test_panna_halves_e2e import A, CARD, H, MISS, events_file, figures_file, raw_file, shots_file


class EventEvidence(CupFilesCase):
    def test_one_sync_publishes_extra_time_proven_by_a_raw_card_shot_or_pass(self):
        from vega.panna.extra_time import _TO_READ, repair_opta_extra_time
        from vega.panna.halves import repair_opta_halves

        # In a cup as in a league, 97 on its own could still be added time.
        cases = {"pass": 1, "attempt": MISS, "card": CARD, "late": 1, "league": 1}
        mids = {key: self.match(key, days=i + 2, competition_season_id=self.league if key == "league" else self.ed)
                for i, key in enumerate(cases)}
        events = [event for key in cases for event in (goal(key, 30, H, "h1"), goal(key, 80, A, "a1"))]
        events.append(card("card", 97, H, "h2"))
        raw = [(key, 100 + i, kind, 2 if key == "late" else 3, 97, 0, H, "h2")
               for i, (key, kind) in enumerate(cases.items())]
        self.sync(events=events, shots=[shot("attempt", 101, 97, H, "h2", MISS)], raw=raw)
        self.assertEqual(self.events(mids["card"])[-1][2], "extra_time")
        for key, mid in mids.items():
            with self.subTest(key=key):
                self.assertEqual(self.scores(mid), self.as_filed(1, 1) if key == "late" else ((1, 1),) * 3)
        params = dict(sid=2026, mids=list(mids.values()), extra=[m for k, m in mids.items() if k != "late"])
        self.assertEqual(self.db.execute(
            f"""WITH actual AS ({_TO_READ}), wanted AS (SELECT unnest(%(extra)s::int[]) AS id)
                (SELECT id FROM actual WHERE extra EXCEPT ALL TABLE wanted)
                UNION ALL (TABLE wanted EXCEPT ALL SELECT id FROM actual WHERE extra)""", params,
        ).fetchall(), [])
        plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + _TO_READ, params).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Temp Written Blocks"], 0)
        pending = [plan]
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
        raw = raw_file(self.dir / "other.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        result = repair_opta_halves(self.db, [raw], events_path=events_file(self.dir / "events.parquet", events))
        self.assertEqual((result["events"], [self.events(mid)[0][2] for mid in mids]), (0, ["second_half"] * 3))

    def test_replacement_does_not_take_a_surviving_players_booking_period(self):
        from vega.panna.halves import KeptHalves

        mid = self.match("om")
        self.sync(events=[card("om", 48, H, "h1")], raw=[("om", 1, CARD, 1, 48, 0, H, "h1")])
        kept = KeptHalves(self.db, [(2026, mid)], "match_events")
        self.assertEqual(kept.event(mid, "yellow_card", 48, 0, self.player["h1"]), "first_half")
        self.assertIsNone(kept.event(mid, "yellow_card", 48, 0, self.player["h2"]))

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

    def test_historical_shot_order_uses_trimmed_match_ids_in_both_passes(self):
        from vega.panna.halves import settle_shots_by_order

        mid = self.match("345")
        attempts = [shot("345", 21, 48, H, "h1", MISS), shot("345", 22, 46, A, "a1", MISS)]
        self.sync(shots=attempts)
        self.db.execute("UPDATE core.shots SET period=NULL WHERE season_id=2026 AND match_id=%s", (mid,))
        path = shots_file(self.dir / "shots.parquet", [(" 345 ", *s[1:]) for s in attempts])
        self.assertEqual(settle_shots_by_order(self.db, path)["shots"], 2)
        self.assertEqual([self.shots(mid)[k][1] for k in (21, 22)], ["first_half", "second_half"])
        self.assertEqual(settle_shots_by_order(self.db, path)["shots"], 0)
