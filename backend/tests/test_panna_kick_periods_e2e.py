"""A penalty in the match and kicks of the shoot-out can even share a second."""

from test_panna_halves_e2e import A, H, GOAL, MISS, SAVED, CARD, OptaFilesCase


def series(owner, base=90):
    # A 4–1 decision. The second kick of the round can coincide with a real equaliser.
    return [
        (owner, key, base + offset, second, team, player, kind, "Penalty")
        for key, offset, second, team, player, kind in [
            (101, 0, 40, H, "h1", GOAL),
            (102, 1, 45, A, "a1", GOAL),
            (103, 2, 20, H, "h2", GOAL),
            (104, 3, 10, A, "a2", SAVED),
            (105, 3, 52, H, "h3", GOAL),
            (106, 4, 33, A, "a3", MISS),
            (107, 5, 14, H, "h4", GOAL),
        ]
    ]


def conversions(case):
    """Three source sequences with the on-field goals. Only successful kicks were reported."""
    home, away, score, sequence = {
        "cup-a": (67, 50, (3, 4), [
            (2670660717, 121, A), (2670660737, 122, H), (2670660801, 123, A), (2670660815, 124, H),
            (2670660837, 125, A), (2670660863, 126, H), (2670660921, 127, A)]),
        "cup-b": (49, 4, (3, 4), [
            (2581071083, 121, H), (2581071143, 122, A), (2581071245, 123, H), (2581071339, 124, A),
            (2581071421, 125, H), (2581071503, 126, A), (2581071597, 128, A)]),
        "cup-c": (73, 84, (4, 1), [
            (2612012539, 121, H), (2612012651, 122, A), (2612012701, 123, H),
            (2612012931, 125, H), (2612013017, 127, H)]),
    }[case]
    start = sequence[0][0]
    played = [(case, start - 2, home, 0, H, "h1", GOAL),
              (case, start - 1, away, 0, A, "a1", GOAL)]
    shots = sorted(played, key=lambda a: a[2])
    goals = [(case, "goal", minute, 0, team, actor, None) for _, _, minute, _, team, actor, _ in shots]
    shots.extend((case, key, minute, 0, team, None, GOAL,
                  "Penalty" if key in (2670660737, 2581071083, 2581071339) else "OpenPlay")
                 for key, minute, team in sequence)
    raw = [(case, key, GOAL, 5, minute, 0, team, None) for key, minute, team in sequence]
    return score, goals, shots, raw


def conversion_match(test, case, *, published=True):
    score, goals, shots, raw = conversions(case)
    extra = 1 if case == "cup-c" else None
    h, a = score if published else (None, None)
    mid = test.match(case, days=10, home_score_90=1, away_score_90=1, home_score_et=extra, away_score_et=extra,
                     home_penalty_score=h, away_penalty_score=a)
    test.sync(events=goals, shots=shots, raw=raw)
    return mid


class KickPeriods(OptaFilesCase):
    def test_a_real_goal_and_a_conversion_at_129_for_the_same_club_stay_separate(self):
        owner = "overlap"
        mid = self.match(owner, days=8, score=(1, 2), home_score_90=0, away_score_90=1,
                         home_score_et=1, away_score_et=2, home_penalty_score=6, away_penalty_score=5)
        played = [(2649198771, 72, A, "a1", 2), (2649198833, 105, A, "a2", 3), (2649198727, 129, H, "h1", 4)]
        kicks = [(2649199111, 122, A), (2649199169, 123, H), (2649199235, 124, A), (2649199293, 125, H),
                 (2649199351, 126, A), (2649199651, 127, H), (2649199733, 128, A), (2649199787, 129, H),
                 (2649199881, 133, H), (2649199931, 134, A), (2649200103, 137, H)]
        raw = [(owner, key, GOAL, phase, m, 0, t, p) for key, m, t, p, phase in played]
        raw.extend((owner, k, GOAL, 5, m, 0, t, None) for k, m, t in kicks)
        shots = [(owner, key, m, 0, t, p, GOAL) for key, m, t, p, _ in played]
        shots.extend((owner, k, m, 0, t, None, GOAL, "Penalty") for k, m, t in kicks)
        events = [(owner, "goal", m, 0, t, p, None) for _, m, t, p, _ in played]
        self.sync(events=events, shots=shots, raw=raw)
        self.db.execute("""UPDATE core.shots SET period='penalties' WHERE season_id=2026 AND match_id=%s
                        AND situation='penalty'""", (mid,))
        self.sync(raw=[*raw, (owner, 80, CARD, 2, 70, 0, H, "h1")])
        self.assertEqual(self.phases(mid), {2649198771: "second_half", 2649198833: "extra_time",
                                           2649198727: "extra_time", **{k: "penalties" for k, _, _ in kicks}})
        self.assertEqual(self.score(mid), (1, 2, 6, 5))

    def test_only_the_recorded_conversions_survive_an_action_and_a_shot_file_replay(self):
        for case in ("cup-a", "cup-b", "cup-c"):
            with self.subTest(case=case):
                mid = conversion_match(self, case)
                score, _, file, raw = conversions(case)
                # The match was already published with the correct periods before the next refresh.
                self.db.execute("""UPDATE core.shots SET period='penalties'
                        WHERE season_id=2026 AND match_id=%s AND minute>=121""", (mid,))
                expected = self.phases(mid)
                self.assertEqual(len(expected), len(file))
                self.assertEqual(sum(p == "penalties" for p in expected.values()), sum(score))
                more_shots = [(case, file[0][1] - 3, 1, 0, H, "h2", SAVED), *file]
                for kind, rows in [("raw", [*raw, (case, 99, CARD, 2, 70, 0, H, "h1")]), ("shots", more_shots)]:
                    with self.subTest(asset=kind):
                        self.db.execute("""UPDATE core.shots SET period='penalties'
                            WHERE season_id=2026 AND match_id=%s AND minute>=121""", (mid,))
                        self.sync(**{kind: rows})
                        expected_periods = expected if kind == "raw" else {more_shots[0][1]: "first_half", **expected}
                        self.assertEqual(self.phases(mid), expected_periods)
                        self.assertEqual(self.score(mid), (1, 1, *score))

    def score(self, mid):
        return self.db.execute("""SELECT home_score,away_score,home_penalty_score,away_penalty_score
            FROM core.matches WHERE id=%s""", (mid,)).fetchone()

    def phases(self, mid):
        return {key: phase for key, (_, phase) in self.shots(mid).items()}

    def test_partial_replay_repairs_the_first_last_and_saved_kicks_without_changing_the_result(self):
        for i, key in enumerate((101, 104, 107, 106)):
            with self.subTest(key=key):
                owner = f"return{i}"
                mid = self.match(owner, score=(0, 1), home_penalty_score=4, away_penalty_score=1)
                attempts = [(owner, 5, 65, 20, A, "a2", GOAL), *series(owner)]
                self.sync(shots=attempts, raw=[(owner, 99, CARD, 2, 72, 10, H, "h3")])
                self.db.execute("""UPDATE core.shots SET period='second_half'
                    WHERE season_id=2026 AND match_id=%s AND provider_shot_key=%s""", (mid, str(key)))
                self.sync(shots=list(reversed(attempts)))
                self.assertEqual(self.phases(mid), {5: "second_half", **dict.fromkeys(range(101, 108), "penalties")})
                self.assertEqual(self.score(mid), (0, 1, 4, 1))

    def test_two_missing_kicks_in_a_narrow_win_are_not_played_goals(self):
        mid = self.match("cup", score=(0, 0), home_penalty_score=4, away_penalty_score=5)
        attempts = [("cup", 50+i, 90+i, 8, (H,A)[i%2], ("h1","a1")[i%2],
                     SAVED if i == 6 else GOAL, "Penalty") for i in range(10)]
        self.sync(shots=attempts, raw=[("cup", 99, CARD, 2, 72, 10, H, "h3")])
        self.db.execute("""UPDATE core.shots SET period='second_half'
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('51','59')""", (mid,))
        self.sync(shots=attempts)
        self.assertEqual(self.phases(mid), dict.fromkeys(range(50, 60), "penalties"))
        self.assertEqual(self.score(mid), (0, 0, 4, 5))

    def test_a_real_equaliser_and_a_converted_kick_same_club_minute_and_second(self):
        for base, played, extra in [(90, "second_half", {}), (120, "extra_time", {
                "home_score_90": 0, "away_score_90": 0, "home_score_et": 1, "away_score_et": 1})]:
            with self.subTest(base=base):
                owner = f"cup{base}"
                mid = self.match(owner, home_penalty_score=4, away_penalty_score=1, **extra)
                start = 68 if base == 90 else 110
                attempts = [(owner, 4, start, 8, H, "h2", GOAL),
                            (owner, 5, base+1, 45, A, "a3", GOAL, "Penalty"), *series(owner, base)]
                self.sync(events=[(owner, "goal", start, 8, H, "h2", None),
                                  (owner, "goal", base+1, 45, A, "a3", None)], shots=attempts)
                expected = {4: played, 5: played, **dict.fromkeys(range(101, 108), "penalties")}
                self.assertEqual(self.phases(mid), expected)
                self.sync(raw=[(owner, 99, CARD, 4 if extra else 2, base, 40, H, "h3")])
                self.assertEqual(self.phases(mid), expected)
                self.sync(shots=attempts[::-1])
                self.assertEqual(self.phases(mid), expected)
                self.assertEqual(self.score(mid), (1, 1, 4, 1))

    def test_the_explicit_period_of_a_penalty_beats_a_plausible_series(self):
        mid = self.match("raw", score=(0, 0), home_penalty_score=4, away_penalty_score=1)
        self.sync(shots=series("raw"), raw=[("raw", 104, SAVED, 2, 93, 10, A, "a2")])
        self.assertEqual(self.phases(mid)[104], "second_half")
        self.sync(shots=series("raw"))
        self.assertEqual(self.phases(mid)[104], "second_half")

    def test_a_saved_penalty_can_be_later_on_the_clock_than_the_last_kick(self):
        mid = self.match("cup", score=(1, 0), home_penalty_score=4, away_penalty_score=1)
        attempts = [("cup", 80, 31, 5, H, "h1", GOAL),
                    ("cup", 81, 97, 3, A, "a1", SAVED, "Penalty"), *series("cup")]
        self.sync(shots=attempts)
        expected = {80: "first_half", 81: "second_half", **dict.fromkeys(range(101, 108), "penalties")}
        self.assertEqual(self.phases(mid), expected)
        self.sync(raw=[("cup", 99, CARD, 2, 89, 15, H, "h4")])
        self.assertEqual(self.phases(mid), expected)

    def test_a_save_and_its_rebound_are_in_play_even_if_the_clock_overlaps_the_series(self):
        mid = self.match("cup", score=(1, 1), home_penalty_score=4, away_penalty_score=1)
        attempts = [("cup", 1, 68, 0, A, "a3", GOAL),
                    ("cup", 2, 90, 32, H, "h1", SAVED, "Penalty"),
                    ("cup", 3, 90, 34, H, "h1", GOAL), *series("cup")]
        self.sync(events=[("cup", "goal", 68, 0, A, "a3", None), ("cup", "goal", 90, 34, H, "h1", None)],
                  shots=attempts)
        self.assertEqual(self.phases(mid), {1: "second_half", 2: "second_half", 3: "second_half",
                                            **dict.fromkeys(range(101, 108), "penalties")})

    def test_two_possible_starts_still_agree_on_the_sixth_kick(self):
        mid = self.match("cup", score=(0, 0), home_penalty_score=3, away_penalty_score=1)
        kinds = [MISS, GOAL, GOAL, SAVED, GOAL, SAVED, MISS, MISS, GOAL]
        attempts = [("cup", i+51, 91+i, 8, (H, A)[i%2], ("h1", "a1")[i%2], kind, "Penalty")
                    for i, kind in enumerate(kinds)]
        self.sync(shots=attempts, raw=[("cup", 98, CARD, 2, 82, 0, A, "a1")])
        self.db.execute("""UPDATE core.shots SET period='second_half'
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key IN ('51','56')""", (mid,))
        self.sync(shots=attempts)
        self.assertEqual(self.phases(mid), {51: "second_half", **dict.fromkeys(range(52, 60), "penalties")})
        self.assertEqual(self.score(mid), (0, 0, 3, 1))

    def test_a_penalty_before_the_end_of_extra_time_is_not_a_kick(self):
        mid = self.match("cup", score=(0, 0), home_score_et=0, away_score_et=0,
                         home_score_90=0, away_score_90=0, home_penalty_score=4, away_penalty_score=1)
        self.sync(shots=[("cup", 70, 118, 22, A, "a3", MISS, "Penalty"), *series("cup", 120)])
        self.assertEqual(self.phases(mid), {70: "extra_time", **dict.fromkeys(range(101, 108), "penalties")})

    def test_an_equaliser_can_precede_a_save_by_the_same_taker_at_an_earlier_clock(self):
        mid = self.match("cup", score=(1, 1), home_penalty_score=4, away_penalty_score=1)
        attempts = [("cup", 1, 68, 0, H, "h4", GOAL),
                    ("cup", 2, 93, 17, A, "a2", GOAL), *series("cup")]
        self.sync(events=[("cup", "goal", 68, 0, H, "h4", None), ("cup", "goal", 93, 17, A, "a2", None)],
                  shots=attempts, raw=[("cup", 99, CARD, 2, 82, 0, H, "h1")])
        self.db.execute("""UPDATE core.shots SET period='second_half'
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key='104'""", (mid,))
        self.sync(shots=attempts)
        self.assertEqual(self.phases(mid), {1: "second_half", 2: "second_half",
                                            **dict.fromkeys(range(101, 108), "penalties")})

    def test_a_chronological_replay_cannot_turn_a_kick_into_the_rebound_of_a_later_goal(self):
        mid = self.match("sorted", score=(1, 1), home_penalty_score=4, away_penalty_score=1)
        attempts = [("sorted", 1, 68, 0, H, "h4", GOAL),
                    ("sorted", 2, 93, 17, A, "a2", GOAL), *series("sorted")]
        self.sync(events=[("sorted", "goal", 68, 0, H, "h4", None), ("sorted", "goal", 93, 17, A, "a2", None)],
                  shots=attempts)
        self.db.execute("""UPDATE core.shots SET period='second_half'
            WHERE season_id=2026 AND match_id=%s AND provider_shot_key='104'""", (mid,))
        self.sync(raw=[("sorted", 99, CARD, 2, 82, 0, H, "h1")])
        self.assertEqual(self.phases(mid), {1: "second_half", 2: "second_half",
                                            **dict.fromkeys(range(101, 108), "penalties")})

    def test_a_save_in_the_first_extra_period_is_not_a_seventh_kick_when_score_et_is_missing(self):
        mid = self.match("cup", score=(0, 0), home_penalty_score=3, away_penalty_score=0)
        shots = [("cup", 80, 104, 49, H, "h1", SAVED, "Penalty")]
        shots.extend(("cup", 90+i, 120+i, 2, (A, H)[i%2], ("a1", "h2")[i%2],
                      (SAVED, GOAL)[i%2], "Penalty") for i in range(6))
        self.sync(shots=shots)
        self.assertEqual(self.phases(mid), {80: "extra_time", **dict.fromkeys(range(90, 96), "penalties")})

    def test_in_play_save_after_the_series_clock_ends_with_or_without_a_published_decision(self):
        for base, played, extra in [(90, "second_half", {}), (120, "extra_time", {
                "home_score_90": 0, "away_score_90": 0, "home_score_et": 0, "away_score_et": 0})]:
            for known in (True, False):
                with self.subTest(base=base, known=known):
                    owner = f"saved{base}{known}"
                    decision = dict(home_penalty_score=3, away_penalty_score=0) if known else {}
                    mid = self.match(owner, score=(0, 0), days=113, **decision, **extra)
                    shots = [(owner, 80, base+6, 31, H, "h1", SAVED, "Penalty")]
                    shots.extend((owner, 90+i, base+i, 2, (A, H)[i%2], ("a1", "h2")[i%2],
                                  (SAVED, GOAL)[i%2], "Penalty") for i in range(6))
                    self.sync(shots=shots)
                    expected = {80: played, **dict.fromkeys(range(90, 96), "penalties")}
                    self.assertEqual(self.phases(mid), expected)
                    self.sync(raw=[(owner, 9, CARD, 4 if extra else 2, base-1, 0, H, "h1")])
                    self.assertEqual(self.phases(mid), expected)

    def test_a_rebound_proves_the_save_was_in_play_even_when_both_decisions_are_legal(self):
        for known in (True, False):
            with self.subTest(known=known):
                owner = f"rebound{known}"
                decision = dict(home_penalty_score=3, away_penalty_score=0) if known else {}
                mid = self.match(owner, score=(1, 1), days=120, **decision)
                shots = [(owner, 1, 38, 0, A, "a1", GOAL),
                         (owner, 2, 90, 1, H, "h1", SAVED, "Penalty"), (owner, 3, 90, 3, H, "h1", GOAL)]
                shots.extend((owner, 90+i, 90+i, 30, (A, H)[i%2], ("a1", "h2")[i%2],
                              (SAVED, GOAL)[i%2], "Penalty") for i in range(6))
                self.sync(shots=shots, events=[(owner, "goal", 38, 0, A, "a1", None),
                                               (owner, "goal", 90, 3, H, "h1", None)])
                self.assertEqual(self.phases(mid), {1: "first_half", 2: "second_half", 3: "second_half",
                                                    **dict.fromkeys(range(90, 96), "penalties")})

    def test_a_missing_attempt_cannot_be_replaced_by_a_save_followed_by_a_rebound(self):
        mid = self.match("cup", score=(1, 1), days=140, home_penalty_score=2, away_penalty_score=4)
        shots = [("cup", 1, 25, 51, A, "a1", GOAL),
                 ("cup", 2, 90, 32, H, "h1", SAVED, "Penalty"), ("cup", 3, 90, 34, H, "h1", GOAL)]
        # The second shoot-out attempt (a save) has yet to arrive. Sorted by
        # clock, the in-play save fits its place and even makes the right score.
        shots.extend(("cup", 10+i, m, s, team, player, kind, "Penalty")
                     for i, (m, s, team, player, kind) in enumerate([
                         (90, 1, A, "a1", GOAL), (91, 58, A, "a2", SAVED),
                         (92, 52, H, "h1", GOAL), (94, 11, A, "a3", GOAL),
                         (94, 57, H, "h2", MISS), (95, 46, A, "a1", GOAL),
                         (96, 27, H, "h3", GOAL), (97, 18, A, "a2", GOAL)]))
        self.sync(shots=shots, events=[("cup", "goal", 25, 51, A, "a1", None),
                                       ("cup", "goal", 90, 34, H, "h1", None)])
        self.assertEqual(self.phases(mid)[2], "second_half")
        self.assertEqual(self.score(mid), (1, 1, 2, 4))

    def test_action_replay_without_trustworthy_stored_periods_keeps_saves_in_play(self):
        # A late save falls either inside or after a shoot-out on the reset
        # clock. This replay only has chronological shots, not provider order.
        for scenario, at in (("after", (97, 56)), ("early", (90, 50)), ("late", (101, 45))):
            owner = "lost" + scenario
            rebound = scenario != "after"
            mid = self.match(owner, days=132, score=(1, 1) if rebound else (0, 0),
                             home_penalty_score=4, away_penalty_score=1)
            minute, second = at
            shots = [(owner, 2, minute, second, H, "h4", SAVED, "Penalty")]
            events, expected = [], {2: "second_half", **dict.fromkeys(range(101, 108), "penalties")}
            if rebound:
                shots = [(owner, 1, 28, 12, A, "a1", GOAL), *shots,
                         (owner, 3, minute, second+2, H, "h4", GOAL)]
                events = [(owner, "goal", 28, 12, A, "a1", None),
                          (owner, "goal", minute, second+2, H, "h4", None)]
                expected.update({1: "first_half", 3: "second_half"})
            self.sync(shots=[*shots, *series(owner)], events=events or None)
            self.assertEqual(self.phases(mid), expected)
            for old in (None, "penalties"):
                with self.subTest(scenario=scenario, old=old):
                    self.db.execute("""UPDATE core.shots SET period=%s::core.period
                        WHERE season_id=2026 AND match_id=%s AND situation='penalty'""", (old, mid))
                    self.sync(raw=[(owner, 99, CARD, 2, 82, 0 if old is None else 2, H, "h1")])
                    self.assertEqual(self.phases(mid), expected)

    def test_a_save_in_extra_time_stays_out_when_a_stale_label_says_the_shoot_out_started_early(self):
        mid = self.match("stale", score=(0, 0), home_penalty_score=3, away_penalty_score=0)
        shots = [("stale", 80, 104, 49, H, "h1", SAVED, "Penalty")]
        shots.extend(("stale", 90+i, 120+i, 2, (A, H)[i%2], ("a1", "h2")[i%2],
                      (SAVED, GOAL)[i%2], "Penalty") for i in range(6))
        self.sync(shots=shots)
        self.db.execute("""UPDATE core.shots SET period='penalties'
                        WHERE season_id=2026 AND match_id=%s""", (mid,))
        self.sync(raw=[("stale", 99, CARD, 4, 116, 0, H, "h1")])
        self.assertEqual(self.phases(mid), {80: "extra_time", **dict.fromkeys(range(90, 96), "penalties")})
