"""A reviewed, closed season through the real Panna command and collector role."""

from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlparse

from template_base import fresh
from vega.store import Store

DSN = os.getenv("VEGA_V2_SOURCES_TEST_DSN")
ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(DSN, "local sources database required")
class SeasonResults(unittest.TestCase):
    def setUp(self):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_sources_test":
            raise RuntimeError("only a disposable local sources database")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        shutil.copytree(ROOT / "vega", self.base / "vega", ignore=shutil.ignore_patterns("__pycache__"))
        y = self.year = date.today().year - 3
        Store(self.db).season(f"{y}/{y + 1}")
        self.cid = self.x(
            "INSERT INTO core.competitions(name,kind) VALUES ('HNL','league') RETURNING id"
        ).fetchone()[0]
        self.link("competition", "Croatian_HNL", self.cid)
        self.ed = self.edition(y)
        self.clubs = []
        for club in "ABCDE":
            uid = self.x("INSERT INTO core.teams(name) VALUES(%s) RETURNING id", (club,)).fetchone()[0]
            self.link("team", club, uid)
            self.clubs.append(uid)
            if club != "E":
                self.register(uid, self.ed)
        a, b, c, d, _ = self.clubs
        self.original = []
        for n, (h, t) in enumerate(((a, b), (c, d), (a, c), (b, d), (a, d), (b, c), (b, a)), 1):
            status, hs, gs = ("finished", 1, 0) if n < 7 else ("not_started", None, None)
            day = date(y, 3, n)
            mid = self.x(
                """INSERT INTO core.matches(competition_season_id,season_id,source,status,match_date,
                home_team_id,away_team_id,home_score,away_score)
                VALUES(%s,%s,'opta',%s,%s,%s,%s,%s,%s) RETURNING id""",
                (self.ed, y, status, day, h, t, hs, gs),
            ).fetchone()[0]
            self.link("match", "m" + str(n), mid)
            self.original.append([mid, str(day), status, h, t, hs, gs, None, None])
        self.review = dict(
            competition="Croatian_HNL",
            year=y,
            league=f"l_v{self.cid:07d}",
            reference="https://example.org/standings",
            native=sha256(json.dumps(self.original, separators=(",", ":")).encode()).hexdigest(),
            results=[
                [f"{y}-03-07", b, a, 2, 2, "https://example.org/7", {"match": "m7"}],
                [f"{y}-03-08", d, c, 0, 3, "https://example.org/8", {"award": True}],
                [f"{y}-03-09", d, b, 1, 1, "https://example.org/9", {"regular": [0, 0], "pens": [4, 3]}],
            ],
        )

    def edition(self, year):
        return self.x(
            """INSERT INTO core.competition_seasons(competition_id,season_id,is_current)
                       VALUES(%s,%s,false) RETURNING id""",
            (self.cid, year),
        ).fetchone()[0]

    def register(self, club, ed):
        self.x("INSERT INTO core.team_seasons(team_id,competition_season_id) VALUES (%s,%s)", (club, ed))

    def link(self, kind, key, uid):
        self.x(
            "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES (%s,'opta',%s,%s)",
            (kind, key, uid),
        )

    def state(self):
        return [
            self.x(f"SELECT xmin::text,* FROM {t} ORDER BY 2,3").fetchall()
            for t in (
                "core.matches",
                "core.provider_ids",
                "core.match_coverage",
                "core.team_seasons",
                "ops.resource_versions",
                "ops.dirty_scopes",
            )
        ]

    def command(self, *args, status="ok", mode="restore-season-results"):
        (self.base / "vega/sources/data/season_results.json").write_text(json.dumps([self.review]))
        env = dict(
            os.environ,
            V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect",
            PYTHONPATH=os.pathsep.join((str(self.base), str(ROOT))),
        )
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        scope = [] if mode == "resolve-item" else ["--season", str(self.year)]
        res = subprocess.run(
            [sys.executable, "-m", "vega.panna", "--mode", mode, *scope, *args],
            env=env,
            cwd=self.base,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotIn(DSN, res.stdout + res.stderr)
        self.assertEqual(res.returncode, 0 if status == "ok" else 1, res.stderr[-510:] or res.stdout[-240:])
        result = json.loads(res.stdout)
        self.assertEqual(result["status"], status, result)
        return result

    def test_packaged_goal_lists_can_run_with_the_results_known_team_holds(self):
        # A reviewed score may be retained despite a pinned external warning.
        # Such a club would block the whole batch in the stricter goals command.
        data = self.base / "vega/sources/data"
        catalog = {(v["competition"], v["year"]): v for v in json.loads(
            (data / "season_results.json").read_text()
        )}
        packs = json.loads((data / "league_goals.json").read_text())
        # Individual historical sheets have their own calendar replay in test_historical_league_results.
        packs = [v for v in packs if "historical_league" not in v]
        # Include the case where a whole Icelandic season disappears.
        self.assertCountEqual(
            [v["year"] for v in packs if v["competition"] == "Icelandic_Premier"],
            [year for (league, year), edition in catalog.items() if league == "Icelandic_Premier"
             and any(row[3] + row[4] for row in edition["results"])],
        )
        self.assertTrue(packs)
        original_year = self.year
        self.x("INSERT INTO core.countries(code) VALUES ('ISL') ON CONFLICT DO NOTHING")
        self.x("UPDATE core.competitions SET name='Besta deild',country_code='ISL' WHERE id=%s", (self.cid,))
        self.x("""UPDATE core.provider_ids SET provider_key='Icelandic_Premier'
                  WHERE entity_type='competition' AND entity_id=%s AND provider='opta'""", (self.cid,))
        clubs = {}
        held = set()
        for pack in packs:
            self.year = pack["year"]
            self.review = catalog[pack["competition"], self.year]
            self.review["league"] = f"l_v{self.cid:07d}"
            Store(self.db).season(f"{self.year}/{self.year + 1}")
            ed = self.ed if self.year == original_year else self.edition(self.year)
            for row in self.review["results"]:
                for side in (1, 2):
                    team = row[side]
                    if team not in clubs:
                        clubs[team] = self.x("INSERT INTO core.teams(name) VALUES(%s) RETURNING id",
                                             (f"Participant {team}",)).fetchone()[0]
                    row[side] = clubs[team]
                day, home, away, hs, gs, key = row[:6]
                if key not in pack["sheets"]:
                    continue
                mid = self.x("""INSERT INTO core.matches(competition_season_id,season_id,source,status,
                                match_date,home_team_id,away_team_id,home_score,away_score)
                                VALUES (%s,%s,'vega','finished',%s,%s,%s,%s,%s) RETURNING id""",
                             (ed, self.year, day, home, away, hs, gs)).fetchone()[0]
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                          VALUES ('match','vega',%s,%s)""", ("league-sheet:" + key, mid))
                self.x("""INSERT INTO core.match_coverage(season_id, match_id)
                          VALUES (%s, %s) ON CONFLICT DO NOTHING""", (self.year, mid))
            for team, (_, provider, key) in self.review.get("external", {}).items():
                if (team, provider, key) in held:
                    continue
                self.x("""INSERT INTO ops.provider_link_conflicts(entity_type,provider,provider_key,entity_id,reason)
                          VALUES ('team',%s,%s,%s,'other_provider')""", (provider, key, clubs[int(team)]))
                held.add((team, provider, key))
            pins = {str(clubs[int(k)]): pin for k, pin in self.review.get("resolved_external", {}).items()}
            self.review["resolved_external"] = pins
            for team, (opta, provider, key) in pins.items():
                if (team, provider, key) in held:
                    continue
                tid = int(team)
                self.link("team", opta, tid)
                self.x("""INSERT INTO ops.identity_baseline_keys VALUES
                          ('team','opta',%s,%s,true,true,false)""", (opta, tid))
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                          VALUES ('team',%s,%s,%s)""", (provider, key, tid))
                self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,
                          candidate_entity_ids,reason,status) VALUES ('team',%s,%s,'Participant',%s,
                          'REEP_STUB_MERGE_CANDIDATE','pending')""", (provider, key, [tid]))
                self.command("--dry-run", mode="restore-league-goals", status="conflict")
                self.command("--entity-type", "team", "--provider", provider, "--provider-key", key,
                             "--action", "link", "--target-id", team, "--resolved-by", "test", mode="resolve-item")
                held.add((team, provider, key))
            with self.subTest(year=self.year):
                plan = self.command("--dry-run", mode="restore-league-goals")
                # Every scoring fixture in the reviewed Icelandic backfill has a list.
                # Compare with the independent results, including the missing sheet case.
                if pack["competition"] == "Icelandic_Premier":
                    scored = {row[5] for row in self.review["results"] if row[3] + row[4]}
                    self.assertSetEqual(set(pack["sheets"]), scored)
                self.assertEqual(plan["matches"], len(pack["sheets"]))
                self.assertEqual(plan["goals"], sum(map(len, pack["sheets"].values())))
                for team, (opta, provider, key) in pins.items():
                    self.assertTrue(any(int(team) in row[1:3] and row[5] in pack["sheets"]
                                        for row in self.review["results"]))
                    for feed, code in ((provider, key), ("opta", opta)):
                        change = """UPDATE core.provider_ids SET is_current=%s WHERE entity_type='team'
                                    AND provider=%s AND provider_key=%s"""
                        self.x(change, (False, feed, code))
                        self.command("--dry-run", mode="restore-league-goals", status="conflict")
                        self.command("--at-most", str(plan["matches"]), "--plan-sha256", plan["plan_sha256"],
                                     mode="restore-league-goals", status="conflict")
                        self.x(change, (True, feed, code))
                        self.x("""INSERT INTO ops.native_identity_conflicts(entity_type,provider,provider_key,batch,proposal)
                                  VALUES ('team',%s,%s,gen_random_uuid(),'{}')""", (feed, code))
                        self.command("--dry-run", mode="restore-league-goals", status="conflict")
                        self.x("""DELETE FROM ops.native_identity_conflicts WHERE entity_type='team'
                                  AND provider=%s AND provider_key=%s""", (feed, code))
                written = self.command("--at-most", str(plan["matches"]), "--plan-sha256", plan["plan_sha256"],
                                       mode="restore-league-goals")
                self.assertEqual(written["updated"], plan["matches"])
                self.assertEqual(self.command("--dry-run", mode="restore-league-goals")["matches"], 0)

    def test_fill_only_bare_results_with_reviewed_halves_and_named_goals(self):
        # A reviewed season may contain a final and ordinary scores. The
        # report must never settle the missing shot, lineup or player feeds.
        self.review["results"][2][3:5] = [1, 0]
        self.review["results"][2][6] = {"playoff": True}
        token = self.command("--dry-run")["plan_sha256"]
        self.command("--at-most", "3", "--plan-sha256", token)
        path = self.base / "vega/sources/data/missing_league_details.json"
        def item(n):
            row = self.review["results"][n]
            return dict(year=self.year, competition=self.review["competition"], sheet=row[5],
                        fixture=sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest())
        first = item(0) | dict(half=[1, 1], interval_source="https://github.com/openfootball/europe/blob/" + "a"*40 + "/croatia/test.txt#L8")
        final = item(2) | dict(goals=[[0, 90, 2, "Winner", "pen"]],
                               article="https://en.wikipedia.org/w/index.php?oldid=12345678",
                               check="https://example.net/report")
        sheets = [first, final]
        def run(*args, **kw):
            path.write_text(json.dumps(sheets))
            return self.command(*args, mode="restore-missing-details", **kw)
        mids = [self.x("SELECT entity_id FROM core.provider_ids WHERE provider_key=%s",
                       ("league-sheet:" + s["sheet"],)).fetchone()[0] for s in sheets]
        def current():
            return self.x("""SELECT home_score,away_score,home_score_ht,away_score_ht,xmin::text
                              FROM core.matches WHERE id=ANY(%s) ORDER BY match_date""", (mids,)).fetchall()

        before = current()
        preview = run("--dry-run")
        self.assertEqual((preview["matches"], preview["goals"], preview["halves"]), (2, 1, 1))
        self.assertEqual(current(), before)
        token = preview["plan_sha256"]
        accept = ("--at-most", "2", "--plan-sha256", token)
        run("--at-most", "1", "--plan-sha256", token, status="over_limit")
        first["half"] = [3, 0]
        run("--dry-run", status="conflict")
        first["half"] = [0, 0]
        run(*accept, status="changed_plan")
        first["half"] = [1, 1]
        final["goals"][0][0] = 1
        run("--dry-run", status="conflict")
        final["goals"][0][0] = 0
        final["article"] = "https://example.net/index.php?oldid=12345678"
        run("--dry-run", status="conflict")
        final["article"] = "https://en.wikipedia.org/w/index.php?oldid=12345678"
        sheets.append(first)
        run("--dry-run", status="conflict")
        sheets.pop()
        self.assertEqual(current(), before)
        self.x("INSERT INTO core.match_coverage(season_id,match_id,lineups) VALUES(%s,%s,'ok') ON CONFLICT (season_id,match_id) DO UPDATE SET lineups='ok'", (self.year,mids[0]))
        run(*accept, status="conflict")
        self.x("UPDATE core.match_coverage SET lineups='pending' WHERE match_id=%s", (mids[0],))
        self.x("UPDATE core.matches SET home_score_ht=2,away_score_ht=1 WHERE id=%s", (mids[0],))
        run(*accept, status="conflict")
        self.x("UPDATE core.matches SET home_score_ht=NULL,away_score_ht=NULL WHERE id=%s", (mids[0],))
        self.x("INSERT INTO core.match_events(season_id,match_id,seq,minute,event_type,team_id) VALUES(%s,%s,1,7,'goal',%s)",
               (self.year,mids[1],self.clubs[3]))
        run("--dry-run", status="conflict")
        self.x("DELETE FROM core.match_events WHERE match_id=%s AND season_id=%s", (mids[1],self.year))
        final.update(half=[1, 0], interval_source=first["interval_source"])
        run("--dry-run", status="conflict")
        final["half"] = [0, 0]
        both = run("--dry-run")
        self.assertEqual(both["halves"], 2)
        token = both["plan_sha256"]
        accept = ("--at-most", "2", "--plan-sha256", token)
        self.assertEqual(run(*accept)["updated"], 2)
        after = current()
        self.assertEqual([x[:4] for x in after], [(2,2,1,1),(1,0,0,0)])
        self.assertEqual(self.x("""SELECT player_name,minute,minute_added,is_penalty,player_id
                                   FROM core.match_events WHERE match_id=ANY(%s) AND season_id=%s""",
                                (mids,self.year)).fetchall(), [("Winner",90,2,True,None)])
        self.assertEqual(run("--dry-run")["matches"], 0)
        self.assertEqual(run(*accept)["updated"], 0)
        self.assertEqual(after, current())

    def test_publish_reviewed_goals_only_for_an_unchanged_result(self):
        token = self.command("--dry-run")["plan_sha256"]
        self.command("--at-most", "3", "--plan-sha256", token)
        path = self.base / "vega/sources/data/league_goals.json"
        report = self.review["results"][0][5]
        goals = [[0, 9, 0, "Home", None], [1, 45, 2, "Defender", "og"],
                 [1, 47, 0, "Away", "pen"], [0, 90, 1, "Home", None]]
        sheet = dict(competition=self.review["competition"], year=self.year,
                     source=f"https://www.rsssf.org/tablesi/ijs{self.year}.html",
                     credit="Denis Polsinelli et RSSSF", sheets={report: goals})

        def run(*args, **kw):
            path.write_text(json.dumps([sheet]))
            return self.command(*args, mode="restore-league-goals", **kw)

        m, = self.x("SELECT id FROM core.matches WHERE home_score=2 AND away_score=2 AND source='vega'").fetchone()
        self.x("INSERT INTO core.match_coverage(season_id,match_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (self.year,m))
        run("--dry-run", status="conflict")
        self.review["competition"] = sheet["competition"] = "Icelandic_Premier"
        self.x("""UPDATE core.provider_ids SET provider_key='Icelandic_Premier'
                  WHERE entity_type='competition' AND entity_id=%s AND provider='opta'""", (self.cid,))
        self.x("INSERT INTO core.countries(code) VALUES ('ISL') ON CONFLICT DO NOTHING")
        self.x("UPDATE core.competitions SET name='Besta deild',country_code='ISL' WHERE id=%s", (self.cid,))
        self.x("UPDATE core.matches SET home_score_ht=0,away_score_ht=0 WHERE id=%s", (m,))
        run("--dry-run", status="conflict")
        self.x("UPDATE core.matches SET home_score_ht=1,away_score_ht=1 WHERE id=%s", (m,))
        self.x("DELETE FROM core.match_coverage WHERE match_id=%s", (m,))
        before = self.state()
        proof = run("--dry-run")
        self.assertEqual((proof["matches"], proof["goals"], proof["updated"]), (1, 4, 0))
        accept = ("--at-most", "1", "--plan-sha256", proof["plan_sha256"])
        run(status="invalid_scope")
        for field, invalid in (("credit", ""), ("source", "https://example.org/1"), ("competition", "Allsvenskan")):
            saved = sheet[field]
            sheet[field] = invalid
            run(*accept, status="conflict")
            sheet[field] = saved
        run("--at-most", "1", "--plan-sha256", "0" * 64, status="changed_plan")
        for idx, value in ((0, 1), (1, 92), (2, 1), (3, ""), (4, "invalid")):
            old = goals[0][idx]
            goals[0][idx] = value
            run(*accept, status="conflict")
            goals[0][idx] = old
        goals[0][3] = "Changed name"
        run(*accept, status="changed_plan")
        goals[0][3] = "Home"
        self.assertEqual(self.state(), before)
        self.x("UPDATE core.matches SET home_score=4 WHERE id=%s", (m,))
        run(*accept, status="conflict")
        self.x("UPDATE core.matches SET home_score=2 WHERE id=%s", (m,))
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'events','opta')", (m,))
        run(*accept, status="conflict")
        self.x("DELETE FROM ops.family_provenance WHERE match_id=%s", (m,))
        self.assertEqual(run(*accept)["updated"], 1)
        a, b = self.clubs[:2]
        rows = self.x("""SELECT team_id,player_name,player_id,minute,minute_added,period,score_home,score_away,
                         is_own_goal,is_penalty FROM core.match_events WHERE season_id=%s AND match_id=%s ORDER BY seq""",
                      (self.year,m)).fetchall()
        self.assertEqual(rows, [
            (b, "Home", None, 9, None, "first_half", 1, 0, False, False),
            (a, "Defender", None, 45, 2, "first_half", 1, 1, True, False),
            (a, "Away", None, 47, None, "second_half", 1, 2, False, True),
            (b, "Home", None, 90, 1, "second_half", 2, 2, False, False),
        ])
        self.assertEqual(self.x("""SELECT c.events,c.lineups,c.team_stats,p.provider
                       FROM core.match_coverage c JOIN ops.family_provenance p USING (match_id)
                       WHERE match_id=%s AND p.family='events'""",(m,)).fetchone(), ("ok","pending","pending","vega"))
        before = self.state()
        self.assertEqual(run("--dry-run")["matches"], 0)
        self.assertEqual(run(*accept)["updated"], 0)
        self.assertEqual(self.state(), before)
        self.x("UPDATE core.match_events SET player_name='Someone else' WHERE season_id=%s AND match_id=%s", (self.year,m))
        run(*accept, status="conflict")

    def test_limit_snapshot_preserved_booking_award_shootout_and_no_op(self):
        before = self.state()
        proof = self.command("--dry-run")
        self.assertEqual((proof["matches"], proof["updated"]), (3, 0))
        token = proof["plan_sha256"]
        self.command("--at-most", "2", "--plan-sha256", token, status="over_limit")
        self.command("--at-most", "3", "--plan-sha256", "f" * 64, status="changed_plan")
        self.assertEqual(self.state(), before)
        self.assertEqual(self.command("--at-most", "3", "--plan-sha256", token)["updated"], 3)
        rows = self.x("""SELECT status, home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                    home_penalty_score,away_penalty_score,kickoff_at,home_score_ht FROM core.matches
                    WHERE source='vega' ORDER BY match_date""").fetchall()
        self.assertEqual(
            rows,
            [
                ("finished", 2, 2, *([None] * 8)),
                ("awarded", 0, 3, *([None] * 8)),
                ("finished", 1, 1, 0, 0, 1, 1, 4, 3, None, None),
            ],
        )
        self.assertEqual(
            self.x("SELECT home_score FROM core.matches WHERE id=%s", (self.original[-1][0],)).fetchone(), (2,)
        )
        self.assertEqual(self.x("SELECT count(*) FROM core.match_coverage").fetchone(), (2,))
        after = self.state()
        self.assertNotEqual(before[-1], after[-1])
        self.assertNotEqual(before[-2], after[-2])
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.command("--at-most", "3", "--plan-sha256", token)["updated"], 0)
        self.assertEqual(self.state(), after)
        self.x("UPDATE core.matches SET away_penalty_score=2 WHERE away_penalty_score=3")
        self.command("--dry-run", status="conflict")

    def test_unrelated_change_open_edition_or_owner_conflict_aborts(self):
        self.x("UPDATE core.competition_seasons SET is_current=true WHERE id=%s", (self.ed,))
        self.command("--dry-run", status="conflict")
        self.x("UPDATE core.competition_seasons SET is_current=false WHERE id=%s", (self.ed,))
        self.x("UPDATE core.matches SET home_score=3 WHERE id=%s", (self.original[0][0],))
        self.command("--dry-run", status="conflict")
        self.x("UPDATE core.matches SET home_score=1 WHERE id=%s", (self.original[0][0],))
        self.x(
            """INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason,status)
                VALUES ('team','opta','C','same',%s,'duplicate','pending')""",
            ([self.clubs[2]],),
        )
        self.command("--dry-run", status="conflict")

    def test_future_or_double_booking_unsafe_scores_and_protected_match(self):
        row = self.review["results"][-1]
        for field, value in (
            (0, "2999-01-01"),
            (0, self.review["results"][1][0]),
            (3, -1),
            (5, "http://example.org/9"),
            (6, {"regular": [1, 1], "pens": [4, 4]}),
            (6, {"regular": [1, 0]}),
        ):
            old = row[field]
            row[field] = value
            self.command("--dry-run", status="conflict")
            row[field] = old
        self.x("UPDATE core.matches SET home_score_ht=0 WHERE id=%s", (self.original[-1][0],))
        self.command("--dry-run", status="conflict")

    def test_guest_requires_two_subsequent_rosters_and_stable_native_ownership(self):
        guest = self.clubs[-1]
        self.review["guest"] = [guest, "E"]
        self.review["results"][-1][1] = guest
        for year in (self.year + 1, self.year + 2):
            self.command("--dry-run", status="conflict")
            Store(self.db).season(f"{year}/{year + 1}")
            self.register(guest, self.edition(year))
        proof = self.command("--dry-run")
        self.command("--at-most", "3", "--plan-sha256", proof["plan_sha256"])
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.x("SELECT count(*) FROM core.team_seasons WHERE team_id=%s", (guest,)).fetchone(), (3,))

    def extend_calendar(self, a, b):
        for day in range(10, 18):
            when = date(self.year, 3, day)
            mid = self.x(
                """INSERT INTO core.matches(competition_season_id,season_id,source,status,match_date,
                        home_team_id,away_team_id,home_score,away_score)
                        VALUES(%s,%s,'opta','finished',%s,%s,%s,2,1) RETURNING id""",
                (self.ed, self.year, when, a, b),
            ).fetchone()[0]
            self.link("match", f"m{day}", mid)
            self.original.append([mid, str(when), "finished", a, b, 2, 1, None, None])
        self.review["native"] = sha256(json.dumps(self.original, separators=(",", ":")).encode()).hexdigest()

    def test_confirmed_merged_team_keeps_its_results_without_reassigning_a_key(self):
        a, b = self.clubs[:2]
        stub = self.x("INSERT INTO core.teams(name,merged_into) VALUES('Old A',%s) RETURNING id", (a,)).fetchone()[0]
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('team','uefa','1234',%s)""", (a,))
        self.x("""INSERT INTO ops.identity_baseline_keys VALUES ('team','opta','A',%s,true,true,false)""", (a,))
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,
                    candidate_entity_ids,reason,status)
                  VALUES ('team','uefa','1234','Old A',%s,'REEP_STUB_MERGE_CANDIDATE','pending')""", ([stub, a],))
        self.extend_calendar(a, b)
        self.review["external"] = {str(a): ["A", "uefa", "1234"]}
        plan = self.command("--dry-run")
        self.assertEqual(self.command("--at-most", "3", "--plan-sha256", plan["plan_sha256"])["updated"], 3)
        self.review["resolved_external"] = self.review.pop("external")
        args = ("--entity-type", "team", "--provider", "uefa", "--provider-key", "1234",
                "--action", "link", "--target-id", str(a), "--resolved-by", "test")
        keys = self.state()[1]
        self.assertEqual(self.command(*args, "--dry-run", mode="resolve-item")["key_mode"], "already_bound")
        self.command("--dry-run", status="conflict")
        linked = self.command(*args, mode="resolve-item")
        self.assertEqual((linked["key_mode"], linked["resolved_entity_id"]), ("already_bound", a))
        self.assertEqual(self.state()[1], keys)
        self.assertEqual(self.command("--dry-run")["matches"], 0)

        self.x("""INSERT INTO ops.native_identity_conflicts(entity_type,provider,provider_key,batch,proposal)
                  VALUES ('team','uefa','1234',gen_random_uuid(),'{}')""")
        self.command("--dry-run", status="conflict")
        self.x("DELETE FROM ops.native_identity_conflicts WHERE entity_type='team' AND provider='uefa'")
        self.review["resolved_external"][str(a)][2] = "5678"
        self.command("--dry-run", status="conflict")
        self.review["resolved_external"][str(a)][2] = "1234"
        self.x("""UPDATE core.provider_ids SET is_current=false
                  WHERE entity_type='team' AND provider='uefa' AND provider_key='1234'""")
        self.command("--dry-run", status="conflict")
        self.x("""UPDATE core.provider_ids SET is_current=true
                  WHERE entity_type='team' AND provider='uefa' AND provider_key='1234'""")
        self.x("""INSERT INTO ops.provider_link_conflicts(entity_type,provider,provider_key,entity_id,reason)
                  VALUES ('team','uefa','1234',%s,'other_owner')""", (a,))
        self.command("--dry-run", status="conflict")

    def test_only_a_pinned_unrelated_provider_warning_on_an_established_participant(self):
        a, b = self.clubs[:2]
        self.review["external"] = {str(a): ["A", "transfermarkt", "1234"]}
        self.x(
            """INSERT INTO ops.provider_link_conflicts(entity_type,provider,provider_key,entity_id,reason)
                   VALUES ('team','transfermarkt','1234',%s,'other_provider')""",
            (a,),
        )
        self.x("""INSERT INTO ops.identity_baseline_keys VALUES ('team','opta','A',%s,true,true,false)""", (a,))
        self.command("--dry-run", status="conflict")
        self.extend_calendar(a, b)
        self.assertEqual(self.command("--dry-run")["matches"], 3)
        self.x(
            """INSERT INTO ops.provider_link_conflicts(entity_type,provider,provider_key,entity_id,reason)
                   VALUES ('team','opta','A',%s,'other_owner')""",
            (a,),
        )
        self.command("--dry-run", status="conflict")

    def test_changed_evidence_does_not_use_an_old_plan_or_claim_someone_elses_sheet(self):
        proof = self.command("--dry-run")
        row = self.review["results"][0]
        row[5] = "https://example.org/correction"
        self.command("--at-most", "3", "--plan-sha256", proof["plan_sha256"], status="changed_plan")
        self.x(
            """INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES('match','vega',%s,%s)""",
            ("league-sheet:" + row[5], self.original[1][0]),
        )
        self.command("--dry-run", status="conflict")

    def test_returning_provider_can_confirm_an_added_result_without_changing_the_review(self):
        from vega.panna.reconcile import reconcile_matches

        proof = self.command("--dry-run")
        self.command("--at-most", "3", "--plan-sha256", proof["plan_sha256"])
        fixture = dict(
            match_id="confirmed",
            competition="Croatian_HNL",
            season_id=self.year,
            season_raw=f"{self.year}/{self.year + 1}",
            match_date=date(self.year, 3, 9),
            match_status="Played",
            home_team_id="D",
            away_team_id="B",
            home_team="D",
            away_team="B",
            home_score=1,
            away_score=1,
            home_score_ht=None,
            away_score_ht=None,
            attendance=None,
        )
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            reconcile_matches(
                self.db, [fixture], {"Croatian_HNL": self.cid}, dict(zip("ABCDE", self.clubs)), {self.year}
            )
        self.assertEqual(
            self.x("""SELECT status,source FROM core.matches m JOIN core.provider_ids p
                         ON p.entity_type='match' AND p.entity_id=m.id AND p.provider='opta'
                         AND p.provider_key='confirmed' AND p.is_current""").fetchall(),
            [("finished", "vega")],
        )
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.x("UPDATE core.matches SET source='opta' WHERE home_penalty_score=4")
        self.command("--dry-run", status="conflict")

    def test_decider_stays_out_of_the_round_robin(self):
        self.review["results"][-1][-1]["playoff"] = True
        proof = self.command("--dry-run")
        self.command("--at-most", "3", "--plan-sha256", proof["plan_sha256"])
        self.assertEqual(self.x("SELECT has_playoff FROM core.matches WHERE home_penalty_score=4").fetchone(), (True,))
        self.x("UPDATE core.matches SET has_playoff=false WHERE home_penalty_score=4")
        self.command("--dry-run", status="conflict")

    def test_an_archive_link_appeared_after_the_dry_run(self):
        proof = self.command("--dry-run")
        h, a = self.clubs[3], self.clubs[2]
        day = date(self.year, 3, 8)
        cid = self.x("INSERT INTO core.competitions(name,kind) VALUES ('History','league') RETURNING id").fetchone()[0]
        other = self.x(
            """INSERT INTO core.competition_seasons(competition_id,season_id,is_current,archive_key)
                      VALUES(%s,%s,false,'old') RETURNING id""",
            (cid, self.year),
        ).fetchone()[0]
        mid = self.x(
            """INSERT INTO core.matches(competition_season_id,season_id,source,status,match_date,
                    home_team_id,away_team_id,home_score,away_score,archive_key)
                    VALUES(%s,%s,'vega','finished',%s,%s,%s,0,3,'old-game') RETURNING id""",
            (other, self.year, day, h, a),
        ).fetchone()[0]
        self.x(
            """INSERT INTO core.league_match_links VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,3,'finished')""",
            (mid, self.year, self.ed, other, h, a, h, a, day),
        )
        before = self.state()
        self.command("--at-most", "3", "--plan-sha256", proof["plan_sha256"], status="conflict")
        self.assertEqual(self.state(), before)
