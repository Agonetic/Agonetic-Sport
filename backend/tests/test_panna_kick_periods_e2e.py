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


class KickPeriods(OptaFilesCase):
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
