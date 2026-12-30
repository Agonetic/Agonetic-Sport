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
from unittest import mock

import test_worker as base
from test_normalize import items, real, zeroed_players, zeroed_sheet
from test_worker import DSN, LIGUE1, details, match, planner
from vega import normalize
from vega.jobs import DETAIL_FAMILIES, EXPECTED_FAMILIES

PATHS = {"advanced": "/advanced", "advanced_players": "/advanced/players", "network": "/advanced/network", "heatmaps": "/heatmaps"}
SHEETS = {"team_stats": "/stats", "player_stats": "/players", "player_halves": "/players/halves"}
HOUR = timedelta(hours=1)
PAST = Path(__file__).resolve().parents[1] / "sql/286_missing_match_data_past.sql"
LATE = PAST.with_name("288_missing_match_data_asked_late.sql")
BLANK = PAST.with_name("307_unfollowed_matches_blank.sql")


@unittest.skipUnless(DSN, "requires dedicated local vega_v2_worker_test DB")
class MissingDataTest(unittest.TestCase):
    setUpClass = classmethod(base.WorkerTest.setUpClass.__func__)
    tearDownClass = classmethod(base.WorkerTest.tearDownClass.__func__)
    drain, mid, at = base.WorkerTest.drain, base.WorkerTest.mid, base.WorkerTest.at

    def setUp(self):
        base.WorkerTest.setUp(self)
        self.at(self.now)
        self.drain()

    def played(self, key="m_aaaaaa", ago=2 * HOUR, sheets=None):
        """A match read whole at its final whistle, `ago` after its kick-off. The source does not have the four analytics yet."""
        item = match(key, self.now - ago, "finished", (3, 1))
        self.api.routes["/matches/" + key] = item
        self.api.routes.update(details(key) | (sheets or {}))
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

    def round(self, families=PATHS):
        """One round of the planner, then the worker: the analytics asked."""
        self.at(self.now)
        self.api.calls.clear()
        self.drain()
        return sorted(family for family, path in families.items() if any(call.endswith("m_aaaaaa" + path) for call in self.api.calls))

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

    def sheets(self, kind="real", key="m_aaaaaa"):
        """A real match (Orenburg – CSKA) as the source's three sheets give it, by what it followed (section 5): {path: body}."""
        ours = {"t_2Mlwuk": base.HOME, "t_1LtiUA": base.AWAY}
        stats, players, halves = real("stats"), real("players"), real("players_halves")["players"]
        stats.update({side: ours[stats[side]["id"]] for side in ("home_team", "away_team")}, match_id=key)
        for entry in players + halves:
            entry["team_id"] = ours[entry["team_id"]]["id"]
        # That match had no goal. One is given to its first player, for a goal is what an empty sheet still knows.
        next(f for g in players[0]["stats"] for f in g["stats"].values() if f["key"] == "goals")["stat"]["value"] = 1
        cards, known = ("yellow_cards", "red_cards"), ("minutes_played", "goals", "assists")
        if kind in ("zeros", "part"):  # not followed; `part`: with the expected goals of the first minutes
            more = ("expected_goals",) if kind == "part" else ()
            zeroed_sheet(stats, keep=cards + more), zeroed_players(players, keep=known + more), zeroed_players(halves)
        elif kind == "ball":  # shots, but nobody had the ball; empty halves
            zeroed_sheet(stats, periods=("FirstHalf", "SecondHalf")), zeroed_players(halves)
            for key, figure in (("BallPossesion", "0"), ("aerials_won", "13 (0%)")):
                for item in items(stats, "All", key):
                    item.update(home=figure, away=figure)
        elif kind == "half":  # the second half was not followed
            zeroed_sheet(stats, periods=("SecondHalf",)), zeroed_players(halves, period="SecondHalf")
        elif kind == "shotless":  # one side without a shot
            for key, home, away in (("BallPossesion", "20", "80"), ("total_shots", "0", "28")):
                for item in items(stats, "All", key):
                    item.update(home=home, away=away)
        elif kind == "cards":  # nothing but the cards, the minutes and the goals
            for group in (g for period in stats["periods"] for g in period["groups"]):
                group["items"] = [item for item in group["items"] if item["key"] in cards]
            for group in (g for entry in players + halves for part in entry.get("periods", [entry]) for g in part["stats"]):
                group["stats"] = {name: f for name, f in group["stats"].items() if f["key"] in known}
        return {f"/matches/m_aaaaaa{path}": body for path, body in zip(SHEETS.values(), (stats, players, {"players": halves}))}

    def figures(self):
        """What the base holds: the teams' shots, possession, yellow cards and xG; the players' minutes, goals and touches, match then halves."""
        return [[tuple(row) for row in self.db.execute(q, (self.mid("m_aaaaaa"),)).fetchall()] for q in (
            """SELECT total_shots, possession_pct::int, yellow_cards, xg::numeric(4,2)::text FROM core.team_match_stats s JOIN core.matches m
               ON m.id=s.match_id WHERE match_id=%s AND period='all' ORDER BY team_id=m.home_team_id DESC""",
            "SELECT sum(minutes_played), sum(goals), sum(touches), count(touches) > 0 FROM core.player_match_stats WHERE match_id=%s",
            "SELECT sum(touches), count(touches) > 0 FROM core.player_match_half_stats WHERE match_id=%s")]

    ZEROS = [[(None, None, 7, None), (None, None, 4, None)], [(1980, 1, None, False)], [(None, False)]]
    FOLLOWED = [[(13, 40, 7, "1.09"), (12, 60, 4, "0.62")], [(1980, 1, 1011, True)], [(913, True)]]

    def test_d19_zeros_at_the_whistle_the_figures_two_hours_later(self):
        self.played(sheets=self.sheets("zeros"))
        self.assertEqual(self.figures(), self.ZEROS)
        self.assertEqual(self.missing(SHEETS), dict.fromkeys(SHEETS, ("empty", 1, 2)))
        # Still zeros two hours later: once more, ten hours after.
        self.pass_time(2.1)
        self.assertEqual(self.round(SHEETS), sorted(SHEETS))
        self.assertEqual((self.figures(), self.missing(SHEETS)), (self.ZEROS, dict.fromkeys(SHEETS, ("empty", 2, 10))))
        self.api.routes.update(self.sheets())
        self.pass_time(10.1)
        self.assertEqual(self.round(SHEETS), sorted(SHEETS))
        self.assertEqual((self.figures(), self.missing(SHEETS)), (self.FOLLOWED, {}))

    def test_d20_zeros_after_the_figures_are_refused(self):
        self.played(sheets=self.sheets())
        before = self.figures(), self.db.execute("SELECT revision FROM core.matches").fetchall()
        self.assertEqual(before[0], self.FOLLOWED)
        self.api.routes.update(self.sheets("zeros"))
        for family in SHEETS:
            planner.enqueue_or_revive(self.db, "details", family, entity_type="match", entity_id=self.mid("m_aaaaaa"), run_after=self.now)
        self.assertEqual(self.round(SHEETS), sorted(SHEETS))
        self.assertEqual((self.figures(), self.db.execute("SELECT revision FROM core.matches").fetchall()), before)
        self.assertEqual(self.missing(SHEETS), {})
        refused = self.db.execute("SELECT DISTINCT family::text, error_code FROM ops.parse_failures WHERE family::text=ANY(%s) ORDER BY 1", (list(SHEETS),))
        self.assertEqual(refused.fetchall(), [(family, "EMPTY_AFTER_OBSERVATION") for family in sorted(SHEETS)])

    def test_d21_d22_the_matches_stored_before_are_healed_and_no_other(self):
        self.played()
        kinds = ("zeros", "part", "ball", "half", "real", "shotless", "cards")
        self.copies(2 * len(kinds), "NULL")
        # Each kind of answer in two matches: one read by the former collector, which took zeros for figures, one by this one.
        former, ours = ({kind: 100001 + n + shift for n, kind in enumerate(kinds)} for shift in (0, len(kinds)))

        def read(matches):
            for kind, mid in matches.items():
                for family, source, body in zip(SHEETS, ("stats", "players", "players_halves"), self.sheets(kind).values()):
                    self.worker.store.save_family(mid, family, normalize.normalize_family(source, body))

        def rows(mid):
            """A match's three sheets, but what names or dates them."""
            return [self.db.execute(f"SELECT to_jsonb(s) - 'match_id' - 'updated_at' FROM core.{table} s WHERE match_id=%s ORDER BY 1",
                                    (mid,)).fetchall() for table in ("team_match_stats", "player_match_stats", "player_match_half_stats")]

        def versions():
            """{table: {match: the versions of its rows}}"""
            return {table: dict(self.db.execute(f"SELECT {key}, array_agg(xmin::text ORDER BY xmin::text) FROM core.{table} GROUP BY 1").fetchall())
                    for table, key in (("matches", "id"), *((f"{t}_stats", "match_id") for t in ("team_match", "player_match", "player_match_half")))}

        def queued():
            return [self.db.execute(q).fetchall() for q in (
                "SELECT scope_kind::text, count(*), sum(revision) FROM ops.dirty_scopes GROUP BY 1",
                "SELECT resource_kind::text, count(*), sum(version) FROM ops.resource_versions GROUP BY 1 ORDER BY 1",
                """SELECT match_id, family::text, reason, requests, round(extract(epoch FROM next_request_at - now()) / 3600)::int
                   FROM ops.missing_match_data ORDER BY 1, 2""")]

        with mock.patch.multiple(normalize, unfollowed_period=lambda rows: False, _unfollowed_players=lambda rows: False):
            read(former)
        self.assertEqual({row[0]["total_shots"] for row in rows(former["zeros"])[0]}, {0})
        for table in ("missing_match_data", "dirty_scopes"):
            self.db.execute("DELETE FROM ops." + table)
        blank, before = BLANK.read_text(encoding="utf-8"), versions()
        self.db.execute(blank)
        healed, asked = versions(), queued()
        four = sorted(kinds[:4])
        self.assertEqual({table: sorted(kind for kind, mid in former.items() if before[table][mid] != healed[table][mid]) for table in healed},
                         {"matches": four, "team_match_stats": four, "player_match_stats": ["part", "zeros"], "player_match_half_stats": four})
        self.assertEqual({mid for table in healed for mid in healed[table] if before[table][mid] != healed[table][mid]}, {former[kind] for kind in four})
        # The edition is calculated again. The sheets left without a figure are asked for once more, in two hours: until the Deploy
        # ends, the collector that runs is the former one.
        self.assertEqual(asked[0], [("competition_season", 1, 1)])
        self.assertEqual(asked[2], [(former[kind], family, "empty", 1, 2) for kind, families in
                                    (("zeros", sorted(SHEETS)), ("part", sorted(SHEETS)), ("ball", ["player_halves"])) for family in families])
        self.db.execute(blank)  # twice: nothing more
        self.assertEqual((versions(), queued()), (healed, asked))
        # The same rows as the collector's own.
        read(ours)
        for kind in kinds:
            self.assertEqual(rows(former[kind]), rows(ours[kind]), kind)
        self.assertEqual({(mid - 100001) % len(kinds) for mid, *_ in queued()[2]}, {0, 1, 2})
        self.pass_time(2.1)
        self.assertEqual(self.due(), 2 * len(asked[2]))


if __name__ == "__main__":
    unittest.main()
