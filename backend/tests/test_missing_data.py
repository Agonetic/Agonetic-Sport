"""What a finished match still lacks is written down and asked for again (docs/FAILURE_MODES_MISSING_DATA.md, written before
these tests; the user, 28 Dec 2026: « we store for each game wahts missing and then automatically it retry for the ddata 2h
later and then 10h later and then he just stop »).

The worker and its planner on a disposable base, the source played by test_worker.FakeApi. The base dates its rows itself:
time passes by moving them back.
"""

from datetime import timedelta
from pathlib import Path
import time
import unittest

import test_worker as base
from test_worker import DSN, LIGUE1, details, match, planner
from vega.jobs import DETAIL_FAMILIES, EXPECTED_FAMILIES

PATHS = {"advanced": "/advanced", "advanced_players": "/advanced/players", "network": "/advanced/network", "heatmaps": "/heatmaps"}
HOUR = timedelta(hours=1)
PAST = Path(__file__).resolve().parents[1] / "sql/286_missing_match_data_past.sql"
LATE = PAST.with_name("288_missing_match_data_asked_late.sql")


@unittest.skipUnless(DSN, "requires dedicated local vega_v2_worker_test DB")
class MissingDataTest(unittest.TestCase):
    setUpClass = classmethod(base.WorkerTest.setUpClass.__func__)
    tearDownClass = classmethod(base.WorkerTest.tearDownClass.__func__)
    drain, mid, at = base.WorkerTest.drain, base.WorkerTest.mid, base.WorkerTest.at

    def setUp(self):
        base.WorkerTest.setUp(self)
        self.at(self.now)
        self.drain()

    def played(self, key="m_aaaaaa", ago=2 * HOUR):
        """A match read whole at its final whistle, `ago` after its kick-off. The source does not have the four analytics yet."""
        item = match(key, self.now - ago, "finished", (3, 1))
        self.api.routes["/matches/" + key] = item
        self.api.routes.update(details(key))
        self.refuse(key, *PATHS)
        self.api.routes["/leagues/l_aaaaaa/matches"] = {"league": {"id": "l_aaaaaa", "name": LIGUE1["name"]}, "matches": [item]}
        edition = self.db.execute("SELECT id FROM core.competition_seasons LIMIT 1").fetchone()[0]
        self.db.execute("DELETE FROM ops.fetch_jobs WHERE family='league_matches'")
        planner.enqueue(self.db, "reference", "league_matches", competition_season_id=edition, run_after=self.now)
        self.drain()
        planner.enqueue_or_revive(self.db, "score", "summary", entity_type="match", entity_id=self.mid(key), run_after=self.now)
        self.drain()
        self.api.calls.clear()

    def refuse(self, key, *families):
        for family in families:
            self.api.errors[f"/matches/{key}{PATHS[family]}"] = (404, "ANALYTICS_UNAVAILABLE")

    def pass_time(self, hours):
        """The rows move back; the planner's clock and the worker's stay the base's."""
        self.db.execute("""UPDATE ops.missing_match_data SET first_missing_at=first_missing_at-%(h)s, last_request_at=last_request_at-%(h)s,
                           next_request_at=next_request_at-%(h)s""", {"h": hours * HOUR})

    def round(self):
        """One round of the planner, then the worker: the analytics asked."""
        self.at(self.now)
        self.api.calls.clear()
        self.drain()
        return sorted(family for family, path in PATHS.items() if any(call.endswith("m_aaaaaa" + path) for call in self.api.calls))

    def missing(self, families=PATHS, key="m_aaaaaa"):
        """{family: (reason, requests, hours until the next one)}"""
        return {f: (reason, n, wait and round(wait.total_seconds() / 3600)) for f, reason, n, wait in self.db.execute(
            """SELECT family::text, reason, requests, next_request_at - last_request_at FROM ops.missing_match_data
               WHERE match_id=%s AND family::text=ANY(%s)""", (self.mid(key), list(families))).fetchall()}

    def due(self, now=None):
        """The rule alone, undone."""
        with self.db.transaction(force_rollback=True):
            return planner._missing(self.db, now or self.now)

    def test_d1_not_ready_at_the_whistle_ready_two_hours_later(self):
        self.played()
        self.assertEqual(self.missing(), dict.fromkeys(PATHS, ("unavailable", 1, 2)))
        self.assertEqual(self.round(), [])
        self.pass_time(1.9)
        self.assertEqual(self.round(), [])
        for family, path in PATHS.items():
            self.api.errors.pop("/matches/m_aaaaaa" + path)
        self.api.routes["/matches/m_aaaaaa/advanced"] = {"teams": [{"team": base.HOME, "shots": {}, "passing": {"passes": 400}}]}
        self.pass_time(0.2)
        self.assertEqual(self.round(), sorted(PATHS))
        # The team figures came; the three others answered without a row, which is still missing.
        state = self.missing()
        self.assertNotIn("advanced", state)
        self.assertEqual(state, dict.fromkeys(("advanced_players", "network", "heatmaps"), ("empty", 2, 10)))

    def test_d2_never_ready_three_requests_then_the_row_stays(self):
        self.played()
        asked = []
        for hour in range(1, 60):
            self.pass_time(1)
            if self.round():
                asked.append(hour)
        self.assertEqual(asked, [2, 12])
        self.assertEqual(self.missing(), dict.fromkeys(PATHS, ("unavailable", 3, None)))

    def test_d3_d4_an_answer_without_a_row_is_missing_but_not_the_head_to_head(self):
        self.assertEqual(EXPECTED_FAMILIES, set(DETAIL_FAMILIES) - {"h2h"})
        self.played()
        state = self.missing(DETAIL_FAMILIES)
        self.assertEqual(state["events"], ("empty", 1, 2))
        for family in ("h2h", "player_stats", "team_stats", "momentum", "lineups"):
            self.assertNotIn(family, state)
        # Before the final whistle nothing is missing yet.
        self.db.execute("DELETE FROM ops.missing_match_data")
        self.db.execute("UPDATE core.matches SET status='not_started'")
        planner.enqueue_or_revive(self.db, "details", "events", entity_type="match", entity_id=self.mid("m_aaaaaa"), run_after=self.now)
        self.drain()
        self.assertEqual(self.missing(DETAIL_FAMILIES), {})

    def test_a_failed_later_request_keeps_the_answer_count_and_uses_the_job_deadline(self):
        self.played()
        mid = self.mid("m_aaaaaa")
        self.pass_time(2.1)
        first = self.db.execute("SELECT first_missing_at FROM ops.missing_match_data WHERE match_id=%s AND family='network'",
                                (mid,)).fetchone()
        self.api.errors["/matches/m_aaaaaa" + PATHS["network"]] = (500, "INTERNAL_SERVER_ERROR")
        self.assertIn("network", self.round())
        self.assertEqual(self.missing(["network"]), {"network": ("error", 1, None)})
        self.assertEqual(self.db.execute("SELECT first_missing_at FROM ops.missing_match_data WHERE match_id=%s AND family='network'",
                                         (mid,)).fetchone(), first)
        self.assertEqual(self.due(), 0)
        self.assertTrue(self.db.execute("""SELECT 1 FROM ops.fetch_jobs WHERE entity_id=%s AND family='network'
                                        AND state='pending' AND run_after > now()""", (mid,)).fetchone())

    def test_d5_a_request_that_fails_is_written_down_and_keeps_its_own_retries(self):
        self.played()
        mid = self.mid("m_aaaaaa")
        self.db.execute("DELETE FROM ops.missing_match_data")
        self.worker.store.record_failure(mid, "network", "HTTP_500")
        self.worker.store.record_failure(mid, "network", "HTTP_500")
        self.assertEqual(self.missing(), {"network": ("error", 0, None)})
        self.worker.store.record_failure(mid, "player_stats", "HTTP_500")  # its rows are there
        self.worker.store.record_failure(mid, "h2h", "HTTP_500")
        self.assertEqual(set(self.missing(DETAIL_FAMILIES)), {"network"})
        # The next answer counts as the first.
        self.refuse("m_aaaaaa", "network")
        planner.enqueue_or_revive(self.db, "details", "network", entity_type="match", entity_id=mid, run_after=self.now)
        self.drain()
        self.assertEqual(self.missing(["network"]), {"network": ("unavailable", 1, 2)})

    def test_d6_a_match_read_long_after_is_written_down_only(self):
        self.played(ago=timedelta(days=30))
        self.assertEqual(self.missing(), dict.fromkeys(PATHS, ("unavailable", 1, None)))
        self.assertEqual(self.due(self.now + timedelta(days=30)), 0)

    def test_d7_a_round_is_bounded_and_yields_to_the_day_s_matches(self):
        self.played()
        self.copies(200, "now() - interval '1 minute'")
        with self.db.transaction(force_rollback=True):
            self.assertEqual(planner._missing(self.db, self.now), planner.MISSING_A_ROUND)
            queued, left = (self.db.execute(
                f"""SELECT {extreme}(m.kickoff_at) FROM core.matches m WHERE m.id>100000 AND {found} (SELECT 1 FROM ops.fetch_jobs j
                    WHERE j.entity_id=m.id AND j.family='advanced' AND j.state='pending')""").fetchone()[0] for extreme, found in (("min", "EXISTS"), ("max", "NOT EXISTS")))
            self.assertGreater(queued, left)
            self.assertEqual(planner._missing(self.db, self.now), 0)  # its own are still waiting
        self.db.execute("""INSERT INTO ops.fetch_jobs(lane,family,entity_type,entity_id,run_after)
                           SELECT 'details','events','match',900000+n,%s FROM generate_series(1,%s) n""", (self.now, planner.MISSED_YIELDS))
        self.assertEqual(self.due(), 0)

    def test_d8_d9_what_is_not_asked(self):
        self.played()
        self.pass_time(3)
        for change, asked, rows in (
            ("DELETE FROM core.provider_ids WHERE entity_type='match'", 0, 4),
            ("UPDATE core.matches SET status='canceled'", 0, 4),
            ("""INSERT INTO ops.family_provenance(match_id,family,provider) SELECT match_id,family,'opta' FROM ops.family_state WHERE family='network'
                ON CONFLICT(match_id,family) DO UPDATE SET provider='opta'""", 3, 3),
        ):
            with self.db.transaction(force_rollback=True):
                self.db.execute(change)
                self.db.execute("DELETE FROM ops.missing_match_data WHERE NOT family::text=ANY(%s)", (list(PATHS),))
                self.assertEqual((planner._missing(self.db, self.now), self.db.execute("SELECT count(*) FROM ops.missing_match_data").fetchone()[0]), (asked, rows), change)
        for state in ("pending", "failed"):
            with self.db.transaction(force_rollback=True):
                self.db.execute("DELETE FROM ops.missing_match_data WHERE NOT family::text=ANY(%s)", (list(PATHS),))
                planner.enqueue(self.db, "backfill", "network", entity_type="match", entity_id=self.mid("m_aaaaaa"), run_after=self.now + timedelta(days=1))
                self.db.execute("UPDATE ops.fetch_jobs SET state=%s WHERE family='network' AND state='pending'", (state,))
                self.assertEqual(planner._missing(self.db, self.now), 3, state)

    def test_d10_the_past_is_due_once_or_written_down(self):
        self.played()
        self.db.execute("DELETE FROM ops.missing_match_data")
        self.db.execute("DELETE FROM ops.family_state WHERE NOT family::text=ANY(%s)", (list(PATHS),))
        past = PAST.read_text(encoding="utf-8")
        for kickoff, asked, change, written, due in (
            ("35 days", "2 hours", None, 4, 4),
            ("35 days", "20 days", None, 4, 0),
            ("200 days", "2 hours", None, 0, 0),
            ("35 days", "2 hours", "UPDATE core.competition_seasons SET archive_key='test:1'", 0, 0),
        ):
            with self.subTest(kickoff=kickoff, asked=asked, change=change), self.db.transaction(force_rollback=True):
                self.db.execute("UPDATE core.matches SET kickoff_at=now()-%s::interval", (kickoff,))
                self.db.execute("UPDATE ops.family_state SET last_attempt_at=now()-%s::interval+%s::interval", (kickoff, asked))
                if change:
                    self.db.execute(change)
                self.db.execute(past)
                self.assertEqual((len(self.missing()), planner._missing(self.db, self.now)), (written, due))
                self.db.execute(past)  # twice: the same
                self.assertEqual(len(self.missing()), written)
        # Asked once more and refused again: no other request, the match is too old.
        self.db.execute("UPDATE core.matches SET kickoff_at=now()-interval '35 days'")
        self.db.execute("UPDATE ops.family_state SET last_attempt_at=now()-interval '35 days'+interval '2 hours'")
        self.db.execute(past)
        self.assertEqual(self.round(), sorted(PATHS))
        self.assertEqual({(reason, n, wait) for reason, n, wait in self.missing().values()}, {("unavailable", 2, None)})

    def test_d11_with_nothing_due_a_round_costs_nothing(self):
        self.played()
        self.db.execute("DELETE FROM ops.missing_match_data")
        self.copies(12500, "NULL")
        taken = []
        for _ in range(5):
            start = time.perf_counter()
            self.assertEqual(self.due(), 0)
            taken.append((time.perf_counter() - start) * 1000)
        print(f"D11: {min(taken):.0f} ms at best, {max(taken):.0f} ms at worst")
        self.assertLess(min(taken), 20)

    def copies(self, count, due):
        """`count` more finished matches, one a minute before the first, that lack the four analytics."""
        x = self.db.execute
        x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date,kickoff_at)
             SELECT 100000+n, m.competition_season_id, m.season_id, 'pitchapi', 'finished', m.home_team_id, m.away_team_id, 1, 0,
                    (m.kickoff_at - n * interval '1 minute')::date, m.kickoff_at - n * interval '1 minute'
             FROM core.matches m, generate_series(1,%s) n WHERE m.id=%s""", (count, self.mid("m_aaaaaa")))
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) SELECT 'match','pitchapi','m_x'||id,id FROM core.matches WHERE id>100000")
        x(f"""INSERT INTO ops.missing_match_data(match_id,family,reason,requests,next_request_at)
              SELECT m.id, f::ops.fetch_family, 'unavailable', 1, {due} FROM core.matches m, unnest(%s::text[]) f WHERE m.id>100000""", (list(PATHS),))
        for table in ("core.matches", "core.provider_ids", "ops.missing_match_data", "ops.fetch_jobs"):
            x("ANALYZE " + table)

    def test_d12_what_was_asked_late_is_due_once_too(self):
        self.played()
        self.db.execute("DELETE FROM ops.missing_match_data")
        self.db.execute("UPDATE core.matches SET kickoff_at=now()-interval '50 days'")
        self.db.execute("UPDATE ops.family_state SET last_attempt_at=now()-interval '48 days'")
        self.db.execute(PAST.read_text(encoding="utf-8"))
        # A family that is not one of the four stays written down.
        self.db.execute("""INSERT INTO ops.missing_match_data(match_id,family,reason,requests) VALUES(%s,'events','unavailable',1)
                           ON CONFLICT(match_id,family) DO UPDATE SET reason='unavailable',requests=1,next_request_at=NULL""", (self.mid("m_aaaaaa"),))
        self.assertEqual((self.due(), len(self.missing())), (0, 4))
        late = LATE.read_text(encoding="utf-8")
        self.db.execute(late)
        # The source has the team figures by now: their row goes. The three others were asked for the last time.
        del self.api.errors["/matches/m_aaaaaa/advanced"]
        self.api.routes["/matches/m_aaaaaa/advanced"] = {"teams": [{"team": base.HOME, "shots": {}, "passing": {"passes": 400}}]}
        self.assertEqual(self.round(), sorted(PATHS))
        self.assertEqual(self.missing(), dict.fromkeys(("advanced_players", "network", "heatmaps"), ("unavailable", 2, None)))
        self.assertEqual(self.missing(["events"]), {"events": ("unavailable", 1, None)})
        self.db.execute(late)  # twice: nothing more
        self.assertEqual(self.round(), [])


if __name__ == "__main__":
    unittest.main()
