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
                # Force a replacement even for readers that compare only the ordered rows.
                self.x("""UPDATE core.match_events SET seq=seq+10,period=CASE WHEN minute<>21 THEN period END
                          WHERE season_id=2025 AND match_id=%s""", (mid,))
                reader(self.db, path)
                self.assertEqual(self.x("""SELECT seq,minute,period::text,is_penalty,is_own_goal FROM core.match_events
                                        WHERE season_id=2025 AND match_id=%s ORDER BY seq""", (mid,)).fetchall(),
                                 [(seq, minute, half, minute == 41, minute == 112)
                                  for seq, (_, _, minute, _, half) in enumerate(goals, 1)])
                before = self.state()
                reader(self.db, path)
                self.assertEqual(self.state(), before)

    def test_a_player_replay_without_the_full_signed_evidence_keeps_the_credit(self):
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets, _apply_joint_opta_parquet_tx

        mid = self.seed(POLAND, credited=True)
        self.x("UPDATE core.match_events SET is_penalty=true WHERE season_id=2025 AND match_id=%s AND minute=41", (mid,))
        path = self.file(POLAND, POLAND["goals"])
        before = self.state()
        for dry in (True, False):
            with self.subTest(replay="whole", dry=dry), self.db.transaction(force_rollback=True):
                result = _replay_opta_match_facts_from_parquets(
                    self.db, [(2025, mid, POLAND["match"])], replay_actions=False, replay_events=True,
                    opta_events_path=path, allow_remote=False, dry_run=dry)
                self.assertNotIn(mid, result["replayed_events_mids"])
                self.assertEqual(self.state(), before)
        first, second = [g[1] for g in POLAND["goals"][:2]]
        clubs = {k: self.ids[k] for k in POLAND["clubs"]}
        plan = dict(mode="opta_parquet", needs_ma=False, needs_ev=True, needs_sh=False, pq_ev=[
            (minute, sec, POLAND["clubs"][1], "goal", minute, None, key, None, False, False, None)
            for _, key, minute, sec, _ in POLAND["goals"][:2]])
        with self.subTest(replay="two players"), self.db.transaction(), self.db.cursor() as cur:
            touched = _apply_joint_opta_parquet_tx(cur, [(2025, mid, plan)], self.ids[first], self.ids[second],
                                                   self.ids[first], first, [second], clubs, is_po_vs_po=True)
            self.assertEqual(touched, [])
            self.assertEqual(self.state(), before)

    def test_manual_penalty_on_another_goal_is_never_overwritten(self):
        import test_panna_reviewed_results_e2e as fixture
        from vega.panna.ingest import load_events, repair_opta_events

        mid = self.seed(POLAND, credited=True)
        path = self.file(POLAND, POLAND["goals"])
        self.x("UPDATE core.match_events SET is_penalty=true WHERE season_id=2025 AND match_id=%s AND minute=67", (mid,))
        before = self.state()
        for reader in (load_events, repair_opta_events):
            with self.subTest(reader=reader.__name__), self.db.transaction(force_rollback=True):
                reader(self.db, path)
                self.assertEqual(self.state(), before)
        result = fixture.ReviewedResults.command(self, "--dry-run", "--provider-key", POLAND["match"],
                                                 mode="repair-reviewed-event-periods")
        self.assertIn(POLAND["match"], result["held"])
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

    def test_clock_and_fixture_conflicts_block_the_write_and_both_file_readers(self):
        from vega.panna.ingest import load_events, repair_opta_events
        from vega.panna.reviewed_clocks import repair

        mid = self.seed(POLAND, credited=True)
        path = self.file(POLAND, POLAND["goals"])
        taker = self.ids["bhkhtg8t4nguiqfkr5un61rrp"]
        club = self.ids[POLAND["clubs"][1]]
        shot = """INSERT INTO core.shots(season_id,match_id,shot_no,team_id,player_id,minute,second,period,
                                          situation,outcome) VALUES(2025,%s,1,%s,%s,41,%s,%s,'penalty','goal')"""
        for name, sql, args in (
            ("added", "UPDATE core.match_events SET minute_added=1 WHERE season_id=2025 AND match_id=%s AND minute=41", (mid,)),
            ("shot half", shot, (mid, club, taker, 0, "second_half")),
            ("shot player", shot, (mid, club, self.ids[POLAND["goals"][0][1]], 0, "first_half")),
            ("unlinked shot", shot, (mid, club, None, 0, "first_half")),
            ("action", """INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,
                          minute,team_id,player_id) VALUES(2025,%s,1,16,2,41,%s,%s)""", (mid, club, taker)),
            ("date", "UPDATE core.matches SET date_unverified=true WHERE id=%s", (mid,)),
            ("inferred duration", "UPDATE core.matches SET computed_extra_time=ARRAY[4,4]::smallint[] WHERE id=%s", (mid,)),
            ("redirect", "INSERT INTO core.match_redirects(old_match_id,match_id) VALUES(5002,%s)", (mid,)),
            ("printed score", """UPDATE core.match_events SET score_home=0,score_away=2
                                 WHERE season_id=2025 AND match_id=%s AND minute=41""", (mid,)),
        ):
            with self.subTest(case=name), self.db.transaction(force_rollback=True):
                self.x(sql, args)
                before = self.state()
                for reader in (load_events, repair_opta_events):
                    with self.subTest(reader=reader.__name__), self.db.transaction(force_rollback=True):
                        reader(self.db, path)
                        self.assertEqual(self.state(), before)
            # The command starts its own repeatable-read transaction.
            with self.subTest(preview=name):
                self.x(sql, args)
                try:
                    check = repair(self.db, dry_run=True, at_most=None, plan_sha256=None, key=POLAND["match"])
                    self.assertIn(POLAND["match"], check["held"])
                finally:
                    self.x("DELETE FROM core.shots WHERE season_id=2025 AND match_id=%s", (mid,))
                    self.x("DELETE FROM core.match_actions WHERE season_id=2025 AND match_id=%s", (mid,))
                    self.x("DELETE FROM core.match_redirects WHERE match_id=%s", (mid,))
                    self.x("UPDATE core.matches SET computed_extra_time=NULL,date_unverified=false WHERE id=%s", (mid,))
                    self.x("""UPDATE core.match_events SET score_home=NULL,score_away=NULL,minute_added=NULL
                              WHERE season_id=2025 AND match_id=%s""", (mid,))

    def test_an_old_preview_cannot_approve_a_revised_report(self):
        from copy import deepcopy
        from unittest.mock import patch
        import test_panna_reviewed_results_e2e as fixture
        from vega.panna import reviewed_own_goals, reviewed_clocks

        self.seed(POLAND, credited=True)
        key = POLAND["match"]
        preview = fixture.ReviewedResults.command(self, "--dry-run", "--provider-key", key,
                                                  mode="repair-reviewed-event-periods")
        before = self.state()
        for change in ("source", "second"):
            edited = deepcopy(POLAND)
            if change == "source":
                edited["sources"].pop()
            else:
                edited["goals"][1][3] = edited["scored_penalties"][0][3] = 17
            with self.subTest(changed=change), patch.dict(reviewed_own_goals.reports(), {key: edited}):
                reviewed_clocks.sheets.cache_clear()
                try:
                    replacement = reviewed_clocks.repair(self.db, dry_run=True, at_most=None, plan_sha256=None, key=key)
                    self.assertEqual(replacement["matches"], 1)
                    self.assertNotEqual(replacement["plan"], preview["plan"])
                    result = reviewed_clocks.repair(self.db, dry_run=False, at_most=1,
                                                    plan_sha256=preview["plan"], key=key)
                    self.assertEqual(result["status"], "changed")
                    self.assertEqual(self.state(), before)
                finally:
                    reviewed_clocks.sheets.cache_clear()

    def test_conversions_stay_with_their_scorer_through_reordering_and_reload(self):
        import test_panna_reviewed_results_e2e as fixture
        from vega.panna.ingest import load_events, repair_opta_events

        # Two goals at 94 on opposite sides of the restart, two ordinary goals
        # by a penalty taker, three conversions in a game already holding one.
        cases = {
            "9wdwm6ivgtfytepjvxp19vtw4": [("away", 94)],
            "c81lpouknoms8eph8wrh8795g": [("away", 50), ("home", 62)],
            "2zmiqwihip6m7t6tuftzxqql0": [("away", 35), ("home", 90), ("home", 96)],
        }
        mode = "repair-reviewed-event-periods"
        for key, conversions in cases.items():
            r = next(r for r in REPORTS if r["match"] == key)
            mid = self.seed(r, credited=True)
            sid = int(r["season"][:4])
            ordered = sorted(r["goals"], key=lambda g: (g[4] == "extra_time", g[2]))
            expected = [(n, self.ids[actor], minute, phase, (side, minute) in conversions, g[:4] == r["own"])
                        for n, g in enumerate(ordered, 1) for side, actor, minute, _, phase in [g]]
            others = []
            if r["competition"] == "KNVB_Beker":
                off, on = "arn2aod2z88n7k1cxgmdw44yc", "dg4g3ko09sru1gg5qh7d3np5g"
                for player in (off, on):
                    self.link("player", player, self.x("INSERT INTO core.players(name) VALUES(%s) RETURNING id",
                                                     (player,)).fetchone()[0])
                others.append((key, "substitution", 98, 0, r["clubs"][1], off, on))
                self.x("""UPDATE core.match_events SET seq=7 WHERE season_id=%s AND match_id=%s AND seq=6""", (sid, mid))
                self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,
                           player_id,related_player_id,is_own_goal,is_penalty)
                          VALUES(%s,%s,6,%s,'substitution',98,'extra_time',%s,%s,false,false)""",
                       (sid, mid, self.ids[r["clubs"][1]], self.ids[off], self.ids[on]))
                expected[-1] = (7, *expected[-1][1:])
                expected.insert(5, (6, self.ids[off], 98, "extra_time", False, False))
            query = """SELECT seq,player_id,minute,period::text,is_penalty,is_own_goal FROM core.match_events
                       WHERE season_id=%s AND match_id=%s ORDER BY seq"""
            if len(conversions) == 3:
                self.x("""UPDATE core.match_events SET is_penalty=true WHERE season_id=%s AND match_id=%s
                          AND minute=35""", (sid, mid))
            # Move a second-half penalty ahead of the first goal.
            self.x("""UPDATE core.match_events SET seq=seq+10 WHERE season_id=%s AND match_id=%s""", (sid, mid))
            self.x("""UPDATE core.match_events SET seq=1 WHERE season_id=%s AND match_id=%s
                      AND player_id=%s AND minute=%s""",
                   (sid, mid, self.ids[next(g[1] for g in r["goals"] if (g[0], g[2]) == conversions[-1])],
                    conversions[-1][1]))
            path = self.file(r, r["goals"][::-1], others)
            for reader in (load_events, repair_opta_events):
                with self.subTest(key=key, reader=reader.__name__), self.db.transaction(force_rollback=True):
                    reader(self.db, path)
                    self.assertEqual(self.x(query, (sid, mid)).fetchall(), expected)
                if others:
                    with self.subTest(first_load=reader.__name__), self.db.transaction(force_rollback=True):
                        self.x("DELETE FROM core.match_events WHERE season_id=%s AND match_id=%s", (sid, mid))
                        reader(self.db, path)
                        loaded = self.x(query, (sid, mid)).fetchall()
                        self.assertEqual([(v[2], v[4]) for v in loaded], [(v[2], v[4]) for v in expected])
                        self.assertEqual([v[3] for v in loaded if v[2] == 98], [None])
            if others:
                # The Dutch sheet reports Schut replacing Wijnsma after the two goals at 94.
                self.x("""UPDATE core.match_events SET period=NULL
                          WHERE season_id=%s AND match_id=%s AND minute=98""", (sid, mid))
            with self.subTest(key=key, reader="clock repair"):
                args = ("--provider-key", key)
                initial = self.state()
                proposal = fixture.ReviewedResults.command(self, "--dry-run", *args, mode=mode)
                self.assertEqual(self.state(), initial)
                self.assertEqual((proposal["matches"], proposal["held"]), (1, {}))
                seats = [v[0] for v in self.x(query, (sid, mid)).fetchall()]
                done = fixture.ReviewedResults.command(self, "--at-most", "1", "--plan-sha256",
                                                       proposal["plan"], *args, mode=mode)
                self.assertEqual(done["updated"], 1)
                self.assertEqual(self.x(query, (sid, mid)).fetchall(), [(s, *v[1:]) for s, v in zip(seats, expected)])
                self.assertFalse(any(done["phases"].values()))
                self.assertEqual(fixture.ReviewedResults.command(self, "--dry-run", *args, mode=mode)["matches"], 0)

    def test_an_absent_substitute_cannot_hold_an_independently_verified_goal_list(self):
        from vega.panna.ingest import load_events, repair_opta_events

        report = next(r for r in REPORTS if r["match"] == "9wdwm6ivgtfytepjvxp19vtw4")
        mid = self.seed(report, credited=True)
        path = self.file(report, report["goals"])
        for reader in (load_events, repair_opta_events):
            for empty in (True, False):
                with self.subTest(reader=reader.__name__, first_load=empty), self.db.transaction(force_rollback=True):
                    self.x("""DELETE FROM core.match_events WHERE season_id=2024 AND match_id=%s
                              AND (%s OR seq=4)""", (mid, empty))
                    reader(self.db, path)
                    self.assertEqual(self.x("""SELECT minute,period::text,is_penalty FROM core.match_events
                                              WHERE season_id=2024 AND match_id=%s ORDER BY seq""", (mid,)).fetchall(),
                                     [(minute, period, minute == 94 and side == "away")
                                      for side, _, minute, _, period in report["goals"]])
            with self.subTest(reader=reader.__name__, stored_pair=True), self.db.transaction(force_rollback=True):
                self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute)
                          VALUES(2024,%s,7,%s,'substitution',98)""", (mid, self.ids[report["clubs"][1]]))
                before = self.state()
                reader(self.db, path)
                self.assertEqual(self.state(), before)

    def test_a_reviewed_first_load_still_accepts_all_the_goals(self):
        from vega.panna.ingest import load_events, repair_opta_events

        mid = self.seed(POLAND)
        path = self.file(POLAND, POLAND["goals"])
        for reader in (load_events, repair_opta_events):
            for empty in (True, False):
                for conflict in (True, False):
                    with self.subTest(reader=reader.__name__, empty=empty, conflict=conflict), self.db.transaction(force_rollback=True):
                        self.x("""DELETE FROM core.match_events WHERE season_id=2025 AND match_id=%s
                                  AND (%s OR minute=41)""", (mid, empty))
                        if conflict:
                            self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,
                                      minute,team_id,player_id) VALUES(2025,%s,1,16,2,41,%s,%s)""",
                                   (mid, self.ids[POLAND["clubs"][1]], self.ids[POLAND["goals"][1][1]]))
                        previous = self.state()
                        reader(self.db, path)
                        if conflict:
                            self.assertEqual(self.state(), previous)
                        else:
                            self.assertEqual(self.x("""SELECT minute,is_own_goal,is_penalty FROM core.match_events
                                                     WHERE season_id=2025 AND match_id=%s ORDER BY seq""", (mid,)).fetchall(),
                                             [(minute, minute == 112, minute == 41)
                                              for _, _, minute, _, _ in POLAND["goals"]])

    def test_a_provisional_score_never_revokes_an_existing_mark(self):
        from vega.panna.ingest import load_events, repair_opta_events

        mid = self.seed(POLAND, proposed=True)
        path = self.file(POLAND, POLAND["goals"])
        for reader in (load_events, repair_opta_events):
            for minute in (21, 41):
                with self.subTest(reader=reader.__name__, minute=minute), self.db.transaction(force_rollback=True):
                    self.x("""UPDATE core.match_events SET is_penalty=true
                              WHERE season_id=2025 AND match_id=%s AND minute=%s""", (mid, minute))
                    before = self.state()
                    reader(self.db, path)
                    self.assertEqual(self.state(), before)

    def test_a_penalty_mark_cannot_cost_a_printed_minute_or_added_time(self):
        import test_panna_reviewed_results_e2e as fixture
        from vega.panna.ingest import load_events, repair_opta_events

        mid = self.seed(POLAND, credited=True)
        path = self.file(POLAND, POLAND["goals"])
        self.x("""UPDATE core.match_events SET source_minute='41'
                  WHERE season_id=2025 AND match_id=%s AND minute=41""", (mid,))
        self.x("UPDATE core.match_events SET minute_added=2 WHERE season_id=2025 AND match_id=%s AND minute=47", (mid,))
        before = self.state()
        for reader in (load_events, repair_opta_events):
            with self.subTest(reader=reader.__name__), self.db.transaction(force_rollback=True):
                reader(self.db, path)
                self.assertEqual(self.state(), before)
        # A narrowly approved in-place change keeps these columns.
        cmd = fixture.ReviewedResults.command
        args = ("--provider-key", POLAND["match"])
        mode = "repair-reviewed-event-periods"
        report = cmd(self, "--dry-run", *args, mode=mode)
        self.assertEqual(cmd(self, "--at-most", "1", "--plan-sha256", report["plan"], *args, mode=mode)["updated"], 1)
        self.assertEqual(self.x("""SELECT minute,source_minute,player_name,minute_added,is_penalty FROM core.match_events
                                 WHERE season_id=2025 AND match_id=%s AND minute IN (41,47) ORDER BY seq""",
                                (mid,)).fetchall(), [(41, "41", None, None, True), (47, None, None, 2, False)])

    def test_a_mark_added_during_repair_holds_the_replacement(self):
        from unittest.mock import patch
        import psycopg
        from vega.panna import ingest

        mid = self.seed(POLAND, credited=True)
        path = self.file(POLAND, POLAND["goals"])
        original = ingest.facts_of
        updated = []

        def intervene(conn, mids, *, lock=False):
            if lock and not updated:
                with psycopg.connect(DSN, autocommit=True) as reviewer:
                    reviewer.execute("""UPDATE core.match_events SET is_penalty=true
                                        WHERE season_id=2025 AND match_id=%s AND minute=67""", (mid,))
                updated.append(self.state())
            return original(conn, mids, lock=lock)

        with patch.object(ingest, "facts_of", intervene):
            repair = ingest.repair_opta_events(self.db, path)
        self.assertEqual(len(updated), 1)
        self.assertEqual(repair["matches_repaired"], 0)
        self.assertEqual(self.state(), updated[0])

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
