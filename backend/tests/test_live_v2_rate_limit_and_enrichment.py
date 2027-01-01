"""Failing-first tests for Live v2 Pro 600-RPM scheduler, enrichment & IAM (GH #391 / VI-205, PL-64..PL-71).

Written strictly BEFORE implementation per AGENTS.md testing discipline.
"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
KICKOFF = datetime(2026, 12, 5, 19, 0, 0, tzinfo=timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _snap_payload(mid, *, fetched_at, clock=None, events=None, stats=None):
    return {
        "match_id": mid,
        "status": "started",
        "live": True,
        "stale": False,
        "score_home": 1,
        "score_away": 0,
        "home_team": {"id": "t_lyon01", "name": "Home"},
        "away_team": {"id": "t_psg001", "name": "Away"},
        "clock": clock if clock is not None else {"minute": 25, "period": "1H"},
        "events": events if events is not None else [],
        "stats": stats if stats is not None else [],
        "fetched_at": _iso(fetched_at),
        "age_seconds": 1,
    }


def _state(
    mid,
    *,
    status="in_play",
    kickoff=KICKOFF,
    minute=25,
    period="first_half",
    home_score=1,
    away_score=0,
    comp_tier=None,
    comp_kind="league",
    comp_country="ENG",
    comp_key="l_4WFCIZ",
    last_polled_at=None,
    detail_viewed_at=None,
    last_major_event_at=None,
    half_time_since=None,
    core_status="in_play",
):
    doc = {
        "match": mid,
        "match_id": abs(hash(mid)) % 100000 + 1,
        "provider": "pitchapi",
        "provider_match": mid,
        "home_name": "Home",
        "away_name": "Away",
        "home_team": "t_lyon01",
        "away_team": "t_psg001",
        "kickoff_at": _iso(kickoff),
        "status": status,
        "core_status": core_status,
        "minute": minute,
        "period": period,
        "home_score": home_score,
        "away_score": away_score,
        "revision": 1,
        "generation": 1,
        "next_seq": 1,
        "core_families": [],
        "competition_tier": comp_tier,
        "competition_kind": comp_kind,
        "competition_country": comp_country,
        "competition_key": comp_key,
        "expires_at": int((kickoff + timedelta(hours=72)).timestamp()),
    }
    if last_polled_at is not None:
        doc["last_polled_at"] = _iso(last_polled_at)
    if detail_viewed_at is not None:
        doc["detail_viewed_at"] = detail_viewed_at
    if last_major_event_at is not None:
        doc["last_major_event_at"] = _iso(last_major_event_at)
    if half_time_since is not None:
        doc["half_time_since"] = _iso(half_time_since)
    return doc


def _workload(now, *, hot, warm, cold, prefix="", last_polled_at=None):
    def match(lane, index, **options):
        width = 3 if prefix else 4
        return _state(f"m_{prefix}{lane}{index:0{width}d}", last_polled_at=last_polled_at, **options)

    return (
        [match("h", i, comp_tier=1, detail_viewed_at=now.timestamp()) for i in range(hot)]
        + [match("w", i, comp_tier=1, comp_country="ESP", comp_key="l_0ErfuF") for i in range(warm)]
        + [match("c", i, comp_tier=2, comp_country="POL", comp_key="l_pol2") for i in ((1,) if cold == 1 else range(cold))]
    )


class LiveV2SchedulerAndEnrichmentTests(unittest.TestCase):
    def _adapter(self, clock, *, store=None, client=None, poll_interval=10, max_rpm=450, daily_budget=0):
        from vega.live.pitchapi_adapter import PitchApiLiveAdapter
        from vega.live.store import MemoryStore

        adapter = PitchApiLiveAdapter(
            client=client if client is not None else object(),
            store=store if store is not None else MemoryStore(),
            clock=clock, poll_interval=poll_interval, max_rpm=max_rpm, daily_budget=daily_budget,
            log=lambda _: None,
        )
        self.addCleanup(adapter.close)
        return adapter

    def _tracked(self, state, now, owner):
        from vega.live.broadcast import MemoryPublisher
        from vega.live.ingestor import Ingestor
        from vega.live.store import MemoryStore

        store, pub = MemoryStore(), MemoryPublisher()
        store.put_state(state)
        ad = self._adapter(lambda: now, store=store, poll_interval=None, max_rpm=None, daily_budget=None)
        ing = Ingestor(None, ad, store, pub, clock=lambda: now, log=lambda _: None, owner=owner)
        ing._renew_ingestor_lease(initial=True)
        ing._lease_match(state["match"], now)
        return store, ing, pub

    def test_PL64_two_lane_cadence_instant_view_wakeup_and_100_match_demand(self):
        from vega.live.store import MemoryStore

        now = KICKOFF + timedelta(minutes=25)
        store = MemoryStore()
        # Sentinel view#<match> must be excluded from store.states() and surfaced by store.detail_views(now).
        store.put_state(_state("m_hot001", comp_tier=2, comp_country="POL", comp_key="l_cold01"))
        store.touch_detail_view("m_hot001", now=now.timestamp())
        self.assertEqual([s["match"] for s in store.states()], ["m_hot001"], "view# sentinel must not appear in store.states()")
        views = store.detail_views(now=now.timestamp())
        self.assertIn("m_hot001", views)
        self.assertEqual(store.detail_views(now=now.timestamp() + 121), {}, "expired view# sentinel must drop out")

        ad = self._adapter(lambda: now, store=store)
        # Unwatched Big-5 / Tier-1 -> SCORE-WARM (35 s).
        st_warm = _state("m_wrm001", comp_tier=1, comp_country="ENG", comp_key="l_4WFCIZ")
        self.assertEqual(ad._cadence_seconds(st_warm, now, active_in_play=1, probe_overhead=0), 35.0)
        # Unwatched lower-tier (Ligue 2 / tier 2 non-top) -> SCORE-COLD (75 s).
        st_cold = _state("m_cld001", comp_tier=2, comp_country="FRA", comp_key="l_ligue2")
        self.assertEqual(ad._cadence_seconds(st_cold, now, active_in_play=1, probe_overhead=0), 75.0)
        # Instant wake-up: stamping fresh detail_viewed_at (<90 s) promotes COLD -> DETAIL-HOT (base_poll_interval = 10 s)!
        st_cold_hot = {**st_cold, "detail_viewed_at": now.timestamp() - 10}
        self.assertEqual(ad._cadence_seconds(st_cold_hot, now, active_in_play=1, probe_overhead=0), 10.0)
        # Stale detail_viewed_at (>90 s) cools back down to SCORE-COLD (75 s).
        st_cold_stale = {**st_cold, "detail_viewed_at": now.timestamp() - 95}
        self.assertEqual(ad._cadence_seconds(st_cold_stale, now, active_in_play=1, probe_overhead=0), 75.0)

        # 100-match Saturday stress check (8 HOT, 24 WARM, 68 COLD on REST) stays well below 450 RPM!
        states_100 = _workload(now, hot=8, warm=24, cold=68)
        prof = ad.workload_profile(states_100, now)
        self.assertLess(prof["projected_rpm"], 200.0, f"100-match two-lane demand must be well under 450 RPM: {prof}")
        self.assertEqual(prof["hot_in_play"], 8)
        self.assertEqual(prof["warm_in_play"], 24)
        self.assertEqual(prof["cold_in_play"], 68)

    def test_PL65_halftime_sse_slot_surfing_reclaim_and_rest_deadzone_curve(self):
        from vega.live.model import Fixture
        from vega.live.stream import StreamSlot

        base = KICKOFF + timedelta(minutes=47)
        ad = self._adapter(lambda: base)
        # REST HT dead-zone curve: 0..12m -> 120s (90s HOT), 12..18m -> 20s, >18m -> 60s.
        st_ht_unwatched = _state("m_ht0001", status="half_time", minute=45, period="first_half", half_time_since=base)
        t_ht5 = base + timedelta(minutes=5)
        st_ht_hot = {**st_ht_unwatched, "detail_viewed_at": t_ht5.timestamp() - 10}
        self.assertEqual(ad._cadence_seconds(st_ht_unwatched, t_ht5), 120.0)
        self.assertEqual(ad._cadence_seconds(st_ht_hot, t_ht5), 90.0)
        self.assertEqual(ad._cadence_seconds(st_ht_unwatched, base + timedelta(minutes=13)), 20.0)
        self.assertEqual(ad._cadence_seconds(st_ht_hot, base + timedelta(minutes=13)), 20.0)
        self.assertEqual(ad._cadence_seconds(st_ht_unwatched, base + timedelta(minutes=20)), 60.0)

        # SSE reclaim at HT + 12 min: UCL at HT+12m can reclaim slot from lower-tier in_play held >= 120s!
        t_reclaim = base + timedelta(minutes=13)
        st_low = _state("m_low001", status="in_play", minute=25, comp_tier=2, comp_country="POL", comp_key="l_pol2")
        st_ucl_ht = _state(
            "m_ucl001",
            status="half_time",
            minute=45,
            comp_tier=1,
            comp_kind="international",
            comp_country="EUR",
            comp_key="l_0bfbkO",
            half_time_since=base,
        )
        slot_low = StreamSlot(1, "m_low001", "m_low001", Fixture("m_low001", KICKOFF, "H", "A"), base)
        slot_low.state = "open"
        slot_low.opened_at = base
        ad._streams["m_low001"] = slot_low
        wanted = {
            "m_low001": (st_low, Fixture("m_low001", KICKOFF, "H", "A")),
            "m_ucl001": (st_ucl_ht, Fixture("m_ucl001", KICKOFF, "H", "A")),
        }
        # Before HT+12m (at +5m): UCL in dead-zone MUST NOT preempt active in_play.
        victim_early, _ = ad._select_preemption_victim(st_ucl_ht, wanted, base + timedelta(minutes=5))
        self.assertIsNone(victim_early)
        # At HT+13m: UCL in 2H-reclaim window MUST preempt lower-tier active stream!
        victim_reclaim, _ = ad._select_preemption_victim(st_ucl_ht, wanted, t_reclaim)
        self.assertIs(victim_reclaim, slot_low)

    def test_PL66_football_physics_event_burst_and_stoppage_windows(self):
        now = KICKOFF + timedelta(minutes=30)
        ad = self._adapter(lambda: now)
        # Unwatched COLD match (75 s) with major event 60 s ago -> 15 s mini-burst!
        st_burst = _state(
            "m_bst001",
            minute=30,
            comp_tier=2,
            comp_country="FRA",
            comp_key="l_ligue2",
            last_major_event_at=now - timedelta(seconds=60),
        )
        self.assertEqual(ad._cadence_seconds(st_burst, now), 15.0)
        # Past 3-minute burst window (190 s) -> returns to 75 s SCORE-COLD.
        st_after = _state(
            "m_bst002",
            minute=33,
            comp_tier=2,
            comp_country="FRA",
            comp_key="l_ligue2",
            last_major_event_at=now - timedelta(seconds=190),
        )
        self.assertEqual(ad._cadence_seconds(st_after, now), 75.0)
        # Stoppage windows (44-45+, 88-90+) halve WARM (35 -> 17.5/18) and COLD (75 -> 37.5/38), floor 15 s!
        st_stop_warm = _state("m_sw0001", minute=89, period="second_half", comp_tier=1, comp_country="ENG", comp_key="l_4WFCIZ")
        st_stop_cold = _state("m_sc0001", minute=45, period="first_half", comp_tier=2, comp_country="FRA", comp_key="l_ligue2")
        self.assertLessEqual(ad._cadence_seconds(st_stop_warm, now), 20.0)
        self.assertGreaterEqual(ad._cadence_seconds(st_stop_warm, now), 15.0)
        self.assertLessEqual(ad._cadence_seconds(st_stop_cold, now), 40.0)
        self.assertGreaterEqual(ad._cadence_seconds(st_stop_cold, now), 30.0)

    def test_PL67_zero_prekickoff_rest_stagger_and_exponential_503_backoff(self):
        from vega.live.model import Fixture
        from vega.pitchapi import PitchClient

        now = {"t": KICKOFF - timedelta(minutes=4)}
        ad = self._adapter(
            lambda: now["t"],
            client=PitchClient("pk_test_123456", interval=0, retries=0, transport=lambda *_: (503, {}, b'{"error":{"code":"LIVE_UNAVAILABLE"}}')),
        )
        # 1. Zero REST polling before kickoff (T-4m is NOT due; next_poll_at >= kickoff).
        st_pre = _state("m_pre001", status="scheduled", core_status="not_started", kickoff=KICKOFF, comp_tier=2, comp_country="FRA", comp_key="l_ligue2")
        self.assertFalse(ad.poll_due(st_pre, now["t"]), "Non-SSE REST match must send 0 calls before kickoff")
        due_pre = ad.next_poll_at(st_pre, now["t"])
        self.assertIsNotNone(due_pre)
        self.assertGreaterEqual(due_pre, KICKOFF)

        # 2. Deterministic kickoff stagger spreads 40 simultaneous COLD fixtures across [KO+10..KO+39s], while HOT/Tier-0 starts at KO+0s!
        now["t"] = KICKOFF
        st_ucl = _state("m_ucl000", status="scheduled", core_status="not_started", kickoff=KICKOFF, comp_tier=1, comp_kind="international", comp_country="EUR", comp_key="l_0bfbkO")
        self.assertEqual(ad.next_poll_at(st_ucl, KICKOFF), KICKOFF)
        st_hot = {**st_pre, "match": "m_hot000", "provider_match": "m_hot000", "detail_viewed_at": KICKOFF.timestamp()}
        self.assertEqual(ad.next_poll_at(st_hot, KICKOFF), KICKOFF)
        offsets = set()
        for i in range(40):
            mk = f"m_st{i:04d}"
            st_c = _state(mk, status="scheduled", core_status="not_started", kickoff=KICKOFF, comp_tier=2, comp_country="POL", comp_key="l_pol2")
            off_s = (ad.next_poll_at(st_c, KICKOFF) - KICKOFF).total_seconds()
            self.assertGreaterEqual(off_s, 10.0)
            self.assertLessEqual(off_s, 39.0)
            offsets.add(int(off_s))
        self.assertGreaterEqual(len(offsets), 10, f"40 simultaneous matches must stagger across multiple seconds: {offsets}")

        fx_503 = Fixture("m_503exp", KICKOFF, "H", "A")
        now["t"] = KICKOFF + timedelta(minutes=12)
        delays = []
        for _ in range(5):
            ad.poll(fx_503)
            delays.append(ad._match_503_backoff["m_503exp"])
            now["t"] += timedelta(seconds=310)
        self.assertEqual(delays, [30.0, 60.0, 120.0, 240.0, 300.0])

    def test_PL68_token_bucket_pacer_elastic_stretch_and_sse_decoupling(self):
        from vega.live.model import Fixture
        from vega.pitchapi import PitchResult

        now = {"t": KICKOFF + timedelta(minutes=25)}
        calls = []

        class FastClient:
            supports_streams = True

            def fetch(self, endpoint, timeout=8, wall_clock=None):
                mid = endpoint.split("/")[2]
                calls.append(mid)
                return PitchResult(data=_snap_payload(mid, fetched_at=now["t"]))

        ad = self._adapter(lambda: now["t"], client=FastClient())
        # 1. Smooth token-bucket pacer bounds single-instant burst well below full 450 RPM (<= 75 at 450 RPM).
        items = [
            (_state(f"m_tb{i:04d}", comp_tier=1, detail_viewed_at=now["t"].timestamp()), Fixture(f"m_tb{i:04d}", KICKOFF, "H", "A"))
            for i in range(120)
        ]
        ad.poll_batch(items, now["t"])
        self.assertLessEqual(len(calls), 75, f"Smooth token bucket must cap single-instant burst <= 75 at 450 RPM, got {len(calls)}")
        self.assertGreaterEqual(len(calls), 30)
        # Advancing 2 seconds refills ~15 tokens cleanly.
        before = len(calls)
        now["t"] += timedelta(seconds=2)
        ad.poll_batch(items[before:], now["t"])
        self.assertGreater(len(calls), before)

        # 2. SSE-open decoupling: even when REST _adaptive_mult > 1 and REST burst tokens are exhausted,
        #    _can_admit_call(..., for_stream=True) STILL admits a free SSE open (while hard 60s max_rpm / embargo still gate)!
        ad._adaptive_mult = 3.0
        ad._rest_tokens = 0.0
        self.assertFalse(ad._can_admit_call(now["t"], check_durable=False, for_stream=False))
        self.assertTrue(ad._can_admit_call(now["t"], check_durable=False, for_stream=True))

        # 3. Elastic overload stretching (> 92% of max_rpm=50): stretches COLD first, then WARM, protecting HOT!
        ad_ov = self._adapter(lambda: now["t"], client=FastClient(), max_rpm=50)
        ov_states = _workload(now["t"], hot=4, warm=12, cold=30, prefix="o")  # 24 + 20.6 + 24 RPM
        prof = ad_ov.workload_profile(ov_states, now["t"])
        self.assertGreater(prof["cold_cadence"], 75.0, f"Overload must stretch COLD first: {prof}")
        self.assertLessEqual(prof["hot_cadence"], 15.0, f"Overload must protect HOT while stretching COLD/WARM: {prof}")

    def test_PL69_related_player_name_preserved_end_to_end(self):
        from vega.live.model import Fixture
        from vega.live.pitchapi_adapter import normalize_live_snapshot

        fx = Fixture("m_rel001", KICKOFF, "Home", "Away", home_key="t_lyon01", away_key="t_psg001", home_canon_id=1, away_canon_id=2)
        payload = _snap_payload(
            "m_rel001",
            events=[
                {
                    "type": "goal",
                    "minute": 14,
                    "team_id": "t_lyon01",
                    "player": {"player_id": "p_scorer", "name": "H. Kane"},
                    "assist": {"player_id": "p_assist", "name": "M. Olise"},
                },
                {
                    "type": "substitution",
                    "minute": 61,
                    "team_id": "t_lyon01",
                    "player_in": {"player_id": "p_in0001", "name": "L. Sane"},
                    "player_out": {"player_id": "p_out001", "name": "S. Gnabry"},
                },
            ],
            fetched_at=KICKOFF + timedelta(minutes=62),
        )
        snap = normalize_live_snapshot(payload, fx, team_resolver=lambda k: {"t_lyon01": 1, "t_psg001": 2}.get(k))
        self.assertEqual(snap.events[0].related_player_name, "M. Olise")
        self.assertEqual(snap.events[1].related_player_name, "S. Gnabry")

        now = KICKOFF + timedelta(minutes=62)
        state = _state("m_rel001", status="scheduled", minute=None, home_score=None, away_score=None)
        store, ing, pub = self._tracked(state, now, "o-rel")
        # Regression: initial 0-0 kickoff snapshot must NOT set last_major_event_at (no false 3-min burst at KO).
        from vega.live.model import Snapshot
        ko_snap = Snapshot(
            status="in_play",
            minute=1,
            minute_added=None,
            period="first_half",
            home_score=0,
            away_score=0,
            events=[],
            stats=[],
            fetched_at=now - timedelta(minutes=20),
        )
        ing._apply_snapshot(store.get_state("m_rel001"), ko_snap, now - timedelta(minutes=20))
        self.assertIsNone(
            store.get_state("m_rel001").get("last_major_event_at"),
            "Initial 0-0 kickoff snapshot must NOT trigger a 3-min last_major_event_at burst",
        )
        ing._apply_snapshot(store.get_state("m_rel001"), snap, now)
        self.assertIsNotNone(
            store.get_state("m_rel001").get("last_major_event_at"),
            "Goal/score change MUST set last_major_event_at",
        )
        evs = store.events("m_rel001")
        self.assertEqual([e.get("related_player_name") for e in evs], ["M. Olise", "S. Gnabry"])
        ws_json = json.dumps(pub.sent)
        self.assertIn("M. Olise", ws_json)
        self.assertIn("S. Gnabry", ws_json)
        for forbidden in ("p_assist", "p_out001", "provider_event_id", '"provider"', "pitchapi"):
            self.assertNotIn(forbidden, ws_json)

    def test_PL70_expanded_live_team_stats_allowlist_and_zero_ratings(self):
        from vega.live.model import Fixture
        from vega.live.pitchapi_adapter import normalize_live_snapshot
        from vega.live.store import _ddb_value

        fx = Fixture("m_sta001", KICKOFF, "Home", "Away", home_key="t_lyon01", away_key="t_psg001", home_canon_id=1, away_canon_id=2)
        payload = _snap_payload(
            "m_sta001",
            stats=[
                {"key": "BallPossesion", "home": "58", "away": "42", "format_type": "integerWithPercentage"},
                {"key": "expected_goals", "home": "1.847", "away": "0.62", "format_type": "double"},
                {"key": "total_shots", "home": 14, "away": 6},
                {"key": "ShotsOnTarget", "home": 7, "away": 2},
                {"key": "ShotsOffTarget", "home": 4, "away": 3},
                {"key": "blocked_shots", "home": 3, "away": 1},
                {"key": "shots_inside_box", "home": 10, "away": 4},
                {"key": "big_chance", "home": 3, "away": 1},
                {"key": "keeper_saves", "home": 2, "away": 5},
                {"key": "Offsides", "home": 2, "away": 1},
                {"key": "passes", "home": 512, "away": 344},
                {"key": "accurate_passes", "home": 465, "away": 288},
                {"key": "yellow_cards", "home": 1, "away": 3},
                {"key": "red_cards", "home": 0, "away": 1},
                {"key": "corners", "home": 6, "away": 2},
                {"key": "fouls", "home": 8, "away": 12},
                {"key": "player_rating", "home": 7.8, "away": 6.4},
                {"key": "rating", "home": 8.1, "away": 6.2},
            ],
            fetched_at=KICKOFF + timedelta(minutes=70),
        )
        snap = normalize_live_snapshot(payload, fx, team_resolver=lambda k: {"t_lyon01": 1, "t_psg001": 2}.get(k))
        by_side = {s.side: s.values for s in snap.stats}
        self.assertEqual(by_side["home"]["xg"], 1.85)
        self.assertEqual(by_side["away"]["xg"], 0.62)
        self.assertEqual(by_side["home"]["shots_off_target"], 4)
        self.assertEqual(by_side["home"]["blocked_shots"], 3)
        self.assertEqual(by_side["home"]["shots_inside_box"], 10)
        self.assertEqual(by_side["home"]["big_chances"], 3)
        self.assertEqual(by_side["home"]["keeper_saves"], 2)
        self.assertEqual(by_side["home"]["offsides"], 2)
        self.assertEqual(by_side["home"]["passes"], 512)
        self.assertEqual(by_side["home"]["accurate_passes"], 465)
        self.assertEqual(by_side["home"]["yellow_cards"], 1)
        self.assertEqual(by_side["away"]["red_cards"], 1)
        self.assertNotIn("rating", by_side["home"])
        self.assertNotIn("player_rating", by_side["home"])
        # Ensure float xg serializes safely to Decimal for DynamoDB!
        from decimal import Decimal
        self.assertIsInstance(_ddb_value(by_side["home"])["xg"], Decimal)

        # Verify ingestor persists & broadcasts all expanded stats non-destructively!
        now = KICKOFF + timedelta(minutes=70)
        state = _state("m_sta001", status="scheduled", minute=None, home_score=None, away_score=None)
        store, ing, pub = self._tracked(state, now, "o-sta")
        ing._apply_snapshot(store.get_state("m_sta001"), snap, now)
        stored_home = {s["team_id"]: s for s in store.stats("m_sta001")}["t_lyon01"]
        self.assertEqual(stored_home["xg"], 1.85)
        self.assertEqual(stored_home["passes"], 512)
        self.assertEqual(pub.sent[-1][1][0]["stats"][0]["xg"], 1.85)
        self.assertNotIn("rating", json.dumps(pub.sent))

    def test_PL71_live_yaml_read_role_least_privilege(self):
        live_yaml = (ROOT / "infra/aws/live.yaml").read_text(encoding="utf-8")
        m = re.search(r"\n  ReadRole:\n(.*?)\n  Read:\n", live_yaml, re.S)
        self.assertIsNotNone(m, "ReadRole block missing in infra/aws/live.yaml")
        block = m.group(1)
        self.assertIn("dynamodb:Scan", block)
        self.assertIn("dynamodb:PutItem", block)
        self.assertIn("dynamodb:LeadingKeys", block)
        self.assertIn("backup#view#*", block)
        # EventsTable and StatsTable must stay strictly read-only (GetItem + Query only).
        self.assertNotIn("dynamodb:DeleteItem", block)
        self.assertNotIn("dynamodb:UpdateItem", block)

    def test_astra_r1_regressions_P1_1_P1_2_P1_3_P2_3_P2_6_P2_7_P2_16(self):
        from vega.live.model import Event, Fixture, Snapshot
        from vega.live.store import BACKUP_PREFIX, MemoryStore, VIEW_PREFIX

        # P1-1: VIEW_PREFIX MUST start with BACKUP_PREFIX ("backup#") so origin/main incumbent worker's _is_meta_key excludes it!
        self.assertTrue(VIEW_PREFIX.startswith(BACKUP_PREFIX), f"VIEW_PREFIX={VIEW_PREFIX!r} must start with {BACKUP_PREFIX!r}")
        st_mv = MemoryStore()
        st_mv.touch_detail_view("m_mv0001", now=KICKOFF.timestamp())
        raw_keys = list(st_mv.tables["state"].keys())
        self.assertEqual(raw_keys, [f"{BACKUP_PREFIX}view#m_mv0001"])
        # Exact origin/main _is_meta_key predicate must return True on every sentinel key!
        for k in raw_keys:
            self.assertTrue(k.startswith("backup#"), f"origin/main incumbent would crash on {k!r}")

        # P1-3: workload_profile MUST account for burst/stoppage RPM AND stretch COLD/WARM/HOT strictly within target_rpm (92% of max_rpm)!
        now = KICKOFF + timedelta(minutes=30)
        ad_b = self._adapter(lambda: now, poll_interval=None, max_rpm=50)
        burst_cold = [
            _state(
                f"m_bc{i:04d}",
                status="in_play",
                minute=30,
                comp_tier=2,
                comp_country="POL",
                comp_key="l_pol2",
                last_major_event_at=now - timedelta(seconds=30),
            )
            for i in range(20)
        ]
        prof = ad_b.workload_profile(burst_cold, now)
        # 20 cold matches in burst demand 80 RPM > 46 RPM target -> MUST stretch and report true projected_rpm <= 46 + epsilon!
        self.assertGreater(prof["projected_rpm"], 20.0, f"burst RPM underestimated: {prof}")
        dispatched_rpm = sum(
            60.0 / ad_b._cadence_seconds(
                s, now,
                hot_cadence=prof["hot_cadence"],
                warm_cadence=prof["warm_cadence"],
                cold_cadence=prof["cold_cadence"],
            )
            for s in burst_cold
        )
        self.assertLessEqual(dispatched_rpm, 50 * 0.92 + 1.0, f"dispatched burst RPM {dispatched_rpm:.1f} exceeded 92% target (46)")

        # P2-3: detail_viewed_at MUST NEVER leak onto persisted StateTable match rows via write_round (e.g. _force_finish)!
        st_leak = MemoryStore()
        st_leak.put_state(_state("m_lk0001", status="in_play", minute=80, detail_viewed_at=now.timestamp()))
        self.assertNotIn("detail_viewed_at", st_leak.tables["state"]["m_lk0001"], "put_state must strip detail_viewed_at")
        st_leak.write_round({**_state("m_lk0001", status="finished", detail_viewed_at=now.timestamp()), "revision": 2}, [], [])
        self.assertNotIn("detail_viewed_at", st_leak.tables["state"]["m_lk0001"], "write_round must strip detail_viewed_at")

        # P2-6: Rescheduled match (kickoff moved +10 min later after a 503) MUST NOT poll before the new kickoff!
        now_r = KICKOFF
        ad_r = self._adapter(lambda: now_r, poll_interval=None, max_rpm=50)
        ad_r._match_503_backoff["m_rs0001"] = 15.0
        ad_r._match_503_next_poll["m_rs0001"] = KICKOFF + timedelta(seconds=15)
        st_resched = _state("m_rs0001", status="scheduled", kickoff=KICKOFF + timedelta(minutes=10))
        due_r = ad_r.next_poll_at(st_resched, now_r)
        self.assertGreaterEqual(due_r, KICKOFF + timedelta(minutes=10), f"rescheduled 503 polled before new KO: {due_r}")

        # P2-7: Reopening a half-time stream MUST preserve persisted half_time_since instead of restarting a fresh 120s hold!
        ht_start = KICKOFF + timedelta(minutes=47)
        now_ht = ht_start + timedelta(minutes=8)
        ad_ht = self._adapter(lambda: now_ht, poll_interval=None, max_rpm=50)
        st_ht = _state("m_htre01", status="half_time", minute=45, half_time_since=ht_start)
        from vega.live.pitchapi_adapter import StreamSlot
        slot_ht = StreamSlot(1, "m_htre01", "m_htre01", Fixture("m_htre01", KICKOFF, "H", "A"), now_ht)
        slot_ht.half_time_since = ad_ht._half_time_since(st_ht, now_ht)
        self.assertEqual(slot_ht.half_time_since, ht_start)

        # P2-16: Partial event replay omitting related_player_name MUST preserve known assist name & NOT restart 3-min burst!
        t1 = KICKOFF + timedelta(minutes=25)
        t2 = KICKOFF + timedelta(minutes=30)
        initial = _state("m_ev0001", status="in_play", minute=20, home_score=0, away_score=0)
        st_ev, ing_ev, _ = self._tracked(initial, t1, "o-ev")
        ev1 = Event(provider_event_id="e_g1", event_type="goal", minute=25, side="home", player_key="p_s1", related_player_key="p_a1", player_name="B. Barcola", related_player_name="O. Dembélé", period="first_half")
        ing_ev._apply_snapshot(st_ev.get_state("m_ev0001"), Snapshot(status="in_play", minute=25, minute_added=None, period="first_half", home_score=1, away_score=0, events=(ev1,), stats=(), fetched_at=t1), t1)
        burst_t1 = st_ev.get_state("m_ev0001").get("last_major_event_at")
        self.assertEqual(st_ev.events("m_ev0001")[0].get("related_player_name"), "O. Dembélé")
        # Replay same goal 5 min later with related_player_name omitted!
        ev2 = Event(provider_event_id="e_g1", event_type="goal", minute=25, side="home", player_key="p_s1", related_player_key="p_a1", player_name="B. Barcola", related_player_name=None, period="first_half")
        ing_ev._apply_snapshot(st_ev.get_state("m_ev0001"), Snapshot(status="in_play", minute=30, minute_added=None, period="first_half", home_score=1, away_score=0, events=(ev2,), stats=(), fetched_at=t2), t2)
        self.assertEqual(st_ev.events("m_ev0001")[0].get("related_player_name"), "O. Dembélé", "partial replay must not erase assist name")
        self.assertEqual(st_ev.get_state("m_ev0001").get("last_major_event_at"), burst_t1, "partial replay must not restart 3-min burst")

        # P1-2: Handoff core score correction (live 2-1 -> core 1-1) updates authoritative score & preserves live_home_score for audit!
        from vega.live.handoff import evaluate_comparison
        st_corr = {**_state("m_cor001", status="finished", minute=90, home_score=1, away_score=1), "live_home_score": 2, "live_away_score": 1}
        comp = evaluate_comparison(st_corr, [], {"status": "finished", "score": (1, 1), "events": False, "goals": [], "stats": False})
        self.assertTrue(comp["mismatched"], "discrepancy audit must compare preserved live_home_score/live_away_score against core")
        self.assertEqual(comp["discrepancies"], [("score", "2-1", "1-1")])

    def test_astra_r2_regressions_P1_1_P2_1_P2_4_P2_8_P2_9(self):
        from vega.live.handoff import evaluate_comparison
        from vega.live.model import Fixture, Snapshot

        now = KICKOFF + timedelta(minutes=30)
        # R2-P1-1. The hot and warm matches use exactly the budget on paper, but leave a tiny
        # positive remainder in floating point: 60 * .92 - 13 * (60 / 25) - 14 * (60 / 35) ≈ 3.55e-15.
        # Dividing by that remainder used to put the next cold poll outside datetime's range.
        ad_ovf = self._adapter(lambda: now, poll_interval=25, max_rpm=60)
        ovf_states = _workload(now, hot=13, warm=14, cold=1, prefix="o", last_polled_at=now - timedelta(seconds=5))
        cold = ovf_states[-1]
        prof = ad_ovf.workload_profile(ovf_states, now)
        self.assertLessEqual(prof["cold_cadence"], 600.0, f"cold_cadence unbounded: {prof}")
        due = ad_ovf.next_poll_at(cold, now, hot_cadence=prof["hot_cadence"], warm_cadence=prof["warm_cadence"], cold_cadence=prof["cold_cadence"])
        self.assertIsNotNone(due)
        self.assertLessEqual(due, now + timedelta(seconds=600))

        # R2-P2-1: 70 HOT + 1 COLD at 450 RPM MUST NOT starve COLD to 30m and MUST stay <= 92% target (414 RPM)!
        ad_mix = self._adapter(lambda: now)
        mix_states = _workload(now, hot=70, warm=0, cold=1, prefix="m")
        prof_mix = ad_mix.workload_profile(mix_states, now)
        self.assertLessEqual(prof_mix["cold_cadence"], 180.0, f"mixed slate starved COLD: {prof_mix}")
        self.assertLessEqual(prof_mix["projected_rpm"], 450 * 0.92 + 0.5, f"mixed slate exceeded 92% target: {prof_mix}")

        # R2-P2-4: Missing live score (None, None) captured before core 1-1 handoff MUST remain missing_live_score (not false match)!
        st_null = {
            **_state("m_nul001", status="finished", minute=90, home_score=1, away_score=1),
            "live_score_captured": True,
            "live_home_score": None,
            "live_away_score": None,
        }
        comp_null = evaluate_comparison(st_null, [], {"status": "finished", "score": (1, 1), "events": False, "goals": [], "stats": False})
        self.assertFalse(comp_null["compared"], f"missing live score must not falsely match core: {comp_null}")
        self.assertIn("missing_live_score", comp_null["skipped_reasons"])

        # R2-P2-8: Stale 503 bound to old kickoff MUST be discarded once kickoff reschedules +3 min!
        now_l503 = KICKOFF + timedelta(seconds=2)
        ad_l503 = self._adapter(lambda: now_l503, poll_interval=None, max_rpm=50)
        from vega.pitchapi import PitchError
        old_fx = Fixture("m_l503a", KICKOFF, "H", "A")
        ad_l503._handle_fetch_error(old_fx, PitchError("LIVE_UNAVAILABLE", 503, "unavail"), now_l503)
        st_new_ko = _state("m_l503a", status="scheduled", kickoff=KICKOFF + timedelta(minutes=3))
        due_l = ad_l503.next_poll_at(st_new_ko, now_l503)
        self.assertGreaterEqual(due_l, KICKOFF + timedelta(minutes=3), f"stale kickoff 503 polled before rescheduled KO: {due_l}")

        # R2-P2-9: Extra-time HT (minute 105) after regular HT (minute 45) MUST start a fresh half_time_since!
        ht1_at = KICKOFF + timedelta(minutes=47)
        et_ht_at = KICKOFF + timedelta(minutes=122)
        initial = _state("m_etht01", status="half_time", minute=45, period="first_half", half_time_since=ht1_at)
        st_et, ing_et, _ = self._tracked(initial, et_ht_at, "o-et")
        ing_et._apply_snapshot(
            st_et.get_state("m_etht01"),
            Snapshot(status="half_time", minute=105, period="extra_time", home_score=1, away_score=1, fetched_at=et_ht_at),
            et_ht_at,
        )
        self.assertEqual(st_et.get_state("m_etht01").get("half_time_since"), _iso(et_ht_at))

    def test_tbd_placeholder_scorer_stripped_and_upgraded_on_confirmation(self):
        from vega.live.model import Fixture
        from vega.live.pitchapi_adapter import normalize_live_snapshot

        fx = Fixture("m_tbd001", KICKOFF, "Home", "Away", home_key="t_lyon01", away_key="t_psg001")
        t1 = KICKOFF + timedelta(minutes=22)
        t2 = KICKOFF + timedelta(minutes=23)

        def frame(minute, player, assist, at):
            payload = _snap_payload(
                "m_tbd001", clock={"minute": minute, "period": "1H"}, fetched_at=at,
                events=[{"type": "goal", "minute": 22, "team_id": "t_lyon01", "player": player, "assist": assist}],
            )
            return normalize_live_snapshot(payload, fx)

        snap1 = frame(22, {"id": "TBD", "name": "TBD"}, "Assist by TBD", t1)
        self.assertEqual(len(snap1.events), 1)
        self.assertIsNone(snap1.events[0].player_name, "TBD player name must normalize to None")
        self.assertIsNone(snap1.events[0].player_key, "TBD player key must normalize to None")
        self.assertIsNone(snap1.events[0].related_player_name, "'Assist by TBD' must normalize to None")

        # Frame 2: real scorer and assist arrive one minute later -> updates the SAME seq in-place.
        snap2 = frame(23, {"id": "p_barcola", "name": "Bradley Barcola"},
                      {"id": "p_dembele", "name": "Ousmane Dembélé"}, t2)
        initial = _state("m_tbd001", status="in_play", minute=20, home_score=0, away_score=0)
        store, ing, _ = self._tracked(initial, t1, "o-tbd")
        ing._apply_snapshot(store.get_state("m_tbd001"), snap1, t1)
        evs1 = store.events("m_tbd001")
        self.assertEqual(len(evs1), 1)
        self.assertIsNone(evs1[0].get("player_name"))
        seq1 = evs1[0]["seq"]

        ing.clock = lambda: t2
        ing._apply_snapshot(store.get_state("m_tbd001"), snap2, t2)
        evs2 = store.events("m_tbd001")
        self.assertEqual(len(evs2), 1, "confirming scorer must update same goal seq rather than duplicating")
        self.assertEqual(evs2[0]["seq"], seq1)
        self.assertEqual(evs2[0]["player_name"], "Bradley Barcola")
        self.assertEqual(evs2[0]["related_player_name"], "Ousmane Dembélé")


if __name__ == "__main__":
    unittest.main()
