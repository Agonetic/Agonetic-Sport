"""Run a bounded cup final correction through the command, public reader and ordinary reloader."""
import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")
PREFIX = "engsoccerdata/leaguecup/all/"
# Real preimages. Each regulation score is the current (too early) total.
CASES = (
    (563541, 1999, 3028, 135, "1999-10-12", "3", 5400,
     (6042, "Wimbledon", "Wimbledon", True), (733, "Sunderland", "Sunderland AFC", False), (1, 1),
     (("Danny Dichio", 67, 0, 1), ("Carl Cort", 69, 1, 1), ("Carl Cort", 104, 2, 1),
      ("Carl Cort", 111, 3, 1), ("Kevin Ball", 120, 3, 2)), (None, None)),
    (579706, 2001, 3091, 34, "2001-08-21", "1", 6682,
     (984, "York City", "York City FC", True), (964, "Crewe Alexandra", "Crewe Alexandra FC", True), (1, 1),
     (("Colin Little", 5, 0, 1), ("Lee Bullock", 32, 1, 1),
      ("Chris Brass", 108, 2, 1), ("Marc Richards", 112, 2, 2)), (5, 6)),
    (649190, 2010, 4824, 40, "2010-08-24", "2", 6866,
     (964, "Crewe Alexandra", "Crewe Alexandra FC", True), (664, "Ipswich Town", "Ipswich Town FC", True), (0, 0),
     (("David Norris", 101, 0, 1),), (None, None)),
)


def seed(db, cases):
    x = db.execute
    with db.transaction():
        for mid, sid, eid, index, day, rnd, pos, home, away, regular, goals, _ in cases:
            Store(db).season(f"{sid}/{sid+1}")
            x("INSERT INTO core.competitions(id,name) VALUES (%s,'League Cup') ON CONFLICT DO NOTHING", (eid,))
            x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,archive_key,archive_name,
                        archive_country,archive_position)
                 VALUES (%s,%s,%s,%s,%s,'League Cup','Angleterre',0) ON CONFLICT DO NOTHING""",
              (eid, eid, sid, f"{sid}/{sid+1}", PREFIX + str(sid)))
            rid = x("""INSERT INTO core.rounds(competition_season_id,name) VALUES (%s,%s)
                       ON CONFLICT(competition_season_id,name) DO UPDATE SET name=EXCLUDED.name RETURNING id""",
                    (eid, rnd)).fetchone()[0]
            for tid, label, name, current in (home, away):
                x("INSERT INTO core.teams(id,name) VALUES (%s,%s) ON CONFLICT DO NOTHING", (tid, name))
                x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                     VALUES ('team','vega',%s,%s,%s) ON CONFLICT DO NOTHING""",
                  ("archive:angleterre:" + archives.normalize(label), tid, current))
                if not current:
                    x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                         VALUES ('team','opta',%s,%s) ON CONFLICT DO NOTHING""", (str(tid), tid))
            x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                      home_team_id,home_team_name,away_team_id,away_team_name,home_score,away_score,archive_position,round_id)
                 VALUES (%s,%s,%s,%s,%s,'finished','engsoccerdata',%s,%s,%s,%s,%s,%s,%s,%s)""",
              (mid, sid, eid, f"r:{PREFIX}{sid}:{index}", day, *home[:2], *away[:2], *regular, pos, rid))
            last = 0
            for seq, (player, minute, h, a) in enumerate(goals):
                x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,team_id,source_minute,
                          minute,player_name,score_home,score_away) VALUES (%s,%s,%s,'goal',%s,%s,%s,%s,%s,%s)""",
                  (sid, mid, seq, home[0] if h > last else away[0], str(minute), minute, player, h, a))
                last = h


def incoming(case):
    _, sid, _, index, day, rnd, _, home, away, regular, goals, _ = case
    records, last = [], 0
    for player, minute, h, a in goals:
        records.append(dict(player=player, side="home" if h > last else "away", minute=str(minute), score=[h, a]))
        last = h
    return dict(key=f"r:{PREFIX}{sid}:{index}", competitionId=PREFIX + str(sid), country="Angleterre",
                competition="League Cup", date=day, round=rnd, team1=home[1], team2=away[1],
                score=list(regular), source={"final": list(regular)}, goals=records, notes=[])


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ArchiveCupFinalsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive corrections database required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)

    def setUp(self):
        self.x = self.db.execute
        self.x("""TRUNCATE core.matches,core.rounds,core.competition_seasons,core.competitions,core.provider_ids,
                           core.teams,ops.resource_versions RESTART IDENTITY CASCADE""")
        seed(self.db, CASES)

    def cli(self, *args, status="ok"):
        options = "-c%20role%3Dvega_collect"
        if "--dry-run" in args:
            options += "%20-c%20default_transaction_read_only%3Don"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-archive-cup-finals", *args],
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
                              "core.rounds", "core.competition_seasons", "ops.resource_versions")]

    def replay(self, case, mutate=None):
        m = incoming(case)
        if mutate:
            mutate(m)
        data = dict(matches=[m], competitions=[dict(id=m["competitionId"], name="League Cup", country="Angleterre")])
        with self.db.transaction():
            out = archives._season(self.db, f"{case[1]}/{case[1]+1}", data, archives.provider_of, {}, {}, write=True)
        self.assertIsNone(out["refused"])
        return out

    def test_preview_commit_read_and_replay(self):
        before = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual((plan["matches"], plan["known"], plan["absent"], plan["shootouts"],
                          plan["regulation"], plan["extra_time"], plan["updated"]), (3, 0, 102, 1, 3, 3, 0))
        token = plan["plan_sha256"]
        self.cli("--plan-sha256", token, "--at-most", "2", status="plan_changed")
        self.cli("--plan-sha256", token, "--at-most", "106", status="invalid_scope")
        self.cli("--dry-run", "--at-most", "3", status="invalid_scope")
        self.cli("--dry-run", "--season", "2010", status="invalid_scope")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.cli("--plan-sha256", token, "--at-most", "3")["updated"], 3)
        after = self.snapshot()
        self.assertEqual(before[1:-1], after[1:-1])
        self.assertEqual({row["resource_id"] for _, row in after[-1] if row["resource_kind"] == "archive_season"},
                         {case[1] for case in CASES})
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            for mid, _, _, _, _, _, _, home, away, regular, goals, kicks in CASES:
                row = self.x("""SELECT team1,team2,home_score,away_score,home_score_90,away_score_90,home_score_et,
                                away_score_et,home_penalty_score,away_penalty_score,decided_on_penalties
                                FROM api.archive_matches WHERE match_id=%s""", (mid,)).fetchone()
                self.assertEqual(row, (home[1], away[1], *goals[-1][2:], *regular, *goals[-1][2:], *kicks, None))
        self.cli("--plan-sha256", token, "--at-most", "3", status="plan_changed")
        for case in CASES:
            out = self.replay(case)
            self.assertEqual((out["wrote"], out["matches"]), (False, []))
        changed = self.replay(CASES[1], lambda m: m["goals"][-1].update(player="Another player"))
        self.assertEqual(changed["matches"][0]["class"], "held")
        again = self.cli("--dry-run")
        self.assertEqual((again["matches"], again["known"]), (0, 3))
        self.assertEqual(self.cli("--plan-sha256", again["plan_sha256"], "--at-most", "1")["updated"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_protect_reloads_before_review(self):
        before = self.snapshot()
        for change in (lambda m: m.update(team1="Another club", round="New round"),
                       lambda m: m["goals"][0].update(minute="66"),
                       lambda m: m["goals"].pop(),
                       lambda m: m.update(date="1999-10-11"),
                       lambda m: m.update(score=[3, 2], source={"final": [3, 2]})):
            with self.subTest(change=change):
                out = self.replay(CASES[0], change)
                self.assertEqual(out["matches"][0]["class"], "held")
                self.assertEqual(before, self.snapshot())

    def test_reject_incomplete_or_reassigned_preimages(self):
        plan = self.cli("--dry-run")
        self.x("DELETE FROM core.match_events WHERE season_id=1999 AND match_id=563541 AND seq=4")
        self.x("UPDATE core.provider_ids SET entity_id=733 WHERE entity_type='team' AND provider='vega' AND entity_id=984")
        self.x("UPDATE core.matches SET away_score=1 WHERE id=649190")
        before = self.snapshot()
        self.cli("--at-most", "3", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        new = self.cli("--dry-run")
        self.assertEqual((new["matches"], new["known"], sum(new["held"].values())), (0, 0, 3))
        self.assertEqual(before, self.snapshot())

    def test_revision_and_clock_drift_invalidate_even_restored_fields(self):
        token = self.cli("--dry-run")["plan_sha256"]
        self.x("UPDATE core.match_events SET minute=minute WHERE season_id=2001 AND match_id=579706 AND seq=1")
        self.cli("--at-most", "3", "--plan-sha256", token, status="plan_changed")
        self.x("UPDATE core.matches SET status='postponed' WHERE id=563541")
        self.x("UPDATE core.match_events SET minute_added=1 WHERE season_id=2001 AND match_id=579706 AND seq=1")
        self.x("UPDATE core.matches SET home_penalty_score=2 WHERE id=649190")
        new = self.cli("--dry-run")
        self.assertEqual((new["matches"], sum(new["held"].values())), (0, 3))
