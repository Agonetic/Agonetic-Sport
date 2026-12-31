"""Drive the historical builder and the bounded Austrian repair through their public entry points."""
from copy import deepcopy
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")
BOOK = json.loads((Path(__file__).parents[1] / "vega/sources/data/reviewed_archive_austria.json").read_bytes())
GERMAN = "engsoccerdata/germany2/2/2003"
ORIGIN = "r:" + GERMAN + ":37"
AUSTRIA = "g:aut-bundesliga"
MISSING = AUSTRIA + ":2003-09-13:881"
CLUBS = BOOK["clubs"]
LABEL = "2003/2004"


def files():
    """Match the published ordinal of the goal group and result, including unrelated prefixes."""
    results = [{"date": "", "score": {"ft": [0, 0]}} for _ in range(37)]
    results.append(dict(date="2003-09-12", team1="Wacker Burghausen", team2="Rot Weiss Ahlen", score={"ft": [0, 1]}))
    calendar = dict(id=GERMAN, name="Allemagne · Division 2 · 2", country="Allemagne", matches=results)
    prefix = [dict(date="2003-07-01", match=f"Club {i} vs. Another 1:0", team=f"Club {i}", score=[1, 0], minute="1")
              for i in range(848)]
    events = []
    for _, key, home, away, goals in BOOK["fixtures"]:
        a = sum(g[-1] for g in goals)
        score = [0, 0]
        for line, minute, player, side in goals:
            score[side] += 1
            events.append(dict(date=key.split(":")[2], match=f"{home} vs. {away} {len(goals)-a}:{a}",
                               team=(home, away)[side], minute=minute, player=player, score=list(score),
                               sourceSeason="2003-2004", sourceFile="aut-bundesliga.csv.gz", sourceRow=line))
    return (dict(season=LABEL, competitions=[calendar]),
            dict(season=LABEL, competitions=[dict(id="other", name="Other", country="Other", events=prefix),
                dict(id="aut-bundesliga", name="Bundesliga", country="Autriche", events=events)]))


def read_edition(results, goals):
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name, data in (("results", results), ("goals", goals)):
            path = Path(tmp) / (name + ".json.gz")
            path.write_bytes(gzip.compress(json.dumps(data).encode()))
            paths.append(path)
        return archives.edition(*paths)


class Edition(unittest.TestCase):
    def test_worker_manifest_covers_the_review_and_its_identity_checks(self):
        run = subprocess.run([sys.executable, "-c", "import json, vega.archives as a; print(json.dumps(a.code_manifest()))"],
                             check=True, capture_output=True, timeout=30, text=True)
        packaged = json.loads(run.stdout)
        required = {"vega/panna/archive_austria.py", "vega/sources/data/reviewed_archive_austria.json",
                    "vega/panna/archive_club_proof.py", "vega/panna/catalog.py"}
        self.assertEqual(required - packaged.keys(), set())

    def test_operator_rejects_unrelated_or_repeated_options_before_connection(self):
        for extra in (("--provider-key", "other"), ("--dry-run", "--dry-run")):
            result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-archive-austria", *extra],
                                    env=dict(os.environ, V2_DATABASE_URL=""), capture_output=True, timeout=30, text=True)
            self.assertEqual((result.returncode, result.stdout.strip()), (1, '{"status": "invalid_scope"}'))

    def test_one_foreign_partial_match_cannot_take_a_country_or_the_scorer(self):
        data = read_edition(*files())
        matches = {r["key"]: r for r in data["matches"]}
        self.assertFalse(matches[ORIGIN]["goals"])
        self.assertEqual(matches[MISSING]["goals"][0]["player"], "Alexander Hauser")
        self.assertEqual(matches[MISSING]["goals"][0]["minute"], "44")
        self.assertEqual(len([r for r in data["competitions"] if r["id"] == AUSTRIA]), 1)
        self.assertEqual([(m["key"], m["competitionId"], m["country"], len(m["goals"])) for m in data["matches"]
                          if m["key"].startswith(AUSTRIA + ":")],
                         sorted(((key, AUSTRIA, "Autriche", len(goals)) for _, key, _, _, goals in BOOK["fixtures"]),
                                key=lambda v: (-int(v[0].split(":")[2].replace("-", "")), v[0])))

    def test_unreviewed_country_vote_edited_events_and_renumbering_are_refused(self):
        for drift in ("country", "scorer", "order", "partial", "new season", "source", "German"):
            with self.subTest(drift=drift):
                results, goals = files()
                at = goals["competitions"][-1]
                if drift == "country":
                    at["country"] = "Other"
                if drift == "scorer":
                    at["events"][0]["player"] = "Other"
                if drift == "order":
                    goals["competitions"][0]["events"].pop()
                if drift == "partial":
                    at["events"] = [e for e in at["events"] if e["sourceRow"] == 4373]
                if drift == "new season":
                    results["season"] = goals["season"] = "2028/2029"
                if drift == "source":
                    at["events"][1]["sourceRow"] = 4373
                if drift == "German":
                    results["competitions"][0]["matches"][-1]["team1"] = "Other Wacker Burghausen"
                with self.assertRaises(archives.ArchiveError):
                    read_edition(results, goals)


def seed(conn):
    x = conn.execute
    Store(conn).season(LABEL)
    teams = {10299: "Wacker Burghausen", 9867: "Rot Weiss Ahlen"}
    bindings = [("competition", "archive:engsoccerdata/germany2/2", 217),
                ("competition", "archive:g:aut-bundesliga", 225)]
    for name, (old, new, actual) in CLUBS.items():
        teams[old], teams[new] = name, actual
        bindings.append(("team", "archive:autriche:" + archives.normalize(name), new))
    for ident, name in teams.items():
        x("INSERT INTO core.teams(id,name) VALUES(%s,%s)", (ident, name))
        if ident in (10299, 9867) or 10460 <= ident <= 10469:
            bindings.append(("team", "archive:allemagne:" + archives.normalize(name), ident))
    x("""INSERT INTO core.competitions(id,name) VALUES(217,'Allemagne · Division 2 · 2'),(225,'Bundesliga'),(183,'Première division')""")
    for kind, key, ident in bindings:
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES(%s,'vega',%s,%s)""",
          (kind, key, ident))
        x("""INSERT INTO ops.identity_baseline_keys(entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
             VALUES(%s,'vega',%s,%s,true,false,false)""", (kind, key, ident))
    x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,archive_key,archive_country,archive_name,archive_position)
         VALUES(3150,217,2003,'2003/2004',%s,'Allemagne','Allemagne · Division 2 · 2',0),
               (3177,183,2003,'2003/2004','g:cze-1-fotbalova-liga','Tchéquie','Première division',27)""", (GERMAN,))
    matches, goals = [], []
    for i, (mid, key, home, away, rows) in enumerate(BOOK["fixtures"]):
        day = key.split(":")[2]
        position = 7000 - i if i < 31 else 6000 - i
        if key.endswith(":879") or key.endswith(":880"):
            position = 6412 + int(key.endswith(":880"))
        if mid is None:
            mid, key, day, home, away, h, a, position = 594496, ORIGIN, "2003-09-12", teams[10299], teams[9867], 10299, 9867, 6543
        else:
            h, a = CLUBS[home][0], CLUBS[away][0]
        score = [0, 0]
        for seq, (_, minute, player, side) in enumerate(rows):
            score[side] += 1
            goals.append((mid, seq, (h, a)[side], minute, int(minute), player, *score))
        matches.append((mid, key, day, home, away, h, a, *score, position))
    with conn.cursor() as c:
        c.executemany("""INSERT INTO core.matches(id,archive_key,match_date,home_team_name,away_team_name,home_team_id,
                     away_team_id,home_score,away_score,archive_position,season_id,competition_season_id,source,status)
                     VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,2003,3150,'engsoccerdata','finished')""", matches)
        c.executemany("""INSERT INTO core.match_events(match_id,seq,team_id,source_minute,minute,player_name,score_home,score_away,
                     season_id,event_type) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,2003,'goal')""", goals)
    x("""INSERT INTO core.matches(id,archive_key,match_date,archive_position,season_id,competition_season_id,source,status)
         SELECT 594367+i,'g:cze-1-fotbalova-liga:2003-09-13:'||(3581+i),'2003-09-13',6414+i,2003,3177,'worldclub','finished'
         FROM generate_series(0,5) i""")


@unittest.skipUnless(DSN, "local archive test database required")
class FreshImport(unittest.TestCase):
    def test_new_installation_replays_its_own_ids_and_rejects_a_retired_key(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            self.fail("disposable database required")
        db = fresh(DSN)
        self.addCleanup(db.close)
        data = read_edition(*files())
        data["competitions"] = [c for c in data["competitions"] if c["id"] in (GERMAN, AUSTRIA)]
        data["matches"] = [m for m in data["matches"] if m["key"] == ORIGIN or m["key"].startswith(AUSTRIA + ":")]
        with db.transaction():
            db.execute("SET LOCAL ROLE vega_collect")
            for drift in ("duplicate edition", "order", "unverified owner"):
                with self.subTest(drift=drift), db.transaction(force_rollback=True):
                    changed = deepcopy(data)
                    if drift == "duplicate edition":
                        changed["competitions"].append(dict(id=AUSTRIA, country="Allemagne", name="Other"))
                    elif drift == "order":
                        changed["matches"].reverse()
                    else:
                        team = archives.Loader(db).team("Schwarz-Weiß Bregenz", "Autriche")
                        db.execute("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND entity_id=%s", (team,))
                    outcome = archives._season(db, LABEL, changed, archives.provider_of, {}, {}, write=True)
                    self.assertTrue(outcome["refused"])
                    self.assertEqual(db.execute("SELECT count(*) FROM core.matches").fetchone(), (0,))
            for step in (1, 2):
                result = archives._season(db, LABEL, data, archives.provider_of, {}, {}, write=True)
                self.assertFalse(result["refused"], (step, result["refused"]))
                self.assertEqual(len(result["matches"]), 164 if step == 1 else 0)
            self.assertEqual(db.execute("SELECT count(*) FROM core.match_events WHERE season_id=2003").fetchone(), (481,))
            db.execute("UPDATE core.provider_ids SET is_current=false WHERE provider_key='archive:autriche:schwarz wei bregenz'")
            result = archives._season(db, LABEL, data, archives.provider_of, {}, {}, write=True)
            self.assertTrue(result["refused"])


@unittest.skipUnless(DSN, "local archive test database required")
class Repair(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local disposable database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        with self.db.transaction():
            seed(self.db)

    def command(self, *args, status="ok"):
        options = "-c%20role%3Dvega_collect" + ("%20-c%20default_transaction_read_only%3Don" if "--dry-run" in args else "")
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=" + options)
        done = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-archive-austria", *args],
                              env=env, capture_output=True, timeout=40, text=True)
        self.assertNotIn(DSN, done.stdout + done.stderr)
        self.assertEqual(done.returncode, int(status != "ok"), done.stderr[-260:])
        result = json.loads(done.stdout)
        self.assertEqual(result["status"], status, result)
        return result

    def snapshot(self):
        return [self.x("SELECT count(*),bit_xor(hashtextextended(xmin::text||to_jsonb(r)::text,0)) FROM " + t + " r").fetchone()
                for t in ("core.matches", "core.match_events", "core.competition_seasons", "core.provider_ids",
                          "core.competitions", "core.teams", "ops.resource_versions")]

    def test_preview_application_and_second_pass_preserve_every_other_fact(self):
        before = self.snapshot()
        preview = self.command("--dry-run")
        self.assertEqual((preview["matches"], preview["goals"], preview["held"]), (170, 481, {}))
        self.assertEqual(len(preview["targets_sha256"]), 64)
        token = preview["plan_sha256"]
        self.command("--at-most", "169", "--plan-sha256", token, status="plan_changed")
        self.command("--at-most", "170", "--plan-sha256", "0"*64, status="plan_changed")
        self.assertEqual(before, self.snapshot())
        self.x("CREATE TEMP TABLE saved AS TABLE core.match_events")
        result = self.command("--at-most", "170", "--plan-sha256", token)
        self.assertEqual(result, preview | {"dry_run": False, "updated": 170})
        after = self.snapshot()
        self.assertEqual(before[3:6], after[3:6])
        self.assertEqual((after[0][0], after[1][0], after[2][0]), (170, 481, 3))
        self.assertEqual(self.x("SELECT resource_kind,resource_id FROM ops.resource_versions").fetchall(), [("archive_season", 2003)])
        mid = self.x("SELECT id FROM core.matches WHERE archive_key=%s", (MISSING,)).fetchone()[0]
        self.assertEqual(self.x("SELECT count(*) FROM core.match_events WHERE match_id=594496").fetchone()[0], 0)
        self.assertEqual(self.x("SELECT player_name,minute,team_id FROM core.match_events WHERE match_id=%s", (mid,)).fetchone(),
                         ("Alexander Hauser", 44, 9575))
        self.x("UPDATE saved SET match_id=%s,team_id=9575 WHERE match_id=594496", (mid,))
        for old, new, _ in CLUBS.values():
            self.x("UPDATE saved SET team_id=%s WHERE team_id=%s", (new, old))
        for a,b in (("saved","core.match_events"),("core.match_events","saved")):
            self.assertEqual(self.x(f"SELECT * FROM {a} EXCEPT ALL SELECT * FROM {b}").fetchall(), [])
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            self.assertEqual(self.x("""SELECT count(*) FROM api.archive_matches WHERE season_id=2003
                    AND competition_id='g:aut-bundesliga' AND country='Autriche'""").fetchone(), (163,))
            self.assertEqual(self.x("SELECT team,minute FROM api.archive_goals WHERE match_id=%s", (mid,)).fetchone(),
                             ("Schwarz-Weiß Bregenz","44"))
        repeat = self.command("--dry-run")
        self.assertEqual((repeat["matches"], repeat["known"], repeat["held"]), (0, 164, {}))
        self.command("--at-most", "170", "--plan-sha256", repeat["plan_sha256"])
        self.assertEqual(after, self.snapshot())
        with self.db.transaction(force_rollback=True):
            self.x("UPDATE core.matches SET archive_position=NULL WHERE id=594366")
            self.x("SET LOCAL ROLE vega_collect")
            from vega.panna.archive_austria import repair
            report = repair(self.db, at_most=170, plan_sha256=repeat["plan_sha256"])
            self.assertEqual((report["status"], report["updated"]), ("plan_changed", 0))
            self.assertTrue(report["held"])

    def test_competing_claims_incomplete_goals_and_missing_or_reserved_keys_hold_the_entire_unit(self):
        probes = [
            "UPDATE core.provider_ids SET is_current=false WHERE entity_id=9575",
            "UPDATE core.provider_ids SET is_current=false WHERE entity_type='competition' AND entity_id=225",
            "UPDATE ops.identity_baseline_keys SET withheld=true WHERE entity_id=9575",
            "UPDATE core.match_events SET minute=43 WHERE match_id=594496",
            "DELETE FROM core.match_events WHERE match_id=595441 AND seq=0",
            "UPDATE core.matches SET source='opta' WHERE id=595441",
            "UPDATE core.matches SET home_team_name='Different' WHERE id=595441",
            "UPDATE core.matches SET archive_position=6420 WHERE id=594367",
            "UPDATE core.matches SET home_team_id=10460 WHERE id=594367",
            "INSERT INTO ops.archive_removals(kind,id,season_id,archive_key) VALUES('match',88888,2003,'" + MISSING + "')",
            "INSERT INTO core.matches(competition_season_id,season_id,home_team_id,away_team_id,status,source,match_date)"
            " VALUES(3150,2003,9169,9575,'finished','worldclub','2003-09-13')",
            "INSERT INTO core.matches(competition_season_id,season_id,home_team_name,away_team_name,status,source,match_date)"
            " VALUES(3150,2003,'Schwarz-Weiß Bregenz','VfB Admira Wacker Mödling','finished','worldclub','2003-09-13')",
            "INSERT INTO core.match_events(match_id,season_id,event_type,seq) VALUES(595441,2003,'goal',8)",
        ]
        for sql in probes:
            with self.subTest(sql=sql), self.db.transaction(force_rollback=True):
                self.x(sql)
                self.x("SET LOCAL ROLE vega_collect")
                from vega.panna.archive_austria import repair
                snapshot = self.snapshot()
                report = repair(self.db, at_most=170, plan_sha256="0"*64)
                self.assertEqual((report["matches"], report["known"]), (0,0))
                self.assertTrue(report["held"])
                self.assertEqual(snapshot, self.snapshot())

    def test_partial_or_divergent_reimport_never_restores_the_wrong_team(self):
        approved = self.command("--dry-run")
        self.command("--at-most", "170", "--plan-sha256", approved["plan_sha256"])
        data = read_edition(*files())
        before = self.snapshot()
        for defect in ("missing", "foreign", "scorer", "renumbered", "duplicate edition", "order"):
            with self.subTest(defect=defect), self.db.transaction(force_rollback=True):
                candidate = deepcopy(data)
                wanted = next(m for m in candidate["matches"] if m["key"] == MISSING)
                if defect == "missing":
                    candidate["matches"].remove(wanted)
                if defect == "foreign":
                    wanted["country"], wanted["team1"] = "Allemagne", "Unverified"
                if defect == "scorer":
                    wanted["goals"][0]["player"] = "Changed"
                if defect == "renumbered":
                    wanted["key"] += "0"
                if defect == "duplicate edition":
                    candidate["competitions"].append(dict(id=AUSTRIA, country="Allemagne", name="Other"))
                if defect == "order":
                    candidate["matches"].remove(wanted)
                    candidate["matches"].insert(0, wanted)
                outcome = archives._season(self.db, LABEL, candidate, archives.provider_of, {}, {}, write=True)
                self.assertTrue(outcome["refused"])
                self.assertEqual(before, self.snapshot())
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
