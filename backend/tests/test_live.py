"""Live (vega/live): a recorded feed through the ingestor, its store and broadcast, and
the hand-over to core with the discrepancies (doc "Live")."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vega.live import handoff
from vega.live.adapters import ReplayAdapter, snapshot
from vega.live.broadcast import AppSyncPublisher, MemoryPublisher
from vega.live.ingestor import Ingestor, main
from vega.live.model import Event, LiveError, TeamStats
from vega.live.store import DynamoStore, MemoryStore
from template_base import fresh

DSN = os.environ.get("VEGA_V2_LIVE_TEST_DSN")
KICKOFF = datetime(2025, 9, 20, 19, 0, tzinfo=timezone.utc)

GOAL1 = {"provider_event_id": "e1", "event_type": "goal", "minute": 9, "side": "home", "player_key": "p_aaaaa1", "player_name": "A. Striker"}
GOAL2 = {"provider_event_id": "e2", "event_type": "goal", "minute": 70, "side": "home", "player_key": "p_aaaaa1", "player_name": "A. Striker"}
CARD = {"provider_event_id": "e3", "event_type": "yellow_card", "minute": 40, "side": "away", "player_name": "B. Back"}
GOAL4 = {"provider_event_id": "e4", "event_type": "goal", "minute": 85, "side": "home", "player_key": "p_aaaaa1", "player_name": "A. Striker"}
GOAL5 = {"provider_event_id": "e5", "event_type": "goal", "minute": 88, "side": "away", "player_name": "C. Forward"}
STATS = lambda h, a: [{"side": "home", "values": {"possession_pct": 52, "total_shots": h}}, {"side": "away", "values": {"possession_pct": 48, "total_shots": a}}]
FEED = {
    "provider": "pitchapi",  # the replay feed carries PitchAPI's player ids
    "fixtures": [{"key": "f1", "kickoff_at": "2025-09-20T19:00:00Z", "home": "Olympique Lyonnais", "away": "Paris Saint-Germain"},
                 {"key": "f2", "kickoff_at": "2025-09-20T19:00:00Z", "home": "Nobody FC", "away": "Elsewhere"}],
    "snapshots": {"f1": [
        {"status": "scheduled"},
        {"status": "in_play", "minute": 12, "period": "first_half", "home_score": 1, "away_score": 0, "events": [GOAL1], "stats": STATS(3, 1)},
        {"status": "in_play", "minute": 75, "period": "second_half", "home_score": 2, "away_score": 0, "events": [GOAL1, GOAL2, CARD], "stats": STATS(9, 4)},
        # VAR cancels the second goal: the same event, a new revision.
        {"status": "in_play", "minute": 80, "period": "second_half", "home_score": 1, "away_score": 0,
         "events": [GOAL1, dict(GOAL2, is_cancelled=True), CARD], "stats": STATS(9, 4)},
        {"status": "finished", "minute": 90, "minute_added": 4, "period": "second_half", "home_score": 2, "away_score": 1,
         "events": [GOAL1, dict(GOAL2, is_cancelled=True), CARD, GOAL4, GOAL5], "stats": STATS(14, 9)},
    ]},
}


class PureTest(unittest.TestCase):
    def test_replay_file_keeps_penalties_suspension_and_abandonment_details(self):
        from tempfile import TemporaryDirectory

        frames = [
            {"status": "in_play", "period": "penalties", "home_penalty_score": 3, "away_penalty_score": 2},
            {"status": "in_play", "is_suspended": True},
            {"status": "abandoned", "status_reason": "awarded"},
            {"status": "scheduled"},
        ]
        with TemporaryDirectory() as work:
            path = Path(work) / "feed.json"
            path.write_text(json.dumps({**FEED, "snapshots": {"f1": frames}}))
            replay = ReplayAdapter(path)
        fixture = replay.fixtures(KICKOFF, KICKOFF)[0]
        for frame in frames:
            with self.subTest(frame=frame):
                item = replay.poll(fixture)
                self.assertEqual((item.home_penalty_score, item.away_penalty_score, item.is_suspended, item.status_reason),
                                 (frame.get("home_penalty_score"), frame.get("away_penalty_score"),
                                  frame.get("is_suspended", False), frame.get("status_reason")))
        with self.assertRaises(LiveError):
            snapshot({"status": "in_play", "is_suspended": "false"})

    def test_a_store_error_never_replays_a_write_with_weaker_conditions(self):
        for action in ("match", "ingestor", "watermarks"):
            with self.subTest(action=action):
                calls = []

                def write(*args, **conditions):
                    calls.append(conditions)
                    if len(calls) == 1:
                        raise TypeError("inside write")
                    return True

                store = SimpleNamespace(lease=write, touch_watermarks=write)
                worker = Ingestor(None, None, store, None, clock=lambda: KICKOFF, owner="live")
                state = {"match": "10", "revision": 8, "lease_owner": "live"}
                with self.assertRaisesRegex(TypeError, "inside write"):
                    if action == "match":
                        worker._lease_match("10")
                    elif action == "ingestor":
                        worker._renew_ingestor_lease()
                    else:
                        worker._persist_watermarks(state, {"last_fetched_at": KICKOFF}, KICKOFF)
                self.assertEqual(len(calls), 1)
                if action == "watermarks":
                    self.assertEqual(calls[0], {"prev_revision": 8, "prev_last_fetched_at": None,
                                                "owner": "live", "now": KICKOFF.timestamp()})
                    self.assertNotIn("last_fetched_at", state)
                else:
                    self.assertTrue(calls[0]["retry_conflict"])

    def test_store_options_follow_the_declared_contract(self):
        calls = []

        def touch(match, fields, *, owner, now, prev_revision):
            calls.append((owner, now, prev_revision))
            return True

        store = SimpleNamespace(lease=lambda match, owner, until, now: True, touch_watermarks=touch)
        worker = Ingestor(None, None, store, None, clock=lambda: KICKOFF, owner="live")
        self.assertTrue(worker._lease_match("10"))
        state = {"match": "10", "revision": 8, "lease_owner": "live"}
        self.assertTrue(worker._persist_watermarks(state, {"last_fetched_at": KICKOFF}, KICKOFF))
        self.assertEqual(calls, [("live", KICKOFF.timestamp(), 8)])

    def test_a_partial_comparison_cannot_close_a_scorer_discrepancy(self):
        state = dict(home_score=1, away_score=0, status="finished")
        core = dict(score=(1, 0), events=True, status="finished", goals=[(4, 11, 7)])
        goal = dict(event_type="goal", minute=11, player_id="p_old")
        names = {("player", 7): "p_final"}
        kicks = dict(core, penalty_score=(5, 4), goals=[(4, 11, 7), (4, 121, 7)])
        audit = None
        for n, (view, players) in enumerate(((core, names), (None, {}), (kicks, {}), (core, {}), (core, names))):
            comparison = handoff.evaluate_comparison(state, [goal], view, players)
            audit = handoff.merge_audit_history(audit, comparison, check_key=str(n), now_iso=str(n))
            self.assertIn("goal:1:scorer", audit["active_mismatches"])
            self.assertEqual(len(audit["mismatch_history"]), 1)
        comparison = handoff.evaluate_comparison(state, [dict(goal, player_id="p_final")], core, names)
        audit = handoff.merge_audit_history(audit, comparison, check_key="6", now_iso="6")
        self.assertEqual(audit["active_mismatches"], {})
        self.assertEqual([x["status"] for x in audit["mismatch_history"]], ["detected", "resolved"])

    def _live_frames(self, explicit, frames):
        from vega.live.model import Snapshot

        state = dict(match="m_game", provider="pitchapi", provider_match="m_game", match_id=20, revision=0, generation=1,
                     status="scheduled", expires_at=int(KICKOFF.timestamp() + 10000), home_team="t_home", away_team="t_away",
                     next_seq=1, kickoff_at=KICKOFF.isoformat())
        store = MemoryStore()
        store.put_state(state)
        adapter = SimpleNamespace(name="pitchapi", provider="pitchapi", explicit_cancellations=explicit)
        worker = Ingestor(None, adapter, store, MemoryPublisher(), clock=lambda: now, owner="live", log=lambda _: None)
        for key in ("p_home", "p_away", "p_changed"):
            worker._player_cache[("pitchapi", key)] = (key, KICKOFF.timestamp() + 900)
        for i, frame in enumerate(frames, 1):
            now = KICKOFF + timedelta(seconds=15 * i)
            snap = Snapshot(status="in_play", home_score=1, away_score=1, fetched_at=now, **frame)
            worker._apply_snapshot(state, snap, now)
            yield store.get_state(state["match"]), store.events(state["match"])

    def test_partial_player_data_does_not_replace_a_confirmed_identifier(self):
        from dataclasses import replace
        home = Event("g1", "goal", 25, "home", period="first_half", player_key="p_home", player_name="A. Striker")
        away = Event("g2", "goal", 22, "away", period="first_half", player_key="p_away", player_name="X. Fwd")
        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                frames = [dict(minute=25, period="first_half", events=(goal, away)) for goal in
                          (home, replace(home, player_key=None), replace(home, player_key="p_changed"))]
                ids = [next(e["player_id"] for e in events if e["team_id"] == "t_home" and not e.get("removed"))
                       for _, events in self._live_frames(explicit, frames)]
                self.assertEqual(ids, ["p_home", "p_home", "p_changed"])

    def test_cancelling_the_only_scored_kick_resets_only_a_derived_tally(self):
        from dataclasses import replace
        regular = (Event("g1", "goal", 25, "home", period="first_half"),
                   Event("g2", "goal", 22, "away", period="first_half"))
        kick = Event("k1", "penalty_goal", 120, "home", period="penalties")
        first = dict(minute=120, period="penalties", events=(*regular, kick))
        cancelled = dict(first, events=(*regular, replace(kick, is_cancelled=True)))
        for supplied in (False, True):
            with self.subTest(supplied=supplied):
                start = dict(first, home_penalty_score=1, away_penalty_score=0) if supplied else first
                scores = [(s.get("home_penalty_score"), s.get("away_penalty_score"))
                          for s, _ in self._live_frames(True, [start, cancelled, cancelled])]
                self.assertEqual(scores, [(1, 0), (int(supplied), 0), (int(supplied), 0)])

    def test_typed_values(self):
        with self.assertRaises(LiveError):
            Event(provider_event_id="x", event_type="tackle", minute=3, side="home")
        with self.assertRaises(LiveError):
            TeamStats(side="home", values={"xg_chain": 1})
        with self.assertRaises(LiveError):
            snapshot({"status": "in_play", "events": [GOAL1, dict(GOAL1, minute=10)]})  # one id, one event

    def test_expiry_and_discrepancies(self):
        complete = KICKOFF + timedelta(hours=3)
        self.assertEqual(handoff.expiry(KICKOFF), KICKOFF + timedelta(hours=72))
        self.assertEqual(handoff.expiry(KICKOFF, complete), complete + timedelta(hours=24))
        self.assertEqual(handoff.expiry(KICKOFF, KICKOFF + timedelta(hours=60)), KICKOFF + timedelta(hours=72))
        view = {"score": (2, 0), "events": True, "stats": False, "goals": [(1, 9, 7), (1, 70, 7)]}
        state = {"home_score": 2, "away_score": 1}
        events = [{"event_type": "goal", "team_id": "t_a", "player_id": "p_x"}, {"event_type": "yellow_card"},
                  {"event_type": "goal", "team_id": "t_a", "player_id": "p_x", "is_cancelled": True},  # not counted
                  {"event_type": "goal", "team_id": "t_a", "player_id": "p_x"}, {"event_type": "goal", "team_id": "t_b"}]
        self.assertEqual(handoff.evaluate_comparison(state, events, view)["discrepancies"], [("score", "2-1", "2-0"), ("goals", "3", "2")])
        self.assertEqual(handoff.families(view), ["score", "events"])

    def test_appsync_publish_is_signed(self):
        from botocore.credentials import Credentials

        class Session:
            def get_credentials(self):
                return Credentials("AKIDEXAMPLE", "secret", "token")

        sent = []

        class Pool:
            def request(self, method, url, body, headers, **_):
                sent.append((method, url, headers, body))
                return SimpleNamespace(status=200, data=b'{"failed":[]}')

            def clear(self):
                pass

        publisher = AppSyncPublisher("abc.appsync-api.us-east-2.amazonaws.com", "us-east-2", session=Session())
        publisher._pool = Pool()
        self.addCleanup(publisher.close)
        publisher.publish("m_aaaaaa", [{"type": "state", "n": i} for i in range(7)])
        self.assertTrue(publisher.flush(timeout=5))
        self.assertEqual(len(sent), 2)  # at most 5 events per request
        method, url, headers, body = sent[0]
        self.assertEqual((method, url), ("POST", "https://abc.appsync-api.us-east-2.amazonaws.com/event"))
        headers = {k.lower(): v for k, v in headers.items()}
        self.assertTrue(headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/"))
        self.assertIn("/us-east-2/appsync/aws4_request", headers["authorization"])
        body = json.loads(body)
        self.assertEqual(body["channel"], "/live/match/m-aaaaaa")
        self.assertEqual([json.loads(e)["n"] for e in body["events"]], [0, 1, 2, 3, 4])

    def test_dynamo_store_types(self):
        import boto3
        from botocore.stub import Stubber

        client = boto3.client("dynamodb", region_name="us-east-2", aws_access_key_id="x", aws_secret_access_key="y")
        store = DynamoStore({"state": "s", "events": "e", "stats": "t"}, client=client)
        with Stubber(client) as stub:
            # One revision in one transaction: the statistics first, the state last.
            stub.add_response("transact_write_items", {}, {"TransactItems": [
                {"Put": {"TableName": "t", "Item": {"match": {"S": "m_aaaaaa"}, "team_id": {"S": "t_aaaaaa"},
                                                   "possession_pct": {"N": "55.5"}, "revision": {"N": "2"}, "expires_at": {"N": "10"}}}},
                {"Put": {"TableName": "s", "Item": {"match": {"S": "m_aaaaaa"}, "revision": {"N": "2"}}}},
            ]})
            store.write_round({"match": "m_aaaaaa", "revision": 2}, [],
                              [{"match": "m_aaaaaa", "team_id": "t_aaaaaa", "possession_pct": 55.5, "total_shots": None, "revision": 2, "expires_at": 10}])
            stub.add_response("get_item", {"Item": {"match": {"S": "m_aaaaaa"}, "minute": {"N": "12"}, "core_families": {"L": [{"S": "score"}]}}},
                              {"TableName": "s", "Key": {"match": {"S": "m_aaaaaa"}}, "ConsistentRead": True})
            self.assertEqual(store.get_state("m_aaaaaa"), {"match": "m_aaaaaa", "minute": 12, "core_families": ["score"]})
            # The lease is a conditional write: held by another, it is refused.
            stub.add_client_error("update_item", service_error_code="ConditionalCheckFailedException")
            self.assertFalse(store.lease("m_aaaaaa", "me", 200, 100))

    def test_no_provider_no_feed(self):
        self.assertEqual(main(["--once"], env={}), 2)


@unittest.skipUnless(DSN, "requires VEGA_V2_LIVE_TEST_DSN")
class IngestorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from vega.store import Store

        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or not (
            target.path == "/vega_v2_live_test"
            or target.path.startswith("/vega_v2_ta_")
            or target.path.startswith("/vega_v2_td_")
        ):
            raise RuntimeError("dedicated local live DB required")
        cls.db = fresh(DSN)
        x = cls.db.execute
        with cls.db.transaction():
            Store(cls.db).season("2025/2026")
        x("INSERT INTO core.competitions(id, name) VALUES (1, 'Ligue 1')")
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label) VALUES (1, 1, 2025, '2025/2026')")
        x("INSERT INTO core.teams(id, name) VALUES (1, 'Olympique Lyonnais'), (2, 'Paris Saint-Germain')")
        x("INSERT INTO core.players(id, name) VALUES (7, 'A. Striker')")
        x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, match_date, kickoff_at)
             VALUES (10, 1, 2025, 'pitchapi', 'not_started', 1, 2, '2025-09-20', '2025-09-20T19:00:00Z')""")
        x("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES
             ('team','pitchapi','t_lyon01',1), ('team','pitchapi','t_psg001',2), ('player','pitchapi','p_aaaaa1',7), ('match','pitchapi','m_live01',10)""")
        x("INSERT INTO core.match_coverage(season_id, match_id) VALUES (2025, 10)")
        # The same fixture as a cup source wrote it: another row, never the one a feed is linked to.
        x("INSERT INTO core.competitions(id, name) VALUES (2, 'Coupe')")
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label, cup_key) VALUES (2, 2, 2025, '2025/2026', 'open-cups:coupe:2025')")
        x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, match_date, kickoff_at)
             VALUES (11, 2, 2025, 'openfootball', 'not_started', 1, 2, '2025-09-20', '2025-09-20T19:00:00Z')""")

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE")
        cls.db.close()

    def test_retired_keys_still_resolve_players_and_webhook_notifications(self):
        from vega.live import link
        from vega.webhooks import resolve_match_id

        with self.db.transaction(force_rollback=True):
            self.db.execute("""INSERT INTO core.players(id, name, merged_into)
                               VALUES (8, 'A. Striker alias', 7), (9, 'No public key', NULL)""")
            self.db.execute("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                               VALUES ('player','pitchapi','p_alias1',8,false), ('player','pitchapi','p_old009',9,false),
                                      ('match','pitchapi','m_old010',10,false)""")
            keys = ["p_alias1", "p_old009", "p_aaaaa1", "p_alias1", "p_absent"]
            players = link.players_by_keys(self.db, "pitchapi", keys)
            self.assertEqual(players, {"p_alias1": "p_aaaaa1", "p_old009": "p_v0000009", "p_aaaaa1": "p_aaaaa1"})
            self.assertEqual(next(iter(players)), "p_aaaaa1")
            self.assertEqual(resolve_match_id(self.db, "m_old010"), 10)

    def test_skipped_events_preserve_the_scorer_until_the_identity_agrees(self):
        execute = self.db.execute
        state = dict(home_score=1, away_score=0, status="finished")
        core = dict(score=(1, 0), events=True, status="finished", goals=[(4, 11, 7)])
        goal = dict(event_type="goal", minute=11, player_id="p_old")
        names = {("player", 7): "p_final"}

        def compare(view, live, players):
            comparison = handoff.evaluate_comparison(state, [live], view, players)
            return handoff._apply_discrepancies_tx(self.db, 11, "pitchapi", comparison, KICKOFF)

        compare(dict(core, score=(2, 0)), goal, names)
        self.assertEqual(compare(dict(core, events=False), goal, names), [("score", "1-0", "2-0")])
        self.assertEqual(compare(core, goal, {}), [])
        self.assertEqual(execute("SELECT field FROM ops.live_discrepancies WHERE match_id=11").fetchall(),
                         [("goal:1:scorer",)])
        self.assertEqual(compare(core, dict(goal, player_id="p_final"), names), [("goal:1:scorer", "p_old", "p_final")])
        self.assertEqual(execute("SELECT field FROM ops.live_discrepancies WHERE match_id=11").fetchall(), [])

    def test_feed_then_hand_over_to_core(self):
        x = self.db.execute
        store, publisher, lines = MemoryStore(), MemoryPublisher(), []
        now = {"t": KICKOFF - timedelta(minutes=20)}
        ingestor = Ingestor(self.db, ReplayAdapter(FEED), store, publisher, clock=lambda: now["t"], log=lines.append, owner="first")

        def at(minutes, who=None):
            now["t"] = KICKOFF + timedelta(minutes=minutes)
            return (who or ingestor).step()

        # 20 minutes before kick-off: linked by date and team names (the other fixture is
        # not), and polled once: still scheduled, nothing to broadcast.
        self.assertTrue(ingestor.step())
        state = store.get_state("m_live01")
        self.assertEqual((state["match_id"], state["status"], state["home_team"], state["away_team"], state["revision"]),
                         (10, "scheduled", "t_lyon01", "t_psg001", 0))
        self.assertEqual(state["expires_at"], int((KICKOFF + timedelta(hours=72)).timestamp()))
        self.assertIn("live provider=replay fixture=f2 outcome=unlinked", lines)
        self.assertEqual(publisher.sent, [])
        # A second ingestor started meanwhile stops at once: one feed per match.
        second = Ingestor(self.db, ReplayAdapter(FEED), store, MemoryPublisher(), clock=lambda: now["t"], log=lines.append, owner="second")
        self.assertFalse(second.step())  # the first one's lease is still running
        at(12)  # revision 1: a goal, the score, the team statistics, in one message
        channel, [message] = publisher.sent[-1]
        self.assertEqual((channel, message["match"], message["revision"]), ("/live/match/m-live01", "m_live01", 1))
        self.assertEqual(message["state"]["home_score"], 1)
        self.assertEqual([e["seq"] for e in message["events"]], [1])
        self.assertEqual(message["events"][0]["player_id"], "p_aaaaa1")  # the core player, through core.provider_ids
        self.assertEqual(message["events"][0]["team_id"], "t_lyon01")
        self.assertEqual(sorted(s["team_id"] for s in message["stats"]), ["t_lyon01", "t_psg001"])
        at(75)  # revision 2: a goal and a card (public broadcast allowlist: never leaks provider_event_id)
        rev2_events = publisher.sent[-1][1][0]["events"]
        self.assertEqual([(e["seq"], e["event_type"], e["minute"]) for e in rev2_events], [(2, "goal", 70), (3, "yellow_card", 40)])
        self.assertTrue(all("provider_event_id" not in e for e in rev2_events))
        self.assertEqual([e["provider_event_id"] for e in store.events("m_live01") if e["seq"] in (2, 3)], ["e2", "e3"])
        at(80)  # revision 3: VAR cancels e2 — the same event (seq 2), not a new one
        message = publisher.sent[-1][1][0]
        self.assertEqual((message["revision"], [(e["seq"], e["is_cancelled"]) for e in message["events"]]), (3, [(2, True)]))
        self.assertEqual(len(store.events("m_live01")), 3)
        # The ingestor stops (crash): its lease expires and the next one takes the match
        # back at its last written revision.
        second.adapter.played["f1"] = 4
        self.assertTrue(at(83, second))
        message = second.publisher.sent[-1][1][0]
        self.assertEqual(message["revision"], 4)  # the whistle: a provisional result
        state = store.get_state("m_live01")
        self.assertEqual((state["status"], state["home_score"], state["away_score"], state["revision"]), ("finished", 2, 1, 4))
        self.assertTrue(state["finished_at"])
        self.assertEqual([e["seq"] for e in store.events("m_live01")], [1, 2, 3, 4, 5])
        self.assertEqual({s["team_id"]: s["total_shots"] for s in store.stats("m_live01")}, {"t_lyon01": 14, "t_psg001": 9})
        ingestor = second
        sent = len(ingestor.publisher.sent)
        self.assertTrue(at(90))  # core has nothing yet: nothing moves, still busy
        self.assertEqual(len(ingestor.publisher.sent), sent)
        # PitchAPI's score arrives (2-0: it wins), then its events and statistics.
        x("UPDATE core.matches SET status='finished', home_score=2, away_score=0 WHERE id=10")
        at(130)
        self.assertEqual(ingestor.publisher.sent[-1][1], [{"match": "m_live01", "revision": 5, "families": ["score"]}])
        self.assertEqual(x("SELECT field, live_value, final_value FROM ops.live_discrepancies").fetchall(), [("score", "2-1", "2-0")])
        x("UPDATE core.match_coverage SET events='ok', team_stats='ok' WHERE match_id=10")
        x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, player_id)
             VALUES (2025, 10, 1, 0, 'goal', 9, 7), (2025, 10, 1, 1, 'goal', 85, 7)""")
        self.assertFalse(at(200))  # core complete: nothing left to do, the ingestor may stop
        state = store.get_state("m_live01")
        self.assertEqual(state["core_families"], ["score", "events", "stats"])
        complete = KICKOFF + timedelta(minutes=200)
        self.assertEqual(state["expires_at"], int((complete + timedelta(hours=24)).timestamp()))
        self.assertTrue(all(e["expires_at"] == state["expires_at"] for e in store.events("m_live01")))
        # Three live goals (the cancelled one left out) against two in core.
        self.assertEqual(sorted(x("SELECT field FROM ops.live_discrepancies").fetchall()), [("goals",), ("score",)])
        self.assertEqual(x("SELECT provider, field, matches FROM ops.live_reliability ORDER BY field").fetchall(),
                         [("replay", "goals", 1), ("replay", "score", 1)])


if __name__ == "__main__":
    unittest.main()
