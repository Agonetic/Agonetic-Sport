"""Archive corrections after the Astra and Fable reviews (VI-27), written before the code: FAILURE_MODES.md §22.

The builders, edition.mjs, the loader, the plan and the apply run for real on a disposable local PostgreSQL
(VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN, database vega_v2_archive_corrections_test). The archive API checks run
the real read API handler under the vega_read role.
"""

import contextlib
import copy
import csv
import gzip
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlparse
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from vega import archives  # noqa: E402
from archive_fixtures import GOALS, PREMIER_LEAGUE, make_sources  # noqa: E402
from template_base import fresh  # noqa: E402

try:
    import psycopg
except ImportError:
    psycopg = None
DSN = os.environ.get("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")
NODE = shutil.which("node")
SEASON = "2015/2016"
ARSENAL = "r:2015-16/en.1:0"


def goal_rows(changes):
    """GOALS with some rows replaced ({index: row or None to drop})."""
    rows = list(GOALS)
    for index, row in sorted(changes.items(), reverse=True):
        if row is None:
            del rows[index]
        else:
            rows[index] = row
    return {"eng-premier-league": rows}


def champs_zip(path, rows, name="europe-champions-league-master/2008-09/champs.csv"):
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(["Round", "Date", "Team 1", "FT", "HT", "Team 2"])
    writer.writerows(rows)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(name, text.getvalue())
    return path


def plain_zip(path, name, rows):
    text = io.StringIO()
    writer = csv.writer(text)
    writer.writerow(["Round", "Date", "Team 1", "FT", "HT", "Team 2"])
    writer.writerows(rows)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(name, text.getvalue())
    return path


class QuarantineListTest(unittest.TestCase):
    """22m: the reviewed quarantine is exact: keys, source file and its SHA-256, and the reason."""

    def test_the_reviewed_records(self):
        q = archives.QUARANTINE
        concacaf = sorted(k for k, v in q.items() if v["reason"] == "wrong_competition_edition")
        self.assertEqual(len(concacaf), 33)
        self.assertEqual((concacaf[0], concacaf[-1]), ("g:champions-league:2008-09-17:1783", "g:champions-league:2009-04-23:1815"))
        # The pinned goals manifest's hash of the CSV, and the one the reviewed evidence cites.
        self.assertTrue(all(q[k]["file"] == "worldclub/goals/champions-league.csv" and q[k]["sha256"].startswith("944c94ab")
                            and q[k]["evidence_sha256"].startswith("af15101e") for k in concacaf))
        self.assertEqual(q["g:fra-coupe-de-france:2021-12-17:2247"]["reason"], "abandoned_status_unrepresented")
        self.assertEqual(q["g:fra-coupe-de-france:2021-12-17:2247"]["production_id"], 732633)
        self.assertEqual(q["g:eng-league-cup:1990-10-10:389"]["production_id"], 516140)
        self.assertEqual(len(q), 35)


@unittest.skipUnless(NODE, "requires node")
class FreshImportTest(unittest.TestCase):
    def test_an_edition_added_during_preflight_cannot_reach_the_writer(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work)
            snapshot = source / "openfootball/football-json-test.zip"
            snapshot.parent.mkdir()
            rows = json.dumps(PREMIER_LEAGUE)
            with zipfile.ZipFile(snapshot, "w") as archive:
                archive.writestr("football.json-test/2015-16/en.1.json", rows)

            checked = []

            def execute(sql, params=()):
                cursor = MagicMock()
                if "core.source_revisions" in sql:
                    cursor.fetchall.return_value = [("results",)]
                else:
                    self.assertIn("core.matches", sql)
                    checked.append(params[0])
                    cursor.fetchone.return_value = (1,) if params[0] == 2016 else None
                    if len(checked) == 1:
                        with zipfile.ZipFile(snapshot, "a") as archive:
                            archive.writestr("football.json-test/2016-17/en.1.json",
                                             rows.replace("2015/16", "2016/17").replace("2015-", "2016-"))
                return cursor

            db = MagicMock()
            db.execute.side_effect = execute
            done = dict(refused=None, wrote=False, selected=1, counts={"held": 0})
            with patch.object(archives, "_season", return_value=done) as writer:
                archives.fresh(db, source)
                self.assertEqual(checked, [2015])
                written = [(c.args[1], c.kwargs["write"]) for c in writer.call_args_list]
                self.assertEqual(written, [(SEASON, True)])
                with self.assertRaisesRegex(archives.ArchiveError, "2016/2017"):
                    archives.fresh(db, source)
                self.assertEqual(checked, [2015, 2015, 2016])
                writer.assert_called_once()


@unittest.skipUnless(DSN and psycopg and NODE, "requires a disposable local archive corrections DB (VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN), psycopg and node")
class CorrectionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_archive_corrections_test":
            raise RuntimeError("dedicated local archive corrections DB required")
        cls.db = fresh(DSN)

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA IF EXISTS api,ops,agg,core CASCADE")
        cls.db.close()

    def setUp(self):
        self.x = self.db.execute
        self.x("RESET ROLE")
        self.x("""TRUNCATE core.matches, core.rounds, core.competition_seasons, core.competitions, core.provider_ids, core.teams,
                  core.source_revisions, ops.resource_versions, ops.parse_failures, ops.archive_plans RESTART IDENTITY CASCADE""")
        if self.x("SELECT to_regclass('ops.archive_removals')").fetchone()[0]:
            self.x("TRUNCATE ops.archive_removals")  # identities restart: an old tombstone would refuse a new row (§24)
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        self.n = 0

    def sources(self, goals=None):
        self.n += 1
        return make_sources(self.work / f"s{self.n}", goals)

    def state(self):
        return self.x("""SELECT m.archive_key, m.id, m.status::text, m.home_score, m.away_score, m.home_team_id, m.away_team_id,
                                m.home_team_name, m.away_team_name, m.revision, m.updated_at, m.archive_position, m.xmin::text
                         FROM core.matches m WHERE m.archive_key IS NOT NULL ORDER BY 1""").fetchall()

    def events(self):
        return self.x("""SELECT m.archive_key, e.event_type::text, e.seq, e.team_id, e.minute, e.player_name, e.player_id, e.xmin::text
                         FROM core.match_events e JOIN core.matches m ON m.id = e.match_id ORDER BY 1, 3""").fetchall()

    def published(self):
        """What a reader is shown: the source revisions and every archive season version."""
        return (self.x("SELECT * FROM core.source_revisions ORDER BY source").fetchall(),
                self.x("SELECT resource_kind, resource_id, version, updated_at FROM ops.resource_versions ORDER BY 1, 2").fetchall())

    def api(self, season=SEASON):
        """(status, etag, meta.version) of the real /api/read/archive under vega_read."""
        js = """import {createReader} from './src/db.mjs';import {createHandler} from './src/handler.mjs';
const [dsn,season]=process.argv.slice(1);const r=createReader(dsn,{role:'vega_read'});const h=createHandler({read:r.read});
const res=await h(new Request('https://local/api/read/archive?season='+encodeURIComponent(season)));
const body=await res.json();console.log(JSON.stringify({status:res.status,etag:res.headers.get('etag'),version:body?.meta?.version}));await r.end();"""
        done = subprocess.run([NODE, "--input-type=module", "-e", js, DSN, season], cwd=ROOT / "api", capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout.strip().splitlines()[-1])
        return out["status"], out["etag"], out["version"]

    def fresh(self, source, seasons=(SEASON,)):
        return archives.run(self.db, source, set(seasons))

    def entries(self, plan, season=SEASON):
        return {m["key"]: m for m in plan["seasons"][season]["matches"]}

    def period_file(self, ft):
        body = copy.deepcopy(PREMIER_LEAGUE)
        parts = body["matches"][2]["score"]
        if ft is None:
            parts.pop("ft")
        else:
            parts["ft"] = ft
        with patch("archive_fixtures.PREMIER_LEAGUE", body):
            return self.sources()

    def test_explicit_regulation_and_extra_time_survive_import_and_incomplete_replays(self):
        key = "r:2015-16/en.1:2"
        def result():
            return self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                                    home_penalty_score,away_penalty_score FROM core.matches WHERE archive_key=%s""", (key,)).fetchone()
        self.fresh(self.period_file([0, 0]))
        self.assertEqual(result(), (2, 2, 0, 0, 2, 2, 4, 3))
        before = self.state()
        for ft in (None, [0, 0], [1, 1]):
            source = self.period_file(ft)
            plan = archives.plan(self.db, source, {SEASON})
            if ft == [1, 1]:
                self.assertEqual(self.entries(plan)[key]["held"], "phase_change")
            else:
                self.assertNotIn(key, self.entries(plan))
            archives.apply(self.db, source, plan, {SEASON})
            self.assertEqual(result(), (2, 2, 0, 0, 2, 2, 4, 3))
            self.assertEqual(self.state(), before)

    def test_missing_and_inconsistent_earlier_scores_are_not_copied_from_the_final(self):
        self.fresh(self.period_file(None))
        self.assertFalse(self.x("SELECT 1 FROM core.matches WHERE home_score_90 IS NOT NULL OR away_score_90 IS NOT NULL").fetchone())
        self.fresh(self.period_file([3, 3]))
        self.assertFalse(self.x("SELECT 1 FROM core.matches WHERE home_score_90 IS NOT NULL OR away_score_90 IS NOT NULL").fetchone())
        self.fresh(self.period_file([1, 1]))
        self.assertEqual(self.x("""SELECT home_score_90,away_score_90 FROM core.matches
                                   WHERE home_score_90 IS NOT NULL OR away_score_90 IS NOT NULL""").fetchall(), [(1, 1)])

    # -- events and goals --
    def test_22g_a_goal_team_the_candidate_would_clear_holds_the_match(self):
        self.fresh(self.sources())
        before, events = self.state(), self.events()
        self.assertTrue(all(e[3] for e in events))  # every stored goal names its team
        # The two West Ham goals now name a team neither side matches.
        nobody = goal_rows({0: GOALS[0][:4] + ("Nobody Town",) + GOALS[0][5:], 1: GOALS[1][:4] + ("Nobody Town",) + GOALS[1][5:]})
        source = self.sources(nobody)
        plan = archives.plan(self.db, source, {SEASON})
        entry = self.entries(plan)[ARSENAL]
        self.assertEqual((entry["class"], entry["held"]), ("held", "team_cleared"))
        report = archives.apply(self.db, source, plan, {SEASON})
        self.assertEqual(report["seasons"][SEASON], "partial")
        self.assertEqual((self.state(), self.events()), (before, events))

    def test_22h_a_corrected_scorer_keeps_the_card(self):
        self.fresh(self.sources())
        match = self.x("SELECT id, home_team_id FROM core.matches WHERE archive_key = %s", (ARSENAL,)).fetchone()
        self.x("INSERT INTO core.match_events(season_id, match_id, seq, event_type, team_id, minute) VALUES (2015, %s, 100, 'yellow_card', %s, 88)", match)
        amended = goal_rows({0: GOALS[0][:3] + ("Cheikhou Kouyaté amended",) + GOALS[0][4:]})
        source = self.sources(amended)
        plan = archives.plan(self.db, source, {SEASON})
        entry = self.entries(plan)[ARSENAL]
        self.assertEqual(entry["class"], "goals")
        self.assertEqual([e[:2] for e in entry["before"]["events"] if e[0] != "goal"], [["yellow_card", "100"]])  # every stored event, bound
        self.assertEqual(archives.apply(self.db, source, plan, {SEASON})["seasons"][SEASON], "applied")
        rows = [e for e in self.events() if e[0] == ARSENAL]
        self.assertEqual([(e[1], e[5]) for e in rows], [("goal", "Cheikhou Kouyaté amended"), ("goal", "Mauro Zárate"), ("yellow_card", None)])

    def test_22i_a_missing_goals_family_refuses_the_run(self):
        self.fresh(self.sources())
        before, published = self.state(), self.published()
        source = self.sources()
        shutil.rmtree(source / "worldclub")
        with self.assertRaises(archives.ArchiveError) as caught:
            archives.plan(self.db, source, {SEASON})
        self.assertIn("goals", str(caught.exception))
        with self.assertRaises(archives.ArchiveError):
            archives.run(self.db, source, {SEASON})
        broken = self.sources()
        (broken / "worldclub/goals/eng-premier-league.csv.gz").unlink()
        with self.assertRaises(archives.ArchiveError):
            archives.plan(self.db, broken, {SEASON})
        self.assertEqual((self.state(), self.published()), (before, published))

    def test_22j_fewer_goals_hold_the_match(self):
        self.fresh(self.sources())
        before, events = self.state(), self.events()
        source = self.sources(goal_rows({1: None}))  # Zárate's goal gone from the file
        plan = archives.plan(self.db, source, {SEASON})
        self.assertEqual(self.entries(plan)[ARSENAL]["held"], "goals_lost")
        archives.apply(self.db, source, plan, {SEASON})
        self.assertEqual((self.state(), self.events()), (before, events))

    # -- the appearance-ordinal feed --
    def ordinal_sources(self, champs_rows, england_rows=()):
        source = self.sources()
        folder = source / "openfootball"
        champs_zip(folder / "footballcsv-europe-test.zip", champs_rows)
        plain_zip(folder / "footballcsv-england-test.zip", "england-master/1990-91/eng.1.csv", england_rows)
        plain_zip(folder / "footballcsv-deutschland-test.zip", "deutschland-master/1990-91/de.1.csv", [])
        plain_zip(folder / "footballcsv-soccerdata-test.zip", "soccerdata-master/1990-91/eng.2.csv", [])
        return source

    def return_leg_source(self, *, home="Dinamo Zagreb › CRO (4)", day=27, total="2-2", supplied="1-2"):
        source = self.ordinal_sources([])
        text = io.StringIO()
        writer = csv.writer(text)
        writer.writerow(["Stage", "Round", "Group", "Date", "Team 1", "FT", "HT", "Team 2", "∑FT", "ET", "P", "Comments"])
        for i in range(52):
            first = home.replace("(4)", f"({i + 1})") if i < 3 else f"Home {i} › ENG (1)"
            second = "Newcastle United FC › ENG (1)" if i == 2 else f"Away {i} › CRO (1)"
            writer.writerow(["Qualifying", "Leg 1", "", "(Wed) 23 Jul 1997 (W29)", first,
                             "1-0", "0-0", second, "", "", "", ""])
        writer.writerow(["Qualifying", "Qual. Round 2 | Leg 2", "", f"(Wed) {day} Aug 1997 (W34)", home,
                         supplied + " (*)", "0-0", "Newcastle United FC › ENG (2)", "2-4 (agg.)",
                         total + " (a.e.t.)", "", ""])
        with zipfile.ZipFile(source / "openfootball/footballcsv-europe-test.zip", "w") as archive:
            archive.writestr("europe-champions-league-master/1997-98/champs.csv", text.getvalue())
        return source

    def test_return_leg_replays_use_the_reviewed_split_only_on_the_original_sheet(self):
        key, season = "r:europe/1997-98/champs:52", "1997/1998"
        def result():
            return self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et
                             FROM core.matches WHERE archive_key=%s""", (key,)).fetchone()
        for change in ({"day": 20}, {"home": "Another team › CRO (4)"}, {"total": "3-2"}, {"supplied": "0-0"}, {}):
            with self.subTest(change=change):
                self.x("TRUNCATE core.matches, core.rounds, core.competition_seasons, core.source_revisions RESTART IDENTITY CASCADE")
                source = self.return_leg_source(**change)
                self.fresh(source, (season,))
                score = (3, 2) if "total" in change else (2, 2)
                self.assertEqual(result(), (*score, *((None, None) if change else (2, 1)), *score))
                snapshot = self.state(), self.events(), self.published()
                self.fresh(source, (season,))
                self.assertEqual((self.state(), self.events(), self.published()), snapshot)

    def test_an_archive_row_number_cannot_transfer_a_regulation_score_to_another_fixture(self):
        key, season = "r:europe/1997-98/champs:52", "1997/1998"
        self.fresh(self.return_leg_source(), (season,))
        def result():
            return self.x("SELECT to_jsonb(m) FROM core.matches m WHERE archive_key=%s", (key,)).fetchone()
        before = result()
        self.assertEqual(before[0]["home_score_90"], 2)
        for change in (dict(day=20), dict(home="Another team › CRO (4)"), dict(home="Another team › CRO (4)", day=20)):
            with self.subTest(change=change):
                source = self.return_leg_source(**change, supplied="0-0")
                plan = archives.plan(self.db, source, {season})
                archives.apply(self.db, source, plan, {season})
                self.assertEqual(result(), before)
                self.assertEqual(self.entries(plan, season)[key]["class"], "held")

    def test_a_public_record_also_requires_an_unchanged_goal_sheet(self):
        key = "g:aut-bundesliga:2023-06-05:1118"
        home, away = "Wolfsberger AC", "Austria Lustenau"
        def sheet(clocks):
            return dict(key=key, competitionId="g:aut-bundesliga", competition="Bundesliga",
                        country="Autriche", date="2023-06-05", round="", team1=home, team2=away,
                        score=[1, 2], notes=["après prolongation"], source=None,
                        goals=[dict(minute=t, score=s, side=side, player="Player")
                               for t, s, side in zip(clocks, ([1, 0], [1, 1], [1, 2]), ("home", "away", "away"))])
        original = sheet(("85", "90+6", "105"))
        with self.db.transaction():
            data = dict(matches=[original], competitions=[dict(id="g:aut-bundesliga", name="Bundesliga", country="Autriche")])
            self.assertFalse(archives._season(self.db, "2022/2023", data, archives.provider_of, {}, {}, write=True)["refused"])
        mid, h, a = self.x("""UPDATE core.matches SET archive_position=4 WHERE archive_key=%s
                             RETURNING id, home_score_90,away_score_90""", (key,)).fetchone()
        self.assertEqual((h, a), (1, 1))
        self.x("UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL WHERE id=%s", (mid,))
        preview = self.regulation_command("--dry-run")
        self.assertEqual(preview["matches"], 1)
        with self.subTest("clocks in storage"):
            self.assertEqual(self.x("""UPDATE core.match_events SET minute=minute+10, source_minute='95'
                                       WHERE season_id=2022 AND match_id=%s AND minute=85""", (mid,)).rowcount, 1)
            self.regulation_command("--plan-sha256", preview["plan_sha256"], "--at-most", "1", status="plan_changed")
        for change in (dict(scoreDisagreement=True), dict(minute="95"), dict(side="away")):
            with self.subTest(change=change):
                changed = sheet(("85", "90+6", "105"))
                changed["goals"][0].update(change)
                self.assertIsNone(archives.match_row(changed)["home_score_90"])

    def test_a_reviewed_goal_sequence_must_still_match_in_file_and_in_storage(self):
        key = "g:dfb-pokal:2024-08-16:74"
        def sheet(last_equaliser):
            rows = [("2024-2025", "2024-08-10", f"A{i} vs. B{i} 1:0", f"Scorer {i}", f"A{i}", "50", "1", "0")
                    for i in range(74)]
            for minute, home, away, team in (("11", 1, 0, "Hallescher FC"), ("48", 1, 1, "FC St. Pauli"),
                                             ("62", 2, 1, "Hallescher FC"), (last_equaliser, 2, 2, "FC St. Pauli"),
                                             ("110", 2, 3, "FC St. Pauli")):
                rows.append(("2024-2025", "2024-08-16", "Hallescher FC vs. FC St. Pauli 2:3 n.V.",
                             "Player", team, minute, str(home), str(away)))
            return self.sources({"dfb-pokal": rows})
        for equaliser, expected in (("94", (None, None)), ("90+4", (2, 2))):
            with self.subTest(equaliser=equaliser):
                self.fresh(sheet(equaliser), ("2024/2025",))
                row = self.x("""SELECT id,home_score_90,away_score_90,home_score_et,away_score_et
                                FROM core.matches WHERE archive_key=%s""", (key,)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row[1:], (*expected, 2, 3))
                if equaliser == "90+4":
                    with self.subTest("later reimport"), self.db.transaction(force_rollback=True):
                        changed = sheet("94")
                        saved = self.state(), self.events()
                        plan = archives.plan(self.db, changed, {"2024/2025"})
                        archives.apply(self.db, changed, plan, {"2024/2025"})
                        self.assertEqual(self.entries(plan, "2024/2025")[key]["class"], "held")
                        self.assertEqual((self.state(), self.events()), saved)
                self.x("UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL WHERE id=%s", (row[0],))
                report = self.regulation_command("--dry-run")
                self.assertEqual(report["matches"], int(equaliser == "90+4"))
                if equaliser == "90+4":
                    self.assertEqual(self.x("""UPDATE core.match_events SET period='extra_time' WHERE season_id=2024
                                              AND match_id=%s AND source_minute='90+4'""", (row[0],)).rowcount, 1)
                    self.regulation_command("--plan-sha256", report["plan_sha256"], "--at-most", "1",
                                            status="plan_changed")
                    self.assertEqual(self.regulation_command("--dry-run")["matches"], 0)
            self.x("TRUNCATE core.matches, core.rounds, core.competition_seasons, core.source_revisions RESTART IDENTITY CASCADE")

    def regulation_command(self, *args, status="ok", mode="repair-archive-regulation"):
        options = "-c%20role%3Dvega_collect"
        if "--dry-run" in args:
            options += "%20-c%20default_transaction_read_only%3Don"
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=" + options)
        done = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", mode, *args],
                              env=env, capture_output=True, timeout=30, text=True)
        self.assertNotIn(DSN, done.stdout + done.stderr)
        self.assertEqual(done.returncode, int(status != "ok"), done.stderr[-210:])
        result = json.loads(done.stdout)
        self.assertEqual(result["status"], status, result)
        return result

    def decision_command(self, *args, **kw):
        return self.regulation_command(*args, mode="repair-archive-decisions", **kw)

    def historical_sheet(self, year, matches, *, allow_refusal=False):
        competitions = {m["competitionId"]: dict(id=m["competitionId"], name=m["competition"],
                                                  country=m["country"]) for m in matches}
        with self.db.transaction():
            result = archives._season(self.db, f"{year}/{year+1}",
                                      {"matches": matches, "competitions": list(competitions.values())},
                                      archives.provider_of, {}, {}, write=True)
            if not allow_refusal:
                self.assertFalse(result["refused"], result["refused"])
        return result

    def cup_result(self, year, index, day, home, away, score, kicks, stage="1"):
        competition = f"engsoccerdata/facup/all/{year}"
        return dict(key=f"r:{competition}:{index}", competitionId=competition, competition="FA Cup",
                    country="Angleterre", date=day, round=stage, team1=home, team2=away, score=score,
                    source=dict(et=score, p=kicks, nonmatch="NA"), dateNote=False,
                    notes=["après prolongation"] + ([f"tirs au but {kicks[0]} – {kicks[1]}"] if kicks else []))

    def test_draw_at_ninety_does_not_decide_the_duration_of_the_first_final(self):
        first = self.cup_result(1875, 24, "1876-03-11", "Wanderers", "Old Etonians", [1, 1], None, "f")
        first["source"]["neutral"] = True
        first["notes"].append("terrain neutre")
        self.historical_sheet(1875, [first])

        def result():
            return self.x("""SELECT home_score_90,away_score_90,home_score_et,away_score_et,is_neutral,
                                    home_penalty_score,away_penalty_score FROM core.matches""").fetchone()
        original = result()[2:]
        self.assertEqual(original, (1, 1, True, None, None))
        with self.subTest(case="fresh"):
            self.assertEqual(result()[:2], (1, 1))
        self.x("UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL")
        plan = self.regulation_command("--dry-run")
        self.assertEqual(plan["matches"], 1)
        self.regulation_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"])
        self.assertEqual(result(), (1, 1, *original))
        before = self.state(), self.published()
        self.historical_sheet(1875, [first])
        self.assertEqual((self.state(), self.published()), before)
        self.assertEqual(self.regulation_command("--dry-run")["matches"], 0)

    def test_four_cup_replays_separate_regulation_from_extra_time_and_unplayed_kicks(self):
        doncaster = self.cup_result(1993, 47, "1993-12-01", "Doncaster Rovers", "Shrewsbury Town", [1, 2], None)
        marine = self.cup_result(1993, 41, "1993-11-29", "Marine", "Stalybridge Celtic", [4, 4], [2, 4])
        runcorn = self.cup_result(1994, 44, "1994-11-22", "Runcorn", "Halifax Town", [1, 3], None)
        neighbour = self.cup_result(1994, 45, "1994-11-22", "A", "B", [1, 2], None)
        oxford = self.cup_result(1999, 48, "1999-11-09", "Oxford City", "Wycombe Wanderers", [1, 1], None)

        def replay():
            self.historical_sheet(1993, [doncaster, marine])
            self.historical_sheet(1994, [runcorn, neighbour])
            self.historical_sheet(1999, [oxford])

        def results():
            return self.x("""SELECT match_date::text,home_team_name,home_score_90,away_score_90,
                                    home_score_et,away_score_et,home_penalty_score,away_penalty_score
                             FROM core.matches ORDER BY season_id,archive_position""").fetchall()
        expected = [("1993-12-01", "Doncaster Rovers", 1, 1, 1, 2, None, None),
                    ("1993-11-29", "Marine", 3, 3, 4, 4, 2, 4),
                    ("1994-11-22", "A", None, None, 1, 2, None, None),
                    ("1994-11-21", "Runcorn", 1, 1, 1, 3, None, None),
                    ("1999-11-09", "Oxford City", 1, 1, 1, 1, None, None)]
        replay()
        with self.subTest(case="fresh"):
            self.assertEqual(results(), expected)
        self.x("""UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL,
                  match_date=CASE WHEN season_id=1994 THEN '1994-11-22'::date ELSE match_date END,
                  archive_position=CASE WHEN season_id=1994 THEN (archive_key=%s)::int ELSE archive_position END""",
               (neighbour["key"],))
        before = self.state(), self.published(), results()
        plan = self.decision_command("--dry-run")
        self.assertEqual((plan["matches"], plan["positions"], plan["clocks"]), (4, 2, 0))
        self.assertEqual((self.state(), self.published(), results()), before)
        self.decision_command("--at-most", "4", "--plan-sha256", plan["plan_sha256"])
        self.assertEqual(results(), expected)
        self.assertFalse(self.events())
        before = self.state(), self.published(), results()
        replay()
        self.assertEqual((self.state(), self.published(), results()), before)
        self.assertEqual(self.decision_command("--dry-run")["matches"], 0)

    def test_existing_decisions_need_an_exact_confirmed_preview_even_with_an_empty_timeline(self):
        slough = self.cup_result(1998, 45, "1998-11-24", "Slough Town", "Macclesfield Town", [1, 1], [9, 8])
        self.historical_sheet(1998, [slough])
        self.x("""UPDATE core.matches SET home_penalty_score=9,away_penalty_score=8,
                  home_score_90=NULL,away_score_90=NULL""")
        before = self.state(), self.published()
        self.historical_sheet(1998, [slough])
        self.assertEqual((self.state(), self.published()), before)
        plan = self.decision_command("--dry-run")
        self.assertEqual(plan["matches"], 1)
        for args in ([], ["--dry-run", "--season", "1998"], ["--at-most", "1"],
                     ["--dry-run", "--at-most", "1"], ["--dry-run", "--dry-run"]):
            self.decision_command(*args, status="invalid_scope")
        self.assertEqual((self.state(), self.published()), before)
        self.x("UPDATE core.matches SET revision=revision+1")
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.x("UPDATE core.matches SET home_score_90=1")
        self.assertEqual(self.decision_command("--dry-run")["matches"], 0)
        self.x("UPDATE core.matches SET home_score_90=NULL, away_team_name='Another club'")
        self.assertEqual(self.decision_command("--dry-run")["matches"], 0)
        self.x("UPDATE core.matches SET away_team_name='Macclesfield Town', away_team_id=NULL")
        self.assertEqual(self.decision_command("--dry-run")["matches"], 0)

    def test_changed_evidence_does_not_apply_to_a_reused_source_ordinal(self):
        game = self.cup_result(1998, 46, "1998-11-24", "West Auckland Town", "Yeovil", [1, 1], [5, 3])
        changed = dict(game, team1="Another club")
        self.historical_sheet(1998, [changed])
        self.assertEqual(self.x("SELECT home_penalty_score,home_score_90 FROM core.matches").fetchone(), (5, None))
        existing = self.state(), self.published()
        clubs = self.x("SELECT count(*) FROM core.teams").fetchone()
        self.historical_sheet(1998, [game])
        self.assertEqual((self.state(), self.published()), existing)
        self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone(), clubs)
        self.assertEqual(self.decision_command("--dry-run")["matches"], 0)

    def test_an_archive_decision_cannot_follow_a_swapped_or_missing_club_binding(self):
        game = self.cup_result(1998, 45, "1998-11-24", "Slough Town", "Macclesfield Town", [1, 1], [9, 8])
        self.historical_sheet(1998, [game])
        self.x("""UPDATE core.matches SET home_penalty_score=9,away_penalty_score=8,home_score_90=NULL,away_score_90=NULL,
                  (home_team_id,away_team_id)=(away_team_id,home_team_id)""")
        with self.subTest(case="swapped"):
            self.assertEqual(self.decision_command("--dry-run")["matches"], 0)
        self.x("UPDATE core.matches SET (home_team_id,away_team_id)=(away_team_id,home_team_id)")
        self.x("""DELETE FROM core.provider_ids WHERE provider='vega' AND entity_type='team'
                  AND provider_key='archive:angleterre:slough town'""")
        before = self.x("SELECT id,name FROM core.teams ORDER BY id").fetchall(), self.state(), self.published()
        with self.subTest(case="missing"):
            self.assertEqual(self.decision_command("--dry-run")["matches"], 0)
        self.historical_sheet(1998, [game])
        self.assertEqual((self.x("SELECT id,name FROM core.teams ORDER BY id").fetchall(),
                          self.state(), self.published()), before)

    def test_repaired_return_leg_requires_two_clubs_then_the_complete_original_goal_sequence(self):
        game = dict(key="g:europa-league:2006-09-28:1818", competitionId="g:europa-league", country="Europe",
                    competition="Europa League", date="2006-09-28", round="", team1="CD Nacional",
                    team2="Rapid Bucureşti", score=[1, 2], notes=["après prolongation"],
                    goals=[dict(player="Juliano Spadacio", minute="29", side="home", score=[1, 0]),
                           dict(player="Ionuţ Rada", minute="90", side="away", score=[1, 1]),
                           dict(player="Lucian Burdujan", minute="101", side="away", score=[1, 2])])
        self.historical_sheet(2006, [game])
        self.x("""UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL,home_score_et=NULL,away_score_et=NULL""")
        self.x("UPDATE core.match_events SET minute=90,source_minute='90' WHERE seq=1")
        before = self.state(), self.events(), self.published()
        self.historical_sheet(2006, [game])
        self.assertEqual((self.state(), self.events(), self.published()), before)
        plan = self.decision_command("--dry-run")
        self.assertEqual(plan["matches"], 1)
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"])
        self.assertEqual(self.x("""SELECT home_score_90,away_score_90,home_score_et,away_score_et
                                    FROM api.archive_matches""").fetchone(), (1, 0, 1, 2))
        self.assertEqual(self.x("SELECT minute,source_minute FROM core.match_events WHERE seq=1").fetchone(), (91, "91"))
        after = self.state(), self.events(), self.published()
        self.historical_sheet(2006, [game])
        self.assertEqual((self.state(), self.events(), self.published()), after)

    def test_documented_final_and_qualifier_survive_replay_without_changing_the_clubs(self):
        exeter = self.cup_result(1993, 68, "1993-12-14", "Exeter City", "Leyton Orient", [1, 1], [5, 4], "2")
        slough = self.cup_result(1998, 45, "1998-11-24", "Slough Town", "Macclesfield Town", [1, 1], [9, 8])
        self.historical_sheet(1993, [exeter])
        self.historical_sheet(1998, [slough])

        def result():
            return self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,
                                    away_score_et,home_penalty_score,away_penalty_score
                             FROM core.matches ORDER BY season_id""").fetchall()
        correct = [(2, 2, 1, 1, 2, 2, 5, 4), (1, 1, 1, 1, 1, 1, 8, 9)]
        self.assertEqual(result(), correct)
        owners = self.x("SELECT id,home_team_id,away_team_id FROM core.matches ORDER BY id").fetchall()
        self.x("""UPDATE core.matches SET home_score=1,away_score=1,home_score_et=1,away_score_et=1,
                      home_score_90=NULL,away_score_90=NULL,home_penalty_score=CASE season_id WHEN 1998 THEN 9 ELSE 5 END,
                      away_penalty_score=CASE season_id WHEN 1998 THEN 8 ELSE 4 END""")
        before = self.state(), self.published()
        plan = self.decision_command("--dry-run")
        self.assertEqual((plan["matches"], plan["updated"]), (2, 0))
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual((self.state(), self.published()), before)
        self.x("UPDATE core.matches SET away_penalty_score=5 WHERE season_id=1998")
        self.decision_command("--at-most", "2", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual(result()[0][:2], (1, 1))
        self.x("UPDATE core.matches SET away_penalty_score=8 WHERE season_id=1998")
        applied = self.decision_command("--at-most", "2", "--plan-sha256", plan["plan_sha256"])
        self.assertEqual(applied["updated"], 2)
        self.assertEqual(result(), correct)
        self.assertEqual(self.x("SELECT id,home_team_id,away_team_id FROM core.matches ORDER BY id").fetchall(), owners)
        self.assertEqual(self.decision_command("--dry-run")["matches"], 0)
        snapshot = self.state(), self.published()
        self.historical_sheet(1993, [exeter])
        self.historical_sheet(1998, [slough])
        self.assertEqual((self.state(), self.published()), snapshot)
        self.assertEqual(result(), correct)

    def test_only_the_proven_extra_time_goal_moves_when_two_events_say_ninety(self):
        goals = [
            dict(player=name, side=side, minute=minute, score=score)
            for name, side, minute, score in (("Roland", "home", "18", [1, 0]), ("Schmidt", "home", "57", [2, 0]),
                ("Schwarz", "away", "61", [2, 1]), ("Reinhard Neumann", "away", "90", [2, 2]),
                ("Stefan Novkovic", "away", "90", [2, 3]))]
        match = dict(key="g:dfb-pokal:1977-07-31:339", competitionId="g:dfb-pokal", country="Allemagne",
                     competition="Coupe d’Allemagne", date="1977-07-31", round="", team1="FC Viktoria 1889",
                     team2="BSV Schwenningen", score=[2, 3], goals=goals, notes=["après prolongation"])
        self.historical_sheet(1977, [match])
        def times():
            return self.x("""SELECT minute,source_minute FROM core.match_events
                             WHERE season_id=1977 AND seq>=3 ORDER BY seq""").fetchall()
        self.assertEqual(times(), [(90, "90"), (94, "94")])
        self.x("UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL WHERE season_id=1977")
        self.x("UPDATE core.match_events SET minute=90,source_minute='90' WHERE season_id=1977 AND seq=4")
        plan = self.decision_command("--dry-run")
        self.assertEqual(plan["matches"], 1)
        self.x("UPDATE core.matches SET home_score_90=2,away_score_90=2 WHERE season_id=1977")
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        plan = self.decision_command("--dry-run")
        self.assertEqual(plan["matches"], 1)
        for name, value in (("player_name", "Other"), ("minute_added", 4), ("period", "second_half"),
                            ("team_id", None), ("score_away", 2), ("is_own_goal", True)):
            with self.subTest(field=name):
                old_value, = self.x(f"SELECT {name} FROM core.match_events WHERE season_id=1977 AND seq=4").fetchone()
                self.x(f"UPDATE core.match_events SET {name}=%s WHERE season_id=1977 AND seq=4", (value,))
                self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
                self.x(f"UPDATE core.match_events SET {name}=%s WHERE season_id=1977 AND seq=4", (old_value,))
        old = self.events()[:-1]
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"])
        self.assertEqual(times(), [(90, "90"), (94, "94")])
        self.assertEqual(old, self.events()[:-1])
        snap = self.state(), self.events(), self.published()
        self.historical_sheet(1977, [match])
        self.historical_sheet(1977, [dict(match, goals=goals[:-1]+[dict(goals[-1], minute="93")])])
        self.assertEqual((self.state(), self.events(), self.published()), snap)

    def test_ordinary_goal_cannot_be_turned_back_into_extra_time_by_a_later_import(self):
        game = dict(key="g:fra-coupe-de-france:2001-02-10:1700", competitionId="g:fra-coupe-de-france",
                    competition="Coupe de France", country="France", date="2001-02-10", round="",
                    team1="Vendée Fontenay", team2="CS Sedan", score=[1, 0], notes=["après prolongation"],
                    goals=[dict(player="Willy Renou", minute="70", side="home", score=[1, 0])])
        self.historical_sheet(2000, [game])
        self.assertEqual(self.x("SELECT home_score_et,away_score_et FROM core.matches").fetchone(), (None, None))
        self.x("UPDATE core.matches SET home_score_et=1,away_score_et=0")
        plan = self.decision_command("--dry-run")
        self.assertEqual(plan["matches"], 1)
        self.x("UPDATE core.matches SET home_score_ht=2,away_score_ht=0")
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.x("UPDATE core.matches SET home_score_ht=NULL,away_score_ht=NULL")
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"])
        snapshot = self.state(), self.events(), self.published()
        self.historical_sheet(2000, [game])
        self.historical_sheet(2000, [dict(game, goals=[dict(game["goals"][0], player="Other")])])
        self.assertEqual((self.state(), self.events(), self.published()), snapshot)
        self.assertEqual(self.x("SELECT home_score_et,away_score_et FROM core.matches").fetchone(), (None, None))

    def test_an_archive_date_can_cross_a_vacant_slot_but_cannot_cross_an_unverified_match(self):
        # A retired sheet can leave a gap between the last two matchdays.
        original = self.cup_result(1994, 44, "1994-11-22", "Runcorn", "Halifax Town", [1, 3], None)
        next_day = self.cup_result(1994, 45, "1994-11-22", "A", "B", [1, 2], None)
        same_day = self.cup_result(1994, 43, "1994-11-21", "C", "D", [1, 2], None)
        outside = self.cup_result(1994, 31, "1994-11-20", "E", "F", [1, 2], None)
        raw = [original, next_day, same_day, outside]
        self.historical_sheet(1994, raw)
        for game, pos in zip(raw, (100, 101, 103, 105)):
            self.x("""UPDATE core.matches SET archive_position=%s,match_date=%s,
                      home_score_90=NULL,away_score_90=NULL WHERE archive_key=%s""",
                   (pos, game["date"], game["key"]))

        def actual():
            return self.x("""SELECT home_team_name,match_date::text,archive_position,home_score_90,away_score_90
                             FROM core.matches ORDER BY archive_position,id""").fetchall()
        def move(game, pos):
            self.x("UPDATE core.matches SET archive_position=%s WHERE archive_key=%s", (pos, game["key"]))
        before = actual(), self.published()
        preview = self.decision_command("--dry-run")
        self.assertEqual((preview["matches"], preview["positions"]), (1, 3))
        self.assertEqual((actual(), self.published()), before)
        for game, pos, reset in [(outside, 102, 105), (outside, 101, 105), (same_day, 101, 103),
                                 (same_day, None, 103)]:
            with self.subTest(key=game["key"], pos=pos):
                move(game, pos)
                self.assertEqual(self.decision_command("--dry-run")["held"], {"order": 1})
                self.decision_command("--at-most", "1", "--plan-sha256", preview["plan_sha256"],
                                      status="plan_changed")
                move(game, reset)
                self.assertEqual((actual(), self.published()), before)
        self.decision_command("--at-most", "1", "--plan-sha256", preview["plan_sha256"])
        self.assertEqual(actual(), [("A", "1994-11-22", 100, None, None),
                                    ("C", "1994-11-21", 101, None, None),
                                    ("Runcorn", "1994-11-21", 103, 1, 1),
                                    ("E", "1994-11-20", 105, None, None)])
        self.assertEqual(self.decision_command("--dry-run")["matches"], 0)

    def test_an_explicit_archive_date_moves_only_the_positions_it_crosses(self):
        old = self.cup_result(1992, 67, "1992-12-15", "Salisbury City", "Marlow", [2, 2], [3, 4])
        others = [self.cup_result(1992, i, day, "A", "B", [1, 1], [4, 3])
                  for i, day in [(50, "1992-12-19"), (51, "1992-12-07"), (52, "1992-12-05"), (71, "1992-12-05"),
                                 (72, "1992-12-02")]]
        raw = [others[0], old, *others[1:]]
        self.historical_sheet(1992, raw)
        def order():
            return self.x("""SELECT right(archive_key,2),match_date::text,archive_position
                             FROM core.matches ORDER BY archive_position""").fetchall()
        self.assertEqual([x[0] for x in order()], ["50", "51", "52", "67", "71", "72"])
        self.assertEqual(order()[3][1], "1992-12-05")
        self.x("""UPDATE core.matches SET archive_position=CASE WHEN archive_key=%s THEN 1 ELSE archive_position+1 END
                      WHERE archive_position BETWEEN 1 AND 3""", (old["key"],))
        self.x("""UPDATE core.matches SET match_date='1992-12-15',home_score_90=NULL,away_score_90=NULL
                  WHERE archive_key=%s""", (old["key"],))
        before = self.state()
        self.historical_sheet(1992, raw)
        self.assertEqual(self.state(), before)
        plan = self.decision_command("--dry-run")
        self.assertEqual((plan["matches"], plan["positions"]), (1, 3))
        self.x("UPDATE core.matches SET archive_position=17 WHERE archive_position=2")
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.x("UPDATE core.matches SET archive_position=2 WHERE archive_position=17")
        self.decision_command("--at-most", "1", "--plan-sha256", plan["plan_sha256"])
        self.assertEqual([x[0] for x in order()], ["50", "51", "52", "67", "71", "72"])
        self.assertEqual([x[2] for x in order()], list(range(6)))
        self.assertEqual(order()[3][1], "1992-12-05")
        snapshot = self.state(), self.published()
        self.historical_sheet(1992, raw)
        self.assertEqual((self.state(), self.published()), snapshot)
        # If the corrected record is held, its neighbours still cannot return
        # to their former slots. A partial replay would duplicate one position.
        bad = self.cup_result(1992, 67, "1992-12-15", "Salisbury City", "Marlow", [2, 2], [4, 3])
        for incoming in ([others[0], bad, *others[1:]], [others[0], old, others[2], others[1], *others[3:]]):
            with self.subTest(keys=[m["key"] for m in incoming]):
                response = self.historical_sheet(1992, incoming, allow_refusal=True)
                self.assertEqual([x[2] for x in order()], list(range(6)))
                self.assertEqual((self.state(), self.published()), snapshot)
                self.assertIsNotNone(response["refused"])

    def test_regulation_backfill_is_approved_atomic_and_visible_to_readers(self):
        source, season, key = self.return_leg_source(), "1997/1998", "r:europe/1997-98/champs:52"
        self.fresh(source, (season,))
        mid, = self.x("""UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL
                         WHERE archive_key=%s RETURNING id""", (key,)).fetchone()
        def all_data():
            return (self.x("SELECT xmin::text,* FROM core.matches ORDER BY id").fetchall(),
                    self.events(), self.published())
        before, api = all_data(), self.api(season)
        preview = self.regulation_command("--dry-run")
        self.assertEqual(preview["matches"], 1, preview)
        self.assertEqual((preview["dry_run"], preview["updated"]), (True, 0))
        token = preview["plan_sha256"]
        self.regulation_command(status="invalid_scope")
        self.regulation_command("--dry-run", "--at-most", "1", status="invalid_scope")
        self.regulation_command("--dry-run", "--season", "1997", status="invalid_scope")
        self.regulation_command("--plan-sha256", token, "--at-most", "0", status="invalid_scope")
        self.regulation_command("--plan-sha256", "0"*64, "--at-most", "1", status="plan_changed")
        self.assertEqual(all_data(), before)
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=%s", (mid,))
        self.regulation_command("--plan-sha256", token, "--at-most", "1", status="plan_changed")
        current = self.regulation_command("--dry-run")
        self.assertNotEqual(token, current["plan_sha256"])
        self.x("""CREATE TEMP TABLE untouched AS SELECT id,to_jsonb(m) - 'home_score_90' - 'away_score_90'
                  - 'updated_at' - 'revision' AS fields FROM core.matches m""")
        applied = self.regulation_command("--plan-sha256", current["plan_sha256"], "--at-most", "1")
        self.assertEqual(applied["matches"], 1)
        self.assertEqual(applied, current | {"dry_run": False, "updated": 1})
        self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90 FROM api.archive_matches
                                   WHERE match_id=%s""", (mid,)).fetchone(), (2, 2, 2, 1))
        after = self.api(season)
        self.assertEqual((api[0], after[0]), (200, 200))
        self.assertNotEqual(api[1:], after[1:])
        self.assertEqual(self.x("""WITH actual AS (SELECT id,to_jsonb(m) - 'home_score_90' - 'away_score_90'
                   - 'updated_at' - 'revision' FROM core.matches m)
                   (TABLE actual EXCEPT ALL TABLE untouched) UNION ALL (TABLE untouched EXCEPT ALL TABLE actual)""").fetchall(), [])
        self.assertEqual(self.events(), before[1])
        known = all_data()
        self.assertEqual(self.regulation_command("--dry-run")["matches"], 0)
        self.regulation_command("--plan-sha256", current["plan_sha256"], "--at-most", "1", status="plan_changed")
        self.fresh(source, (season,))
        self.assertEqual(all_data(), known)

    def test_regulation_backfill_does_not_replace_a_changed_or_disputed_sheet(self):
        source = self.return_leg_source()
        self.fresh(source, ("1997/1998",))
        mid, = self.x("""UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL
                         WHERE archive_key='r:europe/1997-98/champs:52' RETURNING id""").fetchone()
        for change in ("home_score_90=2", "home_score_90=0,away_score_90=0", "away_score=1", "home_score_et=1",
                       "home_team_name=away_team_name", "home_score_ht=3,away_score_ht=1", "decided_on_penalties=true",
                       "home_penalty_score=2,away_penalty_score=3", "match_date=match_date+1", "date_unverified=true",
                       "source='opta'", "status='awarded'"):
            with self.subTest(change=change):
                self.x(f"UPDATE core.matches SET {change} WHERE id=%s", (mid,))
                self.assertEqual(self.regulation_command("--dry-run")["matches"], 0)
            self.x("""UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL,home_score=2,away_score=2,
                      home_score_et=2,away_score_et=2,home_score_ht=NULL,away_score_ht=NULL,home_penalty_score=NULL,
                      away_penalty_score=NULL,home_team_name='Dinamo Zagreb › CRO (4)',match_date='1997-08-27',
                      date_unverified=NULL,decided_on_penalties=NULL,source='footballcsv',status='finished' WHERE id=%s""", (mid,))
        self.assertEqual(self.regulation_command("--dry-run")["matches"], 1)
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'summary','opta')", (mid,))
        self.addCleanup(self.x, "DELETE FROM ops.family_provenance WHERE match_id=%s AND family='summary'", (mid,))
        self.assertEqual(self.regulation_command("--dry-run")["matches"], 0)
        def reimport():
            approved = archives.plan(self.db, source, {"1997/1998"})
            archives.apply(self.db, source, approved, {"1997/1998"})
            self.assertEqual(self.x("SELECT home_score_90,away_score_90 FROM core.matches WHERE id=%s",
                                    (mid,)).fetchone(), (None, None))
        with self.subTest("outside owner"):
            reimport()
        self.x("DELETE FROM ops.family_provenance WHERE match_id=%s AND family='summary'", (mid,))
        self.x("""UPDATE core.matches SET home_score_90=NULL,away_score_90=NULL,
                  home_score_ht=0,away_score_ht=2 WHERE id=%s""", (mid,))
        self.assertEqual(self.regulation_command("--dry-run")["held"], {"half_time": 1})
        with self.subTest("conflicting half"):
            reimport()

    def test_22k_an_appearance_ordinal_never_mints_a_team(self):
        rows = [("Group A", "(Wed) 17 Sep 2008 (W1)", "Real Madrid › ESP (1)", "2-0", "1-0", "Liverpool FC › ENG (1)"),
                ("Group A", "(Tue) 21 Oct 2008 (W3)", "Liverpool FC › ENG (2)", "1-1", "0-0", "Real Madrid › ESP (2)")]
        england = [("1", "Sat Aug 25 1990", "Club (2)", "1-0", "0-0", "Other Club")]
        # An already-reviewed binding of one exact raw side: it keeps its team.
        known = self.x("INSERT INTO core.teams(name) VALUES ('Real Madrid › ESP (1)') RETURNING id").fetchone()[0]
        self.x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('team','vega',%s,%s)",
               (f"archive:{archives.normalize('Europe')}:{archives.normalize('Real Madrid › ESP (1)')}", known))
        teams = self.x("SELECT count(*) FROM core.teams").fetchone()[0]
        source = self.ordinal_sources(rows, england)
        self.fresh(source, ("2008/2009", "1990/1991"))
        champs = self.x("""SELECT home_team_name, home_team_id, away_team_name, away_team_id FROM core.matches
                           WHERE archive_key LIKE 'r:europe/2008-09/champs:%' ORDER BY archive_key""").fetchall()
        self.assertEqual(champs, [("Real Madrid › ESP (1)", known, "Liverpool FC › ENG (1)", None),
                                  ("Liverpool FC › ENG (2)", None, "Real Madrid › ESP (2)", None)])
        self.assertFalse(self.x("SELECT 1 FROM core.teams WHERE name LIKE '%%›%%' AND id <> %s", (known,)).fetchone())
        # Another feed's « (2) » is a name, decoded by no rule: its teams are made as before.
        self.assertEqual(self.x("SELECT count(*) FROM core.teams").fetchone()[0], teams + 2)
        self.assertTrue(self.x("SELECT 1 FROM core.teams WHERE name = 'Club (2)'").fetchone())
        # The edition says what each side is.
        results, _ = archives.build_sources(source, self.work / "built")
        index = json.loads((results / "index.json").read_text())
        path = next(results / Path(e["path"]).name for e in index["seasons"] if e["id"] == "2008/2009")
        side = archives.edition(path, None)["matches"][0]["sides"]["team1"]
        self.assertEqual(side, {"raw": "Liverpool FC › ENG (2)", "label": "Liverpool FC", "association": "ENG", "ordinal": 2})

    def test_22l_a_champs_side_of_another_form_stops_the_build(self):
        source = self.ordinal_sources([("Group A", "(Wed) 17 Sep 2008 (W1)", "Real Madrid (1)", "2-0", "1-0", "Liverpool FC › ENG (1)")])
        with self.assertRaises(archives.ArchiveError):
            archives.plan(self.db, source, {"2008/2009"})

    # -- reviewed quarantines --
    def test_22m_a_quarantined_key_is_kept_as_stored_and_not_written_fresh(self):
        everton = "g:eng-premier-league:2015-08-09:2"
        reviewed = {everton: {"reason": "wrong_competition_edition", "file": "worldclub/goals/eng-premier-league.csv.gz",
                              "sha256": "test", "production_id": None}}
        with patch.dict(archives.QUARANTINE, reviewed, clear=True):
            self.fresh(self.sources())
            self.assertNotIn(everton, [r[0] for r in self.state()])
        self.x("TRUNCATE core.matches, core.provider_ids, core.teams, core.competition_seasons, core.competitions, ops.resource_versions, core.source_revisions RESTART IDENTITY CASCADE")
        self.fresh(self.sources())
        stored = {r[0]: r for r in self.state()}[everton]
        changed = goal_rows({3: ("2015-2016", "2015-08-09", "Everton vs. Watford 3:2", "Ross Barkley", "Everton", "45+2", "1", "1")})
        with patch.dict(archives.QUARANTINE, reviewed, clear=True):
            source = self.sources(changed)
            plan = archives.plan(self.db, source, {SEASON})
            self.assertEqual(self.entries(plan)[everton]["held"], "wrong_competition_edition")
            archives.apply(self.db, source, plan, {SEASON})
        self.assertEqual({r[0]: r for r in self.state()}[everton], stored)

    # -- plan and apply --
    def test_22n_two_seasons_sharing_a_new_team_apply_once(self):
        shared = {"eng-fa-cup": [("2014-2015", "2015-01-01", "Shared FC vs. Other FC 1:0", "Someone", "Shared FC", "10", "1", "0"),
                                 ("2015-2016", "2016-01-01", "Shared FC vs. Other FC 1:0", "Someone", "Shared FC", "10", "1", "0")]}
        source = self.sources(shared)
        seasons = {"2014/2015", SEASON}
        plan = archives.plan(self.db, source, seasons)
        report = archives.apply(self.db, source, plan, seasons)
        self.assertEqual(report["seasons"], {"2014/2015": "applied", SEASON: "applied"})
        self.assertEqual(report["status"], "complete")
        self.assertEqual(self.x("SELECT count(*) FROM core.teams WHERE name = 'Shared FC'").fetchone()[0], 1)
        settled, published = self.state(), self.published()
        again = archives.apply(self.db, source, plan, seasons)
        self.assertNotEqual(again["status"], "complete")
        self.assertEqual((self.state(), self.published()), (settled, published))

    def test_22o_a_change_between_plan_and_apply_is_drift(self):
        self.fresh(self.sources())
        self.x("UPDATE core.matches SET home_team_name = 'Arsenal' WHERE archive_key = %s", (ARSENAL,))  # §23: a stored score is a published observation (held); a renamed side is a plain restore
        source = self.sources()
        plan = archives.plan(self.db, source, {SEASON})
        self.assertEqual(self.entries(plan)[ARSENAL]["class"], "changed")
        match, team = self.x("SELECT id, home_team_id FROM core.matches WHERE archive_key = %s", (ARSENAL,)).fetchone()
        self.x("INSERT INTO core.match_events(season_id, match_id, seq, event_type, team_id, minute) VALUES (2015, %s, 100, 'yellow_card', %s, 88)", (match, team))
        before, events, published = self.state(), self.events(), self.published()
        report = archives.apply(self.db, source, plan, {SEASON})
        self.assertEqual((report["seasons"][SEASON], report["status"]), ("drift", "refused"))
        self.assertEqual((self.state(), self.events(), self.published()), (before, events, published))
        # A binding moved between plan and apply.
        self.x("DELETE FROM core.match_events WHERE event_type = 'yellow_card'")
        plan = archives.plan(self.db, source, {SEASON})
        other = self.x("INSERT INTO core.teams(name) VALUES ('Moved') RETURNING id").fetchone()[0]
        self.x("UPDATE core.provider_ids SET entity_id = %s WHERE entity_type = 'team' AND entity_id = %s", (other, team))
        self.assertEqual(archives.apply(self.db, source, plan, {SEASON})["seasons"][SEASON], "drift")
        # A team the plan creates, created meanwhile by someone else.
        newcomer = {"eng-premier-league": GOALS + [("2015-2016", "2015-08-30", "Brand New vs. Everton 1:0", "X", "Brand New", "5", "1", "0")]}
        source = self.sources(newcomer)
        plan = archives.plan(self.db, source, {SEASON})
        [key] = [k for k in plan["seasons"][SEASON]["teams_to_create"] if k.endswith(":brand new")]
        made = self.x("INSERT INTO core.teams(name) VALUES ('Brand New') RETURNING id").fetchone()[0]
        self.x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('team','vega',%s,%s)", (key, made))
        self.assertEqual(archives.apply(self.db, source, plan, {SEASON})["seasons"][SEASON], "drift")

    def test_22p_refused_drifted_or_noop_applies_publish_nothing(self):
        self.fresh(self.sources())
        etag, published = self.api(), self.published()
        self.assertEqual(etag[0], 200)
        source = self.sources()
        plan = archives.plan(self.db, source, {SEASON})
        # Inputs that are not the plan's: refused before anything.
        other = self.sources(goal_rows({2: GOALS[2][:3] + ("Jamie Vardy jr",) + GOALS[2][4:]}))
        with self.assertRaises(archives.ArchiveError):
            archives.apply(self.db, other, plan, {SEASON})
        self.assertEqual((self.api(), self.published()), (etag, published))
        # The same inputs, nothing to change.
        self.assertEqual(plan["seasons"][SEASON]["matches"], [])
        archives.apply(self.db, source, plan, {SEASON})
        self.assertEqual((self.api(), self.published()), (etag, published))
        # A drifted season.
        self.x("UPDATE core.matches SET home_score = 9 WHERE archive_key = %s", (ARSENAL,))
        changed = archives.plan(self.db, source, {SEASON})
        self.x("UPDATE core.matches SET home_score = 8 WHERE archive_key = %s", (ARSENAL,))
        published = self.published()
        etag = self.api()
        self.assertEqual(archives.apply(self.db, source, changed, {SEASON})["seasons"][SEASON], "drift")
        self.assertEqual((self.api(), self.published()), (etag, published))

    def test_22q_no_mode_refuses_and_fresh_needs_an_empty_season(self):
        from vega.store import connect_local

        source = self.sources()
        with patch.dict(os.environ, {"V2_DATABASE_URL": DSN}), patch("vega.worker.connect", connect_local):
            self.assertEqual(archives.main(["--sources", str(source)]), 2)
            self.assertEqual(self.state(), [])
            self.assertEqual(archives.main(["--sources", str(source), "--fresh"]), 0)
            stored = self.state()
            self.assertEqual(len(stored), 4)
            self.assertEqual(archives.main(["--sources", str(source), "--fresh"]), 1)
            self.assertEqual(self.state(), stored)
        task = (ROOT.parent / "infra/aws/worker.yaml").read_text()
        self.assertIn("Command: [--sources, !Sub 's3://${ArchiveSourcesBucket}/data/sources', --fresh]", task)
        self.assertIn('\\"--fresh\\"', (ROOT.parent / "infra/aws/import-test.sh").read_text())

    def test_22r_a_held_record_beside_a_repair_is_a_partial_apply(self):
        self.fresh(self.sources())
        self.x("UPDATE core.matches SET home_team_name = 'Leicester' WHERE archive_key = 'r:2015-16/en.1:1'")  # §23: a stored score is a published observation (held); a renamed side is a plain restore
        source = self.sources(goal_rows({1: None}))  # Arsenal–West Ham loses a goal: held
        plan = archives.plan(self.db, source, {SEASON})
        entries = self.entries(plan)
        self.assertEqual((entries[ARSENAL]["class"], entries["r:2015-16/en.1:1"]["class"]), ("held", "changed"))
        path = self.work / "plan.json"
        path.write_text(archives.canonical(plan) + "\n")
        digest = __import__("hashlib").sha256(path.read_bytes()).hexdigest()
        from vega.store import connect_local

        with patch.dict(os.environ, {"V2_DATABASE_URL": DSN}), patch("vega.worker.connect", connect_local):
            self.assertEqual(archives.main(["--sources", str(source), "--apply", str(path), "--plan-sha256", digest, "--seasons", SEASON]), 3)
        self.assertEqual(self.x("SELECT home_team_name FROM core.matches WHERE archive_key = 'r:2015-16/en.1:1'").fetchone()[0], "Leicester City FC")
        self.assertEqual(len([e for e in self.events() if e[0] == ARSENAL]), 2)

    def test_22s_the_collect_role_plans_and_applies_and_still_cannot_read_agg(self):
        self.fresh(self.sources())
        match = self.x("SELECT id FROM core.matches WHERE archive_key = %s", (ARSENAL,)).fetchone()[0]
        self.x("INSERT INTO ops.data_warnings(match_id, kind, detail) VALUES (%s, 'duplicate_match', 'test')", (match,))
        self.x("UPDATE core.matches SET home_team_name = 'Arsenal' WHERE archive_key = %s", (ARSENAL,))  # §23: a stored score is a published observation (held); a renamed side is a plain restore
        self.x("SET ROLE vega_collect")
        self.addCleanup(self.x, "RESET ROLE")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.db.transaction():
                self.x("SELECT 1 FROM agg.team_elo LIMIT 1")
        self.assertEqual(archives.Loader(self.db).dependents([match]), {match: ["ops.data_warnings.match_id"]})
        # Least privilege: no other role runs it, and collect still has no agg table (written after migration 134).
        for role in ("vega_read", "vega_calc"):
            self.x(f"SET ROLE {role}")
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with self.db.transaction():
                    self.x("SELECT * FROM ops.archive_match_dependents(ARRAY[1])")
        self.x("SET ROLE vega_collect")
        self.assertFalse(self.x("""SELECT 1 FROM information_schema.role_table_grants WHERE grantee = 'vega_collect' AND table_schema = 'agg'""").fetchone())
        source = self.sources()
        plan = archives.plan(self.db, source, {SEASON})
        self.assertEqual(archives.apply(self.db, source, plan, {SEASON})["seasons"][SEASON], "applied")
        self.assertEqual(self.x("SELECT home_team_name FROM core.matches WHERE id = %s", (match,)).fetchone()[0], "Arsenal FC")

    def test_22u_a_stored_plan_is_applied_by_its_digest_once(self):
        from vega.store import connect_local

        self.fresh(self.sources())
        self.x("UPDATE core.matches SET home_team_name = 'Arsenal' WHERE archive_key = %s", (ARSENAL,))  # §23: a stored score is a published observation (held); a renamed side is a plain restore
        source = self.sources()
        digest = archives.store_plan(self.db, archives.plan(self.db, source, {SEASON}))
        self.assertEqual(archives._stored(self.db, digest)[0]["seasons"][SEASON]["counts"]["changed"], 1)
        other = connect_local(DSN)
        self.addCleanup(other.close)
        report = archives.apply_stored(other, source, digest)
        self.assertEqual(report["status"], "complete")
        receipt = self.x("SELECT applied_at IS NOT NULL, receipt->>'status' FROM ops.archive_plans WHERE sha256 = %s", (digest,)).fetchone()
        self.assertEqual(receipt, (True, "complete"))
        settled = self.state()
        with self.assertRaises(archives.ArchiveError):
            archives.apply_stored(other, source, digest)
        self.assertEqual(self.state(), settled)


@unittest.skipUnless(NODE, "requires node")
class PackagedLayoutTest(unittest.TestCase):
    """22t: the image's file set gives the checkout's parser manifest; a missing file is an error."""

    def manifest(self, app, env):
        code = "import json, vega.archives as a; print(json.dumps(a.code_manifest()))"
        done = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(app)!r}); {code}"],
                              capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **env), cwd=app)
        return done

    def test_22t(self):
        repo = ROOT.parent
        app = Path(tempfile.mkdtemp()) / "app"
        self.addCleanup(shutil.rmtree, app.parent, True)
        # The Dockerfile's COPY lines for the archive import.
        shutil.copytree(ROOT / "vega", app / "vega", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "archives", app / "backend/archives", ignore=shutil.ignore_patterns("__pycache__"))
        shared = app / "dashboard/shared"
        shared.mkdir(parents=True)
        for name in ("archive.js", "archive-text.js", "openfootball-history.js"):
            shutil.copy(repo / "dashboard/shared" / name, shared / name)
        shutil.copytree(repo / "dashboard/shared/legacy-8018e08", shared / "legacy-8018e08")
        env = {"VEGA_ARCHIVE_SCRIPTS": str(app / "backend/archives/builders"), "VEGA_ARCHIVE_EDITION": str(app / "backend/archives/edition.mjs")}
        packaged = self.manifest(app, env)
        self.assertEqual(packaged.returncode, 0, packaged.stderr)
        self.assertEqual(json.loads(packaged.stdout), archives.code_manifest())
        self.assertIn("shared/legacy-8018e08/archive.js", archives.code_manifest())
        self.assertIn("vega/archives.py", archives.code_manifest())
        self.assertIn("vega/archive_regulation.py", archives.code_manifest())
        self.assertIn("vega/sources/data/reviewed_archive_regulation.json", archives.code_manifest())
        # 35i (FAILURE_MODES.md §35): merge_twins's script under the Dockerfile's variables alone. Before: TWINS named
        # <root>/backend/archives/twins.mjs, outside the image's /app, and no manifest entry bound it.
        self.assertIn("archives/twins.mjs", archives.code_manifest())
        located = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(app)!r}); import vega.archives as a; print(a.TWINS)"],
                                 capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", **env), cwd=app)
        self.assertEqual(located.returncode, 0, located.stderr)
        twins = Path(located.stdout.strip())
        self.assertTrue(twins.is_file() and twins.is_relative_to(app), twins)
        pair = {"matches": [
            {"key": "r:x:1", "competitionId": "x", "date": "2001-05-13", "team1": "Inter", "team2": "AC Milan", "score": [0, 6], "goals": None},
            {"key": "g:lg:2001-05-11:7", "competitionId": "x", "date": "2001-05-11", "team1": "Internazionale", "team2": "Milan", "score": [0, 6], "goals": [{}]},
        ]}
        ran = subprocess.run([NODE, str(twins)], input=json.dumps(pair), capture_output=True, text=True, cwd=app, timeout=60)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(json.loads(ran.stdout), [{"goal": "g:lg:2001-05-11:7", "result": "r:x:1", "date": "2001-05-11"}])
        (shared / "legacy-8018e08/openfootball-history.js").unlink()
        missing = self.manifest(app, env)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("ArchiveError", missing.stderr)
        dockerfile = (ROOT / "Dockerfile").read_text()
        self.assertIn("COPY dashboard/shared/legacy-8018e08 dashboard/shared/legacy-8018e08", dockerfile)


if __name__ == "__main__":
    unittest.main()
