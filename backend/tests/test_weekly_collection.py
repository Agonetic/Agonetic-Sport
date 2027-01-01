"""Public worker entry point, real normalizers and PG18. No paid calls."""

from datetime import datetime, timedelta, timezone
import unittest
import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from test_worker import DSN, FakeApi, LIGUE1, HOME, AWAY, match, details
from template_base import fresh
from vega.pitchapi import PitchClient
from vega.store import Store, connect_local
from vega.worker import Worker

UTC = timezone.utc
DUE = datetime(2028, 1, 2, 6, 15, tzinfo=UTC)
LEAGUE = "/leagues/l_aaaaaa/matches"
A, B = "m_aaaaaa", "m_bbbbbb"


class Feed(FakeApi):
    def __init__(self):
        super().__init__()
        self.calendars = {}
        self.reads = []
        self.throttle = None

    def __call__(self, request, timeout):
        u = urlparse(request.full_url)
        path = u.path.removeprefix("/v1")
        params = parse_qs(u.query)
        self.reads.append((path, params))
        if path == self.throttle:
            self.throttle = None
            return 429, {"Retry-After": "120"}, b'{"error":{"code":"RATE_LIMIT_EXCEEDED"}}'
        if path == LEAGUE and "season" in params:
            self.routes[path] = self.calendars[params["season"][0]]
        return super().__call__(request, timeout)


@unittest.skipUnless(DSN, "disposable worker database")
class Weekly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = connect_local(DSN)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        type(self).db = fresh(DSN, self.db)
        self.api = Feed()
        self.now = DUE
        self.x = self.db.execute
        self.x("""SET ROLE vega_collect;
            INSERT INTO core.countries(code) VALUES('FRA') ON CONFLICT DO NOTHING;
            INSERT INTO core.seasons(id,label) VALUES (2027,'2027/2028');
            SELECT core.ensure_season_partitions(2027);
            INSERT INTO core.competitions(id,name,country_code) VALUES (71,'Ligue 1','FRA');
            INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES (40,71,2027,'2027/2028');
            INSERT INTO core.teams(id,name) VALUES (35,'Home FC'),(36,'Away FC');
            INSERT INTO core.matches(id,season_id,competition_season_id,source,status,kickoff_at,match_date,home_team_id,away_team_id,home_score,away_score)
            VALUES (70,2027,40,'opta','finished','2027-09-11 17:00+00','2027-09-11',35,36,2,1);
            INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
            VALUES ('competition','pitchapi','l_aaaaaa',71,true),('team','pitchapi','t_aaaaaa',35,true),
                   ('team','pitchapi','t_bbbbbb',36,true),('match','opta','key70',70,true);
            INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (70,'summary','opta'),(70,'team_stats','opta');
            INSERT INTO core.match_coverage(season_id,match_id,team_stats) VALUES (2027,70,'ok');
            INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,passes) VALUES
                (2027,70,35,'all',500),(2027,70,36,'all',400);
            INSERT INTO ops.family_state(match_id,family,status,last_attempt_at) VALUES (70,'momentum','unavailable',now()-interval '1 year')""")
        self.labels = ["2027/2028"]
        self.api.routes["/leagues"] = {
            "leagues": [dict(LIGUE1, seasons=self.labels), {"id": "l_1XsMdH", "name": "Excluded", "seasons": ["2027"]}]
        }
        self.played = match(A, datetime(2027, 9, 11, 17, tzinfo=UTC), "finished", (2, 1), season=self.labels[0])
        self.future = match(
            B, datetime(2028, 2, 11, 16, tzinfo=UTC), "not_started", season=self.labels[0], home=AWAY, away=HOME
        )
        self.items = [self.played, self.future]
        self.api.calendars[self.labels[0]] = {"league": dict(LIGUE1, season=self.labels[0]), "matches": self.items}
        self.api.routes["/matches/" + A] = self.played
        self.api.routes.update(details(A))
        self.api.errors["/matches/" + A + "/advanced/network"] = 404, "ANALYTICS_UNAVAILABLE"

    def run_batch(self, limit=80, **options):
        from vega.weekly import advance

        client = PitchClient("pk_test_synthetic", interval=0, retries=0, transport=self.api, sleep=lambda _: None)
        return advance(Worker(Store(self.db), client, lanes=("backfill",), clock=lambda: self.now), limit=limit, **options)

    def test_deployed_worker_starts_a_supervised_reader_with_the_existing_plan(self):
        from vega import worker
        stack = (Path(__file__).resolve().parents[2] / "infra/aws/worker.yaml").read_text()

        def command(task):
            block = stack.split(f"\n  {task}:\n", 1)[1]
            return [x.strip(" '") for x in re.search(r"\n          Command: \[(.*)\]\n", block)[1].split(", ")]

        for task in ("DailyTask", "BackfillTask"):
            self.assertNotIn("--weekly-from", command(task))
        args = command("WorkerTask")
        self.assertIn("--weekly-from", args)
        env = dict(V2_DATABASE_URL=DSN, PITCHAPI_API_KEY="pk_test_synthetic",
                   VEGA_DAILY_CLUSTER="test", VEGA_DAILY_TASK_DEFINITION="test",
                   VEGA_DAILY_SUBNETS="test", VEGA_DAILY_SECURITY_GROUPS="test",
                   PYTHONPATH=os.pathsep.join(sys.path), PATH=os.environ["PATH"])
        # Drive the actual production arguments through the parent, isolating all network work.
        children = []

        def start(parent, **kw):
            children.append(parent.weekly_process.command)

        with patch.dict(os.environ, env, clear=True), patch.object(worker.Worker, "run", start):
            self.assertEqual(worker.main(args), 0)
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0][1:], ["-m", "vega.weekly", "--first-season", "2021"])
        # A concurrent historical reader blocks all external calls even if run on Sunday.
        self.x("SELECT pg_advisory_lock(hashtextextended('vega_v2_backfill_planner',0))")
        try:
            run = subprocess.run([*children[0], "--limit", "1"], env=env, capture_output=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIsNone(json.loads(run.stdout))
        finally:
            self.x("SELECT pg_advisory_unlock(hashtextextended('vega_v2_backfill_planner',0))")
        for extra in (["--until-idle"], ["--lanes", "backfill"], ["--max-requests", "1"], ["--side-work", "once"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                worker.main(["--weekly-from", "2021", *extra])

    def test_current_plan_skips_older_native_labels_on_both_catalogue_reads_and_resume(self):
        self.labels.extend(["2009/2010", "2020", "2020/2021", "2021", "2021/2022", "2029/2030"])
        for label in self.labels[1:]:
            self.api.calendars[label] = {"league": dict(LIGUE1, season=label), "matches": []}
        self.run_batch(limit=1, first_season=2021)
        self.labels.append("2019")
        self.run_batch(first_season=2021)
        self.assertCountEqual([q["season"][0] for p, q in self.api.reads if p == LEAGUE],
                              ["2027/2028", "2021", "2021/2022", "2029/2030"])
        self.assertEqual(self.x("SELECT count(*) FROM ops.weekly_editions").fetchone()[0], 4)
        self.assertEqual(self.x("SELECT finished_at IS NOT NULL,problem FROM ops.weekly_cycles").fetchone(), (True, None))
        self.assertEqual(self.api.calls.count("/leagues"), 2)

    def test_resumed_cycle_forgets_pending_fixtures_of_withdrawn_countries(self):
        self.run_batch(limit=1)
        for country in ("JPN", "NZL", "NZ", "SE", "CY", "KZ", "JP", "IN", "KR", "CN", "TH", "SI",
                        "BO", "CL", "PY", "PE", "VE", "ZA", "EG", "LV"):
            self.x("""INSERT INTO ops.weekly_editions(sunday,league,native_label,country)
                      SELECT sunday,%s,'2029',%s FROM ops.weekly_cycles""", ("l_new" + country, country))
        self.x("""INSERT INTO ops.weekly_fixtures(sunday,league,native_label,match_key,remaining)
                  SELECT sunday,'l_newJPN','2029','m_jjjjjj',ARRAY['summary'] FROM ops.weekly_cycles""")
        self.run_batch()
        self.assertFalse([p for p, q in self.api.reads if 'l_new' in p or 'm_jjjjjj' in p])
        self.assertFalse(self.x("SELECT league FROM ops.weekly_editions WHERE league LIKE 'l_new%'").fetchall())
        self.assertEqual(self.x("SELECT finished_at IS NOT NULL,problem FROM ops.weekly_cycles").fetchone(), (True, None))

    def test_resumed_cycle_cannot_request_an_edition_outside_the_subscription(self):
        self.labels.append("2018")
        self.run_batch(limit=1)
        self.run_batch(first_season=2021)
        self.assertFalse(any("2018" in q.get("season", []) for _, q in self.api.reads))
        self.assertEqual(self.x("SELECT problem FROM ops.weekly_editions WHERE native_label='2018'").fetchone(),
                         ("OUTSIDE_PLAN",))
        self.assertTrue(self.x("SELECT finished_at IS NOT NULL FROM ops.weekly_cycles").fetchone()[0])

    def test_calendar_first_resume_and_no_duplicate_even_next_week(self):
        self.now -= timedelta(seconds=1)
        self.run_batch()
        self.assertFalse(self.api.reads)
        self.now = DUE
        self.run_batch(limit=1)
        self.assertEqual(self.api.calls, ["/leagues"])
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 1)
        self.run_batch(limit=1)
        self.assertEqual(self.api.reads[-1], (LEAGUE, {"season": self.labels, "status": ["all"]}))
        self.assertEqual(
            self.x("SELECT entity_id FROM core.provider_ids WHERE provider_key=%s AND is_current", (A,)).fetchone(),
            (70,),
        )
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 2)
        self.run_batch(limit=4)
        self.run_batch()
        self.assertEqual(self.api.calls[-1], "/leagues")
        self.assertEqual(len([s for s in self.api.calls if s.startswith("/matches/")]), 13)
        self.assertFalse(any(B in s for s in self.api.calls))
        self.assertEqual(
            self.x("SELECT count(*) FROM core.match_momentum WHERE season_id=2027 AND match_id=70").fetchone()[0], 1
        )
        stats = (
            "SELECT passes,xg,xmin::text FROM core.team_match_stats WHERE season_id=2027 AND match_id=70 AND team_id=35"
        )
        before = self.x(stats).fetchone()
        self.assertEqual(before[:2], (500, 1.25))
        jobs = self.x("SELECT lane,family,entity_id,attempts FROM ops.fetch_jobs ORDER BY id").fetchall()
        self.assertFalse(any(j[0] == "backfill" for j in jobs), jobs)
        attempts = len(self.api.reads)
        self.run_batch()
        self.assertEqual(len(self.api.reads), attempts)
        self.now += timedelta(days=7)
        self.run_batch()
        self.assertEqual(self.x(stats).fetchone(), before)
        self.assertEqual(
            self.x("SELECT lane,family,entity_id,attempts FROM ops.fetch_jobs ORDER BY id").fetchall(), jobs
        )
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 2)
        self.assertEqual(self.api.calls.count("/matches/" + A + "/advanced/network"), 2)
        self.assertEqual(
            self.x("SELECT count(*) FROM ops.weekly_cycles WHERE finished_at IS NOT NULL").fetchone()[0], 2
        )

    def test_live_and_backfill_have_priority_then_throttle_survives_restart(self):
        with connect_local(DSN) as other:
            other.execute("SELECT pg_advisory_lock(hashtextextended('vega_v2_backfill_planner',0))")
            self.run_batch()
            self.assertFalse(self.api.calls)
        self.x(
            "INSERT INTO ops.fetch_jobs(lane,family,entity_type,entity_id,run_after) VALUES('score','summary','match',70,%s)",
            (DUE,),
        )
        self.run_batch()
        self.assertFalse(self.api.calls)
        self.x("DELETE FROM ops.fetch_jobs")
        self.api.throttle = LEAGUE
        self.run_batch()
        self.now += timedelta(seconds=119)
        self.run_batch()
        self.assertEqual(len(self.api.reads), 2)
        self.now += timedelta(seconds=2)
        self.run_batch()
        self.assertEqual(self.api.calls.count(LEAGUE), 1)
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 2)

    def test_access_denial_is_open_not_missing(self):
        self.api.errors[LEAGUE] = 403, "PLAN_UPGRADE_REQUIRED"
        self.run_batch()
        self.assertEqual(
            self.x("SELECT problem, checked_at FROM ops.weekly_editions").fetchone(), ("PLAN_UPGRADE_REQUIRED", None)
        )
        self.assertFalse(any("/matches/" in s for s in self.api.calls))
        self.assertEqual(self.api.calls.count(LEAGUE), 1)

    def test_new_and_old_editions_removals_equal_volume_and_late_fields(self):
        self.labels.extend(["2018", "2028/2029"])
        for label in self.labels[1:]:
            self.api.calendars[label] = {"league": dict(LIGUE1, season=label), "matches": []}
        self.run_batch()
        self.assertCountEqual([q["season"][0] for p, q in self.api.reads if p == LEAGUE], self.labels)
        self.assertEqual(self.api.calls.count("/matches/" + A + "/stats"), 1)
        self.now += timedelta(days=7)
        self.items[1] = dict(self.future, id="m_cccccc", date="2028-03-14", time_utc="2028-03-14T19:00:00Z")
        self.api.routes["/matches/" + A + "/stats"]["periods"][0]["groups"][0]["items"].append(
            {"key": "total_shots", "home": "11", "away": "9", "format_type": "integer"}
        )
        del self.api.errors["/matches/" + A + "/advanced/network"]
        self.run_batch()
        self.assertEqual(
            self.x(
                "SELECT total_shots,passes FROM core.team_match_stats WHERE season_id=2027 AND match_id=70 AND team_id=35"
            ).fetchone(),
            (11, 500),
        )
        self.assertEqual(
            self.x("SELECT count(*) FROM core.provider_ids WHERE provider_key=%s AND is_current", (B,)).fetchone()[0], 1
        )
        self.assertEqual(
            self.x(
                "SELECT removed FROM ops.weekly_editions WHERE native_label=%s ORDER BY sunday DESC LIMIT 1",
                (self.labels[0],),
            ).fetchone()[0],
            1,
        )
        self.assertFalse(self.x("SELECT 1 FROM core.provider_ids WHERE provider_key='l_1XsMdH'").fetchone())
        self.now += timedelta(days=7)
        self.api.routes["/matches/" + A + "/stats"]["periods"] = []
        self.run_batch()
        self.assertEqual(
            self.x(
                "SELECT total_shots,xg FROM core.team_match_stats WHERE season_id=2027 AND match_id=70 AND team_id=35"
            ).fetchone(),
            (11, 1.25),
        )

    def test_shootout_conflict_holds_identity_and_does_not_read_details(self):
        self.x("UPDATE core.matches SET home_penalty_score=4,away_penalty_score=1 WHERE id=70")
        self.played.update(score_penalty_home=5, score_penalty_away=3)
        self.run_batch()
        self.assertFalse(any("/matches/" in s for s in self.api.calls))
        self.assertEqual(
            self.x("SELECT home_penalty_score,away_penalty_score FROM core.matches WHERE id=70").fetchone(), (4, 1)
        )
        self.assertFalse(self.x("SELECT 1 FROM core.provider_ids WHERE provider_key=%s", (A,)).fetchone())
        self.assertEqual(self.x("SELECT held FROM ops.weekly_editions").fetchone()[0], 1)

    def test_paris_summer_and_no_catchup_before_first_sunday(self):
        self.now = datetime(2028, 7, 1, 16, tzinfo=UTC)
        self.run_batch()
        self.now = datetime(2028, 7, 2, 5, 14, tzinfo=UTC)
        self.run_batch()
        self.assertFalse(self.api.calls)
        self.now += timedelta(minutes=1)
        self.run_batch(limit=1)
        self.assertEqual(self.api.calls, ["/leagues"])

    def test_published_statistics_are_independent_of_arrival_order(self):
        from vega.panna.ingest import _mark_family_opta

        self.run_batch()
        self.assertEqual(
            self.x(
                "SELECT count(*) FROM ops.stat_observations WHERE match_id=70 AND family='team_stats' AND team_id=35"
            ).fetchone()[0],
            2,
        )
        with self.db.transaction():
            self.x(
                "UPDATE core.team_match_stats SET xg=NULL,passes=510 WHERE season_id=2027 AND match_id=70 AND team_id=35"
            )
            _mark_family_opta(self.db, {(70, 2027)}, ("team_stats",))
        self.assertEqual(
            self.x(
                "SELECT xg,passes FROM core.team_match_stats WHERE season_id=2027 AND match_id=70 AND team_id=35"
            ).fetchone(),
            (1.25, 510),
        )

    def test_prior_wrong_identity_is_held_even_if_the_total_number_is_unchanged(self):
        self.run_batch()
        self.now += timedelta(days=7)
        self.played.update(home_team=AWAY, away_team=HOME)
        self.run_batch()
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 2)
        self.assertEqual(self.x("SELECT home_team_id,away_team_id FROM core.matches WHERE id=70").fetchone(), (35, 36))
        self.assertEqual(self.api.calls.count("/matches/" + A + "/stats"), 1)
        self.assertEqual(
            self.x(
                "SELECT problem FROM ops.weekly_fixtures WHERE match_key=%s ORDER BY sunday DESC LIMIT 1", (A,)
            ).fetchone()[0],
            "IDENTITY_CONFLICT",
        )

    def test_coverage_and_time_are_reported_for_each_replayed_edition(self):
        from vega.weekly import report

        self.run_batch(limit=3)
        recorded = report(self.db, self.now + timedelta(days=8))
        self.assertTrue(recorded["late"])
        self.assertEqual(recorded["editions"][0]["expected"], 13)
        self.assertEqual(recorded["editions"][0]["checked"], 1)
        self.run_batch()
        edition = report(self.db, self.now)["editions"][0]
        self.assertEqual(
            (edition["checked"], edition["unavailable"], edition["linked"], edition["created"]), (13, 1, 1, 1)
        )
        self.assertEqual(edition["complete"], 0)
        self.assertGreater(edition["written"], 0)

    def test_equal_stats_from_panna_are_protected_when_pitch_changes(self):
        from vega.panna.ingest import _mark_family_opta

        self.run_batch()
        with self.db.transaction():
            _mark_family_opta(
                self.db,
                {(70, 2027)},
                ("team_stats",),
                observations=(["match_id", "team_id", "period", "xg"], [(70, 35, "all", 1.25)]),
            )
        self.now += timedelta(days=7)
        stats = self.api.routes["/matches/" + A + "/stats"]["periods"][0]["groups"][0]["items"]
        for item in stats:
            if item.get("home") in ("1.25", 1.25):
                item["home"] = "1.50"
        self.run_batch()
        self.assertEqual(
            self.x(
                "SELECT xg FROM core.team_match_stats WHERE season_id=2027 AND match_id=70 AND team_id=35"
            ).fetchone()[0],
            1.25,
        )
        self.assertEqual(
            self.x("""SELECT provider::text, measurements[array_position(fields,'xg')] FROM ops.stat_observations
            WHERE match_id=70 AND family='team_stats' AND team_id=35 ORDER BY 1""").fetchall(),
            [("opta", 1.25), ("pitchapi", 1.5)],
        )

    def test_partial_summary_and_stats_do_not_erase_a_published_match(self):
        self.x("DELETE FROM ops.family_provenance WHERE match_id=70")
        self.x("UPDATE core.matches SET source='pitchapi' WHERE id=70")
        self.x(
            "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES ('match','pitchapi',%s,70,true)",
            (A,),
        )
        self.run_batch()
        self.assertEqual(
            self.x(
                "SELECT xg FROM core.team_match_stats WHERE season_id=2027 AND match_id=70 AND team_id=35"
            ).fetchone()[0],
            1.25,
        )
        self.now += timedelta(days=7)
        self.api.routes["/matches/" + A] = dict(self.played, score_home=None, score_away=None)
        self.api.routes["/matches/" + A + "/stats"]["periods"][0]["groups"][0]["items"] = [
            {"key": "total_shots", "home": "11", "away": "9", "format_type": "integer"}
        ]
        self.run_batch()
        self.assertEqual(self.x("SELECT home_score,away_score FROM core.matches WHERE id=70").fetchone(), (2, 1))
        self.assertEqual(
            self.x(
                "SELECT total_shots,xg FROM core.team_match_stats WHERE season_id=2027 AND match_id=70 AND team_id=35"
            ).fetchone(),
            (11, 1.25),
        )
        self.assertEqual(
            self.x(
                "SELECT problem FROM ops.weekly_fixtures WHERE match_key=%s ORDER BY sunday DESC LIMIT 1", (A,)
            ).fetchone()[0],
            "SUMMARY_CONFLICT",
        )

    def test_other_rubrics_continue_after_missing_resource(self):
        self.api.errors["/matches/" + A + "/lineups"] = 404, "RESOURCE_NOT_FOUND"
        self.run_batch()
        self.assertIn("/matches/" + A + "/shots", self.api.calls)
        self.assertIn("/matches/" + A + "/h2h", self.api.calls)
        from vega.weekly import report

        row = report(self.db, self.now)["editions"][0]
        self.assertEqual((row["checked"], row["errors"]), (12, 1))

    def test_priority_does_not_drop_the_sunday_when_it_clears_on_monday(self):
        self.run_batch()
        self.now += timedelta(days=7)
        self.x(
            "INSERT INTO ops.fetch_jobs(lane,family,entity_type,entity_id,run_after) VALUES('score','summary','match',70,%s)",
            (self.now,),
        )
        self.run_batch()
        before = len(self.api.reads)
        self.now += timedelta(days=1)
        self.x("DELETE FROM ops.fetch_jobs")
        self.run_batch()
        self.assertGreater(len(self.api.reads), before)
        self.assertEqual(
            self.x("SELECT sunday FROM ops.weekly_cycles ORDER BY sunday DESC LIMIT 1").fetchone()[0],
            (self.now - timedelta(days=1)).date(),
        )

    def test_missing_dates_country_and_conflicting_keys_cannot_hide_a_moved_or_retired_match(self):
        self.run_batch()
        self.now += timedelta(days=7)
        self.items[1] = dict(self.future, id="m_cccccc")
        self.run_batch()
        self.assertEqual(
            self.x("SELECT withdrawn FROM ops.weekly_editions ORDER BY sunday DESC LIMIT 1").fetchone()[0], [B]
        )
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 2)

    def test_empty_after_success_and_shrunk_lists_preserve_valid_rows_and_flag_the_loss(self):
        path = "/matches/" + A + "/momentum"
        self.api.routes[path] = {"points": [{"minute": 1, "value": 0.5}, {"minute": 2, "value": 0.2}]}
        self.run_batch()
        observed = "SELECT count(*) FROM core.match_momentum WHERE season_id=2027 AND match_id=70"
        self.assertEqual(self.x(observed).fetchone()[0], 2)
        self.now += timedelta(days=7)
        self.api.routes[path]["points"].pop()
        self.run_batch()
        self.assertEqual(self.x(observed).fetchone()[0], 2)
        self.assertEqual(
            self.x("SELECT problem FROM ops.weekly_fixtures WHERE match_id=70 ORDER BY sunday DESC LIMIT 1").fetchone()[
                0
            ],
            "PARTIAL_LIST",
        )
        self.api.routes[path]["points"] = []
        self.now += timedelta(days=7)
        self.run_batch()
        self.assertEqual(self.x(observed).fetchone()[0], 2)

    def test_held_members_and_panna_priority_yield_then_resume_when_released(self):
        with connect_local(DSN) as other:
            other.execute("SELECT pg_advisory_lock(hashtextextended('vega_v2_panna_sync',0))")
            self.run_batch()
            self.assertFalse(self.api.calls)
        self.run_batch()
        self.assertEqual(self.api.calls.count(LEAGUE), 1)

    def test_unavailable_families_repeat_next_sunday_without_storing_an_empty_success(self):
        self.run_batch()
        self.assertEqual(
            self.x("SELECT network::text FROM core.match_coverage WHERE match_id=70 AND season_id=2027").fetchone()[0],
            "unavailable",
        )
        self.assertEqual(
            self.x(
                "SELECT outcome FROM ops.match_observations WHERE match_id=70 AND provider='pitchapi' AND family='events'"
            ).fetchone()[0],
            "empty",
        )

    def test_late_catalogue_additions_sprint_season_and_no_implicit_access_to_unverified_leagues(self):
        self.run_batch(limit=1)
        sprint = dict(
            LIGUE1, id="l_0eg6C9", name="Major League Soccer", country_code="USA", seasons=["2027", "2027/2028"]
        )
        self.x("INSERT INTO core.countries(code) VALUES('USA') ON CONFLICT DO NOTHING")
        self.api.routes["/leagues"]["leagues"].append(sprint)
        self.api.routes["/leagues/l_0eg6C9/matches"] = {"league": dict(sprint, season="2027"), "matches": []}
        self.run_batch()
        self.assertEqual(
            self.x("SELECT count(*) FROM ops.weekly_editions WHERE league='l_0eg6C9' AND new_league").fetchone()[0], 2
        )
        self.assertTrue(self.x("SELECT 1 FROM core.provider_ids WHERE provider_key='l_MLS27S'").fetchone())
        self.assertEqual(
            self.x(
                "SELECT count(*) FROM ops.weekly_editions WHERE league='l_0eg6C9' AND problem IS NOT NULL"
            ).fetchone()[0],
            1,
        )

    def test_calendar_season_can_be_on_every_fixture(self):
        del self.api.calendars[self.labels[0]]["league"]["season"]
        self.run_batch()
        self.assertEqual(self.x("SELECT problem,linked,created FROM ops.weekly_editions").fetchone(), (None, 1, 1))

    def test_conflicting_top_level_season_stops_the_edition(self):
        self.api.calendars[self.labels[0]]["season"] = "2024/2025"
        self.run_batch()
        self.assertEqual(self.x("SELECT problem FROM ops.weekly_editions").fetchone(), ("CALENDAR_IDENTITY_MISMATCH",))
        self.assertFalse(any("/matches/" in s for s in self.api.calls))

    def test_a_whole_sunday_without_a_worker_is_recovered_once(self):
        self.run_batch()
        self.now += timedelta(days=8)
        self.run_batch()
        self.run_batch()
        self.assertEqual(self.api.calls.count(LEAGUE), 2)
        self.assertEqual(
            self.x("SELECT max(sunday) FROM ops.weekly_cycles").fetchone()[0], (self.now - timedelta(days=1)).date()
        )

    def test_access_denial_cannot_be_turned_into_an_ordinary_parameter_error(self):
        self.api.errors[LEAGUE] = 403, "INVALID_PARAMETER"
        self.run_batch()
        self.now += timedelta(hours=1)
        self.run_batch()
        self.assertEqual(
            self.x("SELECT problem,finished_at FROM ops.weekly_cycles").fetchone(), ("HTTP_ACCESS_DENIED", None)
        )
        self.assertEqual(self.api.calls.count(LEAGUE), 1)

    def test_calendar_rejects_another_seasons_date_and_keeps_old_fixture(self):
        self.future.update(date="2031-02-11", time_utc="2031-02-11T16:00:00Z")
        self.run_batch()
        self.assertEqual(
            self.x("SELECT problem FROM ops.weekly_fixtures WHERE match_key=%s", (B,)).fetchone(), ("OUTSIDE_EDITION",)
        )
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 1)

    def test_hidden_partial_lists_and_remaining_controls_are_counted(self):
        from vega.weekly import report

        self.api.errors["/matches/" + A + "/lineups"] = 404, "RESOURCE_NOT_FOUND"
        self.run_batch()
        totals = report(self.db, self.now)
        sample = totals["editions"][0]
        self.assertEqual((sample["resolved"], sample["remaining"], sample["unresolved"]), (2, 1, 0))
        self.assertEqual((totals["calendars_read"], totals["calendars_expected"]), (1, 1))
        self.assertFalse(totals["verified"])
        self.assertEqual(sample["received"], sample["written"] + sample["unchanged"] + sample["retained"])

    def test_teams_are_enriched_by_half_without_replacing_all_or_inventing_zeros(self):
        stats = self.api.routes["/matches/" + A + "/stats"]["periods"]
        for period in ("FirstHalf", "SecondHalf"):
            stats.append(
                {
                    "period": period,
                    "groups": [{"items": [{"key": "total_shots", "format_type": "integer", "home": "3", "away": "4"}]}],
                }
            )
        self.run_batch()
        self.assertEqual(
            self.x("""SELECT count(*),sum(total_shots),sum(passes) FROM core.team_match_stats
            WHERE match_id=70 AND season_id=2027 AND period<>'all'""").fetchone(),
            (4, 14, None),
        )
        self.assertEqual(
            self.x(
                "SELECT sum(passes) FROM core.team_match_stats WHERE season_id=2027 AND match_id=70 AND period='all'"
            ).fetchone(),
            (900,),
        )

    def test_a_late_conflicting_summary_cannot_update_another_edition(self):
        self.x("DELETE FROM ops.family_provenance WHERE match_id=70")
        self.x("UPDATE core.matches SET source='pitchapi' WHERE id=70")
        self.x(
            "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES ('match','pitchapi',%s,70,true)",
            (A,),
        )
        self.api.routes["/matches/" + A] = dict(self.played, season="2031/2032")
        self.run_batch()
        self.assertEqual(
            self.x("SELECT problem FROM ops.weekly_fixtures WHERE match_key=%s", (A,)).fetchone(), ("SUMMARY_CONFLICT",)
        )

    def _protected_lists(self):
        self.played.update(score_home=0, score_away=0)
        self.x("""UPDATE core.matches SET home_score=0,away_score=0 WHERE id=70;
              INSERT INTO core.players(id,name) VALUES(81,'Synthetic Player');
              INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                VALUES ('player','pitchapi','p_aaaaaa',81,true);
              INSERT INTO ops.family_provenance(match_id,family,provider) VALUES
                (70,'events','opta'), (70,'shots','opta'), (70,'lineups','opta');
              UPDATE core.match_coverage SET events='ok',shots='ok',lineups='ok' WHERE season_id=2027 AND match_id=70;
              INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,shirt_number)
                VALUES(2027,70,35,81,true,12);
              INSERT INTO core.match_events(season_id,match_id,seq,team_id,player_id,event_type,minute,period)
                VALUES(2027,70,1,35,81,'yellow_card',45,'first_half');
              INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,outcome,minute,period,xg)
                VALUES(2027,70,1,35,81,'miss',55,'second_half',0.1)""")
        entry = dict(team_id=HOME["id"], player={"id": "p_aaaaaa"})
        self.api.routes["/matches/" + A + "/events"] = {
            "events": [dict(entry, event_type="YellowCard", minute=45, minute_added=3, period="FirstHalf")]
        }
        self.api.routes["/matches/" + A + "/shots"] = {
            "periods": [
                dict(
                    period="SecondHalf",
                    shots=[dict(entry, event_type="Miss", minute=55, expected_goals=0.1, is_inside_box=True)],
                )
            ]
        }

    def test_fill_only_the_same_observed_event_shot_and_starter_on_a_shared_match(self):
        from vega.panna.ingest import _replace_matches

        self._protected_lists()
        self.run_batch()
        event = "SELECT minute_added,xmin::text FROM core.match_events WHERE season_id=2027 AND match_id=70"
        shot = "SELECT is_inside_box,xg FROM core.shots WHERE season_id=2027 AND match_id=70"
        self.assertEqual(self.x(shot).fetchall(), [(True, 0.1)])
        self.assertEqual(
            self.x(
                "SELECT pitch_x,pitch_y,shirt_number FROM core.lineup_players WHERE season_id=2027 AND match_id=70"
            ).fetchall(),
            [(0.5, 0.5, 12)],
        )
        before = self.x(event).fetchone()
        self.assertEqual(before[0], 3)
        self.now += timedelta(days=7)
        self.run_batch()
        self.assertEqual(self.x(event).fetchall(), [before])
        with self.db.transaction():
            _replace_matches(
                self.db,
                "shots",
                ["season_id", "match_id", "shot_no", "team_id", "player_id", "outcome", "minute", "period", "xg"],
                [(2027, 70, 1, 35, 81, "miss", 55, "second_half", 0.1)],
            )
        self.assertEqual(self.x(shot).fetchall(), [(True, 0.1)], "a later Opta publication preserves the proven detail")

    def test_never_mix_repeated_or_mismatched_lists(self):
        self._protected_lists()
        shots = self.api.routes["/matches/" + A + "/shots"]["periods"][0]["shots"]
        shots.append(dict(shots[0], is_inside_box=False))
        self.api.routes["/matches/" + A + "/events"]["events"][0]["period"] = "SecondHalf"
        self.run_batch()
        self.assertEqual(
            self.x("SELECT is_inside_box FROM core.shots WHERE season_id=2027 AND match_id=70").fetchall(), [(None,)]
        )
        self.assertEqual(
            self.x("SELECT minute_added FROM core.match_events WHERE season_id=2027 AND match_id=70").fetchall(),
            [(None,)],
        )
        self.assertGreaterEqual(self.x("SELECT conflicts FROM ops.weekly_fixtures WHERE match_id=70").fetchone()[0], 2)

    def test_incomplete_score_in_an_unowned_event_list_is_held(self):
        self.api.routes["/matches/" + A + "/events"] = {
            "events": [{"event_type": "Goal", "team_id": HOME["id"], "minute": 8}]
        }
        self.run_batch()
        self.assertFalse(self.x("SELECT 1 FROM core.match_events WHERE season_id=2027 AND match_id=70").fetchone())
        self.assertEqual(
            self.x("SELECT problem FROM ops.weekly_fixtures WHERE match_id=70").fetchone()[0], "TOTAL_CONFLICT"
        )

    def test_summer_competition_played_in_the_next_year_is_retained(self):
        league = dict(LIGUE1, id="l_cccccc", name="UEFA Euro", seasons=["2020"])
        self.api.routes["/leagues"]["leagues"].append(league)
        fixture = dict(
            match("m_aaaaae", datetime(2021, 7, 11, 19, tzinfo=UTC), "finished", (1, 1), season="2020"), league=league
        )
        self.api.routes["/leagues/l_cccccc/matches"] = {"league": dict(league, season="2020"), "matches": [fixture]}
        self.api.routes["/matches/m_aaaaae"] = fixture
        self.api.routes.update(details("m_aaaaae"))
        self.run_batch()
        self.assertIn("/matches/m_aaaaae", self.api.calls)
        self.assertEqual(
            self.x("SELECT season_id FROM ops.weekly_fixtures WHERE match_key='m_aaaaae'").fetchone(), (2020,)
        )

    def test_invalid_counters_and_percentages_never_replace_a_gap(self):
        self.x("DELETE FROM ops.family_provenance WHERE match_id=70 AND family='team_stats'")
        self.x("UPDATE core.team_match_stats SET passes=NULL WHERE match_id=70 AND season_id=2027")
        stats = self.api.routes["/matches/" + A + "/stats"]["periods"][0]["groups"][0]["items"]
        stats += [
            {"key": "passes", "home": "-5", "away": "20", "format_type": "integer"},
            {"key": "possession_pct", "home": "157", "away": "42", "format_type": "integer"},
        ]
        self.run_batch()
        self.assertEqual(
            self.x("""SELECT passes,possession_pct FROM core.team_match_stats
            WHERE match_id=70 AND season_id=2027 AND team_id=35""").fetchone(),
            (None, None),
        )
        self.assertEqual(
            self.x("SELECT problem FROM ops.weekly_fixtures WHERE match_id=70").fetchone(), ("INVALID_STAT",)
        )

    def test_a_weekly_refresh_cannot_reinstate_a_period_rejected_by_the_raw_shot(self):
        self._protected_lists()
        self.x("""UPDATE core.shots SET provider_shot_key='51', period=NULL, second=6
                  WHERE season_id=2027 AND match_id=70;
                  INSERT INTO core.match_actions(season_id,match_id,ordinal,event_id,team_id,player_id,
                                                type_code,minute,second,period_code)
                  VALUES(2027,70,1,51,35,81,13,55,28,2)""")
        query = "SELECT period,is_inside_box FROM core.shots WHERE season_id=2027 AND match_id=70"
        self.run_batch()
        self.assertEqual(self.x(query).fetchone(), (None, None))
        self.assertGreater(self.x("SELECT conflicts FROM ops.weekly_fixtures WHERE match_id=70").fetchone()[0], 0)
        self.now += timedelta(days=7)
        self.x("UPDATE core.match_actions SET second=6,period_code=1 WHERE match_id=70 AND season_id=2027")
        self.run_batch()
        self.assertEqual(self.x(query).fetchone(), (None, None))
        self.now += timedelta(days=7)
        self.x("UPDATE core.match_actions SET period_code=2 WHERE match_id=70 AND season_id=2027")
        self.run_batch()
        self.assertEqual(self.x(query).fetchone(), ("second_half", True))

    def test_conflicting_positions_cannot_form_a_new_point_in_a_shared_shot(self):
        self._protected_lists()
        shot = self.api.routes["/matches/" + A + "/shots"]["periods"][0]["shots"][0]
        self.x("UPDATE core.shots SET x=88,blocked_y=50 WHERE season_id=2027 AND match_id=70")
        query = "SELECT x,y,blocked_x,blocked_y FROM core.shots WHERE season_id=2027 AND match_id=70"
        shot.update(x=103, y=34, blocked_x=105, blocked_y=52)
        self.run_batch()
        self.assertEqual(self.x(query).fetchone(), (88, None, None, 50))
        self.now += timedelta(days=7)
        shot.update(x=88, blocked_y=50)
        self.run_batch()
        self.assertEqual(self.x(query).fetchone(), (88, 34, 105, 50))

    def test_conflicting_lineup_axes_do_not_invent_a_position(self):
        self._protected_lists()
        self.x("UPDATE core.lineup_players SET pitch_x=0.25 WHERE season_id=2027 AND match_id=70")
        self.run_batch()
        self.assertEqual(self.x("SELECT pitch_x,pitch_y FROM core.lineup_players WHERE season_id=2027 AND match_id=70").fetchone(),
                         (0.25, None))

    def test_duplicate_keys_cannot_identify_two_separate_shots_even_at_different_minutes(self):
        self._protected_lists()
        self.x("""UPDATE core.shots SET provider_shot_key='51' WHERE season_id=2027 AND match_id=70;
                  INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,outcome,minute,period,provider_shot_key)
                  VALUES(2027,70,2,35,81,'miss',56,'second_half','51')""")
        shots = self.api.routes["/matches/" + A + "/shots"]["periods"][0]["shots"]
        shots[0].update(id="s_abc001")
        shots.append(dict(shots[0], minute=56, id="s_abc002"))
        query = "SELECT count(is_inside_box) FROM core.shots WHERE season_id=2027 AND match_id=70"
        self.run_batch()
        with self.subTest("the publication"):
            self.assertEqual(self.x(query).fetchone(), (0,))
        self.now += timedelta(days=7)
        self.x("UPDATE core.shots SET provider_shot_key=shot_no::text,is_inside_box=NULL WHERE season_id=2027 AND match_id=70")
        shots[1]["id"] = shots[0]["id"]
        self.run_batch()
        with self.subTest("the new response"):
            self.assertEqual(self.x(query).fetchone(), (0,))

    def test_goal_area_coordinates_and_blocked_shots_are_measured_in_metres(self):
        self._protected_lists()
        shot = self.api.routes["/matches/" + A + "/shots"]["periods"][0]["shots"][0]
        shot.update(x=92, y=89, blocked_x=95, blocked_y=50)
        self.run_batch()
        read = "SELECT x,y,blocked_x,blocked_y FROM core.shots WHERE season_id=2027 AND match_id=70"
        with self.subTest("off the pitch"):
            self.assertEqual(self.x(read).fetchone(), (None, None, None, None))
        self.now += timedelta(days=7)
        shot.update(x=103, y=34, blocked_x=105, blocked_y=68)
        self.run_batch()
        self.assertEqual(self.x(read).fetchone(), (103, 34, 105, 68))

    def test_confirmed_empty_is_distinct_from_a_check_still_pending(self):
        self.run_batch()
        self.assertEqual(
            self.x("""SELECT events::text FROM core.match_coverage
            WHERE season_id=2027 AND match_id=70""").fetchone(),
            ("ok",),
        )
        self.assertEqual(
            self.x("SELECT reason FROM ops.missing_match_data WHERE match_id=70 AND family='events'").fetchone(),
            ("empty",),
        )
