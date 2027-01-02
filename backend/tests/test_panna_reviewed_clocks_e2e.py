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
GUGGANIG = "7949n798ht6wt5lhr1syc7tg5"
MILOJEVIC = "69lu5sbyjmj3efxcabkgx83ro"
SLOVAN = ("r74y7wpm1bpoo6fo66abzx90", "cmj1019uptq8i042n5y16itbd", "9ghx7vbghs3628n5chm9r8ig3",
          2022, "2022-08-11", (2, 2, 1, 1, 2, 2, 3, 4))
MODE = "repair-reviewed-event-periods"


@unittest.skipUnless(fixture.DSN, "needs PostgreSQL")
class ReviewedClocks(unittest.TestCase):
    setUp = fixture.ReviewedResults.setUp
    game = fixture.ReviewedResults.game
    snapshot = fixture.ReviewedResults.snapshot
    read = fixture.ReviewedResults.read
    command = fixture.ReviewedResults.command
    apply = fixture.ReviewedResults.apply

    def stage(self, sample, competition, events, *, half=(0, 0), is_penalty=None):
        mid, ed, home, away = self.game(sample)
        if competition:
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      SELECT 'competition','opta',%s,competition_id FROM core.competition_seasons WHERE id=%s""",
                   (competition, ed))
        self.x("UPDATE core.matches SET home_score_ht=%s,away_score_ht=%s WHERE id=%s", (*half, mid))
        people = {}
        for n, (side, kind, minute, period, actor, *other) in enumerate(events, 1):
            for key in (actor, *other):
                if key is not None and key not in people:
                    pid, = self.x("INSERT INTO core.players(name) VALUES(%s) RETURNING id", (key,)).fetchone()
                    self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                              VALUES('player','opta',%s,%s)""", (key, pid))
                    people[key] = pid
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,
                                                     player_id,related_player_id,is_own_goal,is_penalty)
                      VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,false,%s)""",
                   (sample[3], mid, n, home if side == "H" else away, kind, minute, period,
                    people[actor] if actor is not None else None, people[other[0]] if other else None, is_penalty))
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

    def test_two_home_bookings_at_the_same_second_straddle_the_restart_in_a_goalless_match(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events, repair_opta_events

        match = ("4rlozovddw0wwy9plxamlx5as", "5eeu6qlcwbnbhxw4z5bzm4qqy", "alyavx3ad35bp1xuwmqk7sgev",
                 2023, "2023-10-22", (0, 0, 0, 0, 0, 0, 5, 3))
        carvalho, bastos = "9jrdwfop65q2b1tsq1391we6t", "as3m5m715h0bobc9gs5zn7zyt"
        mid, _, _, people = self.stage(match, "Taca_de_Portugal", [
            ("H", "yellow_card", 98, None, bastos), ("H", "yellow_card", 98, None, carvalho)], is_penalty=False)
        self.verified_change(match, mid)
        self.assertEqual(self.x("""SELECT player_id,period::text FROM core.match_events
                                  WHERE season_id=2023 AND match_id=%s ORDER BY seq""", (mid,)).fetchall(),
                         [(people[carvalho], "second_half"), (people[bastos], "extra_time")])
        before = self.snapshot()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            for actors in ((bastos, carvalho), (carvalho, bastos), (bastos,), (carvalho, carvalho)):
                rows = [dict(match_id=match[0], competition="Taca_de_Portugal", season="2023-2024",
                             team_id=match[1], event_type="yellow_card", minute=98, second=0, player_id=p,
                             player_off_id="", player_on_id="") for p in actors]
                pq.write_table(pa.Table.from_pylist(rows), path)
                self.assertEqual(repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 0)
                self.assertEqual(load_events(self.db, path)[1], 0)
                self.assertEqual(self.snapshot()[:4], before[:4])

    def test_a_booked_substitute_can_enter_in_added_time_before_an_earlier_clock_in_extra_time(self):
        match = ("ej6q15cuorhdzdo0voair3pck", "a11y8du6wbyxi1mklfsgcinai", "bfwi3pjyg3whbn0tpsz19e8hq",
                 2026, "2026-09-16", (1, 1, 0, 0, 1, 1, 2, 3))
        pisani = "2lvlyvfvdoz7kyqtib6jm9btg"
        mid, _, _, p = self.stage(match, "DBU_Pokalen", [
            ("H", "substitution", 91, "extra_time", "first-off", "first-on"),
            ("A", "substitution", 92, None, "dv0suyzy1i57u7x1l1rm94bv8", pisani),
            ("H", "yellow_card", 92, "extra_time", "another-player"),
            ("A", "yellow_card", 92, None, pisani),
            ("A", "substitution", 93, None, "186mdd3akww1wyxdc9ouw6kno", "4qyfoq5fjiochtj89w426lm21"),
            ("H", "goal", 106, "extra_time", "33onkygkk6d0blfojce1qgq38"),
            ("A", "goal", 115, "extra_time", "9nafz0c0x2qvmo5ldm0djmcq1"),
        ])
        self.verified_change(match, mid)
        result = self.x("""SELECT minute,period::text,player_id,related_player_id FROM core.match_events
                            WHERE season_id=2026 AND match_id=%s ORDER BY seq""", (mid,)).fetchall()
        self.assertEqual([z[:2] for z in result], [(92, "second_half"), (92, "second_half"),
                                                   *((m, "extra_time") for m in (91, 92, 93, 106, 115))])
        self.assertEqual((result[0][2], result[1][3]), (p[pisani], p[pisani]))

    def test_the_opposing_bookings_in_stoppage_time_keep_their_seconds(self):
        sample = ("3oa0cdnhppc3ed81hi322972s", "6xhqd6it53k2s5n7veo817ga4", "62od12kfpmvbst8xu69i3kvgd",
                  2024, "2024-11-02", (1, 1, 1, 1, 1, 1, 5, 4))
        mbeka, young = "c12zj3bk440btpusvn3ggzuok", "f0e4y2st9vc6xa9llg0zv8844"
        mid, _, _, p = self.stage(sample, "FA_Cup", [
            ("H", "goal", 52, "second_half", "yqdecjw3dq8zplqqc9d59mtx"),
            ("A", "goal", 82, "second_half", "8gffq4qjhzqw1ug3hxcqjbcvd"),
            ("H", "yellow_card", 92, "second_half", young),
            ("A", "yellow_card", 92, None, mbeka),
            ("H", "yellow_card", 94, None, "4hluwl02zz4eoq67tafz2neac"),
        ])
        self.verified_change(sample, mid)
        # Two 90+3 bookings, at 92:05 and 92:50 in the actions.
        self.assertEqual(self.x("""SELECT player_id,period::text FROM core.match_events
                         WHERE season_id=2024 AND match_id=%s AND minute=92 ORDER BY seq""", (mid,)).fetchall(),
                         [(p[mbeka], "second_half"), (p[young], "second_half")])
        # A later re-seating should restore the order even when both labels survived.
        from vega.panna.halves import seat_events

        self.x("""UPDATE core.match_events SET seq=8 WHERE season_id=2024 AND match_id=%s AND player_id=%s""",
               (mid, p[mbeka]))
        seat_events(self.db, 2024, [mid])
        self.assertEqual(self.x("""SELECT player_id FROM core.match_events WHERE season_id=2024
                          AND match_id=%s AND minute>=90 ORDER BY seq""", (mid,)).fetchall(),
                         [(p[mbeka],), (p[young],), (p["4hluwl02zz4eoq67tafz2neac"],)])

    def final_with_a_second_restart(self):
        sample = ("36w5vfytjjnqcrf7fi226z8yc", "c8ns6z3u8kxldv1zh1evu10rv", "f432akygffyamal3h6poig65t",
                  2021, "2022-05-26", (2, 3, 1, 1, 2, 3, None, None))
        akdag, parlak = "928xdui3h8vrae8qu21kwdlh", "7gfuzh6qete613zcz8aejk5p1"
        mid, home, _, p = self.stage(sample, "Turkish_Cup", [
            ("H", "goal", 32, "first_half", "cvxkczevfwq6fnw81dmv7qp5h"),
            ("A", "goal", 59, "second_half", "bk52e15rs8wlktc6cw48ifqad"),
            ("A", "goal", 94, "extra_time", "61407mvq9d2rmadrfcm2l4np"),
            ("A", "yellow_card", 94, None, "9f29ixunvhlsc99t4et1u8j4l"),
            ("H", "yellow_card", 108, "extra_time", akdag),
            ("H", "goal", 106, "extra_time", parlak),
            ("A", "goal", 112, "extra_time", "2afsdi32jpju13f91c6tr45p1"),
        ], half=(1, 0), is_penalty=False)
        # Akdağ at 105+4, then Parlak scores after play resumes.
        for n, (actor, kind, minute, phase) in enumerate([(akdag, 17, 108, 3), (parlak, 16, 106, 4)], 1):
            self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, team_id, player_id,
                      type_code, minute, period_code) VALUES (2021,%s,%s,%s,%s,%s,%s,%s)""",
                   (mid, n, home, p[actor], kind, minute, phase))
        self.verified_change(sample, mid)
        return mid, home, p[akdag], p[parlak]

    def test_replaying_the_second_restart_preserves_the_period_of_the_action(self):
        from vega.panna.halves import seat_events

        mid, _, _, _ = self.final_with_a_second_restart()
        published = self.snapshot()
        for dry in (True, False):
            self.assertFalse(seat_events(self.db, 2021, [mid], dry_run=dry)[mid].changes)
            self.assertEqual(self.snapshot(), published)

    def test_a_partial_file_around_the_second_restart_cannot_reverse_the_events(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, home, _, striker = self.final_with_a_second_restart()
        # The provider can replace the action list before settling its periods.
        self.x("DELETE FROM core.match_actions WHERE season_id=2021 AND match_id=%s AND type_code=17", (mid,))
        published = self.snapshot()
        raw = RawHalves(whole=False)
        raw.add(16, 601, home, striker, 106, 4, 37)
        for dry in (True, False):
            replay = settle_opta_halves(self.db, {(2021, mid): raw}, dry_run=dry)
            self.assertEqual((replay["matches"], replay["events"]), (0, 0))
            self.assertEqual(self.snapshot(), published)

    def test_a_lone_second_booking_cannot_jump_a_card_with_no_raw_clock(self):
        from vega.panna.halves import RawHalves, seat_events, settle_opta_halves

        sample = ("b4kdgqebrvi2t449m3ku7ih3o", "99xu9ofwhlbp0lg1j4eiplgrg", "ewsf6evtguu9j7k6js4tlgl89",
                  2023, "2023-11-25", (0, 0, 0, 0, 0, 0, 6, 5))
        batista, larrazabal = "4k2wic25asdlmuqr17e3s6nkl", "28d418ajrp2wn77h3nqwee295"
        mid, _, away, p = self.stage(sample, "Taca_de_Portugal", [
            ("H", "yellow_card", 96, None, "955yw97qoi7rsgbwqq5mm86sq"),
            ("A", "yellow_card", 106, "extra_time", batista),
            ("A", "yellow_card", 107, "extra_time", larrazabal),
        ])
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,team_id,player_id,type_code,minute,period_code)
                  VALUES(2023,%s,1,%s,%s,17,106,3)""", (mid, away, p[larrazabal]))
        self.verified_change(sample, mid)
        published = self.snapshot()
        seat_events(self.db, 2023, [mid])
        self.assertEqual(self.snapshot(), published)
        raw = RawHalves(whole=False)
        raw.add(17, 347, away, p[larrazabal], 106, 3, 0)
        self.assertEqual(settle_opta_halves(self.db, {(2023, mid): raw})["matches"], 0)
        self.assertEqual(self.snapshot(), published)

    def test_a_fresh_pair_of_raw_periods_still_overrides_a_stale_order(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, home, booked, striker = self.final_with_a_second_restart()
        raw = RawHalves()
        raw.add(17, 701, home, booked, 108, 4, 4)
        raw.add(16, 702, home, striker, 106, 4, 37)
        settle_opta_halves(self.db, {(2021, mid): raw})
        self.assertEqual(self.x("""SELECT minute FROM core.match_events WHERE season_id=2021
                         AND match_id=%s AND minute IN (106,108) ORDER BY seq""", (mid,)).fetchall(),
                         [(106,), (108,)])

    def test_another_players_clock_cannot_reverse_a_published_restart(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, home, booked, striker = self.final_with_a_second_restart()
        away, = self.x("SELECT away_team_id FROM core.matches WHERE id=%s", (mid,)).fetchone()
        published = self.snapshot()
        for side, actor in [(home, striker), (away, booked), (home, None)]:
            raw = RawHalves(whole=False)
            raw.add(17, 701, side, actor, 108, 4, 4)
            raw.add(16, 702, home, striker, 106, 4, 37)
            self.assertEqual(settle_opta_halves(self.db, {(2021, mid): raw})["matches"], 0)
            self.assertEqual(self.snapshot(), published)

    def test_one_unrelated_action_cannot_break_an_interval_tie(self):
        from vega.panna.halves import seat_events

        mid, _, away, players = self.stage(ALTACH, "Austrian_Cup", self.austria_with_stoppages())
        self.verified_change(ALTACH, mid)
        self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, team_id, player_id, type_code,
                  minute, second, period_code) VALUES (2025,%s,1,%s,%s,16,105,49,4)""", (mid, away, players[HRSTIC]))
        published = self.snapshot()
        seat_events(self.db, 2025, [mid])
        self.assertEqual(self.snapshot(), published)

    def test_an_unidentified_restart_substitution_stays_after_the_first_period_winner(self):
        from vega.panna.halves import seat_events

        sample = ("5i1qr4u0b2tswypqbipfqgi6s", "xo0ez59u85buofcsowdvv6bx", "a4wlpee3xss8dpq53asz12plz",
                  2023, "2023-11-18", (1, 2, 1, 1, 1, 2, None, None))
        mid, _, away, _ = self.stage(sample, "Bulgarian_Cup", [
            ("H", "goal", 58, "second_half", "17h0g1c9v3qo9gy0hwajvoq1h"),
            ("A", "goal", 60, "second_half", None),
            ("A", "yellow_card", 91, None, "7y230sh2afu3hesvbthul5o2c"),
            ("H", "yellow_card", 91, None, "679sc2c9cm1jxjhdvdwvvz2i2"),
            ("A", "substitution", 97, None, "e3xsrspideqsbd098pkvr0bqi", "daeywpyuycbdccd0hijiqxzx0"),
            ("A", "goal", 107, "extra_time", None),
            ("H", "substitution", 106, "extra_time", "3jyc4u0vditzqdroi7pzig6ei"),
        ])
        self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, team_id, type_code,
                  minute, period_code) VALUES (2023,%s,1,%s,16,107,3)""", (mid, away))
        self.verified_change(sample, mid)
        published = self.snapshot()
        seat_events(self.db, 2023, [mid])
        self.assertEqual(self.snapshot(), published)

    def test_a_correction_cannot_cross_an_unidentified_event_which_keeps_its_slot(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, home, booked, striker = self.final_with_a_second_restart()
        self.x("""UPDATE core.match_events SET seq=seq*10,minute=CASE WHEN minute=106 THEN 107 ELSE minute END
                   WHERE season_id=2021 AND match_id=%s""", (mid,))
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period)
                  VALUES (2021,%s,55,%s,'substitution',106,'extra_time')""", (mid, home))
        published = self.snapshot()
        # Sorting by rank alone swaps both named players across the unknown change.
        raw = RawHalves(whole=False)
        raw.add(17, 801, home, booked, 108, 4)
        raw.add(16, 802, home, striker, 107, 3)
        self.assertEqual(settle_opta_halves(self.db, {(2021, mid): raw})["matches"], 0)
        self.assertEqual(self.snapshot(), published)

    def test_an_independent_late_swap_needs_the_right_substitution_roles(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, home, off, on = self.final_with_a_second_restart()
        away, scorer = self.x("""SELECT team_id,player_id FROM core.match_events
                                 WHERE season_id=2021 AND match_id=%s AND minute=112""", (mid,)).fetchone()
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,
                         player_id,related_player_id) VALUES (2021,%s,8,%s,'substitution',110,'extra_time',%s,%s)""",
               (mid, home, off, on))
        published = self.snapshot()
        for out_type, in_type in [(18, 18), (19, 18), (18, 19)]:
            raw = RawHalves(whole=False)
            raw.add(out_type, 901, home, off, 110, 4, 22)
            raw.add(in_type, 902, home, on, 110, 4, 22)
            raw.add(16, 903, away, scorer, 112, 4, 48)
            result = settle_opta_halves(self.db, {(2021, mid): raw})
            if (out_type, in_type) != (18, 19):
                self.assertEqual(result["matches"], 0)
                self.assertEqual(self.snapshot(), published)
            else:
                self.assertEqual(result["matches"], 1)
                self.assertEqual(self.x("""SELECT minute FROM core.match_events WHERE season_id=2021
                               AND match_id=%s AND minute>=105 ORDER BY seq""", (mid,)).fetchall(),
                                 [(108,), (106,), (110,), (112,)])

    def test_a_late_append_is_still_seated_among_the_other_events(self):
        from vega.panna.halves import seat_events

        mid, home, _, _ = self.final_with_a_second_restart()
        for seq, minute in [(8, 101), (9, 110), (10, 107)]:
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period)
                      VALUES (2021,%s,%s,%s,'substitution',%s,'extra_time')""", (mid, seq, home, minute))
        seat_events(self.db, 2021, [mid], inserted={mid: {8, 9, 10}})
        self.assertEqual(self.x("""SELECT minute FROM core.match_events WHERE season_id=2021
                         AND match_id=%s AND minute>100 ORDER BY seq""", (mid,)).fetchall(),
                         [(101,), (108,), (106,), (107,), (110,), (112,)])
        published = self.snapshot()
        seat_events(self.db, 2021, [mid], appended=False)
        self.assertEqual(self.snapshot(), published)

    def austria_with_stoppages(self):
        # 91:19, 91:24, then play resumes at 91:16. At the next break
        # 105:49 comes before the substitution recorded as 105:00.
        return [
            ("H", "goal", 79, "second_half", "agw53wr2bkgz3exewmmpw9hqs"),
            ("A", "yellow_card", 91, "second_half", GUGGANIG),
            ("A", "goal", 91, None, HRSTIC),
            ("A", "goal", 91, None, OSWALD),
            ("A", "substitution", 105, "extra_time", OSWALD, MILOJEVIC),
            ("A", "goal", 105, "extra_time", HRSTIC),
        ]

    def test_reviewed_ties_follow_play_across_both_restarts_and_complete_imports(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.halves import seat_events
        from vega.panna.ingest import load_events

        rows = self.austria_with_stoppages()
        mid, _, _, people = self.stage(ALTACH, "Austrian_Cup", rows, is_penalty=False)
        self.verified_change(ALTACH, mid)
        expected = [(people[OSWALD], "second_half"), (people[GUGGANIG], "second_half"),
                    (people[HRSTIC], "extra_time"), (people[HRSTIC], "extra_time"),
                    (people[OSWALD], "extra_time")]
        self.assertEqual(self.x("""SELECT player_id, period::text FROM core.match_events
                    WHERE season_id=2025 AND match_id=%s AND minute>=90 ORDER BY seq""", (mid,)).fetchall(), expected)
        original = self.snapshot()
        entries = [dict(match_id=ALTACH[0], competition="Austrian_Cup", season="2025-2026",
                        team_id=ALTACH[1 if side == "H" else 2], event_type=kind, minute=m, second=sec,
                        player_id="" if other else who, player_off_id=who if other else "",
                        player_on_id=other[0] if other else "")
                   for (side, kind, m, _, who, *other), sec in zip(rows, (12, 24, 16, 19, 0, 49), strict=True)]
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            earlier_card = [entries[0], dict(entries[1], second=17), *entries[2:]]
            for batch in (entries, entries[::-1], entries[1:], earlier_card):
                pq.write_table(pa.Table.from_pylist(batch), path)
                self.assertEqual(load_events(self.db, path)[1], 0)
                for appended in (True, False):
                    seat_events(self.db, 2025, [mid], appended=appended)
                self.assertEqual(self.snapshot()[:4], original[:4])

    def test_same_minute_order_never_overrides_an_opposing_clock(self):
        mid, _, away, people = self.stage(ALTACH, "Austrian_Cup", self.austria_with_stoppages())
        for action, phase, minute, who in [(17, 3, 91, GUGGANIG), (19, 2, 105, MILOJEVIC)]:
            with self.subTest(who=who):
                self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute,team_id,player_id)
                          VALUES(2025,%s,1,%s,%s,%s,%s,%s)""", (mid, action, phase, minute, away, people[who]))
                self.assertEqual(self.preview()["matches"], 0)
            self.x("DELETE FROM core.match_actions WHERE season_id=2025 AND match_id=%s", (mid,))
        self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,minute,second,period,player_id,outcome)
                  VALUES(2025,%s,%s,1,105,49,'second_half',%s,'goal')""", (mid, away, people[HRSTIC]))
        self.assertEqual(self.preview()["matches"], 0)
        self.x("UPDATE core.shots SET period='extra_time' WHERE season_id=2025 AND match_id=%s", (mid,))
        self.assertEqual(self.preview()["matches"], 1)

    def test_partial_raw_restart_cannot_reverse_a_published_interval_goal(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, _, away, people = self.stage(ALTACH, "Austrian_Cup", self.austria_with_stoppages())
        self.verified_change(ALTACH, mid)
        original = self.snapshot()
        for minute in (105, 104):
            with self.subTest(minute=minute), self.db.transaction(force_rollback=True):
                raw = RawHalves(whole=False)
                raw.add(16, 105, away, people[HRSTIC], minute, 4, 49)
                result = settle_opta_halves(self.db, {(2025, mid): raw})
                self.assertEqual((result["matches"], result["events"]), (0, 0))
                self.assertEqual(self.snapshot(), original)

    def test_confirming_raw_actions_do_not_block_a_reviewed_tie(self):
        mid, _, away, people = self.stage(ALTACH, "Austrian_Cup", self.austria_with_stoppages())
        for action, who, m, sec, period in ((16, HRSTIC, 91, 16, 3), (16, OSWALD, 91, 19, 2),
                                            (17, GUGGANIG, 91, 24, 2), (16, HRSTIC, 104, 49, 3)):
            with self.subTest(player=who, action=action, minute=m):
                self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute,second,team_id,player_id)
                          VALUES(2025,%s,1,%s,%s,%s,%s,%s,%s)""", (mid, action, period, m, sec, away, people[who]))
                self.assertEqual(self.preview()["matches"], 1)
            self.x("DELETE FROM core.match_actions WHERE season_id=2025 AND match_id=%s", (mid,))

    def test_a_raw_booking_that_precedes_the_goal_blocks_the_reviewed_tie(self):
        mid, _, away, people = self.stage(ALTACH, "Austrian_Cup", self.austria_with_stoppages())
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute,second,team_id,player_id)
                  VALUES(2025,%s,1,17,2,91,17,%s,%s)""", (mid, away, people[GUGGANIG]))
        self.assertEqual(self.preview()["matches"], 0)
        self.x("UPDATE core.match_actions SET minute=90 WHERE season_id=2025 AND match_id=%s", (mid,))
        self.assertEqual(self.preview()["matches"], 0)

    def test_a_different_participant_cannot_inherit_a_reviewed_place(self):
        rows = self.austria_with_stoppages()
        rows[1] = (*rows[1][:4], "other-player")
        rows[4] = (*rows[4][:5], "other-substitute")
        mid, _, _, people = self.stage(ALTACH, "Austrian_Cup", rows)
        self.verified_change(ALTACH, mid)
        self.assertEqual(self.x("""SELECT player_id FROM core.match_events
                    WHERE season_id=2025 AND match_id=%s AND minute>=90 ORDER BY seq""", (mid,)).fetchall(),
                         [(people[k],) for k in ("other-player", OSWALD, HRSTIC, OSWALD, HRSTIC)])

    def slovan(self):
        return [
            ("A", "goal", 54, "second_half", "d6r3vkalhudms84f6fs415wid"),
            ("A", "substitution", 91, None, "15ni7spv3mcasa31bietl6ndh", "ed0umfmx88ne7bmz3e71qvyzt"),
            ("H", "yellow_card", 92, None, "earki4hdejtjz2fmlmt2z60ut"),
            ("H", "goal", 94, None, "5ued3tuo8kbnrgn8nidw2qfv9"),
            ("H", "second_yellow", 97, None, "2oelg4qzc5due7w9ue0af26l1"),
            ("A", "yellow_card", 97, None, "15ni7spv3mcasa31bietl6ndh"),
            ("H", "yellow_card", 97, None, None),
            ("A", "goal", 101, None, "1lyrbno1lr5gz5bvh97p8jfqi"),
            ("H", "goal", 108, "extra_time", "a6aaqfuxb2j4ipa7hs3g0y2g9"),
        ]

    def slovan_file(self):
        return [dict(match_id=SLOVAN[0], team_id=SLOVAN[1 if side == "H" else 2], competition="UEL",
                     season="2022-2023", event_type=kind, player_id="" if other else who or "",
                     player_name="", assist_player_id="",
                     player_on_id=other[0] if other else "", player_off_id=who if other else "", minute=m, second=0)
                for side, kind, m, _, who, *other in self.slovan()]

    def test_staff_identity_is_protected_before_review_and_after_a_stale_player_link(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events

        rows = self.slovan()
        mid, *_ = self.stage(SLOVAN, "UEL", rows, is_penalty=False)
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            for state in ("initial", "published", "lost_link"):
                if state == "published":
                    self.verified_change(SLOVAN, mid)
                if state == "lost_link":
                    self.x("UPDATE core.provider_ids SET is_current=false WHERE provider_key=%s", (rows[4][4],))
                before = self.snapshot()
                for change in ({"player_id": rows[2][4]}, {"player_name": "Pending player"}, {"second": None}):
                    with self.subTest(state=state, change=change):
                        incoming = self.slovan_file()
                        incoming[6].update(change)
                        pq.write_table(pa.Table.from_pylist(incoming), path)
                        self.assertEqual(load_events(self.db, path)[1], 0)
                        self.assertEqual(self.snapshot()[:4], before[:4])

    def test_staff_booking_before_extra_time_has_no_player_even_after_reload(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events

        rows = self.slovan()
        # A previous import sorted by internal team ID. The staff card
        # belongs after the two players' cards even when it arrived first.
        original = rows[:4] + [rows[6], rows[5], rows[4]] + rows[7:]
        mid, home, away, p = self.stage(SLOVAN, "UEL", original, is_penalty=False)
        self.verified_change(SLOVAN, mid)
        self.assertEqual(self.x("""SELECT team_id,event_type::text,minute,period::text,player_id FROM core.match_events
                   WHERE season_id=2022 AND match_id=%s AND minute IN (97,91) ORDER BY seq""", (mid,)).fetchall(),
                         [(home, "second_yellow", 97, "second_half", p[rows[4][4]]),
                          (away, "yellow_card", 97, "second_half", p[rows[5][4]]),
                          (home, "yellow_card", 97, "second_half", None),
                          (away, "substitution", 91, "extra_time", p[rows[1][4]])])
        before = self.snapshot()
        entries = self.slovan_file()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            for change in ({}, {"player_id": rows[2][4]}, {"player_id": "still-unlinked"},
                           {"second": 1}, {"team_id": SLOVAN[2]}):
                incoming = entries[:6] + [dict(entries[6], **change)] + entries[7:]
                pq.write_table(pa.Table.from_pylist(incoming[::-1]), path)
                self.assertEqual(load_events(self.db, path)[1], 0)
                self.assertEqual(self.snapshot()[:4], before[:4])

    def test_named_card_without_a_player_link_is_not_a_staff_booking(self):
        mid, *_ = self.stage(SLOVAN, "UEL", self.slovan())
        self.x("""UPDATE core.match_events SET player_name='Name still under review'
                  WHERE season_id=2022 AND match_id=%s AND seq=7""", (mid,))
        before = self.snapshot()
        self.assertEqual(self.preview(SLOVAN)["matches"], 0)
        self.assertEqual(self.snapshot(), before)

    def test_a_named_card_elsewhere_does_not_invalidate_the_reviewed_goal(self):
        mid, *_ = self.stage(ALTACH, "Austrian_Cup", [
            *self.austria_with_stoppages(), ("H", "yellow_card", 112, "extra_time", None)])
        self.x("""UPDATE core.match_events SET player_name='Name awaiting a link'
                  WHERE season_id=2025 AND match_id=%s AND minute=112""", (mid,))
        self.verified_change(ALTACH, mid)
        self.assertEqual(self.x("""SELECT player_name FROM core.match_events
                     WHERE season_id=2025 AND match_id=%s AND minute=112""", (mid,)).fetchone(),
                         ("Name awaiting a link",))

    def test_an_expanded_file_cannot_overwrite_a_staff_review_or_insert_into_a_tie(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events, repair_opta_events

        mid, *_ = self.stage(SLOVAN, "UEL", self.slovan(), is_penalty=False)
        self.verified_change(SLOVAN, mid)
        entries = self.slovan_file()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            for kind in ("competing_event", "staff_partner", "stored_name"):
                with self.subTest(kind=kind):
                    incoming = [dict(e) for e in entries]
                    incoming.append(dict(incoming[2], event_type="red_card", minute=97 if kind == "competing_event" else 115))
                    if kind == "staff_partner":
                        incoming[6]["assist_player_id"] = "unlinked-player"
                    if kind == "stored_name":
                        self.x("""UPDATE core.match_events SET player_name='Pending confirmation'
                                  WHERE season_id=2022 AND match_id=%s AND minute=97 AND player_id IS NULL""", (mid,))
                    before = self.snapshot()
                    pq.write_table(pa.Table.from_pylist(incoming), path)
                    self.assertEqual(repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 0)
                    self.assertEqual(load_events(self.db, path)[1], 0)
                    self.assertEqual(self.snapshot()[:4], before[:4])

    def test_a_new_card_far_from_a_reviewed_tie_can_still_arrive(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events

        mid, *_ = self.stage(SLOVAN, "UEL", self.slovan(), is_penalty=False)
        self.verified_change(SLOVAN, mid)
        incoming = self.slovan_file()
        incoming.append(dict(incoming[2], event_type="red_card", minute=115))
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            pq.write_table(pa.Table.from_pylist(incoming), path)
            self.assertGreater(load_events(self.db, path)[1], 0)
            self.assertEqual(self.x("""SELECT minute, event_type::text FROM core.match_events
                         WHERE season_id=2022 AND match_id=%s ORDER BY seq DESC LIMIT 1""", (mid,)).fetchone(),
                             (115, "red_card"))

    def test_one_fractional_tick_does_not_abort_the_whole_provider_batch(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events, repair_opta_events

        mid, *_ = self.stage(SLOVAN, "UEL", self.slovan(), is_penalty=False)
        self.verified_change(SLOVAN, mid)
        before = self.snapshot()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            for field, value in (("minute", 97.1), ("second", 0.1)):
                with self.subTest(field=field):
                    incoming = self.slovan_file()
                    incoming[6][field] = value
                    incoming.append(dict(incoming[2], event_type="red_card", minute=115))
                    pq.write_table(pa.Table.from_pylist(incoming), path)
                    self.assertEqual(repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 0)
                    self.assertEqual(load_events(self.db, path)[1], 0)
                    self.assertEqual(self.snapshot()[:4], before[:4])

    def test_retired_player_keys_cannot_restore_an_old_order_or_supply_a_missing_tick(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events, repair_opta_events

        rows = self.slovan()
        mid, home, _, people = self.stage(SLOVAN, "UEL", rows, is_penalty=False)
        self.verified_change(SLOVAN, mid)
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES('player','opta','retired-alias',%s,false)""", (people[rows[4][4]],))
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            for case in ("retired_alias", "stale_link"):
                with self.subTest(case=case):
                    incoming = self.slovan_file()
                    if case == "retired_alias":
                        incoming[4].update(player_id="retired-alias", second=None)
                    else:
                        self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, type_code,
                                  period_code, minute, team_id) VALUES(2022,%s,1,1,1,12,%s)""", (mid, home))
                        self.x("UPDATE core.provider_ids SET is_current=false WHERE provider_key=%s", (rows[2][4],))
                    incoming.append(dict(incoming[2], event_type="red_card", minute=115))
                    before = self.snapshot()
                    pq.write_table(pa.Table.from_pylist(incoming), path)
                    self.assertEqual(repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 0)
                    self.assertEqual(load_events(self.db, path)[1], 0)
                    self.assertEqual(self.snapshot()[:4], before[:4])

    def test_a_player_correction_cannot_strip_the_name_from_a_disputed_card(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets

        mid, *_ = self.stage(SLOVAN, "UEL", self.slovan(), is_penalty=False)
        self.verified_change(SLOVAN, mid)
        self.x("""UPDATE core.match_events SET player_name='Name awaiting a link'
                  WHERE season_id=2022 AND match_id=%s AND minute=97 AND player_id IS NULL""", (mid,))
        before = self.snapshot()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            incoming = self.slovan_file()
            incoming.append(dict(incoming[2], event_type="red_card", minute=115))
            pq.write_table(pa.Table.from_pylist(incoming), path)
            for dry in (True, False):
                with self.subTest(dry=dry), self.db.transaction(force_rollback=True):
                    result = _replay_opta_match_facts_from_parquets(
                        self.db, [(2022, mid, SLOVAN[0])], replay_actions=False, replay_events=True,
                        opta_events_path=path, allow_remote=False, dry_run=dry)
                    self.assertNotIn(mid, result["replayed_events_mids"])
                    self.assertEqual(self.snapshot()[:4], before[:4])

    def test_a_merged_fixture_cannot_be_rebuilt_from_a_single_clock_sheet(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events, repair_opta_events

        mid, *_ = self.stage(SLOVAN, "UEL", self.slovan(), is_penalty=False)
        self.verified_change(SLOVAN, mid)
        self.x("INSERT INTO core.match_redirects(old_match_id,match_id) VALUES(%s,%s)", (mid+1000, mid))
        incoming = self.slovan_file()
        incoming.append(dict(incoming[2], event_type="red_card", minute=115))
        before = self.snapshot()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            pq.write_table(pa.Table.from_pylist(incoming), path)
            self.assertEqual(repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 0)
            self.assertEqual(load_events(self.db, path)[1], 0)
        self.assertEqual(self.snapshot()[:4], before[:4])

    def test_an_unmatched_fixture_cannot_lose_unrelated_events_on_replay(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna.ingest import load_events, repair_opta_events

        mid, *_ = self.stage(SLOVAN, "UEL", self.slovan(), is_penalty=False)
        self.verified_change(SLOVAN, mid)
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (mid,))
        original = self.snapshot()
        with TemporaryDirectory() as work:
            path = Path(work) / "opta_events.parquet"
            for incoming in ([self.slovan_file()[6]], self.slovan_file()[1:]):
                with self.subTest(count=len(incoming)):
                    pq.write_table(pa.Table.from_pylist(incoming), path)
                    self.assertEqual(repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 0)
                    self.assertEqual(load_events(self.db, path)[1], 0)
                    self.assertEqual(self.snapshot()[:4], original[:4])

    def test_staff_report_never_licenses_a_player_or_a_duplicate_booking(self):
        mid, home, _, p = self.stage(SLOVAN, "UEL", self.slovan())
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,player_id)
                  VALUES(2022,%s,10,%s,'yellow_card',97,%s)""", (mid, home, p[self.slovan()[2][4]]))
        for only_named in (False, True):
            if only_named:
                self.x("DELETE FROM core.match_events WHERE season_id=2022 AND match_id=%s AND seq=7", (mid,))
            before = self.snapshot()
            proposal = self.preview(SLOVAN)
            self.assertEqual(proposal["matches"], 0)
            self.assertIn(SLOVAN[0], proposal["held"])
            self.assertEqual(self.snapshot(), before)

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
