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
    mode = "repair-archive-cup-finals"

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
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", self.mode, *args],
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


# The independent first leg is a read-only witness. The two titles have
# different failure modes, an aggregate tie and an unusable 0:0 label.
LEGS = (
    (422221, 1971, 2536, "g:dfb-pokal:1972-06-10:345", 20, "Coupe d’Allemagne", "Allemagne",
     (735, "FC Schalke 04", "FC Schalke 04"), (545, "1. FC Köln", "1. FC Köln"),
     "FC Schalke 04 vs. 1. FC Köln 6:5 i.E.", 1400,
     (
         ("Klaus Fischer", "15", 1, 0),
         ("Rolf Rüssmann", "32", 2, 0),
         ("Klaus Scheer", "41", 3, 0),
         ("Hannes Löhr", "42", 3, 1),
         ("Hannes Löhr", "59", 3, 2),
         ("Helmut Kremers", "83", 4, 2),
         ("Helmut Kremers", "90", 5, 2),
     )),
    (422234, 1971, 2536, "g:dfb-pokal:1972-05-30:344", 33, "Coupe d’Allemagne", "Allemagne",
     (545, "1. FC Köln", "1. FC Köln"), (735, "FC Schalke 04", "FC Schalke 04"),
     "1. FC Köln vs. FC Schalke 04 4:1", 1392,
     (
         ("Klaus Fischer", "15", 0, 1),
         ("Bernd Cullmann", "52", 1, 1),
         ("Hannes Löhr", "67", 2, 1),
         ("Wolfgang Overath", "72", 3, 1),
         ("Hannes Löhr", "85", 4, 1),
     )),
    (21433, 2019, 412, "g:esp-copa-del-rey:2020-01-11:1420", 4395, "Coupe du Roi", "Espagne",
     (4468, "Marbella FC", "Marbella FC"), (461, "Real Valladolid", "Real Valladolid CF"),
     "Marbella FC vs. Real Valladolid 0:0 i.E.", 7081,
     (
         ("Paulo Vitor", "39", 1, 0),
         ("Enes Ünal", "86", 1, 1),
     )),
)


@unittest.skipUnless(DSN, "requires a disposable local archive corrections DB")
class ArchiveCupLegsTest(unittest.TestCase):
    mode = "repair-archive-cup-legs"
    cli = ArchiveCupFinalsTest.cli
    snapshot = ArchiveCupFinalsTest.snapshot

    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive corrections database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = x = self.db.execute
        with self.db.transaction():
            for mid, sid, ed, key, pos, title, country, home, away, label, _, goals in LEGS:
                x("INSERT INTO core.seasons(id,label) VALUES(%s,%s) ON CONFLICT DO NOTHING", (sid, f"{sid}/{sid+1}"))
                x("SELECT core.ensure_season_partitions(%s)", (sid,))
                x("INSERT INTO core.competitions(id,name) VALUES(%s,%s) ON CONFLICT DO NOTHING", (ed, title))
                x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,archive_key,
                      archive_name,archive_country,archive_position)
                      VALUES(%s,%s,%s,%s,%s,%s,%s,0) ON CONFLICT DO NOTHING""",
                  (ed, ed, sid, f"{sid}/{sid+1}", key.rsplit(":", 2)[0], title, country))
                for team, spelling, name in (home, away):
                    x("INSERT INTO core.teams(id,name) VALUES(%s,%s) ON CONFLICT DO NOTHING", (team, name))
                    x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                         VALUES('team','vega',%s,%s) ON CONFLICT DO NOTHING""",
                      (f"archive:{archives.normalize(country)}:{archives.normalize(spelling)}", team))
                x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,archive_position,
                      match_date,status,source,home_team_id,home_team_name,away_team_id,away_team_name,
                      home_score,away_score,decided_on_penalties)
                      VALUES(%s,%s,%s,%s,%s,%s,'finished','worldclub',%s,%s,%s,%s,%s,%s,%s)""",
                  (mid, sid, ed, key, pos, key.split(":")[2], *home[:2], *away[:2],
                   *goals[-1][2:], True if "i.E." in label else None))
                last = 0
                for seq, (player, minute, h, a) in enumerate(goals):
                    x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,team_id,source_minute,
                          minute,player_name,score_home,score_away) VALUES(%s,%s,%s,'goal',%s,%s,%s,%s,%s,%s)""",
                      (sid, mid, seq, home[0] if h > last else away[0], minute, int(minute), player, h, a))
                    last = h

    def reload(self, season, change=None):
        rows = []
        for mid, sid, _, key, _, title, country, home, away, label, first, goals in LEGS:
            if sid != season:
                continue
            events, last = [], 0
            for index, (player, clock, h, a) in enumerate(goals):
                events.append(dict(player=player, side="home" if h > last else "away", minute=clock,
                                   score=[h, a], match=label, sourceRow=first+index,
                                   sourceFile=key.split(":")[1]+".csv.gz"))
                last = h
            rows.append(dict(key=key, competitionId=key.rsplit(":", 2)[0], competition=title, country=country,
                             date=key.split(":")[2], team1=home[1], team2=away[1], score=list(goals[-1][2:]),
                             notes=["tirs au but"] if "i.E." in label else [], goals=events))
        if change:
            change(rows)
        first = rows[0]
        data = dict(matches=rows, competitions=[dict(id=first["competitionId"], name=first["competition"],
                                                      country=first["country"])])
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            result = archives._season(self.db, f"{season}/{season+1}", data, archives.provider_of, {}, {}, write=True)
        self.assertIsNone(result["refused"])
        return result

    def test_legs_keep_unrelated_qualifiers_and_never_promote_the_witness(self):
        x = self.x
        x("INSERT INTO core.competitions(id,name) VALUES (413,'Europa League')")
        x("""INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label,archive_key,archive_name,
               archive_country,archive_position) VALUES(413,413,2019,'2019/2020','g:europa-league','Europa League','Europe',1)""")
        x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,archive_position,match_date,
               status,source,home_team_name,away_team_name,home_score,away_score,revision)
             VALUES(19869,2019,413,'g:europa-league:2020-02-27:1985',2831,'2020-02-27','finished','worldclub',
                    'İstanbul Başakşehir','Sporting CP',4,1,2)""")
        x("UPDATE core.matches SET revision=revision+1 WHERE id=422234")
        x("""CREATE TEMP TABLE protected AS SELECT xmin::text AS original,* FROM core.matches WHERE id<>21433""")
        preview = self.cli("--dry-run")
        self.assertEqual((preview["matches"], preview["known"], sum(preview["held"].values())), (1, 0, 1))
        self.assertEqual(self.cli("--at-most", "1", "--plan-sha256", preview["plan_sha256"])["updated"], 1)
        self.assertEqual(x("""(TABLE protected EXCEPT ALL SELECT xmin::text,* FROM core.matches WHERE id<>21433)
                          UNION ALL (SELECT xmin::text,* FROM core.matches WHERE id<>21433 EXCEPT ALL TABLE protected)""").fetchall(), [])
        self.assertEqual(x("SELECT id FROM core.matches WHERE home_penalty_score IS NOT NULL").fetchall(), [(21433,)])

    def test_legs_local_command_locks_the_preview_and_fills_only_published_clocks(self):
        x = self.x
        x("""CREATE FUNCTION core.keep_legs() RETURNS trigger LANGUAGE plpgsql
             AS $$ BEGIN RAISE EXCEPTION 'No authority over scores, actors or identities'; END $$""")
        x("""CREATE TRIGGER keep_legs BEFORE UPDATE OF home_score,away_score,decided_on_penalties,status,
             source,home_team_id,away_team_id,archive_key ON core.matches
             FOR EACH ROW EXECUTE FUNCTION core.keep_legs()""")
        x("""CREATE TEMP TABLE untouched AS SELECT xmin::text AS original,* FROM core.matches WHERE id=422234""")
        original = self.snapshot()
        for year in (1971, 2019):
            self.assertFalse(self.reload(year)["wrote"])
        preview = self.cli("--dry-run")
        self.assertEqual(self.snapshot(), original)
        self.assertEqual((preview["matches"], preview["known"], preview["held"], preview["absent"]), (2, 0, {}, 0))
        self.assertEqual((preview["regulation"], preview["extra_time"], preview["shootouts"]), (2, 2, 2))
        token = preview["plan_sha256"]
        self.cli("--dry-run", "--season", "1971", status="invalid_scope")
        self.cli("--at-most", "1", "--plan-sha256", token, status="plan_changed")
        self.cli("--at-most", "2", "--plan-sha256", "0" * 64, status="plan_changed")
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(self.cli("--at-most", "2", "--plan-sha256", token)["updated"], 2)
        with self.db.transaction():
            x("SET LOCAL ROLE vega_read")
            public = x("""SELECT match_id,home_score,away_score,home_score_90,away_score_90,home_score_et,
                       away_score_et,home_penalty_score,away_penalty_score,decided_on_penalties
                       FROM api.archive_matches WHERE season_id IN (1971,2019) ORDER BY match_id""").fetchall()
        self.assertEqual(public, [(21433, 1, 1, 1, 1, 1, 1, 1, 4, True),
                                  (422221, 5, 2, 5, 2, 5, 2, 6, 5, True),
                                  (422234, 4, 1) + (None,) * 7])
        self.assertEqual(x("""(TABLE untouched EXCEPT ALL SELECT xmin::text,* FROM core.matches WHERE id=422234)
                            UNION ALL (SELECT xmin::text,* FROM core.matches WHERE id=422234 EXCEPT ALL TABLE untouched)""").fetchall(), [])
        self.assertEqual(x("SELECT count(*) FROM core.shots WHERE season_id IN (1971,2019)").fetchone(), (0,))
        self.assertEqual(self.snapshot()[1:-1], original[1:-1])
        self.assertEqual(x("""SELECT resource_id FROM ops.resource_versions WHERE resource_kind='archive_season'
                              ORDER BY resource_id""").fetchall(), [(1971,), (2019,)])
        after = self.snapshot()
        for year in (1971, 2019):
            self.assertFalse(self.reload(year)["wrote"])
        known = self.cli("--dry-run")
        self.assertEqual((known["matches"], known["known"], known["held"]), (0, 2, {}))
        self.cli("--at-most", "2", "--plan-sha256", token, status="plan_changed")
        self.assertEqual(self.snapshot(), after)

    def test_legs_replay_checks_the_origin_and_is_safe_before_binding_any_club(self):
        old = self.snapshot()
        for year, change in (
                (1971, lambda rows: rows[0].update(team2="Different", round="New round")),
                (1971, lambda rows: rows[1]["goals"][0].update(minute="14")),
                (2019, lambda rows: rows[0]["goals"][0].update(match="Changed title 0:0 i.E.")),
                (2019, lambda rows: rows[0]["goals"][0].update(sourceRow=7080))):
            with self.subTest(year=year, change=change):
                result = self.reload(year, change)
                self.assertEqual([m["class"] for m in result["matches"]], ["held"])
                self.assertEqual(self.snapshot(), old)
        self.assertFalse(self.reload(1971, lambda rows: rows.pop(1))["wrote"])
        self.assertEqual(self.snapshot(), old)

    def test_missing_leg_replay_cannot_recreate_a_club_round_or_match_from_the_old_key(self):
        for mid, year, _, key, *_ in LEGS:
            with self.subTest(mid=mid), self.db.transaction(force_rollback=True):
                self.x("DELETE FROM core.match_events WHERE season_id=%s AND match_id=%s", (year, mid))
                self.x("DELETE FROM core.matches WHERE season_id=%s AND id=%s", (year, mid))
                before = self.snapshot()

                def isolate(rows):
                    rows[:] = [row for row in rows if row["key"] == key]
                    rows[0].update(change)

                for change in ({}, dict(team2="Unverified replacement", round="Unverified round")):
                    with self.subTest(change=change), self.db.transaction(force_rollback=True):
                        result = self.reload(year, isolate)
                        self.assertEqual([r["class"] for r in result["matches"]], ["held"])
                        self.assertFalse(result["wrote"])
                        self.assertEqual(self.snapshot(), before)

    def test_legs_a_stale_witness_invalidates_the_receipt_even_if_the_score_is_restored(self):
        preview = self.cli("--dry-run")
        self.x("UPDATE core.match_events SET minute=minute WHERE season_id=1971 AND match_id=422234 AND seq=3")
        before = self.snapshot()
        self.cli("--at-most", "2", "--plan-sha256", preview["plan_sha256"], status="plan_changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.cli("--dry-run")["matches"], 2)
        for sql in (
                "UPDATE core.matches SET archive_key=NULL WHERE id=422234",
                "UPDATE core.matches SET home_team_id=735,away_team_id=545 WHERE id=422234",
                "UPDATE core.matches SET status='postponed' WHERE id=422234",
                "UPDATE core.matches SET home_score=3 WHERE id=422234",
                "UPDATE core.match_events SET minute=14 WHERE match_id=422234 AND seq=0",
                "UPDATE core.matches SET computed_extra_time=ARRAY[5,2,5,2]::smallint[] WHERE id=422221",
                "UPDATE core.provider_ids SET is_current=false WHERE entity_id=545",
                "INSERT INTO ops.family_provenance(match_id,family,provider) VALUES(422234,'summary','opta')",
                "INSERT INTO ops.family_provenance(match_id,family,provider) VALUES(422221,'summary','pitchapi')",
                "DELETE FROM core.match_events WHERE match_id=422234"):
            with self.subTest(sql=sql), self.db.transaction(force_rollback=True):
                from vega.panna.archive_cup_legs import _plan

                self.x(sql)
                self.x("SET LOCAL ROLE vega_collect")
                before = self.snapshot()
                report, patches, _ = _plan(self.db, lock=True)
                self.assertEqual([p.mid for p in patches], [21433])
                self.assertEqual(report["matches"], 1)
                self.assertTrue(report["held"])
                self.assertEqual(self.snapshot(), before)
