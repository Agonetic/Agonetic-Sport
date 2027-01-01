"""Transactional integration tests against a disposable local DB only.

PitchAPI sometimes supplies the player's name after its first lineup.
Even an unchanged lineup can carry fresh spelling evidence. A display
name, a retired provider key or a merged player must never supply it.
Preserve Opta's canonical name and any existing same-spelling claim.
Repeated lineups must avoid per-player SQL round trips and tuple rewrites.
"""

import os, sys, unittest
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import urlparse
from template_base import fresh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    import psycopg
except ImportError:
    psycopg = None
DSN = os.environ.get("VEGA_V2_STORE_TEST_DSN")


@unittest.skipUnless(DSN and psycopg, "requires disposable local store DB and psycopg")
class StoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if (
            target.hostname not in ("localhost", "127.0.0.1", "::1")
            or target.path != "/vega_v2_store_test"
        ):
            raise RuntimeError("dedicated local store DB required")
        from vega.store import connect_local, Store
        from vega.normalize import normalize_family, NormalizationError
        from vega.jobs import enqueue, claim

        cls.Store, cls.normalize, cls.NormalizationError = (
            Store,
            staticmethod(normalize_family),
            NormalizationError,
        )
        cls.enqueue, cls.claim = staticmethod(enqueue), staticmethod(claim)
        cls.db = connect_local(DSN)
        if (
            cls.db.execute(
                "SELECT to_regnamespace('core') IS NULL AND to_regnamespace('agg') IS NULL AND to_regnamespace('ops') IS NULL"
            ).fetchone()[0]
            is not True
        ):
            raise RuntimeError("test DB must be empty")
        cls.db = fresh(DSN, cls.db)

    def setUp(self):
        type(self).db = fresh(DSN, self.db)
        self.store = self.Store(self.db)

    @classmethod
    def tearDownClass(cls):
        cls.db.execute("DROP SCHEMA IF EXISTS ops,agg,core CASCADE")
        cls.db.close()

    def test_competitions_do_not_match_on_empty_transliterations(self):
        x = self.db.execute
        x("INSERT INTO core.countries(code) VALUES ('JPN')")
        x("INSERT INTO core.competitions(id,name,country_code,kind) VALUES(91,'東京大学','JPN','league')")
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
             VALUES ('competition','opta','tokyouniv',91)""")
        for name, same in (("大阪工業", False), ("東京大学", True)):
            with self.subTest(name=name), self.db.transaction(force_rollback=True):
                league = {"id": "l_000001", "name": name, "country_code": "JPN", "season": "2026"}
                self.Store(self.db).save_references(self.normalize("leagues", {"leagues": [league]}))
                linked = x("""SELECT entity_id FROM core.provider_ids WHERE entity_type='competition'
                              AND provider='pitchapi' AND provider_key='l_000001'""").fetchone()[0]
                self.assertEqual(linked == 91, same)
                self.assertEqual(x("SELECT name FROM core.competitions WHERE id=91").fetchone()[0], "東京大学")

    def test_upcoming_match_season_correction_preserves_its_forecasts(self):
        from vega import forecast, lineup

        x = self.db.execute
        now = datetime.now(timezone.utc).replace(microsecond=0)
        kickoff = now + timedelta(hours=2)
        old = lineup.year_of(kickoff.date())
        new = old + 1
        for year in (old, new):
            self.store.save_references(self.normalize("league", {
                "id": "l_123456", "name": "League", "country_code": "FRA", "season": f"{year}/{year + 1}",
            }))
        editions = dict(x("SELECT season_id,id FROM core.competition_seasons"))
        game = {"id": "m_123456", "date": kickoff.date().isoformat(), "time_utc": kickoff.isoformat(),
                "status": "not_started", "home_team": {"id": "t_123456", "name": "Home"},
                "away_team": {"id": "t_abcdef", "name": "Away"}}

        def save(year):
            x("SET LOCAL ROLE vega_collect")
            mid, = self.Store(self.db).save_matches(self.normalize("summary", game, match_id=game["id"]), editions[year])
            x("RESET ROLE")
            return mid

        with self.db.transaction():
            mid = save(old)
            home, away = x("SELECT home_team_id,away_team_id FROM core.matches WHERE id=%s", (mid,)).fetchone()
            x("INSERT INTO core.players(id,name) SELECT i,'Starter '||i FROM generate_series(1,22) i")
            for side, team, offset in (("home", home, 0), ("away", away, 11)):
                x("INSERT INTO core.lineups(season_id, match_id, team_id, side, confirmed) VALUES (%s,%s,%s,%s,true)",
                  (old, mid, team, side))
                x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                     SELECT %s,%s,%s,i+%s,true FROM generate_series(1,11) i""", (old, mid, team, offset))
            x("SET LOCAL ROLE vega_calc")
            model = x("""INSERT INTO agg.forecast_models(version, matches, home_base, home_slope, away_base, away_slope,
                          rho, strength_spread, simulations) VALUES ('test',100,0.2,0.9,0.3,1,-0.01,50,1000) RETURNING id""").fetchone()[0]
            x("""INSERT INTO agg.match_forecasts(match_id,season_id,home_win,draw,away_win,home_goals,away_goals,
                 likely_home,likely_away,home_elo,away_elo,model_id) VALUES (%s,%s,0.4,0.3,0.3,1.2,1.1,1,1,1550,1510,%s)""", (mid, old, model))
            x("""INSERT INTO agg.match_forecast_terms(match_id,season_id,model_id,rho,home_scale,away_scale)
                 VALUES (%s,%s,%s,-0.07,1.1,0.9)""", (mid, old, model))
            self.assertEqual(x(forecast.LOG, (old, kickoff + timedelta(days=1))).rowcount, 1)
            x("""INSERT INTO agg.lineup_models(version,matches,rated,elo_per_unit,elo_per_unit_error)
                 VALUES (%s,100,100,10,1)""", (lineup.MODEL_VERSION,))
            x("INSERT INTO agg.lineup_usuals VALUES (%s,%s,20,1), (%s,%s,20,-1)", (old, home, old, away))
            self.assertEqual(lineup.forecast_matches(self.db, now), 1)

        current, terms, log, eleven = tables = ("match_forecasts", "match_forecast_terms", "match_forecast_log", "match_lineup_forecasts")

        for table in tables:
            self.assertFalse(x("SELECT has_table_privilege('vega_collect',%s,'UPDATE')", (f"agg.{table}",)).fetchone()[0])
        self.assertFalse(x("SELECT has_table_privilege('vega_calc','core.matches','UPDATE')").fetchone()[0])

        def published(table):
            return x(f"SELECT season_id,to_jsonb(f) - 'season_id',xmin::text FROM agg.{table} f WHERE match_id=%s", (mid,)).fetchone()

        for keep in ((), (current,), (current, terms), (log,), (eleven,), tables):
            with self.subTest(keep=keep), self.db.transaction(force_rollback=True):
                for table in set(tables) - set(keep):
                    x(f"DELETE FROM agg.{table} WHERE match_id=%s", (mid,))
                evidence = {t: published(t)[1] for t in keep}
                for season in (new, old):
                    self.assertEqual(save(season), mid)
                    moved = {t: published(t) for t in keep}
                    self.assertEqual({t: row[:2] for t, row in moved.items()}, {t: (season, data) for t, data in evidence.items()})
                    x("SET LOCAL ROLE vega_read")
                    for table in keep:
                        self.assertEqual(x(f"SELECT season_id FROM api.{table} WHERE match_key=%s", (mid,)).fetchall(), [(season,)])
                    x("RESET ROLE")
                    self.assertEqual(save(season), mid)
                    self.assertEqual({t: published(t) for t in keep}, moved)
                x("DELETE FROM core.matches WHERE id=%s", (mid,))
                # Retained evidence follows its parent. Provisional rows remain the next forecast pass's responsibility.
                self.assertEqual({t for t in tables if published(t)}, set(keep) & {current, terms})

        with self.db.transaction(force_rollback=True):
            x("DELETE FROM agg.match_forecasts WHERE match_id=%s", (mid,))
            detached = published(terms)
            self.assertEqual(save(new), mid)
            self.assertEqual(published(terms), detached)

        # Only the matching publication follows. A newer row or the detached terms of another model stay untouched.
        for updated in (False, True):
            with self.subTest(already_moved=updated), self.db.transaction(force_rollback=True):
                if updated:
                    x("UPDATE agg.match_forecasts SET season_id=%s WHERE match_id=%s", (new, mid))
                x("UPDATE agg.match_forecast_terms SET model_id=model_id+1 WHERE match_id=%s", (mid,))
                previous, detached = published(current), published(terms)
                self.assertEqual(save(new), mid)
                self.assertEqual(published(current)[:2], (new, previous[1]))
                if updated:
                    self.assertEqual(published(current), previous)
                self.assertEqual(published(terms), detached)

    def test_accepted_events_still_protect_an_edition_after_transport_failure(self):
        from vega.store import StoreError

        x = self.db.execute
        for key in ("l_123456", "l_abcdef"):
            self.store.save_references(self.normalize("league", {
                "id": key, "name": "League " + key, "country_code": "FRA", "season": "2025/2026",
            }))
        first, second = [ed for ed, in x("SELECT id FROM core.competition_seasons ORDER BY id")]

        def save(edition):
            match = {"id": "m_123456", "home_team": {"id": "t_123456", "name": "Home"},
                     "away_team": {"id": "t_abcdef", "name": "Away"}, "date": "2026-01-01",
                     "status": "finished", "score_home": 1, "score_away": 0, "season": "2025/2026",
                     "league": {"id": "l_123456" if edition == first else "l_abcdef"}}
            return self.store.save_matches(self.normalize("summary", match, match_id=match["id"]), edition)[0]

        mid = save(first)
        goal = {"event_type": "Goal", "minute": 67, "score_home": 1, "score_away": 0, "team_id": "t_123456"}
        self.store.save_family(mid, "events", self.normalize("events", {"events": [goal]}, match_id="m_123456"))
        coverage = x("SELECT events FROM core.match_coverage WHERE match_id=%s", (mid,)).fetchone()
        self.store.record_failure(mid, "events", "TRANSPORT_ERROR")
        with self.assertRaisesRegex(StoreError, "MATCH_SEASON_CHANGED"):
            save(second)
        self.assertEqual(x("SELECT competition_season_id FROM core.matches WHERE id=%s", (mid,)).fetchone(), (first,))
        self.assertEqual(x("SELECT events FROM core.match_coverage WHERE match_id=%s", (mid,)).fetchone(), coverage)
        self.assertEqual(x("SELECT count(*) FROM core.match_events WHERE match_id=%s AND season_id=2025", (mid,)).fetchone(), (1,))

    def test_pitch_shot_corrections_never_expose_a_previous_attempts_xg(self):
        from vega import match_pages, xg

        x = self.db.execute
        self._opta_calendar()
        match = self._away_first("m_001039", "2026-03-19", (0, 0))
        mid, = self.store.save_matches(self.normalize("summary", match), self.edition)
        x("UPDATE core.matches SET kickoff_at = now() - interval '1 day' WHERE id = %s", (mid,))
        near = dict(id="s_111111", team_id=self.b["id"], minute=11, event_type="Miss", x=99, y=34)
        far = dict(id="s_222222", team_id=self.a["id"], minute=19, event_type="Miss", x=51, y=34)
        terms = ", ".join("-0.1" if name == "distance" else "0" for name in xg.TERMS)
        x(f"INSERT INTO agg.xg_models(version, shots, goals, {', '.join(xg.TERMS)}) VALUES (%s,100,10,{terms})",
          (xg.MODEL_VERSION,))

        def publish(*shots):
            batch = self.normalize("shots", {"periods": [{"period": "FirstHalf", "shots": list(shots)}]})
            with self.db.transaction():
                x("SET LOCAL ROLE vega_collect")
                return self.Store(self.db).save_family(mid, "shots", batch)

        def scores():
            with self.db.transaction():
                x("SET LOCAL ROLE vega_read")
                return x("""SELECT id,vega_xg FROM api.match_shot_rows
                            WHERE season_id=2025 AND match_id=%s ORDER BY shot_no""", (mid,)).fetchall()

        self.assertTrue(publish(near, far))
        with self.db.transaction():
            x("SET LOCAL ROLE vega_calc")
            self.assertEqual(xg.refresh(self.db, 2025), 2)
        before = scores()
        self.assertGreater(before[0][1], before[1][1])
        x("CREATE TEMP TABLE stale AS TABLE agg.shot_xg")
        far["minute"] = 9
        self.assertTrue(publish(far, near))
        hidden = [(far["id"], None), (near["id"], None)]
        self.assertEqual(scores(), hidden)
        model = xg._latest(self.db)
        params = dict(model=model[0], penalty=model[2], season=2025, matches=[mid], **dict(zip(xg.TERMS, model[3:])))
        x(xg.REFRESH_MATCHES, params)
        self.assertEqual(scores(), before[::-1])
        # A calculation that read the former order can finish after the new publication.
        x("DELETE FROM agg.shot_xg; INSERT INTO agg.shot_xg TABLE stale")
        self.assertEqual(scores(), hidden)
        xg.refresh(self.db, 2025)
        self.assertEqual(scores(), before[::-1])
        versions = "SELECT shot_no,xmin::text FROM agg.shot_xg ORDER BY 1"
        unchanged = x(versions).fetchall()
        self.assertFalse(publish(far, near))
        xg.refresh(self.db, 2025)
        self.assertEqual(x(versions).fetchall(), unchanged)
        self.assertEqual(scores(), before[::-1])
        # A team correction can leave the model's numeric result unchanged.
        self.assertTrue(publish(dict(far, team_id=self.b["id"]), near))
        self.assertEqual(scores(), [(far["id"], None), before[0]])
        prior = match_pages.stamps(self.db, [mid])[mid][-1]
        xg.refresh(self.db, 2025)
        self.assertEqual(scores(), before[::-1])
        self.assertNotEqual(match_pages.stamps(self.db, [mid])[mid][-1], prior)
        # A scorer still running the preceding release omits the input stamp.
        x("UPDATE agg.shot_xg SET shot_version=NULL WHERE season_id=2025 AND match_id=%s", (mid,))
        self.assertEqual(scores(), hidden)
        xg.refresh(self.db, 2025)
        self.assertEqual(scores(), before[::-1])

    def _opta_calendar(self):
        x = self.db.execute
        self.store.save_references(self.normalize("league", {
            "id": "l_123456", "name": "Cup", "country_code": "FRA", "season": "2025/2026",
        }))
        self.edition = x("SELECT id FROM core.competition_seasons").fetchone()[0]
        self.a, self.b = ({"id": "t_112233", "name": "North"}, {"id": "t_445566", "name": "South"})
        with self.db.transaction():
            self.home, self.away = [
                self.store.entity("team", t["id"], {"name": t["name"]}) for t in (self.a, self.b)
            ]

        def fixture(day, score, *, key=None, reverse=False, status="finished"):
            teams = (self.away, self.home) if reverse else (self.home, self.away)
            mid = x("""INSERT INTO core.matches(competition_season_id,season_id,match_date,status,
                                       home_team_id,away_team_id,home_score,away_score,source)
                       VALUES (%s,2025,%s,%s,%s,%s,%s,%s,'opta') RETURNING id""",
                    (self.edition, day, status, *teams, *score)).fetchone()[0]
            x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                 VALUES ('match','opta',%s,%s)""", (f"opta-{mid}", mid))
            if key:
                x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                     VALUES ('match','pitchapi',%s,%s)""", (key, mid))
            x("""INSERT INTO ops.family_provenance(match_id,family,provider)
                 VALUES (%s,'summary','opta'),(%s,'events','opta')""", (mid, mid))
            return mid

        return fixture

    def _away_first(self, key, day, score, **fields):
        return {"id": key, "home_team": self.b, "away_team": self.a, "date": day, "status": "finished",
                "score_home": score[0], "score_away": score[1], **fields}

    def test_an_own_goal_with_a_null_flag_never_receives_expected_goals(self):
        from vega import xg

        self._opta_calendar()
        match = self._away_first("m_001039", "2026-03-19", (1, 0))
        mid, = self.store.save_matches(self.normalize("summary", match), self.edition)
        own = dict(id="s_222222", team_id=self.a["id"], minute=11, event_type="OwnGoal", is_own_goal=None, x=99, y=34)
        miss = dict(id="s_333333", team_id=self.b["id"], minute=19, event_type="Miss", x=75, y=30)
        batch = self.normalize("shots", {"periods": [{"period": "FirstHalf", "shots": [own, miss]}]})
        self.assertTrue(self.store.save_family(mid, "shots", batch))
        self.db.execute(f"""INSERT INTO agg.xg_models(version, shots, goals, {', '.join(xg.TERMS)})
                            VALUES (%s, 100, 10, {', '.join('0' for _ in xg.TERMS)})""", (xg.MODEL_VERSION,))
        self.assertEqual(xg.refresh(self.db, 2025), 1)
        self.assertEqual(self.db.execute("""SELECT id,is_own_goal,vega_xg FROM api.match_shot_rows
                         WHERE season_id=2025 AND match_id=%s ORDER BY shot_no""", (mid,)).fetchall(),
                         [("s_222222", True, None), ("s_333333", None, 0.5)])

    def test_a_shootout_does_not_make_an_existing_extra_time_score_a_regulation_result(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        for n, at_90 in enumerate([(None, None), (0, None), (None, 0), (0, 0)]):
            day, key = f"2026-03-{n+1:02d}", f"m_00103{n}"
            mid = fixture(day, (1, 1), key=key)
            x("""UPDATE core.matches SET home_score_et=1,away_score_et=1,home_score_90=%s,away_score_90=%s
                 WHERE id=%s""", (*at_90, mid))
            request = dict(self._away_first(key, day, (1, 1), score_penalty_home=4, score_penalty_away=3),
                           home_team=self.a, away_team=self.b)
            with self.subTest(known=at_90):
                previous = None
                for _ in range(2):
                    self.assertEqual(self.store.save_matches(self.normalize("summary", request), self.edition), [mid])
                    after = x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                                      home_penalty_score,away_penalty_score,revision FROM core.matches WHERE id=%s""", (mid,)).fetchone()
                    self.assertEqual(after[:-1], (1, 1, *at_90, 1, 1, 4, 3))
                    if previous is not None:
                        self.assertEqual(after, previous)
                    previous = after

    def test_a_larger_score_with_penalties_cannot_advance_an_already_extra_time_result_again(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-03-19", (1, 1), key="m_001039")
        x = self.db.execute
        x("UPDATE core.matches SET home_score_et=1,away_score_et=1 WHERE id=%s", (mid,))
        request = dict(self._away_first("m_001039", "2026-03-19", (2, 2), score_penalty_home=4, score_penalty_away=3),
                       home_team=self.a, away_team=self.b)
        self.store.save_matches(self.normalize("summary", request), self.edition)
        self.assertEqual(x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                                     home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                         (1, 1, None, None, 1, 1, None, None))

    def test_a_shootout_already_played_cannot_supply_a_new_baseline_either(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        mid = fixture("2026-03-19", (1, 1), key="m_001039")
        x("UPDATE core.matches SET home_penalty_score=4,away_penalty_score=3 WHERE id=%s", (mid,))
        for final in ((1, 1), (2, 2)):
            with self.subTest(final=final), self.db.transaction(force_rollback=True):
                request = dict(self._away_first("m_001039", "2026-03-19", final, score_penalty_home=4, score_penalty_away=3),
                               home_team=self.a, away_team=self.b)
                self.store.save_matches(self.normalize("summary", request), self.edition)
                self.assertEqual(x("""SELECT home_score,away_score,home_score_90,away_score_90,home_penalty_score,away_penalty_score
                                     FROM core.matches WHERE id=%s""", (mid,)).fetchone(), (1, 1, None, None, 4, 3))

    def test_a_compatible_shootout_never_imports_a_contradictory_period_alongside_it(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        for n, (old, incoming) in enumerate([
            ((None, None, None, None), dict(home_score_et=3, away_score_et=3)),
            ((None, None, 1, 1), dict(home_score_et=2, away_score_et=2)),
            ((0, None, 1, 1), dict(home_score_90=1, away_score_90=1)),
            ((0, 0, 1, 1), dict(home_score_ht=1, away_score_ht=0)),
            ((None, None, 1, 1), dict(home_score_90=2, away_score_90=1)),
        ]):
            key, day = f"m_00430{n}", f"2026-03-{15+n:02d}"
            mid = fixture(day, (1, 1), key=key)
            x("""UPDATE core.matches SET home_score_90=%s,away_score_90=%s,home_score_et=%s,away_score_et=%s
                 WHERE id=%s""", (*old, mid))
            request = dict(self._away_first(key, day, (1, 1), score_penalty_home=4, score_penalty_away=3),
                           home_team=self.a, away_team=self.b)
            with self.subTest(old=old, incoming=incoming):
                batch = self.normalize("summary", request)
                batch.rows["core.matches"][0].update(incoming)
                self.store.save_matches(batch, self.edition)
                self.assertEqual(x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                                             home_score_ht,away_score_ht,home_penalty_score,away_penalty_score
                                      FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                                 (1, 1, *old, None, None, None, None))

    def test_a_ninety_only_report_and_a_tied_shootout_cannot_advance_a_stored_result(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        mid = fixture("2026-03-19", (1, 1), key="m_001039")
        for extra in [dict(home_score_90=1, away_score_90=1),
                      dict(home_penalty_score=3, away_penalty_score=3)]:
            with self.subTest(extra=extra), self.db.transaction(force_rollback=True):
                request = dict(self._away_first("m_001039", "2026-03-19", (2, 2)), home_team=self.a, away_team=self.b)
                batch = self.normalize("summary", request)
                batch.rows["core.matches"][0].update(extra)
                self.store.save_matches(batch, self.edition)
                self.assertEqual(x("""SELECT home_score,away_score,home_score_90,away_score_90,home_penalty_score,away_penalty_score
                                     FROM core.matches WHERE id=%s""", (mid,)).fetchone(), (1, 1, None, None, None, None))

    def test_stale_statuses_never_attach_a_decider_to_a_finished_or_awarded_match(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        for n, status in enumerate(("finished", "awarded")):
            day, key = f"2026-03-{20+n:02d}", f"m_00582{n}"
            mid = fixture(day, (2, 1), key=key, status=status)
            for other in ("in_play", "awarded", "postponed", "finished"):
                with self.subTest(current=status, incoming=other), self.db.transaction(force_rollback=True):
                    request = dict(self._away_first(key, day, (1, 1), status=other, score_penalty_home=3, score_penalty_away=1),
                                   home_team=self.a, away_team=self.b)
                    self.store.save_matches(self.normalize("summary", request), self.edition)
                    self.assertEqual(x("""SELECT status::text,home_score,away_score,home_penalty_score,away_penalty_score
                                         FROM core.matches WHERE id=%s""", (mid,)).fetchone(), (status, 2, 1, None, None))

    def test_a_shootout_needs_the_same_margin_at_ninety_and_after_extra_time_even_in_a_return_leg(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        for n, (old, result, valid) in enumerate([
            ((1, 1), (3, 2), False), ((2, 1), (2, 2), False), ((2, 1), (3, 2), True), ((1, 1), (2, 2), True),
        ]):
            day, key = f"2026-03-{21+n:02d}", f"m_00563{n}"
            mid = fixture(day, old, key=key)
            request = dict(self._away_first(key, day, result, score_penalty_home=4, score_penalty_away=3),
                           home_team=self.a, away_team=self.b)
            with self.subTest(old=old, result=result):
                for _ in range(2):
                    self.store.save_matches(self.normalize("summary", request), self.edition)
                    self.assertEqual(x("""SELECT home_score,away_score,home_score_90,away_score_90,home_penalty_score,away_penalty_score
                                         FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                                     (*result, *old, 4, 3) if valid else (*old, None, None, None, None))

    def test_no_decision_can_be_deduced_from_an_incomplete_prior_or_an_unmarked_total(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        mid = fixture("2026-03-19", (1, 1), key="m_001039")
        for partial, final, other in [
            (True, (2, 2), dict(home_penalty_score=4, away_penalty_score=3)),
            (False, (1, 1), dict(home_score_90=0, away_score_90=0)),
        ]:
            with self.subTest(partial=partial), self.db.transaction(force_rollback=True):
                if partial:
                    x("UPDATE core.matches SET home_score_90=1 WHERE id=%s", (mid,))
                request = dict(self._away_first("m_001039", "2026-03-19", final), home_team=self.a, away_team=self.b)
                batch = self.normalize("summary", request)
                batch.rows["core.matches"][0].update(other)
                self.store.save_matches(batch, self.edition)
                self.assertEqual(x("""SELECT home_score,away_score,home_score_90,away_score_90,home_penalty_score,away_penalty_score
                                     FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                                 (1, 1, 1 if partial else None, None, None, None))

    def test_an_opposite_shootout_cannot_bind_a_new_provider_key_to_the_same_regulation_draw(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        mid = fixture("2026-03-19", (1, 1))
        x("UPDATE core.matches SET home_penalty_score=4,away_penalty_score=3 WHERE id=%s", (mid,))
        request = dict(self._away_first("m_001039", "2026-03-19", (1, 1), score_penalty_home=3, score_penalty_away=5),
                       home_team=self.a, away_team=self.b)
        for _ in range(2):
            self.assertEqual(self.store.save_matches(self.normalize("summary", request), self.edition), [None])
            self.assertFalse(x("SELECT 1 FROM core.provider_ids WHERE provider_key='m_001039'").fetchone())
            self.assertEqual(x("SELECT id,home_penalty_score,away_penalty_score FROM core.matches").fetchall(), [(mid, 4, 3)])

    def test_a_one_sided_optional_period_is_not_a_license_to_advance_an_earlier_total(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        mid = fixture("2026-03-19", (1, 1), key="m_001039")
        for incomplete in ("home_score_90", "away_score_90", "home_score_et", "away_score_et"):
            with self.subTest(incomplete=incomplete), self.db.transaction(force_rollback=True):
                request = dict(self._away_first("m_001039", "2026-03-19", (2, 2), score_penalty_home=4, score_penalty_away=3),
                               home_team=self.a, away_team=self.b)
                batch = self.normalize("summary", request)
                batch.rows["core.matches"][0][incomplete] = 0
                self.store.save_matches(batch, self.edition)
                self.assertEqual(x("""SELECT home_score,away_score,home_score_90,away_score_90,home_penalty_score,away_penalty_score
                                     FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                                 (1, 1, None, None, None, None))

    def _fresh_pair(self):
        from vega.normalize import NormalizedFamily

        self._opta_calendar()
        return NormalizedFamily(rows={"core.matches": [
            dict(id=key, match_date=date(2026, 1, 3), status="not_started",
                 home_team_id=self.a["id"], away_team_id=self.b["id"])
            for key in ("m_000002", "m_000001")
        ]})

    def test_two_fresh_fixture_keys_need_one_insert_and_no_relock(self):
        from unittest.mock import patch

        pair = self._fresh_pair()
        with patch.object(self.store, "_save_matches_once", wraps=self.store._save_matches_once) as attempt:
            first, second = self.store.save_matches(pair, self.edition)
        self.assertEqual(first, second)
        self.assertEqual(attempt.call_count, 1)
        self.assertEqual(self.db.execute("""SELECT provider_key, is_current FROM core.provider_ids
                              WHERE entity_type='match' AND entity_id=%s ORDER BY provider_key""", (first,)).fetchall(),
                         [("m_000001", True), ("m_000002", False)])

    def test_a_late_match_outside_the_lock_set_never_disables_the_final_retry_check(self):
        from unittest.mock import patch
        from vega.store import StoreError

        pair = self._fresh_pair()
        pair.rows["core.matches"].pop()
        # A concurrent match appears after every initial probe, including the last retry.
        late = iter(value for i in range(6) for value in (None, 4000 + i))
        with patch.object(self.store, "_match_opta_only_match", side_effect=lambda *args: next(late)):
            with self.assertRaisesRegex(StoreError, "MATCH_LOCK_ORDER_RETRY_EXHAUSTED"):
                self.store.save_matches(pair, self.edition)
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.matches").fetchone()[0], 0)

    def test_capture_setup_fault_preserves_the_main_write_and_restores_timeouts(self):
        from unittest.mock import Mock, patch

        batch = self._fresh_pair()
        batch.rows["core.matches"].pop()
        proxy = Mock(wraps=self.db)
        proxy.closed = False
        def fail_setup(query, *args, **kwargs):
            if isinstance(query, str) and query.startswith("SET LOCAL lock_timeout='100ms'"):
                return self.db.execute("SELECT 1 / 0")
            return self.db.execute(query, *args, **kwargs)
        proxy.execute.side_effect = fail_setup
        with self.db.transaction():
            self.db.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='5s'")
            with patch.object(self.store, "conn", proxy), self.assertLogs("vega.store", level="WARNING"):
                mid, = self.store.save_matches(batch, self.edition)
            self.assertEqual(self.db.execute("SELECT current_setting('lock_timeout'), current_setting('statement_timeout')").fetchone(),
                             ("2s", "5s"))
        self.assertEqual(self.db.execute("SELECT status FROM core.matches WHERE id=%s", (mid,)).fetchone(), ("not_started",))
        self.assertFalse(self.db.execute("SELECT 1 FROM ml_shadow.fixture_schedule_revisions WHERE match_id=%s", (mid,)).fetchone())
        self.store.save_matches(batch, self.edition)
        self.assertTrue(self.db.execute("SELECT 1 FROM ml_shadow.fixture_schedule_revisions WHERE match_id=%s", (mid,)).fetchone())

    def test_new_reversed_calendar_key_cannot_take_the_first_leg_or_create_a_duplicate(self):
        fixture = self._opta_calendar()
        fixture("2026-01-03", (1, 2), reverse=True)
        second = fixture("2026-01-10", (2, 1))
        extra = fixture("2026-02-13", (1, 1))
        ordinary = fixture("2026-03-16", (2, 0), reverse=True)
        rows = [self._away_first("m_001010", "2026-01-10", (1, 2)),
                self._away_first("m_002013", "2026-02-13", (2, 1)),
                self._away_first("m_003016", "2026-03-16", (2, 0))]
        x = self.db.execute
        previous = None
        for order in (rows, rows[::-1]):
            with self.db.transaction():
                x("SET LOCAL ROLE vega_collect")
                saved = self.store.save_matches(self.normalize("league_matches", {"matches": order}),
                                                self.edition, family="league_matches")
            self.assertEqual(dict(zip([r["id"] for r in order], saved)),
                             {"m_001010": None, "m_002013": None, "m_003016": ordinary})
            self.assertEqual(x("SELECT count(*) FROM core.matches").fetchone(), (4,))
            self.assertEqual(x("""SELECT provider_key,entity_id FROM core.provider_ids
                                   WHERE entity_type='match' AND provider='pitchapi'""").fetchall(),
                             [("m_003016", ordinary)])
            reviews = x("""SELECT provider_key,candidate_entity_ids,status,xmin::text FROM ops.identity_review
                           WHERE entity_type='match' AND provider='pitchapi' ORDER BY provider_key""").fetchall()
            self.assertEqual([r[:3] for r in reviews],
                             [("m_001010", [second], "pending"), ("m_002013", [extra], "pending")])
            if previous:
                self.assertEqual(reviews, previous)
            previous = reviews

    def test_bound_reversal_preserves_the_winner_and_all_score_phases_on_replay(self):
        fixture = self._opta_calendar()
        decider = fixture("2026-01-10", (0, 0), key="m_001010")
        extra = fixture("2026-02-13", (1, 1), key="m_002013")
        shootout = self._away_first("m_001010", "2026-01-10", (0, 0), score_penalty_home=4, score_penalty_away=2)
        after = self._away_first("m_002013", "2026-02-13", (3, 2))
        x = self.db.execute
        previous = None
        for _ in range(2):
            batch = self.normalize("summary", after)
            batch.rows["core.matches"][0].update(home_score_ht=0, away_score_ht=1, home_score_90=1,
                                                  away_score_90=1, home_score_et=3, away_score_et=2)
            self.assertEqual(self.store.save_matches(batch, self.edition), [extra])
            self.assertEqual(self.store.save_matches(self.normalize("summary", shootout), self.edition), [decider])
            scores = x("""SELECT home_team_id,away_team_id,home_score,away_score,home_score_ht,away_score_ht,
                                home_score_90,away_score_90,home_score_et,away_score_et,home_penalty_score,away_penalty_score,
                                source::text,revision FROM core.matches ORDER BY id""").fetchall()
            self.assertEqual([s[:-1] for s in scores], [
                (self.home, self.away, 0, 0, None, None, 0, 0, None, None, 2, 4, "opta"),
                (self.home, self.away, 2, 3, 1, 0, 1, 1, 2, 3, None, None, "opta")])
            if previous:
                self.assertEqual(scores, previous)
            previous = scores

    def test_conflicting_bound_reversal_cannot_supply_a_partial_result_or_change_a_decision(self):
        fixture = self._opta_calendar()
        current = fixture("2026-01-10", (2, 1), key="m_001010")
        protected = fixture("2026-02-13", (0, 0), key="m_002013")
        x = self.db.execute
        x("""INSERT INTO core.team_side_corrections(match_id,season_id,side,from_team,to_team,from_key,to_key,
                                                    correction,proof_sha256)
             VALUES (%s,2025,'home',%s,%s,'old','new','reviewed',repeat('0',64))""",
          (protected, self.away, self.home))
        before = x("SELECT * FROM core.matches ORDER BY id").fetchall()
        for key, day, score in (("m_001010", "2026-01-10", (2, 1)), ("m_002013", "2026-02-13", (0, 0))):
            incoming = self._away_first(key, day, score, score_penalty_home=4, score_penalty_away=2)
            self.store.save_matches(self.normalize("summary", incoming), self.edition)
        self.assertEqual(x("SELECT * FROM core.matches ORDER BY id").fetchall(), before)
        self.assertEqual(x("SELECT count(*) FROM ops.family_state WHERE family='summary'").fetchone(), (0,))
        self.assertEqual(x("""SELECT candidate_entity_ids FROM ops.identity_review
                              WHERE provider='pitchapi' AND status='pending' ORDER BY provider_key""").fetchall(),
                         [([current],), ([protected],)])

    def test_reversed_return_leg_is_distinct_but_nearby_replays_stay_in_review(self):
        fixture = self._opta_calendar()
        first = fixture("2026-01-03", (1, 1), key="m_001003")
        x = self.db.execute
        nearby = self._away_first("m_001004", "2026-01-04", (1, 1))
        later = self._away_first("m_001010", "2026-01-10", (1, 1))
        ids = self.store.save_matches(self.normalize("league_matches", {"matches": [nearby, later]}),
                                      self.edition, family="league_matches")
        self.assertIsNone(ids[0])
        self.assertIsNotNone(ids[1])
        self.assertNotEqual(ids[1], first)
        self.assertEqual(x("SELECT count(*) FROM core.matches").fetchone()[0], 2)
        self.assertEqual(x("SELECT candidate_entity_ids FROM ops.identity_review WHERE provider_key='m_001004'").fetchone(),
                         ([first],))

    def test_the_first_terminal_report_must_also_have_a_possible_score(self):
        fixture = self._opta_calendar()
        x = self.db.execute

        def save(body, **parts):
            batch = self.normalize("summary", body)
            batch.rows["core.matches"][0].update(parts)
            with self.db.transaction():
                x("SET LOCAL ROLE vega_collect")
                return self.store.save_matches(batch, self.edition)

        for n, prior in enumerate((None, "not_started", "in_play", "opta", "opta_live", "live_tied")):
            day, key = (date(2025, 6, 1) + timedelta(days=32 * n)).isoformat(), f"m_00703{n}"
            body = dict(self._away_first(key, day, (1, 1)), home_team=self.a, away_team=self.b)
            previous = (1, 1) if prior in ("in_play", "opta_live", "live_tied") else (None, None)
            if prior in ("opta", "opta_live"):
                fixture(day, previous, status="in_play" if prior == "opta_live" else "not_started", key=key)
            elif prior:
                sheet = dict(body, status=prior, score_home=previous[0], score_away=previous[1])
                if prior == "live_tied":
                    sheet.update(status="in_play", score_penalty_home=2, score_penalty_away=2)
                save(sheet)
            with self.subTest(prior=prior):
                for _ in range(2):
                    save(body if prior == "live_tied" else dict(body, score_penalty_home=4, score_penalty_away=4))
                    found = x("""SELECT status::text,home_score,away_score,home_penalty_score,away_penalty_score
                                  FROM core.matches WHERE match_date=%s""", (day,)).fetchall()
                    self.assertEqual(found, [("finished", 1, 1, None, None)])

        phases = dict(home_score_90=1, away_score_90=1, home_score_et=2, away_score_et=2)
        for i, (state, score, kicks, parts, expected) in enumerate([
            ("finished", (None, None), (4, 3), {}, (None, None, None, None)),
            ("awarded", (3, 0), (3, 2), {}, (None, None, None, None)),
            ("finished", (2, 1), None, phases, (None, None, None, None)),
            ("finished", (2, 2), (4, 3), phases, (2, 2, 4, 3)),
            ("in_play", (1, 1), (2, 2), {}, (None, None, 2, 2)),
            ("finished", (2, 1), (4, 3), dict(phases, home_score_90=1, away_score_90=0,
                                             away_score_et=1, leg=2), (2, 1, 4, 3)),
            ("finished", (2, 2), (4, 4), phases, (2, 2, None, None)),
            ("finished", (2, 2), (4, 3), dict(phases, home_score_ht=2, away_score_ht=0), (2, 2, 4, 3)),
        ]):
            day, key = (date(2025, 6, 1) + timedelta(days=32 * (i + 6))).isoformat(), f"m_00704{i}"
            body = dict(self._away_first(key, day, score), status=state)
            if kicks:
                body.update(score_penalty_home=kicks[0], score_penalty_away=kicks[1])
            with self.subTest(state=state, score=score):
                mid, = save(body, **parts)
                version = x("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone()
                self.assertEqual(save(body, **parts), [mid])
                self.assertEqual(x("""SELECT home_score,away_score,home_score_et,away_score_et,home_penalty_score,
                                      away_penalty_score FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                                 (*score, *expected))
                self.assertEqual(x("SELECT revision FROM core.matches WHERE id=%s", (mid,)).fetchone(), version)
                if expected[0] is not None:
                    self.assertEqual(x("""SELECT home_score_90,away_score_90,home_score_ht,away_score_ht
                                          FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                                     (parts["home_score_90"], parts["away_score_90"], None, None))

    def test_a_blank_final_cannot_freeze_the_live_score_before_a_real_decision(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        for i, (state, missing, status) in enumerate(
                (s, m, t) for s in ("not_started", "in_play") for m in (False, True) for t in ("finished", "awarded")):
            day, key = (date(2025, 6, 1) + timedelta(days=32 * i)).isoformat(), f"m_00708{i}"
            start = (2, 1) if state == "in_play" else (None, None)
            mid = fixture(day, start, status=state, key=key)
            blank = dict(self._away_first(key, day, (None, None)), home_team=self.a, away_team=self.b, status=status)
            if missing:
                del blank["score_home"], blank["score_away"]
            result = (1, 1, 3, 4) if status == "finished" else (3, 0, None, None)
            complete = dict(blank, score_home=result[0], score_away=result[1],
                            score_penalty_home=result[2], score_penalty_away=result[3])
            with self.subTest(state=state, status=status, missing=missing):
                for message in (blank, complete, complete):
                    self.store.save_matches(self.normalize("summary", message), self.edition)
                    expected = (state, *start, None, None) if message is blank else (status, *result)
                    self.assertEqual(x("""SELECT status::text,home_score,away_score,home_penalty_score,away_penalty_score
                                           FROM core.matches WHERE id=%s""", (mid,)).fetchone(), expected)
        packet = self._away_first("m_007099", "2026-06-17", (None, None), status="awarded")
        self.assertEqual(self.store.save_matches(self.normalize("summary", packet), self.edition), [None])
        self.assertFalse(x("SELECT 1 FROM core.matches WHERE match_date='2026-06-17'").fetchall())

    def test_the_final_shootout_replaces_the_running_tally_on_a_joint_fixture(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        for i, (start, end) in enumerate([((1, 2), (4, 3)), ((2, 2), (4, 3)), ((1, 2), (None, None))]):
            key, day = f"m_00705{i}", f"2026-03-{15+i:02d}"
            mid = fixture(day, (1, 1), status="in_play", key=key)
            body = dict(self._away_first(key, day, (1, 1)), home_team=self.a, away_team=self.b)
            with self.subTest(start=start, end=end):
                for status, tally in (("in_play", start), ("finished", end), ("finished", end)):
                    update = dict(body, status=status, score_penalty_home=tally[0], score_penalty_away=tally[1])
                    self.store.save_matches(self.normalize("summary", update), self.edition)
                    self.assertEqual(x("""SELECT status::text,home_penalty_score,away_penalty_score
                                           FROM core.matches WHERE id=%s""", (mid,)).fetchone(), (status, *tally))

    def test_cancellation_of_a_previous_kickoff_keeps_the_played_match_and_its_date(self):
        fixture = self._opta_calendar()
        for owner, key in (("pitchapi", "m_008311"), ("opta", "m_008312")):
            with self.subTest(owner=owner), self.db.transaction(force_rollback=True):
                body = self._away_first(key, "2026-05-14", (2, 1))
                if owner == "pitchapi":
                    mid, = self.store.save_matches(self.normalize("summary", body), self.edition)
                else:
                    mid = fixture(body["date"], (2, 1), key=key, reverse=True)

                def held():
                    return self.db.execute("SELECT m.xmin::text, m.* FROM core.matches m WHERE id=%s", (mid,)).fetchone()

                before = held()
                old = dict(body, date="2026-05-07", status="canceled", score_home=None, score_away=None)
                for _ in range(2):
                    linked, = self.store.save_matches(self.normalize("summary", old), self.edition)
                    self.assertEqual(linked, mid)
                    self.assertEqual(held(), before)

    def test_pitch_can_cancel_a_fixture_on_its_actual_day(self):
        self._opta_calendar()
        for state, score in (("not_started", (None, None)), ("finished", (1, 0))):
            with self.subTest(state=state), self.db.transaction(force_rollback=True):
                body = self._away_first("m_008313", "2026-05-04", score, status=state)
                mid, = self.store.save_matches(self.normalize("summary", body), self.edition)
                void = dict(body, status="canceled", score_home=None, score_away=None)
                linked, = self.store.save_matches(self.normalize("summary", void), self.edition)
                self.assertEqual(linked, mid)
                self.assertEqual(self.db.execute("SELECT status FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                                 ("canceled",))

    def test_a_cancelled_kickoff_with_an_empty_day_still_has_a_utc_date(self):
        self._opta_calendar()
        body = self._away_first("m_008317", "2026-05-14", (2, 1))
        mid, = self.store.save_matches(self.normalize("summary", body), self.edition)
        old = dict(body, date=None, time_utc="2026-05-14T01:00:00+02:00", status="canceled",
                   score_home=None, score_away=None)
        linked, = self.store.save_matches(self.normalize("summary", old), self.edition)
        self.assertEqual(linked, mid)
        self.assertEqual(self.db.execute("SELECT status,match_date::text FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                         ("finished", "2026-05-14"))

    def test_an_obsolete_cancellation_cannot_take_the_pitch_link_to_a_played_opta_match(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-05-14", (2, 1), reverse=True)
        old = self._away_first("m_008318", "2026-05-13", (None, None), status="canceled")
        for _ in range(2):
            self.assertEqual(self.store.save_matches(self.normalize("summary", old), self.edition), [None])
            self.assertFalse(self.db.execute("SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi'").fetchall())
            self.assertEqual(self.db.execute("SELECT id FROM core.matches").fetchall(), [(mid,)])
        actual = self._away_first("m_008319", "2026-05-14", (2, 1))
        self.assertEqual(self.store.save_matches(self.normalize("summary", actual), self.edition), [mid])

    def test_a_cancelled_pitch_key_is_not_an_alias_for_a_later_replay(self):
        self._opta_calendar()
        current = self._away_first("m_008320", "2026-05-14", (2, 1))
        mid, = self.store.save_matches(self.normalize("summary", current), self.edition)
        old = self._away_first("m_008321", "2026-05-13", (None, None), status="canceled")
        for _ in range(2):
            self.assertEqual(self.store.save_matches(self.normalize("summary", old), self.edition), [None])
            self.assertEqual(self.db.execute("SELECT id FROM core.matches").fetchall(), [(mid,)])
            self.assertEqual(self.db.execute("SELECT provider_key FROM core.provider_ids WHERE entity_type='match'").fetchall(),
                             [(current["id"],)])

    def test_delayed_cancellation_keeps_both_the_replay_day_and_adjacent_source_slots(self):
        self._opta_calendar()
        first = self._away_first("m_108318", "2026-05-14", (2, 1))
        second = self._away_first("m_108319", "2026-05-22", (3, 0))
        mid, = self.store.save_matches(self.normalize("summary", first), self.edition)
        self.db.execute("UPDATE ops.family_state SET status='ok' WHERE match_id=%s AND family='summary'", (mid,))
        old = self._away_first(first["id"], "2026-05-13", (None, None), status="canceled")
        for family in ("league_matches", "calendar"):
            batch = self.normalize("league_matches", {"matches": [old, second]})
            ignored, accepted = self.store.save_matches(batch, self.edition, family=family)
            self.assertIsNone(ignored)
            self.assertIsNotNone(accepted)
            self.assertEqual(self.db.execute(
                "SELECT id,status::text,match_date::text,home_score FROM core.matches ORDER BY match_date"
            ).fetchall(), [(mid, "finished", first["date"], 2), (accepted, "finished", second["date"], 3)])

    def test_grouped_pitch_calendar_reserves_the_replay_without_creating_a_cancelled_duplicate(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-05-14", (2, 1), reverse=True)
        old = self._away_first("m_008318", "2026-05-13", (None, None), status="canceled")
        real = self._away_first("m_008319", "2026-05-14", (2, 1))
        for rows, expected in (([old, real], [None, mid]), ([real, old], [mid, None])):
            batch = self.normalize("league_matches", {"matches": rows})
            self.assertEqual(self.store.save_matches(batch, self.edition, family="league_matches"), expected)
            self.assertEqual(self.db.execute("SELECT id FROM core.matches").fetchall(), [(mid,)])
            self.assertEqual(self.db.execute("SELECT provider_key FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi'").fetchall(),
                             [(real["id"],)])

    def test_pitch_can_report_the_replay_under_the_previously_cancelled_key(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-05-14", (2, 1), reverse=True)
        old = self._away_first("m_008322", "2026-05-13", (None, None), status="canceled")
        real = self._away_first(old["id"], "2026-05-14", (2, 1))
        self.assertEqual(self.store.save_matches(self.normalize("summary", old), self.edition), [None])
        self.assertEqual(self.store.save_matches(self.normalize("summary", real), self.edition), [mid])

    def test_pitch_cancelled_and_played_keys_are_independent_of_sorting(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-05-14", (2, 1), reverse=True)
        old = self._away_first("m_008329", "2026-05-13", (None, None), status="canceled")
        real = self._away_first("m_008328", "2026-05-14", (2, 1))
        batch = self.normalize("league_matches", {"matches": [real, old]})
        self.assertEqual(self.store.save_matches(batch, self.edition, family="league_matches"), [mid, None])
        self.assertEqual(self.db.execute("SELECT id FROM core.matches").fetchall(), [(mid,)])
        self.assertFalse(self.db.execute("SELECT 1 FROM ops.identity_review WHERE entity_type='match'").fetchall())

    def test_a_cancelled_old_pitch_date_cannot_replace_the_only_known_kickoff(self):
        self._opta_calendar()
        body = self._away_first("m_008314", "2026-05-14", (2, 1))
        mid, = self.store.save_matches(self.normalize("summary", body), self.edition)
        self.db.execute("""UPDATE core.matches SET kickoff_at = (match_date + time '21:00') AT TIME ZONE 'UTC',
                           match_date=NULL WHERE id=%s""", (mid,))
        old = dict(body, date="2026-05-07", status="canceled", score_home=None, score_away=None)
        self.assertEqual(self.store.save_matches(self.normalize("summary", old), self.edition), [mid])
        self.assertEqual(self.db.execute("SELECT status,match_date,home_score,away_score FROM core.matches WHERE id=%s",
                                         (mid,)).fetchone(), ("finished", None, 2, 1))

    def test_a_late_live_packet_does_not_reopen_a_finished_pitch_result(self):
        self._opta_calendar()
        body = self._away_first("m_007059", "2026-05-04", (2, 1))
        mid, = self.store.save_matches(self.normalize("summary", body), self.edition)
        for state in ("in_play", "not_started", "postponed", "suspended"):
            with self.subTest(state=state), self.db.transaction(force_rollback=True):
                self.store.save_matches(self.normalize("summary", dict(body, status=state, score_home=None, score_away=None)),
                                        self.edition)
                self.assertEqual(self.db.execute("""SELECT status::text,home_score,away_score FROM core.matches
                                                    WHERE id=%s""", (mid,)).fetchone(), ("finished", 2, 1))

    def test_a_withdrawn_whistle_can_resume_before_a_decider_but_not_erase_one(self):
        self._opta_calendar()
        body = self._away_first("m_007068", "2026-05-04", (1, 1))
        mid, = self.store.save_matches(self.normalize("summary", body), self.edition)
        def result():
            return self.db.execute("""SELECT status::text,home_score,away_score,home_penalty_score,away_penalty_score
                                      FROM core.matches WHERE id=%s""", (mid,)).fetchone()
        for goals, status in (((1, 1), "in_play"), ((2, 1), "in_play"), ((0, 1), "finished")):
            with self.subTest(goals=goals), self.db.transaction(force_rollback=True):
                resumed = dict(body, status="in_play", score_home=goals[0], score_away=goals[1])
                self.store.save_matches(self.normalize("summary", resumed), self.edition)
                self.assertEqual(result(), (status, *(goals if status == "in_play" else (1, 1)), None, None))
        self.store.save_matches(self.normalize("summary", dict(body, score_penalty_home=4, score_penalty_away=3)), self.edition)
        for change in (dict(status="in_play"), dict(status="not_started", date="2026-05-08")):
            with self.subTest(change=change):
                self.store.save_matches(self.normalize("summary", dict(body, **change)), self.edition)
                self.assertEqual(result(), ("finished", 1, 1, 4, 3))

    def test_an_award_from_the_pitch_owner_replaces_the_played_result_only_when_complete(self):
        self._opta_calendar()
        x = self.db.execute
        body = self._away_first("m_007061", "2026-02-12", (2, 2))
        played = self.normalize("summary", dict(body, score_penalty_home=4, score_penalty_away=3))
        played.rows["core.matches"][0].update(home_score_ht=1, away_score_ht=0, home_score_90=1, away_score_90=1,
                                              home_score_et=2, away_score_et=2)
        mid, = self.store.save_matches(played, self.edition)
        def result():
            return x("""SELECT status::text,home_score,away_score,home_score_ht,away_score_ht,home_score_90,away_score_90,
                               home_score_et,away_score_et,home_penalty_score,away_penalty_score,computed_shootout,
                               decided_on_penalties FROM core.matches WHERE id=%s""", (mid,)).fetchone()
        x("UPDATE core.matches SET decided_on_penalties=true,computed_shootout=ARRAY[4,3]::smallint[] WHERE id=%s", (mid,))
        before = result()
        award = dict(body, status="awarded", score_home=3, score_away=0)
        for goals in ((None, None), (3, None)):
            self.store.save_matches(self.normalize("summary", dict(award, score_home=goals[0], score_away=goals[1])), self.edition)
            self.assertEqual(result(), before)
        for packet in (award, award, body, dict(award, status="finished", score_penalty_home=4, score_penalty_away=3)):
            with self.db.transaction():
                x("SET LOCAL ROLE vega_collect")
                self.store.save_matches(self.normalize("summary", packet), self.edition)
            self.assertEqual(result(), ("awarded", 3, 0, *(None,) * 10))

    def test_a_reversed_pitch_sheet_cannot_award_the_old_shootout_to_the_loser(self):
        self._opta_calendar()
        x = self.db.execute
        body = self._away_first("m_007055", "2026-05-04", (1, 1))
        mid, = self.store.save_matches(self.normalize("summary", dict(body, score_penalty_home=4, score_penalty_away=3)),
                                       self.edition)
        def result():
            return x("""SELECT home_team_id,away_team_id,home_score,away_score,home_penalty_score,away_penalty_score
                        FROM core.matches WHERE id=%s""", (mid,)).fetchone()
        before = result()
        self.assertEqual(before[-2:], (4, 3))
        for change in ({}, dict(score_home=2), dict(score_penalty_home=4, score_penalty_away=3)):
            with self.subTest(change=change), self.db.transaction(force_rollback=True):
                self.store.save_matches(self.normalize("summary", dict(body, home_team=self.a, away_team=self.b, **change)),
                                        self.edition)
                self.assertEqual(result(), before)
        for field in ("home_team", "away_team"):
            with self.subTest(field=field), self.db.transaction(force_rollback=True):
                other = dict(body, **{field: {"id": "t_776680", "name": "Third club"}})
                self.store.save_matches(self.normalize("summary", other), self.edition)
                self.assertEqual(result(), before)

    def test_a_pitch_only_match_keeps_its_phases_on_a_stale_or_incomplete_replay(self):
        self._opta_calendar()
        x = self.db.execute
        def save(body, **parts):
            batch = self.normalize("summary", body)
            batch.rows["core.matches"][0].update(parts)
            with self.db.transaction():
                x("SET LOCAL ROLE vega_collect")
                return self.store.save_matches(batch, self.edition)

        for n, extra in enumerate(({}, {"home_score_90": 1, "away_score_90": 1, "home_score_et": 2, "away_score_et": 2})):
            body = self._away_first(f"m_00305{n}", f"2026-03-{15+n:02d}", (n+1, n+1))
            mid, = save(dict(body, score_penalty_home=4, score_penalty_away=3), **extra)
            def read():
                return x("""SELECT status::text,home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                                   home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s""", (mid,)).fetchone()
            before = read()
            self.assertEqual(before[-2:], (4, 3))
            for change in (dict(status="in_play", score_home=0, score_away=1), dict(score_home=1, score_away=2),
                           dict(score_penalty_home=3, score_penalty_away=3), {}):
                with self.subTest(extra=bool(extra), change=change), self.db.transaction(force_rollback=True):
                    save(dict(body, **change), **dict.fromkeys(extra))
                    self.assertEqual(read(), before)
            save(dict(body, score_penalty_home=2, score_penalty_away=4))
            self.assertEqual(read(), (*before[:-2], 2, 4))

    def test_a_conflicting_half_time_alone_cannot_exceed_a_known_regulation_score(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-03-19", (2, 2), key="m_001039")
        x = self.db.execute
        x("UPDATE core.matches SET home_score_90=1,away_score_90=1,home_score_et=2,away_score_et=2 WHERE id=%s", (mid,))
        request = dict(self._away_first("m_001039", "2026-03-19", (2, 2)), home_team=self.a, away_team=self.b)
        batch = self.normalize("summary", request)
        batch.rows["core.matches"][0].update(home_score_ht=2,away_score_ht=0)
        self.store.save_matches(batch, self.edition)
        self.assertEqual(x("SELECT home_score_ht,away_score_ht FROM core.matches WHERE id=%s", (mid,)).fetchone(), (None, None))

    def test_a_report_without_status_and_one_missing_total_cannot_add_a_shootout(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-03-19", (1, 1), key="m_001039")
        for field in ("score_home", "score_away"):
            with self.subTest(field=field), self.db.transaction(force_rollback=True):
                request = dict(self._away_first("m_001039", "2026-03-19", (1, 1), score_penalty_home=4, score_penalty_away=3),
                               home_team=self.a, away_team=self.b)
                del request["status"], request[field]
                self.store.save_matches(self.normalize("summary", request), self.edition)
                self.assertEqual(self.db.execute("SELECT home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s",
                                                 (mid,)).fetchone(), (None, None))

    def test_a_partial_pitch_result_cannot_create_a_new_winner_or_shoot_out(self):
        self._opta_calendar()
        row = self._away_first("m_001010", "2026-01-10", (1, 1),
                               score_penalty_home=4, score_penalty_away=3)
        x = self.db.execute

        def save(data):
            with self.db.transaction():
                x("SET LOCAL ROLE vega_collect")
                return self.store.save_matches(self.normalize("summary", data), self.edition)

        mid, = save(row)

        def state():
            return x("""SELECT xmin::text,status::text,home_score,away_score,home_penalty_score,away_penalty_score
                        FROM core.matches WHERE id=%s""", (mid,)).fetchone()

        before = state()
        self.assertEqual(before[1:], ("finished", 1, 1, 4, 3))
        for missing, change in (
            ("score_away", {"score_home": 2}),
            ("score_home", {"score_away": 2}),
            ("score_penalty_away", {"score_penalty_home": 2}),
            ("score_penalty_home", {"score_penalty_away": 5}),
        ):
            for omitted in (False, True):
                with self.subTest(missing=missing, omitted=omitted), self.db.transaction(force_rollback=True):
                    incoming = row | change | {missing: None}
                    if omitted:
                        del incoming[missing]
                    save(incoming)
                    self.assertEqual(state(), before)
        save(row | {"score_penalty_home": 2, "score_penalty_away": 3})
        self.assertEqual(state()[1:], ("finished", 1, 1, 2, 3))

    def test_regular_extra_and_half_time_scores_cannot_be_filled_one_side_at_a_time(self):
        self._opta_calendar()
        item = self._away_first("m_001010", "2026-01-10", (2, 1))
        batch = self.normalize("summary", item)
        batch.rows["core.matches"][0].update(home_score_ht=1, away_score_ht=0, home_score_90=1, away_score_90=1,
                                             home_score_et=2, away_score_et=1)
        mid, = self.store.save_matches(batch, self.edition)

        def result():
            return self.db.execute("""SELECT xmin::text,home_score_ht,away_score_ht,home_score_90,away_score_90,
                                      home_score_et,away_score_et FROM core.matches WHERE id=%s""", (mid,)).fetchone()

        before = result()
        self.assertEqual(before[1:], (1, 0, 1, 1, 2, 1))
        for field in ("home_score_ht", "away_score_90", "home_score_et"):
            for value in (None, 3):
                with self.subTest(field=field, value=value), self.db.transaction(force_rollback=True):
                    partial = self.normalize("summary", item)
                    partial.rows["core.matches"][0][field] = value
                    self.store.save_matches(partial, self.edition)
                    self.assertEqual(result(), before)

    def test_an_incomplete_pitch_result_leaves_the_other_fixtures_in_place(self):
        self._opta_calendar()
        rows = [self._away_first("m_001010", "2026-01-10", (0, None)),
                self._away_first("m_002012", "2026-02-12", (0, 0), score_penalty_home=2),
                self._away_first("m_003014", "2026-03-14", (1, 2))]
        saved = self.store.save_matches(self.normalize("league_matches", {"matches": rows}), self.edition, family="league_matches")
        self.assertIsNone(saved[0])
        self.assertEqual(self.db.execute("""SELECT id,home_score,away_score,home_penalty_score,away_penalty_score
                                            FROM core.matches ORDER BY match_date""").fetchall(),
                         [(saved[1], 0, 0, None, None), (saved[2], 1, 2, None, None)])
        self.assertIsNone(self.db.execute("""SELECT entity_id FROM core.provider_ids
                                            WHERE entity_type='match' AND provider_key='m_001010'""").fetchone())
        complete = rows[0] | {"score_away": 1}
        mid, = self.store.save_matches(self.normalize("summary", complete), self.edition)
        self.assertEqual(self.db.execute("SELECT home_score,away_score FROM core.matches WHERE id=%s", (mid,)).fetchone(), (0, 1))

    def test_the_same_order_cannot_add_an_unpaired_shoot_out_to_a_shared_fixture(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-01-10", (1, 1), key="m_001010")
        incoming = self._away_first("m_001010", "2026-01-10", (1, 1), home_team=self.a, away_team=self.b,
                                    score_penalty_away=3)
        self.store.save_matches(self.normalize("summary", incoming), self.edition)
        self.assertEqual(self.db.execute("SELECT home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s",
                                         (mid,)).fetchone(), (None, None))

    def test_a_retired_key_cannot_take_over_an_inverted_opta_fixture(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-01-10", (None, None), key="m_001010", status="postponed")
        x = self.db.execute
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
             VALUES ('match','pitchapi','m_000010',%s,false)""", (mid,))
        self.store.save_matches(self.normalize("summary", self._away_first("m_000010", "2026-01-11", (1, 2))),
                                self.edition)
        self.assertEqual(x("""SELECT provider_key FROM core.provider_ids WHERE entity_type='match'
                              AND provider='pitchapi' AND entity_id=%s AND is_current""", (mid,)).fetchone(),
                         ("m_001010",))
        self.assertEqual(x("SELECT status::text,home_score,away_score FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                         ("postponed", None, None))

    def test_an_incomplete_reversal_does_not_assign_a_shootout_from_one_club_or_a_stale_key(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-01-10", (0, 0), key="m_001010")
        x = self.db.execute
        x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
             VALUES ('team','pitchapi','t_000010',%s,false)""", (self.home,))
        for opponent in ({"id": "t_000099", "name": "Other"}, {"id": "t_000010", "name": "North"}):
            incoming = self._away_first("m_001010", "2026-01-10", (0, 0),
                                        score_penalty_home=4, score_penalty_away=2, away_team=opponent)
            self.store.save_matches(self.normalize("summary", incoming), self.edition)
            self.assertEqual(x("SELECT home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s",
                               (mid,)).fetchone(), (None, None))

    def test_inverted_live_scores_follow_the_teams_and_an_old_shootout_cannot_be_replaced(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-01-10", (None, None), key="m_001010", status="not_started")
        x = self.db.execute
        live = self._away_first("m_001010", "2026-01-10", (1, 0), status="in_play")
        self.store.save_matches(self.normalize("summary", live), self.edition)
        self.assertEqual(x("SELECT home_score,away_score,status::text FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                         (0, 1, "in_play"))
        final = self._away_first("m_001010", "2026-01-10", (1, 1), score_penalty_home=4, score_penalty_away=3)
        self.store.save_matches(self.normalize("summary", final), self.edition)
        self.store.save_matches(self.normalize("summary", dict(final, score_penalty_home=3, score_penalty_away=4)),
                                self.edition)
        self.assertEqual(x("SELECT home_penalty_score,away_penalty_score,status::text FROM core.matches WHERE id=%s",
                           (mid,)).fetchone(), (3, 4, "finished"))

    def test_repeated_calendar_key_cannot_bypass_a_conflict_by_reporting_the_other_leg(self):
        fixture = self._opta_calendar()
        fixture("2026-01-03", (1, 2), reverse=True)
        second = fixture("2026-01-10", (2, 1))
        earlier = self._away_first("m_001010", "2026-01-03", (1, 2))
        later = self._away_first("m_001010", "2026-01-10", (1, 2))
        for rows in ([earlier, later], [later, earlier], [earlier]):
            batch = self.normalize("league_matches", {"matches": rows})
            self.assertEqual(self.store.save_matches(batch, self.edition, family="league_matches"), [None] * len(rows))
        x = self.db.execute
        self.assertEqual(x("SELECT candidate_entity_ids FROM ops.identity_review WHERE provider_key='m_001010'").fetchall(),
                         [([second],)])
        self.assertFalse(x("SELECT 1 FROM core.provider_ids WHERE provider_key='m_001010'").fetchone())

    def test_a_reversed_extra_time_score_cannot_contradict_its_own_final_result(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-01-10", (1, 1), key="m_001010")
        incoming = self._away_first("m_001010", "2026-01-10", (3, 2))
        batch = self.normalize("summary", incoming)
        batch.rows["core.matches"][0].update(home_score_90=1, away_score_90=1, home_score_et=2, away_score_et=3)
        self.store.save_matches(batch, self.edition)
        self.assertEqual(self.db.execute("""SELECT home_score,away_score,home_score_et,away_score_et
                                             FROM core.matches WHERE id=%s""", (mid,)).fetchone(),
                         (1, 1, None, None))

    def test_undated_or_unfinished_deciders_cannot_settle_a_reversed_finished_match(self):
        fixture = self._opta_calendar()
        x = self.db.execute
        for key, day, kicks in (("m_010001", None, (4, 2)), ("m_010002", "2026-01-10", (3, 3))):
            with self.subTest(key=key):
                mid = fixture("2026-01-10", (0, 0), key=key)
                before = x("SELECT xmin::text,* FROM core.matches WHERE id=%s", (mid,)).fetchone()
                incoming = self._away_first(key, day, (0, 0), score_penalty_home=kicks[0],
                                            score_penalty_away=kicks[1])
                self.store.save_matches(self.normalize("summary", incoming), self.edition)
                self.assertEqual(x("SELECT xmin::text,* FROM core.matches WHERE id=%s", (mid,)).fetchone(), before)
                self.assertEqual(x("""SELECT candidate_entity_ids FROM ops.identity_review
                                       WHERE provider_key=%s AND status='pending'""", (key,)).fetchall(), [([mid],)])

    def test_active_but_disputed_keys_cannot_vouch_for_a_reversed_shootout(self):
        fixture = self._opta_calendar()
        mid = fixture("2026-01-10", (0, 0), key="m_001010")
        incoming = self._away_first("m_001010", "2026-01-10", (0, 0), score_penalty_home=4, score_penalty_away=2)
        x = self.db.execute
        for kind, key, status in (("team", self.b["id"], "pending"), ("team", self.a["id"], "ignored"),
                                  ("match", "m_001010", "pending")):
            with self.subTest(key=key), self.db.transaction(force_rollback=True):
                x("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status)
                     VALUES (%s,'pitchapi',%s,'disputed','prior review',%s)""", (kind, key, status))
                x("SET LOCAL ROLE vega_collect")
                self.store.save_matches(self.normalize("summary", incoming), self.edition)
                self.assertEqual(x("SELECT home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s",
                                   (mid,)).fetchone(), (None, None))
                self.assertEqual(x("SELECT status,reason FROM ops.identity_review WHERE provider_key=%s",
                                   (key,)).fetchone(), (status, "prior review"))

    def test_pitchapi_names_follow_current_unmerged_keys_only(self):
        from unittest.mock import patch

        x = self.db.execute
        entity = self.store.entity
        with self.db.transaction():
            x("SET LOCAL ROLE vega_collect")
            named = entity("player", "p_aa0001", {"name": "First Spelling"})
            entity("player", "p_aa0001", {"name": "New Spelling"})
            entity("player", "p_aa0001", {"name": "  "})
            hidden = entity("player", "p_aa0002", {})
            x("UPDATE core.players SET name='Display only' WHERE id=%s", (hidden,))
            entity("player", "p_aa0002", {"shirt_number": 6})
            x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                 VALUES('player','pitchapi','p_aa0003',%s,false)""", (hidden,))
            self.assertEqual(entity("player", "p_aa0003", {"name": "Retired key"}), hidden)
            merged = entity("player", "p_aa0004", {})
            x("UPDATE core.players SET merged_into=%s WHERE id=%s", (hidden, merged))
            self.assertEqual(entity("player", "p_aa0004", {"name": "Merged key"}), hidden)
            dual = entity("player", "p_aa0005", {})
            x("UPDATE core.players SET name='Opta canonical' WHERE id=%s", (dual,))
            x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                 VALUES('player','opta','opta-five',%s)""", (dual,))
            entity("player", "p_aa0005", {"name": "Pitch Spelling"})
            x("""INSERT INTO core.entity_names(entity_type,entity_id,name,normalized,kind,source)
                 VALUES('player',%s,'Prior Claim','prior claim','source_spelling','opta')""", (hidden,))
            entity("player", "p_aa0002", {"name": "PRIOR CLAIM"})
        self.assertEqual(x("SELECT id,name FROM core.players WHERE id=ANY(%s) ORDER BY id",
                           ([named, hidden, dual],)).fetchall(),
                         [(named, "New Spelling"), (hidden, "PRIOR CLAIM"), (dual, "Opta canonical")])
        self.assertEqual(x("""SELECT entity_id,name,normalized,source FROM core.entity_names
                              WHERE entity_type='player' AND kind='source_spelling'
                              ORDER BY entity_id,normalized""").fetchall(),
                         [(named, "First Spelling", "first spelling", "pitchapi"),
                          (named, "New Spelling", "new spelling", "pitchapi"),
                          (hidden, "Prior Claim", "prior claim", "opta"),
                          (dual, "Pitch Spelling", "pitch spelling", "pitchapi")])
        for provenance in (True, False):
            with patch.object(self.store, "_has_provenance", provenance), self.store._tx_cache():
                for key, expected in (("p_aa0003", (hidden, False, False)), ("p_aa0004", (hidden, False, False)),
                                      ("p_aa0005", (dual, provenance, True))):
                    self.assertEqual(self.store._resolve_entry_with_current("player", key), expected)
                    with patch.object(self.store, "conn", None):
                        self.assertEqual(self.store._resolve_entry_with_current("player", key), expected)
                        self.assertEqual(self.store.resolve("player", key), expected[0])

    def test_unchanged_lineup_accepts_late_spellings_in_one_write(self):
        x = self.db.execute
        self.store.save_references(self.normalize("league", {
            "id": "l_123456", "name": "League", "country_code": "FRA", "season": "2025/2026",
        }))
        edition = x("SELECT id FROM core.competition_seasons").fetchone()[0]
        teams = {"home_team": {"id": "t_123456", "name": "Home"}, "away_team": {"id": "t_abcdef", "name": "Away"}}
        match = {**teams, "id": "m_123456", "status": "finished", "date": "2026-01-01",
                 "score_home": 1, "score_away": 0}
        mid = self.store.save_matches(self.normalize("summary", match, match_id="m_123456"), edition)[0]

        def lineups(with_names):
            players = [{"player_id": f"p_{n:06d}", **({"name": f" Player {n} "} if with_names else {})}
                       for n in range(1, 12)]
            return self.normalize("lineups", {
                **teams, "home": {"starters": players, "subs": []}, "away": {"starters": [], "subs": []},
            }, match_id="m_123456")

        def evidence():
            return x("""SELECT name,normalized,xmin::text,ctid,updated_at FROM core.entity_names
                        WHERE entity_type='player' AND kind='source_spelling' AND source='pitchapi'
                        ORDER BY name""").fetchall()

        class Recorded:
            def __getattr__(recorder, name):
                return getattr(self.db, name)

            def execute(recorder, query, *args, **kwargs):
                if "core.entity_names" in str(query):
                    name_queries.append(str(query))
                return x(query, *args, **kwargs)

        self.assertTrue(self.store.save_family(mid, "lineups", lineups(False)))
        self.assertEqual(evidence(), [])
        # A player whose display name already matches still needs independent evidence.
        x("UPDATE core.players SET name=' Player 1 ' WHERE id=(SELECT entity_id FROM core.provider_ids "
          "WHERE entity_type='player' AND provider='pitchapi' AND provider_key='p_000001')")
        name_queries = []
        store = self.Store(Recorded())
        with self.db.transaction():
            x("SET LOCAL ROLE vega_collect")
            self.assertFalse(store.save_family(mid, "lineups", lineups(True)))
        names = evidence()
        self.assertEqual([(r[0], r[1]) for r in names], sorted((f"Player {n}", f"player {n}") for n in range(1, 12)))
        self.assertEqual(len(name_queries), 1)
        name_queries.clear()
        self.assertFalse(store.save_family(mid, "lineups", lineups(True)))
        self.assertEqual(evidence(), names)
        self.assertLessEqual(len(name_queries), 1)

    def test_known_references_are_read_together_and_never_said_again(self):
        """KR1: the details of one match name the same clubs and players: a second one costs a few statements."""
        x = self.db.execute
        queries = []

        class Recorded:
            def __getattr__(recorder, name):
                return getattr(self.db, name)

            def execute(recorder, query, *args, **kwargs):
                queries.append(str(query))
                return x(query, *args, **kwargs)

        teams = {side: {"id": f"t_{n:06d}", "name": f"Club {n}", "image_url": f"https://img.test/t{n}.png"}
                 for n, side in enumerate(("home_team", "away_team"), 1)}
        refs = lambda count: self.normalize("lineups", {
            **teams,
            "home": {"starters": [{"player_id": f"p_{n:06d}", "name": f"Player {n}", "shirt_number": n,
                                   "image_url": f"https://img.test/{n}.png"} for n in range(1, count + 1)], "subs": []},
            "away": {"starters": [], "subs": []},
        }, match_id="m_123456")
        store = self.Store(Recorded())
        store._has_ml_observations = False

        def save(count):
            queries.clear()
            with self.db.transaction(), store._tx_cache():
                store.references(refs(count))
            return len(queries)

        def held():
            return [x(f"SELECT xmin::text,ctid::text FROM core.{t} ORDER BY ctid").fetchall()
                    for t in ("teams", "players", "assets", "provider_ids", "entity_names")]

        self.assertGreater(save(22), 100)
        before = held()
        self.assertEqual(len(before[1]), 22)
        few, many = save(11), save(22)
        self.assertEqual(held(), before)
        self.assertEqual(few, many, "a statement for each player")
        self.assertLessEqual(many, 12)

    def test_known_references_end_as_one_by_one(self):
        """KR2 to KR9: one batch of every kind of reference leaves the base as entity() alone would."""
        x = self.db.execute
        opta = lambda kind, ident, key: x(
            "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES(%s,'opta',%s,%s)", (kind, key, ident))
        pic = lambda n: f"https://img.test/{n}.png"

        def prepare():
            entity = self.store.entity
            with self.db.transaction():
                entity("competition", "l_000001", {"name": "League", "country_code": "FRA", "image_url": pic("l1")})
                entity("team", "t_000001", {"name": "Same Club", "country_code": "FRA", "image_url": pic("t1")})
                entity("team", "t_000002", {"name": "Opta Club"})
                entity("team", "t_000003", {"name": "Known Opta Club", "country_code": "FRA"})
                for n in (2, 3):
                    opta("team", self.store.resolve("team", f"t_{n:06d}"), f"o_t{n}")
                for n in range(1, 17):
                    entity("player", f"p_{n:06d}", {"name": f"Player {n}", "shirt_number": n, "image_url": pic(n)})
                ids = {n: self.store.resolve("player", f"p_{n:06d}") for n in range(1, 17)}
                opta("player", ids[5], "o_5")                                     # Opta's, known country
                x("UPDATE core.players SET country_code='FRA' WHERE id=%s", (ids[5],))
                opta("player", ids[6], "o_6")                                     # Opta's, no number yet
                x("UPDATE core.players SET shirt_number=NULL WHERE id=%s", (ids[6],))
                opta("player", ids[15], "o_15")                                   # Opta's, nothing new but a spelling
                x("UPDATE core.provider_ids SET is_current=false WHERE provider_key IN ('p_000007','p_000016')")   # retired
                x("UPDATE core.players SET merged_into=%s WHERE id=%s", (ids[1], ids[8]))         # merged player
                entity("coach", "Same Coach", {"name": "Same Coach"})

        def told():
            player = lambda n, **more: ("player", f"p_{n:06d}", None, {"name": f"Player {n}", "shirt_number": n, "image_url": pic(n), **more})
            return [
                ("competition", "l_000001", None, {"name": "League", "country_code": "FRA", "image_url": pic("l1")}),
                ("team", "t_000001", None, {"name": "Same Club", "country_code": "FRA", "image_url": pic("t1")}),
                ("team", "t_000002", None, {"name": "Pitch Club", "country_code": "ESP"}),
                ("team", "t_000003", None, {"name": "Known Pitch Club", "country_code": "FRA"}),
                player(1),
                player(2, name="New Name"),
                player(3, image_url=pic("new")),
                player(4, shirt_number=44),
                player(5, name="Pitch Spelling", shirt_number=55, country_code="BEL"),
                player(6, name="Other Spelling"),
                player(7, name="Retired Name"),
                player(8, name="Merged Name"),
                player(9, name="  "),
                player(10, name=" Player 10 "),
                ("player", "p_000011", None, {}),
                player(12, country_code="ITA"),
                player(13),
                ("player", "p_000014", None, {}),
                player(15, name="Known Spelling"),
                ("player", "p_000016", None, {}),
                player(17),
                ("player", "p_000018", None, {}),
                ("coach", None, "Same Coach", {}),
                ("coach", None, "New Coach", {}),
                ("venue", None, "New Ground", {}),
            ]

        def outcome(one_by_one):
            type(self).db = fresh(DSN, self.db)
            self.store = self.Store(self.db)
            nonlocal x
            x = self.db.execute
            prepare()
            batch = SimpleNamespace(references=[
                SimpleNamespace(entity_type=kind, provider_key=key, natural_name=name, fields=fields)
                for kind, key, name, fields in told()])
            if one_by_one:
                self.store._known_references = lambda items, locked: set()
            self.store._versions.clear()
            with self.db.transaction(), self.store._tx_cache() as frame:
                x("SET LOCAL ROLE vega_collect")
                self.store.references(batch)
                caches = {name: dict(frame[name]) for name in ("resolve", "key_current", "opta", "player_spellings")}
            # A picture's number is left out: each repeated INSERT ... DO NOTHING used one up.
            rows = {table: sorted(map(repr, x(f"SELECT to_jsonb(t) - 'updated_at' - 'photo_asset_id' - 'crest_asset_id' "
                                             f"- 'logo_asset_id'{' - ' + repr('id') if table == 'core.assets' else ''} FROM {table} t").fetchall()))
                    for table in ("core.competitions", "core.teams", "core.players", "core.coaches", "core.venues",
                                  "core.provider_ids", "core.entity_names", "core.assets", "core.countries")}
            rows["pictures"] = x("""SELECT 'player', e.id, a.source_url FROM core.players e JOIN core.assets a ON a.id=e.photo_asset_id
                                    UNION ALL SELECT 'team', e.id, a.source_url FROM core.teams e JOIN core.assets a ON a.id=e.crest_asset_id
                                    UNION ALL SELECT 'competition', e.id, a.source_url FROM core.competitions e JOIN core.assets a ON a.id=e.logo_asset_id
                                    ORDER BY 1, 2""").fetchall()
            return rows, caches, sorted(self.store._versions)

        self.maxDiff = None
        alone, together = outcome(True), outcome(False)
        for old, new in zip(alone, together):
            self.assertEqual(new, old)
        names = x("SELECT count(*) FROM core.entity_names WHERE name IN ('Pitch Spelling','Other Spelling','Pitch Club',"
                  "'Known Pitch Club','Known Spelling')").fetchone()[0]
        self.assertEqual(names, 5)
        self.assertFalse(x("SELECT 1 FROM core.players WHERE name IN ('Retired Name','Merged Name','Pitch Spelling')").fetchone())

    def test_a_reference_changed_while_its_lock_was_awaited_is_read_again(self):
        """KR10: a repair that merges a player while the match waits for its row wins."""
        import threading, time
        with self.db.transaction():
            for n in (1, 2):
                self.store.entity("player", f"p_{n:06d}", {"name": f"Player {n}"})
        ids = [self.store.resolve("player", f"p_{n:06d}") for n in (1, 2)]
        from vega.store import connect_local
        batch = SimpleNamespace(references=[SimpleNamespace(
            entity_type="player", provider_key="p_000002", natural_name=None, fields={"name": "Player 2"})])
        found = []

        def match():
            with connect_local(DSN) as other:
                store = self.Store(other)
                with other.transaction(), store._tx_cache():
                    store.references(batch)
                    found.append((store.resolve("player", "p_000002"), store._cache_get("key_current", ("player", "p_000002"))[1]))

        with self.db.transaction():
            self.db.execute("SELECT 1 FROM core.players WHERE id=%s FOR UPDATE", (ids[1],))
            thread = threading.Thread(target=match)
            thread.start()
            for _ in range(200):
                if self.db.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()[0]:
                    break
                time.sleep(0.02)
            self.db.execute("UPDATE core.players SET merged_into=%s WHERE id=%s", tuple(ids))
        thread.join(20)
        self.assertEqual(found, [(ids[0], False)])

    def test_a_key_moved_while_its_lock_was_awaited_goes_one_by_one(self):
        """KR11: the key now leads to a row that this match never locked: entity() locks it, then writes."""
        import threading, time
        with self.db.transaction():
            for n in (1, 2, 3):
                self.store.entity("player", f"p_{n:06d}", {"name": f"Player {n}"})
        ids = [self.store.resolve("player", f"p_{n:06d}") for n in (1, 2, 3)]
        from vega.store import connect_local
        batch = SimpleNamespace(references=[SimpleNamespace(
            entity_type="player", provider_key=f"p_{n:06d}", natural_name=None, fields={"name": f"Player {n}"}) for n in (2, 3)])
        found = []

        def match():
            with connect_local(DSN) as other:
                store = self.Store(other)
                entity, alone = store.entity, []
                store.entity = lambda kind, key, fields: (alone.append(key), entity(kind, key, fields))[1]
                with other.transaction(), store._tx_cache():
                    store.references(batch)
                    found.append((alone, store.resolve("player", "p_000002")))

        with self.db.transaction():
            self.db.execute("SELECT 1 FROM core.players WHERE id=%s FOR UPDATE", (ids[1],))
            thread = threading.Thread(target=match)
            thread.start()
            for _ in range(200):
                if self.db.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()[0]:
                    break
                time.sleep(0.02)
            self.db.execute("UPDATE core.provider_ids SET is_current=false WHERE provider_key='p_000001'")
            self.db.execute("UPDATE core.provider_ids SET entity_id=%s WHERE provider_key='p_000002'", (ids[0],))
            self.db.execute("UPDATE core.players SET name='Player 2' WHERE id=%s", (ids[0],))
        thread.join(20)
        self.assertEqual(found, [(["p_000002"], ids[0])])

    def test_a_finished_match_queues_its_edition_for_a_score_and_not_for_a_referee(self):
        x = self.db.execute
        self.store.save_references(self.normalize("league", {
            "id": "l_123456", "name": "League", "country_code": "FRA", "season": "2025/2026",
        }))
        edition = x("SELECT id FROM core.competition_seasons").fetchone()[0]

        def save(**cells):
            """The queue and the versions that saving the match again moves."""
            x("DELETE FROM ops.dirty_scopes")
            x("DELETE FROM ops.resource_versions")
            match = {"id": "m_123456", "home_team": {"id": "t_123456", "name": "Home"}, "away_team": {"id": "t_abcdef", "name": "Away"},
                     "status": "finished", "date": "2026-01-01", "score_home": 1, "score_away": 0, **cells}
            self.store.save_matches(self.normalize("summary", match, match_id="m_123456"), edition)
            return (sorted(kind for (kind,) in x("SELECT scope_kind::text FROM ops.dirty_scopes")),
                    sorted(kind for (kind,) in x("SELECT resource_kind::text FROM ops.resource_versions")))

        queued, bumped = ["competition_season", "team_season", "team_season"], ["competition_season", "home", "match", "team", "team"]
        self.assertEqual(save(), (queued, bumped))
        # No aggregate reads a referee or a stadium: the match page has them at once, and the edition is not computed again.
        self.assertEqual(save(referee="R. One"), ([], bumped))
        self.assertEqual(save(referee="R. One"), ([], []))
        self.assertEqual(save(referee="R. One", stadium="Ground"), ([], bumped))
        self.assertEqual(save(referee="R. Two", stadium="Ground", score_home=2), (queued, bumped))
        self.assertEqual(x("SELECT referee_id IS NOT NULL, venue_id IS NOT NULL, home_score FROM core.matches").fetchone(), (True, True, 2))

    def test_transactional_lifecycle(self):
        from vega.store import StoreError

        league = {
            "id": "l_123456",
            "name": "League",
            "country_code": "FRA",
            "season": "2025/2026",
        }
        self.store.save_references(self.normalize("league", league))
        edition = self.db.execute("SELECT id FROM core.competition_seasons").fetchone()[
            0
        ]
        match = {
            "id": "m_123456",
            "home_team": {"id": "t_123456", "name": "Home"},
            "away_team": {"id": "t_abcdef", "name": "Away"},
            "status": "finished",
            "date": "2026-01-01",
            "score_home": 1,
            "score_away": 0,
        }
        batch = self.normalize("summary", match, match_id="m_123456")
        mid = self.store.save_matches(batch, edition)[0]
        rev = lambda: self.db.execute(
            "SELECT revision FROM core.matches WHERE id=%s", (mid,)
        ).fetchone()[0]
        self.assertEqual(self.store.save_matches(batch, edition), [mid])
        r = rev()
        self.assertEqual(self.store.save_matches(batch, edition), [mid])
        self.assertEqual(rev(), r)

        def stats(pid, team, goals):
            return self.normalize(
                "players",
                [
                    {
                        "player": {"id": pid, "name": pid},
                        "team_id": team,
                        "stats": [
                            {
                                "stats": {
                                    "Goals": {
                                        "key": "goals",
                                        "stat": {"type": "integer", "value": goals},
                                    }
                                }
                            }
                        ],
                    }
                ],
                match_id="m_123456",
            )

        one = stats("p_123456", "t_123456", 1)
        self.assertTrue(self.store.save_family(mid, "player_stats", one))
        after = rev()
        self.assertFalse(self.store.save_family(mid, "player_stats", one))
        self.assertEqual(rev(), after)
        # The calculator may already have consumed the first write's scopes.
        self.db.execute(
            "DELETE FROM ops.dirty_scopes WHERE competition_season_id=%s AND scope_kind='player_season'",
            (edition,),
        )
        two = stats("p_abcdef", "t_abcdef", 2)
        self.assertTrue(self.store.save_family(mid, "player_stats", two))
        self.assertEqual(rev(), after + 1)
        rows = self.db.execute(
            "SELECT p.provider_key,s.goals FROM core.player_match_stats s JOIN core.provider_ids p ON p.entity_type='player' AND p.entity_id=s.player_id WHERE s.match_id=%s",
            (mid,),
        ).fetchall()
        self.assertEqual(rows, [("p_abcdef", 2)])
        dirty = self.db.execute(
            "SELECT p.provider_key FROM ops.dirty_scopes d JOIN core.provider_ids p ON p.entity_type='player' AND p.entity_id=d.player_id WHERE d.scope_kind='player_season' ORDER BY p.provider_key"
        ).fetchall()
        self.assertEqual(dirty, [("p_123456",), ("p_abcdef",)])
        with self.assertRaises(self.NormalizationError):
            stats("p_654321", "t_123456", 1.5)
        self.store.record_failure(mid, "player_stats", "INVALID_NUMBER")
        self.assertEqual(
            self.db.execute(
                "SELECT goals FROM core.player_match_stats WHERE match_id=%s", (mid,)
            ).fetchall(),
            [(2,)],
        )
        self.assertEqual(
            self.db.execute(
                "SELECT player_stats FROM core.match_coverage WHERE match_id=%s", (mid,)
            ).fetchone()[0],
            "ok",
        )
        before_recovery = rev()
        self.assertFalse(self.store.save_family(mid, "player_stats", two))
        self.assertEqual(rev(), before_recovery)
        self.assertEqual(
            self.db.execute(
                "SELECT status FROM ops.family_state WHERE match_id=%s AND family='player_stats'",
                (mid,),
            ).fetchone()[0],
            "ok",
        )
        self.store.record_failure(mid, "summary", "TRANSPORT_ERROR")
        self.store.save_matches(batch, edition)
        self.assertEqual(
            self.db.execute(
                "SELECT status FROM ops.family_state WHERE match_id=%s AND family='summary'",
                (mid,),
            ).fetchone()[0],
            "ok",
        )
        player = self.store.resolve("player", "p_abcdef")
        version = self.db.execute(
            "SELECT version FROM ops.resource_versions WHERE resource_kind='player' AND resource_id=%s",
            (player,),
        ).fetchone()[0]
        corrected = stats("p_abcdef", "t_abcdef", 2)
        corrected.references[0].fields["name"] = "Corrected display name"
        self.assertFalse(self.store.save_family(mid, "player_stats", corrected))
        self.assertEqual(rev(), before_recovery)
        self.assertGreater(
            self.db.execute(
                "SELECT version FROM ops.resource_versions WHERE resource_kind='player' AND resource_id=%s",
                (player,),
            ).fetchone()[0],
            version,
        )
        r = rev()
        bad = stats("p_123456", "t_123456", 3)
        bad.rows["core.player_match_stats"][0]["not_a_column"] = 7
        with self.assertRaises(StoreError):
            self.store.save_family(mid, "player_stats", bad)
        self.assertEqual(rev(), r)
        self.assertEqual(
            self.db.execute(
                "SELECT goals FROM core.player_match_stats WHERE match_id=%s", (mid,)
            ).fetchall(),
            [(2,)],
        )
        invalid = stats("p_123456", "t_123456", 4)
        invalid.rows["core.player_match_stats"][0]["player_id"] = None
        with self.assertRaises(psycopg.IntegrityError):
            self.store.save_family(mid, "player_stats", invalid)
        self.assertEqual(rev(), r)
        self.assertEqual(
            self.db.execute(
                "SELECT goals FROM core.player_match_stats WHERE match_id=%s", (mid,)
            ).fetchall(),
            [(2,)],
        )
        self.db.execute(
            "INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('player','pitchapi','p_ffff00',999999)"
        )
        broken_fk = stats("p_ffff00", "t_123456", 5)
        broken_fk.references = [
            ref for ref in broken_fk.references if ref.provider_key != "p_ffff00"
        ]
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.store.save_family(mid, "player_stats", broken_fk)
        self.assertEqual(rev(), r)
        self.assertEqual(
            self.db.execute(
                "SELECT goals FROM core.player_match_stats WHERE match_id=%s", (mid,)
            ).fetchall(),
            [(2,)],
        )
        now = datetime.now(timezone.utc)
        job = self.enqueue(
            self.db,
            "details",
            "player_stats",
            entity_type="match",
            entity_id=mid,
            run_after=now - timedelta(seconds=5),
        )
        leased = self.claim(
            self.db, "details", now=now - timedelta(seconds=4), lease_seconds=1
        )
        with self.assertRaisesRegex(StoreError, "LEASE_LOST"):
            self.store.save_family(
                mid, "player_stats", one, lease=(job, leased["lease_token"])
            )
        with self.assertRaisesRegex(StoreError, "LEASE_LOST"):
            self.store.record_failure(
                mid,
                "player_stats",
                "TRANSPORT_ERROR",
                lease=(job, leased["lease_token"]),
            )
        self.assertEqual(rev(), r)
        self.assertEqual(
            self.db.execute(
                "SELECT goals FROM core.player_match_stats WHERE match_id=%s", (mid,)
            ).fetchall(),
            [(2,)],
        )

        recovered = self.claim(
            self.db, "details", now=datetime.now(timezone.utc), lease_seconds=120
        )
        from vega.normalize import NormalizedFamily

        other_match = dict(match, id="m_654321", date="2026-02-01")
        other_id = self.store.save_matches(
            self.normalize("summary", other_match, match_id="m_654321"), edition
        )[0]
        for target, family, payload in (
            (other_id, "player_stats", one),
            (mid, "events", NormalizedFamily()),
        ):
            with self.assertRaisesRegex(StoreError, "LEASE_LOST"):
                self.store.save_family(
                    target, family, payload, lease=(job, recovered["lease_token"])
                )
            with self.assertRaisesRegex(StoreError, "LEASE_LOST"):
                self.store.record_failure(
                    target,
                    family,
                    "TRANSPORT_ERROR",
                    lease=(job, recovered["lease_token"]),
                )
        self.assertTrue(
            self.store.save_family(
                mid, "player_stats", one, lease=(job, recovered["lease_token"])
            )
        )
        self.assertEqual(
            self.db.execute(
                "SELECT state FROM ops.fetch_jobs WHERE id=%s", (job,)
            ).fetchone()[0],
            "done",
        )
        combined = NormalizedFamily(
            rows={
                "core.player_match_stats": one.rows["core.player_match_stats"]
                + two.rows["core.player_match_stats"]
            },
            references=one.references + two.references,
        )
        self.assertTrue(self.store.save_family(mid, "player_stats", combined))
        ordered = rev()
        combined.rows["core.player_match_stats"].reverse()
        self.assertFalse(self.store.save_family(mid, "player_stats", combined))
        self.assertEqual(rev(), ordered)

    def test_retired_keys_freshness_postponed_rewind_and_save_family(self):
        with self.db.transaction():
            self.store.season("2025/2026")
            self.db.execute(
                "INSERT INTO core.countries(code, name_fr) VALUES ('ENG', 'ENG') ON CONFLICT DO NOTHING"
            )
            c_epl = self.store.entity(
                "competition", "l_r2epl", {"name": "Premier League", "country_code": "ENG", "kind": "league", "tier": 1}
            )
            ed_epl, _ = self.store.edition(c_epl, "2025/2026")
            tid = self.store.entity("team", "t_r2ars", {"name": "Arsenal", "country_code": "ENG", "is_national": False})
            t_che = self.store.entity("team", "t_r2che", {"name": "Chelsea", "country_code": "ENG", "is_national": False})
            pid = self.store.entity("player", "p_r2sak", {"name": "Bukayo Saka", "shirt_number": 7})
            mid = self.db.execute(
                """INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id,
                                            home_score, away_score, source)
                   VALUES (%s, 2025, '2025-11-26', 'finished', %s, %s, 3, 1, 'pitchapi') RETURNING id""",
                (ed_epl, tid, t_che),
            ).fetchone()[0]
            self.db.execute(
                "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match','pitchapi','m_r2ac1',%s,true)",
                (mid,),
            )
            self.db.execute("INSERT INTO core.match_coverage(season_id, match_id) VALUES (2025, %s)", (mid,))
            self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('player','pitchapi','p_exp99',%s,false)", (pid,))
            self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('team','pitchapi','t_exp99',%s,false)", (tid,))
            self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match','pitchapi','m_exp99',%s,false)", (mid,))

        # Retired PitchAPI player & team keys resolve without overwriting core entities.
        with self.db.transaction():
            self.assertEqual(self.store.entity("player", "p_exp99", {"name": "Obsolete Source Profile", "height_cm": 199}), pid)
            self.assertEqual(self.store.entity("team", "t_exp99", {"name": "Obsolete Team Name"}), tid)
        self.assertEqual(self.db.execute("SELECT name, height_cm FROM core.players WHERE id=%s", (pid,)).fetchone(), ("Bukayo Saka", None))
        self.assertEqual(self.db.execute("SELECT name FROM core.teams WHERE id=%s", (tid,)).fetchone(), ("Arsenal",))

        def _write_match(data):
            return self.store.save_matches(
                SimpleNamespace(rows={"core.matches": [data]}, references=[], unknown_paths=[], coverage="ok"),
                ed_epl,
            )

        with self.db.transaction():
            self.db.execute("UPDATE core.matches SET match_date='2025-12-02', status='postponed', home_score=NULL, away_score=NULL, first_finished_at=NULL WHERE id=%s", (mid,))
        self.assertEqual(_write_match({"id": "m_exp99", "status": "finished"}), [mid])
        self.assertEqual(self.db.execute("SELECT status::text FROM core.matches WHERE id=%s", (mid,)).fetchone()[0], "postponed")
        self.assertEqual(self.db.execute("SELECT provider_key FROM core.provider_ids WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s AND is_current", (mid,)).fetchone()[0], "m_r2ac1")

        self.assertEqual(_write_match({"id": "m_exp99", "status": "finished", "match_date": "2025-09-01"}), [mid])
        self.assertEqual(self.db.execute("SELECT status::text FROM core.matches WHERE id=%s", (mid,)).fetchone()[0], "postponed")

        self.assertEqual(_write_match({"id": "m_r2ac1", "status": "in_play", "match_date": "2025-09-01"}), [mid])
        self.assertEqual(self.db.execute("SELECT match_date, status::text FROM core.matches WHERE id=%s", (mid,)).fetchone(), (date(2025, 12, 2), "postponed"))
        self.assertEqual(_write_match({"id": "m_r2ac1", "status": "finished"}), [mid])
        self.assertEqual(self.db.execute("SELECT match_date, status::text FROM core.matches WHERE id=%s", (mid,)).fetchone(), (date(2025, 12, 2), "postponed"))

        self.assertEqual(_write_match({"id": "m_r2ac1", "status": "finished", "match_date": "2025-12-10", "home_score": 2, "away_score": 0}), [mid])
        self.assertEqual(self.db.execute("SELECT match_date, status::text, home_score, away_score FROM core.matches WHERE id=%s", (mid,)).fetchone(), (date(2025, 12, 10), "finished", 2, 0))

        with self.db.transaction():
            m_ret_only = self.db.execute(
                "INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id, source) VALUES (%s, 2025, '2025-12-12', 'finished', %s, %s, 'pitchapi') RETURNING id",
                (ed_epl, tid, t_che),
            ).fetchone()[0]
            self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match','pitchapi','m_retonly99',%s,false)", (m_ret_only,))
        self.assertFalse(
            self.store.save_family(
                m_ret_only,
                "shots",
                SimpleNamespace(rows={"core.shots": []}, references=[], unknown_paths=[], coverage="ok"),
            )
        )
