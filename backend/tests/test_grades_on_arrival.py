"""A match graded as soon as its player statistics arrive (docs/calculs/09-audit-2026-11/FAILURE_MODES.md § 69,
written before these tests; hugo, 25 Nov 2026: « met cela en match »).

A disposable base: award year 2025 (a league of eight clubs, 56 matches from August 2025) and award year 2026 (the same
clubs, 56 matches from 1 August 2026, the last, M, kicked off the day before NOW). A substitute of club 11 without a
slot in M, who started two earlier matches as a winger; assists blank in M and published elsewhere in the edition; a
third club's row and a row without any role in M. Beside them the matches the step must leave alone: one not finished,
one whose player statistics are not `ok`, a cup's, one kicked off four days ago. The Elo and both years' runs as
Worker.daily runs them, under vega_calc; the grade status read under vega_read.

The race of 25 Nov is played by removing a match's grades and stamping its rows after the year's run started: the run
read them, so its references, its Elo and its grades are what the step must give back.
"""

from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import unittest
from unittest import mock
from urllib.parse import urlparse
from template_base import fresh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_GRADES_TEST_DSN")
NOW = datetime(2026, 11, 25, 12, tzinfo=timezone.utc)
SQUAD = (("G", 11), ("D", 32), ("D", 33), ("D", 34), ("D", 35), ("M", 62), ("M", 63), ("M", 64), ("M", 65), ("O", 92), ("O", 93))
TEAMS = range(11, 19)
SUB = 1120  # club 11's substitute: no slot in M, a winger in two earlier matches
THIRD, NO_ROLE = 9999, 9998
STATS = """INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,position_id,minutes_played,goals,assists,xg,npxg,total_shots,
             shots_on_target,recoveries,interceptions,tackles,clearances,shot_blocks,duels_won,duels_lost,accurate_passes,accurate_passes_total,
             touches,chances_created,passes_into_final_third,dribbles_succeeded,dribbles_total,touches_opp_box,saves,goals_prevented,high_claims)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"""


def plan_nodes(plan):
    yield plan
    for child in plan.get("Plans", ()):
        yield from plan_nodes(child)


def player_row(season, mid, team, pid, position, minutes, keeper, *, assists=True):
    v = lambda k: (pid * k + mid) % 7
    return (season, mid, team, pid, position, minutes, int((pid + mid) % 5 == 0), (int((pid + 2 * mid) % 6 == 0) if assists else None),
            round(0.01 * (pid % 17 + mid % 5), 2), round(0.01 * (pid % 13 + mid % 3), 2), pid % 4, v(3) % 3, v(5), v(2) % 5, v(3) % 6,
            pid % 3, v(4) % 3, v(6), v(1), 20 + (pid + mid) % 30, 30 + pid % 30, 40 + (pid * 11 + mid) % 25, (pid + mid) % 4,
            (pid * 2 + mid) % 6, (pid + mid) % 3, 3 + (pid + mid) % 3, pid % 5,
            (pid + mid) % 6 if keeper else None, 0.1 * ((pid + mid) % 3) if keeper else None, (pid + mid) % 2 if keeper else None)


def match(x, cid, season, mid, home, away, kickoff, *, status="finished", stats="ok", assists=True):
    x("""INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score,match_date,kickoff_at)
         VALUES(%s,%s,%s,'pitchapi',%s,%s,%s,%s,%s,%s,%s)""",
      (mid, cid, season, status, home, away, (home * 3 + away + mid) % 4, (away * 2 + home + mid) % 3, kickoff.date(), kickoff))
    x("INSERT INTO core.match_coverage(season_id,match_id,player_stats) VALUES(%s,%s,%s)", (season, mid, stats))
    for team in (home, away):
        for slot, (group, position) in enumerate(SQUAD):
            pid = team * 100 + slot
            x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES(%s,%s,%s,%s,true,%s)",
              (season, mid, team, pid, position))
            x(STATS, player_row(season, mid, team, pid, position, 90 if slot < 9 else 75, group == "G", assists=assists))
            x("""INSERT INTO core.player_match_advanced(season_id,match_id,team_id,player_id,progressive_passes,progressive_carries)
                 VALUES(%s,%s,%s,%s,%s,%s)""", (season, mid, team, pid, (pid + mid) % 7, (pid * 3 + mid) % 5))


def edition(x, cid, season, label, key, *, cup=False):
    x("INSERT INTO core.competitions(id,name,kind) VALUES(%s,%s,%s)", (cid, f"Competition {cid}", "cup" if cup else "league"))
    if cup:
        x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,cup_key,cup_name)
             VALUES(%s,%s,%s,%s,%s,'A cup')""", (cid, cid, season, label, f"open-cups:test:{label}"))
    else:
        x("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('competition','pitchapi',%s,%s)", (key, cid))
        x("INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label) VALUES(%s,%s,%s,%s)", (cid, cid, season, label))


# The due matches as the step asked for them until 25 Dec 2026: the reference of 69m.
FORMER_DUE = """
WITH runs AS (
  SELECT DISTINCT ON (season_id) season_id AS award_season, id AS run_id, started_at, finished_at FROM agg.power_runs
  WHERE kind = 'players' AND status = 'published' ORDER BY season_id, started_at DESC)
SELECT m.season_id, m.id, y.award_season, r.run_id, r.started_at, max(s.updated_at) AS stats_at
FROM core.matches m
JOIN core.competition_seasons cs ON cs.id = m.competition_season_id AND cs.archive_key IS NULL AND cs.cup_key IS NULL
JOIN core.match_coverage mc ON mc.season_id = m.season_id AND mc.match_id = m.id AND mc.player_stats = 'ok'
CROSS JOIN LATERAL (SELECT extract(year FROM m.match_date - interval '7 months')::smallint AS award_season) y
JOIN runs r ON r.award_season = y.award_season
JOIN core.player_match_stats s ON s.season_id = m.season_id AND s.match_id = m.id
LEFT JOIN agg.match_grade_arrivals a ON a.season_id = m.season_id AND a.match_id = m.id
WHERE m.status = 'finished'
  AND coalesce(m.kickoff_at, m.match_date::timestamp AT TIME ZONE 'UTC') > %(now)s - %(window)s
  AND coalesce(m.kickoff_at, m.match_date::timestamp AT TIME ZONE 'UTC') <= %(now)s
  AND m.season_id IN (y.award_season, y.award_season + 1)
  AND EXISTS (SELECT 1 FROM agg.player_contribution_refs k WHERE k.award_season = y.award_season AND k.run_id = r.run_id)
GROUP BY m.season_id, m.id, y.award_season, r.run_id, r.started_at, r.finished_at, a.match_id, a.stats_at, a.graded_at
HAVING max(s.updated_at) > r.started_at
   AND (a.match_id IS NULL OR a.stats_at < max(s.updated_at) OR a.graded_at < r.finished_at)
ORDER BY max(s.updated_at), m.id
LIMIT %(limit)s"""


def pairs():
    return [(h, a) for h in TEAMS for a in TEAMS if h != a]


@unittest.skipUnless(DSN and psycopg, "requires disposable local grades DB and psycopg")
class GradesOnArrivalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_grades_test":
            raise RuntimeError("dedicated local grades DB required")
        from vega import arrival_grades, power
        from vega.store import Store, connect_local

        cls.power, cls.step = power, arrival_grades
        db = cls.db = fresh(DSN)
        with db.transaction():
            for label in ("2025/2026", "2026/2027"):
                Store(db).season(label)
        x = db.execute
        for t in TEAMS:
            x("INSERT INTO core.teams(id,name) VALUES(%s,%s)", (t, f"Club {t}"))
            for slot in range(len(SQUAD)):
                x("INSERT INTO core.players(id,name) VALUES(%s,%s)", (t * 100 + slot, f"P{t * 100 + slot}"))
        x("INSERT INTO core.players(id,name) VALUES(%s,'Substitute')", (SUB,))
        x("INSERT INTO core.teams(id,name) VALUES(99,'Third club')")
        for pid in (THIRD, NO_ROLE):
            x("INSERT INTO core.players(id,name) VALUES(%s,%s)", (pid, f"P{pid}"))
        edition(x, 1, 2025, "2025/2026", "l_YEAR25")
        edition(x, 2, 2026, "2026/2027", "l_YEAR26")
        edition(x, 3, 2026, "2026/2027", None, cup=True)
        start25 = datetime(2025, 8, 9, 18, tzinfo=timezone.utc)
        for n, (h, a) in enumerate(pairs()):
            match(x, 1, 2025, 1000 + n, h, a, start25 + timedelta(days=4 * n))
        start26 = datetime(2026, 8, 1, 18, tzinfo=timezone.utc)
        games = [g for g in pairs() if g != (18, 11)] + [(18, 11)]  # M, the last, is club 18's against club 11
        for n, (h, a) in enumerate(games[:-1]):
            match(x, 2, 2026, 2000 + n, h, a, start26 + timedelta(days=2 * n))
        # M: the last pair, the day before NOW, assists blank (published in the edition's other matches).
        cls.M = 2055
        mh, ma = games[-1]
        match(x, 2, 2026, cls.M, mh, ma, NOW - timedelta(days=1), assists=False)
        cls.home = mh
        # Club 11's substitute: a winger (slot 62) in two earlier matches of club 11, then in M off the bench with the
        # midfield line's code only (LINE_DEFAULT would make him a central midfielder).
        earlier = [mid for mid, (h, a) in zip(range(2000, 2055), games[:-1]) if 11 in (h, a)][:2]
        for mid in earlier:
            x(STATS, player_row(2026, mid, 11, SUB, 62, 70, False))
            x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES(2026,%s,11,%s,true,62)", (mid, SUB))
        cls.sub_team = 11 if 11 in (mh, ma) else None
        assert cls.sub_team, "club 11 plays M"
        x(STATS, player_row(2026, cls.M, 11, SUB, None, 20, False, assists=False))
        x("INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id) VALUES(2026,%s,11,%s,false,2)", (cls.M, SUB))
        # A third club's row and a row without any role, in M.
        x(STATS, player_row(2026, cls.M, 99, THIRD, 62, 90, False, assists=False))
        x(STATS, player_row(2026, cls.M, mh, NO_ROLE, None, 30, False, assists=False))
        # The matches the step leaves alone.
        cls.LIVE, cls.PENDING, cls.CUP, cls.OLD = 2100, 2101, 3000, 2102
        match(x, 2, 2026, cls.LIVE, 11, 12, NOW - timedelta(hours=1), status="in_play")
        match(x, 2, 2026, cls.PENDING, 13, 14, NOW - timedelta(hours=20), stats="pending")
        match(x, 3, 2026, cls.CUP, 15, 16, NOW - timedelta(hours=30))
        match(x, 2, 2026, cls.OLD, 17, 18, NOW - timedelta(days=4))
        calc = cls.calc = connect_local(DSN)
        calc.execute("SET ROLE vega_calc")
        cls.read = connect_local(DSN)
        cls.read.execute("SET ROLE vega_read")
        power.refresh_elo(calc)
        power.refresh_players(calc, 2025)
        # The year's run, its references captured as it computes them (69l).
        captured = {}
        original = power.references

        def capture(rows, *args, **kwargs):
            refs = original(rows, *args, **kwargs)
            captured["rows"], captured["refs"] = [dict(r) for r in rows], refs
            return refs

        with mock.patch.object(power, "references", capture):
            power.refresh_players(calc, 2026)
        cls.captured = captured
        cls.year_run = cls.one("SELECT id, started_at FROM agg.power_runs WHERE kind='players' AND season_id=2026 AND status='published'")
        cls.graded = cls.grades(cls.M)

    @classmethod
    def one(cls, sql, *args):
        return cls.db.execute(sql, args).fetchone()

    @classmethod
    def grades(cls, mid):
        return {r[0]: r[1:] for r in cls.db.execute(
            """SELECT player_id, z, role, minutes, team_id, ref_season, run_id, first_z FROM agg.player_match_grades
               WHERE season_id=2026 AND match_id=%s""", (mid,)).fetchall()}

    @classmethod
    def edition_sums(cls):
        return sorted(cls.db.execute("SELECT * FROM agg.player_grade_editions WHERE season_id=2026 AND competition_season_id=2").fetchall())

    def version(self, mid, kind="match"):
        row = self.one("SELECT version FROM ops.resource_versions WHERE resource_kind=%s AND resource_id=%s", kind, mid)
        return row[0] if row else 0

    def edition_version(self):
        """M's edition: a player's, a club's or a season's read is validated by its editions' versions alone."""
        return self.version(2, "competition_season")

    def arrival(self, mid):
        return self.one("SELECT stats_at, graded_at, run_id, players FROM agg.match_grade_arrivals WHERE season_id=2026 AND match_id=%s", mid)

    def race(self, mid, *, elo=True):
        """The match's rows written after the year's run started, its grades gone: what the run of 25 Nov missed."""
        with self.db.transaction():
            self.db.execute("DELETE FROM agg.player_match_grades WHERE season_id=2026 AND match_id=%s", (mid,))
            self.db.execute("DELETE FROM agg.match_grade_arrivals WHERE season_id=2026 AND match_id=%s", (mid,))
            self.db.execute("UPDATE core.player_match_stats SET updated_at = clock_timestamp() WHERE season_id=2026 AND match_id=%s", (mid,))
            if not elo:
                self.db.execute("DELETE FROM agg.team_elo WHERE match_id=%s", (mid,))

    def step_now(self, now=NOW):
        return self.step.refresh(self.calc, now)

    def assertRunGrades(self, got):
        self.assertEqual(set(got), set(self.graded))
        for player, (z, role, minutes, team, ref, run, _) in self.graded.items():
            gz, grole, gminutes, gteam, gref, grun, _ = got[player]
            self.assertAlmostEqual(gz, z, delta=1e-4, msg=player)
            self.assertEqual((grole, gminutes, gteam, gref, grun), (role, minutes, team, ref, run), player)

    def restore_year_run(self):
        self.power.refresh_players(self.calc, 2026)
        type(self).year_run = self.one("SELECT id, started_at FROM agg.power_runs WHERE kind='players' AND season_id=2026 AND status='published'")
        type(self).graded = self.grades(self.M)

    def tearDown(self):
        # Every test leaves M as the year's run read and wrote it: its rows older than the run, its grades the run's.
        with self.db.transaction():
            self.db.execute("UPDATE core.player_match_stats SET updated_at = %s - interval '1 minute' WHERE season_id=2026 AND match_id=%s",
                            (self.year_run[1], self.M))
            self.db.execute("DELETE FROM agg.player_match_grades WHERE season_id=2026 AND match_id=%s", (self.M,))
            self.db.execute("DELETE FROM agg.match_grade_arrivals")
            for player, (z, role, minutes, team, ref, run, first) in self.graded.items():
                self.db.execute("""INSERT INTO agg.player_match_grades(season_id,match_id,player_id,award_season,team_id,role,minutes,z,first_z,ref_season,run_id)
                                   VALUES(2026,%s,%s,2026,%s,%s,%s,%s,%s,%s,%s)""", (self.M, player, team, role, minutes, z, first, ref, run))

    def test_69a_the_race_the_step_gives_the_run_s_grades_back(self):
        self.assertGreater(len(self.graded), 20)
        self.race(self.M)
        status = lambda: {s for (s,) in self.read.execute(
            "SELECT grade_status FROM api.player_grade_status WHERE season_id=2026 AND match_id=%s AND player_id < 9000", (self.M,)).fetchall()}
        self.assertEqual(status(), {"pending"})
        done = self.step_now()
        self.assertEqual(done["matches"], 1)
        self.assertEqual(done["players"], len(self.graded))
        self.assertRunGrades(self.grades(self.M))
        self.assertEqual(self.grades(self.M)[self.home * 100][5], self.year_run[0])
        self.assertLessEqual(status(), {"graded", "below_display_threshold"})

    def season_read(self, conn, season):
        """What refresh_players reads, in the order it computes it, and the cursor's columns."""
        start, end = self.power.award_year(season)
        with conn.transaction():
            for name, value in self.power.SEASON_PLAN.items():
                conn.execute(f"SET LOCAL {name} = {value}")
            cur = conn.execute(self.power.SEASON_MATCHES, {"seasons": [season, season + 1], "start": start, "end": end})
        at = {d.name: i for i, d in enumerate(cur.description)}
        rows = sorted(cur.fetchall(), key=lambda r: [r[at[k]] for k in ("edition", "day", "match_id", "player_id")])
        kept = [i for name, i in at.items() if name != "day"]
        return [(cur.description[i].name, cur.description[i].type_code) for i in kept], [tuple(r[i] for i in kept) for r in rows]

    def test_a_season_s_read_gives_the_rows_of_the_read_by_match(self):
        """RN1, RN2 (docs/audits/2026-12-27/FAILURE_MODES_NIGHT_RANKING.md): SEASON_MATCHES joins PLAYER_MATCHES' tables another way,
        and counts the events once. Same columns, types and rows, in the order of the matches, on tables with holes."""
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            events = ["goal", "goal", "goal", "red_card", "second_yellow", "yellow_card"]
            x("""INSERT INTO core.match_events(season_id, match_id, seq, event_type, player_id, team_id, period, is_penalty, is_own_goal)
                 SELECT season_id, match_id, row_number() OVER (PARTITION BY match_id ORDER BY player_id, k), (%s::text[])[1 + (player_id + match_id * k) %% 6]::core.event_type,
                   CASE WHEN (player_id + match_id) %% 9 > 0 THEN player_id END, team_id,
                   (ARRAY['first_half', 'second_half', 'penalties', NULL])[1 + (player_id * k + match_id) %% 4]::core.period,
                   (ARRAY[true, true, false, NULL])[1 + (player_id + match_id * k) %% 4], (ARRAY[false, NULL, true])[1 + (player_id * k + match_id) %% 3]
                 FROM core.player_match_stats CROSS JOIN generate_series(1, 3) k WHERE (player_id + match_id) %% 3 = 0""", (events,))
            x("UPDATE core.match_coverage SET events = (CASE WHEN match_id % 5 > 0 THEN 'ok' ELSE 'pending' END)::core.coverage_status")
            x("DELETE FROM core.match_coverage WHERE match_id % 13 = 0")
            x("DELETE FROM core.lineup_players WHERE (match_id + player_id) % 7 = 0")
            x("DELETE FROM core.player_match_advanced WHERE (match_id + player_id) % 8 = 0")
            x("DELETE FROM agg.team_elo WHERE match_id % 11 = 0")
            x("UPDATE core.player_match_stats SET minutes_played = CASE WHEN player_id % 2 = 0 THEN 0 END WHERE (match_id + player_id) % 17 = 0")
            x("UPDATE core.matches SET match_date = match_date - 200 WHERE id % 10 = 3")
            x("""INSERT INTO core.opta_player_match_extra(season_id, match_id, player_id, red_card, second_yellow)
                 SELECT season_id, match_id, player_id, CASE WHEN player_id % 2 = 0 THEN 1 END, CASE WHEN player_id % 3 = 0 THEN 1 END
                 FROM core.player_match_stats WHERE (match_id + player_id) % 6 = 0""")
            for season in (2025, 2026):
                start, end = self.power.award_year(season)
                cur = x(self.power.PLAYER_MATCHES, ([season, season + 1], start, end))
                at = {d.name: i for i, d in enumerate(cur.description)}
                day = dict(x("SELECT id, match_date FROM core.matches").fetchall())
                expected = sorted(cur.fetchall(), key=lambda r: (r[at["edition"]], day[r[at["match_id"]]], r[at["match_id"]], r[at["player_id"]]))
                columns, rows = self.season_read(self.db, season)
                self.assertEqual(columns, [(d.name, d.type_code) for d in cur.description])
                self.assertEqual(rows, expected)
                for name in ("red_card", "second_yellow"):
                    self.assertGreater(len({r[at[name]] for r in rows}), 2, name)
                self.assertFalse(all(r[at["in_match"]] for r in rows) and season == 2026)

    def test_a_season_s_read_looks_nothing_up_by_row(self):
        """RN3, RN4: each table read once, those of the seasons asked for alone, no lookup a row."""
        start, end = self.power.award_year(2025)
        with self.db.transaction(force_rollback=True):
            for name, value in {**self.power.SEASON_PLAN, "max_parallel_workers_per_gather": 0}.items():
                self.db.execute(f"SET LOCAL {name} = {value}")
            # A third season: this base holds the two that are asked for.
            tables = [t for (t,) in self.db.execute("""SELECT relname FROM pg_class
                WHERE relkind = 'p' AND relnamespace = 'core'::regnamespace AND strpos(%s, 'core.' || relname || ' ') > 0""", (self.power.SEASON_MATCHES,))]
            self.assertGreater(len(tables), 6)
            for table in tables:
                self.db.execute(f"CREATE TABLE core.{table}_s2024 PARTITION OF core.{table} FOR VALUES IN (2024)")
            plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + self.power.SEASON_MATCHES,
                                   {"seasons": [2025, 2026], "start": start, "end": end}).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
        nodes = list(plan_nodes(plan))
        self.assertFalse([n for n in nodes if n["Node Type"] == "Nested Loop"])
        self.assertFalse([n for n in nodes if n.get("Subplan Name", "").startswith("SubPlan")])
        read = [n["Relation Name"] for n in nodes if "Relation Name" in n]
        self.assertEqual([name for name in read if name.endswith("_s2024")], [])
        self.assertEqual(sorted(name for name in read if name != "team_elo"), sorted({name for name in read if name != "team_elo"}))
        self.assertIn("match_events_s2025", read)

    def test_the_run_takes_the_planner_s_settings_back(self):
        """RN5: the settings of the season's read last its cursor's opening, not the reads after it."""
        seen = {}

        def look(conn, *args):
            seen.update((name, conn.execute(f"SHOW {name}").fetchone()[0]) for name in self.power.SEASON_PLAN)
            raise InterruptedError

        before = {name: self.calc.execute(f"SHOW {name}").fetchone()[0] for name in self.power.SEASON_PLAN}
        with mock.patch.object(self.power, "match_stakes", look), self.assertRaises(InterruptedError):
            self.power.refresh_players(self.calc, 2026)
        self.assertEqual(seen, before)
        self.assertNotEqual(before, {name: value for name, value in self.power.SEASON_PLAN.items()})

    def test_season_cursor_preserves_the_callers_session_and_transaction_plan(self):
        connection = self.calc
        choices = {"random_page_cost": "2.718", "join_collapse_limit": "6",
                   "enable_nestloop": "off", "cursor_tuple_fraction": "0.77"}

        def read_plan():
            return {key: connection.execute(f"SHOW {key}").fetchone()[0] for key in choices}

        for scope in ("SESSION", "LOCAL"):
            with self.subTest(scope), connection.transaction(force_rollback=True):
                for key, value in choices.items():
                    connection.execute(f"SET {scope} {key} TO {value}")
                before = read_plan()
                observed = []
                def interrupt(*args):
                    observed.append(read_plan())
                    raise InterruptedError
                with mock.patch.object(self.power, "match_stakes", interrupt), self.assertRaises(InterruptedError):
                    self.power.refresh_players(connection, 2026)
                with self.subTest("the next read inside the run"):
                    self.assertEqual(observed, [before])
                self.assertEqual(read_plan(), before)
                invalid = "SELECT * FROM missing_source WHERE %(start)s::date < %(end)s AND 1=ANY(%(seasons)s)"
                with mock.patch.object(self.power, "SEASON_MATCHES", invalid), self.assertRaises(psycopg.errors.UndefinedTable):
                    self.power.refresh_players(connection, 2026)
                self.assertEqual(read_plan(), before)

    def test_69m_the_due_matches_are_the_former_query_s_found_by_index(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("UPDATE core.player_match_stats SET updated_at = clock_timestamp() + make_interval(secs => match_id) WHERE match_id % 3 <> 0")
            x("UPDATE core.matches SET kickoff_at = NULL WHERE id % 4 = 1")
            x("UPDATE core.matches SET match_date = match_date - 200 WHERE id % 11 = 3")  # another award year than its season's
            x("""INSERT INTO agg.match_grade_arrivals(season_id, match_id, run_id, players, stats_at, graded_at)
                 SELECT season_id, id, %s, 1, now() + make_interval(secs => id - 2020), now() + make_interval(days => id %% 3 - 1)
                 FROM core.matches WHERE id %% 5 = 0""", (self.year_run[0],))
            found = 0
            for hours in range(0, 24 * 380, 37):  # odd, so the two windows alternate; every hour of the day comes up
                for limit in (3, 1000):
                    args = {"now": NOW - timedelta(hours=hours), "window": self.step.WINDOW * (1 + hours % 2), "limit": limit}
                    due = x(self.step.DUE, args).fetchall()
                    self.assertEqual(due, x(FORMER_DUE, args).fetchall(), args)
                    found += len(due)
            self.assertGreater(found, 200)
            x("SET LOCAL enable_seqscan = off")
            plan = "\n".join(r[0] for r in x("EXPLAIN " + self.step.DUE, args))
        self.assertIn("matches_finished_kickoff", plan)
        self.assertNotIn("matches_id_season_id_key", plan)

    def test_69b_without_the_match_s_elo_the_teams_last_ratings_give_the_same_grades(self):
        saved = self.db.execute("SELECT * FROM agg.team_elo WHERE match_id=%s", (self.M,)).fetchall()
        self.assertEqual(len(saved), 2)
        self.race(self.M, elo=False)
        try:
            self.step_now()
            self.assertRunGrades(self.grades(self.M))
        finally:
            with self.db.cursor() as cur:
                cur.executemany(f"INSERT INTO agg.team_elo VALUES ({', '.join(['%s'] * len(saved[0]))})", saved)

    def assertStatPlan(self, sql, params, bound):
        plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Temp Written Blocks"], 0)
        for node in plan_nodes(plan):
            relation = node.get("Relation Name", "")
            if sql == self.step.EDITION_ZEROS:
                self.assertNotEqual(relation, "team_elo")
                if node["Node Type"] == "Sort":
                    # The whole fixture has under 130 matches. Never sort all of their players.
                    self.assertLessEqual(node["Actual Rows"], 130)
            if relation.startswith("player_match_stats_") and node["Actual Loops"]:
                self.assertTrue(relation.endswith(("_s2026", "_s2027")), relation)
                self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], bound)

    def test_arriving_together_reads_the_year_once_and_keeps_each_editions_zeros(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            # M's edition reports assists. This league has none, including in its earlier match.
            edition(x, 4, 2026, "2026/2027", "l_BLANK")
            for mid, days in ((4000, 10), (4001, 2), (4002, 1)):
                match(x, 4, 2026, mid, 12, 13, NOW - timedelta(days=days), assists=False)
            x("UPDATE core.player_match_stats SET updated_at = clock_timestamp() WHERE season_id=2026 AND match_id=%s", (self.M,))
            x("DELETE FROM agg.player_match_grades WHERE season_id=2026 AND match_id=%s", (self.M,))
            x("SET LOCAL ROLE vega_calc")
            x("SET LOCAL random_page_cost = 1.1")
            x("SET LOCAL work_mem = '32MB'")
            db = mock.Mock(wraps=self.db)
            with mock.patch.object(self.power, "restore_zeros", wraps=self.power.restore_zeros) as restore:
                self.assertEqual(self.step.refresh(db, NOW), {"matches": 3, "players": len(self.graded) + 44})
            grades = self.grades(self.M)
            self.assertEqual({p: g[1:6] for p, g in grades.items()},
                             {p: (*g[1:5], self.year_run[0]) for p, g in self.graded.items()})
            for player, grade in grades.items():
                self.assertAlmostEqual(grade[0], self.graded[player][0], delta=1e-4)
            seen = {(r["match_id"], r["assists"]) for call in restore.call_args_list for r in call.args[0] if r["measured"]}
            self.assertEqual(seen, {(self.M, 0.0), (4001, None), (4002, None)})
            queries = [call.args[0] for call in db.execute.call_args_list]
            self.assertEqual(queries.count(self.step.EDITION_ZEROS), 1)
            reads = [call.args for call in db.execute.call_args_list if call.args[0].startswith(self.power.PLAYER_MATCHES)]
            self.assertEqual(len(reads), 1)
            sql, params = reads[0]
            old = " UNION ALL ".join([self.power.PLAYER_MATCHES + " AND s.match_id = %s"] * 3)
            args = [v for mid in (self.M, 4001, 4002) for v in ([2026, 2027], *self.power.award_year(2026), mid)]
            self.assertEqual(x(f"""WITH former AS ({old}), actual AS ({sql})
                                 (TABLE former EXCEPT ALL TABLE actual)
                                 UNION ALL (TABLE actual EXCEPT ALL TABLE former)""", [*args, *params]).fetchall(), [])
            self.assertStatPlan(sql, params, 3 * 25)
            versions = """SELECT xmin::text, * FROM ops.resource_versions
                          WHERE resource_kind='match' AND resource_id IN (2055,4001,4002) ORDER BY 2,3"""
            before = x(versions).fetchall()
            self.assertEqual(self.step.refresh(self.db, NOW), {"matches": 0, "players": 0})
            self.assertEqual(x(versions).fetchall(), before)

    def test_missing_event_coverage_cannot_turn_a_known_goal_into_zero_non_penalty_goals(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("UPDATE core.match_coverage SET events='ok' WHERE season_id=2026 AND match_id=2000")
            x("UPDATE core.player_match_stats SET goals=NULL WHERE season_id=2026 AND match_id=%s AND player_id=1809", (self.M,))
            x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, player_id, event_type, period, is_penalty)
                 VALUES(2026, %s, 18, 1, 1805, 'goal', 'first_half', true)""", (self.M,))
            for coverage, scorer, penalty in (("ok", 1, 0), ("unavailable", None, None), ("ok", 1, 0)):
                with self.subTest(coverage=coverage):
                    x("UPDATE core.match_coverage SET events=%s WHERE season_id=2026 AND match_id=%s", (coverage, self.M))
                    edition = self.step._edition_zeros(self.db, 2026, [2], {})
                    self.assertIn("np_goals", edition[2])
                    arrival = self.step._rows(self.db, 2026, [self.M])[self.M]
                    self.power.restore_zeros(arrival, edition)
                    columns, result = self.season_read(self.db, 2026)
                    names = [name for name, _ in columns]
                    season = [dict(zip(names, row)) for row in result]
                    self.power.restore_zeros(season)
                    for rows in (season, arrival):
                        figures = {r["player_id"]: r["np_goals"] for r in rows if r["match_id"] == self.M}
                        self.assertEqual((figures[1810], figures[1805], figures[1809]), (scorer, penalty, 0))

    def test_arrival_reads_opta_positions_only_for_a_match_that_opta_covers(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, position, position_side)
                 VALUES (2026, %s, 18, 1810, 'Defender', 'Centre')""", (self.M,))
            query = self.power.PLAYER_MATCHES + " AND s.match_id = %s"
            args = ([2026, 2027], *self.power.award_year(2026), self.M)
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, args).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            for node in plan_nodes(plan):
                if node.get("Relation Name", "").startswith("opta_lineup_details"):
                    self.assertEqual(node["Actual Loops"], 0)
            for source, mixed, position in (("pitchapi", False, 93), ("opta", False, 35), ("pitchapi", True, 35)):
                with self.subTest(source=source, mixed=mixed):
                    x("UPDATE core.matches SET source=%s WHERE id=%s", (source, self.M))
                    if mixed:
                        x("""INSERT INTO core.provider_ids(entity_type, entity_id, provider, provider_key)
                             VALUES ('match', %s, 'opta', 'mixed')""", (self.M,))
                    arrival = self.step._rows(self.db, 2026, [self.M])[self.M]
                    self.assertEqual([r["position_id"] for r in arrival if r["player_id"] == 1810], [position])
                    columns, rows = self.season_read(self.db, 2026)
                    at = {name: i for i, (name, _) in enumerate(columns)}
                    self.assertEqual([r[at["position_id"]] for r in rows if r[at["match_id"]] == self.M and r[at["player_id"]] == 1810], [position])
                    slots = x(self.step.YEAR_SLOTS, {"seasons": args[0], "start": args[1], "end": args[2], "players": [1810]})
                    self.assertEqual([r[4] for r in slots if r[0] == self.M], [position])

    def test_edition_coverage_matches_the_runs_player_rows_without_reading_ratings(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            edition(x, 4, 2026, "2026/2027", "l_PENS")
            match(x, 4, 2026, 4000, 12, 13, NOW - timedelta(days=1), assists=False)
            match(x, 4, 2026, 4001, 12, 13, NOW - timedelta(days=160))  # outside this award year
            x("UPDATE core.match_coverage SET events='ok' WHERE season_id=2026 AND match_id=4000")
            x("UPDATE core.player_match_stats SET goals=(player_id=1200)::integer WHERE season_id=2026 AND match_id=4000")
            x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, player_id, event_type, period, is_penalty)
                 VALUES(2026,4000,12,1,1200,'goal','first_half',true)""")
            x(STATS, player_row(2026, 4000, 99, THIRD, 62, 90, False))
            x("UPDATE core.player_match_stats SET assists=2 WHERE season_id=2026 AND match_id=4000 AND team_id=99")
            x("SET LOCAL ROLE vega_calc")
            x("SET LOCAL random_page_cost = 1.1")
            x("SET LOCAL work_mem = '32MB'")
            db = mock.Mock(wraps=self.db)
            scope = [2, 3, 4]
            flags = self.step._edition_zeros(db, 2026, scope, {})
            self.assertEqual(flags[4], set())  # penalty only, assists outside the match or the year
            self.assertEqual(flags[3], set())  # cup
            self.assertIn("assists", flags[2])
            sql, params = db.execute.call_args.args
            x(f"""CREATE TEMP TABLE expected_zeros AS
                  SELECT q.competition_season_id, {', '.join(f'bool_or(q.{k} > 0) AS {k}' for k in self.power.ZERO_IN_EDITION)}
                  FROM ({self.power.PLAYER_MATCHES} AND m.competition_season_id = ANY(%s)) q
                  WHERE q.in_match GROUP BY 1""", ([2026, 2027], *self.power.award_year(2026), scope))
            self.assertEqual(x(f"""WITH actual AS ({sql})
                                 (TABLE expected_zeros EXCEPT ALL TABLE actual)
                                 UNION ALL (TABLE actual EXCEPT ALL TABLE expected_zeros)""", params).fetchall(), [])
            self.assertStatPlan(sql, params, 1600)

    def test_69d_the_matches_the_step_leaves_alone(self):
        for mid in (self.LIVE, self.PENDING, self.OLD):
            self.race(mid)
        with self.db.transaction():
            self.db.execute("UPDATE core.player_match_stats SET updated_at = clock_timestamp() WHERE season_id=2026 AND match_id=%s", (self.CUP,))
        before = self.db.execute("SELECT count(*), max(changed_at) FROM agg.player_match_grades").fetchone()
        self.assertEqual(self.step_now(), {"matches": 0, "players": 0})
        self.assertEqual(self.db.execute("SELECT count(*), max(changed_at) FROM agg.player_match_grades").fetchone(), before)
        self.assertEqual(self.one("SELECT count(*) FROM agg.match_grade_arrivals")[0], 0)
        # Rows older than the run's start: M as the run read it.
        self.assertEqual(self.step_now(), {"matches": 0, "players": 0})
        # A year whose run is not published, then a run without kept contribution references.
        self.race(self.M)
        with self.db.transaction():
            self.db.execute("UPDATE agg.power_runs SET status='superseded' WHERE id=%s", (self.year_run[0],))
        try:
            self.assertEqual(self.step_now(), {"matches": 0, "players": 0})
        finally:
            with self.db.transaction():
                self.db.execute("UPDATE agg.power_runs SET status='published' WHERE id=%s", (self.year_run[0],))
        kept = self.db.execute("SELECT * FROM agg.player_contribution_refs WHERE award_season=2026").fetchall()
        self.assertTrue(kept)
        with self.db.transaction():
            self.db.execute("DELETE FROM agg.player_contribution_refs WHERE award_season=2026")
        try:
            self.assertEqual(self.step_now(), {"matches": 0, "players": 0})
            self.assertEqual(self.grades(self.M), {})
        finally:
            with self.db.cursor() as cur:
                cur.executemany(f"INSERT INTO agg.player_contribution_refs VALUES ({', '.join(['%s'] * len(kept[0]))})", kept)
        # The window: M seen four days later is left alone too.
        self.assertEqual(self.step_now(NOW + timedelta(days=3)), {"matches": 0, "players": 0})

    def test_69f_rows_that_change_again_are_graded_again(self):
        self.race(self.M)
        self.step_now()
        player = self.home * 100 + 9
        first = self.grades(self.M)[player][0]
        with self.db.transaction():
            self.db.execute("""UPDATE core.player_match_stats SET touches = touches + 40, chances_created = chances_created + 4, updated_at = clock_timestamp()
                               WHERE season_id=2026 AND match_id=%s AND player_id=%s""", (self.M, player))
        self.assertEqual(self.step_now()["matches"], 1)
        z, *_, first_z = self.grades(self.M)[player]
        self.assertGreater(z, first + 0.01)
        self.assertAlmostEqual(first_z, first, delta=1e-6)
        with self.db.transaction():
            self.db.execute("""UPDATE core.player_match_stats SET touches = touches - 40, chances_created = chances_created - 4
                               WHERE season_id=2026 AND match_id=%s AND player_id=%s""", (self.M, player))

    def keep(self, table):
        """M's rows of `table`, put back as they are after the test."""
        saved = self.db.execute(f"SELECT * FROM core.{table} WHERE season_id=2026 AND match_id=%s", (self.M,)).fetchall()

        def back():
            with self.db.transaction(), self.db.cursor() as cur:
                cur.execute(f"DELETE FROM core.{table} WHERE season_id=2026 AND match_id=%s", (self.M,))
                if saved:
                    cur.executemany(f"INSERT INTO core.{table} VALUES ({', '.join(['%s'] * len(saved[0]))})", saved)

        self.addCleanup(back)
        return saved

    def test_69p_what_comes_after_the_statistics_grades_the_match_again(self):
        """The line-ups, the advanced figures or the events of a match can come minutes after its statistics, which it is graded
        with: a second time then, once, and its page and its players' follow."""
        from vega.worker import PUBLISH_EVERY, publish

        x, starter, scorer = self.db.execute, self.home * 100 + 5, self.home * 100 + 9
        late = {
            # Placed by the line-ups alone, as the provider's statistics are, and not where he plays the rest of the year.
            "lineup_players": lambda: x("""INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id,is_starter,position_id)
                                           VALUES(2026,%s,%s,%s,true,93)""", (self.M, self.home, starter)),
            "player_match_advanced": lambda: x("""INSERT INTO core.player_match_advanced(season_id,match_id,team_id,player_id,progressive_passes,progressive_carries)
                                                  VALUES(2026,%s,%s,%s,14,9)""", (self.M, self.home, starter)),
            "match_events": lambda: x("""INSERT INTO core.match_events(season_id,match_id,team_id,player_id,seq,event_type,minute,period)
                                         VALUES(2026,%s,%s,%s,1,'red_card',30,'first_half')""", (self.M, self.home, scorer)),
        }
        x("UPDATE core.match_coverage SET events='ok' WHERE match_id=%s", (self.M,))
        self.addCleanup(x, "UPDATE core.match_coverage SET events='pending' WHERE match_id=%s", (self.M,))
        for table, arrive in late.items():
            with self.subTest(table):
                self.keep(table)
                x(f"DELETE FROM core.{table} WHERE season_id=2026 AND match_id=%s AND player_id IN (%s, %s)", (self.M, starter, scorer))
                x("UPDATE core.player_match_stats SET position_id=NULL WHERE match_id=%s AND player_id=%s", (self.M, starter))
                self.addCleanup(x, "UPDATE core.player_match_stats SET position_id=62 WHERE match_id=%s AND player_id=%s", (self.M, starter))
                self.race(self.M)
                self.assertEqual(self.step_now()["matches"], 1)
                first, versions = self.grades(self.M), (self.version(self.M), self.edition_version())
                self.assertEqual(self.step_now()["matches"], 0)
                arrive()
                publish(self.db, NOW, force=True)
                self.assertEqual(self.step_now()["matches"], 1)
                second = self.grades(self.M)
                player = scorer if table == "match_events" else starter
                self.assertGreater(abs(second[player][0] - first[player][0]), 0.01)
                self.assertAlmostEqual(second[player][6], first[player][0], delta=1e-6)
                if table == "lineup_players":
                    self.assertEqual((first[player][1], second[player][1]), ("winger", "centre_forward"))
                # The page: its match's and its edition's versions moved, and the next publication takes them.
                self.assertEqual((self.version(self.M), self.edition_version()), tuple(v + 1 for v in versions))
                self.assertIsNotNone(publish(self.db, NOW + PUBLISH_EVERY))
                # Graded with what the run would read: the grades of a match whose four kinds were there from the start.
                self.race(self.M)
                self.step_now()
                self.assertEqual({p: g[:5] for p, g in self.grades(self.M).items()}, {p: g[:5] for p, g in second.items()})
                # Once: nothing more is due, nor written.
                self.assertEqual(self.step_now(), {"matches": 0, "players": 0})

        with self.subTest("the year's run read the statistics without them"):
            x("DELETE FROM agg.match_grade_arrivals")
            x("UPDATE core.player_match_stats SET updated_at = %s - interval '1 minute' WHERE match_id=%s", (self.year_run[1], self.M))
            for table in late:
                x(f"UPDATE core.{table} SET updated_at = %s - interval '1 minute' WHERE season_id=2026 AND match_id=%s", (self.year_run[1], self.M))
            self.assertEqual(self.step_now()["matches"], 0)
            x("UPDATE core.lineup_players SET updated_at = clock_timestamp() WHERE season_id=2026 AND match_id=%s", (self.M,))
            self.assertEqual([self.step_now()["matches"] for _ in range(2)], [1, 0])

    def test_69q_a_match_whose_statistics_have_not_come_waits_for_them(self):
        self.keep("player_match_stats")
        self.race(self.M)
        self.db.execute("DELETE FROM core.player_match_stats WHERE season_id=2026 AND match_id=%s", (self.M,))
        self.db.execute("UPDATE core.lineup_players SET updated_at = clock_timestamp() WHERE season_id=2026 AND match_id=%s", (self.M,))
        self.addCleanup(self.db.execute, "UPDATE core.lineup_players SET updated_at = %s - interval '1 minute' WHERE season_id=2026 AND match_id=%s",
                        (self.year_run[1], self.M))
        self.assertEqual(self.step_now(), {"matches": 0, "players": 0})
        self.assertIsNone(self.arrival(self.M))

    def test_ranking_records_the_previous_cells_it_read_before_a_repair(self):
        from vega import level

        x = self.calc.execute
        digest = "SELECT agg.level_cells_digest(2025::smallint, %s)"
        recorded = "SELECT prev_digest FROM agg.level_runs WHERE season_id = 2026 AND status = 'published'"
        repair = "UPDATE agg.player_level_cells SET defence_sum = defence_sum + 99 WHERE season_id = 2025"
        score = level.season_players

        def repair_then_score(*args, **kwargs):
            x(repair)
            return score(*args, **kwargs)

        with self.calc.transaction(force_rollback=True):
            before = x(digest, (level.LEVEL_VERSION,)).fetchone()[0]
            with mock.patch.object(level, "season_players", repair_then_score):
                self.power.refresh_players(self.calc, 2026)
            after = x(digest, (level.LEVEL_VERSION,)).fetchone()[0]
            self.assertNotEqual(before, after)
            self.assertEqual(x(recorded).fetchone()[0], before)
            self.assertIn(2026, level.stale(self.calc))

        # A fresh pass sees the same repair before it reads the previous year.
        with self.calc.transaction(force_rollback=True):
            x(repair)
            self.assertIn(2026, level.stale(self.calc))
            self.power.refresh_players(self.calc, 2026)
            self.assertEqual(x(recorded).fetchone()[0], after)
            self.assertNotIn(2026, level.stale(self.calc))

    def test_69g_a_run_that_read_before_the_rows_spares_the_step_s_grades(self):
        # The run of 25 Nov: it reads the year, the match's rows arrive, the step grades them, the run writes.
        saved = self.db.execute("SELECT * FROM core.player_match_stats WHERE season_id=2026 AND match_id=%s", (self.M,)).fetchall()
        columns = [d.name for d in self.db.execute("SELECT * FROM core.player_match_stats LIMIT 0").description]
        with self.db.transaction():
            self.db.execute("DELETE FROM agg.player_match_grades WHERE season_id=2026 AND match_id=%s", (self.M,))
            self.db.execute("DELETE FROM core.player_match_stats WHERE season_id=2026 AND match_id=%s", (self.M,))
        from vega import level
        original, seen = level.season_players, {}

        def arrive_then_score(*args, **kwargs):
            # After the run's read, before its write.
            with self.db.transaction():
                with self.db.cursor() as cur:
                    cur.executemany(f"INSERT INTO core.player_match_stats({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))})", saved)
                self.db.execute("UPDATE core.player_match_stats SET updated_at = clock_timestamp() WHERE season_id=2026 AND match_id=%s", (self.M,))
            seen["step"] = self.step_now()
            return original(*args, **kwargs)

        with mock.patch.object(level, "season_players", arrive_then_score):
            self.power.refresh_players(self.calc, 2026)
        later = self.one("SELECT id FROM agg.power_runs WHERE kind='players' AND season_id=2026 AND status='published'")[0]
        try:
            self.assertEqual(seen["step"]["matches"], 1)
            kept = self.grades(self.M)
            self.assertEqual(set(kept), set(self.graded))  # the later run's delete spared them
            self.assertEqual({r[5] for r in kept.values()}, {self.year_run[0]})
            # The next pass reads the match again, with the later run's references.
            self.assertEqual(self.step_now()["matches"], 1)
            self.assertEqual(self.arrival(self.M)[2], later)
            self.assertLessEqual({r[5] for r in self.grades(self.M).values()}, {self.year_run[0], later})
            self.assertEqual(self.step_now()["matches"], 0)
        finally:
            # The year's run again, as setUpClass left it (M read).
            self.restore_year_run()

    def test_69h_a_run_that_started_after_the_step_deletes_a_grade_it_no_longer_computes(self):
        self.race(self.M)
        self.step_now()
        player = self.home * 100 + 9
        minutes = self.one("SELECT minutes_played FROM core.player_match_stats WHERE season_id=2026 AND match_id=%s AND player_id=%s", self.M, player)[0]
        with self.db.transaction():
            self.db.execute("UPDATE core.player_match_stats SET minutes_played = 0 WHERE season_id=2026 AND match_id=%s AND player_id=%s", (self.M, player))
        try:
            self.power.refresh_players(self.calc, 2026)
            self.assertNotIn(player, self.grades(self.M))
        finally:
            with self.db.transaction():
                self.db.execute("UPDATE core.player_match_stats SET minutes_played = %s WHERE season_id=2026 AND match_id=%s AND player_id=%s",
                                (minutes, self.M, player))
            self.restore_year_run()

    def test_RG6_a_run_leaves_every_prepared_match_ready(self):
        """The season's run after a corrected match: its references move, so do most grades, and only the corrected match waits
        (docs/audits/2026-12-27/FAILURE_MODES_REGRADE.md)."""
        from vega import dated_players

        ids = [i for (i,) in self.db.execute("SELECT id FROM core.matches WHERE season_id=2026 AND status='finished' ORDER BY id").fetchall()]
        dated_players._refresh(self.calc, 2026, ids)
        ready = lambda: [i for (i,) in self.db.execute("SELECT match_id FROM agg.dated_player_ready WHERE season_id=2026 ORDER BY 1").fetchall()]
        grades = lambda: dict(((m, p), z) for m, p, z in self.db.execute("SELECT match_id, player_id, z FROM agg.player_match_grades WHERE season_id=2026").fetchall())
        self.assertEqual(ready(), ids)
        before, fixed = grades(), ids[0]
        saved = self.db.execute("SELECT player_id, tackles FROM core.player_match_stats WHERE season_id=2026 AND match_id=%s", (fixed,)).fetchall()
        self.db.execute("UPDATE core.player_match_stats SET tackles = 9 WHERE season_id=2026 AND match_id=%s", (fixed,))
        try:
            self.power.refresh_players(self.calc, 2026)
            after = grades()
            moved = {m for (m, p), z in after.items() if m != fixed and z != before[(m, p)]}
            self.assertGreater(len(moved), 40)
            self.assertEqual(ready(), ids[1:])
            self.assertEqual(self.db.execute("""SELECT count(*) FROM agg.dated_player_facts f JOIN agg.dated_player_ready r USING (season_id, match_id)
                                                LEFT JOIN agg.player_match_grades g USING (season_id, match_id, player_id)
                                                WHERE f.grade_z IS DISTINCT FROM g.z""").fetchone(), (0,))
        finally:
            for player, tackles in saved:
                self.db.execute("UPDATE core.player_match_stats SET tackles = %s WHERE season_id=2026 AND match_id=%s AND player_id=%s", (tackles, fixed, player))
            self.restore_year_run()

    def test_69j_what_the_step_writes(self):
        untouched = ("agg.player_power", "agg.player_power_matches", "agg.player_contribution_refs", "agg.player_grade_exclusions")
        before = {t: self.db.execute(f"SELECT md5(coalesce(string_agg(t::text, ',' ORDER BY t::text), '')) FROM {t} t").fetchone()[0] for t in untouched}
        editions = self.edition_sums()  # as the last run wrote them, from the grades M has again (tearDown)
        self.race(self.M)
        with self.db.transaction():
            self.db.execute("DELETE FROM agg.player_grade_editions WHERE season_id=2026 AND competition_season_id=2")
        version, edition = self.version(self.M), self.edition_version()
        latest = self.one("SELECT max(updated_at) FROM core.player_match_stats WHERE season_id=2026 AND match_id=%s", self.M)[0]
        self.step_now()
        self.assertEqual((self.version(self.M), self.edition_version()), (version + 1, edition + 1))
        stats_at, graded_at, run, players = self.arrival(self.M)
        self.assertEqual((stats_at, run, players), (latest, self.year_run[0], len(self.graded)))
        # The match's players' sums, by the run's formula (the other players' rows were deleted above and stay so).
        sums = {r[2]: r for r in self.edition_sums()}
        expected = {r[2]: r for r in editions if r[2] in self.graded and self.graded[r[2]][2] >= 20}
        self.assertEqual(set(sums), {p for p, g in self.graded.items() if g[2] >= 20})
        for player, row in sums.items():
            self.assertEqual(row[:5], expected[player][:5], player)
            self.assertAlmostEqual(row[5], expected[player][5], delta=1e-3)
        after = {t: self.db.execute(f"SELECT md5(coalesce(string_agg(t::text, ',' ORDER BY t::text), '')) FROM {t} t").fetchone()[0] for t in untouched}
        self.assertEqual(after, before)
        # The editions' sums as the run left them, for the other tests.
        with self.db.transaction():
            self.db.execute("DELETE FROM agg.player_grade_editions WHERE season_id=2026 AND competition_season_id=2")
            with self.db.cursor() as cur:
                cur.executemany("INSERT INTO agg.player_grade_editions VALUES (%s,%s,%s,%s,%s,%s)", editions)

    def test_reference_ties_survive_a_round_trip(self):
        # Ties need the same quantile midpoint after the references leave memory.
        contributions = [0.0] * 45 + [1.0] * 10 + [2.0] * 15
        original = self.power.grade_references([("winger", 1, 90, c) for c in contributions])
        with self.calc.transaction(force_rollback=True):
            self.power.write_grade_references(self.calc, 2025, original)
            saved = self.power.read_grade_references(self.calc, 2025)
        for c in sorted(set(contributions)):
            with self.subTest(contribution=c):
                self.assertEqual(self.power.match_index("winger", 1, c, saved),
                                 self.power.match_index("winger", 1, c, original))
        self.assertEqual(saved["roles"], original["roles"])
        self.assertEqual(saved["spreads"], original["spreads"])
        self.assertEqual(saved["quantiles"], original["quantiles"])

    def test_arrival_after_the_year_closes_keeps_the_published_grades(self):
        # Exercise every role and every match of the reference year in one pass.
        now = datetime(2026, 8, 1, 16, tzinfo=timezone.utc)
        x = self.db.execute
        grades = """SELECT match_id, player_id, z, first_z, xmin FROM agg.player_match_grades
                    WHERE season_id=2025 ORDER BY match_id, player_id"""
        with self.db.transaction(force_rollback=True):
            x("""UPDATE agg.power_runs SET started_at=%s, finished_at=%s
                 WHERE kind='players' AND status='published' AND season_id=2025""",
              (now - timedelta(hours=12), now - timedelta(hours=11)))
            x("UPDATE core.player_match_stats SET updated_at=%s WHERE season_id=2025", (now - timedelta(minutes=20),))
            x("SET LOCAL ROLE vega_calc")
            before = x(grades).fetchall()
            self.assertEqual(len(before), len(pairs()) * 2 * len(SQUAD))
            done = self.step.refresh(self.db, now, window=timedelta(days=365), limit=len(pairs()))
            self.assertEqual(done, {"matches": len(pairs()), "players": len(before)})
            after = x(grades).fetchall()
            self.assertEqual(len(after), len(before))
            changed = [(a, b) for a, b in zip(before, after) if a != b]
            self.assertEqual(len(changed), 0, changed[:3])
            # The upsert ignores tiny movements. Check the actual candidates too.
            staged = x("SELECT match_id, player_id, z FROM arrival_grades_now ORDER BY match_id, player_id").fetchall()
            self.assertEqual(staged, [g[:3] for g in before])

    def test_69l_the_run_keeps_its_contribution_references(self):
        refs, rows = self.captured["refs"], self.captured["rows"]
        kept = self.power.read_contribution_refs(self.calc, 2026, self.year_run[0])
        self.assertEqual(set(kept), set(refs))
        self.assertEqual({r for (r,) in self.db.execute("SELECT DISTINCT run_id FROM agg.player_contribution_refs WHERE award_season=2026").fetchall()},
                         {self.year_run[0]})
        for key, (expect, s) in refs.items():
            k_expect, k_s = kept[key]
            self.assertAlmostEqual(k_s, s, delta=1e-9, msg=key)
            for r in rows:
                if r["role"] == key[0]:
                    try:
                        want = expect(r)
                    except TypeError:  # an attempts column blank in this row
                        continue
                    self.assertAlmostEqual(k_expect(r), want, delta=1e-9, msg=key)


if __name__ == "__main__":
    unittest.main()
