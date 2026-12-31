"""Rehearse the reviewed additive stage repair, then read and reload the same sheets."""

import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")

# Raw goal rows and the exact missing pairs, including an archived shoot-out
# flag, a replay, a two-legged return and a final with an independently attested draw.
CASES = (
    (736528, 2024, 6618, "g:dfb-pokal:2024-08-18:89", "Allemagne", "2024-08-18", None, 246,
     (5063, "1. FC Saarbrücken", "1. FC Saarbrücken", True), (4999, "1. FC Nürnberg", "1. FC Nürnberg", True),
     ((12, "Michal Ševčík", 0, 1), (80, "Kai Brünker", 1, 1)), (1, 1, 1, 1, 3, 5)),
    (514652, 1990, 2843, "r:engsoccerdata/facup/all/1990:113", "Angleterre", "1991-01-09", "3", 2404,
     (6042, "Wimbledon", "Wimbledon", True), (863, "Aston Villa", "Aston Villa FC", True),
     ((119, "Alan Cork", 1, 0),), (0, 0, 1, 0, None, None)),
    (532212, 1994, 2906, "r:engsoccerdata/facup/all/1994:135", "Angleterre", "1995-02-08", "4", 1878,
     (861, "Chelsea", "Chelsea FC", False), (5202, "Millwall", "Millwall FC", False),
     ((71, "Mark Stein", 1, 0), (79, "Dave Savage", 1, 1)), (1, 1, 1, 1, 4, 5)),
    (544486, 1996, 2950, "r:engsoccerdata/leaguecup/all/1996:118", "Angleterre", "1996-09-24", "2", 4185,
     (944, "Wycombe Wanderers", "Wycombe Wanderers FC", True), (5112, "Nottingham Forest", "Nottingham Forest FC", True),
     ((38, "Paul McCarthy", 1, 0), (102, "Jason Lee", 1, 1)), (1, 0, 1, 1, None, None)),
    (541318, 1996, 2950, "r:engsoccerdata/leaguecup/all/1996:159", "Angleterre", "1997-04-06", "final", 1017,
     (1005, "Leicester City", "Leicester City FC", True), (5194, "Middlesbrough", "Middlesbrough FC", False),
     ((95, "Fabrizio Ravanelli", 0, 1), (118, "Emile Heskey", 1, 1)), (0, 0, 1, 1, None, None)),
)


# The original zero-clock lists are grouped by club. Each row gives the
# original home scorers, away scorers, observed order and score at 90.
ORDER = (
    (516189, 1990, 2842, "leaguecup", 111, "1990-10-09", 3941, 516179, 383,
     (5183, "Portsmouth", "Portsmouth FC", False), (5188, "Cardiff City", "Cardiff City FC", True),
     ("Colin Clarke", "Colin Clarke", "Warren Neill"), ("Cohen Griffith",), (0, 3, 1, 2), (1, 1)),
    (521222, 1991, 2861, "leaguecup", 96, "1991-10-09", 3859, 521186, 474,
     (785, "Brighton & Hove Albion", "Brighton & Hove Albion FC", True), (711, "Brentford", "Brentford FC", False),
     ("John Byrne", "John Byrne", "Robert Codner", "Raphael Meade"), ("Richard Cadette", "Dean Holdsworth"),
     (0, 2, 4, 3, 1, 5), (4, 1)),
    (521253, 1991, 2861, "leaguecup", 90, "1991-10-08", 3890, 521226, 456,
     (611, "AFC Bournemouth", "AFC Bournemouth", True), (5194, "Middlesbrough", "Middlesbrough FC", False),
     ("Jimmy Quinn",), ("John Hendrie", "Gary Parkinson"), (1, 0, 2), (1, 1)),
    (525568, 1992, 2876, "leaguecup", 89, "1992-10-06", 2844, 525549, 381,
     (5190, "Blackburn Rovers", "Blackburn Rovers FC", True), (935, "Huddersfield Town", "Huddersfield Town FC", True),
     ("Alan Shearer", "Alan Shearer", "Roy Wegerle", "Mike Newell"), ("Gary Barnett", "Iwan Roberts", "Simon Ireland"),
     (0, 2, 4, 5, 6, 1, 3), (3, 3)),
    (529302, 1993, 2890, "leaguecup", 103, "1993-10-06", 2703, 529277, 406,
     (5202, "Millwall", "Millwall FC", False), (5196, "Watford", "Watford FC", False),
     ("Richard Huxford", "Bruce Murray", "Jamie Moralee", "Etienne Verveer"),
     ("Gary Porter", "Lee Nogan", "Andy Hessenthaler"), (4, 5, 0, 1, 6, 2, 3), (3, 3)),
    (529346, 1993, 2890, "leaguecup", 109, "1993-10-05", 2747, 529336, 392,
     (948, "Peterborough United", "Peterborough United FC", True), (983, "Barnsley", "Barnsley FC", False),
     ("Tony Philliskirk", "John McGlashan", "Darren Oliver"), ("Ian Bryson",), (0, 3, 1, 2), (1, 1)),
    (532465, 1994, 2906, "facup", 115, "1995-01-18", 2131, None, None,
     (5187, "Stoke City", "Stoke City FC", True), (5201, "Bristol City", "Bristol City FC", True),
     ("Keith Scott",), ("Junior Bent", "Ian Baird", "Brian Tinnion"), (0, 1, 2, 3), (1, 1)),
)


def edition(key):
    return key.rsplit(":", 2)[0] if key.startswith("g:") else key[2:].rsplit(":", 1)[0]


@unittest.skipUnless(DSN, "requires a disposable local archive corrections DB")
class ArchiveStageFixture(unittest.TestCase):
    cases = CASES

    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive corrections database required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)

    def setUp(self):
        self.x = x = self.db.execute
        with self.db.transaction():
            x("""TRUNCATE core.matches,core.rounds,core.competition_seasons,core.competitions,core.provider_ids,
                 core.teams,ops.resource_versions,ops.archive_removals RESTART IDENTITY CASCADE""")
            x("""INSERT INTO ops.archive_removals(kind,id,season_id,archive_key)
                 VALUES ('match',544473,1996,'g:eng-league-cup:1996-09-24:454')""")
        self.seed(self.cases)

    def seed(self, cases):
        x, store = self.x, Store(self.db)
        with self.db.transaction():
            for mid, sid, eid, key, country, day, rnd, pos, home, away, goals, _ in cases:
                store.season(f"{sid}/{sid+1}")
                x("INSERT INTO core.competitions(id,name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (eid, edition(key)))
                x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,archive_key,
                             archive_name,archive_country,archive_position)
                     VALUES (%s,%s,%s,%s,%s,'Cup',%s,0) ON CONFLICT DO NOTHING""",
                  (eid, eid, sid, f"{sid}/{sid+1}", edition(key), country))
                rid = rnd and x("""INSERT INTO core.rounds(competition_season_id,name) VALUES (%s,%s)
                                    ON CONFLICT(competition_season_id,name) DO UPDATE SET name=EXCLUDED.name RETURNING id""",
                                (eid, rnd)).fetchone()[0]
                for team, label, name, current in (home, away):
                    alias = f"archive:{archives.normalize(country)}:{archives.normalize(label)}"
                    x("INSERT INTO core.teams(id,name) VALUES (%s,%s)", (team, name))
                    x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                         VALUES ('team','vega',%s,%s,%s)""", (alias, team, current))
                    if not current:
                        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                             VALUES ('team','opta',%s,%s)""", (str(team), team))
                x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                            home_team_id,home_team_name,away_team_id,away_team_name,home_score,away_score,revision,
                            archive_position,round_id,decided_on_penalties)
                     VALUES (%s,%s,%s,%s,%s,'finished',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (mid, sid, eid, key, day, archives.provider_of({"competitionId": edition(key)}), *home[:2], *away[:2],
                   *goals[-1][2:], 3 if mid == 544486 else 1, pos, rid, True if key.startswith("g:") else None))
                last = 0
                for seq, (minute, player, h, a) in enumerate(goals):
                    x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,team_id,source_minute,
                                minute,player_name,score_home,score_away) VALUES (%s,%s,%s,'goal',%s,%s,%s,%s,%s,%s)""",
                      (sid, mid, seq, home[0] if h > last else away[0], str(minute), minute, player, h, a))
                    last = h

    def cli(self, *args, status="ok", mode="repair-archive-stages"):
        options = "-c%20role%3Dvega_collect"
        if "--dry-run" in args:
            options += "%20-c%20default_transaction_read_only%3Don"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", mode, *args],
                                env=dict(os.environ, V2_DATABASE_URL=DSN + "?options=" + options),
                                capture_output=True, timeout=40, text=True)
        self.assertNotIn(DSN, result.stdout + result.stderr)
        self.assertEqual(result.returncode, int(status != "ok"), result.stderr[-350:])
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status, report)
        return report

    def snapshot(self):
        return [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY 2").fetchall()
                for table in ("core.matches", "core.match_events", "core.teams", "core.provider_ids",
                              "core.rounds", "ops.archive_removals", "ops.resource_versions")]

    def replay(self, sid, change=None, cases=CASES):
        rows = []
        for mid, season, _, key, country, day, rnd, _, home, away, goals, _ in cases:
            if sid != season:
                continue
            events, last = [], 0
            for minute, player, h, a in goals:
                events.append(dict(player=player, side="home" if h > last else "away", minute=str(minute), score=[h, a]))
                last = h
            sheet = dict(key=key, competitionId=edition(key), competition="Cup", country=country, date=day, round=rnd,
                         team1=home[1], team2=away[1], score=list(goals[-1][2:]), goals=events, notes=[])
            if key.startswith("g:"):
                sheet["notes"] = ["tirs au but"]
            else:
                sheet["source"] = {"final": sheet["score"]}
            if not rows and change:
                change(sheet)
            rows.append(sheet)
        data = dict(matches=rows, competitions=[dict(id=rows[0]["competitionId"], name="Cup", country=rows[0]["country"])])
        with self.db.transaction():
            result = archives._season(self.db, f"{sid}/{sid+1}", data, archives.provider_of, {}, {}, write=True)
        self.assertIsNone(result["refused"])
        return result


class ArchiveGoalOrderTest(ArchiveStageFixture):
    cases = ()

    def seed_order(self):
        cases = []
        for mid, sid, eid, cup, n, day, pos, former, line, home, away, hs, vs, _, _ in ORDER:
            goals = [(0, player, i+1, 0) for i, player in enumerate(hs)]
            goals.extend((0, player, len(hs), i+1) for i, player in enumerate(vs))
            key = f"r:engsoccerdata/{cup}/all/{sid}:{n}"
            cases.append((mid, sid, eid, key, "Angleterre", day, "2" if former else "3", pos, home, away, goals, None))
            if former:
                self.x("""INSERT INTO ops.archive_removals(kind,id,season_id,archive_key)
                          VALUES ('match',%s,%s,%s)""", (former, sid, f"g:eng-league-cup:{day}:{line}"))
        self.seed(cases)
        for mid, *_, former, line, home, away, hs, vs, order, regular in ORDER:
            self.x("""UPDATE core.matches SET revision=%s,home_score_et=home_score,away_score_et=away_score
                      WHERE id=%s""", (4 if former else 2, mid))
        return cases

    def order_cli(self, *args, **kwargs):
        return self.cli(*args, mode="repair-archive-goal-order", **kwargs)

    def test_a_fresh_import_can_still_install_the_original_fixture(self):
        cases = self.seed_order()
        self.x("DELETE FROM core.matches WHERE id=516189")
        self.assertTrue(self.replay(1990, cases=cases)["wrote"])
        self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90
                                  FROM core.matches WHERE archive_key=%s""", (cases[0][3],)).fetchone(),
                         (3, 1, None, None))
        self.assertEqual(self.order_cli("--dry-run")["absent"], 1)

    def test_both_recognized_orders_are_quiet_but_an_unrelated_permutation_is_held(self):
        cases = self.seed_order()
        self.assertEqual(self.replay(1990, cases=cases)["matches"], [])
        self.assertEqual(self.cli("--dry-run")["known"], 7)
        plan = self.order_cli("--dry-run")
        self.order_cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"])
        before = self.snapshot()
        self.assertEqual(self.cli("--dry-run")["known"], 7)
        for sid in sorted({c[1] for c in cases}):
            self.assertEqual(self.replay(sid, cases=cases)["matches"], [])

        def reorder(match, positions):
            goals = match["goals"]
            score = [0, 0]
            match["goals"] = []
            for idx in positions:
                goal = goals[idx]
                score[goal["side"] == "away"] += 1
                match["goals"].append(dict(goal, score=list(score)))

        self.assertEqual(self.replay(1990, lambda m: reorder(m, (0, 3, 1, 2)), cases)["matches"], [])
        drift = self.replay(1990, lambda m: reorder(m, (3, 0, 1, 2)), cases)
        self.assertEqual(drift["matches"][0]["class"], "held")
        self.assertEqual(before, self.snapshot())

    def test_confirmed_90_and_goal_order_publish_together_and_survive_replay(self):
        cases = self.seed_order()
        before = self.snapshot()
        plan = self.order_cli("--dry-run")
        self.assertEqual((plan["matches"], plan["known"], plan["held"]), (7, 0, {}))
        self.order_cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual(self.snapshot(), before)
        ok = self.order_cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"])
        self.assertEqual(ok["updated"], 7)
        after = self.snapshot()
        self.assertEqual(after[2:-1], before[2:-1])
        self.assertEqual(sorted(r[1]["resource_id"] for r in after[-1]), [1990, 1991, 1992, 1993, 1994])
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            for mid, sid, *_, home, away, hs, vs, order, regular in ORDER:
                result = self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,
                                          away_score_et FROM api.archive_matches WHERE match_id=%s""", (mid,)).fetchone()
                self.assertEqual(result, (len(hs), len(vs), *regular, len(hs), len(vs)))
                rows = self.x("""SELECT seq,minute,team,player,score_home,score_away FROM api.archive_goals
                                 WHERE season_id=%s AND match_id=%s ORDER BY seq""", (sid, mid)).fetchall()
                expected, score = [], [0, 0]
                for i, j in enumerate(order):
                    side = int(j >= len(hs))
                    score[side] += 1
                    expected.append((i, "0", (home, away)[side][1], (hs + vs)[j], *score))
                self.assertEqual(rows, expected)
                self.assertEqual(rows[sum(regular)-1][-2:], regular)
        for sid in sorted({c[1] for c in cases}):
            self.assertFalse(self.replay(sid, cases=cases)["wrote"])
        self.assertFalse(self.replay(1990, lambda m: m.update(team1="Unrelated", round="Wrong"), cases)["wrote"])
        self.order_cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        repeat = self.order_cli("--dry-run")
        self.assertEqual((repeat["matches"], repeat["known"]), (0, 7))
        self.assertEqual(self.snapshot(), after)

    def test_reviewed_order_requires_the_whole_original_sheet_and_both_owners(self):
        self.seed_order()
        plan = self.order_cli("--dry-run")
        self.x("UPDATE core.match_events SET player_name='Changed' WHERE season_id=1990 AND match_id=516189 AND seq=0")
        self.x("UPDATE core.matches SET home_score_90=2 WHERE id=521222")
        self.x("UPDATE core.matches SET computed_extra_time=ARRAY[1,2]::smallint[] WHERE id=521253")
        self.x("UPDATE core.match_events SET minute=80 WHERE season_id=1992 AND match_id=525568 AND seq=1")
        self.x("UPDATE core.teams SET name='Different' WHERE id=5202")
        self.x("DELETE FROM ops.archive_removals WHERE id=529336")
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=532465")
        before = self.snapshot()
        self.order_cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        held = self.order_cli("--dry-run")
        self.assertEqual((held["matches"], sum(held["held"].values())), (0, 7))
        self.assertEqual(self.snapshot(), before)

    def test_import_must_report_drift_even_when_the_file_matches_the_changed_database(self):
        cases = self.seed_order()
        plan = self.order_cli("--dry-run")
        self.order_cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"])
        for column, sql in (
            ("scorer", "UPDATE core.match_events SET player_name='Changed' WHERE season_id=1990 AND match_id=516189 AND seq=0"),
            ("flag", "UPDATE core.match_events SET is_penalty=true WHERE season_id=1990 AND match_id=516189 AND seq=0"),
            ("owner", "DELETE FROM core.provider_ids WHERE provider='opta' AND entity_id=5183"),
        ):
            with self.subTest(column=column), self.db.transaction(force_rollback=True):
                self.assertEqual(self.x(sql).rowcount, 1)

                def corrected(match):
                    goals = match["goals"]
                    match["goals"] = [dict(goals[i], score=score) for i, score in
                                      zip((0, 3, 1, 2), ([1, 0], [1, 1], [2, 1], [3, 1]))]
                    if column == "scorer":
                        match["goals"][0]["player"] = "Changed"

                before = self.snapshot()
                result = self.replay(1990, corrected, cases)
                self.assertEqual([r["class"] for r in result["matches"]], ["held"])
                self.assertEqual(self.snapshot(), before)


class ArchiveStagesTest(ArchiveStageFixture):
    def test_reload_drift_cannot_create_clubs_or_change_goals_even_before_the_command(self):
        old = self.snapshot()
        for sid, mutate in ((1996, lambda m: m.update(team1="Unrelated FC", round="New")),
                            (1994, lambda m: m["goals"][0].update(minute="71+1")),
                            (2024, lambda m: m.update(team2="Other FC")),
                            (1990, lambda m: m.update(notes=["après prolongation"], source={"et": [1, 0]}))):
            with self.subTest(sid=sid):
                result = self.replay(sid, mutate)
                self.assertEqual(result["matches"][0]["class"], "held")
                self.assertEqual(self.snapshot(), old)

    def test_bounded_write_public_read_and_reimport(self):
        before = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual((plan["matches"], plan["known"], plan["updated"], plan["absent"]), (5, 0, 0, 887))
        token = plan["plan_sha256"]
        self.cli(status="invalid_scope")
        self.cli("--dry-run", "--dry-run", status="invalid_scope")
        self.cli("--dry-run", "--at-most", "1", status="invalid_scope")
        self.cli("--season", "1996", "--dry-run", status="invalid_scope")
        self.cli("--plan-sha256", token, "--at-most", "893", status="invalid_scope")
        self.cli("--plan-sha256", token, "--at-most", "4", status="plan_changed")
        self.cli("--plan-sha256", "0" * 64, "--at-most", "5", status="plan_changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.cli("--plan-sha256", token, "--at-most", "5")["updated"], 5)
        after = self.snapshot()
        self.assertEqual(before[1:-1], after[1:-1])
        self.assertEqual({r[1]["resource_id"] for r in after[-1] if r[1]["resource_kind"] == "archive_season"},
                         {case[1] for case in CASES})
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            for mid, _, _, key, _, _, _, _, home, away, goals, phases in CASES:
                got = self.x("""SELECT team1,team2,home_score,away_score,home_score_90,away_score_90,home_score_et,
                                away_score_et,home_penalty_score,away_penalty_score,decided_on_penalties
                                FROM api.archive_matches WHERE match_id=%s""", (mid,)).fetchone()
                self.assertEqual(got, (home[1], away[1], *goals[-1][2:], *phases, True if key.startswith("g:") else None))
        for sid in (1990, 1994, 1996, 2024):
            self.assertFalse(self.replay(sid)["wrote"])
        for sid, mutate in ((1996, lambda m: m.update(team1="Never FC")), (1994, lambda m: m["goals"][1].update(side="home")),
                            (1990, lambda m: m.update(date="1991-01-10")), (2024, lambda m: m.update(notes=["après prolongation"]))):
            self.assertEqual(self.replay(sid, mutate)["matches"][0]["class"], "held")
        self.cli("--plan-sha256", token, "--at-most", "5", status="plan_changed")
        again = self.cli("--dry-run")
        self.assertEqual((again["matches"], again["known"]), (0, 5))
        self.assertEqual(self.cli("--plan-sha256", again["plan_sha256"], "--at-most", "1")["updated"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_prerequisite_owner_retirement_and_score_guards(self):
        token = self.cli("--dry-run")["plan_sha256"]
        self.x("UPDATE core.matches SET revision=2 WHERE id=544486")
        self.x("UPDATE core.matches SET home_penalty_score=3 WHERE id=736528")
        self.x("UPDATE core.provider_ids SET entity_id=944 WHERE entity_id=861 AND provider='vega'")
        self.x("UPDATE core.match_events SET minute=minute+1 WHERE season_id=1990 AND match_id=514652")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('match','opta','outside',541318)""")
        before = self.snapshot()
        self.cli("--plan-sha256", token, "--at-most", "5", status="plan_changed")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)
        self.assertEqual(before, self.snapshot())
        self.x("UPDATE core.matches SET revision=3 WHERE id=544486")
        self.x("DELETE FROM ops.archive_removals")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)

    def test_reject_partial_or_unrelated_evidence(self):
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=736528")
        self.x("UPDATE core.matches SET home_score=2 WHERE id=514652")
        self.x("UPDATE core.matches SET round_id=NULL WHERE id=541318")
        self.x("UPDATE core.match_events SET player_name='Changed' WHERE season_id=1994 AND match_id=532212 AND seq=0")
        self.x("UPDATE core.match_events SET team_id=944 WHERE season_id=1996 AND match_id=544486 AND seq=1")
        self.assertEqual(self.cli("--dry-run")["matches"], 0)

    def test_late_claim_rolls_back_whole_batch(self):
        plan = self.cli("--dry-run")
        before = self.snapshot()
        self.x("""CREATE FUNCTION core.stage_test_drift() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN
                      INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES ('match','opta','late-claim',NEW.id);
                      RETURN NEW;
                  END $$""")
        self.addCleanup(self.x, "DROP FUNCTION core.stage_test_drift() CASCADE")
        self.x("""CREATE TRIGGER late_claim AFTER UPDATE OF home_score_90 ON core.matches
                  FOR EACH ROW WHEN (NEW.id=514652) EXECUTE FUNCTION core.stage_test_drift()""")
        self.cli("--plan-sha256", plan["plan_sha256"], "--at-most", "5", status="plan_changed")
        self.assertEqual(self.snapshot(), before)

    def linked_cups(self):
        self.seed((
            (732964, 2021, 6597, "g:fra-coupe-de-france:2021-11-14:2198", "France", "2021-11-14", None, 1087,
             (12794, "RC Champigneulles", "RC Champigneulles", True),
             (12650, "FC Soleil Bischheim", "FC Soleil Bischheim", True),
             ((12, "Justin Umbdenstock", 1, 0), (43, "Lucas Molter", 1, 1)), (1, 1, None, None, 2, 4)),
            (734286, 2022, 6605, "g:esp-copa-del-rey:2022-11-13:1481", "Espagne", "2022-11-13", None, 720,
             (4531, "Coruxo FC", "Coruxo FC", True), (515, "CD Eldense", "CD Eldense", True),
             ((3, "Chiqui", 1, 0), (90, "Chris Montes", 1, 1), (113, "Clemente", 1, 2), (120, "Toni", 2, 2)),
             (1, 1, 2, 2, 2, 4)),
        ))
        self.x("DELETE FROM ops.identity_baseline_keys WHERE provider='fbref'")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
                 ('match','fbref','035f2712',732964),('team','fbref','d8a93eb9',12794),
                 ('team','fbref','0af85f95',12650),('match','fbref','6fd365a8',734286),
                 ('team','fbref','dd03f618',4531),('team','fbref','fa36ed9b',515)""")
        self.x("""INSERT INTO ops.identity_baseline_keys
                  SELECT entity_type,provider,provider_key,entity_id,true,false,false
                  FROM core.provider_ids WHERE provider='fbref'""")

    def test_registered_cups_read_back_their_own_deciders_without_retiming_goals(self):
        self.linked_cups()
        before = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual((plan["matches"], plan["held"]), (7, {}))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"])["updated"], 7)
        after = self.snapshot()
        self.assertEqual(before[1:-1], after[1:-1])
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,
                     home_score_et,away_score_et,home_penalty_score,away_penalty_score
                     FROM api.archive_matches WHERE match_id IN (732964,734286) ORDER BY match_id""").fetchall(),
                             [(1, 1, 1, 1, None, None, 2, 4), (2, 2, 1, 1, 2, 2, 2, 4)])
        again = self.cli("--dry-run")
        self.assertEqual((again["known"], again["matches"]), (7, 0))
        self.assertEqual(self.snapshot(), after)

    def test_changed_bindings_or_live_dependencies_stop_the_archival_write(self):
        self.linked_cups()
        plan = self.cli("--dry-run")
        self.assertEqual(plan["matches"], 7)
        self.x("UPDATE core.provider_ids SET entity_id=944 WHERE provider='fbref' AND provider_key='fa36ed9b'")
        self.x("UPDATE ops.identity_baseline_keys SET withheld=true WHERE provider_key='035f2712'")
        before = self.snapshot()
        self.cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual(self.cli("--dry-run")["matches"], 5)
        self.assertEqual(before, self.snapshot())
        self.x("UPDATE core.provider_ids SET entity_id=515 WHERE provider='fbref' AND provider_key='fa36ed9b'")
        self.x("UPDATE ops.identity_baseline_keys SET withheld=false WHERE provider_key='035f2712'")
        self.x("INSERT INTO core.match_coverage(season_id,match_id) VALUES(2021,732964)")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES('match','opta','retired',734286,false)""")
        self.assertEqual(self.cli("--dry-run")["matches"], 5)

    def test_retired_removed_or_rewritten_match_binding_is_not_a_new_approval(self):
        self.linked_cups()
        plan = self.cli("--dry-run")
        self.assertEqual(plan["matches"], 7)
        self.x("UPDATE core.provider_ids SET is_current=true WHERE provider_key='035f2712'")
        self.cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.x("DELETE FROM core.provider_ids WHERE provider_key='035f2712'")
        self.x("UPDATE ops.identity_baseline_keys SET is_current=false WHERE provider_key='dd03f618'")
        self.assertEqual(self.cli("--dry-run")["matches"], 5)

    def test_scoped_plan_and_no_cross_season_scan(self):
        plan = self.cli("--dry-run")
        from vega.panna import archive_stages

        # Create a much larger unrelated season and check the actual locked
        # statements. Roll back EXPLAIN ANALYZE writes before executing them.
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                          home_score,away_score) SELECT i,1990,2843,'w:'||i,'1990-01-01','finished','worldclub',1,0
                          FROM generate_series(2000000,2019999) i""")
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,minute)
                  SELECT 1990,i,0,'goal',32 FROM generate_series(2000000,2019999) i""")
        self.x("ANALYZE core.matches")
        self.x("ANALYZE core.match_events")
        event_scans = set()
        db = self.db

        class Inspect:
            transaction = db.transaction

            def execute(_, sql, params=None):
                if params is not None:
                    with db.transaction(force_rollback=True):
                        root = db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params).fetchone()[0][0]["Plan"]
                    self.assertEqual(root["Temp Written Blocks"], 0)
                    queue = [root]
                    while queue:
                        node = queue.pop()
                        queue.extend(node.get("Plans", []))
                        name = node.get("Relation Name", "")
                        if not node["Actual Loops"]:
                            continue
                        if name.startswith("match_events_"):
                            event_scans.add(name)
                            self.assertEqual(name, "match_events_archive" if params[0] <= 2020 else f"match_events_s{params[0]}")
                        if name in ("matches", "match_events_archive") and node["Node Type"].endswith("Scan"):
                            self.assertIn("Index", node["Node Type"])
                            self.assertLess(node["Actual Rows"] * node["Actual Loops"], 300)
                return db.execute(sql, params)

        with db.transaction(force_rollback=True):
            self.x("SET LOCAL ROLE vega_collect")
            result = archive_stages.repair(Inspect(), at_most=5, plan_sha256=plan["plan_sha256"])
            self.assertEqual(result["updated"], 5)
        self.assertEqual(event_scans, {"match_events_archive", "match_events_s2024"})

    def test_reassignment_and_identical_value_rewrite_invalidate_the_plan(self):
        plan = self.cli("--dry-run")
        # A concurrent write with an unchanged published value must also
        # invalidate the reviewed preview. Do not lose that writer's version.
        self.x("UPDATE core.matches SET updated_at=now() WHERE id=736528")
        before = self.snapshot()
        self.cli("--plan-sha256", plan["plan_sha256"], "--at-most", "5", status="plan_changed")
        self.assertEqual(before, self.snapshot())
        self.x("DELETE FROM core.provider_ids WHERE provider='opta' AND entity_id=861")
        self.x("UPDATE core.teams SET merged_into=944 WHERE id=5063")
        self.assertEqual(self.cli("--dry-run")["matches"], 3)

    def test_replay_does_not_restore_the_removed_goal_sheet(self):
        old = self.snapshot()
        key = "g:eng-league-cup:1996-09-24:454"
        edition = "engsoccerdata/leaguecup/all/1996"
        common = dict(competition="Cup", country="Angleterre", notes=[], score=[1, 1], goals=[])
        result = dict(common, competitionId=edition, key=CASES[3][3], team1="Wycombe Wanderers", team2="Nottingham Forest",
                      date="1996-09-24", round="2", source={"final": [1, 1]})
        other = dict(common, competitionId=edition, key=CASES[4][3], team1="Leicester City", team2="Middlesbrough",
                     date="1997-04-06", round="final", source={"final": [1, 1]})
        twin = dict(common, competitionId="g:eng-league-cup", key=key, team1="Wycombe Wanderers FC",
                    team2="Nottingham Forest", date="1996-09-24", round="")
        data = dict(matches=[result, other, twin],
                    competitions=[dict(id=k, name="Cup", country="Angleterre") for k in (edition, twin["competitionId"])])
        with self.db.transaction():
            out = archives._season(self.db, "1996/1997", data, archives.provider_of, {}, {}, write=True)
        self.assertIn("retired goal-only sheet", out["refused"])
        self.assertEqual(self.snapshot(), old)

    def test_official_counts_supersede_only_the_disputed_kicks(self):
        # The goal headers print 2-4, 4-5, 7-6 and 6-7. The first is confirmed
        # and three are contradicted by the federation or the UEFA report.
        cases = (
            (568480, 2000, 3076, "g:fra-coupe-de-france:2001-01-20:1668", "France", "2001-01-20", None, 3140,
             (9941, "FC Libourne-Saint-Seurin", "FC Libourne-Saint-Seurin", True),
             (5233, "Grenoble Foot 38", "Grenoble Foot 38", True),
             ((12, "Gabriel Radojicic", 0, 1), (42, "Javier Delgado", 1, 1), (67, "Jean-Pascal Yao", 1, 2),
              (73, "Régis Castant", 2, 2)), (2, 4)),
            (606573, 2005, 3237, "g:fra-coupe-de-france:2006-01-07:1875", "France", "2006-01-07", None, 3408,
             (6070, "AS Cannes", "AS Cannes", True), (10351, "RCO Agde", "RCO Agde", True),
             ((23, "Mickaël Poté", 1, 0), (80, "Eric Gamet", 1, 1)), (3, 4)),
            (638064, 2009, 4817, "g:fra-coupe-de-france:2010-01-09:2089", "France", "2010-01-09", None, 3609,
             (9664, "Vannes OC", "Vannes OC", True), (4938, "ESTAC Troyes", "Espérance Sportive Troyes Aube Champagne", True),
             ((112, "Claudio Beauvue", 0, 1), (117, "Laurent Macquet", 1, 1)), (8, 7)),
            (645899, 2010, 4846, "g:fra-coupe-de-france:2011-01-08:1762", "France", "2011-01-08", None, 3575,
             (8952, "US Créteil-Lusitanos", "US Créteil-Lusitanos", True), (490, "OGC Nice", "OGC Nice Côte d'Azur", True),
             ((5, "Jean-Michel Lesage", 1, 0), (18, "Eric Mouloungui", 1, 1)), (5, 6)),
        )
        self.seed(cases)
        before = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual(self.cli("--plan-sha256", plan["plan_sha256"], "--at-most", "9")["updated"], 9)
        self.assertEqual(self.snapshot()[1:-1], before[1:-1])
        for mid, *_, goals, kicks in cases:
            with self.subTest(mid=mid):
                self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,
                                           away_score_et,home_penalty_score,away_penalty_score,decided_on_penalties
                                           FROM api.archive_matches WHERE match_id=%s""", (mid,)).fetchone(),
                                 (*goals[-1][2:], *((0, 0) if mid == 638064 else goals[-1][2:]), *goals[-1][2:], *kicks, True))

    def test_spanish_reports_correct_counts_and_confirm_the_duration(self):
        # The first and last raw labels say 4-2. The middle label says 9-8.
        # The federation yearbooks and contemporary reports give other counts.
        cases = (
            (600801, 2004, 3204, "g:esp-copa-del-rey:2004-10-27:1045", "Espagne", "2004-10-27", None, 5264,
             (10363, "Terrassa FC", "Terrassa FC", True),
             (4707, "Espanyol Barcelona", "Reial Club Deportiu Espanyol de Barcelona", True),
             ((8, "Jesús Muñoz", 1, 0), (80, "Martín Posse", 1, 1)), (5, 3)),
            (702137, 2016, 5080, "g:esp-copa-del-rey:2016-09-07:1362", "Espagne", "2016-09-07", None, 7200,
             (12189, "SD Formentera", "SD Formentera", True), (12299, "Lorca FC", "Lorca FC", True),
             ((8, "Haritz Albisua", 0, 1), (18, "Mikel", 0, 2), (72, "Lolo", 1, 2), (76, "Lolo", 2, 2)), (10, 9)),
            (736422, 2024, 6621, "g:esp-copa-del-rey:2024-10-09:503", "Espagne", "2024-10-09", None, 140,
             (13052, "CD Gévora", "CD Gévora", True), (13067, "Playas de Sotavento", "Playas de Sotavento", True),
             ((10, "Sosa Ojeda", 0, 1), (86, "Adri González", 1, 1)), (2, 1)),
        )
        self.seed(cases)
        before = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual(self.cli("--plan-sha256", plan["plan_sha256"], "--at-most", "8")["updated"], 8)
        self.assertEqual(self.snapshot()[1:-1], before[1:-1])
        for mid, *_, goals, kicks in cases:
            with self.subTest(mid=mid):
                self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,
                                           away_score_et,home_penalty_score,away_penalty_score,decided_on_penalties
                                           FROM api.archive_matches WHERE match_id=%s""", (mid,)).fetchone(),
                                 (*goals[-1][2:], *goals[-1][2:], *goals[-1][2:], *kicks, True))

    def test_direct_shootout_and_unconfirmed_duration_are_distinct(self):
        cases = (
            (720844, 2018, 5135, "r:engsoccerdata/leaguecup/all/2018:10", "Angleterre", "2018-08-14", "1", 9573,
             (4318, "Macclesfield Town", "Macclesfield Town", True), (999, "Bradford City", "Bradford City AFC", True),
             ((60, "Fiacre Kelleher", 1, 0), (62, "Luca Colville", 1, 1)), (1, 1, None, None, 4, 2)),
            # Reports put the 2-2 before extra time. The stored event says 111,
            # so only the shootout is independently safe to publish.
            (692394, 2015, 5039, "g:esp-copa-del-rey:2015-10-14:1360", "Espagne", "2015-10-14", None, 7259,
             (4445, "UD Logroñés", "UD Logroñés", True), (4473, "UCAM Murcia CF", "UCAM Murcia CF", True),
             ((44, "Carlos Fernández", 1, 0), (66, "Pallarés", 1, 1), (84, "Góngora", 1, 2),
              (111, "Iker Alegre", 2, 2)), (None, None, None, None, 5, 4)),
            # The equalizer is filed as 91. The club attests second-half stoppage time.
            (653523, 2011, 4878, "g:fra-coupe-de-france:2012-01-07:2029", "France", "2012-01-07", None, 3609,
             (4499, "Sablé FC", "Sablé FC", True), (6938, "CS Sedan", "CS Sedan", True),
             ((7, "Mamadou Diallo", 0, 1), (42, "Emmanuel Thibault", 1, 1), (71, "Romain Dupont", 2, 1),
              (79, "Pierrick Valdivia", 2, 2), (87, "Quentin Bacha", 3, 2), (91, "Abdoulay Diaby", 3, 3)),
             (3, 3, 3, 3, 4, 2)),
            # The documented 3-3 does not occur in the score progression.
            (525568, 1992, 2876, "r:engsoccerdata/leaguecup/all/1992:89", "Angleterre", "1992-10-06", "2", 2844,
             (5190, "Blackburn Rovers", "Blackburn Rovers FC", True),
             (935, "Huddersfield Town", "Huddersfield Town FC", True),
             ((0, "Alan Shearer", 1, 0), (0, "Alan Shearer", 2, 0), (0, "Roy Wegerle", 3, 0),
              (0, "Mike Newell", 4, 0), (0, "Gary Barnett", 4, 1), (0, "Iwan Roberts", 4, 2),
              (0, "Simon Ireland", 4, 3)), (None, None, 4, 3, None, None)),
        )
        self.seed(cases)
        self.x("UPDATE core.matches SET revision=3 WHERE id=525568")
        self.x("""INSERT INTO ops.archive_removals(kind,id,season_id,archive_key)
                  VALUES ('match',525549,1992,'g:eng-league-cup:1992-10-06:381')""")
        before = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual(self.cli("--plan-sha256", plan["plan_sha256"], "--at-most", "9")["updated"], 9)
        self.assertEqual(self.snapshot()[1:-1], before[1:-1])
        for mid, *_, phases in cases:
            with self.subTest(mid=mid):
                self.assertEqual(self.x("""SELECT home_score_90,away_score_90,home_score_et,away_score_et,
                                           home_penalty_score,away_penalty_score
                                           FROM api.archive_matches WHERE match_id=%s""", (mid,)).fetchone(), phases)

    def test_duplicated_goal_log_does_not_authorize_even_the_shootout(self):
        self.seed((
            (732869, 2021, 6597, "g:fra-coupe-de-france:2021-11-27:2233", "France", "2021-11-27", None, 992,
             (12654, "Vénissieux FC", "Vénissieux FC", True), (12761, "Moulins Yzeure Foot", "Moulins Yzeure Foot", True),
             ((3, "Maxime Pélican", 0, 1), (3, "Maxime Pélican", 0, 2),
              (75, "Bilel Guechi", 1, 2), (75, "Bilel Guechi", 2, 2)), ()),
        ))
        plan = self.cli("--dry-run")
        self.assertEqual(self.cli("--plan-sha256", plan["plan_sha256"], "--at-most", "6")["updated"], 5)
        self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,
                                   away_score_et,home_penalty_score,away_penalty_score,revision
                                   FROM core.matches WHERE id=732869""").fetchone(),
                         (2, 2, None, None, None, None, None, None, 1))
