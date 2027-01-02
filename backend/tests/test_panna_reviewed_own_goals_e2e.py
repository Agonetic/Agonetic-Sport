"""Credit a documented own goal only when the complete fixture, scorer and other goals still agree.

Every report accounts for the complete score. In the Austrian match one player scored once for each side.
Protect existing credits against missing or duplicated goals, a changed second, a retired alias,
disputed identities, an adjudication and another source's events. Never credit another goal by position.
"""

import json
from pathlib import Path
import tempfile
import unittest

from test_panna_halves_e2e import DSN, events_file
from template_base import fresh, is_disposable_local_dsn

REPORTS = json.loads((Path(__file__).parents[1] / "vega/sources/data/reviewed_own_goals.json").read_text())
AUSTRIA = next(r for r in REPORTS if r["match"] == "baf0ainwubsrc6j30rs0al1qs")
POLAND = next(r for r in REPORTS if r["match"] == "5ev6ymgyjx7xxotk74q2a6fis")
BAUMGARTNER = "8uwb90ngooahfijdm2z17pihh"


@unittest.skipUnless(DSN, "local test database")
class ReviewedOwnGoals(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError("local test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.x("INSERT INTO core.countries(code) VALUES('FRA') ON CONFLICT DO NOTHING")
        self.ids, self.editions, self.seasons = {}, {}, set()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "opta_events.parquet"

    def link(self, kind, key, entity):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES (%s,'opta',%s,%s)""", (kind, key, entity))
        self.ids[key] = entity
        return entity

    def seed(self, r, *, credited=False, proposed=False):
        sid = int(r["season"][:4])
        if sid not in self.seasons:
            self.x("INSERT INTO core.seasons(id,label) VALUES(%s,%s) ON CONFLICT DO NOTHING", (sid, f"{sid}/{sid+1}"))
            self.x("SELECT core.ensure_season_partitions(%s)", (sid,))
            self.seasons.add(sid)
        code = r["competition"]
        if code not in self.ids:
            self.link("competition", code, self.x("""INSERT INTO core.competitions(name,country_code,kind)
                                                   VALUES(%s,'FRA','cup') RETURNING id""", (code,)).fetchone()[0])
        if (code, sid) not in self.editions:
            self.editions[code, sid] = self.x("""INSERT INTO core.competition_seasons(competition_id,season_id,cup_key)
                                               VALUES(%s,%s,%s) RETURNING id""", (self.ids[code], sid, r.get("cup"))).fetchone()[0]
        for club in r["clubs"]:
            if club not in self.ids:
                self.link("team", club, self.x("INSERT INTO core.teams(name,country_code) VALUES(%s,'FRA') RETURNING id",
                                              (club,)).fetchone()[0])
        home, away = (self.ids[k] for k in r["clubs"])
        scores = (*r["regular"], *([None] * 6)) if proposed else (*r["final"], *r["regular"], *r["final"], *(r["penalties"] or [None, None]))
        mid = self.link("match", r["match"], self.x("""
            INSERT INTO core.matches(competition_season_id,season_id,match_date,status,source,home_team_id,away_team_id,
                home_score_ht,away_score_ht,home_score,away_score,home_score_90,away_score_90,
                home_score_et,away_score_et,home_penalty_score,away_penalty_score)
            VALUES(%s,%s,%s,'finished','opta',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (self.editions[code, sid], sid, r["date"], home, away, *r["half"], *scores)).fetchone()[0])
        self.x("""INSERT INTO ops.family_provenance(match_id,family,provider)
                  VALUES(%s,'events','opta'),(%s,'summary','opta')""", (mid, mid))
        self.x("""INSERT INTO core.match_coverage(season_id,match_id,events) VALUES(%s,%s,'ok')
                  ON CONFLICT(season_id,match_id) DO UPDATE SET events='ok'""", (sid, mid))
        for seq, (side, key, minute, _second, period) in enumerate(r["goals"], 1):
            if key not in self.ids:
                self.link("player", key, self.x("INSERT INTO core.players(name,country_code) VALUES(%s,'FRA') RETURNING id",
                                                (key,)).fetchone()[0])
            own = credited and [side, key, minute, _second] == r["own"]
            team = home if (side == "home") != own else away
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,
                      player_id,is_own_goal,is_penalty) VALUES(%s,%s,%s,%s,'goal',%s,%s,%s,%s,false)""",
                   (sid, mid, seq, team, minute, period, self.ids[key], own))
        return mid

    def state(self):
        return [self.x(f"SELECT xmin::text,* FROM {t} ORDER BY {order}").fetchall() for t, order in (
            ("core.matches", "id"), ("core.match_events", "match_id,seq"), ("core.shots", "match_id,shot_no"),
            ("core.provider_ids", "entity_type,provider,provider_key"), ("ops.resource_versions", "resource_kind,resource_id"),
            ("ops.dirty_scopes", "competition_season_id,scope_kind,team_id,player_id"))]

    def test_all_reports_under_the_collector_then_a_second_pass(self):
        from vega.panna.own_goals import repair_opta_own_goals

        expected_goals = {self.seed(r): sum(r["final"]) for r in REPORTS}
        self.assertGreaterEqual(len(expected_goals), 16)
        self.assertEqual(len(expected_goals), len(REPORTS))
        self.assertEqual(dict(self.x("""SELECT match_id,count(*) FROM core.match_events
                                        WHERE event_type='goal' GROUP BY match_id""").fetchall()), expected_goals)
        self.x("SET ROLE vega_collect")
        before = self.state()
        preview = repair_opta_own_goals(self.db, dry_run=True)
        self.assertEqual(self.state(), before)
        self.assertEqual((preview["matches"], preview["own_goals"]), (len(REPORTS), len(REPORTS)))
        self.assertEqual(preview["by_reviewed_own_goal"], len(REPORTS))
        done = repair_opta_own_goals(self.db)
        self.assertEqual(preview, done | {"dry_run": True})
        expected = sorted((self.ids[r["match"]], self.ids[r["clubs"][side == "home"]], self.ids[key], minute)
                          for r in REPORTS for side, key, minute, _ in [r["own"]])
        self.assertEqual(self.x("""SELECT match_id,team_id,player_id,minute FROM core.match_events
                                 WHERE is_own_goal ORDER BY match_id""").fetchall(), expected)
        self.assertEqual(self.x("""SELECT minute,is_own_goal,team_id FROM core.match_events WHERE player_id=%s ORDER BY minute""",
                                (self.ids[BAUMGARTNER],)).fetchall(),
                         [(26, True, self.ids[AUSTRIA["clubs"][0]]), (112, False, self.ids[AUSTRIA["clubs"][1]])])
        after = self.state()
        self.assertEqual(after[2:4], before[2:4])
        self.assertEqual(repair_opta_own_goals(self.db)["matches"], 0)
        self.assertEqual(self.state(), after)

    def test_proposed_result_reseats_the_right_goal_and_does_not_invent_a_player(self):
        from vega.panna.halves import facts_of, seat_events

        mid = self.seed(AUSTRIA, proposed=True)
        facts = facts_of(self.db, [mid])
        facts[mid] = facts[mid]._replace(final=(3, 5), extra=True)
        before = self.state()
        plan = seat_events(self.db, 2021, [mid], facts=facts, appended=False, dry_run=True)[mid]
        self.assertEqual(plan.proof, "reviewed_own_goal")
        self.assertEqual([(old.minute, new.player, new.team, new.own) for old, new in plan.changes],
                         [(26, self.ids[BAUMGARTNER], self.ids[AUSTRIA["clubs"][0]], True)])
        self.assertEqual(self.state(), before)
        for sql, params in (
            ("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (mid,)),
            ("UPDATE core.matches SET status='awarded' WHERE id=%s", (mid,)),
            ("UPDATE core.matches SET home_score_ht=1 WHERE id=%s", (mid,)),
            ("UPDATE core.match_events SET player_id=NULL WHERE minute=26", ()),
            ("DELETE FROM core.match_events WHERE minute=112", ()),
            ("UPDATE core.match_events SET minute=26 WHERE minute=112", ()),
            ("UPDATE core.match_events SET is_penalty=true WHERE minute=26", ()),
            ("UPDATE core.provider_ids SET is_current=false WHERE provider_key=%s", (BAUMGARTNER,)),
            ("UPDATE core.provider_ids SET is_current=false WHERE provider_key=%s", (AUSTRIA["competition"],)),
            ("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason)
                 VALUES ('player','opta',%s,'disputed','conflict')""", (BAUMGARTNER,)),
            ("UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='events'", ()),
            ("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                VALUES('match','pitchapi','m_old000',%s,false)""", (mid,)),
        ):
            with self.subTest(sql=sql), self.db.transaction(force_rollback=True):
                self.x(sql, params)
                unchanged = self.state()
                seat_events(self.db, 2021, [mid], facts=facts, appended=False)
                self.assertEqual(self.state(), unchanged)

    def file(self, report, rows, others=()):
        import pyarrow as pa
        import pyarrow.parquet as pq

        events_file(self.path, [(report["match"], "goal", minute, second, report["clubs"][side == "away"], key, None)
                                for side, key, minute, second, _ in rows] + list(others))
        data = pq.read_table(self.path)
        for column in ("season", "competition"):
            values = pa.array([report[column]] * len(data), type=pa.large_string())
            data = data.set_column(data.schema.get_field_index(column), column, values)
        pq.write_table(data, self.path)
        return self.path

    def test_a_reviewed_own_goal_is_no_authority_to_change_the_players_on_a_card_or_substitution(self):
        from vega.panna.ingest import load_events, repair_opta_events

        mid = self.seed(AUSTRIA, credited=True)
        p, q, r = list(dict.fromkeys(g[1] for g in AUSTRIA["goals"]))[:3]
        key, team = AUSTRIA["match"], AUSTRIA["clubs"][1]
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,player_id,related_player_id)
                  VALUES(2021,%s,9,%s,'substitution',61,'second_half',%s,%s),
                        (2021,%s,10,%s,'yellow_card',62,'second_half',%s,NULL)""",
               (mid, self.ids[team], self.ids[p], self.ids[q], mid, self.ids[team], self.ids[p]))
        for off, on, warned in [(p, None, p), (p, r, p), (None, q, p), (r, q, p), (p, q, None), (p, q, q)]:
            path = self.file(AUSTRIA, AUSTRIA["goals"], [
                (key, "substitution", 61, 0, team, off, on), (key, "yellow_card", 62, 0, team, warned, None)])
            for reader in (load_events, repair_opta_events):
                with self.subTest(reader=reader.__name__, actors=(off,on,warned)), self.db.transaction(force_rollback=True):
                    before = self.state()
                    reader(self.db, path)
                    self.assertEqual(self.state(), before)

    def test_calendar_repair_and_import_cannot_erase_the_credit_or_accept_a_partial_file(self):
        from vega.panna.ingest import load_events, repair_opta_events

        mid = self.seed(AUSTRIA, credited=True)
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES('player','opta','old-scorer',%s,false)""", (self.ids[BAUMGARTNER],))
        goals = AUSTRIA["goals"]
        changed = goals[2]
        attempted = {
            "whole": goals[::-1], "missing": goals[1:], "repeated": [*goals, changed],
            "second": [*goals[:2], [*changed[:3], 8, changed[4]], *goals[3:]],
            "old key": [*goals[:2], [changed[0], "old-scorer", *changed[2:]], *goals[3:]],
            "unknown": [*goals[:2], [changed[0], "unknown", *changed[2:]], *goals[3:]],
        }
        for kind, rows in attempted.items():
            path = self.file(AUSTRIA, rows)
            for reader in (repair_opta_events, load_events):
                with self.subTest(kind=kind, reader=reader.__name__), self.db.transaction(force_rollback=True):
                    before = self.state()
                    reader(self.db, path)
                    self.assertEqual(self.state(), before)
                    self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE match_id=%s AND is_own_goal",
                                            (mid,)).fetchone()[0], 1)

    def test_scored_penalty_is_not_a_rebound_or_a_shootout_kick(self):
        import test_panna_reviewed_results_e2e as fixture

        mid = self.seed(POLAND, credited=True)
        args = ("--provider-key", POLAND["match"])
        mode = "repair-reviewed-event-periods"

        def preview():
            return fixture.ReviewedResults.command(self, "--dry-run", *args, mode=mode)

        initial = self.state()
        report = preview()
        self.assertEqual(self.state(), initial)
        self.assertEqual((report["matches"], report["events"], report["held"]), (1, 1, {}))
        self.assertFalse(any(report["phases"].values()))
        self.x("UPDATE core.match_events SET is_penalty=true WHERE season_id=2025 AND match_id=%s AND minute=41", (mid,))
        already = self.state()
        command = ("--at-most", "1", "--plan-sha256", report["plan"], *args)
        fixture.ReviewedResults.command(self, *command, mode=mode, status="changed")
        self.assertEqual(preview()["matches"], 0)
        self.assertEqual(self.state(), already)
        self.x("UPDATE core.match_events SET is_penalty=false WHERE season_id=2025 AND match_id=%s AND minute=41", (mid,))
        self.assertEqual(fixture.ReviewedResults.command(self, *command, mode=mode)["updated"], 1)
        self.assertEqual(self.x("""SELECT minute,team_id,player_id,is_penalty,is_own_goal FROM core.match_events
                                   WHERE season_id=2025 AND match_id=%s AND minute IN (41,67,112) ORDER BY seq""",
                                (mid,)).fetchall(), [
            (41, self.ids[POLAND["clubs"][1]], self.ids["bhkhtg8t4nguiqfkr5un61rrp"], True, False),
            (67, self.ids[POLAND["clubs"][0]], self.ids["db32f79l8p19q2g45g885t7xm"], False, False),
            (112, self.ids[POLAND["clubs"][0]], self.ids["4k6q76mgnuplycboirg98tzh1"], False, True),
        ])
        self.assertEqual(fixture.ReviewedResults.read(self, mid), (4, 4, 3, 3, 4, 4, 4, 2))
        done = self.state()
        self.assertEqual(preview()["matches"], 0)
        self.assertEqual(self.state(), done)

    def test_replacing_a_complete_file_keeps_its_documented_penalty_and_own_goal(self):
        from vega.panna.ingest import load_events, repair_opta_events

        mid = self.seed(POLAND, credited=True)
        self.x("UPDATE core.match_events SET is_penalty=true WHERE season_id=2025 AND match_id=%s AND minute=41", (mid,))
        goals = POLAND["goals"]
        path = self.file(POLAND, goals[::-1])
        for reader in (load_events, repair_opta_events):
            with self.subTest(reader=reader.__name__), self.db.transaction(force_rollback=True):
                before = self.state()
                reader(self.db, path)
                self.assertEqual(self.state(), before)

    def test_a_conflicting_scoring_shot_prevents_an_inferred_penalty(self):
        import test_panna_reviewed_results_e2e as fixture

        mid = self.seed(POLAND, credited=True)
        self.x("""INSERT INTO core.shots(season_id, match_id, team_id, player_id, shot_no, minute, period,
                                        situation, outcome, provider_shot_key)
                  VALUES(2025,%s,%s,%s,1,41,'first_half','regular_play','goal','971')""",
               (mid, self.ids[POLAND["clubs"][1]], self.ids["bhkhtg8t4nguiqfkr5un61rrp"]))
        before = self.state()
        plan = fixture.ReviewedResults.command(self, "--dry-run", "--provider-key", POLAND["match"],
                                                mode="repair-reviewed-event-periods")
        self.assertEqual(plan["matches"], 0)
        self.assertIn(POLAND["match"], plan["held"])
        self.assertEqual(self.state(), before)

    def test_a_new_dispute_between_planning_and_repair_blocks_the_credit(self):
        from unittest.mock import patch
        import psycopg
        from vega.panna import ingest

        self.seed(AUSTRIA)
        path = self.file(AUSTRIA, AUSTRIA["goals"])
        before = self.state()
        original = ingest.facts_of
        contested = []

        def intercept(conn, mids, *, lock=False):
            if lock and not contested:
                with psycopg.connect(DSN, autocommit=True) as reviewer:
                    reviewer.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason)
                                        VALUES('player','opta',%s,'disputed','conflict')""", (BAUMGARTNER,))
                contested.append(BAUMGARTNER)
            return original(conn, mids, lock=lock)

        with patch.object(ingest, "facts_of", intercept):
            repair = ingest.repair_opta_events(self.db, path)
        self.assertEqual(contested, [BAUMGARTNER])
        self.assertEqual(repair["matches_repaired"], 0)
        self.assertEqual(self.state(), before)

    def test_a_different_existing_own_goal_is_not_rewritten_by_a_fresh_file(self):
        from vega.panna.ingest import load_events, repair_opta_events

        self.seed(AUSTRIA)
        path = self.file(AUSTRIA, AUSTRIA["goals"])
        self.x("""UPDATE core.match_events SET team_id=%s,is_own_goal=true WHERE minute=112""",
               (self.ids[AUSTRIA["clubs"][0]],))
        for reader in (load_events, repair_opta_events):
            with self.subTest(reader=reader.__name__), self.db.transaction(force_rollback=True):
                before = self.state()
                reader(self.db, path)
                self.assertEqual(self.state(), before)

    def test_a_held_goal_does_not_hide_an_independent_shot_period(self):
        from test_panna_halves_e2e import MISS, raw_file
        from vega.panna.halves import repair_opta_halves

        mid = self.seed(AUSTRIA, credited=True)
        team, player = AUSTRIA["clubs"][0], AUSTRIA["goals"][1][1]
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason)
                  VALUES('player','opta',%s,'disputed','conflict')""", (BAUMGARTNER,))
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES(%s,'shots','opta')", (mid,))
        self.x("""INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,minute,second,
                                         provider_shot_key,outcome,x,y)
                  VALUES(2021,%s,1,%s,%s,47,2,'1','miss',50,50)""", (mid, self.ids[team], self.ids[player]))
        raw = raw_file(self.path, [(AUSTRIA["match"], 1, MISS, 2, 47, 2, team, player)])
        before = self.state()[1]
        repair_opta_halves(self.db, [raw])
        self.assertEqual(self.state()[1], before)
        self.assertEqual(self.x("SELECT period::text FROM core.shots").fetchone(), ("second_half",))

    def test_a_full_goal_list_does_not_justify_deleting_the_other_events(self):
        from vega.panna.ingest import load_events, repair_opta_events

        mid = self.seed(AUSTRIA, credited=True)
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,player_id)
                  VALUES(2021,%s,9,%s,'yellow_card',124,'extra_time',%s)""",
               (mid, self.ids[AUSTRIA["clubs"][1]], self.ids[BAUMGARTNER]))
        path = self.file(AUSTRIA, AUSTRIA["goals"])
        for reader in (load_events, repair_opta_events):
            with self.subTest(reader=reader.__name__), self.db.transaction(force_rollback=True):
                before = self.state()
                reader(self.db, path)
                self.assertEqual(self.state(), before)
