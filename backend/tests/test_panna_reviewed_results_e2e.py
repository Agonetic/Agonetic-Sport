"""Read the deployed command as the collector. No live catalogue or provider requests."""

import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn, role_dsn
from test_panna_halves_e2e import DSN

# Public results from the reviewed reports. Local row identities intentionally differ from production.
BRISTOL = ("ei13493pztgvbe00qg3ulihhw", "5pfqedkme2kabtqhkln35pf3l", "ahm0t06rup1bkd9z0mxl2lmph",
           2021, "2021-11-16", (1, 1, None, None, 4, 3, None, None))
BDIN = ("5i1qr4u0b2tswypqbipfqgi6s", "xo0ez59u85buofcsowdvv6bx", "a4wlpee3xss8dpq53asz12plz",
        2023, "2023-11-18", (1, 1, None, None, None, None, None, None))
KARSIYAKA = ("11us3u5kck7aamhokun5mks9g", "954m72kxgxcclz6616ftz40ol", "8ykca921lgu4v07pejjl6dhxw",
             2024, "2024-10-30", (0, 0, None, None, None, None, None, None))
# Synthetic straight-to-penalties report. No production competition needs
# to stay in the catalogue for this particular regression.
SHOOTOUT = ("directfixture", "directclubhome", "directclubaway",
            2023, "2023-10-04", (0, 0, None, None, None, None, None, None))
PORTO = ("9dzxpcpznr3qrsnii5pnkq710", "66bsnl0zjb7l5akwo00h0y5me", "y24w9got73fwjja30v5fcxk1",
         2026, "2026-11-20", (1, 1, 1, 1, 1, 1, None, None))

# The whole fixture has two current provider identities. These are historical examples,
# including one interruption and one return leg settled after a scoreless extra period.
CAMBRIDGE = ("58p616aj0stbx6ad2edsmq904", "dmz37633qbsvl7gncq5s51yjw", "80jtkz2echk6yyyb9e2595cxr",
             2021, "2022-01-03", (0, 0, 0, 0, 0, 0, None, None))
RANGERS = ("31n1dnpkizs85o8efdfk6nvo4", "cnnku8uihko7u4th0fms4pvg6", "26t6lvlpql4w5wu1ih73qpy36",
           2021, "2022-04-14", (3, 1, 2, 1, None, None, None, None))
MOLDE = ("affinuvv1oan5vkj6y0q0vrpw", "51xekmm31jztuvdliya7idg5d", "45v50owpvshpijizwwlcw4lni",
         2024, "2025-02-20", (0, 1, 0, 1, None, None, 4, 5))
CROATIA = ("6pjywulo227g9olkreqoforxm", "4njsfszcgd9m765d6suktsz2a", "ajab3nmpoltsoeqcuoyi4pwzx",
           2022, "2022-12-09", (1, 1, 0, 0, None, None, 4, 2))
DUAL = {
    CAMBRIDGE: ("League_One", "l_0ahLw8", "t_1MrEvG", "t_107Djm", "m_2Fyfcj"),
    RANGERS: ("UEL", "l_38d9HA", "t_0TPUj3", "t_2kXart", "m_1vTihW"),
    MOLDE: ("Conference_League", "l_2WZ2tt", "t_4YIcUe", "t_14EJ9t", "m_1iXIQJ"),
    CROATIA: ("World_Cup", "l_1XLtP0", "t_26dFyq", "t_3PHH2o", "m_1aB0YO"),
}


@unittest.skipUnless(DSN, "local test database")
class ReviewedResults(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError("local test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.x("INSERT INTO core.countries(code) VALUES('FRA') ON CONFLICT DO NOTHING")

    def game(self, sample):
        key, h, a, season, day, scores = sample
        if sample == SHOOTOUT and not hasattr(self, "source"):
            from pathlib import Path
            from tempfile import TemporaryDirectory
            from unittest.mock import patch
            from vega.panna import reviewed_results
            work = TemporaryDirectory()
            self.addCleanup(work.cleanup)
            self.source = Path(work.name) / "reports.json"
            reports = json.loads(reviewed_results._SOURCE.read_text())
            reports.append(dict(match=key, date=day, season=season, clubs=[h, a], competition="Test_Cup",
                                before=["0-0", None, None, None], result=["0-0", "0-0", None, "2-4"],
                                sources=["https://example.org/cup"]))
            self.source.write_text(json.dumps(reports))
            self.enterContext(patch.object(reviewed_results, "_SOURCE", self.source))
            reviewed_results.reports.cache_clear()
            self.addCleanup(reviewed_results.reports.cache_clear)
        archive = "g:eng-fa-cup" if sample == BRISTOL else None
        self.x("INSERT INTO core.seasons(id,label) VALUES(%s,%s) ON CONFLICT DO NOTHING",
               (season, f"{season}/{season + 1}"))
        self.x("SELECT core.ensure_season_partitions(%s)", (season,))
        competition = self.x("""INSERT INTO core.competitions(name,country_code,kind)
                                VALUES(%s,'FRA','cup') RETURNING id""", (key,)).fetchone()[0]
        edition = self.x("""INSERT INTO core.competition_seasons(competition_id,season_id,archive_key)
                            VALUES(%s,%s,%s) RETURNING id""", (competition, season, archive)).fetchone()[0]
        home, away = [self.x("INSERT INTO core.teams(name,country_code) VALUES(%s,'FRA') RETURNING id",
                             (club,)).fetchone()[0] for club in (h, a)]
        mid = self.x("""INSERT INTO core.matches(competition_season_id,season_id,status,source,match_date,
                        home_team_id,away_team_id,home_score,away_score,home_score_90,away_score_90,
                        home_score_et,away_score_et,home_penalty_score,away_penalty_score,archive_key)
                        VALUES(%s,%s,'finished','opta',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                     (edition, season, day, home, away, *scores, "g:eng-fa-cup:2021-11-16:471" if archive else None)).fetchone()[0]
        comp = {BDIN: "Bulgarian_Cup", KARSIYAKA: "Turkish_Cup", SHOOTOUT: "Test_Cup"}.get(sample)
        if sample == PORTO:
            self.x("""UPDATE core.competition_seasons SET cup_key='open-matchday:POR_CUP_taca-de-portugal:2026/2027'
                      WHERE id=%s""", (edition,))
        keys = [("team", h, home), ("team", a, away), ("match", key, mid)]
        if comp:
            keys.append(("competition", comp, competition))
        for kind, external, entity in keys:
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES(%s,'opta',%s,%s)""", (kind, external, entity))
        self.x("""INSERT INTO ops.family_provenance(match_id,family,provider)
                  VALUES(%s,'events','opta'),(%s,'summary','opta')""", (mid, mid))
        return mid, edition, home, away

    def read(self, mid):
        return self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                         home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s""", (mid,)).fetchone()

    def snapshot(self):
        return [self.x(f"SELECT xmin::text,* FROM {table} ORDER BY {order}").fetchall() for table, order in (
            ("core.matches", "id"), ("core.match_events", "match_id,seq"), ("core.shots", "match_id,shot_no"),
            ("core.provider_ids", "entity_type,provider,provider_key"), ("ops.resource_versions", "resource_kind,resource_id"),
            ("ops.dirty_scopes", "competition_season_id,scope_kind,team_id,player_id"))]

    def command(self, *args, status="ok", mode="repair-reviewed-results"):
        env = dict(os.environ, V2_DATABASE_URL=role_dsn(DSN, dry_run="--dry-run" in args))
        cmd = [sys.executable, "-m", "vega.panna"]
        if hasattr(self, "source"):
            script = """from vega.panna import reviewed_results, __main__
import sys, pathlib
reviewed_results._SOURCE = pathlib.Path(sys.argv[1])
raise SystemExit(__main__.main(sys.argv[2:]))
"""
            cmd = [sys.executable, "-c", script, str(self.source)]
        proc = subprocess.run([*cmd, "--mode", mode, *args],
                              env=env, capture_output=True, text=True, timeout=30)
        self.assertNotIn(DSN, proc.stdout + proc.stderr)
        self.assertEqual(proc.returncode, 0 if status == "ok" else 1, proc.stderr[-440:])
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], status, result)
        return result

    def apply(self, preview, *args, **kw):
        return self.command("--at-most", str(preview["matches"]), "--plan-sha256", preview["plan"], *args, **kw)

    def test_consumed_report_only_replays_its_reviewed_restart_and_never_touches_the_score(self):
        # The equaliser at 90+6 precedes a substitution entered at 90:00.
        key = "ahs6dvl1le6o08waszaqoc5ck"
        score = (1, 2, 1, 1, 1, 2, None, None)
        mid, ed, home, away = self.game((key, "embqktr41hfzczc8uav1scmcn", "2yab38jdfl0gk2tei1mq40o06",
                                        2023, "2024-02-08", score))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'competition','opta','Turkish_Cup',competition_id FROM core.competition_seasons WHERE id=%s""", (ed,))
        self.x("UPDATE core.matches SET home_score_ht=1,away_score_ht=0 WHERE id=%s", (mid,))
        players = []
        for actor in ("3fatiz92fyc3cn91ca11i0iqd", "5brwa0y63724t6s3y6gtz28yx"):
            pid, = self.x("INSERT INTO core.players(name) VALUES(%s) RETURNING id", (actor,)).fetchone()
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES('player','opta',%s,%s)""", (actor, pid))
            players.append(pid)
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute,team_id)
                  VALUES(2023,%s,1,1,3,92,%s)""", (mid, home))
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,team_id,minute,period,player_id,related_player_id)
                  VALUES (2023,%s,1,'goal',%s,13,'first_half',NULL,NULL),
                         (2023,%s,2,'substitution',%s,90,'second_half',%s,%s),
                         (2023,%s,3,'goal',%s,95,'second_half',NULL,NULL),
                         (2023,%s,4,'goal',%s,104,'extra_time',NULL,NULL)""",
               (mid, home, mid, away, *players, mid, away, mid, away))
        self.x("""INSERT INTO ops.provider_games(game_key,competition_code,season_year,played_on,home_club,away_club,
                                                  home_score,away_score,minutes,shoot_out,match_id)
                  VALUES('4271577','TRP',2023,'2024-02-08','820','449',1,2,120,false,%s)""", (mid,))
        self.x("""INSERT INTO ops.match_reports(match_id,season_id,game_key,home_score,away_score,minutes,shoot_out,applied_at)
                  VALUES(%s,2023,'4271577',1,2,120,false,now())""", (mid,))
        self.x("""INSERT INTO ops.match_report_actions(match_id,season_id,n,kind,home,minute,added,player_key)
                  VALUES(%s,2023,1,'goal',true,14,0,NULL),(%s,2023,2,'goal',false,90,6,NULL),
                        (%s,2023,3,'substitution',false,91,0,'221321'),(%s,2023,4,'goal',false,105,0,NULL)""",
               (mid, mid, mid, mid))
        mode = "repair-reported-periods"
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        before = self.snapshot()
        plan = self.command("--dry-run", mode=mode)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((plan["matches"], plan["events"], sum(plan["phases"].values())), (1, 2, 0), plan)

        for table, field, bad, good in (
            ("ops.provider_games", "away_club", "450", "449"),
            ("ops.match_report_actions", "player_key", "112", "221321"),
            ("core.match_events", "related_player_id", players[0], players[1]),
        ):
            with self.subTest(field=field):
                where = f" WHERE match_id=%s AND {field}=%s"
                self.x(f"UPDATE {table} SET {field}=%s" + where, (bad, mid, good))
                changed = self.snapshot()
                self.assertEqual(self.command("--dry-run", mode=mode)["matches"], 0)
                self.apply(plan, mode=mode, status="changed")
                self.assertEqual(self.snapshot(), changed)
                self.x(f"UPDATE {table} SET {field}=%s" + where, (good, mid, bad))
        self.x("UPDATE core.players SET merged_into=%s WHERE id=%s", tuple(players))
        with self.subTest("retired actor with a surviving key"):
            self.assertEqual(self.command("--dry-run", mode=mode)["matches"], 0)
        self.x("UPDATE core.players SET merged_into=NULL WHERE id=%s", (players[1],))
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,event_type,team_id,minute,period)
                  VALUES(2023,%s,5,'yellow_card',%s,10,'first_half')""", (mid, home))
        with self.subTest("sorting a different part of the match is outside this review"):
            self.assertEqual(self.command("--dry-run", mode=mode)["matches"], 0)
        self.x("DELETE FROM core.match_events WHERE season_id=2023 AND match_id=%s AND seq=5", (mid,))
        self.x("""CREATE FUNCTION core.keep_cup_result() RETURNS trigger LANGUAGE plpgsql
                  AS $$ BEGIN RAISE EXCEPTION 'unexpected score rewrite'; END $$""")
        self.x("""CREATE TRIGGER keep_scores BEFORE UPDATE OF home_score,away_score,home_score_et,away_score_et
                  ON core.matches FOR EACH ROW EXECUTE FUNCTION core.keep_cup_result()""")
        self.assertEqual(self.apply(plan, mode=mode)["updated"], 1)
        self.assertEqual(self.read(mid), score)
        self.assertEqual(self.x("""SELECT resource_id FROM ops.resource_versions WHERE resource_kind='player'
                                  ORDER BY resource_id""").fetchall(), [(p,) for p in players])
        self.assertEqual(self.x("""SELECT minute,period::text FROM core.match_events
                                 WHERE season_id=2023 AND match_id=%s ORDER BY seq""", (mid,)).fetchall(),
                         [(13, "first_half"), (95, "second_half"), (90, "extra_time"), (104, "extra_time")])
        after = self.snapshot()
        self.assertEqual(self.command("--dry-run", mode=mode)["matches"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_a_period_marker_cannot_freeze_a_goal_after_all_regulation_goals_are_known(self):
        key = "5uu2o6cbbrtuy93xlqz85p0yc"
        result = (3, 4, 3, 3, 3, 4, None, None)
        mid, ed, home, away = self.game((key, "1pfs7n9b5nyvmvgeu0hacit4j", "1w6jr3ipy7sg44wgrsm2t79jm",
                                        2023, "2023-09-23", result))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'competition','opta','Scottish_Cup',competition_id FROM core.competition_seasons WHERE id=%s""",
               (ed,))
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,type_code,period_code,minute)
                  VALUES(2023,%s,1,32,3,90)""", (mid,))
        goal = """INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period)
                  VALUES(2023,%s,%s,%s,'goal',%s,'second_half')"""
        for seq, side in enumerate([home, away, home, away, home], 1):
            self.x(goal, (mid, seq, side, 50 + seq))
        self.x(goal, (mid, 7, away, 96))
        # With one regulation goal absent there is more than one possible split.
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        # A file counting elapsed minutes can put the first scored goal of extra time at
        # 90 and a regulation goal at 90+6. Scores alone cannot tell which is which.
        self.x(goal, (mid, 6, away, 90))
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.x("UPDATE core.match_events SET minute=85 WHERE season_id=2023 AND match_id=%s AND seq=6", (mid,))
        before = self.snapshot()
        plan = self.command("--dry-run")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((plan["matches"], plan["events"]), (1, 1))
        # A calculation can finish after preview. Its provenance belongs to the score.
        self.x("UPDATE core.matches SET computed_extra_time=ARRAY[3,3,3,4]::smallint[] WHERE id=%s", (mid,))
        self.assertEqual(self.apply(plan)["updated"], 1)
        self.assertEqual(self.read(mid), result)
        self.assertEqual(self.x("SELECT computed_extra_time FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                         ([3, 3, 3, 4],))
        self.assertEqual(self.x("""SELECT minute,period::text FROM core.match_events
                                 WHERE season_id=2023 AND match_id=%s ORDER BY seq""", (mid,)).fetchall(),
                         [(m, "second_half") for m in (51, 52, 53, 54, 55, 85)] + [(96, "extra_time")])
        done = self.snapshot()
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), done)

    def test_sparse_cups_publish_the_reported_decision_without_inventing_goals_or_attempts(self):
        cases = [
            ("Scottish_Cup", "5uu2o6cbbrtuy93xlqz85p0yc", "1pfs7n9b5nyvmvgeu0hacit4j", "1w6jr3ipy7sg44wgrsm2t79jm",
             2023, "2023-09-23", (3, 4, 3, 3, 3, 4, None, None)),
            ("Copa_del_Rey", "18312sg79axb4r9n1okyo0wt0", "k1mfveh471rposd4niqherz9", "bspcy82morq2i1o4xqgzb763k",
             2023, "2023-10-12", (0, 0, 0, 0, 0, 0, 4, 2)),
            ("Taca_da_Liga", "e2bri3v71mt2rz8iecqa32luc", "4q3s76lhr7sjib1a40ipix0sa", "cmbqc74mshg77ra7mywec2a6b",
             2021, "2021-08-01", (0, 0, 0, 0, None, None, 0, 3)),
        ]
        expected = {}
        for cup, key, h, a, season, day, final in cases:
            mid, ed, *_ = self.game((key, h, a, season, day, final[2:4] + (None,) * 6))
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      SELECT 'competition','opta',%s,competition_id FROM core.competition_seasons WHERE id=%s""",
                   (cup, ed))
            expected[mid] = final
        before = self.snapshot()
        plan = self.command("--dry-run")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(plan["matches"], len(cases))
        self.assertEqual(plan["phases"], dict(final=1, regular=3, extra=2, penalties=2))
        self.assertEqual(self.apply(plan)["updated"], len(cases))
        self.assertEqual({m: self.read(m) for m in expected}, expected)
        self.assertEqual(self.snapshot()[1:4], before[1:4])
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_international_results_held_by_opta_use_their_own_keys_and_stored_day(self):
        names = {
            "47fglt6dgwbe8e0j40aj3s7x0": ("2024-03-23|Tunisia|Croatia", "FIFA Series"),
            "8whi9e2hacmol6tp9oaim6psk": ("2025-08-13|United States Virgin Islands|Turks and Caicos Islands",
                                          "Outrigger Challenge Cup"),
            "1rmowvnllzenvx67whnyd2zo4": ("2025-11-23|Papua New Guinea|Vanuatu", "MSG Prime Minister's Cup"),
        }
        cases = [
            ("47fglt6dgwbe8e0j40aj3s7x0", "ctp7ovvf34m7fzshua9ogbr6i", "4njsfszcgd9m765d6suktsz2a",
             2023, "2024-03-23", (0, 0), (0, 0, 0, 0, None, None, 4, 5)),
            ("8whi9e2hacmol6tp9oaim6psk", "75wey07xf5dwm5t76drg6k4k9", "cc0hi2guykoqjj15atvrsmgs5",
             2025, "2025-08-14", (1, 1), (1, 1, 1, 1, None, None, 5, 4)),
            ("1rmowvnllzenvx67whnyd2zo4", "dxkrra8pxq7wy09y0hxfpeead", "f0344s2niojuif82uraklztg5",
             2025, "2025-11-23", (1, 1), (2, 2, 1, 1, 2, 2, 4, 5)),
        ]
        editions, expected = {}, {}
        for key, home, away, sid, day, final, wanted in cases:
            mid, eid, h, a = self.game((key, home, away, sid, day, (*final, *(None,) * 6)))
            if sid in editions:
                self.x("UPDATE core.matches SET competition_season_id=%s WHERE id=%s", (editions[sid], mid))
            else:
                self.x("UPDATE core.competition_seasons SET cup_key=%s WHERE id=%s",
                       (f"nations-results:internationals:{sid}/{sid+1}", eid))
                editions[sid] = eid
            alias, stage = names[key]
            _, hname, aname = alias.split("|")
            rid, = self.x("INSERT INTO core.rounds(competition_season_id,name) VALUES(%s,%s) RETURNING id",
                          (editions[sid], stage)).fetchone()
            self.x("UPDATE core.matches SET home_team_name=%s,away_team_name=%s,round_id=%s WHERE id=%s",
                   (hname, aname, rid, mid))
            for kind, external, local in (("match", alias, mid), ("team", hname, h), ("team", aname, a)):
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                          VALUES(%s,'international_results',%s,%s)""", (kind, external, local))
            expected[mid] = wanted
        before = self.snapshot()
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["events"]), (3, 0))
        self.assertEqual(before, self.snapshot())
        self.x("""UPDATE core.provider_ids SET is_current=false
                  WHERE provider='international_results' AND entity_type='team' AND provider_key='Tunisia'""")
        self.x("UPDATE core.matches SET home_team_name='Unrelated' WHERE home_team_name='Papua New Guinea'")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'match','open_matchday','late',id FROM core.matches WHERE home_team_name='United States Virgin Islands'""")
        blocked = self.snapshot()
        withheld = self.command("--dry-run")
        self.assertEqual((withheld["matches"], len(withheld["held"])), (0, 3))
        self.apply(plan, status="changed")
        self.assertEqual(self.snapshot(), blocked)
        self.x("""UPDATE core.provider_ids SET is_current=true
                  WHERE provider='international_results' AND entity_type='team' AND provider_key='Tunisia'""")
        self.x("UPDATE core.matches SET home_team_name='Papua New Guinea' WHERE home_team_name='Unrelated'")
        self.x("DELETE FROM core.provider_ids WHERE provider='open_matchday' AND provider_key='late'")
        plan = self.command("--dry-run")
        before = self.snapshot()
        self.x("""CREATE FUNCTION core.new_match_key() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN
                    INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      VALUES ('match','open_matchday','late',NEW.id);
                    RETURN NEW;
                  END $$""")
        self.x("""CREATE TRIGGER claim_match AFTER UPDATE OF home_score_90 ON core.matches
                  FOR EACH ROW WHEN (NEW.home_team_name='Tunisia') EXECUTE FUNCTION core.new_match_key()""")
        self.apply(plan, status="changed")
        self.assertEqual(self.snapshot(), before)
        self.x("DROP TRIGGER claim_match ON core.matches")
        self.assertEqual(self.apply(plan)["updated"], 3)
        self.assertEqual({mid: self.read(mid) for mid in expected}, expected)
        self.assertEqual(before[1:4], self.snapshot()[1:4])
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def dual(self, case):
        mid, ed, h, a = self.game(case)
        comp, = self.x("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (ed,)).fetchone()
        league, cup, home, away, key = DUAL[case]
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
                  ('competition','opta',%s,%s),('competition','pitchapi',%s,%s),
                  ('team','pitchapi',%s,%s),('team','pitchapi',%s,%s),('match','pitchapi',%s,%s)""",
               (league, comp, cup, comp, home, h, away, a, key, mid))
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES(%s,'shots','opta')", (mid,))
        last = 2 if case == CAMBRIDGE else 4 if case[5][-1] is None else 5
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,team_id,type_code,period_code,minute)
                  SELECT %s,%s,n,%s,1,n,(ARRAY[42,82,102,112,120])[n] FROM generate_series(1,%s) n""",
               (case[3], mid, h, last))
        return mid, ed, h, a

    def pitch(self, case, edition, **scores):
        from datetime import date
        from vega.normalize import NormalizedFamily
        from vega.store import Store

        _, _, home, away, key = DUAL[case]
        row = dict(id=key, status="finished", home_team_id=home, away_team_id=away, match_date=date.fromisoformat(case[4]),
                   home_score=case[5][0], away_score=case[5][1], **scores)
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            Store(self.db).save_matches(NormalizedFamily(rows={"core.matches": [row]}), edition)

    # These are the independent archive and provider keys. None of the local
    # row ids, team ids or competition ids comes from the source database.
    cups = {
        "qrm": ("93qkw79mcnxzmujg75iivekgk", "8ng94h4147jxd5oxgoaa95yl4", "75gwk94q9jkoh78jk8nlay4xj",
                2021, "2021-12-18", "g:fra-coupe-de-france:2021-12-18:2260", (0, 1),
                ((1, 1, 16, "first_half"), (5, 0, 72, "second_half"))),
        "calahorra": ("b0auy6v0o5ipy9ufjrnq1d2c4", "cnr1yhb4ea4kj2343cq36itye", "3p658ija2vbb3r1w1wc2400uo",
                      2021, "2021-12-01", "g:esp-copa-del-rey:2021-12-01:1450", (1, 0),
                      ((2, 0, 24, "first_half"), (17, 1, 94, "second_half"))),
        "nalon": ("8vcxz79gwl91e6dadgxjevxn8", "32yv79qs2mjsbrgt9jspr1iyi", "1ppbr8eba28l0gxuhzeuk7fgr",
                  2021, "2021-11-17", "g:esp-copa-del-rey:2021-11-17:1427", (None, None),
                  ((0, 1, 19, None), (1, 0, 88, None))),
        "revel": ("apjvrjm6uvovrut190yi56zh0", "4u4b0h621y1dy10clq00jymww", "b8fdshu4fziaey0gf1j5sumjz",
                  2023, "2023-12-09", "g:fra-coupe-de-france:2023-12-09:2271", (1, 1),
                  ((2, 0, 13, "first_half"), (4, 1, 28, "first_half"))),
        "appeal": ("axmz2qfohjr6dcmsd1q2y3504", "2ps1js56rtk58v5ffapkwxnb2", "15ip1h6m0b4e8xfi597y5uo5u",
                   2023, "2023-12-09", "g:fra-coupe-de-france:2023-12-09:2263", (1, 1),
                   ((1, 1, 27, "first_half"), (2, 0, 38, "first_half"))),
    }

    def cup_overlap(self, name):
        key, h, a, season, day, fixture, half, goals = self.cups[name]
        mid, ed, home, away = self.game((key, h, a, season, day, (1, 1) + (None,) * 6))
        self.x("UPDATE core.competition_seasons SET archive_key=%s WHERE id=%s", (fixture.rsplit(":", 2)[0], ed))
        self.x("""UPDATE core.matches SET archive_key=%s,home_score_ht=%s,away_score_ht=%s,
                  decided_on_penalties=true WHERE id=%s""", (fixture, *half, mid))
        if name in ("qrm", "revel"):
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      SELECT 'competition','opta','Coupe_de_France',competition_id
                      FROM core.competition_seasons WHERE id=%s""", (ed,))
        if name == "nalon":
            self.x("DELETE FROM ops.family_provenance WHERE family='events' AND match_id=%s", (mid,))
        for seq, side, minute, period in goals:
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period,
                      is_own_goal,is_penalty) VALUES(%s,%s,%s,%s,'goal',%s,%s,%s,%s)""",
                   (season, mid, seq, (home, away)[side], minute, period, False if period else None, False if period else None))
        return mid, ed, home, away

    def test_overlap_only_adds_documented_phases_and_preserves_a_disqualification(self):
        mode = "repair-cup-overlap"
        french = self.cup_overlap("qrm")[0]
        spanish = self.cup_overlap("calahorra")[0]
        appeal = self.cup_overlap("appeal")[0]
        legacy = self.game(SHOOTOUT)[0]
        standalone = self.command("--dry-run")
        self.assertEqual((standalone["matches"], standalone["phases"]["penalties"]), (1, 1))
        self.assertEqual(self.command("--dry-run", "--provider-key", SHOOTOUT[0])["matches"], 1)
        self.assertEqual(self.read(french), (1, 1) + (None,) * 6)
        self.x("""CREATE FUNCTION core.keep_cup_results() RETURNS trigger LANGUAGE plpgsql
                  AS $$ BEGIN RAISE EXCEPTION 'A clock is not a new final result'; END $$""")
        self.x("""CREATE TRIGGER keep_cup_results BEFORE UPDATE OF home_score,away_score,source,
                  status,decided_on_penalties,computed_shootout,computed_extra_time,home_score_ht,away_score_ht
                  ON core.matches FOR EACH ROW EXECUTE FUNCTION core.keep_cup_results()""")
        before = self.snapshot()
        plan = self.command("--dry-run", mode=mode)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((plan["matches"], plan["events"], plan["held"]), (2, 0, {}))
        self.assertEqual(plan["phases"], dict(final=0, regular=2, extra=1, penalties=2))
        self.assertEqual(self.command("--dry-run")["matches"], 1)
        self.command("--provider-key", self.cups["appeal"][0], "--dry-run", mode=mode, status="not_found")
        self.command("--plan-sha256", plan["plan"], "--at-most", "1", status="over_limit", mode=mode)
        self.command("--plan-sha256", "0" * 64, "--at-most", "2", status="changed", mode=mode)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.apply(plan, mode=mode)["updated"], 2)
        self.assertEqual(self.snapshot()[1:4], before[1:4])
        self.assertEqual(self.read(legacy), SHOOTOUT[-1])
        self.assertEqual(self.read(appeal), (1, 1) + (None,) * 6)
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            for mid, pair in [(spanish, (1, 1, 4, 5)), (french, (None, None, 4, 2))]:
                self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,
                    home_score_et,away_score_et,home_penalty_score,away_penalty_score,decided_on_penalties
                    FROM api.archive_matches WHERE match_id=%s""", (mid,)).fetchone(), (1, 1, 1, 1, *pair, True))
        self.assertEqual(self.x("""SELECT resource_id FROM ops.resource_versions
                                   WHERE resource_kind='archive_season'""").fetchall(), [(2021,)])
        after = self.snapshot()
        self.assertEqual(self.command("--dry-run", mode=mode)["matches"], 0)
        self.apply(plan, mode=mode, status="changed")
        self.assertEqual(self.snapshot(), after)

    def test_overlap_summary_without_events_and_public_final_not_intermediate_kicks(self):
        mode = "repair-cup-overlap"
        nalon = self.cup_overlap("nalon")[0]
        revel = self.cup_overlap("revel")[0]
        plan = self.command("--dry-run", mode=mode)
        self.assertEqual(plan["matches"], 2)
        self.assertEqual(self.apply(plan, mode=mode)["updated"], 2)
        self.assertEqual(self.read(nalon), (1, 1, 1, 1, 1, 1, 3, 4))
        self.assertEqual(self.read(revel), (1, 1, 1, 1, None, None, 4, 2))
        self.assertEqual(self.command(mode="repair-opta-extra-time")["matches"], 0)
        self.assertEqual(self.read(nalon), (1, 1, 1, 1, 1, 1, 3, 4))
        self.assertEqual(self.read(revel), (1, 1, 1, 1, None, None, 4, 2))

    def test_overlap_rejects_stale_clubs_sheets_goals_attempts_and_computed_results(self):
        mode = "repair-cup-overlap"
        mid, _ed, home, away = self.cup_overlap("qrm")
        sample = self.command("--dry-run", mode=mode)
        self.assertEqual(sample["matches"], 1)
        for query, params in [
            ("UPDATE core.matches SET archive_key='g:fra-coupe-de-france:2021-12-18:2261'", ()),
            ("UPDATE core.matches SET decided_on_penalties=NULL", ()),
            ("UPDATE core.matches SET computed_extra_time=ARRAY[1,1]::smallint[]", ()),
            ("UPDATE core.matches SET home_penalty_score=4,away_penalty_score=3", ()),
            ("UPDATE core.matches SET status='awarded'", ()),
            ("UPDATE core.matches SET date_unverified=true", ()),
            ("UPDATE core.matches SET home_team_id=%s,away_team_id=%s", (away,home)),
            ("UPDATE core.matches SET home_score=2", ()),
            ("UPDATE core.match_events SET minute=minute+1 WHERE seq=5", ()),
            ("UPDATE core.match_events SET period='extra_time' WHERE seq=5", ()),
            ("DELETE FROM ops.family_provenance WHERE family='events'", ()),
            ("UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='summary'", ()),
            ("DELETE FROM core.provider_ids WHERE entity_type='competition'", ()),
            ("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                VALUES ('match','pitchapi','m_former',%s,false)""", (mid,)),
            ("""INSERT INTO ops.identity_baseline_keys
                (entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                VALUES ('team','opta',%s,%s,true,false,false)""", (self.cups["qrm"][1], away)),
            ("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,minute,period,outcome)
                VALUES(2021,%s,%s,1,125,'penalties','goal')""", (mid, home)),
        ]:
            with self.subTest(query=query), self.db.transaction(force_rollback=True):
                from vega.panna.cup_overlap import repair

                self.x(query, params)
                self.x("SET LOCAL ROLE vega_collect")
                before = self.snapshot()
                held = repair(self.db, dry_run=False, at_most=1, plan_sha256=sample["plan"], key=None)
                self.assertEqual((held["status"], held["matches"]), ("changed", 0))
                self.assertEqual(self.snapshot(), before)
        self.x("UPDATE core.matches SET revision=revision+1")
        self.apply(sample, mode=mode, status="changed")
        self.assertEqual(self.read(mid), (1, 1) + (None,) * 6)

    def test_overlap_plan_stays_within_the_edition_and_replays_the_same_fixture(self):
        from datetime import date
        from vega.panna.reconcile import reconcile_matches

        mode = "repair-cup-overlap"
        mid, ed, home, away = self.cup_overlap("qrm")
        self.x("""INSERT INTO core.matches(competition_season_id,season_id,status,source,match_date,
                home_team_id,away_team_id,home_score,away_score)
                SELECT %s,2021,'finished','opta',date '2021-12-20',%s,%s,0,0 FROM generate_series(1,14000)""",
               (ed, home, away))
        self.x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,minute,event_type)
                  SELECT 2021,id,home_team_id,0,11,'yellow_card' FROM core.matches WHERE id<>%s""", (mid,))
        self.x("""INSERT INTO ops.archive_removals(kind,id,season_id,archive_key)
                  SELECT 'match',900000+i,1998,'old:'||i FROM generate_series(1,14000) i""")
        self.x("ANALYZE ops.archive_removals")
        self.x("ANALYZE core.matches")
        self.x("ANALYZE core.match_events")
        self.x("CREATE TEMP TABLE others AS SELECT xmin::text AS original,* FROM core.matches WHERE id<>%s", (mid,))
        self.x("CREATE TEMP TABLE events AS SELECT xmin::text AS original,* FROM core.match_events WHERE season_id=2021")
        plan = self.command("--dry-run", mode=mode)
        self.assertEqual(plan["matches"], 1)
        from vega.panna import cup_overlap
        for query, args in ((cup_overlap._GOALS, (2021, [mid])), (cup_overlap._CHECKS, (2021, [mid]))):
            root = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, args).fetchone()[0][0]["Plan"]
            self.assertEqual(root["Temp Written Blocks"], 0)
            nodes = [root]
            for node in nodes:
                nodes.extend(node.get("Plans", []))
                relation = node.get("Relation Name", "")
                if relation.startswith(("match_events", "shots", "match_actions")):
                    self.assertIn("2021", relation)
                if relation:
                    self.assertLess(node["Actual Rows"] + node.get("Rows Removed by Filter", 0), 1000, relation)
        self.assertEqual(self.apply(plan, mode=mode)["updated"], 1)
        for table, query in [("others", "SELECT xmin::text,* FROM core.matches WHERE id<>%s" % mid),
                             ("events", "SELECT xmin::text,* FROM core.match_events WHERE season_id=2021")]:
            self.assertEqual(self.x(f"""(TABLE {table} EXCEPT ALL {query}) UNION ALL
                                      ({query} EXCEPT ALL TABLE {table})""").fetchall(), [])
        comp, = self.x("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (ed,)).fetchone()
        key, h, a, season, day = self.cups["qrm"][:5]
        for score in [(1, 1), (2, 1)]:
            with self.subTest(score=score), self.db.transaction(force_rollback=True):
                self.x("SET LOCAL ROLE vega_collect")
                fx = dict(match_id=key, competition="Coupe_de_France", season_id=season, season_raw="2021/2022",
                          match_date=date.fromisoformat(day), match_status="Played", home_team_id=h, away_team_id=a,
                          home_team=h, away_team=a, home_score=score[0], away_score=score[1],
                          home_score_ht=0, away_score_ht=1, attendance=None)
                reconcile_matches(self.db, [fx], {"Coupe_de_France": comp}, {h: home, a: away}, {season})
                expected = (*score, 1, 1, None, None, 4, 2) if score == (1, 1) else (*score,) + (None,) * 6
                self.assertEqual(self.read(mid), expected)

    def test_overlap_a_later_attempt_cannot_be_destroyed_by_a_partial_file(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import MISS, shots_file
        from vega.panna import ingest

        mode = "repair-cup-overlap"
        mid, _ed, home, _away = self.cup_overlap("qrm")
        key, _, visiting = self.cups["qrm"][:3]
        self.assertEqual(self.apply(self.command("--dry-run", mode=mode), mode=mode)["updated"], 1)
        # A later provider file can add an attempt. A partial replacement
        # must not remove it or cause the match to fall out of replay protection.
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES(%s,'shots','opta')", (mid,))
        self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,provider_shot_key,minute,
                  period,outcome,situation) VALUES(2021,%s,%s,1,'92',126,'penalties','goal','penalty')""", (mid, home))
        with TemporaryDirectory() as work, self.db.transaction():
            path = shots_file(Path(work) / "opta_shot_events.parquet",
                              [(key, 91, 125, 0, visiting, None, MISS, "Penalty")])
            self.x("SET LOCAL ROLE vega_collect")
            before = self.snapshot()
            ingest.load_shot_events(self.db, path)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.read(mid), (1, 1, 1, 1, None, None, 4, 2))

    def test_overlap_the_collector_fails_closed_on_a_changed_report_or_wrong_scope(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        self.cup_overlap("qrm")
        before = self.snapshot()
        self.command("--dry-run", "--season", "2021", mode="repair-cup-overlap", status="invalid_scope")
        script = """from vega.panna import cup_overlap, __main__
import sys, pathlib
cup_overlap.BOOK = pathlib.Path(sys.argv[1])
raise SystemExit(__main__.main(["--mode", "repair-cup-overlap", "--dry-run"]))
"""
        with TemporaryDirectory() as work:
            path = Path(work) / "claims.json"
            path.write_text('{"complete":false}')
            proc = subprocess.run([sys.executable, "-c", script, str(path)], capture_output=True,
                                  env=dict(os.environ, V2_DATABASE_URL=role_dsn(DSN, dry_run=True)),
                                  text=True, timeout=30)
            self.assertEqual(proc.returncode, 1)
            self.assertEqual(json.loads(proc.stdout)["status"], "invalid_evidence")
        self.assertEqual(self.snapshot(), before)

    def test_dual_evidence_changes_only_the_duration_and_not_the_source_or_shoot_out(self):
        games = {case: self.dual(case) for case in DUAL}
        # A write to an unchanged column can still fire an UPDATE OF trigger.
        self.x("""CREATE FUNCTION core.reject_unrelated_score_write() RETURNS trigger LANGUAGE plpgsql
                  AS $$ BEGIN RAISE EXCEPTION 'This review owns the extra-time pair alone'; END $$""")
        self.x("""CREATE TRIGGER duration_only BEFORE UPDATE OF home_score,away_score,home_score_90,away_score_90,
                  home_penalty_score,away_penalty_score,computed_shootout,decided_on_penalties,source ON core.matches
                  FOR EACH ROW EXECUTE FUNCTION core.reject_unrelated_score_write()""")
        mid, _, h, _ = games[CAMBRIDGE]
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period)
                  VALUES(2021,%s,1,%s,'yellow_card',108,'second_half')""", (mid, h))
        self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,minute,period,outcome)
                  VALUES(2021,%s,%s,1,112,'second_half','saved')""", (mid, h))
        before = self.snapshot()
        def unchanged():
            return (self.x("""SELECT id, to_jsonb(m) - ARRAY['home_score_et','away_score_et','updated_at','revision']
                              FROM core.matches m ORDER BY id""").fetchall(),
                    self.x("SELECT xmin::text,* FROM ops.family_provenance ORDER BY match_id,family").fetchall())
        original = unchanged()
        plan = self.command("--dry-run")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((plan["matches"], plan["events"], plan["held"]), (4, 0, {}))
        self.assertEqual(plan["phases"], dict(final=0, regular=0, extra=4, penalties=0))
        self.assertEqual(self.apply(plan)["updated"], 4)
        self.assertEqual(unchanged(), original)
        self.assertEqual(self.snapshot()[1:4], before[1:4])
        for case, (game, ed, *_teams) in games.items():
            score = case[5]
            after = (None, None) if case == CAMBRIDGE else score[:2]
            self.assertEqual(self.read(game), (*score[:4], *after, *score[6:]))
            self.assertTrue(self.x("""SELECT 1 FROM ops.resource_versions WHERE resource_kind='match'
                                      AND resource_id=%s""", (game,)).fetchone())
            self.assertTrue(self.x("""SELECT 1 FROM ops.resource_versions WHERE resource_kind='competition_season'
                                      AND resource_id=%s""", (ed,)).fetchone())
        self.assertFalse(self.x("SELECT 1 FROM ops.dirty_scopes WHERE scope_kind='competition_season'").fetchone())
        done = self.snapshot()
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.apply(plan, status="changed")
        self.command(mode="repair-opta-extra-time")
        self.assertEqual(self.snapshot(), done)

    def test_dual_duration_requires_current_undisputed_owners_and_all_three_opta_families(self):
        mid, _ed, h, a = self.dual(MOLDE)
        sample = self.command("--dry-run")
        self.assertEqual(sample["matches"], 1)
        for sql, params in [
            ("UPDATE core.provider_ids SET is_current=false WHERE provider_key='m_1iXIQJ'", ()),
            ("DELETE FROM core.provider_ids WHERE provider_key='m_1iXIQJ'", ()),
            ("UPDATE core.provider_ids SET provider_key='m_Xy3Wz1' WHERE provider_key='m_1iXIQJ'", ()),
            ("UPDATE core.provider_ids SET provider_key='t_Xy3Wz1' WHERE provider_key='t_14EJ9t'", ()),
            ("UPDATE core.provider_ids SET provider_key='l_Xy3Wz1' WHERE provider_key='l_2WZ2tt'", ()),
            ("UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='events'", ()),
            ("UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='summary'", ()),
            ("DELETE FROM ops.family_provenance WHERE family='shots'", ()),
            ("UPDATE core.matches SET date_unverified=true", ()),
            ("UPDATE core.matches SET match_date=match_date+1", ()),
            ("UPDATE core.matches SET home_team_id=%s,away_team_id=%s", (a, h)),
            ("UPDATE core.matches SET home_penalty_score=3", ()),
            ("UPDATE core.matches SET computed_shootout=ARRAY[4,5]::smallint[]", ()),
            ("UPDATE core.matches SET source='pitchapi'", ()),
            ("""INSERT INTO ops.identity_baseline_keys
                (entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                VALUES ('team','pitchapi','t_14EJ9t',%s,true,false,false)""", (h,)),
        ]:
            with self.subTest(sql=sql), self.db.transaction(force_rollback=True):
                from vega.panna.reviewed_results import repair

                self.x(sql, params)
                self.x("SET LOCAL ROLE vega_collect")
                before = self.snapshot()
                held = repair(self.db, dry_run=False, at_most=1, plan_sha256=sample["plan"], key=None)
                self.assertEqual((held["status"], held["matches"]), ("changed", 0))
                self.assertEqual(self.snapshot(), before)

    def test_only_documented_periods_can_repair_a_double_linked_match(self):
        mid, _ed, *_ = self.dual(CROATIA)
        self.x("DELETE FROM core.match_actions WHERE season_id=2022 AND match_id=%s AND period_code=4", (mid,))
        plan = self.command("--dry-run")
        self.assertIn(CROATIA[0], plan["held"])
        self.assertEqual(self.read(mid), CROATIA[5])

    def test_withdrawn_period_cannot_confirm_a_shared_match_even_after_preview(self):
        from vega.panna.reviewed_results import repair

        mid, _ed, home, _away = self.dual(CROATIA)
        plan = self.command("--dry-run")
        self.assertEqual(plan["matches"], 1)
        for period, kind in [(1, 43), (2, 84), (3, None), (4, 43), (5, 84)]:
            with self.subTest(period=period, kind=kind), self.db.transaction(force_rollback=True):
                self.x("""UPDATE core.match_actions SET type_code=%s
                          WHERE season_id=2022 AND match_id=%s AND period_code=%s""", (kind, mid, period))
                self.x("SET LOCAL ROLE vega_collect")
                before = self.snapshot()
                held = repair(self.db, dry_run=False, at_most=1, plan_sha256=plan["plan"], key=None)
                self.assertEqual((held["status"], held["matches"]), ("changed", 0))
                self.assertEqual(self.snapshot(), before)
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,team_id,type_code,period_code,minute)
                  VALUES(2022,%s,6,%s,43,3,101)""", (mid, home))
        self.assertEqual(self.command("--dry-run")["matches"], 1)

    def test_an_explicit_period_in_the_feed_prevents_removing_extra_time(self):
        mid, _, h, _ = self.dual(CAMBRIDGE)
        self.x("""INSERT INTO core.match_actions(season_id,match_id,ordinal,team_id,type_code,period_code,minute)
                  VALUES(2021,%s,3,%s,1,3,101)""", (mid, h))
        self.assertIn(CAMBRIDGE[0], self.command("--dry-run")["held"])
        self.assertEqual(self.read(mid), CAMBRIDGE[5])

    def retired_sheet(self, case):
        mid, ed, home, away = self.dual(case)
        # Match the ordered array retained by _execute_match_merges.
        return mid, [ed, case[3], case[4], home, away, "finished", *case[5][:2], None, None, None]

    def test_retired_result_with_a_conflict_or_reverse_leg_cannot_authorise_the_repair(self):
        mid, record = self.retired_sheet(RANGERS)
        for changed in [None, record[:6] + [4, 1] + record[8:],
                        record[:3] + [record[4], record[3], "finished", 1, 3] + record[8:],
                        record[:2] + ["2022-04-07"] + record[3:], record[:5] + ["awarded"] + record[6:]]:
            with self.subTest(retired=changed):
                self.x("""INSERT INTO core.match_redirects(old_match_id,match_id,retired_result)
                          VALUES(5002,%s,%s::jsonb) ON CONFLICT(old_match_id) DO UPDATE
                          SET retired_result=EXCLUDED.retired_result""", (mid, json.dumps(changed) if changed else None))
                plan = self.command("--dry-run")
                self.assertEqual(plan["matches"], 0)
                self.assertIn(RANGERS[0], plan["held"])
                self.assertEqual(self.read(mid), RANGERS[-1])

    def test_a_retired_copy_added_after_preview_requires_a_new_receipt(self):
        mid, record = self.retired_sheet(MOLDE)
        preview = self.command("--dry-run")
        self.x("""INSERT INTO core.match_redirects(old_match_id,match_id,retired_result)
                  VALUES(5003,%s,%s::jsonb)""", (mid, json.dumps(record)))
        self.apply(preview, status="changed")
        self.assertEqual(self.read(mid), MOLDE[-1])
        new = self.command("--dry-run")
        self.assertNotEqual(new["plan"], preview["plan"])
        self.assertEqual(self.apply(new)["updated"], 1)
        self.assertEqual(self.read(mid), (0, 1, 0, 1, 0, 1, 4, 5))

    def test_cambridge_release_a_disputed_review_to_the_normal_importer(self):
        # The same two clubs can meet again. The decision must still name both *current* sheets.
        mid, ed, *_ = self.dual(CAMBRIDGE)
        self.x("UPDATE core.matches SET home_score_et=NULL,away_score_et=NULL WHERE id=%s", (mid,))
        for sql in [
            "UPDATE core.provider_ids SET provider_key='l_S3X2W1' WHERE provider_key='l_0ahLw8'",
            "UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='events'",
            "UPDATE core.matches SET date_unverified=true",
        ]:
            with self.subTest(sql=sql), self.db.transaction(force_rollback=True):
                self.x(sql)
                self.pitch(CAMBRIDGE, ed, home_score_et=0, away_score_et=0)
                self.assertEqual(self.read(mid), CAMBRIDGE[5])

    def test_cambridge_stale_pitch_replay_keeps_the_interruption_and_accepts_metadata(self):
        mid, ed, *_ = self.dual(CAMBRIDGE)
        self.x("UPDATE core.matches SET home_score_et=NULL,away_score_et=NULL WHERE id=%s", (mid,))
        expected = self.read(mid)
        self.pitch(CAMBRIDGE, ed, home_score_et=0, away_score_et=0, attendance=123)
        self.assertEqual(self.read(mid), expected)
        self.assertEqual(self.x("SELECT attendance FROM core.matches WHERE id=%s", (mid,)).fetchone(), (123,))
        self.pitch(CAMBRIDGE, ed, home_penalty_score=5, away_penalty_score=4)
        self.assertEqual(self.read(mid), expected)
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (mid,))
        self.pitch(CAMBRIDGE, ed, home_score_et=0, away_score_et=0)
        self.assertEqual(self.read(mid), CAMBRIDGE[5])

    def test_two_provider_replays_keep_reviewed_periods_until_the_regular_score_changes(self):
        from datetime import date
        from vega.panna.reconcile import reconcile_matches

        mid, ed, h, a = self.dual(RANGERS)
        key, home, away, sid, day, _ = RANGERS
        comp, = self.x("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (ed,)).fetchone()
        preview = self.command("--dry-run")
        self.assertEqual(preview["matches"], 1)
        self.assertEqual(self.apply(preview)["updated"], 1)
        self.pitch(RANGERS, ed, home_score_90=2, away_score_90=1, home_score_et=None, away_score_et=None)
        for hs, away_score in [(2, 1), (3, 1), (2, 0)]:
            row = dict(match_id=key, competition="UEL", season_id=sid, season_raw=f"{sid}/{sid+1}",
                       match_date=date.fromisoformat(day), match_status="Played", home_team_id=home, away_team_id=away,
                       home_team=home, away_team=away, home_score_ht=None, away_score_ht=None, attendance=None,
                       home_score=hs, away_score=away_score)
            with self.db.transaction():
                self.x("SET LOCAL ROLE vega_collect")
                reconcile_matches(self.db,[row],{"UEL":comp},{home:h,away:a},{sid})
            expected = (2, 0, None, None, None, None, None, None) if away_score == 0 else (3, 1, 2, 1, 3, 1, None, None)
            self.assertEqual(self.read(mid), expected)
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_preview_apply_and_replay_cover_archives_and_both_kinds_of_shoot_out(self):
        bristol, archive, *_ = self.game(BRISTOL)
        k, ordinary, *_ = self.game(KARSIYAKA)
        shootout = self.game(SHOOTOUT)[0]
        before = self.snapshot()
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["updated"], self.snapshot()), (3, 0, before))
        self.command(status="invalid_scope")
        self.command("--dry-run", "--at-most", "3", status="invalid_scope")
        self.command("--provider-key", "unknown", "--dry-run", status="not_found")
        self.command("--at-most", "2", "--plan-sha256", plan["plan"], status="over_limit")
        self.command("--at-most", "3", "--plan-sha256", "0" * 64, status="changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.apply(plan)["updated"], 3)
        self.assertEqual(self.read(bristol), (4, 3, 1, 1, 4, 3, None, None))
        self.assertEqual(self.read(k), (1, 1, 0, 0, 1, 1, 4, 3))
        self.assertEqual(self.read(shootout), (0, 0, 0, 0, None, None, 2, 4))
        self.assertEqual(self.x("SELECT count(*) FROM core.matches WHERE computed_shootout IS NOT NULL").fetchone(), (0,))
        self.assertTrue(self.x("SELECT 1 FROM ops.resource_versions WHERE resource_kind='archive_season' AND resource_id=2021").fetchone())
        scope = self.x("SELECT competition_season_id FROM ops.dirty_scopes WHERE scope_kind='competition_season'").fetchall()
        self.assertIn((ordinary,), scope)
        self.assertNotIn((archive,), scope)
        done = self.snapshot()
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), done)
        self.command(mode="repair-opta-extra-time")
        self.assertEqual(self.snapshot(), done)

    def test_repair_rejects_a_replayed_receipt_when_one_identity_or_score_changes(self):
        one, _, home, _ = self.game(BDIN)
        two = self.game(SHOOTOUT)[0]
        plan = self.command("--dry-run")
        self.assertEqual(plan["matches"], 2)
        self.x("UPDATE core.matches SET home_penalty_score=5,away_penalty_score=4 WHERE id=%s", (two,))
        before = self.snapshot()
        self.apply(plan, status="changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.command("--dry-run")["matches"], 1)
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND entity_id=%s", (home,))
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.read(one), BDIN[-1])

    def test_immutable_result_guards_and_scoping(self):
        one, _, h, a = self.game(BDIN)
        other = self.game(SHOOTOUT)[0]
        self.assertEqual(self.command("--dry-run", "--provider-key", BDIN[0])["matches"], 1)
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE id=%s", (one,))
        self.assertEqual(self.command("--dry-run", "--provider-key", BDIN[0])["matches"], 0)
        self.x("UPDATE core.matches SET match_date=match_date-1,status='awarded' WHERE id=%s", (one,))
        self.assertEqual(self.command("--dry-run")["matches"], 1)
        self.x("UPDATE core.matches SET status='finished',home_team_id=%s,away_team_id=%s WHERE id=%s", (a, h, one))
        self.assertEqual(self.command("--dry-run")["matches"], 1)
        self.x("UPDATE core.matches SET home_team_id=%s,away_team_id=%s WHERE id=%s", (h, a, one))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES('match','pitchapi','m_aaaaa1',%s,false)""", (one,))
        self.x("UPDATE ops.family_provenance SET provider='pitchapi' WHERE family='summary' AND match_id=%s", (other,))
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.read(one), BDIN[-1])
        self.assertEqual(self.read(other), SHOOTOUT[-1])

    def test_a_changed_break_score_requires_a_new_preview_and_cannot_exceed_regulation(self):
        mid, *_ = self.game(BDIN)
        first = self.command("--dry-run")
        # A concurrent feed can add the break score without changing the full-time pair.
        self.x("UPDATE core.matches SET home_score_ht=0,away_score_ht=0 WHERE id=%s", (mid,))
        self.apply(first, status="changed")
        self.assertEqual(self.read(mid), BDIN[-1])
        latest = self.command("--dry-run")
        self.assertEqual(latest["matches"], 1)
        self.assertNotEqual(first["plan"], latest["plan"])
        for half in ((1, None), (None, 0), (0, 2), (2, 0)):
            with self.subTest(half=half):
                self.x("UPDATE core.matches SET home_score_ht=%s,away_score_ht=%s WHERE id=%s", (*half, mid))
                self.apply(latest, status="changed")
                held = self.command("--dry-run")
                self.assertEqual((held["matches"], held["held"]), (0, {BDIN[0]: "score"}))
                self.assertEqual(self.read(mid), BDIN[-1])
        self.x("UPDATE core.matches SET home_score_ht=0,away_score_ht=0 WHERE id=%s", (mid,))
        self.apply(latest)
        self.assertEqual(self.read(mid), (1, 2, 1, 1, 1, 2, None, None))

    def test_a_review_needs_a_verified_date_and_cannot_drop_a_reported_decider(self):
        mid, *_ = self.game(BDIN)
        planned = self.command("--dry-run")
        for day, kicks in ((True, None), (None, True)):
            with self.subTest(unverified=day, shoot_out=kicks):
                self.x("UPDATE core.matches SET date_unverified=%s,decided_on_penalties=%s WHERE id=%s",
                       (day, kicks, mid))
                self.assertEqual(self.command("--dry-run")["matches"], 0)
                self.apply(planned, status="changed")
                self.assertEqual(self.read(mid), BDIN[-1])
        self.x("UPDATE core.matches SET decided_on_penalties=NULL WHERE id=%s", (mid,))
        self.apply(self.command("--dry-run"))
        other, *_ = self.game(PORTO)
        self.x("UPDATE core.matches SET decided_on_penalties=true WHERE id=%s", (other,))
        self.apply(self.command("--dry-run"))
        self.assertEqual(self.read(other)[-2:], (3, 1))

    def test_separate_public_cups_use_their_own_edition_key(self):
        mid, edition, *_ = self.game(PORTO)
        previous = self.command("--dry-run")
        self.assertEqual(previous["matches"], 1)
        self.x("UPDATE core.competition_seasons SET cup_key='open-matchday:other:2026/2027' WHERE id=%s", (edition,))
        self.apply(previous, status="changed")
        self.assertEqual(self.read(mid), PORTO[-1])
        self.x("""UPDATE core.competition_seasons SET cup_key='open-matchday:POR_CUP_taca-de-portugal:2026/2027'
                  WHERE id=%s""", (edition,))
        self.apply(self.command("--dry-run"))
        self.assertEqual(self.read(mid), (1, 1, 1, 1, 1, 1, 3, 1))
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_cancel_a_plan_after_a_competition_or_team_decision_changes(self):
        mid, edition, h, a = self.game(BDIN)
        plan = self.command("--dry-run")
        self.assertEqual(plan["matches"], 1)
        self.x("UPDATE core.provider_ids SET provider_key='Other_Cup' WHERE entity_type='competition'")
        before = self.snapshot()
        self.apply(plan, status="changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.x("UPDATE core.provider_ids SET provider_key='Bulgarian_Cup' WHERE entity_type='competition'")
        self.x("""INSERT INTO core.team_side_corrections(match_id,season_id,side,from_team,to_team,from_key,to_key,
               correction,proof_sha256) VALUES (%s,2023,'home',%s,%s,'old','new','reviewed',repeat('0',64))""",
               (mid, a, h))
        self.assertEqual(self.command("--dry-run")["matches"], 0)

    def test_a_result_from_another_competition_does_not_veto_the_normal_import(self):
        mid = self.game(BDIN)[0]
        self.apply(self.command("--dry-run"))
        self.x("UPDATE core.provider_ids SET provider_key='Other_Cup' WHERE entity_type='competition'")
        self.assertEqual(self.command(mode="repair-opta-extra-time")["matches"], 1)
        self.assertEqual(self.read(mid), BDIN[-1])

    def bdin_events(self):
        mid, _, h, a = self.game(BDIN)
        p1, p2 = [self.x("INSERT INTO core.players(name,country_code) VALUES(%s,'FRA') RETURNING id",
                         (name,)).fetchone()[0] for name in ("Home", "Away")]
        for seq, key, minute, team, player, shot_player, own in (
                (1, "2619252257", 58, h, p1, None, True), (2, "2619252157", 60, h, None, None, False),
                (3, "2619252309", 107, a, p2, p2, False)):
            self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,
                      period,player_id,is_own_goal) VALUES(2023,%s,%s,%s,'goal',%s,'second_half',%s,false)""",
                   (mid, seq, team, minute, player))
            self.x("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,provider_shot_key,minute,
                      period,player_id,is_own_goal,outcome) VALUES(2023,%s,%s,%s,%s,%s,%s,%s,%s,'goal')""",
                   (mid, team, seq, key, minute, "extra_time" if minute == 107 else "second_half", shot_player, own))
        self.x("""INSERT INTO ops.family_provenance(match_id,family,provider) VALUES(%s,'shots','opta')""", (mid,))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
               ('player','opta','home-player',%s),('player','opta','away-player',%s)""", (p1, p2))
        return mid, h, a, p1, p2

    def test_a_thin_report_keeps_the_corroborated_winner_and_one_own_goal(self):
        mid, h, a, p1, p2 = self.bdin_events()
        before = self.snapshot()
        plan = self.command("--dry-run")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.apply(plan)["updated"], 1)
        self.assertEqual(self.read(mid), (1, 2, 1, 1, 1, 2, None, None))
        self.assertEqual(self.x("""SELECT team_id,player_id,is_own_goal,period::text FROM core.match_events
                                 WHERE season_id=2023 AND match_id=%s ORDER BY seq""", (mid,)).fetchall(),
                         [(a, p1, True, "second_half"), (h, None, False, "second_half"), (a, p2, False, "extra_time")])
        done = self.snapshot()
        self.assertEqual(self.command(mode="repair-opta-extra-time")["matches"], 0)
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), done)
        self.assertEqual(done[2:4], before[2:4])

    def test_a_replacement_goal_cannot_inherit_the_credit_of_its_predecessor(self):
        from concurrent.futures import ThreadPoolExecutor
        from time import monotonic

        mid, h, *_ = self.bdin_events()
        preview = self.command("--dry-run")
        self.assertGreater(preview["events"], 0)
        # A concurrent correction is still uncommitted as the collector starts.
        # It replaces the corroborated action in the very same slot on the sheet.
        with ThreadPoolExecutor(1) as pool:
            with self.db.transaction():
                self.x("""UPDATE core.match_events SET minute=51,player_id=NULL
                          WHERE season_id=2023 AND match_id=%s AND seq=1""", (mid,))
                before = self.snapshot()
                job = pool.submit(self.apply, preview, status="changed")
                deadline = monotonic() + 15
                while not job.done() and monotonic() < deadline:
                    if self.x("""SELECT EXISTS (SELECT 1 FROM pg_locks
                                 WHERE NOT granted AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))""").fetchone()[0]:
                        break
                else:
                    self.fail("the collector did not meet the writer of the new event")
            job.result(timeout=30)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.x("""SELECT minute, team_id, is_own_goal FROM core.match_events
                                 WHERE season_id=2023 AND match_id=%s AND seq=1""", (mid,)).fetchone(),
                         (51, h, False))

    def test_a_reviewed_shoot_out_supersedes_a_matching_inference(self):
        mid, *_ = self.game(SHOOTOUT)
        self.x("""UPDATE core.matches SET home_score_90=0,away_score_90=0,
                  home_penalty_score=2,away_penalty_score=4,computed_shootout=ARRAY[2,4]::smallint[]
                  WHERE id=%s""", (mid,))
        expected = self.read(mid)
        preview = self.command("--dry-run")
        self.assertEqual(preview["matches"], 1)
        self.assertFalse(any(preview["phases"].values()))
        self.assertEqual(self.apply(preview)["updated"], 1)
        self.assertEqual(self.x("SELECT computed_shootout FROM core.matches WHERE id=%s", (mid,)).fetchone(), (None,))
        after = self.snapshot()
        self.assertEqual(self.command(mode="repair-opta-extra-time")["matches"], 0)
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.read(mid), expected)
        self.assertEqual(self.snapshot(), after)

    def test_a_review_preserves_the_period_of_goals_and_cards_when_the_clock_is_ambiguous(self):
        mid, _, h, a = self.game(BDIN)
        direct, _, team, _ = self.game(SHOOTOUT)
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period)
                  VALUES (2023,%s,1,%s,'goal',60,'second_half'),(2023,%s,2,%s,'goal',94,'second_half'),
                         (2023,%s,3,%s,'goal',96,'extra_time'),(2023,%s,1,%s,'yellow_card',94,'second_half')""",
               (mid, h, mid, a, mid, a, direct, team))
        before = self.snapshot()[1]
        self.apply(self.command("--dry-run"))
        self.assertEqual(self.snapshot()[1], before)
        self.assertEqual(self.read(mid), (1, 2, 1, 1, 1, 2, None, None))
        self.assertEqual(self.read(direct), (0, 0, 0, 0, None, None, 2, 4))

    def test_the_score_evidence_decides_a_direct_shoot_out_even_after_long_stoppage_time(self):
        mid, _, h, _ = self.game(SHOOTOUT)
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period)
                  VALUES (2023,%s,1,%s,'yellow_card',108,'extra_time')""", (mid, h))
        self.apply(self.command("--dry-run"))
        self.assertEqual(self.x("SELECT period::text FROM core.match_events WHERE match_id=%s", (mid,)).fetchall(),
                         [("second_half",)])
        after = self.snapshot()
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_an_own_goal_does_not_move_its_author_to_the_opposition(self):
        mid, h, a, p1, p2 = self.bdin_events()
        self.apply(self.command("--dry-run"))
        self.assertEqual(self.x("SELECT DISTINCT team_id FROM ops.dirty_scopes WHERE player_id=%s", (p1,)).fetchall(),
                         [(h,)])
        self.assertTrue(self.x("SELECT 1 FROM ops.resource_versions WHERE resource_kind='player' AND resource_id=%s",
                              (p1,)).fetchone())

    def test_a_late_event_rewrite_needs_an_event_only_receipt(self):
        mid, h, a, p1, p2 = self.bdin_events()
        self.apply(self.command("--dry-run"))
        self.x("""UPDATE core.match_events SET team_id=%s,is_own_goal=false
                  WHERE match_id=%s AND season_id=2023 AND seq=1""", (h, mid))
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["events"], sum(plan["phases"].values())), (1, 1, 0))
        self.x("""UPDATE core.match_events SET minute=55 WHERE match_id=%s AND season_id=2023 AND seq=1""", (mid,))
        before = self.snapshot()
        self.apply(plan, status="changed")
        self.assertEqual(self.snapshot(), before)
        self.x("""UPDATE core.match_events SET minute=58 WHERE match_id=%s AND season_id=2023 AND seq=1""", (mid,))
        self.assertEqual(self.apply(self.command("--dry-run"))["updated"], 1)
        self.assertEqual(self.x("""SELECT team_id,player_id,is_own_goal FROM core.match_events
                                 WHERE match_id=%s AND season_id=2023 AND seq=1""", (mid,)).fetchone(), (a, p1, True))
        done = self.snapshot()
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), done)

    def test_other_sources_and_disputed_scorers_cannot_decide_the_side_of_a_goal(self):
        mid, h, a, p1, p2 = self.bdin_events()
        self.x("UPDATE ops.family_provenance SET provider='pitchapi' WHERE match_id=%s AND family='shots'", (mid,))
        with self.subTest("foreign shots"):
            self.assertEqual(self.command("--dry-run")["events"], 0)
        self.x("UPDATE ops.family_provenance SET provider='opta' WHERE match_id=%s AND family='shots'", (mid,))
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                  VALUES('player','opta','home-player','Disputed','LINK_CONFLICT','ignored')""")
        before = self.snapshot()
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["events"]), (1, 0))
        self.apply(plan)
        self.assertEqual(self.read(mid), (1, 2, 1, 1, 1, 2, None, None))
        self.assertEqual(self.snapshot()[1:4], before[1:4])

    def test_an_active_alias_cannot_override_a_different_sealed_owner(self):
        mid, h, a, p1, p2 = self.bdin_events()
        other = self.game(SHOOTOUT)[0]
        preview = self.command("--dry-run", "--provider-key", BDIN[0])
        self.assertEqual(preview["matches"], 1)
        self.assertGreater(preview["events"], 0)
        other_comp = self.x("""SELECT cs.competition_id FROM core.competition_seasons cs
                               JOIN core.matches m ON m.competition_season_id=cs.id WHERE m.id=%s""",
                            (other,)).fetchone()[0]
        for kind, key, wrong in [("competition", "Bulgarian_Cup", other_comp),
                                 ("team", BDIN[1], a), ("match", BDIN[0], other),
                                 ("player", "home-player", p2)]:
            with self.subTest(kind=kind):
                self.x("""INSERT INTO ops.identity_baseline_keys
                          (entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                          VALUES (%s,'opta',%s,%s,true,false,false)""", (kind, key, wrong))
                try:
                    before = self.snapshot()
                    revised = self.command("--dry-run", "--provider-key", BDIN[0])
                    self.assertEqual(revised["matches"], 1 if kind == "player" else 0)
                    self.assertEqual(revised["events"], 0)
                    self.apply(preview, "--provider-key", BDIN[0], status="changed")
                    self.assertEqual(self.snapshot(), before)
                finally:
                    self.x("DELETE FROM ops.identity_baseline_keys WHERE entity_type=%s AND provider_key=%s", (kind, key))

    def test_reviewed_goals_still_respect_a_disputed_player_on_both_replay_paths(self):
        from vega.panna.halves import RawHalves, credit_own_goals, settle_opta_halves

        mid, h, a, p1, p2 = self.bdin_events()
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                  VALUES('player','opta','home-player','Disputed','LINK_CONFLICT','ignored')""")
        self.apply(self.command("--dry-run"))
        before = self.snapshot()[1]
        for path in ("figures", "actions"):
            with self.subTest(path=path), self.db.transaction(force_rollback=True):
                self.x("SET LOCAL ROLE vega_collect")
                if path == "figures":
                    credit_own_goals(self.db, [(2023, mid)])
                else:
                    settle_opta_halves(self.db, {(2023, mid): RawHalves(whole=False)})
                self.assertEqual(self.snapshot()[1], before)

    def test_the_action_import_does_not_restore_a_fictitious_extra_period(self):
        from vega.panna.halves import RawHalves, settle_opta_halves

        mid, _, h, _ = self.game(SHOOTOUT)
        self.apply(self.command("--dry-run"))
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,period)
                  VALUES (2023,%s,1,%s,'yellow_card',108,'second_half')""", (mid, h))
        before = self.snapshot()[1]
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            settle_opta_halves(self.db, {(2023, mid): RawHalves(whole=False)})
        self.assertEqual(self.snapshot()[1], before)

    def test_both_accepted_scores_of_a_reviewed_fixture_survive_the_next_calendar(self):
        from datetime import date
        from vega.panna.reconcile import reconcile_matches

        mid = self.game(BDIN)[0]
        self.apply(self.command("--dry-run"))
        teams = dict(self.x("SELECT provider_key,entity_id FROM core.provider_ids WHERE entity_type='team'"))
        cup, = self.x("SELECT competition_id FROM core.competition_seasons").fetchone()
        key, h, a, sid, day, _ = BDIN
        row = dict(match_id=key,competition="Bulgarian_Cup",season_id=sid,season_raw=f"{sid}/{sid+1}",
                   match_date=date.fromisoformat(day),match_status="Played",home_team_id=h,away_team_id=a,
                   home_team=h,away_team=a,home_score_ht=None,away_score_ht=None,attendance=None)
        for score in [(1, 1), (1, 2), (2, 0)]:
            with self.subTest(score=score), self.db.transaction(force_rollback=True):
                self.x("SET LOCAL ROLE vega_collect")
                fixture = row | dict(home_score=score[0], away_score=score[1])
                reconcile_matches(self.db,[fixture],{"Bulgarian_Cup":cup},teams,{sid})
                expected = (2, 0, None, None, None, None, None, None) if score == (2, 0) else (1, 2, 1, 1, 1, 2, None, None)
                self.assertEqual(self.read(mid), expected)

    def test_scoped_plan_and_exact_parity_around_one_decision(self):
        # Inspect the queries of the CLI itself. A plan for a database with
        # only one game would not catch a cross-history scan.
        from vega.panna import reviewed_results as reviewed
        mid, edition, h, a = self.game(BDIN)
        x = self.x
        x("""INSERT INTO core.matches(competition_season_id,season_id,status,source,match_date,
               home_team_id,away_team_id,home_score,away_score)
               SELECT %s,2023,'finished','opta',date '2023-10-12',%s,%s,0,0 FROM generate_series(1,18000)""",
          (edition, h, a))
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
             SELECT 'match','opta','outside-' || id,id FROM core.matches WHERE id<>%s""", (mid,))
        x("ANALYZE core.matches")
        x("ANALYZE core.provider_ids")
        x("CREATE TEMP TABLE others AS SELECT xmin::text AS original,* FROM core.matches WHERE id<>%s", (mid,))
        def nodes(n):
            yield n
            for child in n.get("Plans", []):
                yield from nodes(child)
        for stmt, values in ((reviewed._KEEP, [mid]), (reviewed._LOOKUP, [BDIN[0]])):
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + stmt, (values,)).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            for n in nodes(plan):
                if n.get("Relation Name") in ("matches", "provider_ids"):
                    self.assertLess(n["Actual Rows"] + n.get("Rows Removed by Filter", 0), 1000, n["Node Type"])
        self.assertEqual(self.apply(self.command("--dry-run"))["updated"], 1)
        self.assertEqual(self.read(mid), (1, 2, 1, 1, 1, 2, None, None))
        self.assertEqual(x("""(TABLE others EXCEPT ALL SELECT xmin::text,* FROM core.matches WHERE id<>%s)
                             UNION ALL (SELECT xmin::text,* FROM core.matches WHERE id<>%s EXCEPT ALL TABLE others)""",
                           (mid, mid)).fetchall(), [])

    def test_the_collector_rejects_malformed_evidence_and_unannounced_phase_removal(self):
        # A normal CLI call can only use the checked-in catalogue. To reproduce
        # a broken build, give a separate collector process a temporary copy.
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from vega.panna import reviewed_results

        self.game(SHOOTOUT)
        row = next(r for r in json.loads(reviewed_results._SOURCE.read_text()) if r["match"] == SHOOTOUT[0])
        before = self.snapshot()
        script = """from vega.panna import reviewed_results, __main__
import sys, pathlib
reviewed_results._SOURCE = pathlib.Path(sys.argv[1])
raise SystemExit(__main__.main(["--mode", "repair-reviewed-results", "--dry-run"]))
"""
        signature = {"match": "m_2Fyfcj", "competition": "l_0ahLw8", "clubs": ["t_1MrEvG", "t_107Djm"]}
        reports = [
            row | {"pitch": signature, "sources": ["https://first.example/map", "https://second.example/report"]},
            row | {"pitch": {}},
            row | {"sources": ["https://"]},
            row | {"before": row["result"], "result": ["0-0", "0-0", None, None]},
            row | {"before": ["0-0", "0-0", "0-0", None]},
            row | {"before": ["0-0", "0-0", "0-0", None], "correction": "no_extra_time"},
            row | {"before": ["0-0", "1-1", None, None]},
            row | {"result": ["0-0", "0-0", None, "8-1"]},
        ]
        with TemporaryDirectory() as work:
            path = Path(work) / "reports.json"
            for entry in [row, *reports]:
                with self.subTest(entry=entry):
                    path.write_text(json.dumps([entry]))
                    proc = subprocess.run([sys.executable, "-c", script, str(path)], capture_output=True,
                                          env=dict(os.environ, V2_DATABASE_URL=role_dsn(DSN, dry_run=True)),
                                          text=True, timeout=30)
                    self.assertEqual(proc.returncode, 0 if entry == row else 1)
                    self.assertEqual(json.loads(proc.stdout)["status"], "ok" if entry == row else "invalid_evidence")
        self.assertEqual(self.snapshot(), before)

    def test_immune_to_a_later_unproven_score_but_not_to_a_different_fixture(self):
        mid, _, h, a = self.game(BDIN)
        self.x("""UPDATE core.matches SET home_score=1,away_score=2,home_score_90=1,away_score_90=1,
                  home_score_et=1,away_score_et=2 WHERE id=%s""", (mid,))
        self.assertEqual(self.command(mode="repair-opta-extra-time")["matches"], 0)
        self.assertEqual(self.read(mid), (1, 2, 1, 1, 1, 2, None, None))
        self.x("UPDATE core.matches SET home_team_id=%s,away_team_id=%s WHERE id=%s", (a, h, mid))
        self.assertEqual(self.command(mode="repair-opta-extra-time")["matches"], 1)
        self.assertEqual(self.read(mid), BDIN[-1])

    def test_an_attested_archive_and_identity_hold_stay_untouched(self):
        m = self.game(BRISTOL)[0]
        self.game(SHOOTOUT)
        self.x("UPDATE core.matches SET archive_key='r:verified' WHERE id=%s", (m,))
        self.x("""INSERT INTO core.archive_match_attestations(season_id,match_id,canonical_key,canonical_date,
               authority_key,proof_sha256,proof) VALUES (2021,%s,'r:verified','2021-11-16','source',repeat('0',64),'{}')""",
               (m,))
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                  VALUES('match','opta',%s,'Reported fixture','MATCH_LINK_CONFLICT','ignored')""", (SHOOTOUT[0],))
        before = self.snapshot()
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.snapshot(), before)
