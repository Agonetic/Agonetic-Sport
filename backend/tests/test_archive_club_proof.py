"""The five formerly unresolvable goal sheets, read and repaired under the collector role."""
import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega import archives
from vega.store import Store

DSN = os.getenv("VEGA_V2_ARCHIVE_CORRECTIONS_TEST_DSN")

# Independent fixture from the sports and identity snapshots. No production connection.
CLUBS = {
    707: ('Barcelona SC', 'ECU', '50127xit7gxvh20pvvv2lyh0r', 't_2fucJi', None, '3523'),
    740: ('FC Barcelona', 'ESP', 'agh9ifb2mw3ivjusgedj7c3fe', 't_32jSEF', '50080', '131'),
    749: ('Racing Club de Lens', 'FRA', '3xedluek08t2ka7oypwuullcn', 't_38NVJO', '52277', '826'),
    886: ('FC København', 'DEN', 'b3r6d8ydtmtjckam6pku9y400', 't_4eCFHQ', '52709', '190'),
    4691: ('Paris Saint-Germain FC', 'FRA', '2b3mar72yy8d6uvat1ka6tn3r', 't_41iFW3', '52747', '583'),
    4721: ('İstanbul Başakşehir Futbol Kulübü', 'TUR', '47njg6cmlx5q3fvdsupd2n6qu', 't_0vXWmF', '2600288', '6890'),
    5105: ('Sporting Clube de Portugal', 'POR', '7catg5lpivcmpf4xhggh6d8rk', 't_1TAfIz', '50149', '336'),
    5258: ('Derry City FC', 'IRL', '90mig1t9vpe2a8ckksz0oo29g', 't_1GZDl1', '50086', '920'),
    13946: ('Ethnikos Achna FC', None, '1a7errx0ntp8kjg0ndi0i61ff', None, None, '4590'),
}

WITNESSES = (
    (19298, 2019, 413, '2020-03-12', 4721, 886, 'İstanbul Başakşehir', 'FC København', 1, 0, 'g:europa-league:2020-03-12:1992', None),
    (20156, 2019, 413, '2020-02-20', 5105, 4721, 'Sporting CP', 'İstanbul Başakşehir', 3, 1, 'g:europa-league:2020-02-20:1969', None),
    (725354, 2020, 5248, '2021-02-16', 740, 4691, 'FC Barcelona', 'Paris Saint-Germain', 1, 4, 'g:champions-league:2021-02-16:2146', None),
    (761523, 2023, 769, '2023-08-17', 5258, 16042, None, None, 1, 0, None, '6c2zz5wbm2bbyeul8mbo3ei38'),
    (765483, 2023, 98176, '2024-01-12', 13946, 5528, None, None, 2, 1, None, '99eteyx4qftlp0ehdylguta1g'),
    (765636, 2024, 98177, '2024-09-14', 13946, 17608, None, None, 2, 3, None, '8aajghzyivhc9s2ya2k7bor2s'),
    (800063, 2026, 797, '2026-07-16', 5258, 5208, None, None, 1, 2, None, '47oy7cg3s0fhu45txg6soirys'),
)

RETURNS = (
    (17074, 2019, 413, 'g:europa-league:2020-08-05:1993', 3878, 'FC København', 'İstanbul Başakşehir', 886, 4721, [0, 1],
     [(4, 'Jonas Wind', 1, 0), (53, 'Jonas Wind', 2, 0), (62, 'Rasmus Falk', 3, 0)]),
    (19869, 2019, 413, 'g:europa-league:2020-02-27:1985', 4415, 'İstanbul Başakşehir', 'Sporting CP', 4721, 5105, [1, 3],
     [(31, 'Martin Škrtel', 1, 0), (45, 'Danijel Aleksić', 2, 0), (68, 'Luciano Vietto', 2, 1), (90, 'Edin Višća', 3, 1), (119, 'Edin Višća', 4, 1)]),
    (617023, 2006, 3268, 'g:europa-league:2006-09-28:1837', 10954, 'Paris Saint-Germain', 'Derry City', 4691, 5258, [0, 0],
     [(7, 'Édouard Cissé', 1, 0), (42, 'Pauleta', 2, 0)]),
    (617026, 2006, 3268, 'g:europa-league:2006-09-28:1840', 10957, 'RC Lens', 'Ethnikos Achna', 749, 13946, [0, 0],
     [(11, 'Aruna Dindane', 1, 0), (63, 'Issam Jemâa', 2, 0), (64, 'Daniel Cousin', 3, 0), (71, 'Milan Belić', 3, 1)]),
    (724352, 2020, 5248, 'g:champions-league:2021-03-10:2157', 12619, 'Paris Saint-Germain', 'FC Barcelona', 4691, 740, [4, 1],
     [(31, 'Kylian Mbappé', 1, 0), (37, 'Lionel Messi', 1, 1)]),
)


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ArchiveClubProof(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_archive_corrections_test",)):
            raise RuntimeError("local archive test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        with self.db.transaction():
            for sid, eid, league in ((2006, 3268, "g:europa-league"), (2019, 413, "g:europa-league"),
                                     (2020, 5248, "g:champions-league"), (2023, 769, None),
                                     (2023, 98176, None), (2024, 98177, None), (2026, 797, None)):
                Store(self.db).season(f"{sid}/{sid+1}")
                self.x("INSERT INTO core.competitions(id,name) VALUES (%s,'Competition')", (eid,))
                self.x("""INSERT INTO core.competition_seasons
                             (id,competition_id,season_id,native_label,archive_key,archive_country,archive_name,archive_position)
                          VALUES (%s,%s,%s,%s,%s,'Europe','Competition',0)""", (eid, eid, sid, f"{sid}/{sid+1}", league))
            for tid, (name, country, *keys) in CLUBS.items():
                if country:
                    self.x("INSERT INTO core.countries(code) VALUES (%s) ON CONFLICT DO NOTHING", (country,))
                self.x("INSERT INTO core.teams(id,name,country_code) VALUES (%s,%s,%s)", (tid, name, country))
                for provider, key in zip(("opta", "pitchapi", "uefa", "transfermarkt"), keys):
                    if key is not None:
                        self.link(tid, provider, key)
            self.x("""INSERT INTO core.teams(id,name,merged_into)
                      VALUES (3965,'İstanbul Başakşehir',4721),(4361,'İstanbul Başakşehir',4721)""")
            self.link(707, "openfootball", "name:FC Barcelona")
            for tid, alias, active in ((740, "espagne:fc barcelona", True), (707, "europe:fc barcelona", True),
                                       (886, "europe:fc kbenhavn", True), (749, "europe:rc lens", False),
                                       (4691, "europe:paris saint germain", False), (5105, "europe:sporting cp", False),
                                       (4721, "europe:istanbul basaksehir", False), (4721, "turquie:istanbul basaksehir", True)):
                self.link(tid, "vega", "archive:" + alias, active)
            self.x("""INSERT INTO ops.identity_corrections(entity_type,provider,provider_key,entity_id,is_current,actor)
                      VALUES ('team','vega','archive:turquie:istanbul basaksehir',4721,true,'approved')""")
            for mid, sid, eid, day, h, a, hn, an, hg, ag, key, opta in WITNESSES:
                if opta:
                    self.x("INSERT INTO core.teams(id,name) VALUES (%s,'Opponent')", (a,))
                self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,match_date,home_team_id,away_team_id,
                             home_team_name,away_team_name,home_score,away_score,archive_key,status,source)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'finished',%s)""",
                       (mid, sid, eid, day, h, a, hn, an, hg, ag, key, "opta" if opta else "worldclub"))
                if opta:
                    self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                              VALUES('match','opta',%s,%s)""", (opta, mid))
            self.x("""INSERT INTO core.team_side_corrections(match_id,season_id,side,from_team,to_team,from_key,to_key,
                         correction,proof_sha256) VALUES (725354,2020,'home',707,740,'t_2fucJi','t_32jSEF','barcelona-740',
                         '9bcd100b0653f8f5aa4e1d67e92198a94fb8f717c908ffb6d17be76a1c7d830d')""")
            for mid, sid, eid, key, legacy, home, away, _, _, first, goals in RETURNS:
                hg, ag = goals[-1][-2:]
                sep = "\t"*9 + "\n" + "\t"*18 + "\n" + "\t"*10
                suffix = "n.V." if mid == 19869 else ""
                label = f"{home} vs. {away} {hg}:{ag} {suffix}{sep}(Hinspiel {first[0]}:{first[1]})"
                self.x("INSERT INTO core.teams(id,name) VALUES (%s,%s)", (legacy, label))
                self.link(legacy, "vega", "archive:europe:" + archives.normalize(label))
                self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,home_team_id,
                             home_team_name,home_score,away_score,status,source,revision)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'finished','worldclub',1)""",
                       (mid, sid, eid, key, key.split(":")[2], legacy, label, hg, ag))
                for seq, (minute, player, h, a) in enumerate(goals):
                    self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,player_name,
                                 minute,source_minute,score_home,score_away) VALUES(%s,%s,%s,%s,'goal',%s,%s,%s,%s,%s)""",
                           (sid, mid, seq, legacy, player, minute, str(minute), h, a))

    def link(self, tid, provider, key, current=True):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                  VALUES ('team',%s,%s,%s,%s)""", (provider, key, tid, current))
        if provider == "transfermarkt":
            self.x("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule)
                      VALUES ('team',%s,%s,%s,'reviewed')""", (provider, key, tid))
        origin = {"archive:europe:istanbul basaksehir": 4361, "archive:turquie:istanbul basaksehir": 3965}.get(key, tid)
        self.x("""INSERT INTO ops.identity_baseline_keys VALUES ('team',%s,%s,%s,%s,false,false)""",
               (provider, key, origin, current or origin != tid))

    def repair(self, **args):
        from vega.panna import archive_club_proof
        self.x("SET ROLE vega_collect")
        try:
            return archive_club_proof.repair(self.db, **args)
        finally:
            self.x("RESET ROLE")

    def snapshot(self):
        return [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY 2").fetchall()
                for table in ("core.matches", "core.match_events", "core.teams", "core.provider_ids",
                              "core.team_side_corrections", "ops.resource_versions")]

    def test_operator_only_publishes_the_dry_run_and_rejects_other_modes_options(self):
        def run(*args, expected="ok"):
            options = "-c%20role%3Dvega_collect"
            if "--dry-run" in args:
                options += "%20-c%20default_transaction_read_only%3Don"
            proc = subprocess.run(
                [sys.executable, "-m", "vega.panna", "--mode", "repair-archive-club-proof", *args],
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
        self.assertEqual((preview["matches"], preview["goals"], preview["updated"]), (5, 16, 0))
        token = preview["plan_sha256"]
        run(expected="invalid_scope")
        run("--season", "2019", "--dry-run", expected="invalid_scope")
        run("--dry-run", "--dry-run", expected="invalid_scope")
        run("--at-most", "6", "--plan-sha256", token, expected="invalid_scope")
        run("--at-most", "4", "--plan-sha256", token, expected="plan_changed")
        run("--at-most", "5", "--plan-sha256", "0" * 64, expected="plan_changed")
        self.assertEqual(self.snapshot(), before)
        applied = run("--at-most", "5", "--plan-sha256", token)
        self.assertEqual((applied["updated"], applied["targets_sha256"]), (5, preview["targets_sha256"]))
        after = self.snapshot()
        self.assertNotEqual(before, after)
        self.assertEqual(run("--dry-run")["matches"], 0)
        run("--at-most", "5", "--plan-sha256", token, expected="plan_changed")
        self.assertEqual(self.snapshot(), after)

    def test_preview_write_publish_and_replay_all_five_without_touching_other_facts(self):
        before = self.snapshot()
        preview = self.repair(dry_run=True)
        self.assertEqual((preview["matches"], preview["goals"], preview["updated"]), (5, 16, 0), preview)
        self.assertRegex(preview["targets_sha256"], r"^[a-f0-9]{64}$")
        token = preview["plan_sha256"]
        self.assertEqual(self.repair()["status"], "invalid_scope")
        self.assertEqual(self.repair(at_most=6, plan_sha256=token)["status"], "invalid_scope")
        self.assertEqual(self.repair(dry_run=True, at_most=5)["status"], "invalid_scope")
        self.assertEqual(self.repair(at_most=4, plan_sha256=token)["status"], "plan_changed")
        self.assertEqual(self.repair(at_most=5, plan_sha256="0"*64)["status"], "plan_changed")
        self.assertEqual(self.snapshot(), before)
        self.x("""CREATE TEMP VIEW rest AS
               SELECT 'm'::text kind,to_jsonb(m) - ARRAY['home_team_name','away_team_name','home_team_id',
                    'away_team_id','revision','updated_at'] payload FROM core.matches m
               UNION ALL SELECT 'g',to_jsonb(e)-'team_id' FROM core.match_events e""")
        self.x("CREATE TEMP TABLE saved AS TABLE rest")
        done = self.repair(at_most=5, plan_sha256=token)
        self.assertEqual(done["updated"], 5, done)
        self.assertFalse(self.x("(TABLE saved EXCEPT ALL TABLE rest) UNION ALL (TABLE rest EXCEPT ALL TABLE saved)").fetchall())
        self.assertEqual(self.snapshot()[2:5], before[2:5])
        self.assertEqual(self.x("SELECT resource_id FROM ops.resource_versions WHERE resource_kind='archive_season' ORDER BY 1").fetchall(),
                         [(2006,), (2019,), (2020,)])
        for mid, sid, eid, key, legacy, home, away, h, a, first, goals in RETURNS:
            self.assertEqual(self.x("""SELECT home_team_id,away_team_id,revision FROM core.matches WHERE id=%s""",
                                    (mid,)).fetchone(), (h, a, 2))
            self.assertEqual(self.x("SELECT team1,team2 FROM api.archive_matches WHERE match_id=%s", (mid,)).fetchone(), (home, away))
            names = [home if v[2] > (goals[i-1][2] if i else 0) else away for i, v in enumerate(goals)]
            self.assertEqual(self.x("SELECT team,minute FROM api.archive_goals WHERE match_id=%s ORDER BY seq", (mid,)).fetchall(),
                             [(club, str(goal[0])) for club, goal in zip(names, goals)])
        self.assertEqual(self.repair(at_most=5, plan_sha256=token)["status"], "plan_changed")
        # A separate, reviewed phase repair can follow the club repair.
        self.x("""UPDATE core.matches SET home_score_90=3,away_score_90=1,home_score_et=4,away_score_et=1,
                  revision=3 WHERE id=19869""")
        after = self.snapshot()
        again = self.repair(dry_run=True)
        self.assertEqual((again["matches"], again["known"]), (0, 5))
        self.assertEqual(self.repair(at_most=5, plan_sha256=again["plan_sha256"])["updated"], 0)
        self.assertEqual(self.snapshot(), after)

    def test_conflicts_in_the_registry_or_the_first_leg_stop_the_affected_rows(self):
        token = self.repair(dry_run=True)["plan_sha256"]
        self.x("UPDATE core.teams SET merged_into=NULL WHERE id=4361")
        self.x("UPDATE core.matches SET home_team_id=707 WHERE id=725354")
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                  VALUES('team','vega','archive:europe:derry city','Derry City',ARRAY[5258],'pending')""")
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND provider='transfermarkt' AND entity_id=13946")
        before = self.snapshot()
        self.assertEqual(self.repair(at_most=5, plan_sha256=token)["status"], "plan_changed")
        self.assertEqual(self.repair(dry_run=True)["matches"], 0)
        self.assertEqual(before, self.snapshot())

    def test_original_alias_and_sealed_links_may_not_change_ownership(self):
        self.x("""UPDATE core.provider_ids SET is_current=false
                  WHERE entity_type='team' AND provider='vega' AND entity_id=10954""")
        self.x("""DELETE FROM ops.identity_baseline_keys WHERE entity_type='team' AND provider='opta'
                  AND entity_id IN (13946,4721)""")
        self.x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                  VALUES('team','openfootball','name:FC Barcelona','FC Barcelona',ARRAY[707],'pending')""")
        self.assertEqual(self.repair(dry_run=True)["matches"], 0)

    def test_incomplete_goals_modern_facts_and_external_claims_are_never_overwritten(self):
        self.x("DELETE FROM core.match_events WHERE match_id=19869 AND seq=3")
        self.x("UPDATE core.match_events SET player_name='Changed' WHERE match_id=17074 AND seq=0")
        self.x("INSERT INTO core.shots(season_id,match_id,shot_no,team_id) VALUES(2006,617026,1,749)")
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (617023,'summary','opta')")
        self.x("UPDATE core.matches SET home_score_90=1 WHERE id=724352")
        self.assertEqual(self.repair(dry_run=True)["matches"], 0)

    def test_conflicting_spellings_and_missing_witnesses_are_not_a_license_to_guess(self):
        self.link(5258, "vega", "archive:europe:ethnikos achna")
        self.x("UPDATE core.matches SET home_team_id=740 WHERE id=761523")
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND provider='uefa' AND entity_id=740")
        self.x("UPDATE core.matches SET home_score=9 WHERE id=19298")
        self.x("UPDATE core.matches SET match_date='2020-02-26' WHERE id=19869")
        self.assertEqual(self.repair(dry_run=True)["matches"], 0)

    def test_a_witness_changing_after_preview_invalidates_the_whole_transaction(self):
        token = self.repair(dry_run=True)["plan_sha256"]
        self.x("UPDATE core.matches SET away_team_id=740 WHERE id=765636")
        before = self.snapshot()
        self.assertEqual(self.repair(at_most=5, plan_sha256=token)["status"], "plan_changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.repair(dry_run=True)["matches"], 4)

    def test_a_secondary_owner_in_dispute_or_a_lost_link_blocks_its_club(self):
        self.link(5258, "wikidata", "Q459622")
        self.x("""INSERT INTO ops.provider_link_conflicts(entity_type,provider,provider_key,entity_id,reason)
                  VALUES('team','wikidata','Q459622',999,'other_owner')""")
        self.x("DELETE FROM ops.provider_links WHERE entity_type='team' AND provider='transfermarkt' AND entity_id=13946")
        self.x("UPDATE core.team_side_corrections SET to_key='other_key' WHERE match_id=725354")
        preview = self.repair(dry_run=True)
        self.assertEqual((preview["matches"], preview["held"]), (2, {"identity": 3}), preview)

    def test_a_new_claim_on_the_official_ethnikos_key_needs_another_review(self):
        self.link(999, "uefa", "3306")
        preview = self.repair(dry_run=True)
        self.assertEqual((preview["matches"], preview["held"]), (4, {"identity": 1}), preview)

    def test_isolated_modern_facts_and_match_keys_prevent_any_reseating(self):
        self.x("""INSERT INTO core.team_match_advanced(season_id,match_id,team_id)
                  VALUES(2019,17074,3878)""")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES('match','openfootball','other',19869),('match','uefa','84852',617023)""")
        self.x("INSERT INTO core.match_coverage(season_id,match_id) VALUES(2006,617026)")
        self.x("INSERT INTO core.pass_network_teams(season_id,match_id,team_id) VALUES(2020,724352,12619)")
        before = self.snapshot()
        self.assertEqual(self.repair(dry_run=True)["matches"], 0)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
