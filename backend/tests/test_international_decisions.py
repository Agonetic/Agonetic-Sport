"""Reproduce the original feed, publish its independently checked results and read the edition again."""

from datetime import datetime, timezone
import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega.sources import cups, SourceError


DSN = os.environ.get("VEGA_V2_SOURCES_TEST_DSN")
FINAL = "2026-01-18|Morocco|Senegal"
KICKS = "2021-07-02|Peru|Paraguay"
EXTRA = "2021-08-01|United States|Mexico"
OTHER = "2021-07-03|Argentina|Ecuador"
AFCON = "afcon", "2025"
GENERIC = "internationals", "2021/2022"
NONE = (None, None)


def fixture(key, score, stage=None):
    day, home, away = key.split("|")
    return dict(key=("internationals:" if stage else "afcon:") + key, date=day, home=home, away=away,
                homeId=home, awayId=away, score=list(score), round=stage, status="finished", neutral=bool(stage))


@unittest.skipUnless(DSN, "local test database")
class InternationalDecisions(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError("local test database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.body = [fixture(KICKS, (3, 3), "Copa América"), fixture(EXTRA, (1, 0), "Gold Cup"),
                     fixture(OTHER, (3, 0), "Copa América")]
        self.final = fixture(FINAL, (3, 0))
        self.save(AFCON, [self.final])
        self.save(GENERIC, self.body)
        # Reproduce the historical ledger as it was before the reviewed split was available.
        self.x("""UPDATE core.matches SET home_score=CASE WHEN home_team_name='Morocco' THEN 3 ELSE home_score END,
                  away_score=CASE WHEN home_team_name='Morocco' THEN 0 ELSE away_score END,
                  home_score_90=NULL,away_score_90=NULL,home_score_et=NULL,away_score_et=NULL,
                  home_penalty_score=NULL,away_penalty_score=NULL""")

    def save(self, edition, rows, title="Results"):
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            return cups.save(self.db, "nations-results", *edition, {"name": title, "matches": rows}, datetime.now(timezone.utc))

    def command(self, *args, status="ok"):
        env = dict(os.environ, V2_DATABASE_URL=DSN + "?options=-c%20role%3Dvega_collect")
        if "--dry-run" in args:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        result = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", "repair-international-results", *args],
                                env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, int(status != "ok"), result.stderr[-400:] or result.stdout)
        data = json.loads(result.stdout)
        self.assertEqual(data["status"], status, data)
        return data

    def apply(self, plan, status="ok", limit=None):
        return self.command("--at-most", str(limit or plan["matches"]), "--plan-sha256", plan["plan"], status=status)

    def read(self):
        return {key: tuple(row) for key, *row in self.x("""
            SELECT key,home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                   home_penalty_score,away_penalty_score FROM api.cup_matches""")}

    def snapshot(self):
        return [self.x(f"SELECT xmin::text,* FROM {table} ORDER BY {order}").fetchall() for table, order in (
            ("core.matches", "id"), ("core.competition_seasons", "id"), ("core.match_events", "match_id,seq"),
            ("core.international_goals", "match_id,position"), ("core.provider_ids", "entity_type,provider,provider_key"),
            ("ops.resource_versions", "resource_kind,resource_id"))]

    def test_published_results_survive_both_exact_and_changed_imports(self):
        before = self.snapshot()
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["held"]), (3, {}))
        self.assertEqual(before, self.snapshot())
        self.apply(plan, "over_limit", limit=2)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.apply(plan)["updated"], 3)
        after = self.snapshot()
        self.assertEqual(before[2:5], after[2:5])
        self.assertNotEqual(before[-1], after[-1])
        expected = {FINAL: (0, 1, 0, 0, 0, 1, *NONE), KICKS: (3, 3, 3, 3, *NONE, 4, 3),
                    EXTRA: (1, 0, 0, 0, 1, 0, *NONE), OTHER: (3, 0, *NONE, *NONE, *NONE)}
        self.assertEqual(self.read(), expected)
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.apply(plan, "changed")
        self.assertEqual(self.snapshot(), after)
        for title in ("Results", "New title"):
            self.assertEqual(self.save(AFCON, [self.final], title), 0)
            self.assertEqual(self.save(GENERIC, self.body, title), 0)
        self.assertEqual(self.save(AFCON, [dict(self.final, score=[0, 1])]), 0)
        self.assertEqual(self.read(), expected)
        self.assertEqual(self.snapshot()[0], after[0])

    def test_changed_result_or_team_cannot_reuse_a_preview_or_replace_a_decision(self):
        plan = self.command("--dry-run")
        self.x("UPDATE core.matches SET revision=revision+1 WHERE home_team_name='Morocco'")
        before = self.snapshot()
        self.apply(plan, "changed")
        self.assertEqual(before, self.snapshot())
        self.apply(self.command("--dry-run"))
        for change in (dict(score=[1, 0]), dict(date="2026-01-19"), dict(awayId="Someone else"), dict(away="Other"),
                       dict(status="not_started", score=None), dict(penalties=[5, 4])):
            before = self.snapshot()
            with self.assertRaises(SourceError):
                self.save(AFCON, [dict(self.final, **change)], "Updated")
            self.assertEqual(self.snapshot(), before)

    def test_conflicts_in_keys_dates_or_prior_phases_are_isolated(self):
        self.x("UPDATE core.matches SET home_score_90=1,away_score_90=0 WHERE home_team_name='United States'")
        self.x("UPDATE core.matches SET match_date=match_date+1 WHERE home_team_name='Peru'")
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'match','opta','claimed',id FROM core.matches WHERE home_team_name='Morocco'""")
        before = self.snapshot()
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], len(plan["held"])), (0, 3))
        self.assertEqual(before, self.snapshot())

    def test_conflicting_goal_credits_and_a_changed_preview_keep_all_rows_untouched(self):
        plan = self.command("--dry-run")
        self.x("""INSERT INTO core.international_goals(match_id,position,side,minute,own_goal,penalty)
                  SELECT id,1,'home',73,false,false FROM core.matches WHERE home_team_name='Morocco'""")
        before = self.snapshot()
        self.apply(plan, "changed")
        self.assertEqual(before, self.snapshot())
        current = self.command("--dry-run")
        self.assertEqual(current["matches"], 2)
        self.assertIn(FINAL, current["held"])
        self.assertEqual(self.apply(current)["updated"], 2)
        self.assertEqual(self.read()[FINAL], (3, 0, *NONE, *NONE, *NONE))
        self.assertEqual(self.snapshot()[2:5], before[2:5])

    def test_a_fresh_import_can_also_read_the_decided_game_without_a_synthetic_event(self):
        self.save(("afcon", "2023"), [fixture("2024-02-03|Ivory Coast|Mali", (2, 1))])
        self.assertEqual(self.read()["2024-02-03|Ivory Coast|Mali"], (2, 1, 1, 1, 2, 1, *NONE))
        self.assertFalse(self.x("SELECT 1 FROM core.match_events").fetchone())
        self.assertFalse(self.x("SELECT 1 FROM core.international_goals").fetchone())

    def test_a_new_match_cannot_inherit_a_retired_key_or_have_the_same_team_twice(self):
        game = fixture("2024-02-03|Ivory Coast|Mali", (2, 1))
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate), self.db.transaction(force_rollback=True):
                team, = self.x("INSERT INTO core.teams(name) VALUES('An old team') RETURNING id").fetchone()
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                          VALUES('team','international_results','Mali',%s,false)""", (team,))
                if duplicate:
                    self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                              VALUES('team','international_results','Ivory Coast',%s)""", (team,))
                before = self.snapshot()
                with self.assertRaises(SourceError):
                    self.save(("afcon", "2023"), [game])
                self.assertEqual(self.snapshot(), before)

    def test_scorer_totals_may_agree_while_regulation_minutes_contradict_the_decision(self):
        self.x("""INSERT INTO core.international_goals(match_id,position,side,minute,own_goal,penalty)
                  SELECT id,1,'away',30,false,false FROM core.matches WHERE home_team_name='Morocco'""")
        self.x("""INSERT INTO core.international_goals(match_id,position,side,minute,own_goal,penalty)
                  SELECT id,1,'home',117,false,false FROM core.matches WHERE home_team_name='United States'""")
        plan = self.command("--dry-run")
        self.assertEqual((plan["matches"], plan["held"]), (2, {FINAL: "score"}))
        self.x("UPDATE core.international_goals SET minute=17 WHERE minute=117")
        before = self.snapshot()
        self.apply(plan, "changed")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.command("--dry-run")["held"], {FINAL: "score", EXTRA: "score"})

    def test_bad_namespace_duplicate_or_unparsed_periods_do_not_hide_behind_the_same_digest(self):
        before = self.snapshot()
        for incoming in ([dict(self.final, key="gold-cup:" + FINAL)],
                         [dict(self.final, periods={"ft": [3, 0], "p": [3, 5]})],
                         [dict(self.final, score=[9, 1]), self.final]):
            with self.subTest(incoming=incoming), self.assertRaises(SourceError):
                self.save(AFCON, incoming)
            self.assertEqual(self.snapshot(), before)

    def test_a_later_goals_file_must_not_move_the_winner_into_regulation(self):
        from vega.sources import international_goals

        self.apply(self.command("--dry-run"))
        goal = dict(match=EXTRA, team="United States", minute="117", scorer="Winner", ownGoal="FALSE", penalty="FALSE")
        other = dict(match=OTHER, team="Argentina", minute="40", scorer="Forward", ownGoal="FALSE", penalty="FALSE")

        def publish(*goals):
            with self.db.transaction():
                self.x("SET LOCAL ROLE vega_collect")
                return international_goals.run(self.db, {"status": 200, "body": {"goals": list(goals)}}, datetime.now(timezone.utc))

        self.assertEqual(publish(goal), (1, 0))
        for change in (dict(minute="17"), dict(team="Mexico")):
            with self.subTest(change=change):
                self.assertEqual(publish(dict(goal, **change), other), (int("minute" in change), 0))
                self.assertEqual(self.x("""SELECT g.minute,g.side::text FROM core.international_goals g
                                         JOIN core.matches m ON m.id=g.match_id
                                         WHERE m.home_team_name='United States'""").fetchall(), [(117, "home")])
        self.assertEqual(publish(dict(goal, scorer="Corrected name")), (1, 0))
        self.assertEqual(self.command("--dry-run")["held"], {})

    def test_feed_replay_cannot_transfer_a_decision_or_restore_a_key_held_elsewhere(self):
        self.apply(self.command("--dry-run"))
        changes = (
            """UPDATE core.matches SET home_team_id=(SELECT id FROM core.teams WHERE name='Mexico')
               WHERE home_team_name='Peru'""",
            """UPDATE core.provider_ids SET entity_id=(SELECT id FROM core.teams WHERE name='New owner')
               WHERE entity_type='team' AND provider='international_results' AND provider_key='Peru'""",
            """UPDATE core.matches SET round_id=(SELECT id FROM core.rounds WHERE name='Gold Cup')
               WHERE home_team_name='Peru'""",
            """UPDATE core.matches SET competition_season_id=(SELECT id FROM core.competition_seasons
               WHERE cup_key='nations-results:afcon:2021'),round_id=NULL WHERE home_team_name='Peru'""",
        )
        self.x("INSERT INTO core.teams(name) VALUES ('New owner')")
        self.save(("afcon", "2021"), [fixture("2022-01-17|Cameroon|Cape Verde", (1, 1))])
        for change in changes:
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.x(change)
                before = self.snapshot()
                with self.assertRaises(SourceError):
                    self.save(GENERIC, self.body, "Replayed")
                self.assertEqual(self.snapshot(), before)

    def test_a_changed_feed_must_not_erase_a_previously_reviewed_decision(self):
        self.x("""UPDATE core.matches SET home_score=0,away_score=1,home_score_90=0,away_score_90=0,
                  home_score_et=0,away_score_et=1 WHERE home_team_name='Morocco'""")
        self.assertEqual(self.save(AFCON, [self.final], "Updated"), 0)
        self.assertEqual(self.read()[FINAL], (0, 1, 0, 0, 0, 1, *NONE))

    def test_check_new_holders_after_waiting_for_the_match_lock(self):
        from concurrent.futures import ThreadPoolExecutor
        from time import monotonic

        preview = self.command("--dry-run")
        with ThreadPoolExecutor(1) as pool:
            with self.db.transaction():
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                          SELECT 'match','open_matchday','late',id FROM core.matches WHERE home_team_name='Peru'""")
                before = self.snapshot()
                job = pool.submit(self.apply, preview, status="changed")
                deadline = monotonic() + 10
                while not job.done() and monotonic() < deadline:
                    if self.x("""SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted AND
                                 pg_backend_pid()=ANY(pg_blocking_pids(pid)))""").fetchone()[0]:
                        break
                else:
                    self.fail("the collector never waited for the other match key")
            job.result()
        self.assertEqual(before, self.snapshot())

    def test_new_owner_during_publication_rolls_back_the_whole_set(self):
        plan = self.command("--dry-run")
        self.x("""CREATE FUNCTION core.add_secondary() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN
                     INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                       VALUES ('match','opta','new-owner',NEW.id);
                     RETURN NEW;
                  END $$""")
        self.x("""CREATE TRIGGER add_secondary AFTER UPDATE OF home_score_90 ON core.matches
                  FOR EACH ROW WHEN (NEW.home_team_name='Peru') EXECUTE FUNCTION core.add_secondary()""")
        before = self.snapshot()
        self.apply(plan, "changed")
        self.assertEqual(before, self.snapshot())

    def test_only_the_confirmed_archive_copy_may_share_the_international_result(self):
        original = self.command("--dry-run")
        for side, key in [("United States", "823638f1"), ("Peru", "ea9a15e2"), ("Morocco", "unrelated")]:
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      SELECT 'match','fbref',%s,id FROM core.matches WHERE home_team_name=%s""", (key, side))
        current = self.command("--dry-run")
        self.assertEqual((current["matches"], current["held"]), (2, {FINAL: "fixture"}))
        before = self.snapshot()
        self.apply(original, "changed")
        self.assertEqual(self.snapshot(), before)
        # Each CLI call runs in a different process and must see committed claims.
        self.x("""UPDATE core.provider_ids SET provider_key='other'
                  WHERE provider='fbref' AND provider_key='823638f1'""")
        self.assertEqual(self.command("--dry-run")["held"], {FINAL: "fixture", EXTRA: "fixture"})
        self.x("UPDATE core.provider_ids SET provider_key='823638f1',is_current=false WHERE provider='fbref' AND provider_key='other'")
        self.apply(current, "changed")
        self.x("UPDATE core.provider_ids SET is_current=true WHERE provider='fbref' AND provider_key='823638f1'")
        current = self.command("--dry-run")
        self.x("UPDATE core.provider_ids SET is_current=is_current WHERE provider='fbref' AND provider_key='823638f1'")
        self.apply(current, "changed")
        current = self.command("--dry-run")
        before = self.snapshot()
        self.assertEqual(self.apply(current)["updated"], 2)
        self.assertEqual(self.snapshot()[2:5], before[2:5])
        self.assertEqual(self.save(GENERIC, self.body, "Replayed"), 0)
        self.assertEqual(self.command("--dry-run")["matches"], 0)
        self.assertEqual(self.read()[EXTRA], (1, 0, 0, 0, 1, 0, *NONE))

    def test_archive_key_claimed_elsewhere_is_not_an_absent_copy(self):
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'match','fbref','ea9a15e2',id FROM core.matches WHERE home_team_name='Argentina'""")
        for active in (True, False):
            with self.subTest(active=active):
                self.x("""UPDATE core.provider_ids SET is_current=%s WHERE provider='fbref'
                          AND entity_type='match' AND provider_key='ea9a15e2'""", (active,))
                before = self.snapshot()
                plan = self.command("--dry-run")
                self.assertEqual((plan["matches"], plan["held"]), (2, {KICKS: "fixture"}))
                self.assertEqual(before, self.snapshot())

    def test_reviewed_opta_results_survive_an_unrelated_edition_refresh(self):
        # A local date the next day in UTC, an extended score and a scoreless direct shoot-out.
        cases = [
            ("2025-08-13|United States Virgin Islands|Turks and Caicos Islands", "Outrigger Challenge Cup",
             "8whi9e2hacmol6tp9oaim6psk", "75wey07xf5dwm5t76drg6k4k9", "cc0hi2guykoqjj15atvrsmgs5",
             "2025-08-14", (1, 1, 1, 1, *NONE, 5, 4)),
            ("2025-11-23|Papua New Guinea|Vanuatu", "MSG Prime Minister's Cup",
             "1rmowvnllzenvx67whnyd2zo4", "dxkrra8pxq7wy09y0hxfpeead", "f0344s2niojuif82uraklztg5",
             "2025-11-23", (2, 2, 1, 1, 2, 2, 4, 5)),
            ("2026-03-28|Namibia|Comoros", "FIFA Series",
             "41if76vggya67ps47svns94b8", "1c4abhllx6kisec6sbrm6olth", "i9syypvx4y58uy9r2oxzuisd",
             "2026-03-28", (0, 0, 0, 0, *NONE, 5, 4)),
        ]
        season = "internationals", "2025/2026"
        body = [fixture(key, result[:2], stage) for key, stage, *_, result in cases]
        self.save(season, body)
        for key, stage, game, h, a, stored_day, result in cases:
            mid, home, away = self.x("""UPDATE core.matches SET source='opta',match_date=%s,home_score_90=%s,away_score_90=%s,
                                     home_score_et=%s,away_score_et=%s,home_penalty_score=%s,away_penalty_score=%s
                                     WHERE home_team_name=%s RETURNING id,home_team_id,away_team_id""",
                                     (stored_day, *result[2:], key.split("|")[1])).fetchone()
            for kind, external, local in (("match", game, mid), ("team", h, home), ("team", a, away)):
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                          VALUES(%s,'opta',%s,%s)""", (kind, external, local))
        self.x("""UPDATE core.matches SET home_score_ht=0,away_score_ht=1
                  WHERE home_team_name='United States Virgin Islands'""")
        body[1]["neutral"] = False
        before = self.snapshot()
        self.assertEqual(self.save(season, body, "Another title"), 0)
        self.assertEqual(before[0], self.snapshot()[0])
        self.assertEqual(before[2:5], self.snapshot()[2:5])
        for issue in ({"score": [3, 0]}, {"penalties": [3, 1]}, {"date": "2025-08-15"}, {"homeId": "Morocco"},
                      {"round": "Another round"}, {"home": "Morocco"}):
            with self.subTest(issue=issue), self.assertRaises(SourceError):
                self.save(season, [dict(body[0], **issue), *body[1:]], "Conflict")
        for day in ("2025-08-13", "2025-08-14"):
            copy = dict(body[0], date=day, key="internationals:" + day + "|Second|Listing")
            with self.subTest(day=day), self.assertRaises(SourceError):
                self.save(season, [*body, copy], "Duplicate")
        utc = dict(body[0], date="2025-08-14", key=body[0]["key"].replace("2025-08-13", "2025-08-14"))
        with self.assertRaises(SourceError):
            self.save(season, [*body, utc], "UTC copy")
        self.assertEqual(before[0], self.snapshot()[0])
