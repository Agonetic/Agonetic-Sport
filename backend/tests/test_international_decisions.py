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

    def test_a_changed_feed_must_not_erase_a_previously_reviewed_decision(self):
        self.x("""UPDATE core.matches SET home_score=0,away_score=1,home_score_90=0,away_score_90=0,
                  home_score_et=0,away_score_et=1 WHERE home_team_name='Morocco'""")
        self.assertEqual(self.save(AFCON, [self.final], "Updated"), 0)
        self.assertEqual(self.read()[FINAL], (0, 1, 0, 0, 0, 1, *NONE))
