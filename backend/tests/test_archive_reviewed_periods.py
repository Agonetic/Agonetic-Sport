"""Reproduce the empty goal sheets and the previously repaired European return via the public command."""
import unittest

import test_archive_club_proof as clubs
import test_archive_cup_finals as finals
from template_base import fresh, is_disposable_local_dsn
from vega import archives

DSN = finals.DSN
MODE = "repair-archive-reviewed-periods"
# Independently captured results. The total is already correct. No goal rows
# were supplied, even for the 4-4 replay and the 1-1 second leg.
CASES = (
    (449721, 1976, 2610, 1, "1976-08-30", "1", 4594,
     (1002, "Colchester United", "Colchester United FC", True), (5202, "Millwall", "Millwall FC", False),
     (4, 4), (), (2, 4)),
    (470215, 1980, 2681, 37, "1980-08-12", "1", 4995,
     (5114, "Fulham", "Fulham FC", False), (948, "Peterborough United", "Peterborough United FC", True),
     (1, 1), (), (None, None)),
    (480517, 1983, 2731, 163, "1984-03-25", "final", 962,
     (464, "Liverpool", "Liverpool FC", False), (5116, "Everton", "Everton FC", False),
     (0, 0), (), (None, None)),
    (708780, 2017, 5094, 80, "2017-10-24", "4", 5689,
     (5111, "Manchester City", "Manchester City FC", True), (5185, "Wolverhampton Wanderers", "Wolverhampton Wanderers FC", False),
     (0, 0), (), (4, 1)),
    (719457, 2018, 5135, 68, "2018-09-25", "3", 8186,
     (5185, "Wolverhampton Wanderers", "Wolverhampton Wanderers FC", False), (1005, "Leicester City", "Leicester City FC", True),
     (0, 0), (), (1, 3)),
    (714381, 2018, 5135, 92, "2019-02-24", "Final", 3110,
     (861, "Chelsea", "Chelsea FC", False), (5111, "Manchester City", "Manchester City FC", True),
     (0, 0), (), (3, 4)),
)
# 90 minutes, after extra time. 2018's earlier round went straight to kicks.
PERIODS = ((3, 3, 4, 4), (1, 0, 1, 1), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, None, None), (0, 0, 0, 0))
# The reverse fixture gave Peterborough a 3-2 lead going into this return.
OPENER = (470259, 1980, 2681, 15, "1980-08-09", "1", 5039,
          CASES[1][8], CASES[1][7], (3, 2), (), (None, None))
SEMI_RETURN = (536828, 1995, 2926, 159, "1996-02-21", "semi", 1717,
               (863, "Aston Villa", "Aston Villa FC", True), (5115, "Arsenal", "Arsenal FC", False),
               (0, 0), (), (None, None))
SEMI_OPENER = (536914, 1995, 2926, 157, "1996-02-14", "semi", 1803,
               SEMI_RETURN[8], SEMI_RETURN[7], (2, 2),
               (("Dennis Bergkamp", 26, 1, 0), ("Dennis Bergkamp", 32, 2, 0),
                ("Dwight Yorke", 39, 2, 1), ("Dwight Yorke", 72, 2, 2)), (None, None))


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ReviewedPeriods(unittest.TestCase):
    mode = MODE
    cli = finals.ArchiveCupFinalsTest.cli
    snapshot = finals.ArchiveCupFinalsTest.snapshot
    replay = finals.ArchiveCupFinalsTest.replay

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
        finals.seed(self.db, (*CASES, OPENER))
        # Another scoreless match with the same clubs cannot inherit a decision.
        self.x("""INSERT INTO core.matches(id,season_id,competition_season_id,archive_key,match_date,status,source,
                       home_team_id,home_team_name,away_team_id,away_team_name,home_score,away_score,archive_position)
                  VALUES (999981,2018,5135,'r:engsoccerdata/leaguecup/all/2018:999','2018-09-18','finished',
                         'engsoccerdata',861,'Chelsea',5111,'Manchester City',0,0,10000)""")

    def test_preview_commit_public_pairs_replay_and_second_plan(self):
        original = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual((plan["matches"], plan["known"], plan["absent"], plan["held"], plan["updated"]),
                         (6, 0, 94, {}, 0))
        self.assertEqual((plan["regulation"], plan["extra_time"], plan["shootouts"]), (6, 5, 4))
        token = plan["plan_sha256"]
        self.cli(status="invalid_scope")
        self.cli("--dry-run", "--season", "2018", status="invalid_scope")
        self.cli("--dry-run", "--dry-run", status="invalid_scope")
        self.cli("--dry-run", "--at-most", "1", status="invalid_scope")
        self.cli("--at-most", "101", "--plan-sha256", token, status="invalid_scope")
        self.cli("--at-most", "5", "--plan-sha256", token, status="plan_changed")
        self.cli("--at-most", "6", "--plan-sha256", "0" * 64, status="plan_changed")
        self.assertEqual(self.snapshot(), original)
        result = self.cli("--at-most", "6", "--plan-sha256", token)
        self.assertEqual((result["updated"], result["targets_sha256"]), (6, plan["targets_sha256"]))
        after = self.snapshot()
        self.assertEqual(original[1:-1], after[1:-1])
        self.assertEqual({row["resource_id"] for _, row in after[-1] if row["resource_kind"] == "archive_season"},
                         {case[1] for case in CASES})
        self.assertEqual([r for r in original[0] if r[1]["id"] == 999981],
                         [r for r in after[0] if r[1]["id"] == 999981])
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            for case, periods in zip(CASES, PERIODS, strict=True):
                row = self.x("""SELECT team1,team2,home_score,away_score,home_score_90,away_score_90,home_score_et,
                                       away_score_et,home_penalty_score,away_penalty_score,decided_on_penalties
                                FROM api.archive_matches WHERE season_id=%s AND match_id=%s""",
                             (case[1], case[0])).fetchone()
                self.assertEqual(row, (case[7][1], case[8][1], *case[9], *periods, *case[-1], None))
        self.x("DELETE FROM core.matches WHERE id=999981")
        published = self.snapshot()
        for case in CASES:
            out = self.replay(case)
            self.assertEqual((out["wrote"], out["matches"]), (False, []))
        changed = self.replay(CASES[0], lambda m: m.update(team2="Replacement", round="New round"))
        self.assertEqual(changed["matches"][0]["class"], "held")
        self.cli("--at-most", "6", "--plan-sha256", token, status="plan_changed")
        again = self.cli("--dry-run")
        self.assertEqual((again["matches"], again["known"], again["held"]), (0, 6, {}))
        self.assertEqual(self.cli("--at-most", "1", "--plan-sha256", again["plan_sha256"])["updated"], 0)
        self.assertEqual(self.snapshot(), published)

    def test_data_drift_and_claims_hold_the_entire_approved_batch(self):
        plan = self.cli("--dry-run")
        self.x("UPDATE core.matches SET archive_position=archive_position WHERE id=449721")
        self.cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        plan = self.cli("--dry-run")
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,score_home,score_away)
                  VALUES(1976,449721,0,1002,'goal',43,1,0)""")
        self.x("UPDATE core.matches SET away_score=2 WHERE id=470215")
        self.x("UPDATE core.provider_ids SET entity_id=5111 WHERE provider='vega' AND entity_id=464")
        self.x("UPDATE core.matches SET match_date='2017-10-23' WHERE id=708780")
        self.x("UPDATE core.matches SET home_penalty_score=2 WHERE id=719457")
        self.x("UPDATE core.matches SET computed_extra_time=ARRAY[0,0,0,0]::smallint[] WHERE id=714381")
        before = self.snapshot()
        self.cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        held = self.cli("--dry-run")
        self.assertEqual((held["matches"], held["known"], sum(held["held"].values())), (0, 0, 6))
        self.assertEqual(self.snapshot(), before)

    def test_late_goal_aborts_the_whole_transaction_including_publication(self):
        plan = self.cli("--dry-run")
        self.x("""CREATE FUNCTION core.add_late_event() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN
                    INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,score_home,score_away)
                    VALUES (NEW.season_id,NEW.id,0,NEW.home_team_id,'goal',43,1,0);
                    RETURN NEW;
                  END $$""")
        self.x("""CREATE TRIGGER add_late_event AFTER UPDATE OF home_score_90 ON core.matches
                  FOR EACH ROW WHEN (NEW.id=449721) EXECUTE FUNCTION core.add_late_event()""")
        self.addCleanup(self.x, "DROP FUNCTION core.add_late_event() CASCADE")
        before = self.snapshot()
        self.cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual(self.snapshot(), before)

    def test_return_without_an_opener_is_held_even_if_the_source_gives_its_score(self):
        self.x("DELETE FROM core.matches WHERE archive_key='r:engsoccerdata/leaguecup/all/1980:15' AND season_id=1980")
        before = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual((plan["matches"], plan["known"], plan["held"]), (5, 0, {"first_leg": 1}))
        self.assertEqual(self.snapshot(), before)

    def test_only_the_exact_opener_can_approve_the_return(self):
        for update in ("home_score=0,away_score=0", "match_date='1980-08-08'", "revision=revision+1",
                       "home_team_id=861", "away_team_name='Unrelated'", "round_id=NULL",
                       "home_score_90=3,away_score_90=2", "source='worldclub'"):
            with self.subTest(update=update):
                plan = self.cli("--dry-run")
                self.assertEqual(plan["matches"], 6)
                self.x(f"UPDATE core.matches SET {update} WHERE id=%s", (OPENER[0],))
                before = self.snapshot()
                self.cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
                again = self.cli("--dry-run")
                self.assertEqual((again["matches"], again["held"]), (5, {"first_leg": 1}))
                self.assertEqual(self.snapshot(), before)
                self.x("DELETE FROM core.matches WHERE id=%s", (OPENER[0],))
                finals.seed(self.db, (OPENER,))

    def test_opener_version_and_post_commit_revalidation(self):
        old = self.cli("--dry-run")
        self.x("UPDATE core.matches SET home_score=home_score WHERE id=%s", (OPENER[0],))
        plan = self.cli("--dry-run")
        self.assertNotEqual(plan["plan_sha256"], old["plan_sha256"])
        self.assertEqual(plan["targets_sha256"], old["targets_sha256"])
        self.cli("--at-most", "6", "--plan-sha256", old["plan_sha256"], status="plan_changed")
        original = self.snapshot()
        self.assertEqual(self.cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"])["updated"], 6)
        published = self.snapshot()
        self.assertEqual([r for r in original[0] if r[1]["id"] == OPENER[0]],
                         [r for r in published[0] if r[1]["id"] == OPENER[0]])
        out = self.replay(OPENER, lambda m: m.update(score=[0, 0], source={"final": [0, 0]}))
        self.assertEqual([m["class"] for m in out["matches"]], ["held"])
        self.assertEqual(self.snapshot(), published)
        self.x("UPDATE core.matches SET home_score=0,away_score=0 WHERE id=%s", (OPENER[0],))
        after = self.cli("--dry-run")
        self.assertEqual((after["matches"], after["known"], after["held"]), (0, 5, {"first_leg": 1}))

    def test_late_change_to_the_opener_rolls_back_the_return_and_publication(self):
        plan = self.cli("--dry-run")
        self.x("""CREATE FUNCTION core.change_opener() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN
                    UPDATE core.matches SET home_score=0,away_score=0
                    WHERE season_id=1980 AND archive_key='r:engsoccerdata/leaguecup/all/1980:15';
                    RETURN NEW;
                  END $$""")
        self.x("""CREATE TRIGGER change_opener AFTER UPDATE OF home_score_90 ON core.matches
                  FOR EACH ROW WHEN (NEW.id=470215) EXECUTE FUNCTION core.change_opener()""")
        self.addCleanup(self.x, "DROP FUNCTION core.change_opener() CASCADE")
        before = self.snapshot()
        self.cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual(self.snapshot(), before)

    def test_a_rewritten_identical_opener_cannot_replace_the_approved_witness_during_apply(self):
        plan = self.cli("--dry-run")
        self.x("""CREATE FUNCTION core.rewrite_opener() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN
                    UPDATE core.matches SET home_score=home_score
                    WHERE season_id=1980 AND archive_key='r:engsoccerdata/leaguecup/all/1980:15';
                    RETURN NEW;
                  END $$""")
        self.x("""CREATE TRIGGER rewrite_opener AFTER UPDATE OF home_score_90 ON core.matches
                  FOR EACH ROW WHEN (NEW.id=470215) EXECUTE FUNCTION core.rewrite_opener()""")
        self.addCleanup(self.x, "DROP FUNCTION core.rewrite_opener() CASCADE")
        before = self.snapshot()
        self.cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        self.assertEqual(self.snapshot(), before)

    def test_an_opener_with_goals_must_keep_its_complete_clock_and_names(self):
        finals.seed(self.db, (SEMI_OPENER, SEMI_RETURN))
        plan = self.cli("--dry-run")
        self.assertEqual(plan["matches"], 7)
        original = self.snapshot()
        self.assertEqual(self.replay(SEMI_OPENER)["matches"], [])
        changed = self.replay(SEMI_OPENER, lambda m: m["goals"][0].update(player="Unrelated"))
        self.assertEqual([m["class"] for m in changed["matches"]], ["held"])
        self.assertEqual(original, self.snapshot())
        self.x("UPDATE core.match_events SET minute=27 WHERE season_id=1995 AND match_id=536914 AND seq=0")
        before = self.snapshot()
        self.cli("--at-most", "7", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        held = self.cli("--dry-run")
        self.assertEqual((held["matches"], held["held"]), (6, {"first_leg": 1}))
        self.assertEqual(self.snapshot(), before)

    def test_new_events_on_an_empty_opener_are_never_silent(self):
        plan = self.cli("--dry-run")
        self.x("""INSERT INTO core.match_events(season_id,match_id,seq,team_id,event_type,minute,score_home,score_away)
                  VALUES(1980,%s,0,948,'goal',43,1,0)""", (OPENER[0],))
        before = self.snapshot()
        self.cli("--at-most", "6", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
        after = self.cli("--dry-run")
        self.assertEqual((after["matches"], after["held"]), (5, {"first_leg": 1}))
        self.assertEqual(self.snapshot(), before)

    def test_only_ordinary_unreviewed_result_is_imported_into_a_fresh_season(self):
        self.x("DELETE FROM core.matches WHERE season_id=1976")
        self.x("DELETE FROM core.rounds WHERE competition_season_id=2610")
        self.x("DELETE FROM core.competition_seasons WHERE id=2610")
        out = self.replay(CASES[0])
        self.assertTrue(out["wrote"])
        self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,
                                          away_score_et,home_penalty_score,away_penalty_score
                                   FROM core.matches WHERE season_id=1976""").fetchone(), (4, 4) + (None,) * 6)

    def test_an_existing_unrelated_competition_does_not_block_a_new_edition(self):
        self.x("DELETE FROM core.matches WHERE season_id=1976")
        self.x("DELETE FROM core.rounds WHERE competition_season_id=2610")
        self.x("""UPDATE core.competition_seasons SET archive_key='g:other', archive_name='Other',
                  archive_position=1 WHERE id=2610""")
        match = finals.incoming(CASES[0])
        data = dict(matches=[match], competitions=[
            dict(id=match["competitionId"], name="League Cup", country="Angleterre"),
            dict(id="g:other", name="Other", country="Angleterre")])
        with self.db.transaction():
            out = archives._season(self.db, "1976/1977", data, archives.provider_of, {}, {}, write=True)
        self.assertIsNone(out["refused"])
        self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,
                                          away_score_et,home_penalty_score,away_penalty_score
                                   FROM core.matches WHERE season_id=1976""").fetchone(), (4, 4) + (None,) * 6)

    def test_the_replay_manifest_seals_every_reviewed_dependency(self):
        manifest = archives.code_manifest()
        for path in ("panna/reviewed_results.py", "panna/archive_reviewed_periods.py",
                     "sources/data/reviewed_archive_periods.json", "sources/data/reviewed_archive_club_proofs.json"):
            self.assertIn("vega/" + path, manifest)

    def test_import_never_assigns_a_club_round_or_event_to_a_reviewed_key(self):
        self.x("DELETE FROM core.matches WHERE id=999981")
        for change in (lambda m: m.update(team1="Unrelated", round="Unknown"),
                       lambda m: m.update(date="1976-08-29"),
                       lambda m: m.update(goals=[dict(side="home", minute="23", score=[1, 0], player="Other")])):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                before = self.snapshot()
                out = self.replay(CASES[0], change)
                self.assertEqual([m["class"] for m in out["matches"]], ["held"])
                self.assertFalse(out["wrote"])
                self.assertEqual(self.snapshot(), before)
        self.x("DELETE FROM core.matches WHERE id=449721")
        before = self.snapshot()
        out = self.replay(CASES[0])
        self.assertEqual([m["class"] for m in out["matches"]], ["held"])
        self.assertEqual(self.snapshot(), before)


@unittest.skipUnless(DSN, "dedicated disposable archive database required")
class ReviewedEuropeanReturn(unittest.TestCase):
    mode = MODE
    cli = finals.ArchiveCupFinalsTest.cli
    snapshot = finals.ArchiveCupFinalsTest.snapshot
    link = clubs.ArchiveClubProof.link

    def setUp(self):
        clubs.ArchiveClubProof.setUp(self)
        # Reproduce the earlier, independently approved club correction first.
        self.x("UPDATE core.matches SET archive_position=2831 WHERE id=19869")
        preview = clubs.ArchiveClubProof.repair(self, dry_run=True)
        result = clubs.ArchiveClubProof.repair(self, at_most=5, plan_sha256=preview["plan_sha256"])
        self.assertEqual(result["updated"], 5)

    def test_only_the_proved_return_changes_and_its_five_events_stay_put(self):
        before = self.snapshot()
        plan = self.cli("--dry-run")
        self.assertEqual((plan["matches"], plan["shootouts"], plan["held"]), (1, 0, {}))
        self.assertEqual(self.cli("--at-most", "1", "--plan-sha256", plan["plan_sha256"])["updated"], 1)
        after = self.snapshot()
        self.assertEqual(before[1:-1], after[1:-1])
        self.assertEqual([r for r in before[0] if r[1]["id"] != 19869],
                         [r for r in after[0] if r[1]["id"] != 19869])
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_read")
            self.assertEqual(self.x("""SELECT team1,team2,home_score,away_score,home_score_90,away_score_90,
                                              home_score_et,away_score_et,home_penalty_score,away_penalty_score
                                       FROM api.archive_matches WHERE season_id=2019 AND match_id=19869""").fetchone(),
                             ("İstanbul Başakşehir", "Sporting CP", 4, 1, 3, 1, 4, 1, None, None))
        self.assertEqual(self.cli("--dry-run")["known"], 1)
        self.assertEqual(self.snapshot(), after)

    def test_first_leg_conflicts_and_changed_goal_evidence_invalidate_the_preview(self):
        for sql in ("UPDATE core.matches SET home_score=0 WHERE id=20156",
                    "UPDATE core.match_events SET minute=118 WHERE season_id=2019 AND match_id=19869 AND seq=4",
                    "UPDATE core.provider_ids SET is_current=false WHERE entity_type='team' AND provider='uefa' AND entity_id=4721"):
            with self.subTest(sql=sql):
                plan = self.cli("--dry-run")
                self.assertEqual(plan["matches"], 1)
                self.x(sql)
                before = self.snapshot()
                self.cli("--at-most", "1", "--plan-sha256", plan["plan_sha256"], status="plan_changed")
                held = self.cli("--dry-run")
                self.assertEqual((held["matches"], sum(held["held"].values())), (0, 1))
                self.assertEqual(self.snapshot(), before)
                self.x("UPDATE core.matches SET home_score=3 WHERE id=20156")
                self.x("UPDATE core.match_events SET minute=119 WHERE season_id=2019 AND match_id=19869 AND seq=4")
                self.x("UPDATE core.provider_ids SET is_current=true WHERE entity_type='team' AND provider='uefa' AND entity_id=4721")
