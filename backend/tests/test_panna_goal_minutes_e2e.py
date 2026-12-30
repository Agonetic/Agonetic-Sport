"""The minute of an Opta goal, card, change or shot is the one being played, as the press writes it, from the nightly files to
the views the read API reads (docs/audits/2026-12-30/FAILURE_MODES_GOAL_MINUTES.md). Written before the implementation.

  python3 backend/ci/run_suites.py test_panna_goal_minutes_e2e
"""

import json
import re
from unittest import mock

import psycopg
import pyarrow as pa
import pyarrow.parquet as pq

from test_panna_halves_e2e import A, CARD, DSN, GOAL, H, MISS, OFF, ON, ROOT, OptaFilesCase

SQL = ROOT / "sql"
FIRST, SECOND = "first_half", "second_half"
# What each view of the read API that gives an event's or a shot's minute was before the migration, for the parity.
FORMER = {"match_event_rows": "031", "match_goals": "012", "player_cards": "023", "match_inplay_events": "204", "match_shot_rows": "245",
          "match_shots": "245", "team_change_matches": "259"}
# A match as a file with seconds writes it, and each row as the press does: (kind, minute gone by, second, half, the minute being played).
PLAYED = [("goal", 0, 40, FIRST, 1), ("goal", 16, 27, FIRST, 17), ("yellow_card", 45, 30, FIRST, 46), ("goal", 47, 10, FIRST, 48),
          ("substitution", 45, 0, SECOND, 46), ("goal", 45, 20, SECOND, 46), ("red_card", 81, 5, SECOND, 82), ("goal", 90, 15, SECOND, 91),
          ("goal", 94, 3, SECOND, 95)]


def feed(key, rows=PLAYED, seconds=True):
    """The three files of a match whose events are `rows`. A match without seconds has its minutes as they are played, and no raw action."""
    events, shots, raw = [], [], []
    for i, (kind, minute, second, half, played) in enumerate(rows, start=1):
        at = (minute, second) if seconds else (played, 0)
        side, who = (H, f"h{i % 4 + 1}") if i % 2 else (A, f"a{i % 3 + 1}")
        events.append((key, kind, *at, side, who, "h1" if kind == "substitution" and side == H else "a1" if kind == "substitution" else None))
        types = {"goal": [GOAL], "substitution": [OFF, ON]}.get(kind, [CARD])
        raw += [(key, i, t, 1 if half == FIRST else 2, *at, side, who) for t in types if seconds]
        if kind == "goal":
            shots.append((key, i, *at, side, who, GOAL))
    return {"events": events, "shots": shots, "raw": raw}


def together(*feeds):
    return {name: [row for f in feeds for row in f[name]] for name in ("events", "shots", "raw")}


EVENTS, GOALS = sorted(played for *_, played in PLAYED), sorted(played for kind, *_, played in PLAYED if kind == "goal")


class GoalMinutesTest(OptaFilesCase):
    def minutes(self, mid):
        """The minutes the match page writes: its events', then its goals' on the shot map."""
        return tuple(sorted(m for m, _p in self.served(view, mid, order)) for view, order in (("match_event_rows", "seq"), ("match_shots", "shot_no")))

    def aged(self):
        """The matches of more than sixty days were read by an earlier night: this one leaves them alone."""
        self.db.execute("UPDATE core.matches SET updated_at = now() - interval '1 day'")
        self.db.execute("UPDATE ops.resource_versions SET updated_at = now() - interval '1 day'")

    def served(self, view, mid, order="seq"):
        return self.db.execute(f"SELECT minute::int, period FROM api.{view} WHERE season_id = 2026::smallint AND match_id = %s ORDER BY {order}", (mid,)).fetchall()

    def clocks(self):
        """Which families of which matches count the minutes gone by, with what a write that changed nothing leaves alone."""
        return {(m, f): x for m, f, x in self.db.execute("SELECT match_id, family::text, xmin::text FROM ops.elapsed_minutes ORDER BY 1, 2")}

    def pitchapi(self, mid, *minutes):
        """The same family as PitchAPI writes it: the minute being played, an added time on each event, on a shot only when there is one."""
        self.db.execute("DELETE FROM core.match_events WHERE match_id = %s", (mid,))
        self.db.execute("DELETE FROM core.shots WHERE match_id = %s", (mid,))
        for no, minute in enumerate(minutes, start=1):
            self.db.execute("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, minute_added, period, player_id)
                               VALUES (2026, %s, %s, %s, 'goal', %s, 0, 'first_half', %s)""", (mid, self.team[H], no, minute, self.player["h1"]))
            self.db.execute("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, period, minute, player_id, outcome)
                               VALUES (2026, %s, %s, %s, %s, 'first_half', %s, %s, 'goal')""", (mid, self.team[H], no, f"s_{no:06d}", minute, self.player["h1"]))
        self.db.execute("""INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%(m)s, 'events', 'pitchapi'), (%(m)s, 'shots', 'pitchapi')
                           ON CONFLICT (match_id, family) DO UPDATE SET provider = 'pitchapi'""", {"m": mid})

    def test_GM1_every_view_gives_the_minute_being_played(self):
        """A goal at 16:27 is the 17th minute's. Both halves run on past their end; the base and its calculations keep the file's minute."""
        mid = self.match("om", score=(3, 3))
        self.sync(**feed("om"))
        told = [(played, half) for _k, _m, _s, half, played in PLAYED]
        self.assertEqual([m for _t, m, _p, _w in self.events(mid)], [m for _k, m, *_ in PLAYED])
        self.assertEqual(self.served("match_event_rows", mid), told)
        goals = [(played, half) for kind, _m, _s, half, played in PLAYED if kind == "goal"]
        self.assertEqual(self.served("match_goals", mid), goals)
        for view in ("match_shot_rows", "match_shots"):
            with self.subTest(view=view):
                self.assertEqual(sorted(self.served(view, mid, "shot_no")), sorted(goals))
        self.assertEqual(self.served("player_cards", mid), [(46, FIRST), (82, SECOND)])
        inplay = self.db.execute("SELECT kind, minute, minute_added FROM api.match_inplay_events WHERE season_id = 2026::smallint AND match_key = %s ORDER BY seq", (mid,)).fetchall()
        self.assertEqual(inplay, [("red" if kind == "red_card" else "goal", played, 0) for kind, _m, _s, _h, played in PLAYED if kind in ("goal", "red_card")])

    def test_GM2_a_feed_without_seconds_already_gives_it(self):
        """One match in four, that adding a minute everywhere would break."""
        timed, plain = self.match("om", score=(3, 3)), self.match("plain", score=(3, 3), days=11)
        self.sync(**together(feed("om"), feed("plain", seconds=False)))
        self.assertEqual(sorted(m for _t, m, _p, _w in self.events(plain)), EVENTS)
        self.assertEqual(self.served("match_event_rows", plain), [(m, p) for _t, m, p, _w in self.events(plain)])
        self.assertEqual((self.minutes(plain), self.minutes(timed)), ((EVENTS, GOALS), (EVENTS, GOALS)))
        self.assertEqual(list(self.clocks()), [(timed, "events"), (timed, "shots")])

    def test_GM3_events_and_shots_are_judged_apart(self):
        """Some feeds print the minute being played on a goal, and the clock on its shot: both are the 17th minute."""
        mid = self.match("om", score=(1, 0))
        self.sync(events=[("om", "goal", 17, 0, H, "h1", None), ("om", "yellow_card", 60, 0, A, "a1", None)],
                  shots=[("om", 1, 16, 27, H, "h1", GOAL), ("om", 2, 30, 12, A, "a1", MISS)])
        self.assertEqual([m for m, _p in self.served("match_event_rows", mid)], [17, 60])
        self.assertEqual([m for m, _p in self.served("match_shots", mid, "shot_no")], [17, 31])
        self.assertEqual(list(self.clocks()), [(mid, "shots")])

    def test_GM4_a_row_of_pitchapi_is_never_moved(self):
        """Its goal is already right, whatever the file of Opta says of the same match: before that file's rows take its place, or if they never do."""
        from vega.panna.clocks import read_clocks, settle_clocks

        mid = self.match("om", score=(2, 0))
        self.pitchapi(mid, 17, 29)
        self.sync(events=[("om", "goal", 16, 27, H, "h1", None), ("om", "goal", 28, 5, H, "h1", None)],
                  shots=[("om", 1, 16, 27, H, "h1", GOAL), ("om", 2, 28, 5, H, "h1", GOAL)])
        for view, order in (("match_event_rows", "seq"), ("match_shots", "shot_no")):
            self.assertEqual([m for m, _p in self.served(view, mid, order)], [17, 29], view)
        self.pitchapi(mid, 17, 29)
        self.assertEqual(list(self.clocks()), [(mid, "events"), (mid, "shots")])
        for view, order in (("match_event_rows", "seq"), ("match_goals", "seq"), ("match_shot_rows", "shot_no"), ("match_shots", "shot_no")):
            self.assertEqual([m for m, _p in self.served(view, mid, order)], [17, 29], view)
        files = self.dir / "run1"
        for family, name in (("events", "opta_events.parquet"), ("shots", "opta_shot_events.parquet")):
            self.assertEqual(settle_clocks(self.db, family, files / name, read_clocks(files / name))[1], [])

    def test_GM5_the_clock_is_known_before_the_rows_arrive(self):
        """Else a goal right at the final whistle would lose a minute until the end of the import, each night."""
        from vega.panna import sync

        mid = self.match("om", score=(1, 0))
        self.pitchapi(mid, 17)
        seen = []
        for name in ("load_events", "load_shot_events"):
            real = getattr(sync, name)

            def spy(conn, *args, _real=real, **kwargs):
                seen.append(list(self.clocks()))
                return _real(conn, *args, **kwargs)

            patched = mock.patch.object(sync, name, spy)
            patched.start()
            self.addCleanup(patched.stop)
        self.sync(events=[("om", "goal", 16, 27, H, "h1", None)], shots=[("om", 1, 16, 27, H, "h1", GOAL)])
        self.assertEqual(seen, [[(mid, "events")], [(mid, "events"), (mid, "shots")]])

    def test_GM6_a_match_read_long_ago_gets_its_clock_without_being_read_again(self):
        """The import leaves alone the matches of more than sixty days: their goals are a minute too low all the same."""
        old, new = self.match("old", score=(3, 3), days=200), self.match("new", score=(3, 3))
        files = together(feed("old"), feed("new"))
        for _night in range(2):  # the halves the last file tells move the rows the first two wrote: the second night finds nothing to do
            self.sync(**files)
        self.db.execute("DELETE FROM ops.elapsed_minutes")
        self.aged()
        before = self.state(old, new)
        done = self.sync(**files)
        self.assertEqual(self.state(old, new), before)
        self.assertEqual((self.minutes(old), self.minutes(new)), ((EVENTS, GOALS), (EVENTS, GOALS)))
        self.assertEqual({name: done["details"][name]["clocks"] for name in ("opta_events.parquet", "opta_shot_events.parquet")},
                         dict.fromkeys(("opta_events.parquet", "opta_shot_events.parquet"), {"elapsed": 2, "played": 0, "added": 2, "removed": 0, "left": 0, "pages": 0}))
        # The night after, with the same files, writes nothing: neither a clock, nor a mark that would renew the answers of the API.
        marks = "SELECT count(*) FROM ops.data_changes WHERE relation LIKE '%%elapsed_minutes'"
        held, told = self.clocks(), self.db.execute(marks).fetchone()
        self.sync(**files)
        self.assertEqual((self.clocks(), self.db.execute(marks).fetchone()), (held, told))

    def test_GM7_a_clock_is_that_of_the_rows_of_the_base(self):
        """A file that counts an old match another way does not reach its rows: a minute added to them would be one too many."""
        for key, first, later in (("om", False, True), ("back", True, False)):
            with self.subTest(match=key):
                mid = self.match(key, score=(3, 3), days=200)
                self.match(f"{key}_new", score=(3, 3))
                self.sync(**together(feed(key, seconds=first), feed(f"{key}_new")))
                self.aged()
                held = sorted(m for _t, m, _p, _w in self.events(mid))
                done = self.sync(**together(feed(key, seconds=later), feed(f"{key}_new")))
                self.assertEqual(sorted(m for _t, m, _p, _w in self.events(mid)), held, "the rows are still the first file's")
                self.assertEqual(self.minutes(mid), (EVENTS, GOALS))
                self.assertEqual([done["details"][name]["clocks"]["left"] for name in ("opta_events.parquet", "opta_shot_events.parquet")], [1, 1])

    def test_GM8_a_recent_match_whose_file_changes_its_clock_follows_it(self):
        """Its rows are written again the same night: its minutes are right after each import, both ways."""
        mid, other = self.match("om", score=(3, 3)), self.match("other", score=(3, 3), days=11)
        for seconds in (False, True, False):
            self.sync(**together(feed("om", seconds=seconds), feed("other")))
            self.assertEqual((self.minutes(mid), self.minutes(other)), ((EVENTS, GOALS), (EVENTS, GOALS)), seconds)
            self.assertEqual({m for m, _f in self.clocks()}, {mid, other} if seconds else {other}, seconds)

    def test_GM9_a_file_that_lost_its_seconds_changes_nothing(self):
        """Not one second in a whole file: it tells nothing of any match, and takes no clock back."""
        mid = self.match("om", score=(3, 3))
        self.sync(**feed("om"))
        held = self.clocks()
        blank = feed("om")
        self.sync(events=[(*row[:3], 0, *row[4:]) for row in blank["events"]], shots=[(*row[:3], 0, *row[4:]) for row in blank["shots"]])
        self.assertEqual((self.clocks(), self.minutes(mid)), (held, (EVENTS, GOALS)))

    def test_GM10_the_kicks_of_a_shoot_out_keep_their_minute(self):
        """They belong to no minute of the match."""
        mid = self.match("om", score=(0, 0))
        self.sync(**feed("om"))
        self.db.execute("UPDATE core.match_events SET period = 'penalties', minute = 120 WHERE match_id = %s AND seq = 9", (mid,))
        self.db.execute("UPDATE core.shots SET period = 'penalties', minute = 120 WHERE match_id = %s AND shot_no = 6", (mid,))
        self.assertEqual(self.served("match_event_rows", mid)[-1], (120, "penalties"))
        for view in ("match_shot_rows", "match_shots"):
            self.assertEqual(self.served(view, mid, "shot_no")[-1], (120, "penalties"))

    def test_GM11_the_first_change_of_a_club_is_at_the_minute_being_played(self):
        """The average of a club's page mixes the matches of both sources: the 60th minute was the 59th in one of them."""
        elapsed, plain, pause = self.match("om", score=(1, 0)), self.match("plain", score=(1, 0), days=11), self.match("late", score=(1, 0), days=12)
        rows = [("om", "goal", 9, 12), ("om", "substitution", 59, 30), ("plain", "goal", 10, 0), ("plain", "substitution", 60, 0), ("late", "goal", 9, 12), ("late", "substitution", 46, 30)]
        self.sync(events=[(key, kind, minute, second, H, "h2", "h3" if kind == "substitution" else None) for key, kind, minute, second in rows],
                  raw=[("late", 1, OFF, 1, 46, 30, H, "h2"), ("late", 1, ON, 1, 46, 30, H, "h3")])
        first = dict(self.db.execute("SELECT match_key, change_minute FROM api.team_change_matches WHERE season_id = 2026::smallint AND team_key = %s", (self.team[H],)))
        # In the added time of the first half, the first change is the 45th minute's, as before.
        self.assertEqual(first, {elapsed: 60, plain: 60, pause: 45})

    def test_GM12_without_a_clock_every_view_gives_what_it_gave(self):
        """Between the Deploy and the first night: the same rows, column for column, as the views had before."""
        for key, days, seconds in (("om", 10, True), ("plain", 11, False)):
            self.match(key, score=(3, 3), days=days)
        self.pitchapi(self.match("third", score=(2, 0), days=12), 17, 29)
        self.sync(**together(feed("om"), feed("plain", seconds=False)))
        self.db.execute("DELETE FROM ops.elapsed_minutes")
        self.db.execute("CREATE SCHEMA before")
        for view, number in FORMER.items():
            text = next(SQL.glob(f"{number}_*.sql")).read_text()
            body = re.search(rf"CREATE (?:OR REPLACE )?VIEW api\.{view} AS\n(.*?);\n", text, re.S).group(1)
            self.db.execute(f"CREATE VIEW before.{view} AS {body}")
            now, then = f"SELECT * FROM api.{view}", f"SELECT * FROM before.{view}"
            with self.subTest(view=view):
                self.assertGreater(self.db.execute(f"SELECT count(*) FROM api.{view}").fetchone()[0], 0)
                self.assertEqual(self.db.execute(f"({now} EXCEPT ALL {then}) UNION ALL ({then} EXCEPT ALL {now})").fetchall(), [])

    def test_GM13_no_view_of_the_api_gives_a_minute_of_the_file(self):
        """A view added later that reads the events or the shots gives the minute being played too, or says here why not."""
        apart = {"api.archive_goals": "the minute an archive writes, as text"}
        rows = self.db.execute("""
            WITH RECURSIVE uses AS (
              SELECT DISTINCT r.ev_class AS view, d.refobjid AS source, d.refobjsubid AS col
              FROM pg_rewrite r JOIN pg_depend d ON d.classid = 'pg_rewrite'::regclass AND d.objid = r.oid
              WHERE d.refclassid = 'pg_class'::regclass AND d.refobjid <> r.ev_class
            )
            SELECT v.view::regclass::text, bool_or(c.source = 'ops.elapsed_minutes'::regclass)
            FROM (SELECT DISTINCT u.view FROM uses u JOIN pg_attribute a ON a.attrelid = u.source AND a.attnum = u.col AND a.attname = 'minute'
                  JOIN pg_class k ON k.oid = u.view AND k.relnamespace = 'api'::regnamespace
                  WHERE u.source IN ('core.match_events'::regclass, 'core.shots'::regclass)) v
            JOIN uses c USING (view) GROUP BY 1 ORDER BY 1""").fetchall()
        self.assertEqual({view for view, told in rows if not told and view not in apart}, set())
        self.assertEqual({view for view, told in rows if told}, {f"api.{view}" for view in FORMER})

    def test_GM14_one_match_is_read_by_its_key_alone(self):
        """The clock costs a read of one match one look at its own key, and nothing on the disk of a temporary file."""
        mids = [self.match(f"m{i}", score=(3, 3), days=i + 1) for i in range(12)]
        self.sync(**together(*(feed(f"m{i}") for i in range(12))))
        self.db.execute("INSERT INTO ops.elapsed_minutes(match_id, family) SELECT 1000000 + n, f::ops.fetch_family FROM generate_series(1, 20000) n, unnest(ARRAY['events', 'shots']) f")
        self.db.execute("ANALYZE ops.elapsed_minutes, core.match_events, core.shots")

        def nodes(plan):
            yield plan
            for child in plan.get("Plans", ()):
                yield from nodes(child)

        for view, key in (("match_event_rows", "match_id"), ("match_shot_rows", "match_id"), ("match_shots", "match_id"), ("match_inplay_events", "match_key"), ("team_change_matches", "match_key")):
            with self.subTest(view=view):
                plan = self.db.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * FROM api.{view} WHERE season_id = 2026::smallint AND {key} = %s", (mids[3],)).fetchone()[0]
                plan = plan if isinstance(plan, list) else json.loads(plan)
                seen = list(nodes(plan[0]["Plan"]))
                clock = [n for n in seen if n.get("Relation Name") == "elapsed_minutes" and n["Actual Loops"]]
                self.assertTrue(clock and all("Index" in n["Node Type"] for n in clock), clock)
                self.assertLessEqual(sum(n["Actual Rows"] * n["Actual Loops"] for n in clock), len(PLAYED))
                self.assertEqual(sum(n.get("Temp Written Blocks", 0) for n in seen), 0)

    def test_GM15_each_role_has_what_it_needs_and_no_more(self):
        """The importer writes the clocks, the calculator reads them for the kept pages, the read API sees the views alone."""
        rights = {role: [kind for kind in ("SELECT", "INSERT", "UPDATE", "DELETE")
                         if self.db.execute("SELECT has_table_privilege(%s, 'ops.elapsed_minutes', %s)", (role, kind)).fetchone()[0]]
                  for role in ("vega_collect", "vega_calc", "vega_read")}
        self.assertEqual(rights, {"vega_collect": ["SELECT", "INSERT", "UPDATE", "DELETE"], "vega_calc": ["SELECT"], "vega_read": []})
        mid = self.match("om", score=(3, 3))
        self.sync(**feed("om"))
        self.db.execute("SET ROLE vega_read")
        try:
            self.assertEqual(self.served("match_event_rows", mid)[1], (17, FIRST))
        finally:
            self.db.execute("RESET ROLE")

    def test_GM16_a_column_of_seconds_with_nothing_in_it_stops_nothing(self):
        """The files are made elsewhere, and a column that lost its figures is read as booleans or as NaN: such a file says nothing of
        any clock. Its goals are loaded all the same, as they were before the clocks."""
        import test_panna_halves_e2e as files

        timed, plain = self.match("om", score=(3, 3)), self.match("plain", score=(3, 3), days=11)
        rows = together(feed("om"), feed("plain", seconds=False))
        self.sync(**rows)
        held = self.clocks()
        for label, empty in (("booleans", lambda n: pa.nulls(n, pa.bool_())), ("untyped", pa.nulls), ("NaN", lambda n: pa.array([float("nan")] * n))):
            with self.subTest(column=label):
                self.db.execute("DELETE FROM core.match_events")
                self.db.execute("DELETE FROM core.shots")
                self.db.execute("DELETE FROM ops.family_provenance")

                def emptied(make):
                    def made(path, rows):
                        table = pq.read_table(make(path, rows))
                        pq.write_table(table.set_column(table.column_names.index("second"), "second", empty(table.num_rows)), path)
                        return path
                    return made

                with mock.patch.object(files, "events_file", emptied(files.events_file)), mock.patch.object(files, "shots_file", emptied(files.shots_file)):
                    self.sync(events=rows["events"], shots=rows["shots"])
                self.assertEqual((self.clocks(), self.minutes(timed), self.minutes(plain)), (held, (EVENTS, GOALS), (EVENTS, GOALS)))

    def test_GM17_a_clock_that_fails_leaves_the_goals_to_be_loaded(self):
        """The night says it went wrong; its goals are in the base, a minute early at worst. An error of the load itself stays one."""
        from vega.panna import clocks, sync

        def night(**files):
            """What the import really said: the shared helper wants every night to end well."""
            said, real = [], sync.run_sync

            def run(*args, **kwargs):
                said.append(real(*args, **kwargs))
                return {**said[0], "status": "ok", "errors": 0}

            with mock.patch.object(sync, "run_sync", run):
                self.sync(**files)
            states = self.db.execute("SELECT DISTINCT status FROM ops.panna_sync_state WHERE asset_name LIKE 'opta_%%' ORDER BY 1").fetchall()
            return said[0]["status"], said[0]["errors"], [state for state, in states]

        for step in ("read_clocks", "settle_clocks"):
            with self.subTest(fails=step):
                mid = self.match(step, score=(3, 3))
                with mock.patch.object(clocks, step, side_effect=RuntimeError("no clock tonight")):
                    self.assertEqual(night(**feed(step)), ("partial", 2, ["ok"]))
                self.assertEqual(([m for _t, m, _p, _w in self.events(mid)], len(self.shots(mid))), ([m for _k, m, *_ in PLAYED], len(GOALS)))
                self.sync(**feed(step))  # the night after, all is well again
                self.assertEqual(self.minutes(mid), (EVENTS, GOALS))
        with mock.patch.object(sync, "load_events", side_effect=RuntimeError("no goal tonight")), mock.patch.object(sync, "load_shot_events", side_effect=RuntimeError("no shot tonight")):
            self.assertEqual(night(**feed("read_clocks")), ("partial", 2, ["error"]))
        # What fails once, a lock not given in time, is done after the load: the goals of the evening have their minute that night.
        for step in ("read_clocks", "settle_clocks"):
            with self.subTest(fails_once=step):
                mid, real, tried = self.match(f"once {step}", score=(3, 3)), getattr(clocks, step), set()

                def once(*args):
                    path = next(str(arg) for arg in args if str(arg).endswith(".parquet"))
                    if path not in tried:
                        tried.add(path)
                        raise psycopg.errors.LockNotAvailable("canceling statement due to lock timeout")
                    return real(*args)

                with mock.patch.object(clocks, step, once):
                    self.assertEqual(night(**feed(f"once {step}")), ("ok", 0, ["ok"]))
                self.assertEqual((len(tried), self.minutes(mid)), (2, (EVENTS, GOALS)))

    def test_GM18_a_kept_page_does_not_outlive_its_minutes(self):
        """The calculator makes the kept pages again in turn, for hours when the first night moves thousands of matches: the goal would be at the
        16th minute on the page and at the 17th in the list beside it. A page whose minutes moved is read live until it is made again."""
        from vega.panna.clocks import settled_clocks

        old, plain = self.match("old", score=(3, 3), days=200), self.match("plain", score=(3, 3), days=201)
        files = together(feed("old"), feed("plain", seconds=False))
        for _night in range(2):
            self.sync(**files)
        self.db.execute("DELETE FROM ops.elapsed_minutes")
        self.aged()

        def keep():
            self.db.execute("DELETE FROM agg.match_pages")
            self.db.execute("""INSERT INTO agg.match_pages(match_id, id, form, revision, version, stamp, digest, read_at, body)
                               SELECT m.id, 'm_v' || lpad(m.id::text, 7, '0'), 'f1', m.revision, coalesce(v.version, 0), repeat('a', 32), repeat('b', 64), now(), '16'
                               FROM core.matches m LEFT JOIN ops.resource_versions v ON v.resource_kind = 'match' AND v.resource_id = m.id""")

        def given():
            return {int(key[3:]) for key, in self.db.execute("SELECT id FROM api.match_pages")}

        keep()
        self.assertEqual(given(), {old, plain})
        self.sync(**files)
        self.assertEqual((self.minutes(old), self.minutes(plain)), ((EVENTS, GOALS), (EVENTS, GOALS)))
        self.assertEqual(given(), {plain})
        # The night after moves no minute: every page stays, and none is written again.
        keep()
        marks = "SELECT match_id, xmin::text FROM agg.match_pages ORDER BY 1"
        held = self.db.execute(marks).fetchall()
        self.sync(**files)
        self.assertEqual((given(), self.db.execute(marks).fetchall()), ({old, plain}, held))
        # The importer has no right on the calculator's tables: it goes through the calculator's connection, or leaves the page to its turn.
        path = self.dir / "run1" / "opta_events.parquet"
        with psycopg.connect(DSN, autocommit=True) as importer, psycopg.connect(DSN, autocommit=True) as calculator:
            importer.execute("SET ROLE vega_collect")
            calculator.execute("SET ROLE vega_calc")

            class Busy:
                """The calculator's four connections are taken, at the first question only."""
                asked = 0

                def execute(self, *args):
                    self.asked += 1
                    if self.asked == 1:
                        raise psycopg.OperationalError('too many connections for role "vega_v2_calc"')
                    return calculator.execute(*args)

            for through, left in ((None, {old, plain}), (calculator, {plain}), (Busy(), {plain})):
                self.db.execute("DELETE FROM ops.elapsed_minutes")
                keep()
                with settled_clocks(importer, "events", path, through) as said:
                    pass
                self.assertEqual((said["added"], said["pages"], said.get("error"), given()), (1, len({old, plain} - left), None, left))
        # The calculator may be reading the page just then, at its former minutes. Its answer is older than the row, which refuses it (MK-D3).
        self.db.execute("DELETE FROM ops.elapsed_minutes")
        keep()
        for family, name in (("events", "opta_events"), ("shots", "opta_shot_events")):
            asked, = self.db.execute("SELECT clock_timestamp()").fetchone()
            with settled_clocks(self.db, family, path.with_name(f"{name}.parquet")):
                pass
            self.assertGreater(self.db.execute("SELECT read_at FROM agg.match_pages WHERE match_id = %s", (old,)).fetchone()[0], asked, family)
