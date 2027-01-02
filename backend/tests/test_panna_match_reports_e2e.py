"""The match reports of a second source, end to end on PostgreSQL 18 (backend/vega/panna/FAILURE_MODES.md section 24).

Written before the implementation. The provider's answers have the shape read on 24 December 2026
(/competition/BULP/fixtures?season=2024, /game/4646290); only the network is replaced.

  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres:postgres@127.0.0.1:55641/vega_v2_pannadata_e2e \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_panna_match_reports_e2e
"""

import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from template_base import plan_nodes
from test_panna_halves_e2e import A, CARD, DSN, GOAL, H, MISS, TODAY, OptaFilesCase
from vega import match_reports as mr
from vega import transfermarkt as tm

HOME, AWAY = "371", "208"
TYPES = {"goal": ("GOAL", 202), "own": ("GOAL", 206), "card": ("CARD", 301), "sub": ("SUBSTITUTE", 400), "in": ("SHOOTOUT", 601), "out": ("SHOOTOUT", 602)}


def listed(key, day, score=(1, 0), *, ending="none", minutes=90):
    return {"gameId": key, "id": key, "baseDetails": {"seasonId": 2026, "competitionId": "FR1", "date": {"dateTimeUTC": f"{day}T18:00:00+00:00"}},
            "extendedDetails": {"duration": minutes}, "homeClub": {"clubId": HOME}, "awayClub": {"clubId": AWAY},
            "score": {"home": score[0], "away": score[1], "additionType": ending, "knockoutWinnerClubId": None}, "isFinished": True}


def report(key, actions, score=(1, 0), minutes=90, ending="none"):
    """actions: (kind, home side?, minute, added time)."""
    return {"id": key, "homeClub": {"clubId": HOME}, "awayClub": {"clubId": AWAY}, "extendedDetails": {"duration": minutes},
            "score": {"home": score[0], "away": score[1], "additionType": ending},
            "actions": [{"actionId": 77790, "minute": 90, "addedTime": 0, "type": "PLACEHOLDER"}, *(
                {"type": TYPES[kind][0], "actionId": TYPES[kind][1], "actionReasonId": 0, "clubId": HOME if side else AWAY,
                 "minute": minute, "addedTime": added, "activePlayerId": "9"} for kind, side, minute, added in actions)]}


class Provider:
    """The provider's API: the answers by path, and what was asked."""

    def __init__(self, lists, games):
        self.lists, self.games, self.asked = lists, games, []

    def __call__(self, path, params=()):
        params, parts = dict(params), path.strip("/").split("/")
        data = None
        if parts[0] == "competition":
            self.asked.append(f"{parts[1]}:{params['season']}")
            if (key := self.asked[-1]) in self.lists:
                data = {"fixtures": [{"gameDay": 1, "games": self.lists[key]}]}
        elif parts[0] == "club" and parts[-1] == "fixtures":
            self.asked.append(f"{parts[1]}:{params['season']}")
            if (key := self.asked[-1]) in self.lists:
                data = {"games": self.lists[key]}
        elif parts[0] == "game":
            self.asked.append(parts[1])
            data = self.games.get(parts[1])
        return (404, {}, b"") if data is None else (200, {}, json.dumps({"success": True, "data": data}).encode())


class PureTest(unittest.TestCase):
    def test_two_candidate_halves_say_nothing(self):
        """PN-170, PN-171, PN-174."""
        from vega.panna.halves import Facts, Row

        facts = Facts(1, 2, at_90=(1, 0), final=(1, 0))
        goal = mr.Action("goal", True, 10, 0)

        def ask(minute, *actions, kind="yellow_card"):
            action = "substitution" if kind == "substitution" else "card"
            return mr.halves([Row(kind, minute, None, 1, 7)], [goal, *(mr.Action(action, *a) for a in actions)], facts)[0]

        self.assertEqual(ask(47, (True, 45, 2)), "first_half")
        self.assertEqual(ask(47, (True, 45, 3)), "first_half")  # Opta 47:20, the report's 48th minute
        self.assertEqual(ask(47, (True, 48, 0)), "second_half")
        self.assertEqual(ask(93, (True, 90, 4)), "second_half")
        self.assertEqual(ask(93, (True, 93, 0)), "extra_time")
        self.assertIsNone(ask(47, (True, 45, 2), (True, 48, 0)))
        self.assertIsNone(ask(47, (False, 45, 2)))  # the other side's
        self.assertIsNone(ask(47, (True, 45, 5)))
        self.assertIsNone(ask(47, (True, 45, 2), kind="goal"))
        self.assertIsNone(ask(None, (True, 45, 2)))
        # A change made at the break is printed 46, at times 45, as one made in the 45th minute.
        self.assertIsNone(ask(45, (True, 45, 0), kind="substitution"))
        self.assertEqual(ask(45, (True, 46, 0), kind="substitution"), "second_half")
        self.assertEqual(ask(45, (True, 45, 1), kind="substitution"), "first_half")
        self.assertEqual(ask(45, (True, 45, 0)), "first_half")
        # A change at 90:00 is made before extra time, when there is one; the report prints 90 for both.
        self.assertEqual(ask(90, (True, 90, 0), kind="substitution"), "second_half")
        self.assertIsNone(ask(90, (True, 90, 0), (False, 105, 0), kind="substitution"))
        self.assertEqual(ask(90, (True, 90, 1), (False, 105, 0), kind="substitution"), "second_half")
        # Goals that are not our score: another match, an award, a thin report.
        self.assertEqual(mr.halves([Row("yellow_card", 47, None, 1, 7)], [mr.Action("card", True, 45, 2)], facts), [None])

    def test_an_own_goal_is_listed_with_the_side_it_counts_for(self):
        """PN-174: our row has the scorer's side."""
        from vega.panna.halves import Facts, Row

        facts, own = Facts(1, 2, at_90=(1, 0), final=(1, 0)), [mr.Action("goal", True, 45, 1, own=True)]
        self.assertEqual(mr.halves([Row("goal", 46, None, 2, 7)], own, facts), ["first_half"])
        self.assertEqual(mr.halves([Row("goal", 46, None, 1, 7)], own, facts), [None])

    def test_a_match_is_found_by_its_day_and_its_clubs(self):
        """PN-173."""
        day = date(2026, 9, 1)
        g = lambda key, d, home, away, hs=1, as_=0, minutes=90: mr.Game(key, day + timedelta(days=d), home, away, hs, as_, minutes, False, None)  # noqa: E731
        m = lambda mid, d, home, away, hs=1, as_=0: (mid, day + timedelta(days=d), home, away, hs, as_)  # noqa: E731
        both = {1: "371", 2: "208"}
        self.assertEqual(mr.pair([g("9", 0, "371", "208")], [m(5, 0, 1, 2)], both), {"9": 5})
        self.assertEqual(mr.pair([g("9", 1, "371", "208")], [m(5, 0, 1, 2)], both), {"9": 5})
        self.assertEqual(mr.pair([g("9", 2, "371", "208")], [m(5, 0, 1, 2)], both), {})
        self.assertEqual(mr.pair([g("9", 0, "208", "371")], [m(5, 0, 1, 2)], both), {})
        # One club known: the score must agree, unless the game went on after 90 minutes.
        self.assertEqual(mr.pair([g("9", 0, "371", "99")], [m(5, 0, 1, 2)], {1: "371"}), {"9": 5})
        self.assertEqual(mr.pair([g("9", 0, "371", "99", 2)], [m(5, 0, 1, 2)], {1: "371"}), {})
        self.assertEqual(mr.pair([g("9", 0, "371", "99", 2, minutes=120)], [m(5, 0, 1, 2, 1, 1)], {1: "371"}), {"9": 5})
        self.assertEqual(mr.pair([g("9", 0, "371", "99")], [m(5, 0, 1, 2)], both), {})  # the other one is known as 208
        self.assertEqual(mr.pair([g("9", 0, "371", "99")], [m(5, 0, 1, 2)], {}), {})
        self.assertEqual(mr.pair([g("9", 0, "371", "208"), g("8", 1, "371", "208")], [m(5, 0, 1, 2)], both), {"9": 5})
        # Clubs known by three results of the same day and score.
        games = [g(str(i), i * 7, "371", str(50 + i), i, 3) for i in range(1, 5)]
        ours = [m(i, i * 7, 1, 20 + i, i, 3) for i in range(1, 5)]
        self.assertEqual(mr.pair(games, ours, {}), {str(i): i for i in range(1, 5)})
        self.assertEqual(mr.pair(games[:2], ours[:2], {}), {})


class MatchReportsTest(OptaFilesCase):
    DAY = str(TODAY - timedelta(days=10))

    def setUp(self):
        super().setUp()
        for team, club in ((H, HOME), (A, AWAY)):
            self.key("team", club, self.team[team], "transfermarkt")
        self.enterContext(mock.patch.object(tm, "REPORTS_PER_HOUR", 1000))

    def test_repairs_yield_to_sync_and_unlock_even_when_interrupted_at_startup(self):
        import psycopg
        from vega.panna import extra_time, goal_figures, halves, own_goals, shoot_outs

        with psycopg.connect(DSN, autocommit=True) as peer:
            lock = "hashtextextended('vega_v2_panna_sync', 0)"
            self.assertTrue(peer.execute(f"SELECT pg_try_advisory_lock({lock})").fetchone()[0])
            for repair, args in (
                (mr.settle_match_reports, {}),
                (extra_time.repair_opta_extra_time, {}),
                (own_goals.repair_opta_own_goals, {}),
                (shoot_outs.repair_shoot_outs, {}),
                (goal_figures.refresh_goal_figures, {"path": self.dir / "unused"}),
                (halves.repair_opta_halves, {"paths": [self.dir / "unused"]}),
            ):
                with self.subTest(repair=repair.__name__):
                    self.assertEqual(repair(self.db, dry_run=True, **args), {"status": "skipped_locked", "dry_run": True})
            self.assertTrue(peer.execute(f"SELECT pg_advisory_unlock({lock})").fetchone()[0])

            for module, repair in ((extra_time, extra_time.repair_opta_extra_time), (own_goals, own_goals.repair_opta_own_goals)):
                with self.subTest(repair=repair.__name__), psycopg.connect(DSN, autocommit=True) as db:
                    with mock.patch.object(module, "Counter", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                        repair(db)
                    self.assertTrue(peer.execute(f"SELECT pg_try_advisory_lock({lock})").fetchone()[0])
                    self.assertTrue(peer.execute(f"SELECT pg_advisory_unlock({lock})").fetchone()[0])

    def read(self, provider, *, clock=None):
        """The reader's own loop: plan, then a unit at a time. Its other pages (players, clubs) are not found here."""
        self.db.execute("UPDATE ops.transfermarkt_state SET planned_at = NULL")
        reader = tm.Reader(self.db, provider, clock=clock, interval=0, jitter=0, sleep=lambda s: None, log=lambda *a, **k: None)
        for _ in range(20):
            if reader.step() == "idle":
                break

    def halves(self, mid):
        return [(kind, minute, period) for kind, minute, period, _p in self.events(mid)]

    EVENTS = [("om", "goal", 47, 30, H, "h1", None), ("om", "yellow_card", 47, 10, H, "h2", None), ("om", "yellow_card", 47, 40, A, "a1", None),
              ("om", "yellow_card", 52, 0, A, "a2", None), ("om", "substitution", 50, 0, H, "h3", "h4")]
    ACTIONS = [("goal", True, 48, 0), ("card", True, 45, 3), ("card", False, 48, 0), ("sub", True, 45, 5)]
    BEFORE = [("goal", 47, None), ("yellow_card", 47, None), ("yellow_card", 47, None), ("substitution", 50, None), ("yellow_card", 52, None)]
    AFTER = [("yellow_card", 47, "first_half"), ("substitution", 50, "first_half"), ("goal", 47, "second_half"),
             ("yellow_card", 47, "second_half"), ("yellow_card", 52, None)]

    def provider(self, *, score=(1, 0)):
        return Provider({"FR1:2026": [listed("4646290", self.DAY)]}, {"4646290": report("4646290", self.ACTIONS, score)})

    def _quarantine_away(self):
        self.db.execute("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,
                           quarantined_at,quarantine_reason) VALUES('team','transfermarkt',%s,%s,'club',now(),'review')
                           ON CONFLICT (entity_type,provider,provider_key) DO UPDATE SET
                           quarantined_at=now(),quarantine_reason='review'""", (AWAY, self.team[A]))

    def _dispute(self, ledger, team, club):
        if ledger == "reep":
            self.db.execute("""INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,
                               release_stamp,release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
                               VALUES ('team','transfermarkt',%s,%s,'report','v1',repeat('a',64),
                                       'forward','tier0a','opta','tm-club','quarantined')""", (club, team))
        else:
            self.db.execute("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
                               VALUES ('team','transfermarkt',%s,%s,'club',now())""", (club, team))

    def test_pending_report_waits_for_both_club_identities_and_applies_on_release(self):
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(self.provider())
        x = self.db.execute
        report_row = "SELECT xmin::text, applied_at FROM ops.match_reports WHERE match_id=%s"
        pending = x(report_row, (mid,)).fetchone()
        self.assertIsNone(pending[1])
        other = x("INSERT INTO core.teams(name) VALUES ('Former owner') RETURNING id").fetchone()[0]
        for ledger in ("provider", "reep"):
            for team, key in ((self.team[A], "99999"), (other, HOME)):
                with self.subTest(ledger=ledger, key=key), self.db.transaction(force_rollback=True):
                    self._dispute(ledger, team, key)
                    with self.subTest("stored report"):
                        self.assertFalse(mr.load(self.db, 2026, [mid]))
                    # The interval after the game is linked but before its report arrives.
                    x("DELETE FROM ops.match_reports WHERE match_id=%s", (mid,))
                    x("DELETE FROM ops.transfermarkt_reads WHERE kind='report'")
                    mr.enqueue(self.db, datetime.now(timezone.utc), 2026)
                    self.assertEqual(x("SELECT count(*) FROM ops.transfermarkt_reads WHERE kind='report'").fetchone(), (0,))
        self._dispute("reep", self.team[A], "99999")
        self.sync()
        self.assertCountEqual(self.halves(mid), self.BEFORE)
        self.assertEqual(x(report_row, (mid,)).fetchone(), pending)
        x("UPDATE ops.reep_links SET status='superseded' WHERE target_key='99999'")
        self.sync()
        self.assertEqual(self.halves(mid), self.AFTER)
        self.assertIsNotNone(x(report_row, (mid,)).fetchone()[1])

    def test_decision_between_report_selection_and_batch_does_not_consume_the_report(self):
        from vega.panna import reconcile

        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(self.provider())
        run = reconcile._run_tx_with_retry

        def intervene(*args, **kwargs):
            self._dispute("reep", self.team[A], "99999")
            return run(*args, **kwargs)

        with mock.patch.object(reconcile, "_run_tx_with_retry", side_effect=intervene):
            actual = mr.settle_match_reports(self.db)
        self.assertEqual(actual["reports"], 0)
        self.assertIsNone(self.db.execute("SELECT applied_at FROM ops.match_reports WHERE match_id=%s", (mid,)).fetchone()[0])
        self.assertCountEqual(self.halves(mid), self.BEFORE)
        self.db.execute("UPDATE ops.reep_links SET status='superseded' WHERE target_key='99999'")
        self.assertEqual(mr.settle_match_reports(self.db)["reports"], 1)
        self.assertEqual(self.halves(mid), self.AFTER)
        self.assertEqual(mr.settle_match_reports(self.db)["reports"], 0)

    def test_a_new_decision_during_settlement_keeps_the_loaded_events_pending(self):
        import psycopg
        from vega.panna import halves

        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(self.provider())
        seat = halves.seat_events

        def intervene(*args, **kwargs):
            written = seat(*args, **kwargs)
            with psycopg.connect(DSN, autocommit=True) as db:
                db.execute("SET statement_timeout='2s'")
                db.execute("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
                              VALUES ('team','transfermarkt','99999',%s,'test',now())
                              ON CONFLICT DO NOTHING""", (self.team[A],))
            return written

        with mock.patch.object(halves, "seat_events", side_effect=intervene):
            self.assertEqual(mr.settle_match_reports(self.db)["reports"], 0)
        self.assertIsNone(self.db.execute("SELECT applied_at FROM ops.match_reports WHERE match_id=%s", (mid,)).fetchone()[0])
        self.assertCountEqual(self.halves(mid), self.BEFORE)
        self.db.execute("UPDATE ops.provider_links SET quarantined_at=NULL WHERE provider_key='99999'")
        self.assertEqual(mr.settle_match_reports(self.db)["reports"], 1)
        self.assertEqual(self.halves(mid), self.AFTER)

    def test_disputed_reports_cannot_be_paired_by_one_opponent_or_repeated_results(self):
        x = self.db.execute
        days = [10, 17, 24]
        mids = [self.match(str(n), score=(1, 0), days=n) for n in days]
        games = mr.parse_games({"games": [listed(str(n), TODAY - timedelta(days=n)) for n in days]})
        former = x("INSERT INTO core.teams(name) VALUES ('Another club') RETURNING id").fetchone()[0]
        links = "SELECT game_key, match_id FROM ops.provider_games ORDER BY game_key"

        def replay():
            mr.write_games(self.db, "FR1", 2026, games, datetime.now(timezone.utc), 2026)
            return x(links).fetchall()

        for ledger in ("provider", "reep"):
            for team, key in ((self.team[H], "99999"), (former, AWAY)):
                with self.subTest(ledger=ledger, key=key), self.db.transaction(force_rollback=True):
                    self._dispute(ledger, team, key)
                    for current in (True, False):
                        with self.subTest(current=current), self.db.transaction(force_rollback=True):
                            if not current:
                                x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND provider='transfermarkt'")
                            self.assertEqual(replay(), [(str(n), None) for n in days])
        # Missing links alone are not a dispute. Independent scores still
        # pair the games, and an empty report is complete evidence.
        x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND provider='transfermarkt'")
        self.assertEqual(replay(), list(zip(map(str, days), mids)))
        mr.write_report(self.db, "10", mr.parse_report(report("10", [])))
        mr.settle_match_reports(self.db)
        self.assertEqual(x("SELECT match_id FROM ops.match_reports WHERE applied_at IS NOT NULL").fetchall(), [(mids[0],)])

    def test_a_relisted_game_cannot_pair_a_stored_disputed_club(self):
        x = self.db.execute
        self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        former = x("INSERT INTO core.teams(name) VALUES ('Former club') RETURNING id").fetchone()[0]
        self._dispute("reep", former, "99999")
        # A new list refreshed the score but changed the clubs. The report
        # will still be checked against the original clubs of this game.
        x("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,
             away_club,home_score,away_score,minutes,shoot_out)
             VALUES ('4646290','FR1',2026,%s,'99999',%s,0,0,90,false)""", (self.DAY, AWAY))
        self.read(self.provider())
        self.assertEqual(x("SELECT home_club,home_score,match_id FROM ops.provider_games").fetchall(),
                         [("99999", 1, None)])

    def test_a_past_pair_cannot_restore_a_disputed_key_to_the_club_fixture_queue(self):
        x = self.db.execute
        old = self.match("older", score=(1, 0), days=35)
        x("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,
             away_club,home_score,away_score,minutes,shoot_out,match_id)
             VALUES ('889','FR1',2026,%s,%s,%s,1,0,90,false,%s)""", (TODAY-timedelta(days=35), HOME, AWAY, old))
        self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self._dispute("reep", self.team[H], "99999")
        with mock.patch.dict(mr.CODES, {"Ligue_1": ()}):
            provider = Provider({}, {})
            self.read(provider)
            self.assertNotIn(f"{HOME}:2026", provider.asked)
            self.assertIn(f"{AWAY}:2026", provider.asked)

    def test_a_draw_cannot_confirm_a_report_after_one_of_the_two_clubs_is_quarantined(self):
        mid = self.match("om", score=(0, 0))
        cards = self.EVENTS[1:3]
        self.sync(events=cards)
        before = self.halves(mid)
        self.assertEqual(before, [("yellow_card", 47, None)] * 2)
        provider = Provider({"FR1:2026": [listed("4646290", self.DAY, score=(0, 0))]},
                            {"4646290": report("4646290", self.ACTIONS[1:3], score=(0, 0))})
        self.read(provider)
        self.assertIn("4646290", provider.asked)
        self.db.execute("UPDATE core.matches SET home_team_id=away_team_id,away_team_id=home_team_id WHERE id=%s", (mid,))
        self._quarantine_away()
        self.sync(events=[("other", "goal", 3, 0, H, "h1", None)])
        self.assertEqual(self.halves(mid), before)

    def test_a_single_crossed_key_cannot_supply_a_new_club_link(self):
        old = self.match("older", score=(0, 0), days=35)
        self.db.execute("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,
                          away_club,home_score,away_score,minutes,shoot_out,match_id)
                          VALUES('889','FR1',2026,%s,%s,%s,0,0,90,false,%s)""", (TODAY-timedelta(days=35), AWAY, HOME, old))
        self._quarantine_away()
        other = self.db.execute("INSERT INTO core.teams(name) VALUES('Other') RETURNING id").fetchone()[0]
        self.match("om", score=(1, 0), away_team_id=other)
        self.sync(events=self.EVENTS)
        provider = Provider({}, {})
        with mock.patch.dict(mr.CODES, {"Ligue_1": ()}):
            self.read(provider)
        self.assertNotIn(f"{AWAY}:2026", provider.asked)
        self.assertIn(f"{HOME}:2026", provider.asked)

    def test_a_reversed_report_stays_on_its_clubs_when_the_match_order_is_corrected(self):
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(self.provider())
        before = self.db.execute("SELECT xmin::text,* FROM ops.match_report_actions WHERE match_id=%s ORDER BY n",
                                 (mid,)).fetchall()
        self.assertTrue(before)
        self.db.execute("""UPDATE core.matches SET home_team_id=away_team_id,away_team_id=home_team_id,
                           home_score=away_score,away_score=home_score,home_score_ht=away_score_ht,away_score_ht=home_score_ht
                           WHERE id=%s""", (mid,))
        self.sync(events=[("other", "goal", 3, 0, H, "h1", None)])
        self.assertEqual(self.halves(mid), self.AFTER)
        self.assertEqual(before, self.db.execute(
            "SELECT xmin::text,* FROM ops.match_report_actions WHERE match_id=%s ORDER BY n", (mid,)).fetchall())

    def test_an_existing_reversed_pair_does_not_spoil_the_club_lookup_for_the_next_match(self):
        old = self.match("older", score=(0, 1), days=35)
        self.db.execute("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,
                          away_club,home_score,away_score,minutes,shoot_out,match_id)
                          VALUES('889','FR1',2026,%s,%s,%s,1,0,90,false,%s)""", (TODAY-timedelta(days=35), AWAY, HOME, old))
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        provider = Provider({f"{HOME}:2026": [listed("4646290", self.DAY)]}, {"4646290": report("4646290", self.ACTIONS)})
        with mock.patch.dict(mr.CODES, {"Ligue_1": ()}):
            self.read(provider)
        self.assertIn(f"{HOME}:2026", provider.asked)
        self.sync(events=[("other", "goal", 3, 0, H, "h1", None)])
        self.assertEqual(self.halves(mid), self.AFTER)

    def test_a_report_gives_the_halves_the_files_leave_out(self):
        """PN-170, PN-172, PN-176, PN-177, PN-178, from the reader's queue to the next night's sync."""
        mid = self.match("om", score=(1, 0))
        shots = [("om", 1, 47, 30, H, "h1", GOAL), ("om", 2, 49, 0, H, "h2", MISS)]
        self.sync(events=self.EVENTS, shots=shots)
        self.assertCountEqual(self.halves(mid), self.BEFORE)
        provider = self.provider()
        self.read(provider)
        self.assertEqual([k for k in provider.asked if k in ("FR1:2026", "4646290")], ["FR1:2026", "4646290"])
        self.assertCountEqual(self.halves(mid), self.BEFORE)  # the reader never writes the events
        self.db.execute("DELETE FROM ops.dirty_scopes")
        self.sync(events=[("other", "goal", 3, 0, H, "h1", None)])
        self.assertEqual(self.halves(mid), self.AFTER)
        self.assertEqual({t for t, in self.db.execute("SELECT team_id FROM ops.dirty_scopes WHERE scope_kind = 'team_season'")}, set(self.team.values()))
        period = lambda: dict(self.db.execute("SELECT provider_shot_key, period::text FROM core.shots WHERE match_id = %s", (mid,)).fetchall())  # noqa: E731
        self.assertEqual(period(), {"1": "second_half", "2": None})
        # The whole file comes again the next night, and no row says anything else.
        facts = lambda: self.db.execute("SELECT seq, event_type, minute, period, team_id, player_id, is_own_goal FROM core.match_events WHERE match_id = %s ORDER BY seq", (mid,)).fetchall()  # noqa: E731
        held = facts()
        self.sync(events=self.EVENTS, shots=shots)
        self.assertEqual((self.halves(mid), facts(), period()), (self.AFTER, held, {"1": "second_half", "2": None}))
        provider.asked.clear()
        self.read(provider)
        self.assertNotIn("4646290", provider.asked)

    def test_a_night_without_a_new_file_applies_the_reports(self):
        """PN-177: the step does not depend on the files of the night."""
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(self.provider())
        self.sync()
        self.assertEqual(self.halves(mid), self.AFTER)

    def _old_cup_report(self, events, raw, actions, *, minutes=120):
        self.db.execute("UPDATE core.competitions SET kind='cup' WHERE id=(SELECT competition_id FROM core.competition_seasons WHERE id=%s)",
                        (self.ed,))
        mid = self.match("om", score=(0, 0))
        self.sync(events=events, raw=raw)
        # A partial file arrived before the result distinguished 90 minutes from 120.
        self.db.execute("""UPDATE core.matches SET home_score=1,away_score=0,home_score_90=0,away_score_90=0,
                           home_score_et=1,away_score_et=0,computed_extra_time=NULL WHERE id=%s""", (mid,))
        self.db.execute("""UPDATE core.match_events SET period='second_half'
                           WHERE season_id=2026 AND match_id=%s AND minute>90""", (mid,))
        ending = "after_extra_time" if minutes == 120 else "none"
        games = mr.parse_games({"games": [listed("4646290", self.DAY, ending=ending, minutes=minutes)]})
        mr.write_games(self.db, "FR1", 2026, games, datetime.now(timezone.utc), 2026)
        sheet = mr.parse_report(report("4646290", actions, minutes=minutes, ending=ending))
        self.assertEqual(mr.write_report(self.db, "4646290", sheet), len(actions))
        return mid

    def test_a_partial_action_file_does_not_vouch_for_unrelated_second_half_labels(self):
        from test_panna_halves_e2e import OFF, ON

        events = [("om", "substitution", 91, 0, A, "a1", "a2"), ("om", "yellow_card", 92, 0, A, "a3", None),
                  ("om", "yellow_card", 92, 0, H, "h2", None), ("om", "yellow_card", 94, 0, H, "h3", None),
                  ("om", "yellow_card", 96, 0, H, "h4", None), ("om", "substitution", 104, 0, H, "h3", "h4"),
                  ("om", "goal", 110, 0, H, "h1", None)]
        raw = [("om", 1, OFF, 2, 91, 0, A, "a1"), ("om", 2, ON, 3, 91, 0, A, "a2"),
               ("om", 3, CARD, 2, 96, 0, H, "h4")]
        actions = [("card", True, 90, 2), ("sub", False, 91, 0), ("card", False, 92, 0),
                   ("card", True, 94, 0), ("card", True, 96, 0), ("sub", True, 105, 0), ("goal", True, 110, 0)]
        mid = self._old_cup_report(events, raw, actions)
        self.db.execute("""UPDATE core.match_events SET minute_added=4
                           WHERE season_id=2026 AND match_id=%s AND minute=94""", (mid,))
        before = self.state(mid)
        plan = mr.settle_match_reports(self.db, dry_run=True)
        self.assertEqual(self.state(mid), before)
        self.assertEqual((plan["matches"], plan["events"], plan["shots"]), (1, 3, 0), plan)
        self.sync()
        self.assertEqual(self.events(mid), [
            ("substitution", 91, "second_half", "a1"), ("yellow_card", 92, "second_half", "h2"),
            ("yellow_card", 94, "second_half", "h3"), ("yellow_card", 96, "second_half", "h4"),
            ("yellow_card", 92, "extra_time", "a3"), ("substitution", 104, "extra_time", "h3"),
            ("goal", 110, "extra_time", "h1")])
        settled = self.state(mid)
        self.assertEqual(mr.settle_match_reports(self.db)["reports"], 0)
        self.sync()
        self.assertEqual(self.state(mid), settled)

    def test_reissued_events_respect_the_report_at_the_restart_and_keep_ambiguous_clocks(self):
        events = [("om", "substitution", 90, 0, H, "h2", "h3"), ("om", "yellow_card", 92, 0, A, "a1", None),
                  ("om", "yellow_card", 93, 0, A, "a2", None), ("om", "goal", 110, 0, H, "h1", None)]
        raw = [("om", 1, GOAL, 4, 110, 0, H, "h1")]
        actions = [("card", False, 90, 2), ("sub", True, 91, 0), ("card", False, 93, 0), ("goal", True, 110, 0)]
        mid = self._old_cup_report(events, raw, actions)
        # A previous import already marked the report as used. Replacing the list itself must also work.
        self.db.execute("UPDATE ops.match_reports SET applied_at=now() WHERE match_id=%s", (mid,))
        self.db.execute("""UPDATE core.match_events SET period='extra_time'
                           WHERE season_id=2026 AND match_id=%s AND minute=110""", (mid,))
        incoming = [("om", "yellow_card", 22, 0, H, "h4", None), *events]
        self.sync(events=incoming)
        self.assertEqual(self.halves(mid), [
            ("yellow_card", 22, "first_half"), ("yellow_card", 92, "second_half"),
            ("substitution", 90, "extra_time"), ("yellow_card", 93, "extra_time"), ("goal", 110, "extra_time")])
        settled = self.state(mid)
        self.sync(events=incoming)
        self.assertEqual(self.state(mid), settled)

    def test_a_report_contradicting_regulation_does_not_relabel_known_periods(self):
        mid = self._old_cup_report([("om", "goal", 95, 0, H, "h1", None), ("om", "yellow_card", 101, 0, A, "a1", None)],
                                   [("om", 1, CARD, 1, 12, 0, H, "h2")],
                                   [("goal", True, 90, 5), ("card", False, 101, 0)])
        before = self.state(mid)
        self.assertEqual(mr.settle_match_reports(self.db)["matches"], 0)
        self.assertEqual(self.state(mid), before)

    def test_action_replay_preserves_added_time_and_the_restart_when_the_report_is_withheld(self):
        events = [("om", "yellow_card", 94, 0, H, "h4", None), ("om", "substitution", 90, 0, H, "h2", "h3"),
                  ("om", "goal", 110, 0, H, "h1", None)]
        raw = [("om", 1, GOAL, 4, 110, 0, H, "h1")]
        actions = [("sub", True, 91, 0), ("card", True, 94, 0), ("goal", True, 110, 0)]
        mid = self._old_cup_report(events, raw, actions)
        self.db.execute("""UPDATE core.match_events SET minute_added=4
                           WHERE season_id=2026 AND match_id=%s AND minute=94""", (mid,))
        self.db.execute("""UPDATE core.match_events SET period='extra_time'
                           WHERE season_id=2026 AND match_id=%s AND minute IN (90,110)""", (mid,))
        expected = [("yellow_card", 94, "second_half"), ("substitution", 90, "extra_time"), ("goal", 110, "extra_time")]
        self.sync(raw=[*raw, ("om", 2, MISS, 1, 30, 0, A, "a1")])
        self.assertEqual(self.halves(mid), expected)
        self._quarantine_away()
        self.sync(raw=[*raw, ("om", 3, MISS, 1, 31, 0, A, "a1")])
        self.assertEqual(self.halves(mid), expected)

    def test_a_withheld_report_cannot_turn_stoppage_into_extra_time_on_raw_replay(self):
        events = [("om", "yellow_card", 106, 0, A, "a1", None), ("om", "yellow_card", 108, 0, H, "h2", None),
                  ("om", "goal", 110, 0, H, "h1", None)]
        raw = [("om", 1, GOAL, 4, 110, 0, H, "h1")]
        actions = [("card", False, 90, 16), ("card", True, 90, 18), ("goal", True, 110, 0)]
        mid = self._old_cup_report(events, raw, actions)
        self.sync()
        expected = [("yellow_card", 106, "second_half"), ("yellow_card", 108, "second_half"),
                    ("goal", 110, "extra_time")]
        self.assertEqual(self.halves(mid), expected)
        self._quarantine_away()
        self.sync(raw=[*raw, ("om", 2, MISS, 1, 31, 0, H, "h3")])
        self.assertEqual(self.halves(mid), expected)

    def test_a_consumed_restart_survives_the_loss_of_both_sources(self):
        events = [("om", "substitution", 90, 0, A, "a1", "a2"), ("om", "goal", 110, 0, H, "h1", None)]
        mid = self._old_cup_report(events, [("om", 1, GOAL, 4, 110, 0, H, "h1")],
                                   [("sub", False, 91, 0), ("goal", True, 110, 0)])
        self.sync()
        confirmed = [("substitution", 90, "extra_time"), ("goal", 110, "extra_time")]
        self.assertEqual(self.halves(mid), confirmed)
        self._quarantine_away()
        self.db.execute("DELETE FROM core.match_actions WHERE season_id=2026 AND match_id=%s", (mid,))
        self.sync(events=[("om", "yellow_card", 18, 0, H, "h3", None), *events])
        self.assertEqual(self.halves(mid), [("yellow_card", 18, "first_half"), *confirmed])

    def test_explicit_added_time_outlives_the_action_file(self):
        events = [("om", "yellow_card", 94, 0, H, "h4", None), ("om", "goal", 110, 0, H, "h1", None)]
        mid = self._old_cup_report(events, [("om", 1, GOAL, 4, 110, 0, H, "h1")],
                                   [("card", True, 94, 0), ("goal", True, 110, 0)])
        self.db.execute("DELETE FROM core.match_actions WHERE season_id=2026 AND match_id=%s", (mid,))
        self.db.execute("""UPDATE core.match_events SET minute_added=4
                           WHERE season_id=2026 AND match_id=%s AND minute=94""", (mid,))
        self.sync()
        self.assertEqual(self.halves(mid), [("yellow_card", 94, "second_half"), ("goal", 110, "extra_time")])

    def test_the_raw_file_comes_first(self):
        """PN-172."""
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(self.provider())
        self.sync(raw=[("om", 1, CARD, 2, 47, 10, H, "h2"), ("om", 2, GOAL, 1, 47, 30, H, "h1")])
        found = {(k, m, p): half for k, m, half, p in self.events(mid)}
        self.assertEqual((found[("yellow_card", 47, "h2")], found[("goal", 47, "h1")]), ("second_half", "first_half"))
        self.assertEqual(found[("yellow_card", 47, "a1")], "second_half")  # not in the raw file: the report's

    def test_only_the_matches_in_need_are_asked_for(self):
        """PN-175."""
        # Discovery and the reader can be on opposite sides of midnight UTC.
        now = datetime.now(timezone.utc)
        dates = [now.date() - timedelta(days=age) for age in (10, 17, 1)]
        for key, day in zip(("om", "known", "fresh"), dates):
            self.match(key, score=(1, 0), match_date=day)
        self.sync(events=[*self.EVENTS, ("known", "goal", 10, 0, H, "h1", None), ("known", "yellow_card", 80, 0, H, "h1", None),
                          ("fresh", "goal", 10, 0, H, "h1", None), ("fresh", "yellow_card", 48, 0, H, "h1", None)])
        games = {"FR1:2026": [listed(str(i), day) for i, day in enumerate(dates, 1)]}
        provider = Provider(games, {k: report(k, self.ACTIONS) for k in "123"})
        self.read(provider, clock=lambda: now)
        self.assertEqual([k for k in provider.asked if k in "123"], ["1"])
        self.assertEqual(self.db.execute("SELECT count(*), count(match_id) FROM ops.provider_games").fetchone(), (3, 3))

    def test_club_evidence_stays_on_requested_teams_when_other_competitions_have_reports(self):
        x = self.db.execute
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        x("""INSERT INTO core.teams(name) SELECT 'other-'||n FROM generate_series(1,400) n""")
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
             SELECT 'team','transfermarkt', (id+50000)::text, id FROM core.teams WHERE starts_with(name,'other-')""")
        x("""WITH other AS (SELECT id,lead(id) OVER (ORDER BY id) AS second FROM core.teams WHERE starts_with(name,'other-')),
                  games AS (INSERT INTO core.matches(competition_season_id,season_id,match_date,home_team_id,away_team_id,
                                                    status,source,home_score,away_score)
                            SELECT %s,2026,CURRENT_DATE-d,id,second,'finished','opta',0,0
                            FROM other CROSS JOIN generate_series(1,10) d WHERE second IS NOT NULL
                            RETURNING id,home_team_id,away_team_id,match_date)
             INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,away_club,
                                            home_score,away_score,minutes,shoot_out,match_id)
             SELECT (id+90000)::text,'TEST',2026,match_date,(home_team_id+50000)::text,(away_team_id+50000)::text,
                    0,0,90,false,id FROM games""", (self.ed,))
        for table in ("core.matches", "core.provider_ids", "ops.provider_games"):
            x("ANALYZE " + table)
        x("SET ROLE vega_collect")
        x("SET random_page_cost = 1.1")
        db = mock.Mock(wraps=self.db)
        with mock.patch.dict(mr.CODES, {"Ligue_1": ()}):
            self.assertEqual(mr.enqueue(db, datetime.combine(TODAY, datetime.min.time(), timezone.utc), 2026), 1)
        self.assertEqual(x("SELECT provider_key FROM ops.transfermarkt_reads WHERE kind='fixtures'").fetchall(),
                         [(f"{HOME}:2026",)])
        [(query, args)] = [call.args for call in db.execute.call_args_list if "LEFT JOIN one" in call.args[0]]
        self.assertEqual(x(f"""WITH actual AS ({query}), expected AS (
                               SELECT id,match_date,'371'::text,'208'::text FROM core.matches WHERE id={mid})
                               (TABLE actual EXCEPT ALL TABLE expected) UNION ALL
                               (TABLE expected EXCEPT ALL TABLE actual)""", args).fetchall(), [])
        plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, args).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Temp Written Blocks"], 0)
        nodes = [plan]
        while nodes:
            node = nodes.pop()
            nodes.extend(node.get("Plans", []))
            if node.get("Relation Name") in {"matches", "provider_games"}:
                self.assertLess(node["Actual Rows"] * node["Actual Loops"], 50, node["Relation Name"])

        # A report belongs to its own game even when thousands of other
        # reports are already settled. The result is one copy of each action.
        x("RESET ROLE")
        x("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,
             away_club,home_score,away_score,minutes,shoot_out,match_id)
             VALUES ('889','FR1',2026,%s,%s,%s,1,0,90,false,%s)""", (self.DAY, HOME, AWAY, mid))
        x("""INSERT INTO ops.match_reports(match_id,season_id,game_key,home_score,away_score,minutes,shoot_out,applied_at)
             SELECT match_id,2026,game_key,home_score,away_score,90,false,now() FROM ops.provider_games""")
        x("""INSERT INTO ops.match_report_actions(match_id,season_id,n,kind,home,minute,added)
             SELECT match_id,2026,1,'card',true,45,2 FROM ops.match_reports""")
        x("""INSERT INTO ops.match_report_actions(match_id,season_id,n,kind,home,minute,added)
             VALUES (%s,2026,2,'goal',true,48,0)""", (mid,))
        for table in ("ops.match_reports", "ops.match_report_actions"):
            x("ANALYZE " + table)
        x("SET ROLE vega_collect")
        db.reset_mock()
        self.assertEqual(mr.load(db, 2026, [mid]), {mid: [mr.Action("card", True, 45, 2), mr.Action("goal", True, 48, 0)]})
        query, args = db.execute.call_args.args
        self.assertEqual(x(f"""WITH actual AS ({query}), expected AS (
                               SELECT {mid},'card'::text,true,45,2,false,NULL::boolean,NULL::text UNION ALL
                               SELECT {mid},'goal'::text,true,48,0,false,NULL::boolean,NULL::text)
                               (TABLE actual EXCEPT ALL TABLE expected) UNION ALL
                               (TABLE expected EXCEPT ALL TABLE actual)""", args).fetchall(), [])
        plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, args).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Temp Written Blocks"], 0)
        nodes = [plan]
        for node in nodes:
            nodes.extend(node.get("Plans", []))
            if node.get("Relation Name") in {"matches", "provider_games", "match_reports", "match_report_actions"}:
                self.assertLess((node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"], 50,
                                node["Relation Name"])

    def test_planner_only_checks_seasons_with_opta_events(self):
        """PN-175: even the same competition can have different providers by year and by family."""
        x = self.db.execute
        x("SELECT core.ensure_season_partitions(2020)")
        x("SELECT core.ensure_season_partitions(2027)")
        x("""INSERT INTO core.seasons(id, label) SELECT y, y||'/'||(y+1)
             FROM generate_series(1881, 2027) y WHERE y <= 2020 OR y = 2027 ON CONFLICT DO NOTHING""")
        x("""INSERT INTO core.competition_seasons(competition_id, season_id)
             SELECT cs.competition_id, s.id FROM core.competition_seasons cs CROSS JOIN core.seasons s
             WHERE cs.id = %s AND (s.id <= 2020 OR s.id = 2027)""", (self.ed,))
        x("""INSERT INTO core.matches(competition_season_id, season_id, home_team_id, away_team_id, status,
                                      home_score, away_score, match_date, source)
             SELECT id, season_id, %s, %s, 'finished', 2, 0, make_date(season_id, 8, day),
                    CASE WHEN season_id = 1998 THEN 'footballcsv' ELSE 'opta' END::core.provider
             FROM core.competition_seasons CROSS JOIN generate_series(1, 2) day""", (self.team[H], self.team[A]))
        x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period)
             SELECT season_id, id, home_team_id, 1, 'goal', 10, 'first_half' FROM core.matches""")
        x("INSERT INTO ops.family_provenance(match_id, family, provider) SELECT id, 'lineups', 'opta' FROM core.matches")
        x("INSERT INTO ops.family_provenance(match_id, family, provider) SELECT id, 'events', 'pitchapi' FROM core.matches")
        for table in ("core.matches", "core.competition_seasons", "core.match_events", "ops.family_provenance"):
            x("ANALYZE " + table)
        x("SET ROLE vega_collect")
        x("SET work_mem = '16MB'")
        x("SET random_page_cost = 1.1")
        now = datetime(2028, 1, 1, tzinfo=timezone.utc)
        db = mock.Mock(wraps=self.db)
        self.assertEqual(mr.enqueue(db, now, 2027), 0)
        self.assertEqual(db.execute.call_count, 1)

        x("""UPDATE ops.family_provenance p SET provider = 'opta' FROM core.matches m
             WHERE p.match_id = m.id AND p.family = 'events' AND m.season_id IN (1998, 2027)""")
        self.assertEqual(mr.enqueue(db, now, 2027), 2)
        probes = [call.args[1] for call in db.execute.call_args_list if call.args[0] == mr._IN_NEED]
        self.assertEqual([args["sid"] for args in probes], [2027, 1998])
        queue = "SELECT kind, provider_key, priority, xmin::text, next_due_at FROM ops.transfermarkt_reads ORDER BY 2"
        queued = x(queue).fetchall()
        self.assertEqual([row[:3] for row in queued], [("fixtures", "FR1:1998", 9), ("fixtures", "FR1:2027", 1)])
        provenance = "SELECT match_id, xmin::text, updated_at FROM ops.family_provenance WHERE family = 'events' ORDER BY 1"
        held = x(provenance).fetchall()
        self.assertEqual(mr.enqueue(self.db, now + timedelta(days=1), 2027), 0)
        self.assertEqual(x(queue).fetchall(), queued)
        self.assertEqual(x(provenance).fetchall(), held)

        # Replay the old loop over all seasons, without either join's season condition.
        current = mr._IN_NEED.replace("%(sid)s", "y.id")
        original = current.replace(" AND m.season_id = y.id", "").replace(" AND cs.season_id = y.id", "")
        rows = x(f"""WITH a AS (SELECT n.* FROM core.seasons y CROSS JOIN LATERAL ({original}) n),
                          b AS (SELECT n.* FROM ({mr._REPORT_SEASONS}) y(id) CROSS JOIN LATERAL ({current}) n),
                          diff AS ((TABLE a EXCEPT ALL TABLE b) UNION ALL (TABLE b EXCEPT ALL TABLE a))
                     SELECT (SELECT array_agg(season_id ORDER BY season_id) FROM a), (SELECT count(*) FROM diff)""", probes[0])
        self.assertEqual(rows.fetchone(), ([1998, 1998, 2027, 2027], 0))

        def scans(sql, args=None):
            root = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, args).fetchone()[0][0]["Plan"]
            self.assertEqual(root["Temp Written Blocks"], 0)
            for node in plan_nodes(root):
                if "Relation Name" in node and node["Actual Loops"]:
                    yield node["Relation Name"], node["Actual Rows"] * node["Actual Loops"]

        for relation, rows in scans(mr._REPORT_SEASONS):
            self.assertIn(relation, ("matches", "family_provenance"))
            self.assertLessEqual(rows, 2 * len(held))
        for args in probes:
            events = set()
            for relation, rows in scans(mr._IN_NEED, args):
                if relation.startswith("match_events_"):
                    events.add(relation)
                if relation in ("matches", "competition_seasons"):
                    self.assertLessEqual(rows, 2, relation)
            self.assertEqual(events, {"match_events_archive" if args["sid"] == 1998 else "match_events_s2027"})

    def test_the_events_of_a_season_are_counted_once_whatever_the_planner_expects(self):
        """PN-175: counted again for each match in need, a season of 7,000 matches took more than two minutes instead of 60 ms."""
        x = self.db.execute
        x("""INSERT INTO core.matches(competition_season_id, season_id, home_team_id, away_team_id, status, home_score, away_score, match_date, source)
             SELECT cs.id, cs.season_id, %s, %s, 'finished', 2, 0, make_date(cs.season_id, 8, 1) + n, 'opta'
             FROM core.competition_seasons cs, generate_series(1, 60) n WHERE cs.id = %s""", (self.team[H], self.team[A], self.ed))
        x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period)
             SELECT season_id, id, home_team_id, 1, 'goal', 10, 'first_half' FROM core.matches""")
        x("INSERT INTO ops.family_provenance(match_id, family, provider) SELECT id, 'events', 'opta' FROM core.matches")
        season, = x("SELECT season_id FROM core.competition_seasons WHERE id = %s", (self.ed,)).fetchone()
        args = {"sid": season, "before": date(season + 1, 6, 30), "codes": list(mr.CODES), "mids": None}
        self.assertEqual(len(x(mr._IN_NEED, args).fetchall()), 60)
        x("SET enable_hashjoin = off")  # the plan the planner takes when it expects a single match
        x("SET enable_mergejoin = off")
        root = x("EXPLAIN (ANALYZE, FORMAT JSON) " + mr._IN_NEED, args).fetchone()[0][0]["Plan"]
        counted = [node["Actual Loops"] for node in plan_nodes(root) if node["Node Type"] == "Aggregate"]
        self.assertEqual(counted, [1])

    def test_a_match_missing_from_the_list_is_looked_for_at_its_club(self):
        """PN-181: a play-off under another code; the list of the competition first, one club's then, once."""
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        provider = Provider({"FR1:2026": [listed("1", TODAY - timedelta(days=40), (3, 3))], f"{HOME}:2026": [listed("4646290", self.DAY)]},
                            {"4646290": report("4646290", self.ACTIONS)})
        self.read(provider)
        self.assertNotIn(f"{HOME}:2026", provider.asked)
        self.read(provider)
        self.assertEqual([k for k in provider.asked if k in ("FR1:2026", f"{HOME}:2026", "4646290")], ["FR1:2026", f"{HOME}:2026", "4646290"])
        self.sync(events=[("other", "goal", 3, 0, H, "h1", None)])
        self.assertEqual(self.halves(mid), self.AFTER)

    def test_a_competition_without_a_code_goes_by_its_clubs_at_once(self):
        """PN-181: the Israeli cup, whose code we do not know."""
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        provider = Provider({f"{HOME}:2026": [listed("4646290", self.DAY)]}, {"4646290": report("4646290", self.ACTIONS)})
        with mock.patch.dict(mr.CODES, {"Ligue_1": ()}):
            self.read(provider)
        self.assertEqual([k for k in provider.asked if k in ("FR1:2026", f"{HOME}:2026", "4646290")], [f"{HOME}:2026", "4646290"])
        self.sync(events=[("other", "goal", 3, 0, H, "h1", None)])
        self.assertEqual(self.halves(mid), self.AFTER)

    def test_goals_that_do_not_give_the_score_ask_for_a_report(self):
        """PN-175: a match without game states."""
        self.match("om", score=(2, 0))
        self.sync(events=[("om", "goal", 10, 0, H, "h1", None)])
        provider = Provider({"FR1:2026": [listed("7", self.DAY, (2, 0))]}, {"7": report("7", [("goal", True, 10, 0), ("goal", True, 88, 0)], (2, 0))})
        self.read(provider)
        self.assertIn("7", provider.asked)

    def test_a_report_of_another_score_is_not_used(self):
        """PN-174: abandoned, awarded, or another match."""
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(Provider({"FR1:2026": [listed("4646290", self.DAY)]}, {"4646290": report("4646290", self.ACTIONS[1:], (0, 0))}))
        self.sync(events=[("other", "goal", 3, 0, H, "h1", None)])
        self.assertCountEqual(self.halves(mid), self.BEFORE)

    def test_a_thin_report_cannot_lend_a_half_even_when_its_actions_fit_our_score(self):
        """PN-174. The two sources say 1–0 and 2–0, but the report lists just one goal."""
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(self.provider(score=(2, 0)))
        self.assertEqual(self.db.execute("SELECT home_score FROM ops.match_reports WHERE match_id=%s", (mid,)).fetchone(), (2,))
        self.assertFalse(mr.load(self.db, 2026, [mid]))
        mr.settle_match_reports(self.db)
        self.assertCountEqual(self.halves(mid), self.BEFORE)

        # If a replacement has the right total but the wrong side, it is still thin.
        self.db.execute("UPDATE ops.match_reports SET home_score=0,away_score=1 WHERE match_id=%s", (mid,))
        self.assertFalse(mr.load(self.db, 2026, [mid]))
        self.db.execute("UPDATE ops.match_reports SET home_score=1,away_score=0,applied_at=NULL WHERE match_id=%s", (mid,))
        mr.settle_match_reports(self.db)
        self.assertEqual(self.halves(mid), self.AFTER)

    def test_a_complete_report_can_match_at_90_and_keeps_shootout_kicks_separate(self):
        from vega.panna.halves import Facts, Row

        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        self.read(self.provider())
        facts = Facts(1, 2, at_90=(1, 1), final=(2, 1))
        card = Row("yellow_card", 47, team=1)
        for finish, extra in (("after_extra_time", ("goal", False, 94, 0)), ("after_shootout", ("in", False, 120, 0))):
            with self.subTest(finish=finish):
                actions = [*self.ACTIONS, ("goal", False, 62, 0), extra]
                mr.write_report(self.db, "4646290", mr.parse_report(report("4646290", actions, (1, 2), 120, finish)))
                loaded = mr.load(self.db, 2026, [mid])[mid]
                self.assertEqual(mr.halves([card], loaded, facts), ["first_half"])

    def test_a_report_names_an_own_goal(self):
        """PN-180: 2-1, a1 against his side at 40; no shot nor figure says so. The nightly reload keeps the credit."""
        mid = self.match("om", score=(2, 1))
        events = [("om", "goal", 20, 0, H, "h1", None), ("om", "goal", 40, 0, A, "a1", None), ("om", "goal", 70, 0, A, "a2", None)]
        sides = lambda: [(m, {v: k for k, v in self.team.items()}[t], own) for m, t, own in self.db.execute(  # noqa: E731
            "SELECT minute, team_id, coalesce(is_own_goal, false) FROM core.match_events WHERE match_id = %s ORDER BY seq", (mid,))]
        self.sync(events=events)
        self.assertEqual(sides(), [(20, H, False), (40, A, False), (70, A, False)])
        provider = Provider({"FR1:2026": [listed("7", self.DAY, (2, 1))]},
                            {"7": report("7", [("goal", True, 21, 0), ("own", True, 41, 0), ("goal", False, 71, 0)], (2, 1))})
        self.read(provider)
        self.sync(events=[("other", "goal", 3, 0, H, "h1", None)])
        self.assertEqual(sides(), [(20, H, False), (40, H, True), (70, A, False)])
        self.sync(events=events)
        self.assertEqual(sides(), [(20, H, False), (40, H, True), (70, A, False)])

    def test_the_order_of_the_shots_gives_their_half(self):
        """PN-182."""
        mid, other = self.match("om", score=(0, 0)), self.match("two", score=(0, 0), days=20)
        shot = lambda m, ev, minute, second, team=H: (m, ev, minute, second, team, "h1" if team == H else "a1", MISS)  # noqa: E731
        rows = [shot("om", 9, 30, 0), shot("om", 8, 46, 50), shot("om", 3, 48, 5, A), shot("om", 7, 45, 40), shot("om", 2, 49, 0), shot("om", 1, 70, 0),
                shot("two", 11, 48, 0), shot("two", 12, 46, 0), shot("two", 13, 47, 0), shot("two", 14, 46, 30)]
        found = lambda m: {k: p for k, p in self.db.execute("SELECT provider_shot_key, period::text FROM core.shots WHERE match_id = %s", (m,))}  # noqa: E731
        for _night in (1, 2):
            self.sync(shots=rows)
            self.assertEqual(found(mid), {"9": "first_half", "8": "first_half", "3": "first_half", "7": "second_half", "2": "second_half", "1": "second_half"})
            self.assertEqual(set(found(other).values()), {None})
        # An old match, which the nightly sync does not load again, gets its halves from the same file.
        self.db.execute("UPDATE core.matches SET match_date = match_date - 400")
        self.db.execute("UPDATE core.shots SET period = NULL WHERE match_id = %s AND minute BETWEEN 45 AND 57", (mid,))
        self.sync(shots=rows)
        self.assertEqual((found(mid)["3"], found(mid)["7"]), ("first_half", "second_half"))

    def test_the_hour_reserves_every_dispatch_including_refusal_and_restart(self):
        self.db.execute("UPDATE ops.transfermarkt_state SET planned_at = now()")
        self.db.execute("""INSERT INTO ops.transfermarkt_reads(kind,provider_key,priority,next_due_at)
                           SELECT 'report',i::text,2,now() FROM generate_series(1,111) i""")
        calls = []

        def provider(path, params=()):
            calls.append(path)
            return (503 if len(calls) <= 5 else 404), {}, b""

        with mock.patch.object(tm, "REPORTS_PER_HOUR", 100):
            for batch in (3, 117):
                reader = tm.Reader(self.db, provider, interval=0, jitter=0, sleep=lambda _: None)
                for _ in range(batch):
                    if reader.step() == "idle":
                        break
            self.assertEqual(len(calls), 100)
            self.assertEqual(self.db.execute("""SELECT count(read_at),count(*) FILTER(WHERE last_http_status=503)
                                               FROM ops.transfermarkt_reads WHERE kind='report'""").fetchone(), (95, 5))
            self.db.execute("UPDATE ops.transfermarkt_reads SET next_due_at=now() WHERE last_http_status=503")
            self.assertEqual(reader.step(), "idle")
            self.assertEqual(len(calls), 100)

    def test_competing_dispatches_of_fixtures_and_reports_share_the_last_place(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        import psycopg

        self.db.execute("""INSERT INTO ops.transfermarkt_reads(kind,provider_key,priority,next_due_at)
                           VALUES ('fixtures','FR1:2026',2,now()),('report','12',2,now())""")
        start = Barrier(2, timeout=10)
        calls = []

        def dispatch(unit):
            def provider(path, params=()):
                calls.append(path)
                return 503, {}, b""

            with psycopg.connect(DSN, autocommit=True) as db:
                reader = tm.Reader(db, provider, interval=0, jitter=0, sleep=lambda _: None)
                kind, key = unit
                start.wait()
                return reader.read(kind, [(key, 2)])

        with mock.patch.object(tm, "REPORTS_PER_HOUR", 1), ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(dispatch, [("report", "12"), ("fixtures", "FR1:2026")]))
        self.assertEqual(len(calls), 1)
        self.assertCountEqual(outcomes, ["failed", "idle"])

    def test_a_redirect_also_needs_an_available_attempt(self):
        from io import BytesIO

        self.db.execute("""INSERT INTO ops.transfermarkt_reads(kind,provider_key,priority,next_due_at)
                           VALUES ('report','12',2,now())""")
        opened = []

        def opener(handler):
            def redirect(request, timeout):
                opened.append(request.full_url)
                retry = handler.redirect_request(request, BytesIO(), 302, "", {}, tm.BASE + "/updated")
                if retry:
                    opened.append(retry.full_url)
                result = mock.MagicMock()
                result.__enter__.return_value = mock.Mock(status=404, headers={}, read=lambda _: b"")
                return result
            return mock.Mock(open=redirect)

        with mock.patch.object(tm, "REPORTS_PER_HOUR", 1), mock.patch.object(tm, "build_opener", opener):
            reader = tm.Reader(self.db, interval=0, jitter=0)
            reader.read("report", [("12", 2)])
        self.assertEqual(opened, [tm.BASE + "/game/12"])
        self.assertEqual(self.db.execute("SELECT attempts, read_at FROM ops.transfermarkt_reads WHERE kind='report'").fetchone(),
                         (0, None))

    def test_retrying_the_same_report_consumes_another_place(self):
        self.db.execute("""INSERT INTO ops.transfermarkt_reads(kind,provider_key,priority,next_due_at)
                           VALUES ('report','12',2,now())""")
        provider = mock.Mock(return_value=(503, {}, b""))
        reader = tm.Reader(self.db, provider, interval=0, jitter=0, sleep=lambda _: None)
        with mock.patch.object(tm, "REPORTS_PER_HOUR", 2):
            for _ in range(3):
                reader.read("report", [("12", 2)])
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(reader.counts["requests"], 2)

    def test_the_reports_are_off_until_asked_for_and_limited_by_the_hour(self):
        """PN-184: nothing by default; at the limit the other pages go on, and an hour later the reports do."""
        self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        ours = lambda: [k for k in provider.asked if k in ("FR1:2026", "4646290")]  # noqa: E731
        queued = lambda: self.db.execute("SELECT count(*) FROM ops.transfermarkt_reads WHERE kind IN ('fixtures', 'report')").fetchone()[0]  # noqa: E731
        provider = self.provider()
        with mock.patch.object(tm, "REPORTS_PER_HOUR", 0):
            self.read(provider)
        self.assertEqual((ours(), queued()), ([], 0))
        with mock.patch.object(tm, "REPORTS_PER_HOUR", 1):
            self.read(provider)
            self.assertEqual((ours(), queued()), (["FR1:2026"], 2))
            self.db.execute("UPDATE ops.transfermarkt_reads SET read_at = NULL, next_due_at = now() WHERE kind = 'squad' AND provider_key = '371:2026'")
            self.read(provider)
            self.assertEqual(ours(), ["FR1:2026"])
            self.assertIsNotNone(self.db.execute("SELECT read_at FROM ops.transfermarkt_reads WHERE kind = 'squad' AND provider_key = '371:2026'").fetchone()[0])
            self.db.execute("UPDATE ops.transfermarkt_reads SET read_at = read_at - interval '61 minutes' WHERE kind = 'fixtures'")
            # Advance the dispatch ledger too, including attempts with no accepted read.
            self.db.execute("""UPDATE ops.transfermarkt_state SET report_attempts = ARRAY(
                               SELECT stamp - interval '61 minutes' FROM unnest(report_attempts) AS a(stamp))""")
            self.read(provider)
            self.assertEqual(ours(), ["FR1:2026", "4646290"])
        # Turned off again: what is queued waits.
        self.db.execute("UPDATE ops.transfermarkt_reads SET read_at = NULL, next_due_at = now() WHERE kind = 'report'")
        with mock.patch.object(tm, "REPORTS_PER_HOUR", 0):
            self.read(provider)
        self.assertEqual(ours(), ["FR1:2026", "4646290"])

    def test_silence_is_a_refusal(self):
        """PN-183: five requests without an answer pause the reader; one answer starts the count again."""
        self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)

        def silent(path, params=()):
            asked.append(path)
            if len(asked) == 5:
                return 200, {}, json.dumps({"success": True, "data": {"fixtures": []}}).encode()
            raise tm.Failed("TRANSPORT_ERROR")

        asked, reader = [], tm.Reader(self.db, silent, interval=0, jitter=0, sleep=lambda s: None, log=lambda *a, **k: None)
        said = [reader.read("fixtures", [("FR1:2026", 1)]) for _ in range(10)]
        self.assertEqual(said, ["failed"] * 4 + ["ok"] + ["failed"] * 4 + ["blocked"])
        self.assertIsNotNone(self.db.execute("SELECT paused_until FROM ops.transfermarkt_state").fetchone()[0])

    def test_the_command_says_first_what_it_will_do(self):
        """PN-177: the same counts, nothing written by the dry run nor by a second run."""
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS, shots=[("om", 1, 47, 30, H, "h1", GOAL), ("om", 2, 49, 0, H, "h2", MISS)])
        self.read(self.provider())
        held = self.state(mid)
        plan = mr.settle_match_reports(self.db, dry_run=True)
        self.assertEqual((self.state(mid), plan["matches"], plan["events"], plan["shots"]), (held, 1, 4, 1), plan)
        done = mr.settle_match_reports(self.db)
        self.assertEqual({**done, "dry_run": True}, plan)
        self.assertEqual(self.halves(mid), self.AFTER)
        self.assertEqual(self.shots(mid)[1][1], "second_half")
        self.assertEqual(mr.settle_match_reports(self.db)["reports"], 0)

    def test_preview_counts_an_unseated_shot_once_even_when_the_goals_have_not_changed(self):
        mid = self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS, shots=[("om", 1, 47, 30, H, "h1", GOAL)])
        self.read(self.provider())
        mr.settle_match_reports(self.db)
        self.db.execute("UPDATE ops.match_reports SET applied_at=NULL WHERE match_id=%s", (mid,))
        self.db.execute("UPDATE core.shots SET period=NULL WHERE season_id=2026 AND match_id=%s", (mid,))
        with self.db.transaction(force_rollback=True):
            # Two events can name a single shot. Neither a different player nor another minute can claim it.
            self.db.execute("""INSERT INTO core.match_events(season_id, match_id, seq, event_type, team_id, player_id, minute, period)
                               SELECT 2026, match_id, 100, event_type, team_id, player_id, minute, period
                               FROM core.match_events WHERE season_id=2026 AND match_id=%s AND event_type='goal'""", (mid,))
            db = mock.Mock(wraps=self.db)
            self.assertEqual(mr._preview_shots(db, 2026, [mid], {}), 1)
            query, args = db.execute.call_args.args
            self.assertEqual(self.db.execute(f"""WITH actual AS ({query}), expected AS (
                                                    SELECT e.match_id,s.shot_no,e.seq,true
                                                    FROM core.match_events e CROSS JOIN core.shots s
                                                    WHERE e.match_id={mid} AND s.match_id={mid} AND e.event_type='goal'
                                                      AND e.season_id=2026 AND s.season_id=2026)
                                                  (TABLE actual EXCEPT ALL TABLE expected) UNION ALL
                                                  (TABLE expected EXCEPT ALL TABLE actual)""", args).fetchall(), [])
            plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, args).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            nodes, scans = [plan], set()
            for node in nodes:
                nodes.extend(node.get("Plans", []))
                if "Relation Name" in node and node["Actual Loops"]:
                    scans.add(node["Relation Name"])
                    self.assertLess((node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"], 50)
            self.assertEqual(scans, {"match_events_s2026", "shots_s2026"})
            for player, minute in [(self.player["a1"], 47), (self.player["h1"], 48), (None, 47)]:
                self.db.execute("UPDATE core.shots SET player_id=%s, minute=%s WHERE season_id=2026 AND match_id=%s",
                                (player, minute, mid))
                self.assertEqual(mr._preview_shots(self.db, 2026, [mid], {}), 0)
        held = self.state(mid)
        plan = mr.settle_match_reports(self.db, dry_run=True)
        self.assertEqual((self.state(mid), plan["matches"], plan["events"], plan["shots"]), (held, 0, 0, 1), plan)
        self.assertEqual({**mr.settle_match_reports(self.db), "dry_run": True}, plan)
        self.assertEqual(self.shots(mid)[1][1], "second_half")
        held = self.state(mid)
        self.assertEqual(mr.settle_match_reports(self.db)["shots"], 0)
        self.assertEqual(self.state(mid), held)

    def test_changed_fixture_lists_are_deferred_before_any_games_are_written(self):
        """PN-179. Both provider list shapes fail the queue unit, not the whole reader."""
        game = listed("4646290", self.DAY)
        days = ({}, None, {"games": None}, {"games": {}}, {"games": [None]})
        cases = [("FR1:2026", {"fixtures": [{"games": [game]}, day]}) for day in days]
        cases.append((f"{HOME}:2026", {"games": [game, None]}))
        for key, data in cases:
            with self.subTest(data=data), self.db.transaction(force_rollback=True):
                self.db.execute("""INSERT INTO ops.transfermarkt_reads(kind,provider_key,priority,next_due_at)
                                   VALUES ('fixtures',%s,2,now())""", (key,))

                def provider(path, params=()):
                    return 200, {}, json.dumps({"success": True, "data": data}).encode()

                reader = tm.Reader(self.db, provider, interval=0, jitter=0, sleep=lambda _: None)
                self.assertEqual(reader.read("fixtures", [(key, 2)]), "schema")
                self.assertEqual(self.db.execute("""SELECT error_code, attempts, next_due_at > now() FROM ops.transfermarkt_reads
                                                    WHERE kind='fixtures' AND provider_key=%s""", (key,)).fetchone(),
                                 ("SCHEMA_CHANGED", 1, True))
                self.assertEqual(self.db.execute("SELECT count(*) FROM ops.provider_games").fetchone(), (0,))

    def test_an_answer_of_another_form_writes_nothing(self):
        """PN-179."""
        self.match("om", score=(1, 0))
        self.sync(events=self.EVENTS)
        broken = self.provider()
        broken.games["4646290"].pop("actions")
        self.read(broken)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.match_reports").fetchone()[0], 0)
        self.assertEqual(self.db.execute("SELECT error_code FROM ops.transfermarkt_reads WHERE kind = 'report'").fetchone()[0], "SCHEMA_CHANGED")
        broken.lists["FR1:2026"][0].pop("homeClub")
        with self.assertRaises(ValueError):
            mr.parse_games({"fixtures": [{"games": broken.lists["FR1:2026"]}]})

    def test_a_shoot_out_keeps_its_kicks_apart(self):
        """PN-174: 1-1, then 4-3 on penalties; the provider's total counts the kicks."""
        kicks = [("in", True, 90, 30)] * 4 + [("in", False, 90, 30)] * 3 + [("out", False, 90, 30)] * 2
        read = mr.parse_report(report("5", [("goal", True, 12, 0), ("goal", False, 30, 0), *kicks], (5, 4), 120, "after_shootout"))
        self.assertEqual((read.score, read.minutes, read.shoot_out, sum(a.kind == "kick" for a in read.actions)), ((1, 1), 120, True, 9))


del OptaFilesCase
if __name__ == "__main__":
    unittest.main()
