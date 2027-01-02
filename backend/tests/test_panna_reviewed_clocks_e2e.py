"""A season, score, current fixture and the actual actors must agree before moving an event."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import test_panna_reviewed_results_e2e as fixture


ALTACH = ("c34o03chg38kw0p0soe4vb0gk", "d2ct6l5jqdryxd2ozx5x3s5h", "3lcvs7iiylixau81d0lruwsak",
          2025, "2025-10-28", (1, 3, 1, 1, 1, 3, None, None))
KAYSERI = ("5zbgqkxzhf963ka2uf7p6ccus", "c8ns6z3u8kxldv1zh1evu10rv", "oixiuu0oh03xkgfdrnpnv1uc",
           2023, "2023-11-02", (4, 0, 0, 0, 4, 0, None, None))
TROON = ("4958tsq5xwguxun05kc5tkhec", "4xlzr0un68hwv7loe3p2uehhw", "144dcmf9lh8e7sva1bnrz9lzi",
         2026, "2026-10-24", (4, 3, 3, 3, 4, 3, None, None))
HRSTIC = "epnkff9nsysx1eyh90muhmvl6"
OSWALD = "1tupfmmjenvfp42z2by3d520a"
MODE = "repair-reviewed-event-periods"


@unittest.skipUnless(fixture.DSN, "needs PostgreSQL")
class ReviewedClocks(unittest.TestCase):
    setUp = fixture.ReviewedResults.setUp
    game = fixture.ReviewedResults.game
    snapshot = fixture.ReviewedResults.snapshot
    read = fixture.ReviewedResults.read
    command = fixture.ReviewedResults.command
    apply = fixture.ReviewedResults.apply

    def stage(self, sample, competition, events, *, half=(0, 0)):
        mid, ed, home, away = self.game(sample)
        if competition:
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      SELECT 'competition','opta',%s,competition_id FROM core.competition_seasons WHERE id=%s""",
                   (competition, ed))
        self.x("UPDATE core.matches SET home_score_ht=%s,away_score_ht=%s WHERE id=%s", (*half, mid))
        people = {}
        for n, (side, kind, minute, period, actor, *other) in enumerate(events, 1):
            for key in (actor, *other):
                if key not in people:
                    pid, = self.x("INSERT INTO core.players(name) VALUES(%s) RETURNING id", (key,)).fetchone()
                    self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                              VALUES('player','opta',%s,%s)""", (key, pid))
                    people[key] = pid
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,
                                                     player_id,related_player_id,is_own_goal)
                      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,false)""",
                   (sample[3], mid, n, home if side == "H" else away, kind, minute, period,
                    people[actor], people[other[0]] if other else None))
        return mid, home, away, people

    def austria(self):
        # A second-half equaliser at 91:19 and an extra-time goal at 91:16, same side.
        return self.stage(ALTACH, "Austrian_Cup", [
            ("H", "goal", 79, "second_half", "agw53wr2bkgz3exewmmpw9hqs"),
            ("A", "goal", 91, None, HRSTIC),
            ("A", "goal", 91, None, OSWALD),
            ("A", "goal", 105, "extra_time", HRSTIC),
        ])

    def turkey(self):
        return self.stage(KAYSERI, "Turkish_Cup", [
            ("A", "substitution", 90, "extra_time", "6af78a1u2vcrve2orrermsa8l", "8hjwol3qxtjnrckapvfnzzb6y"),
            ("A", "yellow_card", 94, None, "88fptdemj3y7tt3psoxft5fdg"),
            ("A", "yellow_card", 94, None, "5zhvnot1afrxvggql6frt0uay"),
            ("H", "goal", 96, "extra_time", "7qzdlky2ypit16ylrf8wpra39"),
            ("H", "goal", 99, "extra_time", "7qzdlky2ypit16ylrf8wpra39"),
            ("H", "goal", 106, "extra_time", "4u0c28y98p85n5edn538la09h"),
            ("H", "goal", 119, "extra_time", "a2en61rsgtvj6n60rp9durxlh"),
        ])

    def preview(self, sample=ALTACH):
        return self.command("--dry-run", "--provider-key", sample[0], mode=MODE)

    def verified_change(self, sample, mid):
        initial = self.snapshot()
        plan = self.preview(sample)
        self.assertEqual(self.snapshot(), initial)
        self.assertEqual((plan["matches"], plan["held"], plan["absent"]), (1, {}, 0))
        self.assertFalse(any(plan["phases"].values()))
        self.apply(plan, "--provider-key", sample[0], mode=MODE)
        self.assertEqual(self.read(mid), sample[-1])
        self.assertEqual(self.snapshot()[2:4], initial[2:4])
        after = self.snapshot()
        self.assertEqual(self.preview(sample)["matches"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_same_minute_goals_are_in_playing_order_and_no_score_changes(self):
        mid, _, _, p = self.austria()
        self.verified_change(ALTACH, mid)
        self.assertEqual(self.x("""SELECT player_id,period::text FROM core.match_events
                                   WHERE season_id=2025 AND match_id=%s AND minute=91 ORDER BY seq""", (mid,)).fetchall(),
                         [(p[OSWALD], "second_half"), (p[HRSTIC], "extra_time")])

    def test_partial_raw_file_cannot_reopen_a_published_equaliser_or_move_its_shot(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, _, away, players = self.austria()
        self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,minute,second,period,player_id,
                                         outcome,provider_shot_key)
                  VALUES(2025,%s,%s,1,91,16,'extra_time',%s,'goal','903')""", (mid, away, players[HRSTIC]))
        self.verified_change(ALTACH, mid)
        published = self.snapshot()
        for periods in ((3,), (2,), (2, 3)):
            raw = RawHalves(whole=False)
            for n, phase in enumerate(periods):
                raw.add(16, 903 + n, away, players[HRSTIC], 91, phase, 16)
            for dry in (True, False):
                replay = settle_opta_halves(self.db, {(2025, mid): raw}, dry_run=dry)
                self.assertEqual((replay["matches"], replay["events"], replay["shots"]), (0, 0, 0), (periods, dry))
                self.assertEqual(self.snapshot(), published)

    def test_partial_raw_file_cannot_move_a_signed_card_across_the_restart(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, _, away, players = self.turkey()
        self.verified_change(KAYSERI, mid)
        published = self.snapshot()
        raw = RawHalves(whole=False)
        raw.add(17, 904, away, players["5zhvnot1afrxvggql6frt0uay"], 94, 2, 49)
        replay = settle_opta_halves(self.db, {(2023, mid): raw})
        self.assertEqual(replay["matches"], 0)
        self.assertEqual(self.snapshot(), published)

    def test_partial_raw_goal_outside_the_review_must_respect_all_three_scorelines(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, home, _, players = self.austria()
        self.verified_change(ALTACH, mid)
        published = self.snapshot()
        for phase in (2, 1, 3):
            raw = RawHalves(whole=False)
            raw.add(16, 906, home, players["agw53wr2bkgz3exewmmpw9hqs"], 79, phase, 10)
            replay = settle_opta_halves(self.db, {(2025, mid): raw}, dry_run=True)
            self.assertEqual(replay["matches"], 0, phase)
            self.assertEqual(self.snapshot(), published)

    def test_one_card_before_the_restart_and_one_after_for_the_same_team_and_minute(self):
        mid, _, _, p = self.turkey()
        self.verified_change(KAYSERI, mid)
        self.assertEqual(self.x("""SELECT player_id,period::text,minute FROM core.match_events
                                   WHERE season_id=2023 AND match_id=%s ORDER BY seq LIMIT 3""", (mid,)).fetchall(), [
            (p["88fptdemj3y7tt3psoxft5fdg"], "second_half", 94),
            (p["6af78a1u2vcrve2orrermsa8l"], "extra_time", 90),
            (p["5zhvnot1afrxvggql6frt0uay"], "extra_time", 94)])

    def test_partial_and_full_replays_retain_the_two_cards_without_an_action_file(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events
        from vega.panna.halves import seat_events

        mid, home, _, p = self.turkey()
        self.x("""UPDATE core.match_events SET period=CASE WHEN seq=2 THEN 'second_half'::core.period
                        ELSE 'extra_time'::core.period END WHERE season_id=2023 AND match_id=%s AND minute=94""", (mid,))
        expected = [(p["88fptdemj3y7tt3psoxft5fdg"], "second_half"),
                    (p["6af78a1u2vcrve2orrermsa8l"], "extra_time"),
                    (p["5zhvnot1afrxvggql6frt0uay"], "extra_time")]
        def first_three():
            return self.x("""SELECT player_id,period::text FROM core.match_events
                          WHERE match_id=%s AND season_id=2023 ORDER BY seq LIMIT 3""", (mid,)).fetchall()
        seat_events(self.db, 2023, [mid])
        self.assertEqual(first_three(), expected)
        entries = []
        seconds = {(90, 0): 0, (94, 0): 38, (94, 1): 49, (96, 0): 40, (99, 0): 59, (106, 0): 55, (119, 0): 28}
        keys = {v: k for k, v in p.items()}
        for team, kind, m, actor, on in self.x("""SELECT team_id,event_type::text,minute,player_id,related_player_id
                     FROM core.match_events WHERE season_id=2023 AND match_id=%s ORDER BY seq""", (mid,)):
            entries.append(dict(match_id=KAYSERI[0], team_id=KAYSERI[1 if team == home else 2], competition="Turkish_Cup",
                                season="2023-2024", event_type=kind, player_id="" if on else keys[actor],
                                player_on_id=keys[on] if on else "", player_off_id=keys[actor] if on else "",
                                minute=m, second=seconds[m, int(actor == expected[-1][0])]))
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            for other in (entries, entries[1:], entries[:-1], [dict(entries[0], second=30), *entries[1:]]):
                pq.write_table(pa.Table.from_pylist(other), path)
                load_events(self.db, path)
                self.assertEqual(first_three(), expected)
                self.assertEqual(self.read(mid), KAYSERI[-1])
                self.assertEqual(self.x("""SELECT count(*) FROM core.match_events
                                        WHERE season_id=2023 AND match_id=%s""", (mid,)).fetchone(), (7,))

    def test_partial_file_with_all_reviewed_actors_cannot_remove_an_unrelated_goal(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events

        mid, *_ = self.turkey()
        self.x("""UPDATE core.match_events SET period=CASE WHEN seq=2 THEN 'second_half'::core.period
                        ELSE 'extra_time'::core.period END WHERE season_id=2023 AND match_id=%s AND minute=94""", (mid,))
        rows = [dict(match_id=KAYSERI[0], team_id=KAYSERI[2], competition="Turkish_Cup", season="2023-2024",
                     event_type=k, player_id=p, player_off_id=off, player_on_id=on, minute=m, second=s)
                for k, p, off, on, m, s in (
                    ("yellow_card", "88fptdemj3y7tt3psoxft5fdg", "", "", 94, 38),
                    ("substitution", "", "6af78a1u2vcrve2orrermsa8l", "8hjwol3qxtjnrckapvfnzzb6y", 90, 0),
                    ("yellow_card", "5zhvnot1afrxvggql6frt0uay", "", "", 94, 49))]
        initial = self.snapshot()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            pq.write_table(pa.Table.from_pylist(rows), path)
            load_events(self.db, path)
        self.assertEqual(self.snapshot(), initial)

    def test_failed_scope_and_unrelated_actors_are_unchanged(self):
        mid, _, _, p = self.turkey()
        before = self.snapshot()
        self.command("--dry-run", "--provider-key", "unknown", mode=MODE, status="not_found")
        self.command("--dry-run", "--at-most", "1", mode=MODE, status="invalid_scope")
        self.command("--at-most", "1", mode=MODE, status="invalid_scope")
        self.assertEqual(self.snapshot(), before)
        plan = self.preview(KAYSERI)
        self.x("""UPDATE core.match_events SET player_id=%s WHERE season_id=2023 AND match_id=%s AND seq=3""",
               (p["7qzdlky2ypit16ylrf8wpra39"], mid))
        after = self.snapshot()
        self.apply(plan, "--provider-key", KAYSERI[0], mode=MODE, status="changed")
        self.assertEqual(self.snapshot(), after)

    def test_review_cannot_write_after_a_scorer_changes_or_two_candidates_collapse(self):
        mid, _, _, p = self.austria()
        before = self.preview()
        self.assertEqual(before["matches"], 1)
        self.x("""UPDATE core.match_events SET player_id=%s WHERE season_id=2025 AND match_id=%s AND seq=3""",
               (p[HRSTIC], mid))
        held = self.snapshot()
        self.apply(before, "--provider-key", ALTACH[0], status="changed", mode=MODE)
        self.assertEqual(self.snapshot(), held)
        self.assertIn(ALTACH[0], self.preview()["held"])

    def test_current_ownership_score_and_date_are_mandatory(self):
        mid, _, _, _ = self.austria()
        for update, params, restore in (
            ("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (mid,),
             "UPDATE core.matches SET match_date=match_date-1 WHERE id=%s"),
            ("UPDATE core.matches SET home_score_ht=1 WHERE id=%s", (mid,),
             "UPDATE core.matches SET home_score_ht=0 WHERE id=%s"),
            ("UPDATE core.provider_ids SET is_current=false WHERE provider_key=%s", (OSWALD,),
             "UPDATE core.provider_ids SET is_current=true WHERE provider_key=%s"),
        ):
            self.x(update, params)
            held = self.snapshot()
            self.assertEqual(self.preview()["matches"], 0)
            self.assertEqual(self.snapshot(), held)
            self.x(restore, params)
        self.assertEqual(self.preview()["matches"], 1)

    def test_active_clock_or_added_minute_is_never_overwritten(self):
        mid, _, away, p = self.austria()
        self.x("""UPDATE core.match_events SET minute_added=1 WHERE season_id=2025 AND match_id=%s AND seq=2""",
               (mid,))
        self.assertEqual(self.preview()["matches"], 0)
        self.x("""UPDATE core.match_events SET minute_added=NULL WHERE season_id=2025 AND match_id=%s AND seq=2""",
               (mid,))
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute,team_id,player_id)
                  VALUES(2025,%s,1,16,2,91,%s,%s)""", (mid, away, p[HRSTIC]))
        self.assertEqual(self.preview()["matches"], 0)
        # A conflicting second action does not remove the earlier contradiction.
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute,team_id,player_id)
                  VALUES(2025,%s,2,16,3,91,%s,%s)""", (mid, away, p[HRSTIC]))
        self.assertEqual(self.preview()["matches"], 0)
        self.x("""UPDATE core.match_actions SET player_id=%s WHERE season_id=2025 AND match_id=%s AND ordinal=1""",
               (p[OSWALD], mid))
        self.assertEqual(self.preview()["matches"], 1)

    def test_conflicting_substitution_partner_is_not_lost_when_the_outgoing_player_matches(self):
        mid, _, away, p = self.turkey()
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute,team_id,player_id)
                  VALUES(2023,%s,1,18,3,90,%s,%s),(2023,%s,2,19,2,90,%s,%s)""",
               (mid, away, p["6af78a1u2vcrve2orrermsa8l"], mid, away, p["8hjwol3qxtjnrckapvfnzzb6y"]))
        self.assertEqual(self.preview(KAYSERI)["matches"], 0)

    def test_goal_with_a_conflicting_shot_holds_the_whole_match(self):
        mid, _, away, p = self.austria()
        self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,minute,second,period,player_id,outcome)
                  VALUES(2025,%s,%s,1,91,16,'second_half',%s,'goal')""", (mid, away, p[HRSTIC]))
        initial = self.snapshot()
        self.assertEqual(self.preview()["matches"], 0)
        self.assertEqual(self.snapshot(), initial)
        self.x("""UPDATE core.shots SET period='extra_time' WHERE season_id=2025 AND match_id=%s""", (mid,))
        self.verified_change(ALTACH, mid)

    def test_scottish_cup_complete_own_goal_sheet_requires_the_exact_edition(self):
        mid, home, _, p = self.stage(TROON, "Scottish_Cup", [
            ("H", "goal", 18, "first_half", "5fbnske89t9ofxtbk3g66hfdg"),
            ("A", "goal", 23, "first_half", "598t2zh6y4azogbdytcofjs9h"),
            ("A", "goal", 39, "first_half", "4yvwiqtkftue0dkrxcfsn0lxw"),
            ("A", "goal", 48, "second_half", "598t2zh6y4azogbdytcofjs9h"),
            ("H", "goal", 54, "second_half", "3rpid8gmqsin9va0bsvj45tsk"),
            ("H", "substitution", 91, None, "c74ox65hzeqr2dvf1z8tat0k4", "46f4gr4lmzgzcysry5jno3itw"),
            ("A", "goal", 91, None, "3wn2xwvo1r6nzieqgx49ydxt6"),
            ("H", "goal", 94, None, "8x9sjvxpxxwm4rp9ofcbkdpzp"),
            ("A", "substitution", 97, None, "11os5u54e2k0wl1npujqqjnqh", "3di8emuul3jwtag3a12zp5uy1"),
            ("A", "yellow_card", 99, None, "3di8emuul3jwtag3a12zp5uy1"),
            ("H", "yellow_card", 100, None, "3rpid8gmqsin9va0bsvj45tsk"),
            ("A", "substitution", 105, None, "8a5wjcqfj6z2xsq4b5uzq9jhl", "77dtbf5ydhqcbv5ty5d1ku6tw"),
        ], half=(1, 2))
        self.assertEqual(self.preview(TROON)["matches"], 0)
        self.x("""UPDATE core.competition_seasons SET cup_key='open-matchday:SCO_CUP_scottish-cup:2026/2027'
                  WHERE id=(SELECT competition_season_id FROM core.matches WHERE id=%s)""", (mid,))
        self.x("UPDATE core.match_events SET is_penalty=true WHERE season_id=2026 AND match_id=%s AND seq=7", (mid,))
        self.assertEqual(self.preview(TROON)["matches"], 0)
        self.x("UPDATE core.match_events SET is_penalty=false WHERE season_id=2026 AND match_id=%s AND seq=7", (mid,))
        self.verified_change(TROON, mid)
        self.assertEqual(self.x("""SELECT team_id,player_id,is_own_goal,period::text FROM core.match_events
                                   WHERE season_id=2026 AND match_id=%s AND minute=91 ORDER BY seq""", (mid,)).fetchall(),
                         [(home, p["3wn2xwvo1r6nzieqgx49ydxt6"], True, "second_half"),
                          (home, p["c74ox65hzeqr2dvf1z8tat0k4"], False, "extra_time")])

    def test_hoogeveen_trail_after_the_own_goal_before_the_shootout(self):
        sample = ("7s0la0sgs9ud81k2eg7hz95g", "bn4lclhluhsjtmqq3rio3uvrw", "41r8usfvyenxt0d2sggjmize6",
                  2026, "2026-09-02", (2, 2, 1, 1, 2, 2, 4, 3))
        pourier = "5lx1p9msdgz3nqgrc2ol8a8lw"
        mid, home, away, people = self.stage(sample, "KNVB_Beker", [
            ("H", "goal", 3, "first_half", "3jzdv9ae0z34h789y86vc2sr8"),
            ("A", "yellow_card", 53, None, "10etomru7zd8gufs81002blzo"),
            ("A", "goal", 86, "second_half", "2wumzplddikamnf39wyoyayuh"),
            ("A", "substitution", 98, None, "a00b40dj3jqa07q25fwx7epzo", "c20cj1cv9b4ov24vz5q6ldtzo"),
            ("H", "goal", 103, "extra_time", pourier),
            ("H", "goal", 111, "extra_time", "c2za6o8539bvoozegkziu9t9m"),
        ], half=(1, 0))
        self.assertEqual(self.preview(sample)["matches"], 0)
        self.x("""UPDATE core.competition_seasons SET cup_key='open-matchday:NED_CUP_knvb-beker:2026/2027'
                  WHERE id=(SELECT competition_season_id FROM core.matches WHERE id=%s)""", (mid,))
        self.verified_change(sample, mid)
        self.assertEqual(self.x("""SELECT minute,team_id,player_id,is_own_goal,period::text FROM core.match_events
                                   WHERE season_id=2026 AND match_id=%s AND minute IN (53,98,103,111)
                                   ORDER BY seq""", (mid,)).fetchall(),
                         [(53, away, people["10etomru7zd8gufs81002blzo"], False, "second_half"),
                          (98, away, people["a00b40dj3jqa07q25fwx7epzo"], False, "extra_time"),
                          (103, away, people[pourier], True, "extra_time"),
                          (111, home, people["c2za6o8539bvoozegkziu9t9m"], False, "extra_time")])

    def test_rakow_own_goal_preserves_the_late_katowice_equalisers(self):
        sample = ("5ev6ymgyjx7xxotk74q2a6fis", "1sxaf8l7fknmucd72fdretogm", "e4282tj4jnq8h2to6sjr08jl",
                  2025, "2026-04-09", (4, 4, 3, 3, 4, 4, 4, 2))
        czer = "4k6q76mgnuplycboirg98tzh1"
        mid, home, away, people = self.stage(sample, "Polish_Cup", [
            ("A", "goal", 21, "first_half", "8fgscsdgytvhw5y6mlthxtrdh"),
            ("A", "goal", 41, "first_half", "bhkhtg8t4nguiqfkr5un61rrp"),
            ("H", "goal", 47, "second_half", "58dyik26pd4vb9biime1mw2y1"),
            ("H", "goal", 49, "second_half", "2gdzp0ijdj23owec5rprnn696"),
            ("H", "goal", 67, "second_half", "db32f79l8p19q2g45g885t7xm"),
            ("A", "goal", 93, "second_half", "6gio220jnnpvfcfkqpo53gxjp"),
            ("A", "goal", 112, "extra_time", czer),
            ("A", "goal", 116, "extra_time", "4w0adddkbx4642lkebbcmxbzd"),
        ], half=(0, 2))
        # A match with the correct result and minute but another player must stay untouched.
        self.x("UPDATE core.match_events SET player_id=%s WHERE season_id=2025 AND match_id=%s AND seq=7",
               (people["4w0adddkbx4642lkebbcmxbzd"], mid))
        self.assertEqual(self.preview(sample)["matches"], 0)
        self.x("UPDATE core.match_events SET player_id=%s WHERE season_id=2025 AND match_id=%s AND seq=7",
               (people[czer], mid))
        self.verified_change(sample, mid)
        self.assertEqual(self.x("""SELECT minute,team_id,player_id,is_own_goal,period::text FROM core.match_events
                                   WHERE season_id=2025 AND match_id=%s AND minute>=93 ORDER BY seq""", (mid,)).fetchall(),
                         [(93, away, people["6gio220jnnpvfcfkqpo53gxjp"], False, "second_half"),
                          (112, home, people[czer], True, "extra_time"),
                          (116, away, people["4w0adddkbx4642lkebbcmxbzd"], False, "extra_time")])

    def test_a_replacement_file_cannot_move_the_equaliser_back_into_extra_time(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events
        from vega.panna.halves import seat_events

        mid, _, _, p = self.austria()
        self.x("""UPDATE core.match_events SET period=CASE WHEN player_id=%s THEN 'second_half'::core.period
                      ELSE 'extra_time'::core.period END WHERE season_id=2025 AND match_id=%s AND minute=91""",
               (p[OSWALD], mid))
        # A non-period change ensures the file is actually replayed.
        self.x("UPDATE core.match_events SET seq=seq+10 WHERE season_id=2025 AND match_id=%s", (mid,))
        entries = [dict(match_id=ALTACH[0], team_id=team, competition="Austrian_Cup", season="2025-2026",
                        event_type="goal", player_id=pid, minute=m, second=s) for team, pid, m, s in (
            (ALTACH[1], "agw53wr2bkgz3exewmmpw9hqs", 79, 12),
            (ALTACH[2], OSWALD, 91, 19), (ALTACH[2], HRSTIC, 91, 16), (ALTACH[2], HRSTIC, 105, 49))]
        expected = [(p[OSWALD], "second_half"), (p[HRSTIC], "extra_time")]
        def late():
            return self.x("""SELECT player_id,period::text FROM core.match_events
                          WHERE match_id=%s AND season_id=2025 AND minute=91 ORDER BY seq""", (mid,)).fetchall()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            pq.write_table(pa.Table.from_pylist(entries), path)
            load_events(self.db, path)
            self.assertEqual(late(), expected)
            self.assertEqual(self.x("SELECT min(seq) FROM core.match_events WHERE match_id=%s", (mid,)).fetchone(), (1,))
            seat_events(self.db, 2025, [mid])
            self.assertEqual(late(), expected)
            # A different second or a truncated list no longer identifies the signed replay.
            for other in (entries[:-1], [entries[0], dict(entries[1], second=29), *entries[2:]]):
                initial = self.snapshot()
                pq.write_table(pa.Table.from_pylist(other), path)
                load_events(self.db, path)
                self.assertEqual(self.snapshot(), initial)

    def test_an_archive_match_needs_the_printed_fixture_and_unchanged_scores(self):
        sample = (*fixture.BRISTOL[:-1], (4, 3, 1, 1, 4, 3, None, None))
        mid, _, _, _ = self.stage(sample, None, [
            ("H", "goal", 47, "second_half", "6q5iqhaxdzqhj3jt0eptjvbv9"),
            ("A", "goal", 56, "second_half", "5lngv6xyqc7xanqv8ytifc3px"),
            ("A", "substitution", 90, "second_half", "dp1q81h7kbbf9qokm7osub0et", "bsrhtxhpnlxho2o4zvli5qmeh"),
            ("A", "goal", 90, "second_half", "dq21r0ge09ug4d2crb9j6q6dx"),
            ("A", "goal", 92, None, "c48yjuxzle51y3k7kr1fcyk4q"),
            ("H", "substitution", 96, None, "4n37rih2qtphgtjxzo2id5f55", "x284irbdzfqiufqkrs0xmy2"),
            ("H", "substitution", 96, None, "4fnksvi9vrfk20df8wufmy8dl", "4q9stkr9pjwr51x4tkxkvobu1"),
            ("H", "substitution", 97, None, "6q5iqhaxdzqhj3jt0eptjvbv9", "2d45e2905qa276eis9k9wvbop"),
            ("H", "goal", 109, "extra_time", "4q9stkr9pjwr51x4tkxkvobu1"),
            ("H", "goal", 114, "extra_time", "bdquc37ytagmw19zgrehnryz9"),
            ("H", "goal", 117, "extra_time", "4q9stkr9pjwr51x4tkxkvobu1"),
        ])
        self.assertEqual(self.preview(sample)["matches"], 0)
        self.x("""UPDATE core.competition_seasons SET archive_key='g:eng-fa-cup' WHERE
                  id=(SELECT competition_season_id FROM core.matches WHERE id=%s)""", (mid,))
        self.x("UPDATE core.matches SET archive_key='g:eng-fa-cup:2021-11-16:471' WHERE id=%s", (mid,))
        self.verified_change(sample, mid)
        self.assertEqual(self.x("""SELECT DISTINCT period::text FROM core.match_events
                                WHERE season_id=2021 AND match_id=%s AND minute>=90""", (mid,)).fetchall(),
                         [("extra_time",)])
