"""Replay the source read, the season calendar, a stale primary refresh, and the next table read on PG18."""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from template_base import fresh, role_dsn
from vega.normalize import normalize_family
from vega.sources import sportscore
from vega.store import Store, StoreError

DSN = os.getenv("VEGA_V2_SOURCES_TEST_DSN")
ARM, BUL, ESP, TUN = "l_v0000260", "l_v0000270", "l_3kyHLd", "l_v0000332"
SIDES = {
    ARM: [("Van", "233np422ef71q3elcu1tqpe96"), ("Sardarapat", "1xbvyokv7i6retzwi0gyp5zx0"),
          ("Gandzasar", "2evrs5ueow5u3fw9gto1rbswk"), ("Syunik", "d3sn63wt5jftkio0riwj9qri5")],
    BUL: [("Spartak Varna", "58qugv325er2846lbm4gvjzlp"), ("CSKA 1948 Sofia", "4kazatxv1xzxdg2470lxzbdyi"),
          ("Levski Sofia", "c3yrcw3g5bj4rlmcxw9i8tale"), ("Dunav Ruse", "dh8dclby3pro34ot9l49iflw")],
    TUN: [("AS Marsa", "cbkl7ahrcwzkn5a23dbs99msw"), ("Etoile Sahel", "8uspwtlw2da5l8x4ga4mtq8fo")],
    ESP: [("CD Tenerife", "t_0xIzhj"), ("FC Andorra", "t_4HU7yw")],
}


@unittest.skipUnless(DSN, "local sources database required")
class ReviewedLeagueResults(unittest.TestCase):
    def setUp(self):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_sources_test":
            raise RuntimeError("only a disposable local sources database")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.store = Store(self.db)

    def league(self, key, year=2026, extra=()):
        self.key, self.year = key, year
        self.instant = datetime(year, 12, 29, tzinfo=timezone.utc)
        self.teams = SIDES[key] + list(extra) + [("Northport", "t_012300"), ("Southport", "t_012301")]
        self.store.season(f"{year}/{year + 1}")
        source = "pitchapi" if key == ESP else "opta"
        cid = self.x("INSERT INTO core.competitions(name,kind) VALUES ('Test Division','league') RETURNING id").fetchone()[0]
        self.ed = self.x("""INSERT INTO core.competition_seasons(competition_id, season_id, is_current, native_label)
                            VALUES (%s,%s,true,%s) RETURNING id""", (cid, year, f"{year}/{year+1}")).fetchone()[0]
        link = "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES (%s,%s,%s,%s)"
        self.x(link, ("competition", source, sportscore.OPTA_LEAGUES.get(key, key), cid))
        self.ids = []
        for name, provider_key in self.teams:
            tid = self.x("INSERT INTO core.teams(name) VALUES (%s) RETURNING id", (name,)).fetchone()[0]
            self.ids.append(tid)
            self.x(link, ("team", source, provider_key, tid))
            self.x("INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)", (tid, self.ed))
        for i in range(len(self.teams) - 2):
            self.game(i, -1 if i % 2 else -2, date(year, 10, i + 1), (0, 0))

    def game(self, h, a, day, score, status="finished", key=None):
        source = "pitchapi" if self.key == ESP else "opta"
        mid = self.x("""INSERT INTO core.matches(competition_season_id,season_id,match_date,home_team_id,away_team_id,
                                                home_score,away_score,status,source)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                     (self.ed, self.year, day, self.ids[h], self.ids[a], *score, status, source)).fetchone()[0]
        if key:
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES ('match',%s,%s,%s)""", (source, key, mid))
        return mid

    def widget(self, *additional):
        rows = {}
        for tid, values in self.x("SELECT team_id, results FROM core.table_results(%s)", (self.ed,)):
            i = self.ids.index(tid)
            rows[i] = dict(zip(("p", "w", "d", "l", "gf", "ga"), values), team=self.teams[i][0])
        for h, a, x, y in additional:
            for i, gf, ga in [(h, x, y), (a, y, x)]:
                r = rows[i]
                r["p"] += 1
                r["w" if gf > ga else "l" if gf < ga else "d"] += 1
                r["gf"] += gf
                r["ga"] += ga
        for r in rows.values():
            r["pts"] = r["w"] * 3 + r["d"]
        return [dict(r, pos=n) for n, r in enumerate(sorted(rows.values(), key=lambda r: (-r["pts"], r["team"])), 1)]

    def read(self, rows):
        self.instant += timedelta(minutes=5)
        def get(_url):
            return {"sport": "football", "competition_slug": sportscore.LEAGUES[self.key], "tables": [{"rows": rows}]}
        with self.db.transaction():
            return sportscore.run(self.db, get, "standings:" + self.key, self.instant)

    def schedule(self):
        return self.x("""SELECT home_name,away_name,day,status,score_home,score_away,time_utc
                         FROM api.fixtures WHERE competition_season_id=%s ORDER BY day,match_id""", (self.ed,)).fetchall()

    def table(self):
        return {name: (p, points, position) for name, p, points, position in self.x(
            "SELECT name,played,points,position FROM api.standing_rows WHERE competition_season_id=%s", (self.ed,))}

    def snapshot(self):
        return self.x("""SELECT id,xmin::text,revision,updated_at FROM core.matches
                         WHERE competition_season_id=%s ORDER BY id""", (self.ed,)).fetchall()

    def scorers(self, *args, status="ok", year=None, mode="restore-reviewed-goals"):
        env = dict(os.environ, V2_DATABASE_URL=role_dsn(DSN, dry_run="--dry-run" in args))
        result = subprocess.run(
            [sys.executable, "-m", "vega.panna", "--mode", mode, "--season", str(year or self.year),
             "--provider-key", self.key, *args], cwd=ROOT, env=env, text=True, capture_output=True, timeout=30)
        self.assertNotIn(DSN, result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0 if status == "ok" else 1, result.stderr[-400:] or result.stdout[-210:])
        info = json.loads(result.stdout)
        self.assertEqual(info["status"], status, info)
        return info

    def matchday_sheets(self):
        extra = [
            ("Septemvri Sofia", "4c7h8bsug5a4unc8x6eo80kmt"), ("Arda", "5y0ugwe1fh4wt4nsen0n47cxl"),
            ("Ludogorets", "6uhzci0mwrzly1e4trka6k4ea"), ("Lok. Plovdiv", "3j83f5kj3zeed0f5qg85d3lws"),
            ("Botev Vratsa", "a209967pc0sb0o2gocc4grf5s"), ("Cherno More", "8dvknzmkpm7sdaxjpqoawxis"),
            ("Botev Plovdiv", "4410w9r2fza5ruwgcv0b2kz3"), ("Lok. Sofia", "aq7e6kamphe8xgeacluqpll28"),
        ]
        self.league(BUL, extra=extra)
        mids = []
        for i, (day, score) in enumerate([(18, (1, 1)), (18, (1, 0)), (19, (1, 1)), (21, (1, 1))]):
            h = 4 + i * 2
            played = date(2026, 7, day)
            mid = self.game(h, h + 1, played, score)
            key = f"BUL_1_efbet-liga:2026/2027:{played}|{self.teams[h][0]}|{self.teams[h+1][0]}"
            self.x("UPDATE core.matches SET source='open_matchday' WHERE id=%s", (mid,))
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES ('match','open_matchday',%s,%s)""", (key, mid))
            mids.append(mid)
        self.game(5, 4, date(2026, 12, 1), (1, 1))
        return mids

    def matchday_goals(self, *args, **kwargs):
        return self.scorers(*args, mode="restore-matchday-goals", **kwargs)

    def test_supplement_reports_keep_the_original_links_scores_and_stoppage_times(self):
        mids = self.matchday_sheets()
        def contents():
            return self.x("""SELECT m.id,m.source,m.match_date,m.home_score,m.away_score,p.provider,p.provider_key
                FROM core.matches m JOIN core.provider_ids p ON p.entity_id=m.id AND p.entity_type='match'
                WHERE m.competition_season_id=%s ORDER BY m.id,p.provider""", (self.ed,)).fetchall()
        before, original = contents(), self.snapshot()
        self.matchday_goals("--dry-run", year=2027, status="invalid_scope")
        plan = self.matchday_goals("--dry-run")
        self.assertEqual((plan["matches"], plan["goals"], plan["updated"]), (4, 7, 0))
        self.matchday_goals("--at-most", "3", "--plan-sha256", plan["plan_sha256"], status="over_limit")
        self.assertEqual(original, self.snapshot())
        self.assertEqual(self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"])["updated"], 4)
        self.assertEqual(contents(), before)
        self.assertEqual(self.x("""SELECT match_id,player_name,minute,coalesce(minute_added,0),period,score_home,score_away
            FROM api.match_event_rows WHERE season_id=2026 AND event_type='goal' AND player_id IS NULL ORDER BY match_id,seq""").fetchall(), [
            (mids[0], "Birsent Karagaren", 17, 0, "first_half", 0, 1),
            (mids[0], "Sebas Wade", 53, 0, "second_half", 1, 1),
            (mids[1], "Ivaylo Chochev", 45, 1, "first_half", 1, 0),
            (mids[2], "Vasil Panayotov", 70, 0, "second_half", 0, 1),
            (mids[2], "Martin Petkov", 90, 4, "second_half", 1, 1),
            (mids[3], "Dimitar Kostadinov", 49, 0, "second_half", 0, 1),
            (mids[3], "Carlos Meotti", 79, 0, "second_half", 1, 1),
        ])
        self.assertEqual(self.x("""SELECT detail_collected,events_ok,shots_ok FROM api.match_detail_state
            WHERE season_id=2026 AND match_id=ANY(%s)""", (mids,)).fetchall(), [(True, False, False)] * 4)
        after = self.snapshot()
        self.assertEqual(self.matchday_goals("--dry-run")["matches"], 0)
        self.assertEqual(self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"])["updated"], 0)
        self.assertEqual(after, self.snapshot())

    def test_supplement_does_not_replace_a_feed_or_move_to_a_different_fixture(self):
        mids = self.matchday_sheets()
        plan = self.matchday_goals("--dry-run")
        for sql, undo in [
                ("UPDATE core.matches SET home_score=3 WHERE id=%s", "UPDATE core.matches SET home_score=1 WHERE id=%s"),
                ("UPDATE core.matches SET home_score_ht=1 WHERE id=%s", "UPDATE core.matches SET home_score_ht=NULL WHERE id=%s"),
                ("UPDATE core.matches SET source='opta' WHERE id=%s", "UPDATE core.matches SET source='open_matchday' WHERE id=%s"),
                ("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=%s",
                 "UPDATE core.provider_ids SET is_current=true WHERE entity_type='match' AND entity_id=%s"),
                ("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'events','opta')",
                 "DELETE FROM ops.family_provenance WHERE family='events' AND match_id=%s"),
                ("INSERT INTO core.match_coverage(season_id,match_id,events) VALUES (2026,%s,'ok')",
                 "DELETE FROM core.match_coverage WHERE season_id=2026 AND match_id=%s"),
                ("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','opta','new',%s)",
                 "DELETE FROM core.provider_ids WHERE provider_key='new' AND entity_id=%s")]:
            with self.subTest(sql=sql):
                self.x(sql, (mids[3],))
                self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"], status="conflict")
                self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE season_id=2026").fetchone(), (0,))
                self.x(undo, (mids[3],))
        self.game(11, 10, date(2026, 7, 20), (1, 1))
        self.matchday_goals("--dry-run", status="conflict")

    def test_supplement_requires_the_sealed_club_when_only_an_unrelated_key_is_in_review(self):
        self.matchday_sheets()
        owner = self.ids[6]
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                  VALUES ('team','pitchapi','other','unconfirmed',%s,'duplicate')""", ([owner],))
        self.matchday_goals("--dry-run", status="conflict")
        self.x("""INSERT INTO ops.identity_baseline_keys(entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                  VALUES ('team','opta',%s,%s,true,true,false)""", (self.teams[6][1], owner))
        self.assertEqual(self.matchday_goals("--dry-run")["matches"], 4)
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES ('team','pitchapi','other',%s,false)""", (owner,))
        self.matchday_goals("--dry-run", status="conflict")

    def test_supplement_stops_displaying_scorers_if_the_result_key_or_date_moves(self):
        mids = self.matchday_sheets()
        plan = self.matchday_goals("--dry-run")
        self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"])
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (mids[0],))
        self.x("UPDATE core.provider_ids SET provider_key='different' WHERE entity_type='match' AND entity_id=%s", (mids[1],))
        self.x("UPDATE core.matches SET away_team_id=%s WHERE id=%s", (self.ids[1], mids[2]))
        self.x("UPDATE core.matches SET home_score_ht=1 WHERE id=%s", (mids[3],))
        self.assertEqual(self.x("SELECT count(*) FROM api.match_event_rows WHERE season_id=2026 AND match_id=ANY(%s)",
                                (mids,)).fetchone(), (0,))

    def test_supplement_requires_the_exact_observation_and_protects_later_feed_reads(self):
        from test_panna_halves_e2e import events_file
        from vega.panna.ingest import load_events

        mids = self.matchday_sheets()
        plan = self.matchday_goals("--dry-run")
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=%s", (mids[0],))
        self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"], status="changed_plan")
        plan = self.matchday_goals("--dry-run")
        self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"])
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
                ('match','opta','late-opta',%s),('match','pitchapi','m_123456',%s)""", (mids[0], mids[1]))
        with TemporaryDirectory() as tmp, self.db.transaction():
            path = events_file(Path(tmp) / "events.parquet", [("late-opta", "yellow", 20, 0, self.teams[4][1], None, None)])
            self.x("SET LOCAL ROLE vega_collect")
            self.assertEqual(load_events(self.db, path), (1, 0))
        card = normalize_family("events", {"events": [{"event_type": "yellow_card", "minute": 5}]}, match_id="m_123456")
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            self.store.save_family(mids[1], "events", card, provider_key="m_123456")
        self.assertEqual(self.x("""SELECT count(*) FROM api.match_event_rows WHERE season_id=2026
            AND match_id=ANY(%s) AND event_type='goal' AND player_name IS NOT NULL""", (mids,)).fetchone(), (7,))
        self.x("UPDATE ops.match_observations SET fingerprint=NULL WHERE match_id=%s", (mids[0],))
        self.x("UPDATE core.match_events SET player_name='Changed' WHERE season_id=2026 AND match_id=%s", (mids[1],))
        self.x("UPDATE ops.match_observations SET provider_key='league-sheet:https://example.org/unreviewed' WHERE match_id=%s", (mids[2],))
        self.x("UPDATE core.match_events SET minute=80 WHERE season_id=2026 AND match_id=%s AND minute=79", (mids[3],))
        self.assertEqual(self.x("SELECT count(*) FROM api.match_event_rows WHERE season_id=2026 AND match_id=ANY(%s)",
                                (mids,)).fetchone(), (0,))

    def test_supplement_suspended_report_survives_partial_feed_reads(self):
        from test_panna_halves_e2e import events_file
        from vega.panna.ingest import load_events

        mids = self.matchday_sheets()
        plan = self.matchday_goals("--dry-run")
        self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"])
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
                ('match','opta','late-opta',%s),('match','pitchapi','m_123456',%s)""", (mids[0], mids[1]))
        self.x("""UPDATE ops.match_observations SET provider_key='invalid' WHERE match_id=ANY(%s)
                   AND provider='vega' AND family='events'""", (mids[:2],))
        with TemporaryDirectory() as tmp, self.db.transaction():
            path = events_file(Path(tmp) / "events.parquet", [("late-opta", "yellow", 20, 0, self.teams[4][1], None, None)])
            self.x("SET LOCAL ROLE vega_collect")
            self.assertEqual(load_events(self.db, path), (1, 0))
        card = normalize_family("events", {"events": [{"event_type": "yellow_card", "minute": 5}]}, match_id="m_123456")
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            self.store.save_family(mids[1], "events", card, provider_key="m_123456")
        self.assertEqual(self.x("""SELECT count(*) FROM core.match_events WHERE season_id=2026
            AND match_id=ANY(%s) AND event_type='goal' AND player_name IS NOT NULL""", (mids,)).fetchone(), (7,))

    def test_supplement_shares_the_matchday_calendar_lock(self):
        self.matchday_sheets()
        plan = self.matchday_goals("--dry-run")
        with self.db.transaction():
            self.x("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                   ("open-matchday:BUL_1_efbet-liga:2026/2027",))
            self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"], status="busy")
            self.game(5, 4, date(2026, 7, 19), (1, 1))
        self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"], status="conflict")
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE season_id=2026").fetchone(), (0,))

    def test_supplement_stops_displaying_scorers_on_a_changed_club_or_added_player(self):
        mids = self.matchday_sheets()
        plan = self.matchday_goals("--dry-run")
        self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"])
        def shown():
            return self.x("""SELECT DISTINCT match_id FROM api.match_event_rows
                             WHERE season_id=2026 AND match_id=ANY(%s) ORDER BY match_id""", (mids,)).fetchall()
        self.x("UPDATE core.teams SET merged_into=%s WHERE id=%s", (self.ids[1], self.ids[4]))
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND entity_id=%s", (self.ids[6],))
        self.assertEqual(shown(), [(mids[2],), (mids[3],)])
        pid = self.x("INSERT INTO core.players(name) VALUES ('Unreviewed') RETURNING id").fetchone()[0]
        self.x("UPDATE core.match_events SET related_player_id=%s WHERE season_id=2026 AND match_id=%s", (pid, mids[2]))
        self.x("UPDATE core.match_events SET player_id=%s,player_name=NULL WHERE season_id=2026 AND match_id=%s AND seq=0",
               (pid, mids[3]))
        self.x("UPDATE core.match_events SET player_name=NULL WHERE season_id=2026 AND match_id=%s AND seq=1", (mids[3],))
        self.assertEqual(shown(), [])

    def test_supplement_survives_opta_fixture_then_card(self):
        from test_panna_halves_e2e import events_file
        from vega.panna.ingest import load_events
        from vega.panna.reconcile import reconcile_matches

        mids = self.matchday_sheets()
        plan = self.matchday_goals("--dry-run")
        self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"])
        cid = self.x("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (self.ed,)).fetchone()[0]
        home, away = self.teams[4:6]
        fixture = dict(match_id="new-opta", competition="Bulgarian_First_League", season_id=self.year,
                       season_raw="2026/2027", match_date=date(2026, 7, 18), match_status="Played",
                       home_team_id=home[1], away_team_id=away[1], home_team=home[0], away_team=away[0],
                       home_score=1, away_score=1, home_score_ht=0, away_score_ht=1, attendance=None)
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            reconcile_matches(self.db, [fixture], {"Bulgarian_First_League": cid},
                              {home[1]: self.ids[4], away[1]: self.ids[5]}, {self.year})
        self.assertEqual(self.x("""SELECT p.entity_id,m.source FROM core.provider_ids p JOIN core.matches m ON m.id=p.entity_id
                        WHERE p.entity_type='match' AND p.provider='opta' AND p.provider_key='new-opta'""").fetchall(),
                         [(mids[0], "open_matchday")])
        with TemporaryDirectory() as tmp, self.db.transaction():
            path = events_file(Path(tmp) / "events.parquet", [("new-opta", "yellow", 20, 0, home[1], None, None)])
            self.x("SET LOCAL ROLE vega_collect")
            self.assertEqual(load_events(self.db, path), (1, 0))
        self.assertEqual(self.x("SELECT count(*) FROM api.match_event_rows WHERE season_id=2026 AND match_id=ANY(%s)",
                                (mids,)).fetchone(), (7,))

    def test_supplement_survives_pitch_calendar_then_card(self):
        mids = self.matchday_sheets()
        plan = self.matchday_goals("--dry-run")
        self.matchday_goals("--at-most", "4", "--plan-sha256", plan["plan_sha256"])
        for i in (4, 5):
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES ('team','pitchapi',%s,%s)""", (f"t_00000{i}", self.ids[i]))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('match','pitchapi','m_000004',%s)""", (mids[0],))
        home, away = (dict(id=f"t_00000{i}", name=self.teams[i][0]) for i in (4, 5))
        match = dict(id="m_000004", home_team=home, away_team=away, date="2026-07-18",
                     status="finished", score_home=1, score_away=1)
        self.assertEqual(self.store.save_matches(normalize_family("summary", match, match_id="m_000004"), self.ed), [mids[0]])
        self.assertEqual(self.x("SELECT source FROM core.matches WHERE id=%s", (mids[0],)).fetchone(), ("open_matchday",))
        card = normalize_family("events", {"events": [{"event_type": "yellow_card", "minute": 5}]}, match_id="m_000004")
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            self.store.save_family(mids[0], "events", card, provider_key="m_000004")
        self.assertEqual(self.x("SELECT count(*) FROM api.match_event_rows WHERE season_id=2026 AND match_id=ANY(%s)",
                                (mids,)).fetchone(), (7,))

    def check_scorers(self, expected):
        original, schedule, table = self.snapshot(), self.schedule(), self.table()
        plan = self.scorers("--dry-run")
        self.assertEqual((plan["matches"], plan["goals"], plan["updated"]), (len(expected), sum(map(len, expected)), 0))
        self.assertEqual(original, self.snapshot())
        self.scorers("--at-most", "2", "--plan-sha256", "0"*64, status="changed_plan")
        if len(expected) > 1:
            self.scorers("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="over_limit")
        self.assertEqual(original, self.snapshot())
        written = self.scorers("--at-most", str(len(expected)), "--plan-sha256", plan["plan_sha256"])
        self.assertEqual(written["updated"], len(expected))
        games = self.x("""SELECT id FROM core.matches WHERE competition_season_id=%s AND source='vega'
                          ORDER BY kickoff_at""", (self.ed,)).fetchall()
        self.assertEqual(len(games), len(expected))
        for (mid,), goals in zip(games, expected):
            events = self.x("""SELECT player_name,minute,coalesce(minute_added,0),is_penalty,score_home,score_away,
                                      player_id,period FROM api.match_event_rows
                               WHERE match_id=%s AND season_id=%s ORDER BY seq""", (mid, self.year)).fetchall()
            self.assertEqual(events, [(*g, None, "first_half" if g[1] <= 45 else "second_half") for g in goals])
            self.assertEqual(self.x("""SELECT detail_collected,events_ok,shots_ok FROM api.match_detail_state
                                      WHERE match_id=%s AND season_id=%s""", (mid, self.year)).fetchone(), (True, False, False))
        self.assertEqual((schedule, table), (self.schedule(), self.table()))
        after = self.snapshot()
        self.assertEqual(self.scorers("--dry-run")["matches"], 0)
        self.assertEqual(self.scorers("--at-most", "2", "--plan-sha256", plan["plan_sha256"])["updated"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_only_the_reviewed_armenian_result_gets_scorers(self):
        self.league(ARM)
        self.game(2, 3, date(2026, 8, 8), (3, 1), key="bkdr7qwihvu0ruvp78dc8sfmc")
        rows = self.widget((0, 1, 1, 4), (2, 3, 3, 1))
        self.read(rows)
        self.check_scorers([[("Levon Petrosyan", 31, 0, False, 0, 1), ("Hamlet Minasyan", 42, 0, True, 0, 2),
                             ("Janik Davtyan", 70, 0, False, 0, 3), ("Petros Avetisyan", 86, 0, True, 1, 3),
                             ("Artur Danielyan", 90, 3, False, 1, 4)]])
        self.read(rows)
        self.assertEqual(self.scorers("--dry-run")["matches"], 0)
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE season_id=%s", (self.year,)).fetchone(), (5,))

    def test_opening_day_scorers_are_atomic_and_do_not_reach_the_return_game(self):
        self.league(BUL)
        self.game(1, 0, date(2026, 10, 30), (6, 1))
        self.game(3, 2, date(2026, 10, 31), (0, 1))
        self.read(self.widget((0, 1, 2, 2), (2, 3, 2, 1)))
        self.check_scorers([[("Georg Stojanovski", 13, 0, False, 1, 0), ("Joey Tshitoku", 45, 0, False, 2, 0),
                              ("Mamadou Lamine Diallo", 51, 0, True, 2, 1), ("Frédéric Maciel", 77, 0, False, 2, 2)],
                             [("Kristian Dimitrov", 22, 0, False, 1, 0), ("Akram Bouras", 70, 0, False, 2, 0),
                              ("Denislav Minchev", 84, 0, False, 2, 1)]])
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE season_id=%s", (self.year,)).fetchone(), (7,))

    def test_scorers_of_the_interrupted_match_keep_its_pitch_address(self):
        self.league(ESP)
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
        self.read(self.widget((0, 1, 2, 2)))
        self.scorers("--dry-run", year=self.year + 1, status="invalid_scope")
        self.scorers("--dry-run", "--force", status="invalid_scope")
        self.scorers("--dry-run", "--season", str(self.year), status="invalid_scope")
        self.scorers("--at-most", "1", status="invalid_scope")
        self.check_scorers([[("Christian Gomis", 3, 0, False, 1, 0), ("Enric Gallego", 39, 0, True, 2, 0),
                             ("Lautaro de León", 83, 0, True, 2, 1), ("Stefan Golubović", 88, 0, False, 2, 2)]])
        self.assertEqual(self.x("SELECT id FROM api.fixtures WHERE match_id=%s", (mid,)).fetchone(), ("m_0pqafD",))

    def test_a_new_source_or_revised_match_prevents_applying_the_initial_plan(self):
        self.league(ESP)
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
        self.read(self.widget((0, 1, 2, 2)))
        receipt = self.scorers("--dry-run")["plan_sha256"]
        args = ("--at-most", "1", "--plan-sha256", receipt)
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=%s", (mid,))
        self.scorers(*args, status="changed_plan")
        self.x("UPDATE core.matches SET home_score_ht=1 WHERE id=%s", (mid,))
        self.scorers("--dry-run", status="conflict")
        self.x("UPDATE core.matches SET home_score_ht=2 WHERE id=%s", (mid,))
        self.x("""INSERT INTO ops.native_identity_conflicts(entity_type,provider,provider_key,batch,proposal)
                  VALUES ('team','pitchapi',%s,gen_random_uuid(),'{}')""", (SIDES[ESP][0][1],))
        self.scorers("--dry-run", status="conflict")
        self.x("DELETE FROM ops.native_identity_conflicts WHERE provider_key=%s", (SIDES[ESP][0][1],))
        fresh = self.scorers("--dry-run")["plan_sha256"]
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'events','pitchapi')", (mid,))
        self.scorers("--at-most", "1", "--plan-sha256", fresh, status="conflict")
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE match_id=%s AND season_id=%s",
                                (mid, self.year)).fetchone(), (0,))

    def test_the_annulled_result_has_no_scorer_review(self):
        self.league(TUN)
        self.scorers("--dry-run", status="invalid_scope")

    def test_a_conflicting_regulation_score_blocks_the_whole_round_even_after_preview(self):
        self.league(BUL)
        self.read(self.widget((0, 1, 2, 2), (2, 3, 2, 1)))
        receipt = self.scorers("--dry-run")["plan_sha256"]
        self.x("""UPDATE core.matches SET home_score_90=2,away_score_90=0
                  WHERE competition_season_id=%s AND source='vega' AND home_team_id=%s""", (self.ed, self.ids[2]))
        initial = self.snapshot()
        self.scorers("--at-most", "2", "--plan-sha256", receipt, status="conflict")
        self.assertEqual(self.snapshot(), initial)
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE season_id=%s", (self.year,)).fetchone(), (0,))

    def test_a_second_meeting_after_the_preview_blocks_the_review(self):
        self.league(ESP)
        day = date(2026, 11, 2)
        self.game(0, 1, day, (None, None), "not_started", "m_0pqafD")
        self.read(self.widget((0, 1, 2, 2)))
        receipt = self.scorers("--dry-run")["plan_sha256"]
        self.game(0, -1, day, (None, None), "not_started")
        initial = self.snapshot()
        self.scorers("--at-most", "1", "--plan-sha256", receipt, status="conflict")
        self.assertEqual(self.snapshot(), initial)
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE season_id=%s", (self.year,)).fetchone(), (0,))

    def test_a_new_opta_key_cannot_replace_reviewed_names_or_added_time_with_a_card(self):
        from test_panna_halves_e2e import events_file
        from vega.panna.ingest import load_events

        self.league(ARM)
        self.game(2, 3, date(2026, 8, 8), (3, 1), key="bkdr7qwihvu0ruvp78dc8sfmc")
        self.read(self.widget((0, 1, 1, 4), (2, 3, 3, 1)))
        self.scorers("--at-most", "1", "--plan-sha256", self.scorers("--dry-run")["plan_sha256"])
        mid, = self.x("SELECT id FROM core.matches WHERE competition_season_id=%s AND source='vega'",
                      (self.ed,)).fetchone()
        key = "late-opta-record"
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('match','opta',%s,%s)""", (key, mid))
        def timeline():
            return self.x("""SELECT minute,minute_added,player_name,score_home,score_away FROM api.match_event_rows
                             WHERE match_id=%s AND season_id=%s ORDER BY seq""", (mid, self.year)).fetchall()
        before = timeline()
        self.assertEqual((len(before), before[-1]), (5, (90, 3, "Artur Danielyan", 1, 4)))
        with TemporaryDirectory() as tmp, self.db.transaction():
            path = events_file(Path(tmp) / "events.parquet", [(key, "yellow", 20, 0, SIDES[ARM][0][1], None, None)])
            self.x("SET LOCAL ROLE vega_collect")
            self.assertEqual(load_events(self.db, path), (1, 0))
        self.assertEqual(timeline(), before)
        self.assertEqual(self.x("SELECT provider FROM ops.family_provenance WHERE match_id=%s AND family='events'",
                                (mid,)).fetchone(), ("vega",))

    def pitch_events(self, *, publish=True):
        self.league(ESP)
        key = "m_0pqafD"
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", key)
        self.read(self.widget((0, 1, 2, 2)))
        if publish:
            receipt = self.scorers("--dry-run")["plan_sha256"]
            self.scorers("--at-most", "1", "--plan-sha256", receipt)
        before = self.snapshot()
        def replay(events):
            batch = normalize_family("events", {"events": events}, match_id=key)
            return self.store.save_family(mid, "events", batch, provider_key=key)

        def timeline():
            return self.x("""SELECT minute,player_name,player_id FROM api.match_event_rows
                             WHERE match_id=%s AND season_id=%s ORDER BY seq""", (mid, self.year)).fetchall()

        listed = timeline() if publish else [(3, "Christian Gomis", None), (39, "Enric Gallego", None),
                                             (83, "Lautaro de León", None), (88, "Stefan Golubović", None)]
        goals = [
            dict(event_type="Goal", team_id=SIDES[ESP][i//2][1], minute=m,
                 player=dict(id=f"p_12345{i}", name=name), is_penalty=i in (1, 2), is_own_goal=False,
                 score_home=min(i+1, 2), score_away=max(0, i-1), period="FirstHalf" if i < 2 else "SecondHalf")
            for i, (m, name, _) in enumerate(listed)
        ]
        self.assertEqual(len(goals), 4)
        card = dict(event_type="YellowCard", team_id=SIDES[ESP][0][1], minute=90)
        return mid, replay, timeline, goals, card, listed, before

    def test_a_result_alone_does_not_freeze_a_partial_pitch_goal_list(self):
        _, replay, timeline, goals, card, _, _ = self.pitch_events(publish=False)
        self.assertTrue(replay(goals[:1]))
        self.assertTrue(replay(goals+[card]))
        self.assertEqual(len(timeline()), 5)

    def test_a_score_only_sheet_does_not_block_opta_after_a_pitch_card(self):
        from test_panna_halves_e2e import events_file
        from vega.panna.ingest import load_events

        mid, replay, timeline, goals, card, _, _ = self.pitch_events(publish=False)
        self.assertTrue(replay([card]))
        key = "late-opta-record"
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
                  ('match','opta',%s,%s),('team','opta','home',%s),('team','opta','away',%s)""",
               (key, mid, self.ids[0], self.ids[1]))
        events = [(key, "Goal", r["minute"], 0, "home" if i < 2 else "away", None, None)
                  for i, r in enumerate(goals)]
        events.append((key, "yellow", 90, 0, "home", None, None))
        with TemporaryDirectory() as tmp, self.db.transaction():
            path = events_file(Path(tmp) / "events.parquet", events)
            self.x("SET LOCAL ROLE vega_collect")
            self.assertEqual(load_events(self.db, path), (5, 5))
        self.assertEqual(len(timeline()), 5)

    def test_a_review_cannot_rename_an_existing_player_to_complete_the_sheet(self):
        _, replay, timeline, goals, card, listed, _ = self.pitch_events()
        pid = self.x("INSERT INTO core.players(name) VALUES ('Other Scorer') RETURNING id").fetchone()[0]
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('player','pitchapi','p_123453',%s)""", (pid,))
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            replay(goals+[card])
        self.assertEqual(timeline(), listed)
        self.assertEqual(self.x("SELECT name FROM core.players WHERE id=%s", (pid,)).fetchone(), ("Other Scorer",))

    def test_an_unresolved_player_cannot_claim_a_reviewed_goal(self):
        _, replay, timeline, goals, _, listed, _ = self.pitch_events()
        self.x("""INSERT INTO ops.native_identity_conflicts(entity_type,provider,provider_key,batch,proposal)
                  VALUES ('player','pitchapi','p_123453',gen_random_uuid(),'{}')""")
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            replay(goals)
        self.assertEqual(timeline(), listed)

    def test_a_secondary_spelling_cannot_replace_a_printed_goal_with_a_blank_name(self):
        mid, replay, timeline, goals, card, listed, _ = self.pitch_events()
        pid = self.x("INSERT INTO core.players(name) VALUES (NULL) RETURNING id").fetchone()[0]
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
                  ('player','pitchapi','p_123453',%s),('player','opta','unknown-scorer',%s)""", (pid, pid))
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            replay(goals+[card])
        self.assertEqual(timeline(), listed)
        self.assertIsNone(self.x("""SELECT 1 FROM ops.match_observations
                                    WHERE match_id=%s AND provider='vega' AND family='events'""", (mid,)).fetchone())
        self.x("UPDATE core.players SET name=%s WHERE id=%s", (listed[-1][1], pid))
        self.assertTrue(replay(goals+[card]))
        self.assertEqual(timeline()[3], (88, listed[-1][1], "p_123453"))

    def test_a_replay_with_only_a_changed_name_must_not_rename_the_scorer(self):
        _, replay, timeline, goals, card, _, _ = self.pitch_events()
        self.assertTrue(replay(goals+[card]))
        before = timeline()
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            replay([*goals[:3], dict(goals[3], player=dict(id="p_123453", name="Another Scorer")), card])
        self.assertEqual(timeline(), before)

    def test_pitch_cannot_replace_a_review_with_a_fragment(self):
        mid, replay, timeline, goals, card, listed, before = self.pitch_events()
        for fragment in ([card], goals[:3]+[card], goals[:3]+[dict(goals[3], player=None)],
                         goals[:3]+[dict(goals[3], player=dict(id="p_123459", name="Another Scorer"))],
                         goals[:3]+[dict(goals[3], minute=87)], goals[:3]+[dict(goals[3], team_id=SIDES[ESP][0][1])],
                         goals[:3]+[dict(goals[3], score_away=1)], goals[:3]+[dict(goals[3], is_penalty=True)],
                         [goals[1], goals[0], *goals[2:]]):
            with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
                replay(fragment)
            self.assertEqual((self.snapshot(), timeline()), (before, listed))

    def test_a_complete_pitch_refresh_is_still_protected_on_the_next_read(self):
        mid, replay, timeline, goals, card, listed, _ = self.pitch_events()
        self.assertTrue(replay(goals+[card]))
        self.assertEqual(timeline(), [(m, name, f"p_12345{i}") for i, (m, name, _) in enumerate(listed)]
                         + [(90, None, None)])
        self.assertFalse(replay(goals+[card]))
        after = timeline()
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            replay([card])
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_REVIEW"):
            replay([*goals[:3], dict(goals[3], player=dict(id="p_123459", name=listed[3][1])), card])
        self.assertEqual(timeline(), after)
        self.scorers("--dry-run", status="conflict")
        self.assertEqual(self.x("SELECT provider FROM ops.family_provenance WHERE match_id=%s AND family='events'",
                                (mid,)).fetchone(), ("pitchapi",))

    def test_an_incomplete_opening_day_cannot_receive_a_partial_batch(self):
        self.league(BUL)
        self.read(self.widget((0, 1, 2, 2)))
        self.scorers("--dry-run", status="conflict")
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE season_id=%s", (self.year,)).fetchone(), (0,))

    def test_armenia_one_missing_and_one_already_counted(self):
        self.league(ARM)
        self.game(2, 3, date(2026, 8, 8), (3, 1), key="bkdr7qwihvu0ruvp78dc8sfmc")
        rows = self.widget((0, 1, 1, 4), (2, 3, 3, 1))
        self.read(rows)
        self.assertEqual(self.schedule()[0], ("Van", "Sardarapat", date(2026, 7, 31), "finished", 1, 4, "2026-07-31T12:00:00Z"))
        self.assertEqual(len(self.schedule()), 6)
        self.assertEqual(self.table()["Gandzasar"][:2], (2, 4))
        self.assertEqual(self.table()["Syunik"][:2], (2, 1))
        before = self.snapshot()
        self.assertEqual(self.read(rows), (0, 0))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.read(self.widget()), (0, 0))
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.x("SELECT 1 FROM ops.dirty_scopes WHERE scope_kind='competition_season' AND competition_season_id=%s",
                               (self.ed,)).fetchone())

    def test_bulgaria_original_opening_night_and_later_return_game(self):
        self.league(BUL)
        self.game(1, 0, date(2026, 10, 30), (6, 1))
        self.game(3, 2, date(2026, 10, 31), (0, 1))
        rows = self.widget((0, 1, 2, 2), (2, 3, 2, 1))
        self.read(rows)
        self.assertCountEqual([row[:2] + row[4:] for row in self.schedule() if row[2] == date(2026, 7, 17)], [
            ("Spartak Varna", "CSKA 1948 Sofia", 2, 2, "2026-07-17T16:00:00Z"),
            ("Levski Sofia", "Dunav Ruse", 2, 1, "2026-07-17T18:15:00Z")])
        self.assertEqual(self.x("SELECT home_score_ht,away_score_ht FROM core.matches WHERE match_date='2026-07-17' ORDER BY kickoff_at")
                         .fetchall(), [(2, 0), (1, 0)])
        before = self.snapshot()
        self.read(rows)
        self.assertEqual(self.snapshot(), before)

    def test_tenerife_corrects_existing_fixture_and_survives_stale_summary(self):
        self.league(ESP)
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
        rows = self.widget((0, 1, 2, 2))
        self.read(rows)
        self.assertEqual(self.schedule()[-1][3:6], ("finished", 2, 2))
        self.assertEqual(self.x("SELECT home_score_ht,away_score_ht FROM core.matches WHERE id=%s", (mid,)).fetchone(), (2, 0))
        before = self.snapshot()
        def team(n):
            return {"id": self.teams[n][1], "name": self.teams[n][0]}
        match = {"home_team": team(0), "away_team": team(1), "id": "m_0pqafD", "date": "2026-11-02",
                 "status": "not_started", "score_home": None, "score_away": None}
        self.assertEqual(self.store.save_matches(normalize_family("summary", match, match_id="m_0pqafD"), self.ed), [mid])
        self.read(rows)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.schedule()), 3)
        self.assertEqual(self.x("SELECT id FROM api.fixtures WHERE match_id=%s", (mid,)).fetchone(), ("m_0pqafD",))

    def test_a_completed_calendar_cannot_replace_the_decided_score_or_date(self):
        self.league(ESP)
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
        rows = self.widget((0, 1, 2, 2))
        self.read(rows)
        before = self.snapshot()
        home, away = (dict(id=key, name=name) for name, key in self.teams[:2])
        summary = dict(id="m_0pqafD", home_team=home, away_team=away, date="2026-11-02",
                       status="finished", score_home=2, score_away=2)
        for update in (dict(score_away=0), dict(date="2026-11-03"), dict(time_utc="2026-11-02T18:00:00Z"),
                       dict(score_penalty_home=4, score_penalty_away=3), dict(home_team=away, away_team=home)):
            with self.subTest(fields=list(update)):
                batch = normalize_family("summary", summary | update, match_id=summary["id"])
                self.assertEqual(self.store.save_matches(batch, self.ed), [mid])
                self.read(rows)
                self.assertEqual(self.schedule()[-1][3:6], ("finished", 2, 2))
                self.assertEqual(self.snapshot(), before)
        # A compatible calendar can still add its own round to the same public fixture.
        batch = normalize_family("summary", summary | {"round_name": "12"}, match_id=summary["id"])
        self.assertEqual(self.store.save_matches(batch, self.ed), [mid])
        self.assertIsNotNone(self.x("SELECT round_id FROM core.matches WHERE id=%s", (mid,)).fetchone()[0])

    def test_domestic_league_without_a_kind_still_needs_the_exact_reviewed_fixture(self):
        self.league(ESP)
        self.x("INSERT INTO core.countries(code) VALUES ('ESP'), ('INT') ON CONFLICT DO NOTHING")
        self.read(self.widget())  # an edition with an established table, before the match
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
        rows = self.widget((0, 1, 2, 2))
        before = self.snapshot()
        # A PitchAPI competition may have no kind. A conflicting kind, a cup name
        # or an international competition must not inherit the league decision.
        for kind, name, country in [("cup", "LaLiga2", "ESP"), (None, "Copa del Rey", "ESP"),
                                    (None, "LaLiga2", "INT"), (None, "LaLiga2", None)]:
            self.x("""UPDATE core.competitions SET kind=%s,name=%s,country_code=%s
                      WHERE id=(SELECT competition_id FROM core.competition_seasons WHERE id=%s)""",
                   (kind, name, country, self.ed))
            self.read(rows)
            self.assertEqual(self.snapshot(), before)
        self.x("""UPDATE core.competitions SET country_code='ESP'
                  WHERE id=(SELECT competition_id FROM core.competition_seasons WHERE id=%s)""", (self.ed,))
        self.read(rows)
        self.assertEqual(self.schedule()[-1][3:6], ("finished", 2, 2))
        self.assertEqual(self.x("SELECT id FROM api.fixtures WHERE match_id=%s", (mid,)).fetchone(), ("m_0pqafD",))
        once = self.snapshot()
        self.read(rows)
        self.assertEqual(self.snapshot(), once)

    def test_a_review_cannot_use_an_ignored_team_or_fixture_key(self):
        self.league(ESP)
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
        rows = self.widget((0, 1, 2, 2))
        before = self.snapshot()
        review = """INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                    VALUES (%s,%s,%s,'reviewed','duplicate',%s)"""
        for kind, key in (("team", self.teams[0][1]), ("team", self.teams[1][1]), ("match", "m_0pqafD")):
            for status in ("ignored", "pending"):
                with self.subTest(key=key, status=status), self.db.transaction(force_rollback=True):
                    self.x(review, (kind, "pitchapi", key, status))
                    self.assertEqual(self.x("""SELECT withheld FROM ops.identity_live_keys
                        WHERE entity_type=%s AND provider='pitchapi' AND provider_key=%s""", (kind, key)).fetchone(), (True,))
                    self.read(rows)
                    self.assertEqual(self.schedule()[-1][3:6], ("not_started", None, None))
                    self.assertEqual(self.snapshot(), before)
        # Ignoring a retired alias or the same text under another provider or kind leaves the sheet valid.
        for kind, owner, key in (("team", self.ids[0], self.teams[0][1]), ("match", mid, "m_0pqafD")):
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                      VALUES (%s,'pitchapi',%s,%s,false)""", (kind, key + "-old", owner))
            self.x(review, (kind, "pitchapi", key + "-old", "ignored"))
            self.x(review, (kind, "opta", key, "ignored"))
            self.x(review, ("team" if kind == "match" else "match", "pitchapi", key, "ignored"))
        self.read(rows)
        self.assertEqual(self.schedule()[-1][3:6], ("finished", 2, 2))
        accepted = self.snapshot()
        self.read(rows)
        self.assertEqual(self.snapshot(), accepted)

    def test_a_withheld_sheet_key_may_not_be_attached_even_for_the_first_time(self):
        from vega.sources.reviewed_league_results import REVIEWS

        for league in (ESP, ARM):
            with self.subTest(league=league), self.db.transaction(force_rollback=True):
                self.league(league)
                if league == ESP:
                    self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
                sheet = REVIEWS[league, "2026/2027"]["sheets"][0]
                key = "league-sheet:" + sheet["evidence"]
                rows = self.widget((0, 1, *sheet["score"]))
                before = self.snapshot()
                for status in ("ignored", "pending", "quarantined"):
                    with self.subTest(status=status), self.db.transaction(force_rollback=True):
                        if status == "quarantined":
                            self.x("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
                                      VALUES ('match','vega',%s,%s,'manual_quarantine',now())""", (key, before[0][0]))
                        else:
                            self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                                      VALUES ('match','vega',%s,'sheet','duplicate',%s)""", (key, status))
                        self.read(rows)
                        self.assertEqual(self.snapshot(), before)
                        self.assertIsNone(self.x("""SELECT 1 FROM core.provider_ids WHERE entity_type='match'
                            AND provider='vega' AND provider_key=%s""", (key,)).fetchone())
                self.read(rows)
                self.assertNotEqual(self.snapshot(), before)

    def test_another_provider_disputes_one_of_the_participants_or_the_fixture(self):
        self.league(ESP)
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
        rows = self.widget((0, 1, 2, 2))
        before = self.snapshot()
        for kind, candidate in (("team", self.ids[0]), ("match", mid)):
            with self.subTest(kind=kind):
                self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,
                                                         candidate_entity_ids,reason)
                          VALUES (%s,'opta','other','disputed',%s,'duplicate')""", (kind, [candidate]))
                self.read(rows)
                self.assertEqual(self.snapshot(), before)
            self.x("DELETE FROM ops.identity_review WHERE provider_key='other'")
        self.read(rows)
        self.assertEqual(self.schedule()[-1][3:6], ("finished", 2, 2))

    def test_another_providers_disputed_key_blocks_its_owner_even_without_candidates(self):
        self.league(ESP)
        mid = self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_0pqafD")
        rows = self.widget((0, 1, 2, 2))
        before = self.snapshot()
        for kind, owner in (("team", self.ids[0]), ("match", mid)):
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES (%s,'opta','disputed',%s)""", (kind, owner))
            self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,
                                                     candidate_entity_ids,reason)
                      VALUES (%s,'opta','disputed','alias','{}','duplicate')""", (kind,))
            for current in (True, False):
                with self.subTest(kind=kind, current=current):
                    self.x("UPDATE core.provider_ids SET is_current=%s WHERE provider_key='disputed'", (current,))
                    self.read(rows)
                    self.assertEqual(self.snapshot(), before)
            self.x("DELETE FROM ops.identity_review WHERE provider_key='disputed'")
        self.read(rows)
        self.assertEqual(self.schedule()[-1][3:6], ("finished", 2, 2))

    def test_an_unrelated_tie_cannot_restore_an_annulled_win(self):
        self.league(TUN)
        self.game(0, 1, date(2026, 9, 12), (None, None), "postponed", "6jl3vbkgefh5pqjgz1cu7cutw")
        rows = self.widget((0, 1, 1, 0))
        for row in rows:
            if row["team"] in ("Northport", "Southport"):
                row["pos"] = 3
        self.read(rows)
        table = self.table()
        self.assertEqual(table["AS Marsa"][:2], (1, 1))
        self.assertEqual(table["Etoile Sahel"][:2], (1, 1))
        self.assertEqual(table["Northport"][2], table["Southport"][2])
        self.assertEqual(self.read(rows), (0, 0))

    def test_tunisia_replay_is_pending_and_later_a_final(self):
        self.league(TUN)
        mid = self.game(0, 1, date(2026, 9, 12), (None, None), "postponed", "6jl3vbkgefh5pqjgz1cu7cutw")
        rows = self.widget((0, 1, 1, 0))
        before = self.snapshot()
        self.read(rows)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.table()["AS Marsa"][:2], (1, 1))
        self.assertEqual(self.table()["Etoile Sahel"][:2], (1, 1))
        self.read(rows)
        self.assertEqual(self.table()["AS Marsa"][:2], (1, 1))
        self.x("UPDATE core.matches SET status='finished',home_score=1,away_score=0 WHERE id=%s", (mid,))
        self.read(rows)
        self.assertEqual(self.table()["AS Marsa"][:2], (2, 4))

    def test_no_inference_from_the_table_or_another_season(self):
        self.league(ARM, year=2027)
        before = self.snapshot()
        self.read(self.widget((0, 1, 1, 4)))
        self.assertEqual(self.snapshot(), before)

    def tie(self, order, totals, provider_order):
        # Reproduce the organizers' exact tied rows. The next match ends that snapshot.
        for i, (won, drawn, lost, gf, ga) in zip(order, totals):
            scores = [(1 + gf - won, 0)] + [(1, 0)] * (won - 1) + [(0, 0)] * (drawn - 1)
            scores += [(0, 1 + ga - lost)] + [(0, 1)] * (lost - 1)
            for n, score in enumerate(scores):
                self.game(i, -1, date(2026, 9, n + 1), score)

        def table_order():
            rows = self.widget()
            tied = [r for r in rows if r["team"] in {self.teams[i][0] for i in order}]
            positions = sorted(r["pos"] for r in tied)
            for r in tied:
                i = next(i for i in order if self.teams[i][0] == r["team"])
                r["pos"] = positions[provider_order.index(i)]
            self.read(sorted(rows, key=lambda r: r["pos"]))
            table = self.table()
            return sorted(order, key=lambda i: table[self.teams[i][0]][2])

        self.assertEqual(table_order(), order)
        for n, i in enumerate(order):
            self.game(i, -1, date(2026, 12, 14 + n), (1, 1))
        self.assertEqual(table_order(), provider_order)

    def test_only_the_reviewed_armenian_tie_uses_the_federation_order(self):
        self.league(ARM, extra=[("BKMA", "8m135k5lrfhwtx9dxxxf56cq")])
        self.tie([0, 4], [(3, 4, 10, 15, 38), (3, 4, 10, 16, 30)], [4, 0])

    def test_only_the_reviewed_bulgarian_tie_uses_the_league_order(self):
        self.league(BUL, extra=[("Lokomotiv Plovdiv", "3j83f5kj3zeed0f5qg85d3lws"), ("Cherno More", "8dvknzmkpm7sdaxjpqoawxis")])
        self.tie([0, 4, 5], [(4, 5, 8, 15, 28), (4, 5, 8, 10, 19), (4, 5, 8, 18, 28)], [4, 5, 0])

    def test_disputed_match_does_not_remove_a_points_deduction(self):
        self.league(TUN)
        self.game(0, 1, date(2026, 9, 12), (None, None), "postponed", "6jl3vbkgefh5pqjgz1cu7cutw")
        self.game(0, -1, date(2026, 10, 22), (2, 1))
        rows = self.widget((0, 1, 1, 0))
        next(r for r in rows if r["team"] == "AS Marsa")["pts"] -= 2
        self.read(rows)
        self.assertEqual(self.table()["AS Marsa"][:2], (2, 2))

    def test_existing_or_moved_game_and_wrong_score_are_never_overwritten(self):
        self.league(BUL)
        self.game(0, 1, date(2026, 7, 18), (None, None), "postponed")
        before = self.snapshot()
        self.read(self.widget((0, 1, 2, 2), (2, 3, 3, 1)))
        self.assertEqual(self.snapshot(), before)

    def test_same_score_does_not_override_a_different_fixture(self):
        self.league(ESP)
        self.game(0, 1, date(2026, 11, 2), (None, None), "not_started", "m_123456")
        before = self.snapshot()
        self.read(self.widget((0, 1, 2, 2)))
        self.assertEqual(self.snapshot(), before)
