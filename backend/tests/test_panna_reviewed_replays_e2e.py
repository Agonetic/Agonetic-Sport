"""Replay the same Opta events file through nightly ingestion and the repair command."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_panna_reviewed_results_e2e as fixture
from test_panna_halves_e2e import DSN, GOAL, MISS, events_file, shots_file
from vega.panna import ingest


KEY, HOME, AWAY = fixture.BDIN[:3]
GOALS = [(KEY, "goal", 58, 0, HOME, "home-player", None),
         (KEY, "goal", 60, 0, HOME, None, None),
         (KEY, "goal", 107, 0, AWAY, "away-player", None)]
CARD = (KEY, "yellow_card", 68, 0, AWAY, "away-player", None)
ATTEMPTS = [(KEY, 2619252257, 58, 0, HOME, None, GOAL, "OpenPlay", True),
            (KEY, 2619252157, 60, 0, HOME, None, GOAL),
            (KEY, 2619252309, 107, 0, AWAY, "away-player", GOAL)]


@unittest.skipUnless(DSN, "local test database")
class ReviewedReplays(unittest.TestCase):
    game = fixture.ReviewedResults.game
    command = fixture.ReviewedResults.command
    apply = fixture.ReviewedResults.apply
    snapshot = fixture.ReviewedResults.snapshot
    read = fixture.ReviewedResults.read

    def setUp(self):
        fixture.ReviewedResults.setUp(self)
        self.mid, self.home, self.away, self.p1, self.p2 = fixture.ReviewedResults.bdin_events(self)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "opta_events.parquet"

    def review(self):
        self.assertEqual(self.apply(self.command("--dry-run"))["updated"], 1)
        self.assertEqual(self.read(self.mid), (1, 2, 1, 1, 1, 2, None, None))

    def dispute(self, conn):
        conn.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                        VALUES('player','opta','home-player','Disputed','LINK_CONFLICT','ignored')""")

    def shots(self, rows):
        path = shots_file(self.path.with_name("opta_shot_events.parquet"), rows)
        return ingest.load_shot_events(self.db, path)

    def test_a_named_shot_file_cannot_drop_or_reassign_the_winning_attempt(self):
        self.review()
        winner = ATTEMPTS[-1]
        for case, tail in (
            ("missing", []),
            ("key changed", [(KEY, 123, *winner[2:])]),
            ("duplicate", [winner, winner]),
            ("lost finisher", [(*winner[:5], None, GOAL)]),
            ("winner credited to the other team", [(*winner[:4], HOME, *winner[5:])]),
            ("rescored as a miss", [(*winner[:-1], MISS)]),
            ("wrong minute", [(*winner[:2], 90, *winner[3:])]),
            ("second winner", [winner, (KEY, 123, *winner[2:])]),
        ):
            with self.subTest(case=case), self.db.transaction(force_rollback=True):
                self.x("SET LOCAL ROLE vega_collect")
                before = self.snapshot()
                self.shots(ATTEMPTS[:-1] + tail)
                self.assertEqual(self.snapshot(), before)

    def test_reviewed_shots_keep_their_owner_and_their_published_clocks(self):
        self.review()
        for change in (
            "UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='shots' AND match_id=%s",
            "UPDATE core.shots SET second=17 WHERE shot_no=3 AND match_id=%s",
            "UPDATE core.shots SET reported_player_name='Named' WHERE shot_no=2 AND match_id=%s",
        ):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.x(change, (self.mid,))
                before = self.snapshot()
                self.shots(ATTEMPTS)
                self.assertEqual(self.snapshot(), before)

    def test_a_verified_sheet_can_gain_shots_and_stays_stable_on_replay(self):
        self.review()
        attempts = [*ATTEMPTS, (KEY, 4321, 110, 30, AWAY, "away-player", MISS)]
        self.assertEqual(self.shots(attempts), (4, 4))
        self.assertEqual(self.x("""SELECT provider_shot_key,period::text,player_id FROM core.shots
                               WHERE match_id=%s AND minute >= 107 ORDER BY shot_no""", (self.mid,)).fetchall(),
                         [("2619252309", "extra_time", self.p2), ("4321", "extra_time", self.p2)])
        before = self.snapshot()
        self.shots(attempts)
        self.assertEqual(self.snapshot(), before)

    def test_a_replay_cannot_drop_the_deciding_kick_even_with_the_same_number_of_shots(self):
        key, h, a, *_ = fixture.BRISTOL
        mid, _, home, away = self.game(fixture.BRISTOL)
        self.assertEqual(self.apply(self.command("--dry-run"))["updated"], 2)
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES(%s,'shots','opta')", (mid,))
        self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,provider_shot_key,minute,
                  period,outcome,situation) VALUES(2021,%s,%s,1,'92',126,'penalties','goal','penalty')""", (mid, home))
        before = self.snapshot()
        self.shots([(key, 91, 125, 0, a, None, MISS, "Penalty")])
        self.assertEqual(self.snapshot(), before)

    def test_unrelated_matches_in_the_same_file_can_still_take_corrections(self):
        self.review()
        key, h, a, *_ = fixture.BRISTOL
        mid, _, home, away = self.game(fixture.BRISTOL)
        self.assertEqual(self.shots([*ATTEMPTS[:2], (key, 91, 44, 0, a, None, MISS)]), (3, 1))
        self.assertEqual(self.x("SELECT match_id,count(*) FROM core.shots GROUP BY match_id ORDER BY match_id").fetchall(),
                         [(self.mid, 3), (mid, 1)])

    def untouched(self, rows):
        path = events_file(self.path, rows)
        for reader in (ingest.load_events, ingest.repair_opta_events):
            with self.subTest(reader=reader.__name__), self.db.transaction(force_rollback=True):
                self.x("SET LOCAL ROLE vega_collect")
                before = self.snapshot()
                if reader == ingest.repair_opta_events:
                    self.assertEqual(reader(self.db, path, dry_run=True)["matches_needing_repair"], 0)
                    self.assertEqual(reader(self.db, path)["matches_repaired"], 0)
                else:
                    self.assertEqual(reader(self.db, path), (len(rows), 0))
                self.assertEqual(self.snapshot(), before)

    def test_a_partial_replay_cannot_remove_or_replace_the_winner(self):
        self.review()
        for rows in ([CARD], [*GOALS[:2], CARD], [*GOALS[:2], GOALS[1]], [*GOALS, GOALS[2]],
                     [*GOALS[:2], (KEY, "goal", 107, 0, AWAY, None, None)],
                     [*GOALS[:2], (KEY, "goal", 107, 0, AWAY, "home-player", None)]):
            with self.subTest(rows=rows):
                self.untouched(rows)

    def test_a_dispute_keeps_the_goal_on_its_previous_side(self):
        self.dispute(self.db)
        self.review()
        self.assertEqual(self.x("""SELECT team_id,is_own_goal FROM core.match_events
                               WHERE match_id=%s AND seq=1""", (self.mid,)).fetchone(), (self.home, False))
        self.untouched(GOALS)

    def test_the_score_alone_cannot_transfer_an_own_goal_from_foreign_shots(self):
        self.x("UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='shots' AND match_id=%s", (self.mid,))
        self.review()
        self.untouched(GOALS)

    def test_a_result_does_not_authorise_taking_another_providers_events(self):
        self.review()
        self.x("UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='events' AND match_id=%s", (self.mid,))
        self.untouched([*GOALS, CARD])

    def test_a_changed_fixture_is_not_frozen_by_the_previous_review(self):
        self.review()
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (self.mid,))
        path = events_file(self.path, [(KEY, "yellow_card", 68, 0, HOME, "home-player", None)])
        self.assertEqual(ingest.load_events(self.db, path), (1, 1))
        self.assertEqual(self.x("SELECT event_type::text FROM core.match_events WHERE match_id=%s",
                                (self.mid,)).fetchall(), [("yellow_card",)])

    def test_a_replay_cannot_erase_a_period_when_the_time_on_the_clock_is_ambiguous(self):
        self.review()
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,player_id)
                  VALUES (2023,%s,4,%s,'yellow_card',94,'second_half',%s)""", (self.mid, self.away, self.p2))
        self.untouched([*GOALS, (*CARD[:2], 94, *CARD[3:])])

    def test_a_complete_replay_can_fill_a_gap_and_add_a_card(self):
        self.review()
        self.x("DELETE FROM core.match_events WHERE match_id=%s AND seq=3", (self.mid,))
        path = events_file(self.path, [*GOALS, CARD])
        for reader in (ingest.load_events, ingest.repair_opta_events):
            with self.subTest(reader=reader.__name__), self.db.transaction(force_rollback=True):
                self.x("SET LOCAL ROLE vega_collect")
                reader(self.db, path)
                self.assertEqual(self.x("""SELECT team_id,player_id,event_type::text,period::text,is_own_goal
                                        FROM core.match_events WHERE match_id=%s ORDER BY seq""", (self.mid,)).fetchall(),
                                 [(self.away, self.p1, "goal", "second_half", True),
                                  (self.home, None, "goal", "second_half", False),
                                  (self.away, self.p2, "yellow_card", "second_half", False),
                                  (self.away, self.p2, "goal", "extra_time", False)])
                before = self.snapshot()
                reader(self.db, path)
                self.assertEqual(self.snapshot(), before)

    def test_a_complete_goal_list_cannot_discard_a_card_or_its_known_player(self):
        self.review()
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,player_id)
                  VALUES (2023,%s,4,%s,'yellow_card',68,'second_half',%s)""", (self.mid,self.away,self.p2))
        self.untouched(GOALS)
        self.untouched([*GOALS, (*CARD[:5], None, None)])

    def test_a_reviewed_result_does_not_authorise_another_actor_using_an_old_key(self):
        self.review()
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES('player','opta','old-key',%s,false)""", (self.p1,))
        self.untouched([GOALS[0], (*GOALS[1][:5], "old-key", None), GOALS[2]])

    def test_check_new_actor_again_after_the_repair_lock(self):
        import psycopg

        self.review()
        path = events_file(self.path, [GOALS[0], (*GOALS[1][:5], "home-player", None), GOALS[2]])
        self.assertEqual(ingest.repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 1)
        before = self.snapshot()
        original = ingest.facts_of
        contested = []

        def intercept(conn, mids, *, lock=False):
            if lock and not contested:
                with psycopg.connect(DSN, autocommit=True) as reviewer:
                    self.dispute(reviewer)
                contested.append(self.p1)
            return original(conn, mids, lock=lock)

        with patch.object(ingest, "facts_of", intercept):
            repair = ingest.repair_opta_events(self.db, path)
        self.assertEqual(contested, [self.p1])
        self.assertEqual(repair["matches_repaired"], 0)
        self.assertEqual(self.snapshot(), before)
