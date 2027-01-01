"""The shoot-out, and extra time without a goal, end to end on PostgreSQL 18 (backend/vega/panna/FAILURE_MODES.md
section 25). Written before the implementation.

  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres:postgres@127.0.0.1:55517/vega_v2_pannadata_e2e \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_panna_shoot_outs_e2e
"""

import contextlib
from datetime import timedelta
import io
import json

from test_panna_extra_time_e2e import CupFilesCase, card, goal, shot
from test_panna_halves_e2e import A, CARD, DSN, GOAL, H, MISS, TODAY


def kicks(match, order, minute=120, first=50, per_minute=1):
    """The kicks of a shoot-out: "H+" scored by the home side, "A-" missed by the away side."""
    return [shot(match, first + i, minute + i // per_minute, {"H": H, "A": A}[k[0]], f"{k[0].lower()}{1 + i // 2 % 3}", GOAL if k[1] == "+" else MISS, "Penalty")
            for i, k in enumerate(order.split())]


class ShootOutTest(CupFilesCase):
    GOALS = [goal("om", 20, H, "h1"), goal("om", 80, A, "a1")]
    SHOTS = [shot("om", 1, 20, H, "h1"), shot("om", 2, 80, A, "a1")]
    LEVEL = ((1, 1), (1, 1), (1, 1))  # extra time was played, without a goal
    AT_ONCE = ((1, 1), (1, 1), (None, None))  # the kicks followed the 90 minutes
    OTHER = [goal("other", 20, H, "h1")]  # a file for a night that says nothing of the match
    DECISION = "H+ A- H+ A- H+ A-"
    FOUR_GOALS = [(20, H, "first_half"), (80, A, "second_half"), (95, H, "extra_time"), (119, A, "extra_time")]

    def shoot_out(self, mid):
        return self.db.execute("SELECT home_penalty_score, away_penalty_score FROM core.matches WHERE id = %s", (mid,)).fetchone()

    def score_state(self, *mids):
        return self.state(*mids), self.db.execute(
            "SELECT id, xmin::text, updated_at FROM core.matches WHERE id = ANY(%s) ORDER BY id", (list(mids),)).fetchall()

    def first_source(self, key, score, order, minute=120, goals=(), **extra):
        """A match of the first source, its shots with their own periods; the archive of its events is `goals`: (minute, side, period)."""
        mid = self.match(key, score=score, source="pitchapi", **extra)
        self.key("match", key + "-p", mid, provider="pitchapi")
        self.db.execute("""INSERT INTO ops.family_provenance(match_id, family, provider)
                           SELECT %s, f::ops.fetch_family, 'pitchapi' FROM unnest(ARRAY['summary', 'events', 'shots']) f""", (mid,))
        for i, k in enumerate(order.split()):
            self.db.execute("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, period, minute, outcome, situation)
                               VALUES (2026, %s, %s, %s, 'penalties', %s, %s, 'penalty')""",
                            (mid, self.team[H if k[0] == "H" else A], 30 + i, minute and minute + i, "goal" if k[1] == "+" else "miss"))
        for i, (at, side, period) in enumerate(goals):
            self.db.execute("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period) VALUES (2026, %s, %s, %s, 'goal', %s, %s)",
                            (mid, self.team[side], i + 1, at, period))
        return mid

    def command(self, mode, *argv):
        from vega.panna.__main__ import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["--mode", mode, "--database-url", DSN, *argv]), 0)
        return json.loads(out.getvalue())

    def test_a_goalless_extra_time_and_its_shoot_out(self):
        """PN-190, PN-193, PN-194, PN-196: 1-1 after 120 minutes, 3-0 on kicks; a second night writes nothing."""
        mid = self.match("om", score=(1, 1))
        files = dict(fixtures=[self.file_row("om", (1, 1))], events=self.GOALS, shots=[*self.SHOTS, *kicks("om", "H+ A- H+ A- H+ A-")])
        self.sync(**files)
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((3, 0), self.LEVEL))
        before = self.state(mid)[2]
        self.sync(fixtures=files["fixtures"], events=files["events"])  # a reload of shots gives its match a new version by itself
        self.assertEqual((self.shoot_out(mid), self.scores(mid), self.state(mid)[2]), ((3, 0), self.LEVEL, before))
        self.sync(**files)
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((3, 0), self.LEVEL))

    def test_a_shoot_out_right_after_the_90_minutes(self):
        """PN-193, PN-195: no extra time, so a card at 92 is in the second half; round by round after five."""
        mid = self.match("om", score=(1, 1))
        order = "A+ H+ A+ H+ A- H- A+ H+ A+ H+ A+ H+ A- H+"
        files = dict(events=[*self.GOALS, card("om", 92)], shots=[*self.SHOTS, *kicks("om", order, minute=96, per_minute=2)])
        self.sync(**files)
        self.sync(**files)
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((6, 5), self.AT_ONCE))
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(mid)][-1], (92, "second_half"))

    def test_kicks_that_prove_no_end_leave_the_score_empty(self):
        """PN-191. Extra time stays proven: the kicks start at 120."""
        lists = {"scored": "H+ A+ H+ A+ H+ A+ H+", "long": "H+ A- H+ A- H+ A- H+", "twice": "H+ H+ A- H+ A- A- H+", "short": "H+ A+ H+ A+ H- A+ H+ A+"}
        mids = {k: self.match(k, score=(1, 1), days=10 + i) for i, k in enumerate(lists)}
        self.sync(events=[row for k in lists for row in (goal(k, 20, H, "h1"), goal(k, 80, A, "a1"))],
                  shots=[row for i, (k, order) in enumerate(lists.items())
                         for row in (shot(k, 100 * i + 1, 20, H, "h1"), shot(k, 100 * i + 2, 80, A, "a1"), *kicks(k, order, first=100 * i + 50))])
        self.assertEqual({k: (self.shoot_out(m), self.scores(m)) for k, m in mids.items()}, dict.fromkeys(lists, ((None, None), self.LEVEL)))

    def test_a_repeated_key_or_missing_outcome_cannot_decide_the_shoot_out(self):
        """Two duplicated rows would turn four kicks into an apparently complete 3–0."""
        cases = ("copies", "conflict", "unknown", "earlier", "clean", "given")
        known = dict(home_penalty_score=5, away_penalty_score=4)
        mids = {key: self.match(key, score=(1, 1), days=10 + i, **(known if key == "given" else {}))
                for i, key in enumerate(cases)}
        events, shots = [], []
        for key in cases:
            events.extend((key, *row[1:]) for row in self.GOALS)
            shots.extend((key, *row[1:]) for row in self.SHOTS)
            attempts = kicks(key, "H+ A- H+ A- H+ A-")
            if key in ("copies", "given"):
                a, b, c, d = attempts[:4]
                attempts = [a, b, b, c, c, d]
            if key in ("conflict", "earlier"):
                attempts[-1] = (key, 1 if key == "earlier" else attempts[3][1], *attempts[-1][2:])
            if key == "unknown":
                attempts[-1] = (*attempts[-1][:6], None, *attempts[-1][7:])
            shots.extend(attempts)
        self.sync(events=events, shots=shots)
        for mid in mids.values():
            self.assertEqual(self.db.execute("""SELECT count(*) FILTER (WHERE period='penalties'), count(*)
                                      FROM core.shots WHERE season_id=2026 AND match_id=%s""", (mid,)).fetchone(), (6, 8))
        expected = dict.fromkeys(cases, (None, None)) | {"clean": (3, 0), "given": (5, 4)}
        self.assertEqual({k: self.shoot_out(m) for k, m in mids.items()}, expected)
        before = self.score_state(*mids.values())
        self.sync(events=events, shots=shots)
        self.assertEqual(self.score_state(*mids.values()), before)

    def test_a_given_shoot_out_stays_given_when_new_goals_would_mark_it_as_deduced(self):
        given = dict(home_penalty_score=5, away_penalty_score=4)
        mids = {key: self.match(key, score=(1, 1), days=10 + i, **given)
                for i, key in enumerate(("om", "ambiguous", "mixed"))}
        self.key("match", "p", mids["mixed"], provider="pitchapi")
        events, shots = [], []
        for key in mids:
            events.extend([goal(key, 20, H, "h1"), goal(key, 80, A, "a1"), goal(key, 100, H, "h2"), goal(key, 112, A, "a2")])
            attempts = kicks(key, "H+ A- H+ A- H+ A-")
            if key == "ambiguous":
                attempts[-1] = (key, attempts[3][1], *attempts[-1][2:])
            shots.extend([shot(key, 1, 20, H, "h1"), shot(key, 2, 80, A, "a1"),
                          shot(key, 3, 100, H, "h2"), shot(key, 4, 112, A, "a2"), *attempts])
        self.sync(events=events, shots=shots)
        for mid in mids.values():
            self.assertEqual(self.scores(mid), ((2, 2), (1, 1), (2, 2)))
        self.assertEqual([self.shoot_out(m) for m in mids.values()], [(5, 4)] * 3)
        before = self.score_state(*mids.values())
        repaired = self.command("repair-opta-extra-time")
        self.assertEqual([self.shoot_out(m) for m in mids.values()], [(5, 4)] * 3)
        self.assertEqual((repaired["matches"], self.score_state(*mids.values())), (0, before))

    def test_known_regular_time_does_not_make_an_existing_shootout_a_calculation(self):
        explicit = self.match("explicit", score=(1, 1), home_score_90=1, away_score_90=1,
                              home_score_et=1, away_score_et=1, home_penalty_score=5, away_penalty_score=4)
        computed = self.match("om", score=(1, 1), days=11)
        events = [*self.GOALS, *(("explicit", *g[1:]) for g in self.GOALS)]
        shots = [*self.SHOTS, *(("explicit", *s[1:]) for s in self.SHOTS),
                 *kicks("om", "H+ A- H+ A- H+ A-"), *kicks("explicit", "H+ A- H+ A- H+ A-")]
        self.sync(events=events, shots=shots)
        with self.subTest(stage="existing"):
            self.assertEqual(self.shoot_out(explicit), (5, 4))
        self.assertEqual(self.shoot_out(computed), (3, 0))
        self.db.execute("UPDATE core.matches SET home_penalty_score=4, away_penalty_score=5 WHERE id=%s", (computed,))
        self.command("repair-opta-extra-time")
        self.assertEqual(self.shoot_out(computed), (4, 5))
        self.assertEqual(self.command("repair-opta-extra-time", "--dry-run")["matches"], 0)

    def test_one_side_of_a_given_score_cannot_have_been_deduced(self):
        mid = self.match("om", score=(1, 1), home_score_90=1, away_score_90=1,
                         home_score_et=1, away_score_et=1, home_penalty_score=5)
        self.sync(events=self.GOALS, shots=[*self.SHOTS, *kicks("om", "H+ A- H+ A- H+ A-")])
        self.assertEqual(self.shoot_out(mid), (5, None))
        self.assertEqual(self.command("repair-opta-extra-time")["matches"], 0)

    def test_corrected_opta_kicks_invalidate_only_the_deduced_score(self):
        mid = self.match("om", score=(1, 1))
        attempts = kicks("om", "H+ A- H+ A- H+ A-")
        self.sync(events=self.GOALS, shots=[*self.SHOTS, *attempts])
        self.assertEqual(self.shoot_out(mid), (3, 0))
        # Older imports left the kicks in the second half. The late run still identifies the shoot-out.
        self.db.execute("""UPDATE core.shots SET period='second_half',
                           provider_shot_key=CASE WHEN provider_shot_key='55' THEN '53' ELSE provider_shot_key END
                           WHERE season_id=2026 AND match_id=%s AND period='penalties'""", (mid,))
        before = self.score_state(mid)
        self.assertEqual(self.command("repair-opta-extra-time", "--dry-run")["matches"], 1)
        self.assertEqual(self.score_state(mid), before)
        self.assertEqual(self.command("repair-opta-extra-time")["matches"], 1)
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((None, None), self.LEVEL))
        after = self.score_state(mid)
        self.assertEqual(self.command("repair-opta-extra-time")["matches"], 0)
        self.assertEqual(self.score_state(mid), after)
        self.sync(shots=[*self.SHOTS, *attempts])
        self.assertEqual(self.shoot_out(mid), (3, 0))

    def test_a_first_source_or_mixed_shoot_out_requires_distinct_named_attempts_and_known_outcomes(self):
        order = "H+ A- H+ A- H+ A-"
        given = dict(home_penalty_score=4, away_penalty_score=5, home_score_90=1, away_score_90=1)
        mids = {key: self.first_source(key, (1, 1), order, days=10 + i, **(given if key == "given" else {}))
                for i, key in enumerate(("unknown", "repeat", "earlier", "mixed", "given", "unkeyed", "clean", "unassigned"))}
        x = self.db.execute
        x("""UPDATE core.shots SET provider_shot_key=shot_no::text WHERE season_id=2026 AND match_id<>%s""", (mids["unkeyed"],))
        x("""UPDATE core.shots SET outcome=NULL WHERE season_id=2026 AND match_id=%s AND shot_no=35""", (mids["unknown"],))
        x("""UPDATE core.shots SET provider_shot_key='33' WHERE season_id=2026 AND match_id=ANY(%s) AND shot_no=35""",
          ([mids["repeat"], mids["mixed"], mids["given"]],))
        x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,period,minute,outcome,provider_shot_key)
             VALUES (2026,%s,1,%s,'first_half',10,'saved','35')""", (mids["earlier"], self.team[H]))
        x("UPDATE core.matches SET source='opta' WHERE id=ANY(%s)", ([mids["mixed"], mids["given"]],))
        x("UPDATE core.matches SET home_team_id=NULL WHERE id=%s", (mids["unassigned"],))
        x("UPDATE core.shots SET team_id=NULL WHERE season_id=2026 AND match_id=%s AND team_id=%s",
          (mids["unassigned"], self.team[H]))
        before = self.score_state(*mids.values())
        preview = self.command("repair-shoot-outs", "--dry-run")
        self.assertEqual(self.score_state(*mids.values()), before)
        self.sync()
        self.assertEqual({k: self.shoot_out(m) for k, m in mids.items()},
                         dict.fromkeys(mids, (None, None)) | {"unkeyed": (3, 0), "clean": (3, 0), "given": (4, 5)})
        self.assertEqual((preview["matches"], preview["unproven"]), (2, 5))
        after = self.score_state(*mids.values())
        self.assertEqual(self.command("repair-shoot-outs")["matches"], 0)
        self.assertEqual(self.score_state(*mids.values()), after)

    def test_kick_evidence_stays_in_the_requested_matches_and_season(self):
        from vega.panna.shoot_outs import KICKS_SQL

        mid = self.first_source("one", (1, 1), "H+ A- H+ A- H+ A-")
        self.first_source("other", (1, 1), "H+ A- H+ A- H+ A-", days=11)
        x = self.db.execute
        sid = x("SELECT season_id FROM core.matches WHERE id=%s", (mid,)).fetchone()[0]
        x("INSERT INTO core.seasons(id,label) VALUES (%s,%s) ON CONFLICT DO NOTHING", (sid + 1, f"{sid + 1}/{sid + 2}"))
        x("SELECT core.ensure_season_partitions(%s)", (sid + 1,))
        x("UPDATE core.shots SET provider_shot_key=shot_no::text WHERE season_id=%s", (sid,))
        x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,period,minute,outcome,situation,provider_shot_key)
             VALUES (%s,%s,1,%s,'second_half',91,'miss','penalty','1')""", (sid, mid, self.team[H]))
        # A scan of unrelated matches would still return the right number of kicks.
        x("""WITH others AS (
                 INSERT INTO core.matches(competition_season_id,season_id,source)
                 SELECT %s,%s,'pitchapi' FROM generate_series(1,200) RETURNING season_id,id)
             INSERT INTO core.shots(season_id,match_id,shot_no,team_id,period,minute,outcome,provider_shot_key)
             SELECT season_id,id,n,%s,'second_half',80,'saved',n::text FROM others CROSS JOIN generate_series(1,40) n""",
          (self.ed, sid, self.team[H]))
        x("ANALYZE core.shots")
        self.assertGreaterEqual(self.db.info.server_version, 180000)
        for fallback in (True, False):
            args = {"sid": sid, "mids": [mid], "fallback": fallback}
            old = """SELECT match_id, period='penalties', team_id, player_id, minute, outcome='goal'
                     FROM core.shots WHERE season_id=%(sid)s AND match_id=ANY(%(mids)s)
                       AND (period='penalties' OR (%(fallback)s AND minute>=90 AND situation='penalty'))"""
            self.assertEqual(x(f"""WITH original AS ({old}), checked AS ({KICKS_SQL})
                             (TABLE original EXCEPT ALL TABLE checked) UNION ALL (TABLE checked EXCEPT ALL TABLE original)""",
                               args).fetchall(), [])
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + KICKS_SQL, args).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Actual Rows"], 7 if fallback else 6)
            self.assertEqual(plan["Temp Written Blocks"], 0)
            nodes, seen = [plan], set()
            while nodes:
                node = nodes.pop()
                nodes.extend(node.get("Plans", []))
                if node["Actual Loops"] and node.get("Relation Name", "").startswith("shots_"):
                    seen.add(node["Relation Name"])
                    self.assertLessEqual(node["Actual Rows"] + node.get("Rows Removed by Filter", 0), 7)
                    self.assertLessEqual(node["Actual Loops"], 7)
            self.assertEqual(seen, {f"shots_s{sid}"})

    def test_corrected_kicks_are_followed_and_a_decision_stands_alone(self):
        """PN-192, PN-196."""
        mid = self.match("om", score=(1, 1))
        night = lambda order, **more: self.sync(events=self.GOALS, shots=[*self.SHOTS, *(kicks("om", order) if order else [])], **more)  # noqa: E731
        night("H+ A- H+ A- H+ A-")
        night("H+ A- H+ A- H- A+ H+ A-")
        self.assertEqual(self.shoot_out(mid), (3, 1))
        night("")
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((None, None), self.as_filed(1, 1)))
        night("H+ A- H+ A- H+ A-")
        self.sync(fixtures=[self.file_row("om", (1, 0))], events=[goal("om", 20, H, "h1")])
        self.assertEqual((self.scores(mid)[0], self.scores(mid)[2]), ((1, 0), (None, None)))
        self.assertEqual(self.shoot_out(mid), (None, None))
        self.assertIsNone(self.db.execute("SELECT computed_shootout FROM core.matches WHERE id=%s", (mid,)).fetchone()[0])
        night("H+ A- H+ A- H+ A-", fixtures=[self.file_row("om", (1, 1))])
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((3, 0), self.LEVEL))
        self.sync(fixtures=[(*self.file_row("om", (3, 0)), "Awarded")])
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((None, None), self.as_filed(3, 0)))
        self.assertIsNone(self.db.execute("SELECT computed_shootout FROM core.matches WHERE id=%s", (mid,)).fetchone()[0])

    def test_a_replacement_score_cannot_inherit_the_provenance_of_an_old_shoot_out(self):
        mid = self.match("om", score=(1, 1))
        self.sync(events=self.GOALS, shots=[*self.SHOTS, *kicks("om", "H+ A- H+ A- H+ A-")])
        self.assertEqual(self.shoot_out(mid), (3, 0))
        self.sync(fixtures=[self.file_row("om", (2, 1))])
        self.assertIsNone(self.db.execute("SELECT computed_shootout FROM core.matches WHERE id=%s", (mid,)).fetchone()[0])
        self.command("repair-opta-extra-time")
        self.assertEqual(self.shoot_out(mid), (None, None))

    def test_old_kicks_cannot_follow_a_changed_winner_but_a_real_second_leg_can_have_kicks(self):
        mid = self.match("om", score=(1, 1))
        order = kicks("om", "H+ A- H+ A- H+ A-")
        self.sync(events=self.GOALS, shots=[*self.SHOTS, *order])
        self.assertEqual(self.shoot_out(mid), (3, 0))
        # Two goals in both reports, but by different sides. Replaying only
        # the corrected score or the new events must not revive the old kicks.
        new = [goal("om", 20, H, "h1"), goal("om", 80, H, "h2")]
        self.sync(fixtures=[self.file_row("om", (2, 0))], events=new)
        self.assertEqual(self.shoot_out(mid), (None, None))
        self.assertEqual(self.command("repair-opta-extra-time")["matches"], 0)
        # The updated shots now agree with a 2-0 return leg decided on penalties.
        self.sync(shots=[self.SHOTS[0], shot("om", 2, 80, H, "h2"), *order])
        self.assertEqual(self.shoot_out(mid), (3, 0))
        self.assertEqual(self.scores(mid)[0], (2, 0))

    def test_late_play_proves_a_goalless_extra_time_in_a_cup_only(self):
        """PN-194: a row from 112 in a cup, level, with every goal; or a raw row in extra time."""
        cases = {"om": (118, (1, 1), 2), "soon": (108, (1, 1), 2), "won": (118, (2, 1), 3), "short": (118, (1, 1), 1), "raw": (100, (1, 1), 2)}
        mids = {k: self.match(k, score=score, days=10 + i) for i, (k, (_m, score, _n)) in enumerate(cases.items())}
        events = [row for k, (minute, _s, n) in cases.items() for row in ([goal(k, 20, H, "h1"), goal(k, 80, A, "a1"), goal(k, 85, H, "h2")][:n] + [card(k, minute)])]
        self.ed, cup = self.league, self.ed
        mids["league"] = self.match("league", score=(1, 1), days=20)
        self.ed = cup
        self.sync(events=[*events, goal("league", 20, H, "h1"), goal("league", 80, A, "a1"), card("league", 118)],
                  raw=[("raw", 1, GOAL, 1, 20, 0, H, "h1"), ("raw", 2, GOAL, 2, 80, 0, A, "a1"), ("raw", 3, CARD, 3, 100, 0, H, "h4")])
        self.sync(events=[row for row in events if row[0] == "raw"])
        self.assertEqual({k: self.scores(m) for k, m in mids.items()},
                         {"om": self.LEVEL, "raw": self.LEVEL, "soon": self.as_filed(1, 1), "won": self.as_filed(2, 1), "short": self.as_filed(1, 1), "league": self.as_filed(1, 1)})

    def test_a_match_of_the_first_source(self):
        """PN-190, PN-192, PN-195: its score counts extra time; a given shoot-out stays; one without a minute says nothing of extra time."""
        won, at_once, given, unknown, no_goals = (
            self.first_source("won", (2, 2), "H+ A- H+ A- H+ A-", goals=[(20, H, "first_half"), (80, A, "second_half"), (100, H, "extra_time"), (118, A, "extra_time")]),
            self.first_source("at_once", (1, 1), "H- A+ H- A+ H- A+", minute=95, days=11),
            self.first_source("given", (1, 1), "H+ A- H+ A- H+ A-", days=12, home_penalty_score=5, away_penalty_score=4),
            self.first_source("unknown", (1, 1), "H+ A- H+ A- H+ A-", minute=None, days=13),
            self.first_source("no_goals", (1, 1), "H+ A- H+ A- H+ A-", days=14))
        old = self.first_source("old", (1, 1), "H+ A- H+ A- H+ A-", days=400)
        self.sync()  # a night without a new file
        self.assertEqual([self.shoot_out(m) for m in (won, at_once, given, unknown, no_goals, old)], [(3, 0), (0, 3), (5, 4), (3, 0), (3, 0), (None, None)])
        self.assertEqual([self.scores(m) for m in (won, at_once, unknown, no_goals)],
                         [((2, 2), (1, 1), (2, 2)), self.AT_ONCE, self.as_filed(1, 1), self.as_filed(1, 1)])
        before = self.state(won, at_once, given, unknown, no_goals)[2]
        self.sync(events=self.OTHER)
        self.assertEqual(self.state(won, at_once, given, unknown, no_goals)[2], before)
        self.assertEqual({k: self.command("repair-shoot-outs", "--dry-run")[k] for k in ("matches", "unproven")}, {"matches": 1, "unproven": 0})
        self.assertEqual((self.command("repair-shoot-outs")["matches"], self.shoot_out(old)), (1, (3, 0)))
        self.assertEqual(self.command("repair-shoot-outs")["matches"], 0)

    def test_an_unattributed_goal_prevents_inference_of_the_regulation_score(self):
        mid = self.first_source("unknown", (2, 2), self.DECISION, goals=self.FOUR_GOALS)
        self.db.execute("""INSERT INTO core.match_events(season_id, match_id, seq, event_type, minute, period)
                           VALUES (2026, %s, 5, 'goal', 99, 'extra_time')""", (mid,))
        self.sync()
        self.assertEqual(self.shoot_out(mid), (3, 0))
        self.assertEqual(self.scores(mid), self.as_filed(2, 2))

    def test_known_first_kick_does_not_need_every_later_minute(self):
        from vega.panna.extra_time import _shoot_outs
        from vega.panna.halves import facts_of

        early = self.first_source("early", (1, 1), self.DECISION, minute=96)
        late = self.first_source("late", (2, 2), self.DECISION, days=11, goals=self.FOUR_GOALS)
        missing = self.first_source("missing", (2, 2), self.DECISION, days=12, goals=self.FOUR_GOALS)
        self.db.execute("UPDATE core.shots SET minute=NULL WHERE shot_no=35 AND match_id=ANY(%s)", ([early, late],))
        self.db.execute("UPDATE core.shots SET minute=NULL WHERE shot_no=30 AND match_id=%s", (missing,))
        mids = [early, late, missing]
        facts = facts_of(self.db, mids)
        kicks = _shoot_outs(self.db, 2026, mids, facts)
        self.assertEqual([facts[m].first_kick for m in mids], [96, 120, None])
        self.assertEqual([kicks[m].first for m in mids], [96, 120, None])
        self.sync()
        self.assertEqual([self.shoot_out(m) for m in (early, late, missing)], [(3, 0)] * 3)
        self.assertEqual(self.scores(early), self.AT_ONCE)
        self.assertEqual(self.scores(late), ((2, 2), (1, 1), (2, 2)))
        self.assertEqual(self.scores(missing), self.as_filed(2, 2))

    def test_a_late_goal_list_or_kick_times_complete_a_decided_match_once(self):
        goals = self.first_source("goals", (2, 2), self.DECISION)
        times = self.first_source("times", (2, 2), self.DECISION, minute=None, days=11, goals=self.FOUR_GOALS)
        given = self.first_source("given", (2, 2), self.DECISION, days=12, goals=self.FOUR_GOALS,
                                  home_penalty_score=5, away_penalty_score=4)
        self.sync()
        for mid in (goals, times):
            self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((3, 0), self.as_filed(2, 2)))
        for seq, (minute, team, period) in enumerate(self.FOUR_GOALS, 1):
            self.db.execute("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period)
                               VALUES (2026, %s, %s, %s, 'goal', %s, %s)""", (goals, self.team[team], seq, minute, period))
        self.db.execute("UPDATE core.shots SET minute=90+shot_no WHERE match_id=%s", (times,))
        before = self.score_state(goals, times, given)
        self.assertEqual(self.command("repair-shoot-outs", "--dry-run")["matches"], 2)
        self.assertEqual(self.score_state(goals, times, given), before)
        self.sync()
        for mid in (goals, times):
            self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((3, 0), ((2, 2), (1, 1), (2, 2))))
        self.assertEqual((self.shoot_out(given), self.scores(given)), ((5, 4), self.as_filed(2, 2)))
        done = self.score_state(goals, times, given)
        self.assertEqual(self.command("repair-shoot-outs")["matches"], 0)
        self.assertEqual(self.score_state(goals, times, given), done)

    def test_a_goalless_opta_shoot_out_needs_no_placeholder_event(self):
        from vega.panna.extra_time import settle_extra_time

        mid = self.match("empty", score=(0, 0))
        self.sync(shots=kicks("empty", self.DECISION, minute=96))
        expected = ((3, 0), ((0, 0), (0, 0), (None, None)))
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), expected)
        self.assertEqual(self.events(mid), [])
        self.db.execute("""UPDATE core.matches SET home_penalty_score=NULL, away_penalty_score=NULL,
                           home_score_90=NULL, away_score_90=NULL, computed_shootout=NULL WHERE id=%s""", (mid,))
        for family in ("summary", "events", "shots"):
            with self.subTest(family=family), self.db.transaction(force_rollback=True):
                self.db.execute("""INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,%s,'pitchapi')
                                   ON CONFLICT (match_id,family) DO UPDATE SET provider='pitchapi'""", (mid, family))
                self.assertEqual(settle_extra_time(self.db, [(2026, mid)])["matches"], 0)
        with self.db.transaction(force_rollback=True):
            self.db.execute("""INSERT INTO core.match_events(season_id, match_id, seq, event_type, minute)
                               VALUES (2026, %s, 1, 'goal', 55)""", (mid,))
            self.assertEqual(settle_extra_time(self.db, [(2026, mid)])["matches"], 0)
        self.assertEqual(self.command("repair-opta-extra-time", "--dry-run")["matches"], 1)
        self.assertEqual(self.command("repair-opta-extra-time")["matches"], 1)
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), expected)
        done = self.score_state(mid)
        self.assertEqual(self.command("repair-opta-extra-time")["matches"], 0)
        self.assertEqual(self.score_state(mid), done)
        self.db.execute("DELETE FROM core.shots WHERE season_id=2026 AND match_id=%s", (mid,))
        self.assertEqual(self.command("repair-opta-extra-time")["matches"], 1)
        self.assertEqual((self.shoot_out(mid), self.scores(mid)), ((None, None), self.as_filed(0, 0)))

    def test_an_empty_score_of_the_first_source_erases_nothing(self):
        """PN-192: a match read again after its shoot-out was deduced."""
        from vega.normalize import NormalizedFamily
        from vega.store import Store

        mid = self.first_source("won", (1, 1), "H+ A- H+ A- H+ A-")
        self.sync(events=self.OTHER)
        self.assertEqual(self.shoot_out(mid), (3, 0))
        for side in (H, A):
            self.key("team", side + "-p", self.team[side], provider="pitchapi")
        batch = NormalizedFamily(rows={"core.matches": [{
            "id": "won-p", "status": "finished", "home_team_id": H + "-p", "away_team_id": A + "-p", "match_date": TODAY - timedelta(days=10),
            "home_score": 1, "away_score": 1, "home_penalty_score": None, "away_penalty_score": None}]})
        Store(self.db).save_matches(batch, self.ed)
        self.assertEqual(self.shoot_out(mid), (3, 0))

    def test_a_goal_left_under_another_player_does_not_hide_the_score(self):
        """PN-197: h4 keeps a goal of the statistics that the file gives h2 (Vasas-Paks, 3 April 2024)."""
        mid = self.match("om", score=(1, 1))
        files = dict(events=[*self.GOALS, goal("om", 105, H, "h2"), card("om", 118)],
                     figures=[("om", H, "h1", 1.0, None, False), ("om", H, "h2", 1.0, None, False), ("om", A, "a1", 1.0, None, False)])
        self.db.execute("INSERT INTO core.player_match_stats(season_id, match_id, player_id, team_id, goals) VALUES (2026, %s, %s, %s, 1)", (mid, self.player["h4"], self.team[H]))
        self.sync(**files)
        self.assertEqual(self.scores(mid), ((2, 1), (1, 1), (2, 1)))

    def test_the_repair_of_the_matches_opta_alone_covers(self):
        """PN-198."""
        mid, late = self.match("om", score=(1, 1), days=400), self.match("late", score=(1, 1), days=401)
        self.sync(events=[*self.GOALS, goal("late", 20, H, "h1"), goal("late", 80, A, "a1"), card("late", 118)], shots=[*self.SHOTS, *kicks("om", "H+ A- H+ A- H+ A-")])
        self.db.execute("""UPDATE core.matches SET home_score_90 = NULL, away_score_90 = NULL, home_score_et = NULL, away_score_et = NULL,
                             home_penalty_score = NULL, away_penalty_score = NULL""")
        before = self.state(mid, late)
        dry = self.command("repair-opta-extra-time", "--dry-run")
        self.assertEqual((dry["matches"], dry["shoot_outs"], dry["goalless"], self.state(mid, late)), (2, 1, 2, before))
        self.assertEqual({k: v for k, v in self.command("repair-opta-extra-time").items() if k != "dry_run"}, {k: v for k, v in dry.items() if k != "dry_run"})
        self.assertEqual((self.shoot_out(mid), self.scores(mid), self.shoot_out(late), self.scores(late)), ((3, 0), self.LEVEL, (None, None), self.LEVEL))
        done = self.state(mid, late)
        self.assertEqual((self.command("repair-opta-extra-time")["matches"], self.state(mid, late)), (0, done))
