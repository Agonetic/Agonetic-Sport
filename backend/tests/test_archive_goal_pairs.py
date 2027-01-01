"""The Düsseldorf goals must leave the other Köln fixture together and only once."""

import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")
SOURCE = "r:engsoccerdata/germany2/2North/1978:68"
TARGET = "r:deutschland/1978-79/de.1:38"
CLUBS = {5062: "Fortuna Köln", 7418: "SC Viktoria 04 Köln", 5058: "Düsseldorfer TuS Fortuna 1895", 545: "1. FC Köln"}


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ArchiveGoalPairs(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.comps = []
        self.games = []
        with self.db.transaction():
            Store(self.db).season("1978/1979")
            for tid, name in CLUBS.items():
                self.x("INSERT INTO core.teams(id,name) VALUES (%s,%s)", (tid, name))
            for mid, key, eid, day, ht, at, hn, an, hg, ag, rnd, pos in (
                (459404, SOURCE, 2639, "1978-09-10", 5062, 7418, "Fortuna Koln", "SC Viktoria 04 Koln", 2, 1, None, 4252),
                (459428, TARGET, 2641, "1978-09-09", 5058, 545, "Fortuna Düsseldorf", "1. FC Köln", 1, 1, "5", 4276),
            ):
                edition = key.split(":")[1]
                self.comps.append(dict(id=edition, name="League", country="Allemagne"))
                match = dict(key=key, competitionId=edition, competition="League", country="Allemagne", date=day,
                             team1=hn, team2=an, score=[hg, ag], notes=[], goals=[], source=None, round=rnd)
                self.games.append(match)
                self.x("INSERT INTO core.competitions(id,name) VALUES (%s,'League')", (eid,))
                self.x("""INSERT INTO core.competition_seasons
                             (id,competition_id,season_id,native_label,archive_key,archive_country,archive_name,archive_position)
                          VALUES (%s,%s,1978,'1978/1979',%s,'Allemagne','League',%s)""", (eid, eid, edition, len(self.comps)-1))
                if rnd:
                    self.x("INSERT INTO core.rounds(id,competition_season_id,name) VALUES (%s,%s,%s)", (eid, eid, rnd))
                for tid, label in ((ht, hn), (at, an)):
                    self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                              VALUES('team','vega',%s,%s)""", ("archive:allemagne:" + archives.normalize(label), tid))
                self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,
                                home_team_id,away_team_id,home_team_name,away_team_name,home_score,away_score,
                                round_id,archive_position,status,source,revision)
                          VALUES(%s,1978,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'finished',%s,1)""",
                       (mid, eid, key, day, ht, at, hn, an, hg, ag, eid if rnd else None, pos, archives.provider_of(match)))
            for seq, minute, name, tid in ((0, 62, "Pierre Littbarski", None), (1, 66, "Klaus Allofs", 5062)):
                self.games[0]["goals"].append(dict(side="home" if tid else None, minute=str(minute), score=[seq, 1], player=name))
                self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,player_name,
                                 minute,source_minute,score_home,score_away) VALUES(1978,459404,%s,%s,'goal',%s,%s,%s,%s,1)""",
                       (seq, tid, name, minute, str(minute), seq))

    def snapshot(self):
        return [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY 2").fetchall()
                for table in ("core.matches", "core.match_events", "core.teams", "core.provider_ids",
                              "core.competition_seasons", "core.rounds", "ops.resource_versions")]

    def repair(self, **args):
        from vega.panna.archive_goal_pairs import repair
        self.x("SET ROLE vega_collect")
        try:
            return repair(self.db, **args)
        finally:
            self.x("RESET ROLE")

    def test_operator_bounds_both_matches_and_moves_the_original_rows_only_once(self):
        def run(*args, expected="ok"):
            options = "-c%20role%3Dvega_collect"
            if "--dry-run" in args:
                options += "%20-c%20default_transaction_read_only%3Don"
            proc = subprocess.run(
                [sys.executable, "-m", "vega.panna", "--mode", "repair-archive-goal-pairs", *args],
                env=dict(os.environ, V2_DATABASE_URL=DSN + "?options=" + options),
                capture_output=True, timeout=30, text=True,
            )
            self.assertNotIn(DSN, proc.stdout + proc.stderr)
            self.assertEqual(proc.returncode, int(expected != "ok"), proc.stderr[:150])
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], expected)
            return report

        before = self.snapshot()
        preview = run("--dry-run")
        self.assertEqual((preview["pairs"], preview["matches"], preview["goals"], preview["updated"]), (1, 2, 2, 0))
        token = preview["plan_sha256"]
        self.assertRegex(preview["targets_sha256"], "^[a-f0-9]{64}$")
        run(expected="invalid_scope")
        run("--dry-run", "--season", "1978", expected="invalid_scope")
        run("--dry-run", "--dry-run", expected="invalid_scope")
        run("--at-most", "23", "--plan-sha256", token, expected="invalid_scope")
        run("--at-most", "1", "--plan-sha256", token, expected="plan_changed")
        run("--at-most", "2", "--plan-sha256", "0"*64, expected="plan_changed")
        self.assertEqual(self.snapshot(), before)
        self.x("""CREATE TEMP VIEW rest AS
               SELECT 'm'::text kind,to_jsonb(m) - ARRAY['revision','updated_at'] payload FROM core.matches m
               UNION ALL SELECT 'g',to_jsonb(e)-ARRAY['match_id','team_id'] FROM core.match_events e""")
        self.x("CREATE TEMP TABLE saved AS TABLE rest")
        done = run("--at-most", "2", "--plan-sha256", token)
        self.assertEqual((done["updated"], done["targets_sha256"]), (2, preview["targets_sha256"]))
        self.assertEqual(self.x("(TABLE saved EXCEPT ALL TABLE rest) UNION ALL (TABLE rest EXCEPT ALL TABLE saved)").fetchall(), [])
        self.assertEqual(self.x("SELECT match_id,seq,team_id FROM core.match_events ORDER BY seq").fetchall(),
                         [(459428, 0, 545), (459428, 1, 5058)])
        self.assertEqual(self.x("SELECT revision FROM core.matches").fetchall(), [(2,), (2,)])
        self.assertEqual(self.x("SELECT resource_kind,resource_id FROM ops.resource_versions").fetchall(), [("archive_season", 1978)])
        self.x("SET ROLE vega_read")
        self.assertEqual(self.x("SELECT match_id,team,minute FROM api.archive_goals ORDER BY seq").fetchall(),
                         [(459428, "1. FC Köln", "62"), (459428, "Fortuna Düsseldorf", "66")])
        self.x("RESET ROLE")
        after = self.snapshot()
        self.assertEqual(after[2:-1], before[2:-1])
        run("--at-most", "2", "--plan-sha256", token, expected="plan_changed")
        known = run("--dry-run")
        self.assertEqual((known["matches"], known["known"]), (0, 1))
        self.assertEqual(run("--at-most", "2", "--plan-sha256", known["plan_sha256"])["updated"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_replaying_all_or_either_sheet_cannot_recreate_goals_or_a_club(self):
        self.x("UPDATE core.match_events SET match_id=459428,team_id=CASE seq WHEN 0 THEN 545 ELSE 5058 END")
        self.x("UPDATE core.matches SET revision=2")
        before = self.snapshot()
        for matches in (self.games, self.games[:1], self.games[1:], [dict(self.games[1], team1="Other club")]):
            with self.subTest(matches=[m["key"] for m in matches]), self.db.transaction():
                self.x("SET LOCAL ROLE vega_collect")
                data = dict(matches=matches, competitions=self.comps)
                result = archives._season(self.db, "1978/1979", data, archives.provider_of, {}, {}, write=True)
                self.assertFalse(result["refused"])
                self.assertEqual(self.x("SELECT DISTINCT match_id FROM core.match_events").fetchall(), [(459428,)])
                self.assertEqual(result["counts"]["held"], len(matches))
                self.assertEqual(self.snapshot(), before)
        self.assertTrue({SOURCE, TARGET}.issubset(archives.twin_keep()))

    def test_any_unreviewed_goal_or_change_on_either_match_blocks_the_whole_pair(self):
        token = self.repair(dry_run=True)["plan_sha256"]
        for statement in (
            "UPDATE core.matches SET home_score=1 WHERE id=459404",
            "UPDATE core.matches SET match_date='1978-09-10' WHERE id=459428",
            "UPDATE core.matches SET home_score_90=1,away_score_90=1 WHERE id=459428",
            "UPDATE core.matches SET home_team_id=5062 WHERE id=459428",
            "UPDATE core.rounds SET name='4'",
            "UPDATE core.teams SET merged_into=545 WHERE id=7418",
            "UPDATE core.provider_ids SET is_current=false WHERE entity_id=545",
            "DELETE FROM core.matches WHERE id=459428",
            "UPDATE core.match_events SET team_id=7418 WHERE seq=0",
            "UPDATE core.match_events SET minute=65 WHERE seq=1",
            "UPDATE core.match_events SET player_name='Changed' WHERE seq=1",
            "UPDATE core.match_events SET period='second_half'",
            "DELETE FROM core.match_events WHERE seq=1",
            "UPDATE core.match_events SET match_id=459428,team_id=545 WHERE seq=0",
            "INSERT INTO core.match_events(season_id,match_id,seq,event_type) VALUES (1978,459428,0,'goal')",
            "INSERT INTO core.shots(season_id,match_id,shot_no,team_id) VALUES(1978,459404,1,5062)",
            "INSERT INTO core.match_h2h_meetings(season_id,match_id,seq) VALUES (1978,459428,0)",
            "INSERT INTO core.understat_match_stats(season_id,match_id,understat_match_key) VALUES (1978,459404,'foreign')",
            """INSERT INTO core.international_goals(match_id,position,side,own_goal,penalty)
                   VALUES (459428,1,'away',false,false)""",
            "INSERT INTO core.match_ties(match_id,tie_format,tie_key) VALUES (459404,'two_leg','other')",
            "INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (459428,'summary','opta')",
            "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','uefa','aa',459428)",
            """INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                   VALUES('team','vega','archive:allemagne:fortuna koln','Fortuna Köln',ARRAY[5062],'pending')""",
        ):
            with self.subTest(statement=statement), self.db.transaction(force_rollback=True):
                self.x(statement)
                before = self.snapshot()
                held = self.repair(at_most=2, plan_sha256=token)
                self.assertEqual((held["matches"], sum(held["held"].values())), (0, 1), held)
                self.assertEqual(held["status"], "plan_changed")
                self.assertEqual(self.snapshot(), before)

    def test_isolated_new_keys_cannot_create_an_unreviewed_sheet(self):
        self.x("DELETE FROM core.match_events")
        self.x("DELETE FROM core.matches")
        before = self.snapshot()
        for game in self.games:
            with self.subTest(key=game["key"]), self.db.transaction():
                self.x("SET LOCAL ROLE vega_collect")
                data = dict(matches=[dict(game, team2="Different team")], competitions=self.comps)
                out = archives._season(self.db, "1978/1979", data, archives.provider_of, {}, {}, write=True)
                self.assertEqual(out["counts"]["held"], 1)
                self.assertEqual(self.snapshot(), before)

    def test_stale_preview_and_partial_write_are_rejected(self):
        token = self.repair(dry_run=True)["plan_sha256"]
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=459404")
        before = self.snapshot()
        self.assertEqual(self.repair(at_most=2, plan_sha256=token)["status"], "plan_changed")
        token = self.repair(dry_run=True)["plan_sha256"]
        self.x("""CREATE FUNCTION pg_temp.skip_one() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN IF OLD.seq=1 THEN RETURN NULL; END IF; RETURN NEW; END $$""")
        self.x("""CREATE TRIGGER skip_one BEFORE UPDATE ON core.match_events
                  FOR EACH ROW EXECUTE FUNCTION pg_temp.skip_one()""")
        with self.assertRaises(RuntimeError):
            self.repair(at_most=2, plan_sha256=token)
        self.assertEqual(self.snapshot(), before)


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class FreshArchiveGroups(unittest.TestCase):
    """Run the season preview, approved write and public projections without any production IDs."""

    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute

    @staticmethod
    def pair():
        def result(key, title, day, host, visitor, score, rnd):
            return dict(key=key, competitionId=key.split(":")[1], competition=title, country="Allemagne",
                        date=day, dateNote=False, round=rnd, team1=host, team2=visitor, score=score,
                        notes=[], goals=None, source=dict(status=None, ft=score, et=None, p=None, neutral=False, nonmatch=None))

        one = result(SOURCE, "Allemagne · Division 2 · 2North", "1978-09-10", "Fortuna Koln",
                     "SC Viktoria 04 Koln", [2, 1], "")
        two = result(TARGET, "Bundesliga", "1978-09-09", "Fortuna Düsseldorf", "1. FC Köln", [1, 1], "5")
        one["goals"] = [dict(date=two["date"], player=player, team=team, minute=t, score=[i, 1],
                             match="Fortuna Düsseldorf vs. 1. FC Köln 1:1", sourceSeason="1978-1979",
                             sourceFile="bundesliga.csv.gz", sourceRow=14706+i, side=side)
                        for i, (player, team, t, side) in enumerate((
                            ("Pierre Littbarski", two["team2"], "62", None),
                            ("Klaus Allofs", two["team1"], "66", "home")))]
        return one, two

    @staticmethod
    def legs(year):
        from test_archive_cup_finals import LEGS
        out = []
        for _, sid, _, key, _, title, country, home, away, label, first, goals in LEGS:
            if year != sid:
                continue
            day, events, last = key.split(":")[2], [], 0
            for i, (player, minute, h, a) in enumerate(goals):
                events.append(dict(player=player, minute=minute, score=[h, a], match=label,
                                   team=home[1] if h > last else away[1], side="home" if h > last else "away",
                                   date=day, sourceSeason=f"{sid}-{sid+1}", sourceFile=key.split(":")[1]+".csv.gz",
                                   sourceRow=first+i))
                last = h
            out.append(dict(key=key, competitionId=key.rsplit(":", 2)[0], competition=title, country=country,
                            date=day, dateNote=False, round="", team1=home[1], team2=away[1], score=list(goals[-1][2:]),
                            notes=["tirs au but"] if "i.E." in label else [], goals=events, source=None))
        return out

    def load(self, sid, games, expected):
        label = f"{sid}/{sid+1}"
        comps = {m["competitionId"]: dict(id=m["competitionId"], name=m["competition"], country=m["country"])
                 for m in games}
        data = dict(competitions=list(comps.values()), matches=games)
        raw = json.dumps(data)
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            plan = archives._season(self.db, label, data, archives.provider_of, {}, {}, write=False)
            self.assertIsNone(plan["refused"])
            self.assertEqual(archives.apply_season(self.db, label, data, archives.provider_of, {}, plan, {}), expected)
        self.assertEqual(json.dumps(data), raw)

    def test_a_pair_is_imported_together_with_the_original_round_and_correct_scorers(self):
        games = self.pair()
        self.load(1978, games, "applied")
        self.assertEqual(self.x("""SELECT key,round,home_score,away_score,goal_count FROM api.archive_matches
                                  WHERE season_id=1978 ORDER BY position""").fetchall(),
                         [(SOURCE, None, 2, 1, 0), (TARGET, "5", 1, 1, 2)])
        self.assertEqual(self.x("""SELECT m.key,g.player,g.team,g.minute FROM api.archive_goals g
                                  JOIN api.archive_matches m USING(season_id,match_id)
                                  WHERE g.season_id=1978 ORDER BY g.seq""").fetchall(),
                         [(TARGET, "Pierre Littbarski", "1. FC Köln", "62"),
                          (TARGET, "Klaus Allofs", "Fortuna Düsseldorf", "66")])
        query = """SELECT m.xmin::text,e.xmin::text FROM core.matches m LEFT JOIN core.match_events e
                   ON e.season_id=m.season_id AND e.match_id=m.id WHERE m.season_id=1978 ORDER BY m.id,e.seq"""
        before = self.x(query).fetchall()
        self.load(1978, games[::-1], "partial")
        self.assertEqual(self.x(query).fetchall(), before)

    def test_only_a_complete_uncontested_pair_can_create_owners_rounds_or_goals(self):
        a, b = self.pair()
        moved = a | dict(key=SOURCE.rsplit(":", 1)[0]+":67")
        detached = a | dict(key="g:bundesliga:1978-09-09:40", date=b["date"],
                            team1=b["team1"], team2=b["team2"], source=None)
        for rows in ([a], [b], [a, b | dict(round="6")], [a, b | dict(goals=a["goals"])],
                     [moved, b], [detached], [a, b, detached], [a, a, b]):
            with self.subTest(keys=[r["key"] for r in rows]), self.db.transaction(force_rollback=True):
                self.load(1978, rows, "partial")
                self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 0)
                self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone()[0], 0)
                self.assertEqual(self.x("SELECT count(*) FROM core.rounds").fetchone()[0], 0)
        with self.db.transaction(force_rollback=True):
            self.x("""INSERT INTO ops.archive_removals(kind,id,season_id,archive_key,plan_sha256)
                      VALUES ('match',42,1978,%s,repeat('a',64))""", (TARGET,))
            self.load(1978, [a, b], "partial")
            self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 0)

    def test_shifted_and_reversed_rows_cannot_escape_by_using_the_club_display_name(self):
        a, b = self.pair()
        cup, = self.legs(2019)
        for year, games, changed in (
            (1978, [a, b], b | dict(key=TARGET.rsplit(":", 1)[0]+":306", team1="Düsseldorfer TuS Fortuna 1895")),
            (2019, [cup], cup | dict(key=cup["key"]+"1", team1="Real Valladolid CF",
                                      team2=cup["team1"], goals=None)),
        ):
            for others in (games, []):
                with self.subTest(year=year, copies=len(others)), self.db.transaction(force_rollback=True):
                    self.load(year, [changed, *others], "partial")
                    for table in ("matches", "rounds", "teams"):
                        self.assertEqual(self.x(f"SELECT count(*) FROM core.{table}").fetchone()[0], 0)

    def test_no_binding_does_not_make_an_alias_free_of_a_conflict(self):
        for year, games, key in (
            (1978, self.pair(), "archive:allemagne:fortuna dusseldorf"),
            (1971, self.legs(1971), "archive:allemagne:fc schalke 04"),
            (2019, self.legs(2019), "archive:espagne:marbella fc"),
        ):
            with self.subTest(year=year), self.db.transaction(force_rollback=True):
                self.x("""INSERT INTO ops.provider_link_conflicts(entity_type,provider,provider_key,entity_id,reason)
                          VALUES ('team','vega',%s,99999,'disputed')""", (key,))
                self.load(year, games, "partial")
                self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 0)
                self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone()[0], 0)

    def test_a_different_fixture_cannot_recreate_a_retired_club(self):
        cup, = self.legs(2019)
        other = cup | dict(key="g:esp-copa-del-rey:2019-12-17:1374", date="2019-12-17",
                           team2="Different opponent", score=[1, 0], notes=[], goals=None, round="1")
        for rows in ([other], [other, cup], [cup, other]):
            with self.subTest(rows=len(rows)), self.db.transaction(force_rollback=True):
                self.x("""INSERT INTO ops.identity_baseline_keys
                          VALUES ('team','vega','archive:espagne:marbella fc',4468,true,false,false)""")
                self.load(2019, rows, "partial")
                for table in ("matches", "teams", "rounds"):
                    self.assertEqual(self.x(f"SELECT count(*) FROM core.{table}").fetchone()[0], 0)

    def test_relocated_goals_never_return_as_a_second_fixture(self):
        a, b = self.pair()
        for year, shift, key in ((1978, 0, "40"), (1978, 520, "286"), (1979, 520, "300")):
            day = f"{year}-09-11"
            moved = b | dict(key=f"g:bundesliga:{day}:{key}", date=day, source=None,
                             goals=[g | dict(date=day, sourceRow=g["sourceRow"]+shift,
                                             sourceSeason=f"{year}-{year+1}") for g in a["goals"]])
            with self.subTest(year=year, shift=shift), self.db.transaction(force_rollback=True):
                self.load(year, ([a, b] if year == 1978 else []) + [moved], "partial")
                self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 0)
                self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone()[0], 0)

    def test_misfiled_result_headers_alone_cannot_reappear_under_a_different_season(self):
        a, b = self.pair()
        group = [m | dict(key=m["key"].replace("1978-79", "1979-80").replace("1978", "1979"),
                          competitionId=m["competitionId"].replace("1978-79", "1979-80").replace("1978", "1979"),
                          goals=None) for m in (a, b)]
        for rows in ([group[0]], [group[1]], group):
            with self.subTest(rows=len(rows)), self.db.transaction(force_rollback=True):
                self.load(1979, rows, "partial")
                self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 0)
                self.assertEqual(self.x("SELECT count(*) FROM core.rounds").fetchone()[0], 0)

    def test_same_scorer_same_minute_different_score_is_a_distinct_goal(self):
        _, template = self.pair()
        host, away = "1. FSV Mainz 05", "Bayern München"
        goal = dict(date="2016-12-02", player="Robert Lewandowski", team=away, minute="8", score=[1, 1],
                    match=f"{host} vs. {away} 1:3", sourceSeason="2016-2017", sourceFile="bundesliga.csv.gz",
                    sourceRow=49826, side="away")
        match = template | dict(key="g:bundesliga:2016-12-02:99", date=goal["date"], competitionId="g:bundesliga",
                                team1=host, team2=away, score=[1, 3], goals=[goal], source=None)
        self.load(2016, [match], "applied")
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events").fetchone()[0], 1)

    def test_detaching_a_cup_sheet_under_another_day_does_not_authorise_a_second_decision(self):
        cup, = self.legs(2019)
        moved = cup | dict(key="g:esp-copa-del-rey:2020-01-12:1777", date="2020-01-12",
                           goals=[g | dict(date="2020-01-12", sourceRow=1777+i)
                                  for i, g in enumerate(cup["goals"])])
        self.load(2019, [cup, moved], "partial")
        self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 0)

    def test_both_legs_are_required_and_a_printed_zero_is_not_the_shootout(self):
        second, first = self.legs(1971)
        for rows in ([second], [first], [second, first | dict(score=[3, 1])]):
            with self.subTest(keys=[m["key"] for m in rows]), self.db.transaction(force_rollback=True):
                self.load(1971, rows, "partial")
                self.assertEqual(self.x("SELECT count(*) FROM core.matches").fetchone()[0], 0)
        self.load(1971, [second, first], "applied")
        self.load(2019, self.legs(2019), "applied")
        query = """SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                          home_penalty_score,away_penalty_score,goal_count FROM api.archive_matches ORDER BY date"""
        expected = [(4, 1, None, None, None, None, None, None, 5), (5, 2, 5, 2, 5, 2, 6, 5, 7),
                    (1, 1, 1, 1, 1, 1, 1, 4, 2)]
        self.assertEqual(self.x(query).fetchall(), expected)
        self.load(1971, [first, second], "partial")
        self.load(2019, self.legs(2019), "partial")
        self.assertEqual(self.x(query).fetchall(), expected)


if __name__ == "__main__":
    unittest.main()
