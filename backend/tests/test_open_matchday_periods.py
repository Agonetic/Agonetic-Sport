"""Two German cup decisions, through the real importers and the Panna command as collector.

Failures to prevent: replacing either identity, losing statistics or forecasts,
publishing a stale plan/receipt, trusting a new owner or retired alias, mixing up
the order of the scores, or keeping old kicks after a changed result on replay.
"""

from datetime import datetime, timezone
import json
import os
import subprocess
import sys
import unittest

from template_base import fresh, is_disposable_local_dsn
from vega.sources import SourceError, cup_periods, cups, open_matchday

DSN = os.environ.get("VEGA_V2_SOURCES_TEST_DSN")
SEASON, FOLDER = "2026/2027", "GER_CUP_dfb-pokal"
NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)
DAY = "2026-08-24"
OPTA = "a8dq4bbgb3osq0leiu2og6m8k"
REPAIR, ROLLBACK = "repair-open-matchday-periods", "rollback-open-matchday-periods"
RESULTS = [
    dict(date=DAY, home="VSG Altglienicke", away="VfL Wolfsburg", gw="1", ft_home="3", ft_away="3",
         home_shots="9", away_shots="32", home_target="5", away_target="16"),
    dict(date=DAY, home="Hallescher FC", away="Schalke 04", gw="1", ft_home="2", ft_away="5",
         home_shots="10", away_shots="26", home_target="5", away_target="12"),
]
EXPECTED = [(3, 3, 1, 0, 2, 2, 3, 3, 5, 6), (2, 5, 1, 0, 2, 2, 2, 5, None, None)]


@unittest.skipUnless(DSN, "local sources test database required")
class OpenMatchdayPeriods(unittest.TestCase):
    def setUp(self):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError("disposable local database required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        matches = []
        for key, home, away in (("81862", "VSG Altglienicke Berlin", "VfL Wolfsburg"),
                                ("81843", "Hallescher FC", "FC Schalke 04")):
            row = cup_periods.DECISIONS[key]
            matches.append(dict(key=f"openliga:{key}", date=DAY, home=home, away=away, homeId=row["sides"][0],
                                awayId=row["sides"][1], results=row["native_results"], status="finished", round="Premier tour"))
        with self.db.transaction():
            cups.save(self.db, "openligadb", "germany-cup", SEASON, dict(name="DFB-Pokal", matches=matches), NOW)
            self.refs = dict(self.x("SELECT provider_key,entity_id FROM core.provider_ids WHERE entity_type='match'"))
            # Each table has its own home, with the same away identity on both versions.
            for key, game in zip(("81862", "81843"), RESULTS):
                self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                          SELECT 'team','open_matchday',%s,away_team_id FROM core.matches WHERE id=%s""",
                       ("name:" + game["away"], self.refs[key]))
            self.halle = self.refs["81843"]
            self.x("UPDATE core.matches SET source='opta' WHERE id=%s", (self.halle,))
            self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                      SELECT 'match'::core.entity_type,'opta'::core.provider,%s,id FROM core.matches WHERE id=%s
                      UNION ALL SELECT 'team','opta','18a3r3xjq2heoy0u127k92ab5',home_team_id FROM core.matches WHERE id=%s
                      UNION ALL SELECT 'team','opta','cz4a6wmzx2obyisadhgaccx7b',away_team_id FROM core.matches WHERE id=%s""",
                   (OPTA, self.halle, self.halle, self.halle))
            self.x("""INSERT INTO ops.family_provenance (match_id,family,provider)
                      VALUES (%s,'summary','opta'),(%s,'events','opta')""", (self.halle, self.halle))
            for seq, minute, home, period in ((2, 44, True, "first_half"), (6, 61, False, "second_half"),
                                              (14, 80, False, "second_half"), (19, 90, True, "second_half"),
                                              (20, 97, False, "extra_time"), (21, 105, False, "extra_time"),
                                              (23, 116, False, "extra_time")):
                self.x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,event_type,minute,period)
                          SELECT season_id,id,CASE WHEN %s THEN home_team_id ELSE away_team_id END,%s,'goal',%s,%s
                          FROM core.matches WHERE id=%s""", (home, seq, minute, period, self.halle))
        self.read()
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'competition','opta','DFB_Pokal',competition_id FROM core.competition_seasons
                  WHERE cup_key LIKE 'open-matchday:%%'""")
        self.a, self.b = [mid for mid, in self.x("SELECT id FROM core.matches WHERE source='open_matchday' ORDER BY archive_position")]
        model, = self.x("""INSERT INTO agg.forecast_models(version,matches,home_base,home_slope,away_base,away_slope,
                           rho,strength_spread,simulations) VALUES ('review',100,1,.1,1,.1,0,100,500) RETURNING id""").fetchone()
        self.x("""INSERT INTO agg.match_forecasts(match_id,season_id,home_win,draw,away_win,home_goals,away_goals,
                  likely_home,likely_away,home_elo,away_elo,model_id)
                  SELECT id,season_id,.4,.3,.3,1.5,1.3,1,1,1500,1490,%s FROM core.matches""", (model,))
        self.x("""INSERT INTO agg.dated_player_state(season_id,match_id,generation)
                  SELECT season_id,id,ARRAY[1::oid] FROM core.matches""")

    def read(self, results=RESULTS):
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            open_matchday.save(self.db, FOLDER, "DFB-Pokal", SEASON, results, [], NOW, declared_results=len(results))

    def command(self, *args, mode=REPAIR, ok=True):
        options = "-c role=vega_collect" + (" -c default_transaction_read_only=on" if "--dry-run" in args else "")
        res = subprocess.run([sys.executable, "-m", "vega.panna", "--mode", mode, *args], capture_output=True,
                             text=True, env=dict(os.environ, V2_DATABASE_URL=DSN, PGOPTIONS=options), timeout=30)
        self.assertEqual(res.returncode, 0 if ok else 1, res.stderr[-1800:] + res.stdout)
        result = json.loads(res.stdout)
        self.assertEqual(result["status"] == "ok", ok, result)
        return result

    def apply(self, token, *, mode=REPAIR, ok=True, cap=2):
        return self.command("--at-most", str(cap), "--plan-sha256", token, mode=mode, ok=ok)

    def shown(self):
        return self.x("""SELECT home_score,away_score,home_score_ht,away_score_ht,home_score_90,away_score_90,
                         home_score_et,away_score_et,home_penalty_score,away_penalty_score
                         FROM api.cup_table_rows ORDER BY position""").fetchall()

    def untouched(self):
        return [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY to_jsonb(r)").fetchall() for table in (
            "core.provider_ids", "core.team_match_stats", "core.match_events", "ops.family_provenance",
            "agg.match_forecasts", "agg.dated_player_state")] + [
            self.x("SELECT xmin::text,to_jsonb(m) FROM core.matches m WHERE id NOT IN (%s,%s) ORDER BY id", (self.a, self.b)).fetchall(),
            self.x("""SELECT id,status,source,match_date,home_team_id,away_team_id,home_score,away_score,archive_position,
                             home_team_name,away_team_name,round_id,competition_season_id FROM core.matches ORDER BY id""").fetchall()]

    def state(self):
        return self.untouched() + [self.x(f"SELECT xmin::text,to_jsonb(r) FROM {table} r ORDER BY to_jsonb(r)").fetchall()
                                   for table in ("core.matches", "core.competition_seasons", "ops.resource_versions")]

    def test_preview_apply_reimport_and_guarded_rollback(self):
        original, baseline = self.shown(), self.state()
        self.assertEqual(original, [r[:2] + (None,) * 8 for r in EXPECTED])
        preview = self.command("--dry-run")
        self.assertEqual(preview["matches"], 2, preview)
        self.assertEqual(preview["changes"], [
            {"target": self.a, "witness": self.refs["81862"], "dfb": "2418337", "half": [1, 0],
             "regulation": [2, 2], "extra": [3, 3], "penalties": [5, 6]},
            {"target": self.b, "witness": self.halle, "dfb": "2418318", "half": [1, 0],
             "regulation": [2, 2], "extra": [2, 5], "penalties": None},
        ])
        self.assertRegex(preview["plan_sha256"], "^[0-9a-f]{64}$")
        self.apply(preview["plan_sha256"], cap=1, ok=False)
        self.apply("0" * 64, ok=False)
        self.command("--season", "2026", "--dry-run", ok=False)
        self.command("--dry-run", mode=ROLLBACK, ok=False)
        self.command("--at-most", "2", ok=False)
        self.apply(preview["plan_sha256"], cap=3, ok=False)
        self.command("--dry-run", "--dry-run", ok=False)
        self.assertEqual(self.state(), baseline)
        old = self.untouched()
        result = self.apply(preview["plan_sha256"])
        self.assertEqual(result["updated"], 2)
        self.assertEqual(self.shown(), EXPECTED)
        self.assertEqual(self.untouched(), old)
        self.assertNotEqual(self.state()[-1], baseline[-1])
        applied = self.state()
        self.apply(preview["plan_sha256"], ok=False)
        completed = self.command("--dry-run")
        self.assertEqual((completed["matches"], completed["changes"]), (0, []))
        self.apply(completed["plan_sha256"], mode=ROLLBACK, ok=False)
        self.apply("0" * 64, mode=ROLLBACK, ok=False)
        self.assertEqual(self.state(), applied)
        self.read()
        self.assertEqual(self.state()[-3], applied[-3])
        self.assertEqual(self.shown(), EXPECTED)
        self.assertEqual(self.untouched(), old)
        for change in (dict(ft_home="4"), dict(ht_home="0", ht_away="1")):
            with self.assertRaises(SourceError):
                self.read([dict(RESULTS[0], **change), RESULTS[1]])
            self.assertEqual(self.shown(), EXPECTED)
        self.assertEqual(self.apply(result["rollback_sha256"], mode=ROLLBACK)["updated"], 2)
        self.assertEqual(self.shown(), original)
        self.assertEqual(self.untouched(), old)
        self.apply(result["rollback_sha256"], mode=ROLLBACK, ok=False)
        self.apply(preview["plan_sha256"], ok=False)

    def test_refuse_new_owner_key_or_split_without_touching_either(self):
        preview = self.command("--dry-run")
        for sql, mid in (
            ("UPDATE core.matches SET source='opta' WHERE id=%s", self.a),
            ("UPDATE core.matches SET source='openligadb' WHERE id=%s", self.halle),
            ("UPDATE core.matches SET home_score=5,away_score=2 WHERE id=%s", self.b),
            ("UPDATE core.matches SET home_score_et=0 WHERE id=%s", self.a),
            ("UPDATE core.matches SET home_score_90=1 WHERE id=%s", self.halle),
            ("UPDATE core.match_events SET period='second_half' WHERE match_id=%s AND minute=97", self.halle),
            ("UPDATE core.matches SET away_team_id=home_team_id,home_team_id=away_team_id WHERE id=%s", self.halle),
            ("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND provider='openligadb' AND entity_id=%s", self.halle),
            ("UPDATE core.provider_ids SET provider_key='misbound' WHERE entity_type='team' AND provider='open_matchday' AND entity_id=(SELECT home_team_id FROM core.matches WHERE id=%s)", self.b),
            ("INSERT INTO core.match_events(season_id,match_id,seq,event_type,minute) VALUES (2026,%s,1,'goal',1)", self.a),
            ("INSERT INTO core.matches(competition_season_id,season_id,status,source,match_date,home_team_id,away_team_id) SELECT competition_season_id,season_id,status,source,match_date,home_team_id,away_team_id FROM core.matches WHERE id=%s", self.b),
            ("UPDATE core.matches SET away_team_id=home_team_id,home_team_id=away_team_id WHERE id=%s", self.a),
            ("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=%s", self.b),
            ("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES ('match','open_matchday','old',%s,false)", self.b),
            ("INSERT INTO ops.family_provenance (match_id,family,provider) VALUES (%s,'summary','opta')", self.b),
        ):
            with self.subTest(sql=sql), self.db.transaction():
                self.x("SAVEPOINT own_test")
                self.x(sql, (mid,))
                # Keep the transaction reversible while checking the live plan as the collector.
                from vega.sources.open_matchday_periods import repair
                before = self.shown()
                self.x("SET LOCAL ROLE vega_collect")
                reply = repair(self.db, dry_run=False, at_most=2, plan_sha256=preview["plan_sha256"])
                self.assertNotEqual(reply["status"], "ok", reply)
                self.x("RESET ROLE")
                self.assertEqual(self.shown(), before)
                self.x("ROLLBACK TO own_test")

    def test_second_write_failure_is_atomic(self):
        self.x("""CREATE FUNCTION public.stop_second() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN RAISE EXCEPTION 'fixture refused'; END $$""")
        self.x(f"""CREATE TRIGGER stop_second BEFORE UPDATE ON core.matches FOR EACH ROW
                   WHEN (OLD.id={self.b}) EXECUTE FUNCTION public.stop_second()""")
        original = self.state()
        preview = self.command("--dry-run")
        self.apply(preview["plan_sha256"], ok=False)
        self.assertEqual(self.state(), original)

    def test_import_cannot_redirect_a_reviewed_result_or_keep_orphan_kicks(self):
        self.apply(self.command("--dry-run")["plan_sha256"])
        # A newly reported score without ET must not keep an old penalty pair.
        with self.db.transaction(force_rollback=True):
            self.x("UPDATE core.matches SET home_score_et=NULL,away_score_et=NULL WHERE id=%s", (self.a,))
            with self.subTest("orphan kicks"), self.assertRaises(SourceError):
                self.read([dict(RESULTS[0], ft_home="4"), RESULTS[1]])
        # The source normally sheds a parallel line beside a new Opta match.
        # Here it holds reviewed clocks and the forecast and player rows refer to it.
        extra, = self.x("""INSERT INTO core.matches(competition_season_id,season_id,status,source,match_date,home_team_id,
                           away_team_id,home_team_name,away_team_name,home_score,away_score,round_id)
                           SELECT competition_season_id,season_id,status,'opta',match_date,home_team_id,away_team_id,
                                  home_team_name,away_team_name,home_score,away_score,round_id
                           FROM core.matches WHERE id=%s RETURNING id""", (self.b,)).fetchone()
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('match','opta','new-cup-observation',%s)""", (extra,))
        changed = self.state()
        with self.assertRaises(SourceError):
            self.read()
        self.assertEqual(self.state(), changed)

    def test_a_conflicting_prior_identity_blocks_an_otherwise_valid_repair(self):
        preview = self.command("--dry-run")
        # A current match key alone is insufficient if its original sealed
        # observation names the other fixture. The current rows do not move.
        self.x("""INSERT INTO ops.identity_baseline_keys
                  (entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                  VALUES ('match','openligadb','81862',%s,true,false,false)""", (self.halle,))
        before = self.state()
        self.apply(preview["plan_sha256"], ok=False)
        self.assertEqual(self.state(), before)
        self.command("--dry-run", ok=False)

    def test_team_ownership_review_blocks_table_replay_after_publication(self):
        self.apply(self.command("--dry-run")["plan_sha256"])
        self.x("""INSERT INTO ops.identity_baseline_keys
                  (entity_type,provider,provider_key,entity_id,is_current,withheld,redirected)
                  SELECT entity_type,provider,provider_key,entity_id,true,true,false
                  FROM core.provider_ids WHERE provider='open_matchday' AND entity_type='team'
                  AND entity_id=(SELECT home_team_id FROM core.matches WHERE id=%s)""", (self.b,))
        before = self.state()
        with self.assertRaises(SourceError):
            self.read()
        self.assertEqual(self.state(), before)

    def test_changed_match_version_blocks_both_apply_and_undo(self):
        preview = self.command("--dry-run")
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=%s", (self.a,))
        before = self.state()
        self.apply(preview["plan_sha256"], ok=False)
        self.assertEqual(self.state(), before)
        result = self.apply(self.command("--dry-run")["plan_sha256"])
        self.x("UPDATE core.matches SET revision=revision+1 WHERE id=%s", (self.b,))
        before = self.state()
        self.apply(result["rollback_sha256"], mode=ROLLBACK, ok=False)
        self.assertEqual(self.state(), before)

    def test_reimport_cannot_pull_a_reviewed_identity_back_from_a_different_edition(self):
        self.apply(self.command("--dry-run")["plan_sha256"])
        for index, mid in enumerate((self.a, self.b)):
            for change in (dict(ft_home="4"), dict(ht_home="0", ht_away="1"), {}):
                with self.subTest(match=mid, change=change), self.db.transaction(force_rollback=True):
                    self.x("""UPDATE core.matches SET competition_season_id=(SELECT competition_season_id
                              FROM core.matches WHERE id=%s),round_id=NULL WHERE id=%s""", (self.halle, mid))
                    before = self.state()
                    incoming = [dict(game, **change) if i == index else game for i, game in enumerate(RESULTS)]
                    with self.assertRaises(SourceError) as caught:
                        self.read(incoming)
                    self.assertEqual(caught.exception.code, "PERIODS_CONFLICT")
                    self.assertEqual(self.state(), before)

    def test_foreign_table_cannot_absorb_the_reviewed_parent(self):
        self.apply(self.command("--dry-run")["plan_sha256"])
        other = "AUT_CUP_ofb-cup"
        def foreign(games):
            with self.db.transaction():
                self.x("SET LOCAL ROLE vega_collect")
                open_matchday.save(self.db, other, "Other cup", SEASON, games, [], NOW, declared_results=len(games))

        # A separate observation in another competition may use the exact same names.
        foreign([RESULTS[0]])
        self.assertEqual(self.x("""SELECT home_score_et,home_penalty_score FROM core.matches m
                                   JOIN core.competition_seasons c ON c.id=m.competition_season_id
                                   WHERE c.cup_key=%s""", (f"open-matchday:{other}:{SEASON}",)).fetchall(), [(None, None)])
        self.x("""UPDATE core.matches SET competition_season_id=(SELECT id FROM core.competition_seasons WHERE cup_key=%s),
                  round_id=NULL WHERE id=%s""", (f"open-matchday:{other}:{SEASON}", self.a))
        before = self.state()
        with self.assertRaises(SourceError) as caught:
            foreign([RESULTS[0]])
        self.assertEqual(caught.exception.code, "PERIODS_CONFLICT")
        self.assertEqual(self.state(), before)

    def test_opta_running_score_is_a_witness_not_just_the_minute(self):
        plan = self.command("--dry-run")
        self.x("""UPDATE core.match_events SET score_home=3,score_away=1
                  WHERE season_id=2026 AND match_id=%s AND seq=19""", (self.halle,))
        changed = self.state()
        self.apply(plan["plan_sha256"], ok=False)
        self.command("--dry-run", ok=False)
        self.assertEqual(self.state(), changed)

    def disturb(self, field, mid, rollback=False):
        # A concurrent write is normally excluded by the claims. These changes
        # originate in the writer's own transaction and bypass those locks.
        token = self.command("--dry-run")["plan_sha256"]
        if rollback:
            token = self.apply(token)["rollback_sha256"]
        original = self.state()
        self.x(f"""CREATE FUNCTION public.disturb_review() RETURNS trigger LANGUAGE plpgsql AS $$
                   BEGIN UPDATE core.matches SET {field} WHERE id={mid}; RETURN NEW; END $$""")
        self.x(f"""CREATE TRIGGER alter_review AFTER UPDATE OF home_score_90 ON core.matches FOR EACH ROW
                   WHEN (OLD.id={self.b}) EXECUTE FUNCTION public.disturb_review()""")
        result = self.apply(token, mode=ROLLBACK if rollback else REPAIR, ok=False)
        self.assertEqual(result["status"], "held")
        self.assertNotIn("rollback_sha256", result)
        self.assertEqual(self.state(), original)

    def test_post_write_guard_on_witness(self):
        self.disturb("revision=revision+1", self.halle)

    def test_post_write_guard_on_archive_position(self):
        self.disturb("archive_position=49", self.a)

    def test_post_write_guard_on_independent_facts(self):
        self.disturb("attendance=100", self.b)

    def test_post_write_guard_on_revision(self):
        self.disturb("revision=revision+2", self.a)

    def test_rollback_guard_on_witness(self):
        self.disturb("archive_position=51", self.halle, rollback=True)
