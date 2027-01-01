"""A league match held twice becomes one (docs/audits/2026-12-26/FAILURE_MODES_LEAGUE_MATCH_DOUBLES.md, LD-1 to LD-16).

A disposable PostgreSQL 18, the collector's and the calculator's own roles, the store that reads the calendars, and the
calculations that write about every match. Written before the code."""

import contextlib
from datetime import date, timedelta
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

try:
    import psycopg
except ImportError:
    psycopg = None

import test_club_doubles as clubs  # noqa: E402
from template_base import fresh, is_disposable_local_dsn  # noqa: E402

DSN = os.environ.get("VEGA_V2_PANNADATA_E2E_DSN") or os.environ.get("VEGA_V2_PANNA_TEST_DSN")
SEASON = 2026
STATE = ("SELECT id, match_date::text, status::text, home_score, away_score, home_score_ht, revision, updated_at FROM core.matches ORDER BY id",
         "SELECT provider::text, provider_key, entity_id, is_current FROM core.provider_ids WHERE entity_type = 'match' ORDER BY 1, 2",
         "SELECT old_match_id, match_id FROM core.match_redirects ORDER BY 1")


@unittest.skipUnless(psycopg and DSN and is_disposable_local_dsn(DSN), "requires a disposable local PostgreSQL 18 (VEGA_V2_PANNADATA_E2E_DSN)")
class Base(unittest.TestCase):
    def setUp(self):
        self.db = fresh(DSN)
        self.db.autocommit = True
        self.addCleanup(self.db.close)
        self.x("INSERT INTO core.countries(code) VALUES ('KSA') ON CONFLICT DO NOTHING")
        self.x("INSERT INTO core.seasons(id, label) VALUES (%s, '2026/2027') ON CONFLICT DO NOTHING", SEASON)
        self.x("SELECT core.ensure_season_partitions(%s)", SEASON)
        self.keys = 0

    def x(self, query, *values):
        return self.db.execute(query, values or None)

    def one(self, query, *values):
        found = self.x(query, *values).fetchone()
        return found and found[0]

    def league(self, name="Pro League", clubs=6, kind=None, cup_key=None):
        """(edition, its clubs). PitchAPI gives most leagues no kind."""
        comp = self.one("INSERT INTO core.competitions(name, country_code, kind) VALUES (%s, 'KSA', %s) RETURNING id", name, kind)
        self.key("competition", "pitchapi", comp)
        edition = self.one("INSERT INTO core.competition_seasons(competition_id, season_id, native_label, cup_key) VALUES (%s, %s, '2026/2027', %s) RETURNING id",
                           comp, SEASON, cup_key)
        teams = [self.one("INSERT INTO core.teams(name, country_code) VALUES (%s, 'KSA') RETURNING id", f"{name} {i}") for i in range(clubs)]
        for team in teams:
            self.key("team", "pitchapi", team)
        return edition, teams

    def key(self, kind, provider, entity, current=True):
        self.keys += 1
        name = f"{kind[0]}_{self.keys:06d}" if provider == "pitchapi" else f"o{self.keys}"
        self.x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES (%s, %s, %s, %s, %s)", kind, provider, name, entity, current)
        return name

    def round(self, edition, name, stage="regular"):
        return self.one("""INSERT INTO core.rounds(competition_season_id, name, stage) VALUES (%s, %s, %s)
                           ON CONFLICT (competition_season_id, name) DO UPDATE SET stage = EXCLUDED.stage RETURNING id""", edition, name, stage)

    def match(self, edition, home, away, day, status="finished", score=(1, 0), by="pitchapi", round=None, ht=None):
        """`by`: whose match it is, « pitchapi », « opta » or « both »."""
        home_score, away_score = score if status in ("finished", "awarded") else (None, None)
        found = self.one(
            """INSERT INTO core.matches(competition_season_id, season_id, match_date, home_team_id, away_team_id, status, home_score, away_score,
                                        home_score_ht, away_score_ht, round_id, source, first_finished_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s = 'finished' THEN now() END) RETURNING id""",
            edition, SEASON, day, home, away, status, home_score, away_score, *(ht or (None, None)), round and self.round(edition, *([round] if isinstance(round, str) else round)),
            "opta" if by == "opta" else "pitchapi", status)
        for provider in ("pitchapi", "opta") if by == "both" else (by,):
            self.key("match", provider, found)
        return found

    def once(self, edition, teams, day=date(2026, 9, 4), **more):
        """Every club at home to every other once, three matches a week: {(host, guest): match}."""
        games = [(h, a) for h in teams for a in teams if h != a]
        return {(h, a): self.match(edition, h, a, day + timedelta(days=7 * (i // 3)), **more) for i, (h, a) in enumerate(games)}

    def settle(self, dry_run=False):
        from vega.panna.fixture_doubles import settle_fixture_doubles
        with psycopg.connect(DSN, autocommit=True) as calc, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            calc.execute("SET ROLE vega_calc")
            self.x("SET ROLE vega_collect")
            try:
                return settle_fixture_doubles(self.db, calc, dry_run=dry_run)
            finally:
                self.x("RESET ROLE")

    def state(self):
        return [self.x(query).fetchall() for query in STATE]

    def ids(self, edition):
        return {i for (i,) in self.x("SELECT id FROM core.matches WHERE competition_season_id = %s", edition)}

    def assertGone(self, gone, stays):
        """The row left, its address and its keys lead to the one that stays."""
        self.assertIsNone(self.one("SELECT 1 FROM core.matches WHERE id = %s", gone), "the row is still there")
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", gone), stays)
        self.assertEqual(self.one("SELECT api.internal_id('match', %s)", f"m_v{gone:07d}"), stays)

    def assertNothing(self, edition):
        before = self.state()
        done = self.settle()
        self.assertEqual((done["found"], done["merged"]), (0, 0), done)
        self.assertEqual(self.state(), before)
        return done


class KnockoutTimes(Base):
    def test_incomplete_replays_cannot_cancel_a_known_decider(self):
        from vega.panna.reconcile import reconcile_matches

        ed, (home, away) = self.league("Returns Cup", 2, kind="cup")
        comp = self.one("SELECT competition_id FROM core.competition_seasons WHERE id=%s", ed)
        key = self.key("competition", "opta", comp)
        h, a = self.key("team", "opta", home), self.key("team", "opta", away)
        for i, (prior, received, missing, score) in enumerate([
            ((0, 0), (0, None), None, (1, 1)),
            ((0, 0), (None, 0), None, (1, 1)),
            ((0, None), (0, 0), None, (1, 1)),
            ((1, 0), (0, 0), None, (1, 1)),
            ((0, 0), (2, 0), None, (1, 1)),
            ((0, 0), (0, 0), "away_score_90", (1, 1)),
            ((0, 0), (0, 0), "home_score_et", (1, 1)),
            ((0, 0), (0, 0), "away_penalty_score", (1, 1)),
            ((0, 0), (None, 0), None, (0, 0)),  # a genuine change to the known regulation result
            ((1, 1), (None, 0), None, (0, 0)),
            ((1, 1), (None, None), None, (0, 0)),
        ]):
            with self.subTest(prior=prior, received=received, missing=missing, score=score):
                day = date(SEASON, 1, 10) + timedelta(days=31 * i)
                mid = self.match(ed, home, away, day, score=(2, 2), ht=prior)
                match = self.key("match", "opta", mid)
                self.x("""UPDATE core.matches SET source='opta', home_score_90=1,away_score_90=1,
                          home_score_et=2,away_score_et=2,home_penalty_score=4,away_penalty_score=3 WHERE id=%s""", mid)
                if missing:
                    self.x(f"UPDATE core.matches SET {missing}=NULL WHERE id=%s", mid)
                query = """SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et,
                                  home_penalty_score,away_penalty_score FROM core.matches WHERE id=%s"""
                expected = self.x(query, mid).fetchone() if score == (1, 1) else (*score, *(None,) * 6)
                fx = dict(match_id=match, competition=key, season_id=SEASON, season_raw=f"{SEASON}/{SEASON+1}",
                          match_date=day, match_status="Played", home_team_id=h, away_team_id=a,
                          home_team="A", away_team="B", attendance=None, home_score=score[0], away_score=score[1],
                          home_score_ht=received[0], away_score_ht=received[1])
                for _ in range(2):
                    with self.db.transaction():
                        reconcile_matches(self.db, [fx], {key: comp}, {h: home, a: away}, {SEASON})
                    self.assertEqual(self.x(query, mid).fetchone(), expected)
                    if score == (0, 0) and prior == (1, 1):
                        self.assertEqual(self.x("SELECT home_score_ht,away_score_ht FROM core.matches WHERE id=%s",
                                                mid).fetchone(), (None, None))

    def test_a_pitch_calendar_key_alone_is_not_an_independent_extra_time_result(self):
        from vega.panna.reconcile import reconcile_matches

        ed, (home, away) = self.league("Playoff Cup", 2, kind="cup")
        competition = self.one("SELECT competition_id FROM core.competition_seasons WHERE id=%s", ed)
        key = self.key("competition", "opta", competition)
        h, a = self.key("team", "opta", home), self.key("team", "opta", away)
        for n, (initial, correction, half, expected) in enumerate([
            (None, (1, 1), (0, 0), (1, 1, None, None, None, None, 0, 0)),
            ((2, 1), (1, 1), (0, 0), (2, 1, 1, 1, None, None, 0, 0)),
            ((2, 2), (2, 2), (2, 0), (2, 2, 1, 1, 2, 2, None, None)),
        ]):
            day = date(SEASON, 3, 1) + timedelta(days=30 * n)
            mid = self.match(ed, home, away, day, status="finished" if initial else "not_started", score=initial)
            match = self.key("match", "opta", mid)
            if initial == (2, 2):
                self.x("UPDATE core.matches SET home_score_90=1,away_score_90=1,home_score_et=2,away_score_et=2 WHERE id=%s", mid)
            fx = dict(match_id=match, competition=key, season_id=SEASON, season_raw=f"{SEASON}/{SEASON+1}",
                      match_date=day, match_status="Played", home_team_id=h, away_team_id=a,
                      home_team="A", away_team="B", attendance=None)
            with self.subTest(initial=initial):
                for score in ([(2, 1)] if initial is None else []) + [correction, correction]:
                    body = dict(fx, home_score=score[0], away_score=score[1], home_score_ht=half[0], away_score_ht=half[1])
                    with self.db.transaction():
                        reconcile_matches(self.db, [body], {key: competition}, {h: home, a: away}, {SEASON})
                    if score == correction:
                        self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,
                                                          away_score_et,home_score_ht,away_score_ht FROM core.matches WHERE id=%s""",
                                                mid).fetchone(), expected)

    def test_equal_finals_do_not_justify_mixing_halves_of_different_scores(self):
        from vega.panna.reconcile import repair_duplicate_entities

        ed, teams = self.league("Cup", 2, kind="cup")
        for i, (left, right) in enumerate([
            (dict(home_score_90=1), dict(away_score_90=0)),
            (dict(home_penalty_score=4), dict(away_penalty_score=4)),
            (dict(home_score_ht=2, away_score_ht=0),
             dict(home_score_90=1, away_score_90=1, home_score_et=2, away_score_et=2)),
            (dict(home_penalty_score=4, away_penalty_score=3),
             dict(home_score_et=2, away_score_et=2, home_score_90=1, away_score_90=0)),
            ({}, dict(home_score_90=1, away_score_90=1, home_score_et=2, away_score_et=2)),
        ]):
            day = date(SEASON, 3, 1) + timedelta(days=30 * i)
            a = self.match(ed, *teams, day, score=(2, 2), by="opta")
            b = self.match(ed, *teams, day, score=(2, 2))
            for mid, fields in ((a, left), (b, right)):
                for column, value in fields.items():
                    self.x(f"UPDATE core.matches SET {column}=%s WHERE id=%s", value, mid)
        expected = [(a, b)]
        for dry in (True, False):
            with psycopg.connect(DSN, autocommit=True) as calc:
                report = repair_duplicate_entities(self.db, dry_run=dry, calc_conn=calc)
            with self.subTest(dry=dry):
                self.assertEqual([(p["dup_mid"], p["canon_mid"]) for p in report["sample_matches"]], expected)
        self.assertEqual(self.x("SELECT old_match_id,match_id FROM core.match_redirects ORDER BY 1").fetchall(), expected)
        self.assertEqual(self.x("""SELECT home_score,away_score,home_score_90,away_score_90,home_score_et,away_score_et
                                  FROM core.matches WHERE id=%s""", b).fetchone(), (2, 2, 1, 1, 2, 2))

    def test_only_a_regulation_result_can_be_the_baseline_for_another_feeds_extra_time(self):
        from vega.panna.reconcile import repair_duplicate_entities

        ed, teams = self.league("Final Cup", 2, kind="cup")
        squads = [(team, self.one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", f"Player {team} {num}"))
                  for team in teams for num in range(6)]
        good = []
        for day, (old_extra, new_extra) in enumerate([
            (None, (2, 2)), ((1, 1), None), ((1, None), None), (None, (3, 3)), (None, None),
            (None, (3, 2)), (None, (4, 4)),
        ], 1):
            date_played = date(SEASON, 3, day)
            a = self.match(ed, *teams, date_played, score=(1, 1), by="opta", ht=(0, 0))
            b = self.match(ed, *teams, date_played, score=new_extra if day >= 6 else (2, 2), ht=(0, 0))
            if old_extra is None and new_extra == (2, 2):
                good.append((a, b))
            if old_extra is None and new_extra is None:
                self.x("UPDATE core.matches SET home_penalty_score=4,away_penalty_score=3 WHERE id=%s", a)
            if new_extra == (3, 2):
                self.x("UPDATE core.matches SET home_penalty_score=4,away_penalty_score=3 WHERE id=%s", b)
            if new_extra == (4, 4):
                self.x("UPDATE core.matches SET home_score_90=1 WHERE id=%s", a)
            for mid, pair in [(a, old_extra), (b, new_extra)]:
                if pair:
                    self.x("UPDATE core.matches SET home_score_et=%s, away_score_et=%s WHERE id=%s", *pair, mid)
                for team, player in squads:
                    self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                              VALUES (%s, %s, %s, %s, true)""", SEASON, mid, team, player)
        before = self.state()
        proposed = repair_duplicate_entities(self.db, dry_run=True)
        self.assertEqual(self.state(), before)
        self.assertEqual([(p["dup_mid"], p["canon_mid"]) for p in proposed["sample_matches"]], good)


class ReplacedTies(Base):
    """The correction to a domestic cup draw must never withdraw a recorded result."""

    def draw(self):
        day = date.today() - timedelta(days=30)
        ed, teams = self.league("Slovenian Cup", 9, kind="cup")
        comp = self.one("SELECT competition_id FROM core.competition_seasons WHERE id=%s", ed)
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  VALUES ('competition','opta','Slovenian_Cup',%s)""", comp)
        played = self.match(ed, *teams[:2], day, by="opta")
        wrong = self.match(ed, teams[0], teams[2], day, "canceled", by="opta")
        return ed, teams, day, wrong, played

    def test_removing_an_unplayed_draw_keeps_the_partial_table_and_updates_its_versions(self):
        from vega import calculator
        from vega.panna.replaced_ties import settle_replaced_ties

        edition, teams, _, _, played = self.draw()
        unseen = teams[-1]
        self.x("""INSERT INTO agg.standings(competition_season_id, team_id, played, points)
                  VALUES (%s,%s,7,7)""", edition, unseen)
        with psycopg.connect(DSN, autocommit=True) as calc:
            calc.execute("SET ROLE vega_calc")
            self.x("SET ROLE vega_collect")
            try:
                self.assertEqual(settle_replaced_ties(self.db)["removed"], 1)
                self.assertEqual(settle_replaced_ties(self.db)["removed"], 0)
                calculator.process_dirty(calc)
            finally:
                self.x("RESET ROLE")
        self.assertEqual(self.ids(edition), {played})
        self.assertEqual(self.x("""SELECT played, points FROM agg.standings
                                   WHERE competition_season_id=%s AND team_id=%s""", edition, unseen).fetchall(), [(7, 7)])
        changed = set(self.x("SELECT resource_kind::text,resource_id FROM ops.resource_versions"))
        self.assertTrue({("home", 1), ("competition_season", edition), ("team", teams[0]), ("team", teams[2])} <= changed)

    def test_an_international_qualifier_is_not_a_replaced_domestic_draw(self):
        from vega.panna.replaced_ties import replaced, settle_replaced_ties
        ed, teams, day, wrong, played = self.draw()
        self.x("UPDATE core.provider_ids SET provider_key='Asian_Cup_Qualifiers' WHERE provider_key='Slovenian_Cup'")
        tie = dict(fx={"competition": "Asian_Cup_Qualifiers"}, ed_id=ed, mday=day, htid=teams[0], hs_ht=None, as_ht=None)
        self.assertFalse(replaced([dict(tie, opta_mid="c", atid=teams[2], hs=None, as_=None, status="canceled"),
                                   dict(tie, opta_mid="p", atid=teams[1], hs=1, as_=0, status="finished")]))
        self.assertEqual(settle_replaced_ties(self.db)["removed"], 0)
        self.assertEqual(self.ids(ed), {wrong, played})

    def test_only_real_replacements_can_retire_empty_ties(self):
        from vega.panna.replaced_ties import settle_replaced_ties
        ed, teams, day, wrong, played = self.draw()
        partial = self.match(ed, teams[0], teams[3], day, "canceled", by="opta", ht=(0, 0))
        shared = self.match(ed, teams[0], teams[4], day, "not_started", by="both")
        self.x("UPDATE core.matches SET source='opta' WHERE id=%s", shared)
        retired = self.match(ed, teams[0], teams[5], day, "not_started", by="opta")
        self.x("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND entity_id=%s", retired)
        self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'summary','opta')", retired)
        self.match(ed, teams[6], teams[7], day, score=(None, None), by="opta")
        uncertain = self.match(ed, teams[6], teams[8], day, "not_started", by="opta")
        before = self.ids(ed)
        dry = settle_replaced_ties(self.db, dry_run=True)
        self.assertEqual(self.ids(ed), before)
        self.assertEqual([x['match'] for x in dry['held']], [shared])
        done = settle_replaced_ties(self.db)
        self.assertEqual(self.ids(ed), before - {wrong}, (partial, shared, retired, uncertain, done))
        self.assertTrue(self.one("SELECT 1 FROM ops.family_provenance WHERE match_id=%s", retired))
        self.assertEqual((dry["matches"], dry["held"]), (done["matches"], done["held"]))
        self.assertEqual(done["removed"], 1)

    def test_result_arriving_between_discovery_and_snapshot_survives(self):
        from vega.panna import replaced_ties
        ed, teams, day, wrong, played = self.draw()
        read = replaced_ties.snapshot.of_matches
        def arrived(*args):
            self.x("UPDATE core.matches SET status='finished', home_score=1, away_score=2 WHERE id=%s", wrong)
            return read(*args)
        with patch.object(replaced_ties.snapshot, "of_matches", arrived):
            result = replaced_ties.settle_replaced_ties(self.db)
        self.assertEqual(result["removed"], 0)
        self.assertEqual(self.ids(ed), {wrong, played})

    def test_only_the_draws_own_native_registration_can_follow_a_withdrawal(self):
        from vega.panna.identity_guard import IdentityChanged, baseline_report, check_snapshot, require_preserved
        from vega.panna.replaced_ties import settle_replaced_ties

        ed, teams, day, wrong, played = self.draw()
        baseline_report(self.db, create=True)
        self.x("SET ROLE vega_collect")
        try:
            require_preserved(self.db)
            drawn = self.match(ed, teams[0], teams[3], day, "not_started", by="opta")
            canceled = self.match(ed, teams[0], teams[4], day, "canceled", by="opta")
            self.x("RESET vega.native_identity_batch")
            registered = "SELECT provider_key, entity_id, batch, retired_at FROM ops.native_identity_additions ORDER BY provider_key"
            before = self.x(registered).fetchall()
            self.assertEqual({row[1] for row in before}, {drawn, canceled})
            dispute = """INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                         VALUES ('match','opta',%s,'Draw','{}','MATCH_LINK_CONFLICT')"""
            with self.subTest(stage="pending"), self.db.transaction(force_rollback=True):
                self.x(dispute, before[0][0])
                held = settle_replaced_ties(self.db)["held"]
                self.assertEqual([r["match"] for r in held], [before[0][1]])
            dry = settle_replaced_ties(self.db, dry_run=True)
            self.assertEqual(self.ids(ed), {drawn, canceled, wrong, played})
            done = settle_replaced_ties(self.db)
            self.assertEqual((dry["held"], done["held"], done["removed"]), ([], [], 3))
            self.assertEqual(self.ids(ed), {played})
            self.assertEqual(self.x(registered).fetchall(), before)
            self.assertEqual(self.one("""SELECT count(*) FROM ops.identity_corrections
                                         WHERE entity_type='match' AND provider='opta' AND actor='replaced-ties'
                                           AND entity_id IS NULL AND is_current IS NULL"""), 3)
            self.assertEqual(settle_replaced_ties(self.db)["removed"], 0)
            report = require_preserved(self.db)
            self.assertEqual((report["batch_keys_lost"], report["batch_losses"], report["drift"]), (0, 0, False))
        finally:
            self.x("RESET ROLE")

        # A later approval changes what is expected. Losing the key without approval also remains an error.
        self.x("RESET vega.native_identity_batch")
        with self.subTest(stage="later dispute"), self.db.transaction(force_rollback=True):
            self.x(dispute, before[0][0])
            self.assertEqual(check_snapshot(self.db)["batch_losses"], 1)
        for superseded in (True, False):
            with self.subTest(superseded=superseded):
                if superseded:
                    self.x("""INSERT INTO ops.identity_corrections(entity_type,provider,provider_key,entity_id,is_current,actor)
                              VALUES ('match','opta',%s,%s,true,'review')""", before[0][0], played)
                else:
                    self.x("DELETE FROM ops.identity_corrections WHERE provider_key=%s", before[0][0])
                with self.assertRaises(IdentityChanged) as stopped:
                    require_preserved(self.db)
                lost = stopped.exception.report
                self.assertEqual((lost["batch_keys_lost"], lost["batch_losses"]), (1, 1))

    def test_a_retired_moved_or_unrelated_registration_still_protects_the_draw(self):
        from vega.panna.replaced_ties import settle_replaced_ties

        ed, teams, day, wrong, played = self.draw()
        key = self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type='match' AND entity_id=%s", wrong)
        for owner, provider, name, retired in ((wrong, "opta", key, True), (played, "opta", key, False),
                                                (wrong, "opta", "other", False), (wrong, "pitchapi", key, False)):
            with self.subTest(owner=owner, provider=provider, name=name), self.db.transaction(force_rollback=True):
                self.x("""INSERT INTO ops.native_identity_additions(entity_type,provider,provider_key,entity_id,batch,retired_at)
                          VALUES ('match',%s,%s,%s,gen_random_uuid(),CASE WHEN %s THEN now() END)""", provider, name, owner, retired)
                self.x("SET LOCAL ROLE vega_collect")
                result = settle_replaced_ties(self.db)
                self.assertEqual(result["removed"], 0)
                self.assertEqual([x["match"] for x in result["held"]], [wrong])
                self.assertEqual(self.ids(ed), {wrong, played})

    def test_the_reverse_result_cannot_move_into_the_draw_after_the_final_check(self):
        from vega.panna import replaced_ties

        ed, teams, day, wrong, played = self.draw()
        reverse = self.match(ed, teams[2], teams[0], day + timedelta(days=1))
        remove = replaced_ties.snapshot.remove
        moves = []
        with psycopg.connect(DSN, autocommit=True) as writer:
            writer.execute("SET ROLE vega_collect")
            def correct(*args, **kwargs):
                with writer.transaction():
                    if writer.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",)).fetchone()[0]:
                        writer.execute("UPDATE core.matches SET match_date=%s WHERE id=%s", (day, reverse))
                        moves.append(reverse)
                return remove(*args, **kwargs)

            with patch.object(replaced_ties.snapshot, "remove", correct):
                done = replaced_ties.settle_replaced_ties(self.db)
            self.assertEqual(moves, [])
            self.assertTrue(writer.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{ed}",)).fetchone()[0])
        self.assertEqual(done["removed"], 1)
        self.assertEqual(self.ids(ed), {played, reverse})


class ExternalHolds(Base):
    """A second source may confirm a result without resolving another source's dispute."""

    def setUp(self):
        from tempfile import TemporaryDirectory

        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.edition, teams = self.league("Liga MX", 4)
        self.teams = teams
        self.days = [date(SEASON, 10, d) for d in (1, 7)]
        self.matches = [self.match(self.edition, *teams[i*2:i*2+2], day, by="opta") for i, day in enumerate(self.days)]

    def hold(self, kind, key, *owners, provider="pitchapi", status="pending", db=None):
        (db or self.db).execute("""
            INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,reason,status,candidate_entity_ids)
            VALUES (%s,%s,%s,'External claim','ownership',%s,%s)
        """, (kind, provider, key, status, list(owners)))

    def load(self, provider, *, shots=None, db=None, reports=None):
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna import ingest

        fb = provider == "fbref"
        table = "metadata" if shots is None else "shots"
        path = self.root / (("" if fb else "understat_") + table + ".parquet")
        rows = []
        for i, day in enumerate(self.days):
            row = {provider + "_id": f"game-{i}"}
            if shots is None:
                row.update(season=f"{SEASON}-{SEASON+1}", match_date=day.isoformat(),
                           home_team=f"Liga MX {2*i}", away_team=f"Liga MX {2*i+1}",
                           home_team_id=f"h{i}", away_team_id=f"a{i}", home_score=1, away_score=0, home_xg=1.5)
            else:
                row.update(minute=shots, x_g=0.1, player="Example", is_home=True,
                           id=str(shots), outcome="Saved", result="SavedShot")
            rows.append(row)
        if reports:
            rows = reports(rows)
        pq.write_table(pa.Table.from_pylist(rows), path)
        conn = db or self.db
        with conn.transaction():
            conn.execute("SET LOCAL ROLE vega_collect")
            conn.execute("SELECT set_config('vega.native_identity_batch',gen_random_uuid()::text,true)")
            return (ingest.load_fbref_asset if fb else ingest.load_understat_asset)(conn, path.name, path)

    def owners(self, provider, kind="match"):
        return {mid for mid, in self.x("""SELECT entity_id FROM core.provider_ids
            WHERE provider=%s AND entity_type=%s AND is_current""", provider, kind)}

    def test_disputed_match_cannot_anchor_new_matches_clubs_or_stats(self):
        held, clear = self.matches
        self.hold("match", "review", held)
        for provider in ("fbref", "understat"):
            with self.subTest(provider):
                self.load(provider)
                self.assertEqual(self.owners(provider), {clear})
                self.assertEqual(self.owners(provider, "team"), set(self.teams[2:]))
        self.assertEqual(self.x("SELECT match_id FROM core.understat_match_stats").fetchall(), [(clear,)])

    def test_blocked_club_is_not_claimed_on_an_undisputed_match(self):
        self.hold("team", "review", self.teams[0])
        self.hold("team", "a0", provider="fbref", status="ignored")
        self.load("fbref")
        self.assertEqual(self.owners("fbref", "team"), set(self.teams[2:]))
        self.assertEqual(self.owners("fbref"), set(self.matches))

    def test_ignored_match_key_is_local_to_its_source_and_does_not_abort_the_file(self):
        self.hold("match", "game-0", provider="understat", status="ignored")
        for provider in ("fbref", "understat"):
            self.load(provider)
        self.assertEqual(self.owners("fbref"), set(self.matches))
        self.assertEqual(self.owners("understat"), {self.matches[1]})

    def test_dispute_after_binding_preserves_prior_shots_and_does_not_refill_stats(self):
        for provider in ("fbref", "understat"):
            self.load(provider)
            self.assertEqual(self.load(provider, shots=12), (2, 2))
        self.hold("match", "review", self.matches[0])
        self.x("DELETE FROM core.understat_match_stats")
        for provider in ("fbref", "understat"):
            with self.subTest(provider):
                self.load(provider)
                result = self.load(provider, shots=77)
                self.assertEqual(self.owners(provider), set(self.matches))
                self.assertEqual(self.x(f"SELECT match_id,minute::integer FROM core.{provider}_shots ORDER BY match_id").fetchall(),
                                 list(zip(self.matches, (12, 77))))
                self.assertEqual(result, (2, 1))
        self.assertEqual(self.x("SELECT match_id FROM core.understat_match_stats").fetchall(), [(self.matches[1],)])

    def test_dispute_does_not_make_another_candidate_unique(self):
        other = self.match(self.edition, *self.teams[:2], self.days[0] + timedelta(days=1))
        self.hold("match", "review", other)
        self.load("fbref")
        self.assertEqual(self.owners("fbref"), {self.matches[1]})

    def test_a_late_dispute_protects_the_old_shots_and_stops_a_new_claim(self):
        self.load("fbref")
        self.load("fbref", shots=12)
        db, hold, matches = self.db, self.hold, self.matches
        with psycopg.connect(DSN, autocommit=True) as concurrent:
            class Changed:
                def __init__(self, lock, owner):
                    self.lock, self.owner, self.changed = lock, owner, False

                def __getattr__(self, prop):
                    return getattr(db, prop)

                def execute(self, query, params=None):
                    if not self.changed and self.lock in str(query):
                        hold("match", f"late-{self.owner}", self.owner, db=concurrent)
                        self.changed = True
                    return db.execute(query, params)

            replacing = Changed("FOR NO KEY UPDATE", matches[0])
            self.load("fbref", shots=77, db=replacing)
            claiming = Changed("pg_advisory_xact_lock", matches[1])
            self.load("understat", db=claiming)
            self.assertTrue(replacing.changed and claiming.changed)
            self.assertEqual(self.x("SELECT match_id,minute::integer FROM core.fbref_shots ORDER BY match_id").fetchall(),
                             list(zip(matches, (12, 77))))
            self.assertEqual(self.owners("understat"), set())

    def test_a_held_external_alias_is_not_evidence_but_an_equal_key_at_another_source_is(self):
        for provider in ("fbref", "understat"):
            self.load(provider)
        self.hold("match", "game-0", provider="fbref", status="ignored")
        self.assertEqual(self.load("understat", shots=9), (2, 2))
        self.assertEqual(self.load("fbref", shots=9), (2, 1))
        self.assertEqual(self.x("SELECT match_id FROM core.fbref_shots").fetchall(), [(self.matches[1],)])

    def test_contradictory_metadata_never_chooses_an_owner_by_file_order(self):
        self.hold("match", "review", self.matches[0])
        for provider in ("fbref", "understat"):
            for reverse in (False, True):
                with self.subTest(provider=provider, reverse=reverse):
                    def reports(rows):
                        return [dict(row, **{provider + "_id": f"same-{reverse}"})
                                for row in (reversed(rows) if reverse else rows)]

                    self.load(provider, reports=reports)
                    self.assertFalse(self.owners(provider))
        self.assertEqual(self.one("SELECT count(*) FROM core.understat_match_stats"), 0)

    def test_conflicting_repeat_cannot_change_existing_stats_or_block_unrelated_matches(self):
        self.load("understat")
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                def reports(rows):
                    first, other = rows
                    dup = dict(other, understat_id=first["understat_id"], home_xg=4.5)
                    clear = dict(other, home_xg=2.5)
                    return ([dup, first] if reverse else [first, dup]) + [clear, clear]

                self.load("understat", reports=reports)
                self.assertEqual(self.x("SELECT home_xg FROM core.understat_match_stats ORDER BY match_id").fetchall(),
                                 [(1.5,), (2.5,)])

    def test_conflicting_stats_on_the_same_fixture_are_not_a_last_row_vote(self):
        self.load("understat")
        self.load("understat", reports=lambda rows: rows + [dict(rows[0], home_xg=6.5)])
        self.assertEqual(self.x("SELECT home_xg FROM core.understat_match_stats ORDER BY match_id").fetchall(),
                         [(1.5,), (1.5,)])


class TwoSources(Base):
    """LD-1 to LD-3: one final, from PitchAPI and from Opta."""

    def setUp(self):
        super().setUp()
        self.edition, self.teams = self.league("Liga MX", 4)
        self.home, self.away = self.teams[:2]

    def players(self, *names):
        return [self.one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", name) for name in names]

    def told(self, match, players, minute, xg=None, saves=None):
        """What one source says of a match: its eleven, its goals, its shots, its players' figures."""
        for i, player in enumerate(players):
            team = self.home if i % 2 == 0 else self.away
            self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number) VALUES (%s, %s, %s, %s, true, %s)", SEASON, match, team, player, i + 1)
            self.x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, goals, xg, saves) VALUES (%s, %s, %s, %s, 90, %s, %s, %s)",
                   SEASON, match, team, player, int(i < 3), xg, saves)
            if i < 3:
                self.x("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, player_id) VALUES (%s, %s, %s, %s, 'goal', %s, %s)",
                       SEASON, match, team, i, minute + 10 * i, player)
                self.x("INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, minute, player_id, outcome, x, y) VALUES (%s, %s, %s, %s, %s, %s, %s, 'goal', %s, 50)",
                       SEASON, match, team, i, f"{match}-{i}", minute + 10 * i, player, minute)

    def count(self, table, match):
        return self.one(f"SELECT count(*) FROM core.{table} WHERE season_id = %s AND match_id = %s", SEASON, match)

    def final(self, day=date(2026, 12, 3)):
        ours = self.match(self.edition, self.home, self.away, day, score=(2, 1), round="Apertura - Semi-finals")
        theirs = self.match(self.edition, self.home, self.away, day, score=(2, 1), by="opta", ht=(2, 0))
        return ours, theirs

    def test_disagreeing_status_round_and_combined_scores_are_held(self):
        day = date(2026, 12, 12)
        for i, (left, right) in enumerate((
            ({"round": "17"}, {"round": "19"}),
            ({"status": "canceled"}, {}), ({}, {"status": "canceled"}),
            ({"status": "suspended"}, {}), ({}, {"status": "suspended"}),
            ({"score": (None, None), "ht": (2, 0)}, {}),
            ({}, {"score": (None, None), "ht": (2, 0)}),
        )):
            edition, (a, b) = self.league(f"Conflict {i}", 2)
            self.match(edition, a, b, day, **left)
            self.match(edition, a, b, day, by="opta", **right)
        before = self.state()
        self.assertEqual((self.settle(dry_run=True)["pairs"], self.settle()["merged"]), ([], 0))
        self.assertEqual(self.state(), before)

    def test_coverage_checks_are_scoped_and_identical_details_are_not_rewritten(self):
        from vega.panna import fixture_doubles, reconcile

        ours, theirs = self.final()
        players = self.players("One", "Two", "Three", "Four")
        for mid in (ours, theirs):
            self.told(mid, players, 11)
            self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, event_id, team_id, player_id, minute, type_code)
                      SELECT %s,%s,n,n,%s,%s,n/20,1 FROM generate_series(1,1400) n""", SEASON, mid, self.home, players[0])
        self.x("INSERT INTO core.seasons(id,label) VALUES (%s,%s) ON CONFLICT DO NOTHING", SEASON + 1, f"{SEASON+1}/{SEASON+2}")
        self.x("SELECT core.ensure_season_partitions(%s)", SEASON + 1)
        self.x("ANALYZE core.match_actions")
        shots = """SELECT shot_no,player_id,team_id,minute,period,outcome,x,y,xg,xgot
                   FROM core.shots WHERE season_id=%s AND match_id=%s"""
        self.x("CREATE TEMP TABLE original AS " + shots, SEASON, ours)
        original = reconcile._league_coverage_conflict
        plans = []

        class Inspect:
            def __init__(self, cur):
                self.cur = cur

            def execute(self, query, values):
                text = query if isinstance(query, str) else query.as_string(self.cur)
                plans.append(self.cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + text, values).fetchone()[0][0]["Plan"])
                return self.cur.execute(query, values)

        def checking(cur, *args, **kwargs):
            return original(Inspect(cur), *args, **kwargs)

        with patch.object(fixture_doubles, "_league_coverage_conflict", checking), \
                patch.object(reconcile, "_league_coverage_conflict", checking):
            self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(theirs, ours)
        self.assertEqual(self.count("match_actions", ours), 1400)
        for query in ("(SELECT * FROM original) EXCEPT ALL (" + shots + ")", "(" + shots + ") EXCEPT ALL (SELECT * FROM original)"):
            self.assertEqual(self.x(query, SEASON, ours).fetchall(), [])
        self.assertTrue(any(p["Node Type"] == "LockRows" for p in plans))
        covered = set()
        for plan in plans:
            self.assertEqual(plan["Temp Written Blocks"], 0)
            self.assertLess(plan["Shared Hit Blocks"] + plan["Shared Read Blocks"], 7000)
            nodes = [plan]
            for node in nodes:
                nodes.extend(node.get("Plans", []))
                if not node["Actual Loops"] or not node.get("Relation Name"):
                    continue
                relation = node["Relation Name"]
                if relation.startswith(("shots_", "match_actions_", "match_events_", "player_match_stats_")):
                    self.assertIn(str(SEASON), relation)
                    covered.add(relation)
                self.assertLessEqual((node["Actual Rows"] + node.get("Rows Removed by Filter", 0)) * node["Actual Loops"], 3000)
        self.assertGreaterEqual(len(covered), 4, covered)
        stamps = """SELECT 'match', xmin, updated_at FROM core.matches WHERE id=%s
                    UNION ALL SELECT 'shot', xmin, updated_at FROM core.shots WHERE season_id=%s AND match_id=%s
                    ORDER BY 1,3"""
        before = self.x(stamps, ours, SEASON, ours).fetchall()
        self.assertEqual(self.settle()["merged"], 0)
        self.assertEqual(self.x(stamps, ours, SEASON, ours).fetchall(), before)

    def test_shared_results_do_not_hide_an_incomplete_lineup_goals_or_shots(self):
        ours, theirs = self.final()
        players = self.players("A", "B", "C", "D")
        self.x("UPDATE core.matches SET away_score_ht=1 WHERE id=%s", theirs)
        self.told(ours, players[:1], 12, saves=1)
        self.told(theirs, players, 12, xg=0.4)
        self.x("UPDATE core.shots SET period = 'first_half', xg = 0.4, is_on_target = true WHERE season_id = %s AND match_id = %s", SEASON, theirs)
        self.x("UPDATE core.match_events SET period = 'first_half' WHERE season_id = %s AND match_id = %s", SEASON, theirs)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(theirs, ours)
        for _ in range(2):
            self.assertEqual([self.count(t, ours) for t in ("match_events", "shots", "lineup_players", "player_match_stats")], [3, 3, 4, 4])
            self.assertEqual(self.x("SELECT period, xg, is_on_target FROM core.shots WHERE season_id = %s AND match_id = %s", SEASON, ours).fetchall(),
                             [("first_half", 0.4, True)] * 3)
            self.assertEqual(self.x("SELECT period, minute FROM core.match_events WHERE season_id = %s AND match_id = %s ORDER BY minute", SEASON, ours).fetchall(),
                             [("first_half", i) for i in (12, 22, 32)])
            self.assertNothing(self.edition)

    def test_one_save_keeps_its_second_coverage_and_owner_through_merge_and_retry(self):
        day = date(SEASON, 12, 3)
        for route, second in (("nightly", 6), ("manual", 0), ("explicit", 6), ("same provider", 0)):
            with self.subTest(route):
                edition, (home, away, *_) = self.league(route, 4)
                donor = "pitchapi" if route == "same provider" else "opta"
                ours = self.match(edition, home, away, day)
                theirs = self.match(edition, home, away, day, by=donor)
                self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, minute,
                                                second, period, xg, outcome, x, y)
                            VALUES (%s,%s,%s,1,'51',52,NULL,NULL,NULL,'saved',91,50),
                                   (%s,%s,%s,8,'51',52,%s,'first_half',.87,'saved',91,50)""",
                       SEASON, ours, home, SEASON, theirs, home, second)
                self.x("INSERT INTO core.match_coverage(season_id, match_id, shots) VALUES (%s,%s,'ok')",
                       SEASON, theirs)
                self.x("INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s,'shots',%s)",
                       theirs, donor)
                if route == "explicit":
                    self.x("INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s,'shots','pitchapi')", ours)
                for attempt in range(2):
                    if route == "nightly" or (route == "explicit" and attempt):
                        self.settle()
                    else:
                        self._manual_pair(ours, theirs, explicit=route == "explicit")
                    self.assertGone(theirs, ours)
                    self.assertEqual(self.x("""
                        SELECT s.second, s.period, round(s.xg::numeric, 2)::float, c.shots, p.provider
                        FROM core.shots s LEFT JOIN core.match_coverage c USING(season_id, match_id)
                        LEFT JOIN ops.family_provenance p ON p.match_id=s.match_id AND p.family='shots'
                        WHERE s.season_id=%s AND s.match_id=%s""", SEASON, ours).fetchall(),
                        [(second, "first_half", .87, "ok", "pitchapi" if route == "explicit" else donor)])

    def test_saves_at_distinct_seconds_are_not_one_shot(self):
        ours, theirs = self.final()
        self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, minute, second, outcome, x, y)
                    VALUES (%s,%s,%s,1,'51',52,33,'saved',91,50), (%s,%s,%s,8,'51',52,6,'saved',91,50)""",
               SEASON, ours, self.home, SEASON, theirs, self.home)
        self.assertNothing(self.edition)
        self._manual_pair(ours, theirs)
        self.assertEqual(self.ids(self.edition), {ours, theirs})
        self.assertEqual(self.x("""SELECT second FROM core.shots WHERE season_id=%s AND match_id IN (%s,%s)
                                   ORDER BY match_id""", SEASON, ours, theirs).fetchall(), [(33,), (6,)])

    def test_different_shot_numbers_do_not_prevent_unique_enrichment(self):
        ours, theirs = self.final()
        for mid, n, period in ((ours, 2, None), (theirs, 9, "extra_time")):
            self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, period, minute, outcome, x, y)
                      VALUES (%s, %s, %s, %s, %s, %s, 95, 'saved', 91, 50)""", SEASON, mid, self.home, n, f"{mid}-{n}", period)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.x("SELECT shot_no,period::text FROM core.shots WHERE season_id=%s AND match_id=%s", SEASON, ours).fetchall(), [(2, "extra_time")])
        self.assertNothing(self.edition)

    def reloaded(self):
        ours, theirs = self.final()
        player = self.players("Test Forward")[0]
        account = self.one("SELECT provider_key FROM core.provider_ids WHERE provider='opta' AND entity_type='match' AND entity_id=%s", theirs)
        home = self.key("team", "opta", self.home)
        person = self.key("player", "opta", player)
        self.key("player", "pitchapi", player)
        self.x("""INSERT INTO core.shots(season_id, match_id, team_id, player_id, shot_no, provider_shot_key, period, minute,
                                        minute_added, outcome, is_inside_box, xgot, goal_crossed_y)
                  VALUES (%s,%s,%s,%s,1,'s_abc001','first_half',52,7,'saved',true,0.5,31),
                         (%s,%s,%s,%s,9,'51',NULL,52,NULL,'saved',NULL,NULL,NULL)""",
               SEASON, ours, self.home, player, SEASON, theirs, self.home, player)
        self.x("""INSERT INTO core.match_events(season_id, match_id, team_id, player_id, seq, period, event_type, minute, minute_added)
                  VALUES (%s,%s,%s,%s,1,'first_half','yellow_card',52,7),
                         (%s,%s,%s,%s,9,NULL,'yellow_card',52,NULL)""",
               SEASON, ours, self.home, player, SEASON, theirs, self.home, player)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(theirs, ours)
        self.assertReloaded(ours)
        return ours, account, home, person, player

    def assertReloaded(self, match):
        self.assertEqual(self.x("""SELECT period, minute_added, is_inside_box, xgot, goal_crossed_y FROM core.shots
                                 WHERE season_id=%s AND match_id=%s""", SEASON, match).fetchall(), [("first_half", 7, True, 0.5, 31)])
        self.assertEqual(self.x("""SELECT period, minute_added FROM core.match_events
                                 WHERE season_id=%s AND match_id=%s""", SEASON, match).fetchall(), [("first_half", 7)])

    def test_replaying_a_joined_goal_preserves_its_observed_time_and_score(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, events_file, GOAL
        from vega.panna import ingest
        from vega.panna.catalog import normalize_opta_shot_coords
        day = date(SEASON, 12, 3)
        ours = self.match(self.edition, self.home, self.away, day)
        theirs = self.match(self.edition, self.home, self.away, day, by="opta")
        player, = self.players("Test Forward")
        account = self.one("SELECT provider_key FROM core.provider_ids WHERE provider='opta' AND entity_type='match' AND entity_id=%s", theirs)
        home = self.key("team", "opta", self.home)
        person = self.key("player", "opta", player)
        position = normalize_opta_shot_coords(90, 50, None, None)[:2]
        self.x("""INSERT INTO core.shots(season_id, match_id, team_id, player_id, shot_no, provider_shot_key, minute,
                                        outcome, is_inside_box, xgot, goal_crossed_y, x, y)
                  VALUES (%s,%s,%s,%s,1,'s_abc001',22,'goal',true,0.5,31,%s,%s),
                         (%s,%s,%s,%s,9,'51',21,'goal',NULL,NULL,NULL,%s,%s)""",
               SEASON, ours, self.home, player, *position, SEASON, theirs, self.home, player, *position)
        self.x("""INSERT INTO core.match_events(season_id, match_id, team_id, player_id, seq, event_type, minute, score_home, score_away)
                  VALUES (%s,%s,%s,%s,1,'goal',22,1,0), (%s,%s,%s,%s,9,'goal',22,NULL,NULL)""",
               SEASON, ours, self.home, player, SEASON, theirs, self.home, player)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(theirs, ours)
        with TemporaryDirectory() as root:
            with self.subTest("shot"):
                path = Path(root) / "shots.parquet"
                shots_file(path, [(account, 51, 21, 6, home, person, GOAL)])
                for _ in range(2):
                    ingest.load_shot_events(self.db, path)
                    self.assertEqual(self.x("""SELECT minute, is_inside_box, xgot, goal_crossed_y FROM core.shots
                                             WHERE season_id=%s AND match_id=%s""", SEASON, ours).fetchall(), [(21, True, 0.5, 31)])
                shots_file(path, [(account, 52, 22, 6, home, person, GOAL)])
                ingest.load_shot_events(self.db, path)
                self.assertIsNone(self.one("SELECT xgot FROM core.shots WHERE season_id=%s AND match_id=%s", SEASON, ours))
            with self.subTest("event"):
                path = Path(root) / "events.parquet"
                events_file(path, [(account, "goal", 22, 6, home, person, None),
                                   (account, "yellow_card", 68, 0, home, person, None)])
                for _ in range(2):
                    ingest.load_events(self.db, path)
                    self.assertEqual(self.x("""SELECT score_home, score_away FROM core.match_events
                                             WHERE season_id=%s AND match_id=%s AND event_type='goal'""",
                                            SEASON, ours).fetchall(), [(1, 0)])
                self.x("""UPDATE core.match_events SET score_home=0, score_away=1
                          WHERE season_id=%s AND match_id=%s AND event_type='goal'""", SEASON, ours)
                ingest.load_events(self.db, path)
                self.assertEqual(self.x("""SELECT score_home, score_away FROM core.match_events
                                         WHERE season_id=%s AND match_id=%s AND event_type='goal'""",
                                        SEASON, ours).fetchall(), [(None, None)])

    def test_a_unique_unnamed_save_needs_the_same_observed_location(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, SAVED
        from vega.panna import ingest
        from vega.panna.catalog import normalize_opta_shot_coords
        match, account, home, _, _ = self.reloaded()
        self.x("""UPDATE core.shots SET player_id=NULL, x=%s, y=%s
                  WHERE season_id=%s AND match_id=%s""", *normalize_opta_shot_coords(90, 50, None, None)[:2], SEASON, match)
        with TemporaryDirectory() as root:
            path = Path(root) / "shots.parquet"
            shots_file(path, [(account, 51, 52, 6, home, None, SAVED)])
            for _ in range(2):
                ingest.load_shot_events(self.db, path)
                self.assertReloaded(match)
            self.x("UPDATE core.shots SET x=81 WHERE season_id=%s AND match_id=%s", SEASON, match)
            ingest.load_shot_events(self.db, path)
            self.assertEqual(self.x("""SELECT player_id, xgot, goal_crossed_y FROM core.shots
                                     WHERE season_id=%s AND match_id=%s""", SEASON, match).fetchall(), [(None, None, None)])

    def test_absent_block_evidence_does_not_overrule_a_known_block(self):
        from tempfile import TemporaryDirectory
        import pyarrow as pa
        import pyarrow.parquet as pq
        from test_panna_halves_e2e import shots_file, SAVED
        from vega.panna import ingest, ownership
        match, account, home, person, _ = self.reloaded()
        with TemporaryDirectory() as root:
            path = Path(root) / "opta_shot_events.parquet"
            shots_file(path, [(account, 51, 52, 6, home, person, SAVED)])
            saved = pq.read_table(path)
            unknown = saved.drop_columns(["is_blocked"])
            for state, data, expected in (("omitted", unknown, True),
                                          ("missing", unknown.append_column("is_blocked", pa.array([None], type=pa.bool_())), True),
                                          ("corrected", saved, False)):
                with self.subTest(state):
                    self.x("""UPDATE core.shots SET is_blocked=true, blocked_x=96, blocked_y=35
                              WHERE season_id=%s AND match_id=%s""", SEASON, match)
                    pq.write_table(data, path)
                    for _ in range(2):
                        ingest.load_shot_events(self.db, path)
                        self.assertEqual(self.x("""SELECT is_blocked, blocked_x, blocked_y FROM core.shots
                                                 WHERE season_id=%s AND match_id=%s""", SEASON, match).fetchall(),
                                         [(True, 96, 35)] if expected else [(False, None, None)])
                    if state == "missing":
                        done = ownership._replay_opta_match_facts_from_parquets(
                            self.db, [(SEASON, match, account)], replay_actions=False, replay_events=False,
                            replay_shots=True, allow_remote=False, dry_run=False, scratch_dir=Path(root))
                        self.assertEqual(done["replayed_shots_mids"], {match})
                        self.assertTrue(self.one("SELECT is_blocked FROM core.shots WHERE season_id=%s AND match_id=%s",
                                                 SEASON, match))

    def test_partial_cards_can_gain_a_booking_without_losing_one_in_a_later_short_file(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import events_file
        from vega.panna import ingest
        match, account, home, person, _ = self.reloaded()
        with TemporaryDirectory() as root:
            path = Path(root) / "events.parquet"
            bookings = [(account, "yellow_card", 52, 6, home, person, None),
                        (account, "red_card", 74, 3, home, person, None)]
            for rows in (bookings, bookings[:1]):
                events_file(path, rows)
                ingest.load_events(self.db, path)
                self.assertEqual(self.x("""SELECT event_type,minute FROM core.match_events
                    WHERE season_id=%s AND match_id=%s ORDER BY seq""", SEASON, match).fetchall(),
                    [("yellow_card", 52), ("red_card", 74)])

    def test_imports_keep_unique_details_after_joining_two_sources(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, events_file, SAVED
        from vega.panna import ingest
        match, account, home, person, _ = self.reloaded()
        with TemporaryDirectory() as root:
            shots = shots_file(Path(root) / "shots.parquet", [(account, 51, 52, 6, home, person, SAVED)])
            events = events_file(Path(root) / "events.parquet", [(account, "yellow_card", 52, 6, home, person, None)])
            for attempt in range(2):
                counts = [ingest.load_events(self.db, events)[1], ingest.load_shot_events(self.db, shots)[1]]
                self.assertReloaded(match)
                if attempt:
                    self.assertEqual(counts, [0, 0])
            # A matching shirt and minute alone cannot place one observation on two new shots.
            shots = shots_file(Path(root) / "shots.parquet", [(account, n, 52, n, home, person, SAVED) for n in (54, 55)])
            ingest.load_shot_events(self.db, shots)
            self.assertEqual(self.x("""SELECT period, xgot, minute_added FROM core.shots WHERE season_id=%s AND match_id=%s""",
                                    SEASON, match).fetchall(), [(None, None, None)] * 2)

    def test_a_stored_shot_version_is_not_a_change_in_the_file(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, SAVED
        from vega.panna import ingest
        match, account, home, person, _ = self.reloaded()
        with TemporaryDirectory() as root:
            path = Path(root) / "shots.parquet"
            shots_file(path, [(account, 51, 52, 6, home, person, SAVED)])
            ingest.load_shot_events(self.db, path)
            # Exercise the collector before and after the database starts stamping shots.
            self.x("ALTER TABLE core.shots ADD COLUMN IF NOT EXISTS shot_version uuid")
            self.x("""UPDATE core.shots SET shot_version=gen_random_uuid()
                      WHERE season_id=%s AND match_id=%s AND shot_version IS NULL""", SEASON, match)
            state = "SELECT xmin::text,shot_version,updated_at FROM core.shots WHERE season_id=%s AND match_id=%s"
            before, = self.x(state, SEASON, match).fetchall()
            self.assertIsNotNone(before[1])
            self.assertEqual(ingest.load_shot_events(self.db, path)[1], 0)
            self.assertEqual(self.x(state, SEASON, match).fetchone(), before)
            self.assertReloaded(match)
            shots_file(path, [(account, 51, 53, 6, home, person, SAVED)])
            self.assertEqual(ingest.load_shot_events(self.db, path)[1], 1)
            self.assertEqual(self.one("SELECT minute FROM core.shots WHERE season_id=%s AND match_id=%s", SEASON, match), 53)

    def test_a_raw_shot_missing_its_period_keeps_the_independent_match_report(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, SAVED
        from vega.panna import ingest
        match, account, home, person, player = self.reloaded()
        self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, event_id, team_id,
                                                 player_id, minute, second, type_code, period_code)
                  VALUES (%s,%s,1,51,%s,%s,52,6,15,NULL)""", SEASON, match, self.home, player)
        with TemporaryDirectory() as root:
            path = shots_file(Path(root) / "shots.parquet", [(account, 51, 52, 6, home, person, SAVED)])
            for attempt in range(2):
                changed = ingest.load_shot_events(self.db, path)[1]
                self.assertReloaded(match)
                if attempt:
                    self.assertEqual(changed, 0)
            for tick, code, period in ((None, None, None), (6, None, None), (None, 1, "first_half")):
                with self.subTest(second=tick, code=code):
                    self.x("UPDATE core.match_actions SET second=28, period_code=%s WHERE season_id=%s AND match_id=%s",
                           code, SEASON, match)
                    shots_file(path, [(account, 51, 52, tick, home, person, SAVED)])
                    ingest.load_shot_events(self.db, path)
                    self.assertEqual(self.x("SELECT period, minute_added, xgot, second FROM core.shots WHERE season_id=%s AND match_id=%s",
                                            SEASON, match).fetchall(), [(period, None, None, tick)])
                # Restore the independent report before checking the other shape of the file.
                self.x("""UPDATE core.shots SET period='first_half', minute_added=7, second=6, xgot=0.5
                          WHERE season_id=%s AND match_id=%s""", SEASON, match)

    def test_a_pitch_refresh_cannot_splice_axes_from_incompatible_shot_positions(self):
        from vega.normalize import NormalizedFamily
        from vega.store import Store
        match, _, _, _, player = self.reloaded()
        def key(kind, ident):
            return self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type=%s AND provider='pitchapi' AND entity_id=%s", kind, ident)
        self.x("UPDATE core.shots SET x=88,y=31,blocked_x=95,blocked_y=40 WHERE season_id=%s AND match_id=%s", SEASON, match)
        batch = NormalizedFamily()
        batch.add("shots", dict(shot_no=1,minute=52,team_id=key("team",self.home),player_id=key("player",player),
                                provider_shot_key="s_abc001",period="first_half",outcome="saved",x=103,blocked_y=53))
        self.assertTrue(Store(self.db).save_family(match, "shots", batch))
        self.assertEqual(self.x("SELECT x,y,blocked_x,blocked_y FROM core.shots WHERE season_id=%s AND match_id=%s",
                                 SEASON, match).fetchall(), [(103, None, None, 53)])

    def test_a_replacement_shot_in_the_same_pitch_feed_does_not_inherit_the_old_attempt(self):
        from vega.normalize import NormalizedFamily
        from vega.store import Store
        match, _, _, _, player = self.reloaded()
        def key(kind, ident):
            return self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type=%s AND provider='pitchapi' AND entity_id=%s", kind, ident)
        self.x("UPDATE core.shots SET provider_shot_key='s_abc001',second=6 WHERE season_id=%s AND match_id=%s", SEASON, match)
        batch = NormalizedFamily()
        batch.add("shots", dict(shot_no=1,minute=52,team_id=key("team",self.home),player_id=key("player",player),
                                provider_shot_key="s_abc002",outcome="saved"))
        self.assertTrue(Store(self.db).save_family(match, "shots", batch))
        self.assertEqual(self.x("SELECT provider_shot_key,period,second,xgot FROM core.shots WHERE season_id=%s AND match_id=%s",
                                 SEASON,match).fetchall(), [("s_abc002",None,None,None)])

    def test_reused_shot_key_for_two_players_cannot_transfer_an_independent_report(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, SAVED
        from vega.panna import ingest
        match, account, home, person, player = self.reloaded()
        other = self.players("Another Player")[0]
        second_person = self.key("player", "opta", other)
        self.x("UPDATE core.shots SET provider_shot_key='51' WHERE season_id=%s AND match_id=%s", SEASON, match)
        with TemporaryDirectory() as root:
            path = Path(root) / "shots.parquet"
            for second_key in (51, 52):
                with self.subTest(duplicate_in="new" if second_key == 51 else "old"):
                    shots_file(path, [(account,51,52,6,home,person,SAVED), (account,second_key,52,6,home,second_person,SAVED)])
                    ingest.load_shot_events(self.db,path)
                    self.assertEqual(self.x("SELECT xgot,minute_added FROM core.shots WHERE season_id=%s AND match_id=%s ORDER BY shot_no",
                                             SEASON,match).fetchall(),[(None,None)]*2)
                self.x("UPDATE core.shots SET xgot=0.5,minute_added=7 WHERE season_id=%s AND match_id=%s AND player_id=%s",
                       SEASON,match,player)

    def test_partial_pitch_replay_keeps_the_lineups_figures_and_goals_joined_from_opta(self):
        from vega.normalize import NormalizedFamily
        from vega.store import Store, StoreError
        ours, theirs = self.final()
        players = self.players("A", "B", "C", "D")
        self.told(ours, players[:1], 12)
        self.told(theirs, players, 11)
        for family in ("lineups", "player_stats", "events", "shots"):
            self.x("""INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s,%s,'opta')""", theirs, family)
        self.x("""INSERT INTO ops.family_provenance(match_id, family, provider)
                  VALUES (%s,'player_stats','pitchapi'), (%s,'shots','pitchapi')""", ours, ours)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.settle()["merged"], 0)
        self.assertGone(theirs, ours)
        separate = self.match(self.edition, self.home, self.away, date(SEASON, 10, 4), score=(2, 1), by="both")
        self.told(separate, players, 11)
        teams = [self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type='team' AND provider='pitchapi' AND entity_id=%s", t)
                 for t in (self.home, self.away)]
        rows = [dict(team_id=teams[i % 2], player_id=self.key("player", "pitchapi", p)) for i, p in enumerate(players)]
        self.x("SET ROLE vega_collect")
        self.addCleanup(self.x, "RESET ROLE")
        store = Store(self.db)
        for family, table, full in (
            ("lineups", "lineup_players", [dict(r, is_starter=True, shirt_number=i + 10) for i, r in enumerate(rows)]),
            ("player_stats", "player_match_stats", [dict(r, minutes_played=80, goals=int(i < 3)) for i, r in enumerate(rows)]),
            ("events", "match_events", [dict(r, seq=i, event_type="goal", minute=15 + i * 10) for i, r in enumerate(rows[:3])]),
            ("shots", "shots", [dict(r, shot_no=i, provider_shot_key=f"s_{1000+i}", outcome="goal", minute=15 + i * 10)
                                for i, r in enumerate(rows[:3])]),
        ):
            with self.subTest(family):
                self.assertEqual(self.count(table, ours), len(full))
                partial = NormalizedFamily(rows={"core." + table: full[:1]})
                with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_MERGE"):
                    store.save_family(ours, family, partial)
                if family in ("events", "shots"):
                    revised = dict(event_type="yellow_card") if family == "events" else dict(outcome="saved")
                    lost_goal = NormalizedFamily(rows={"core." + table: [*full[:-1], full[-1] | revised]})
                    with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_MERGE"):
                        store.save_family(ours, family, lost_goal)
                self.assertEqual(self.count(table, ours), len(full))
                correction = NormalizedFamily(rows={"core." + table: full})
                self.assertTrue(store.save_family(ours, family, correction))
                self.assertFalse(store.save_family(ours, family, correction))
                self.assertEqual(self.count(table, ours), len(full))
                self.assertTrue(store.save_family(separate, family, partial))
                self.assertEqual(self.count(table, separate), 1)

    def test_later_corrections_can_withdraw_a_card_and_a_disallowed_goal(self):
        from vega.normalize import NormalizedFamily
        from vega.store import Store, StoreError
        ours, theirs = self.final()
        players = self.players("A", "B", "C", "D")
        self.told(ours, players[:1], 12)
        self.told(theirs, players, 11)
        teams = [self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type='team' AND provider='pitchapi' AND entity_id=%s", t)
                 for t in (self.home, self.away)]
        events = [dict(team_id=teams[i % 2], player_id=self.key("player", "pitchapi", p), seq=i, minute=12 + i * 10,
                       event_type="goal" if i < 3 else "yellow_card") for i, p in enumerate(players)]
        store = Store(self.db)
        def save(rows):
            return store.save_family(ours, "events", NormalizedFamily(rows={"core.match_events": rows}))
        self.assertTrue(save(events[:1]))
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(theirs, ours)
        # Reusing the old fingerprint must not certify a partial response.
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_MERGE"):
            save(events[:1])
        self.assertTrue(save(events))
        self.assertTrue(save(events[:3]))
        self.assertFalse(save(events[:3]))
        with self.assertRaisesRegex(StoreError, "PARTIAL_AFTER_MERGE"):
            save(events[:1])
        self.assertEqual(self.count("match_events", ours), 3)
        self.x("UPDATE core.matches SET away_score=0 WHERE id=%s", ours)
        self.assertTrue(save([events[0], events[2]]))
        self.assertFalse(save([events[0], events[2]]))
        self.assertEqual(self.count("match_events", ours), 2)

    def test_a_fbref_shot_does_not_change_sides_when_a_second_namesake_plays(self):
        from tempfile import TemporaryDirectory
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna import ingest
        match = self.match(self.edition, self.home, self.away, date(SEASON, 12, 3))
        key = self.key("match", "fbref", match)
        one, other, visitor = self.players("Alan Smith", "John Smith", "James Smith")
        self._starter(match, self.home, one, 1)
        self._starter(match, self.away, visitor, 2)
        away = self.one("SELECT name FROM core.teams WHERE id=%s", self.away)
        with TemporaryDirectory() as root:
            path = Path(root) / "shots.parquet"
            pq.write_table(pa.table(dict(fbref_id=[key, key], player=["Smith", "Smith"],
                                         squad=[None, away], minute=["11", "27"])), path)
            for additional in (False, True):
                if additional:
                    self._starter(match, self.home, other, 3)
                ingest.load_fbref_asset(self.db, path.name, path)
                self.assertEqual(self.x("""SELECT team_id, player_id FROM core.fbref_shots WHERE season_id=%s
                                           AND match_id=%s ORDER BY shot_no""", SEASON, match).fetchall(),
                                 [(None, None), (self.away, visitor)])

    def test_a_fixture_change_during_external_lookup_needs_a_fresh_claim(self):
        from tempfile import TemporaryDirectory
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna import ingest
        from vega.panna.reep import ReepEntityMeta, ReepEntitySlice, ReepIndex
        day = date(SEASON, 12, 3)
        match = self.match(self.edition, self.home, self.away, day)
        teams = [self.one("SELECT name FROM core.teams WHERE id=%s", t) for t in (self.home, self.away)]
        db = self.db
        with TemporaryDirectory() as root, psycopg.connect(DSN, autocommit=True) as concurrent:
            path = Path(root) / "understat_metadata.parquet"
            row = dict(understat_id="changed", match_date=day.isoformat(), home_team=teams[0], away_team=teams[1],
                       home_score=1, away_score=0, home_xg=1.6, season="2026-2027")
            pq.write_table(pa.Table.from_pylist([row]), path)

            class Changed:
                changed = False

                def __getattr__(self, prop):
                    return getattr(db, prop)

                def execute(self, query, params=None):
                    if not self.changed and "pg_advisory_xact_lock" in str(query):
                        with concurrent.transaction():
                            concurrent.execute(query, params)
                            concurrent.execute("UPDATE core.matches SET match_date=match_date-30, home_score=4 WHERE id=%s", (match,))
                        self.changed = True
                    return db.execute(query, params)

            bridge = ReepEntitySlice("match")
            for provider, key in (("understat", "changed"), ("opta", self.key("match", "opta", match))):
                bridge.ext_to_rid[provider][key] = "R_TEST"
                bridge.rid_to_ext[provider]["R_TEST"] = key
            index = ReepIndex("fixture-test", "1" * 64, True, False, {"match": bridge},
                              {"R_TEST": ReepEntityMeta("R_TEST", "match", None, None, None)})
            for route, lookup in (("fallback", None), ("Reep", index)):
                with self.subTest(route), self.db.transaction(force_rollback=True):
                    first = Changed()
                    ingest.load_understat_asset(first, path.name, path, reep_index=lookup)
                    self.assertTrue(first.changed)
                    self.assertEqual(self.one("SELECT home_score FROM core.matches WHERE id=%s", match), 4)
                    self.assertIsNone(self.one("SELECT entity_id FROM core.provider_ids WHERE provider='understat' AND provider_key='changed'"))
                    self.assertEqual(self.count("understat_match_stats", match), 0)
                    self.x("UPDATE core.matches SET match_date=%s, home_score=1 WHERE id=%s", day, match)
                    ingest.load_understat_asset(self.db, path.name, path, reep_index=lookup)
                    self.assertEqual(self.count("understat_match_stats", match), 1)
                    self.assertEqual(self.one("SELECT count(*) FROM ops.reep_links WHERE reep_id='R_TEST'"), int(lookup is not None))
                self.x("UPDATE core.matches SET match_date=%s, home_score=1 WHERE id=%s", day, match)

    def test_a_new_team_at_fixture_lookup_still_counts_towards_ambiguity(self):
        from vega.panna import ingest
        day = date(SEASON, 12, 3)
        match = self.match(self.edition, self.home, self.away, day)
        self.x("UPDATE core.teams SET name='Newly linked' WHERE id=%s", self.home)
        other = self.match(self.edition, self.home, self.away, day + timedelta(days=1))
        row = dict(ext_id="new-side", match_date=day, season_id=SEASON, home_team="Newly linked",
                   away_team=self.one("SELECT name FROM core.teams WHERE id=%s", self.away), home_score=1, away_score=0)
        db = self.db

        class AddSide:
            added = False

            def __getattr__(self, prop):
                return getattr(db, prop)

            def execute(self, query, params=None):
                if not self.added and "WHERE m.season_id >= 2021" in str(query):
                    new = db.execute("INSERT INTO core.teams(name, country_code) VALUES ('Newly linked', 'KSA') RETURNING id").fetchone()[0]
                    db.execute("UPDATE core.matches SET home_team_id=%s WHERE id=%s", (new, match))
                    self.added = True
                return db.execute(query, params)

        initial = AddSide()
        self.assertEqual(ingest._match_external_fixtures(initial, "fbref", [row]), 0)
        self.assertTrue(initial.added)
        self.x("UPDATE core.matches SET match_date=match_date+10 WHERE id=%s", other)
        self.assertEqual(ingest._match_external_fixtures(self.db, "fbref", [row]), 1)
        self.assertEqual(self.one("SELECT entity_id FROM core.provider_ids WHERE provider='fbref' AND provider_key='new-side'"), match)

    def test_external_shot_replay_after_a_merge_preserves_retired_key_evidence(self):
        from tempfile import TemporaryDirectory
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna import ingest
        ours, theirs = self.final()
        ordinary = self.match(self.edition, self.home, self.away, date(SEASON, 10, 4))
        files = (
            ("fbref", "shots.parquet", ingest.load_fbref_asset),
            ("understat", "understat_shots.parquet", ingest.load_understat_asset),
        )
        with TemporaryDirectory() as root:
            def write(provider, name, load, reports, *, shot_ids=True):
                rows = [dict(player="One", minute=minute, x_g=xg,
                             **(dict(fbref_id=key, outcome="Saved") if provider == "fbref"
                                else dict(understat_id=key, is_home=True, id=str(minute) if shot_ids else None, result="SavedShot")))
                        for key, minute, xg in reports]
                path = Path(root) / name
                pq.write_table(pa.Table.from_pylist(rows), path)
                with self.db.transaction():
                    self.x("SET LOCAL ROLE vega_collect")
                    return load(self.db, name, path)

            keys, before = {}, {}
            for provider, name, load in files:
                keys[provider] = [self.key("match", provider, m) for m in (ours, theirs)]
                before[provider] = ingest._external_match_map(self.db, provider)
                a, b = keys[provider]
                self.assertEqual(write(provider, name, load, [(a, 21, .1), (b, 47, .2)]), (2, 2))
            self.settle()
            self.assertGone(theirs, ours)
            for provider, name, load in files:
                with self.subTest(provider):
                    def shots():
                        return self.x(f"""SELECT minute::int, round(xg::numeric, 1)::float FROM core.{provider}_shots
                                         WHERE season_id=%s AND match_id=%s ORDER BY 1""", SEASON, ours).fetchall()
                    a, b = keys[provider]
                    self.assertEqual(shots(), [(21, .1), (47, .2)])
                    with patch.object(ingest, "_external_match_map", return_value=before[provider]):
                        write(provider, name, load, [(a, 21, .1), (b, 47, .2)])
                    self.assertEqual(self.count(provider + "_shots", theirs), 0)
                    self.assertEqual(shots(), [(21, .1), (47, .2)])
                    for xg in (.1, .3, .3):
                        write(provider, name, load, [(a, 21, xg), (b, 47, .2)])
                        self.assertEqual(shots(), [(21, xg), (47, .2)])
                    write(provider, name, load, [(a, 21, .4), (a, 65, .5)])
                    self.assertEqual(shots(), [(21, .4), (47, .2), (65, .5)])
                    single = self.key("match", provider, ordinary)
                    write(provider, name, load, [(single, 21, .1), (single, 47, .2)])
                    write(provider, name, load, [(single, 21, .4)])
                    self.assertEqual(self.count(provider + "_shots", ordinary), 1)
                    if provider == "understat":
                        self.assertEqual(write(provider, name, load, [(a, 21, .6)], shot_ids=False), (1, 0))
                        self.assertEqual(shots(), [(21, .4), (47, .2), (65, .5)])
                        self.assertEqual(self.one("""SELECT outcome FROM ops.match_observations
                                                 WHERE match_id=%s AND provider='understat' AND family='shots'""", ours), "conflict")
                        self.assertEqual(write(provider, name, load, [(a, 21, .6), (a, 65, .5)]), (2, 2))
                        self.assertEqual(shots(), [(21, .6), (47, .2), (65, .5)])
                        self.assertEqual(self.one("""SELECT outcome FROM ops.match_observations
                                                 WHERE match_id=%s AND provider='understat' AND family='shots'""", ours), "ok")

    def test_pitch_refresh_keeps_the_other_sources_extra_measurements(self):
        from vega.normalize import NormalizedFamily
        from vega.store import Store
        match, _, _, _, player = self.reloaded()
        def key(kind, ident):
            return self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type=%s AND provider='pitchapi' AND entity_id=%s", kind, ident)
        row = dict(minute=52, team_id=key("team", self.home), player_id=key("player", player))
        shot, event = NormalizedFamily(), NormalizedFamily()
        shot.add("shots", dict(row, shot_no=1, provider_shot_key="s_abc001", period="first_half", outcome="saved", xg=0.25))
        event.add("match_events", dict(row, seq=1, period="first_half", event_type="yellow_card"))
        store = Store(self.db)
        for attempt in range(2):
            self.assertEqual(store.save_family(match, "shots", shot), not attempt)
            self.assertEqual(store.save_family(match, "events", event), not attempt)
            self.assertReloaded(match)
        self.assertEqual(self.one("SELECT xg FROM core.shots WHERE season_id=%s AND match_id=%s", SEASON, match), 0.25)

    def test_event_repair_keeps_joined_clock_evidence_during_preview_and_rewrite(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import events_file
        from vega.panna import ingest
        match, account, home, person, _ = self.reloaded()
        with TemporaryDirectory() as root:
            path = Path(root) / "opta_events.parquet"
            card = account, "yellow_card", 52, 6, home, person, None
            events_file(path, [card])
            ingest.load_events(self.db, path)
            self.assertReloaded(match)
            self.x("""INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s,'events','opta')
                      ON CONFLICT (match_id,family) DO UPDATE SET provider='opta'""", match)
            with self.subTest("unchanged"):
                for dry in (True, False, False):
                    done = ingest.repair_opta_events(self.db, path, dry_run=dry)
                    self.assertEqual(done["matches_needing_repair"], 0)
                    self.assertReloaded(match)
            events_file(path, [card, (account, "yellow_card", 74, 0, home, person, None)])
            self.assertEqual(ingest.repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 1)
            for changed in (1, 0):
                self.assertEqual(ingest.repair_opta_events(self.db, path)["matches_repaired"], changed)
                self.assertEqual(self.x("""SELECT minute, period, minute_added FROM core.match_events
                                          WHERE season_id=%s AND match_id=%s ORDER BY seq""", SEASON, match).fetchall(),
                                 [(52, "first_half", 7), (74, "second_half", None)])

            # The second card was withdrawn and the first card moved.
            events_file(path, [(account, "yellow_card", 36, 6, home, person, None)])
            self.assertEqual(ingest.repair_opta_events(self.db, path)["matches_repaired"], 1)
            self.assertEqual(self.x("""SELECT minute, period, minute_added FROM core.match_events
                                      WHERE season_id=%s AND match_id=%s""", SEASON, match).fetchall(),
                             [(36, "first_half", None)])

    def test_shot_repairs_preserve_only_compatible_joined_details(self):
        from tempfile import TemporaryDirectory
        import pyarrow as pa
        import pyarrow.parquet as pq
        from test_panna_halves_e2e import shots_file, SAVED
        from vega.panna import ingest
        match, account, home, person, _ = self.reloaded()

        def observed():
            return self.x("""SELECT goal_crossed_y, situation FROM core.shots WHERE season_id=%s AND match_id=%s""",
                          SEASON, match).fetchall()

        with TemporaryDirectory() as root:
            path = Path(root) / "opta_shot_events.parquet"
            shots_file(path, [(account, 51, 52, 6, home, person, SAVED, None)])
            self.x("UPDATE core.shots SET situation='from_corner' WHERE season_id=%s AND match_id=%s", SEASON, match)
            ingest.load_shot_events(self.db, path)
            self.assertEqual(observed(), [(31, "from_corner")])
            for repair in (ingest.repair_shot_coords, ingest.repair_shot_situations):
                with self.subTest(repair.__name__):
                    counts = [repair(self.db, path, calc_conn=self.db, dry_run=dry)["rows_updated"] for dry in (True, False, False)]
                    self.assertEqual((counts, observed()), ([0, 0, 0], [(31, "from_corner")]))
            shots_file(path, [(account, 51, 52, 6, home, person, SAVED, "OpenPlay")])
            data = pq.read_table(path)
            for name in ("goalmouth_y", "goalmouth_z"):
                data = data.set_column(data.schema.get_field_index(name), name, pa.array([0.0]))
            pq.write_table(data, path)
            for repair in (ingest.repair_shot_coords, ingest.repair_shot_situations):
                self.assertEqual(repair(self.db, path, calc_conn=self.db)["rows_updated"], 1)
            self.assertEqual(observed(), [(None, "regular_play")])


    def test_shot_repairs_require_one_matching_observation_before_carrying_a_measurement(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, SAVED
        from vega.panna import ingest
        match, account, home, person, _ = self.reloaded()
        with TemporaryDirectory() as root:
            path = Path(root) / "opta_shot_events.parquet"
            original = (account, 51, 52, 6, home, person, SAVED, None)
            shots_file(path, [original])
            ingest.load_shot_events(self.db, path)
            for reason, cases in (
                ("other second", [(account, 51, 52, 7, home, person, SAVED, None)]),
                ("unknown player", [(account, 51, 52, 6, home, "changed", SAVED, None)]),
                ("ambiguous", [original, (account, 52, 52, 6, home, person, SAVED, None)]),
            ):
                with self.subTest(reason):
                    self.x("""UPDATE core.shots SET situation='from_corner', goal_crossed_y=31
                              WHERE season_id=%s AND match_id=%s""", SEASON, match)
                    shots_file(path, cases)
                    for repair in (ingest.repair_shot_coords, ingest.repair_shot_situations):
                        counts = [repair(self.db, path, calc_conn=self.db, dry_run=dry)["rows_updated"]
                                  for dry in (True, False, False)]
                        self.assertEqual(counts, [1, 1, 0])
                    self.assertEqual(self.x("""SELECT goal_crossed_y, situation FROM core.shots
                                              WHERE season_id=%s AND match_id=%s""", SEASON, match).fetchall(),
                                     [(None, None)])

    def test_retired_shot_repair_keys_must_agree_and_never_override_a_live_key(self):
        from tempfile import TemporaryDirectory
        import pyarrow as pa
        import pyarrow.parquet as pq
        from vega.panna import ingest
        match = self.match(self.edition, self.home, self.away, date(SEASON, 12, 3))
        first = self.key("match", "opta", match, current=False)
        second = self.key("match", "opta", match, current=False)
        self.x("""INSERT INTO core.shots (season_id, match_id, team_id, shot_no, provider_shot_key, x, situation)
                  VALUES (%s,%s,%s,1,'51',15,'from_corner'), (%s,%s,%s,2,'s_52',25,'from_corner')""",
               SEASON, match, self.home, SEASON, match, self.home)

        with TemporaryDirectory() as root:
            path = Path(root) / "opta_shot_events.parquet"

            def write(rows):
                pq.write_table(pa.Table.from_pylist([
                    dict(match_id=account, event_id=key, x=x, y=50, goalmouth_y=None, goalmouth_z=None, situation=sit)
                    for account, key, x, sit in rows]), path)

            def check(expected):
                for repair in (ingest.repair_shot_coords, ingest.repair_shot_situations):
                    counts = [repair(self.db, path, calc_conn=self.db, dry_run=dry, chunk_size=1)["rows_updated"]
                              for dry in (True, False, False)]
                    self.assertEqual(counts, [expected, expected, 0])

            write([(first, "51", 90, "OpenPlay"), (second, "51", 50, "Penalty"), (first, "s_52", 80, "OpenPlay")])
            check(0)
            self.assertEqual(self.one("""SELECT count(*) FROM ops.identity_review
                                        WHERE provider_key IN (%s, %s) AND status='pending'""",
                                      f"retired_shot_coord_conflict:{match}", f"retired_shot_situation_conflict:{match}"), 2)
            write([(first, "51", 90, "OpenPlay"), (second, "51", 90, "OpenPlay"), (first, "s_52", 80, "OpenPlay")])
            check(1)
            live = self.key("match", "opta", match)
            write([(first, "51", 50, "Penalty")])
            check(0)
            write([(first, "51", 30, "Penalty"), (live, "51", 90, "OpenPlay")])
            check(0)
            self.assertEqual(self.x("""SELECT provider_shot_key, situation FROM core.shots
                                      WHERE season_id=%s AND match_id=%s ORDER BY shot_no""", SEASON, match).fetchall(),
                             [("51", "regular_play"), ("s_52", "from_corner")])

    def test_numeric_shot_repair_reads_only_the_requested_season_and_clears_orphan_zeros_once(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, SAVED
        from vega.panna import ingest
        match, account, home, person, _ = self.reloaded()
        self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, x, y)
                  VALUES (%s,%s,%s,2,'52',0,0), (%s,%s,%s,3,'s_53',0,0)""",
               SEASON, match, self.home, SEASON, match, self.home)
        for sql, args, before in (
            (ingest._KEYED_SHOT_MATCHES, ([match], SEASON),
             "SELECT DISTINCT match_id FROM core.shots WHERE provider_shot_key ~ '^[0-9]+$'"),
            (ingest._SHOT_SENTINELS, ([SEASON],),
             """SELECT season_id, match_id, provider_shot_key FROM core.shots WHERE provider_shot_key ~ '^[0-9]+$'
                AND ((x=0 AND y=0) OR (goal_crossed_y=0 AND goal_crossed_z=0))"""),
        ):
            delta = f"""WITH expected AS ({before}), actual AS ({sql})
                        (TABLE expected EXCEPT ALL TABLE actual) UNION ALL (TABLE actual EXCEPT ALL TABLE expected)"""
            self.assertEqual(self.x(delta, *args).fetchall(), [])
            stack = [self.one("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, *args)[0]["Plan"]]
            scanned = set()
            while stack:
                node = stack.pop()
                self.assertEqual(node["Temp Written Blocks"], 0)
                if relation := node.get("Relation Name"):
                    scanned.add(relation)
                    self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], 3)
                stack.extend(node.get("Plans", []))
            self.assertEqual(scanned, {f"shots_s{SEASON}"})

        def state():
            return self.x("""SELECT provider_shot_key, x, y, xmin, updated_at FROM core.shots
                             WHERE season_id=%s AND match_id=%s ORDER BY shot_no""", SEASON, match).fetchall()

        with TemporaryDirectory() as root:
            path = Path(root) / "opta_shot_events.parquet"
            shots_file(path, [("unrelated", 51, 52, 6, home, person, SAVED)])
            for dry in (True, False):
                counts = ingest.repair_shot_coords(self.db, path, calc_conn=self.db, dry_run=dry)
                self.assertEqual((counts["rows_updated"], counts["sentinel_zeros_nulled"]), (1, 1))
            once = state()
            self.assertEqual([r[:3] for r in once[1:]], [("52", None, None), ("s_53", 0, 0)])
            self.assertEqual(ingest.repair_shot_coords(self.db, path, calc_conn=self.db)["rows_updated"], 0)
            self.assertEqual(state(), once)

    def test_manual_replay_keeps_the_same_merged_details_as_a_normal_import(self):
        from tempfile import TemporaryDirectory
        from test_panna_halves_e2e import shots_file, events_file, SAVED
        from vega.panna import ownership
        match, account, home, person, _ = self.reloaded()
        self.x("UPDATE core.shots SET provider_shot_key='51' WHERE season_id=%s AND match_id=%s", SEASON, match)
        for family in ("shots", "events"):
            self.x("""INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s,%s,'opta')
                      ON CONFLICT (match_id,family) DO UPDATE SET provider='opta'""", match, family)
        with TemporaryDirectory() as root:
            shots_file(Path(root) / "opta_shot_events.parquet", [(account, 51, 52, 6, home, person, SAVED)])
            events_file(Path(root) / "opta_events.parquet", [(account, "yellow_card", 52, 6, home, person, None)])
            done = ownership._replay_opta_match_facts_from_parquets(
                self.db, [(SEASON, match, account)], replay_actions=False, replay_events=True,
                replay_shots=True, allow_remote=False, dry_run=False, scratch_dir=Path(root))
            self.assertEqual(done["replayed_events_mids"], {match})
            self.assertEqual(done["replayed_shots_mids"], {match})
            self.assertReloaded(match)

    def test_retiring_the_only_job_keeps_its_pending_network_retry_due(self):
        from vega import jobs, planner
        from vega.store import Store
        day = date(SEASON, 12, 3)
        ours = self.match(self.edition, self.home, self.away, day, by="both")
        theirs = self.match(self.edition, self.home, self.away, day)
        now = self.one("SELECT clock_timestamp()")
        jobs.enqueue(self.db, "details", "network", entity_type="match", entity_id=theirs, run_after=now)
        job = jobs.claim(self.db, "details", now=now)
        lease = (job["id"], job["lease_token"])
        store = Store(self.db)
        store.record_failure(theirs, "network", "TRANSPORT_ERROR", lease=lease)
        jobs.fail(self.db, *lease, "TRANSPORT_ERROR", now=now)
        due = self.one("SELECT run_after FROM ops.fetch_jobs WHERE id=%s", job["id"])
        self.assertEqual(due, now + timedelta(seconds=30))
        store.record_failure(theirs, "advanced", "TRANSPORT_ERROR")
        self._manual_pair(ours, theirs)
        self.assertGone(theirs, ours)
        self.assertEqual(planner._missing(self.db, due - timedelta(seconds=1)), 0)
        self.assertEqual(planner._missing(self.db, due), 1)
        self.assertEqual(planner._missing(self.db, due + timedelta(days=1)), 0)
        self.assertEqual(self.x("""SELECT entity_id, family FROM ops.fetch_jobs WHERE state='pending'
                                   AND lane='details' AND entity_type='match'""").fetchall(), [(ours, "network")])

    def test_a_merge_closes_fulfilled_requests_and_retains_unanswered_ones(self):
        ours, theirs = self.final()
        self.x("""INSERT INTO ops.missing_match_data(match_id, family, reason, requests, next_request_at)
                  VALUES (%s,'events','empty',3,NULL), (%s,'network','unavailable',1,now()),
                         (%s,'advanced','empty',2,now()), (%s,'network','unavailable',3,NULL),
                         (%s,'shots','empty',2,now())""",
               ours, ours, theirs, theirs, theirs)
        self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, minute, outcome)
                  VALUES (%s,%s,%s,1,18,'saved')""", SEASON, ours, self.home)
        self.x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute)
                  VALUES (%s,%s,%s,1,'yellow_card',24)""", SEASON, theirs, self.home)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(theirs, ours)
        self.assertNothing(self.edition)
        self.assertEqual(self.x("""SELECT match_id, family::text, requests, next_request_at IS NOT NULL
                                  FROM ops.missing_match_data ORDER BY 2""").fetchall(),
                         [(ours, "advanced", 2, True), (ours, "network", 1, True)])

    def test_interrupted_cleanup_is_visible_before_and_after_the_merge(self):
        ours, theirs = self.final()
        def incomplete(conn, calc, summary):
            summary["status"] = "incomplete"

        with patch("vega.panna.fixture_doubles._drain_fixture_agg_pending", side_effect=incomplete):
            done = self.settle()
        self.assertEqual((done["status"], done["merged"]), ("incomplete", 0))
        self.assertEqual(self.ids(self.edition), {ours, theirs})
        with patch("vega.panna.reconcile._drain_fixture_agg_pending", side_effect=incomplete):
            done = self.settle()
        self.assertEqual((done["status"], done["merged"]), ("incomplete", 1))
        self.assertGone(theirs, ours)
        self.assertEqual(self.settle()["status"], "ok")
        self.assertNothing(self.edition)

    def test_differing_provider_keys_preserve_all_periods_once_in_either_direction(self):
        full = {"first_half": 16, "second_half": 8, "extra_time": 8, "penalties": 9}
        regular = dict(list(full.items())[:2])
        for i, orders in enumerate(((regular, full), (full, regular), (full, full))):
            edition, (a, b) = self.league(f"Final {i}", 2)
            ids = []
            for provider, counts in zip(("pitchapi", "opta"), orders):
                match = self.match(edition, a, b, date(2026, 12, 12), by=provider, score=(0, 0),
                                   round="Clausura - Final" if provider == "pitchapi" else None)
                ids.append(match)
                number = 0
                for period, n in counts.items():
                    for j in range(n):
                        number += 1
                        minute = {"first_half": 11, "second_half": 49, "extra_time": 91, "penalties": 121}[period] + j
                        self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, period, minute, outcome, x, y)
                                  VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 91, 50)""", SEASON, match, (a, b)[j % 2],
                               number, f"{match}-{number}", period, minute, "goal" if period == "penalties" and j < 6 else "saved")
            self.assertEqual(self.settle()["merged"], 1)
            self.assertGone(ids[1], ids[0])
            self.assertNothing(edition)
            self.assertEqual(dict(self.x("SELECT period, count(*) FROM api.match_shots WHERE season_id = %s AND match_id = %s GROUP BY 1",
                                         SEASON, ids[0]).fetchall()), full)

    def test_a_conflict_within_one_period_holds_both_preview_and_apply(self):
        pair = self.final()
        for match, shots in zip(pair, (6, 8)):
            self.x("""INSERT INTO core.team_match_stats(season_id, match_id, team_id, period, total_shots)
                      VALUES (%s,%s,%s,'first_half',%s)""", SEASON, match, self.home, shots)
        before = self.state()
        for dry in (True, False):
            result = self.settle(dry_run=dry)
            self.assertEqual((result["found"], result["merged"]), (0, 0), result)
            self.assertEqual(self.state(), before)
            self.assertEqual(self.ids(self.edition), set(pair))

    def test_a_shot_that_changes_while_waiting_for_a_lock_stops_the_plan(self):
        from vega.panna import fixture_doubles
        ours, theirs = self.final()
        players = self.players("One", "Two", "Three")
        for mid in (ours, theirs):
            self.told(mid, players, 11)
        merge = fixture_doubles._merge

        def change_before_lock(*args):
            self.x("UPDATE core.shots SET xgot=0.83 WHERE season_id=%s AND match_id=%s AND shot_no=1", SEASON, theirs)
            return merge(*args)

        with patch.object(fixture_doubles, "_merge", change_before_lock):
            self.assertEqual(self.settle()["merged"], 0)
        self.assertEqual(self.ids(self.edition), {ours, theirs})
        self.assertEqual(self.count("shots", theirs), 3)

    def test_ambiguous_enrichment_does_not_assign_a_period_by_guessing(self):
        ours, theirs = self.final()
        for match, n, period in ((ours, 1, None), (ours, 2, None), (theirs, 1, "extra_time")):
            self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, period, minute, outcome, x, y)
                      VALUES (%s, %s, %s, %s, %s, %s, 95, 'saved', 91, 50)""", SEASON, match, self.home, n, f"{match}-{n}", period)
        before = self.state()
        preview, done = self.settle(dry_run=True), self.settle()
        self.assertEqual((len(preview["unsure"]), done["merged"], len(done["unsure"])), (1, 0, 1))
        self.assertEqual(self.state(), before)

    def final_with_grades(self):
        ours, theirs = self.final()
        shared, double = self.players("Alexis Vega", "Paulinho", "Erik Lira", "Kevin Mier"), self.players("K. Mier")
        self.told(ours, shared, 12, saves=3)
        self.told(theirs, [*shared[:3], *double], 11, xg=0.4)
        self.x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, position)
                  SELECT season_id, match_id, team_id, player_id, 'Striker' FROM core.lineup_players
                  WHERE season_id=%s AND match_id=%s AND player_id=ANY(%s)""", SEASON, theirs, shared[:3])
        run = self.one("INSERT INTO agg.power_runs(kind, season_id, method_version) VALUES ('elo', %s, 'test') RETURNING id", SEASON)
        for match, z in ((ours, 1.5), (theirs, 1.1)):
            for player in (shared[0], *(double if match == theirs else ())):
                self.x("""INSERT INTO agg.player_match_grades(season_id, match_id, player_id, award_season, z, first_z, role, minutes, run_id) VALUES (%s, %s, %s, %s, %s, %s, 'ST', 90, %s)""",
                       SEASON, match, player, SEASON, z, z, run)
        self.x("""INSERT INTO ops.identity_review(entity_type, provider, provider_key, provider_name, candidate_entity_ids, reason, status)
                  VALUES ('match', 'opta', 'op_final', 'Toluca vs Cruz Azul', %s, 'CROSS_PROVIDER_DUPLICATE_MATCH', 'pending')""", sorted([ours, theirs]))
        return ours, theirs, shared

    def test_ld1_ld2_ld3_one_final_two_sources(self):
        ours, theirs, shared = self.final_with_grades()
        from vega.panna.identity_guard import baseline_report, require_preserved
        baseline_report(self.db, create=True)
        done = self.settle()
        report = require_preserved(self.db)
        self.x("RESET vega.native_identity_batch")
        self.assertEqual((report["opta_keys_lost"], report["batch_keys_lost"]), (0, 0))
        self.assertEqual((done["found"], done["merged"], done["held"]), (1, 1, []), done)
        self.assertGone(theirs, ours)
        # The goals are told once, with their own minutes; so are the shots and the eleven.
        self.assertEqual([m for (m,) in self.x("SELECT minute FROM core.match_events WHERE match_id = %s ORDER BY seq", ours)], [12, 22, 32])
        self.assertEqual([self.count(table, ours) for table in ("shots", "lineup_players", "player_match_stats", "opta_lineup_details")], [3, 4, 4, 3])
        # The blanks of the players both have are filled, nothing said is changed.
        self.assertEqual(self.x("SELECT xg, saves FROM core.player_match_stats WHERE match_id = %s AND player_id = %s", ours, shared[0]).fetchone(), (0.4, 3))
        self.assertEqual(self.x("SELECT home_score, away_score, home_score_ht, away_score_ht, status::text FROM core.matches WHERE id = %s", ours).fetchone(), (2, 1, 2, 0, "finished"))
        self.assertEqual({p for (p,) in self.x("SELECT provider::text FROM core.provider_ids WHERE entity_type = 'match' AND entity_id = %s AND is_current", ours)}, {"pitchapi", "opta"})
        self.assertEqual(self.x("SELECT player_id, first_z FROM agg.player_match_grades WHERE match_id IN (%s, %s)", ours, theirs).fetchall(), [(shared[0], 1.5)])
        self.assertEqual(self.x("SELECT status::text, resolved_entity_id FROM ops.identity_review WHERE provider_key = 'op_final'").fetchone(), ("linked", ours))
        self.assertNothing(self.edition)

    def pending_transfers(self):
        return self.x("""SELECT asset_name, checkpoint, xmin::text FROM ops.panna_sync_state
                         WHERE release_tag='_fixture_agg_pending' ORDER BY asset_name""").fetchall()

    def test_the_limit_also_protects_a_pending_transfer(self):
        ours, theirs, shared = self.final_with_grades()
        self.assertEqual(self.settle(dry_run=True)["found"], 1)
        with patch("vega.panna.reconcile._drain_fixture_agg_pending", side_effect=psycopg.errors.LockNotAvailable):
            self.assertEqual(self.settle()["status"], "incomplete")
        self.assertGone(theirs, ours)
        self.assertEqual(len(self.pending_transfers()), 1)
        for day in (10, 17):
            self.final(date(SEASON, 12, day))

        def state():
            return self.state(), self.pending_transfers(), self.x(
                "SELECT match_id, player_id, first_z, xmin::text FROM agg.player_match_grades ORDER BY 1, 2").fetchall()

        before = state()
        with patch("vega.panna.fixture_doubles.AT_MOST", 1):
            done = self.settle()
        self.assertEqual((done["status"], done["found"], done["merged"]), ("too_many", 2, 0))
        self.assertEqual(state(), before)
        self.assertEqual(self.settle()["merged"], 2)
        self.assertEqual(self.pending_transfers(), [])
        self.assertEqual(self.one("SELECT first_z FROM agg.player_match_grades WHERE match_id=%s AND player_id=%s",
                                  ours, shared[0]), 1.5)

    def test_retry_finishes_grades_and_closes_the_exact_review(self):
        ours, theirs, shared = self.final_with_grades()
        with patch("vega.panna.fixture_doubles.leave_unnamed_players", side_effect=psycopg.errors.LockNotAvailable):
            done = self.settle()
        self.assertEqual((done["status"], done["merged"]), ("incomplete", 1))
        self.assertGone(theirs, ours)
        self.assertEqual(self.one("SELECT count(*) FROM agg.player_match_grades WHERE match_id=%s", ours), 2)
        self.assertEqual(self.one("SELECT status FROM ops.identity_review WHERE provider_key='op_final'"), "pending")
        self.assertEqual(len(self.pending_transfers()), 1)
        for _ in range(2):
            done = self.settle()
            self.assertEqual((done["status"], done["merged"]), ("ok", 0))
            self.assertEqual(self.x("SELECT match_id, player_id, first_z FROM agg.player_match_grades").fetchall(),
                             [(ours, shared[0], 1.5)])
            self.assertEqual(self.x("SELECT status, resolved_entity_id FROM ops.identity_review WHERE provider_key='op_final'").fetchone(),
                             ("linked", ours))
            self.assertEqual(self.pending_transfers(), [])

    def pending_chain(self, first, middle, final, league_copy=False):
        from vega.panna.reconcile import _record_fixture_agg_pending_tx

        # The redirects were flattened at the second commit. The journals
        # still identify the first survivor of the match.
        self.x("INSERT INTO core.match_redirects(old_match_id, match_id) VALUES (%s,%s),(%s,%s)",
               first, final, middle, final)
        for old, kept in ((first, middle), (middle, final)):
            pairs = [(old, kept, SEASON)]
            _record_fixture_agg_pending_tx(self.db, f"fixture_merge_{old}_{old}_1", pairs=pairs,
                                           canon_recent=[], eds=[self.edition], first_z_canon_wins_pairs=pairs,
                                           league_copies={first} if league_copy and old == first else None)

    def test_a_repeated_redirect_closes_only_the_review_for_the_original_pair(self):
        final = self.match(self.edition, self.home, self.away, date(SEASON, 12, 1))
        self.pending_chain(101, 102, final, league_copy=True)
        for key, candidate in (("original", 102), ("unrelated", final)):
            self.x("""INSERT INTO ops.identity_review(entity_type, provider, provider_key, provider_name, candidate_entity_ids, reason, status)
                      VALUES ('match', 'opta', %s, 'Duplicate', %s, 'CROSS_PROVIDER_DUPLICATE_MATCH', 'pending')""",
                   key, [101, candidate])
        self.assertEqual(self.settle()["status"], "ok")
        self.assertEqual(self.x("""SELECT provider_key, status, resolved_entity_id FROM ops.identity_review
                                   WHERE provider_key IN ('original', 'unrelated') ORDER BY 1""").fetchall(),
                         [("original", "linked", final), ("unrelated", "pending", None)])

    def test_a_pending_chain_keeps_the_nearest_survivors_grade(self):
        player, = self.players("Same player")
        run = self.one("INSERT INTO agg.power_runs(kind, season_id, method_version) VALUES ('elo', %s, 'test') RETURNING id", SEASON)
        expected = {}
        for i, (first, middle, existing) in enumerate(((101, 102, None), (202, 201, None), (301, 302, 1.75))):
            final = self.match(self.edition, self.home, self.away, date(SEASON, 12, 1 + 7*i))
            expected[final] = 2.4 if existing is None else existing
            self.pending_chain(first, middle, final)
            for match, z in ((first, 1.3), (middle, 2.4), (final, existing)):
                if z is not None:
                    self.x("""INSERT INTO agg.player_match_grades(season_id, match_id, player_id, award_season, z, first_z, role, minutes, run_id)
                              VALUES (%s, %s, %s, %s, %s, %s, 'ST', 90, %s)""", SEASON, match, player, SEASON, z, z, run)
        self.assertEqual(len(self.pending_transfers()), 6)
        for _ in range(2):
            self.assertEqual(self.settle()["status"], "ok")
            grades = {mid: round(z, 2) for mid, z in self.x("SELECT match_id, first_z FROM agg.player_match_grades")}
            self.assertEqual(grades, expected)
            self.assertEqual(self.pending_transfers(), [])

    def test_an_opta_detail_cannot_place_a_starter_on_the_opposing_team(self):
        ours, theirs = self.final()
        player, = self.players("Paulinho")
        self._starter(ours, self.away, player, 7)
        self.x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, position)
                  VALUES (%s,%s,%s,%s,'Striker')""", SEASON, theirs, self.home, player)
        self.assertNothing(self.edition)

    def test_an_independently_identified_shirt_keeps_both_sources_measurements(self):
        ours, theirs = self.final()
        shared = self.players("Keeper A", "Keeper B", "Left", "Kevin Mier")
        other = self.players("K. Mier")[0]
        self.told(ours, shared, 12, saves=3)
        self.told(theirs, [*shared[:3], other], 12, xg=0.4)
        self.x("UPDATE core.lineup_players SET is_captain=true WHERE match_id=%s AND player_id=%s", theirs, other)
        self.assertEqual(self.settle()["merged"], 1)
        for _ in range(2):
            self.assertEqual(self.x("""SELECT s.player_id, s.xg, s.saves, l.is_captain
                                      FROM core.player_match_stats s JOIN core.lineup_players l USING (season_id, match_id, player_id)
                                      WHERE s.season_id=%s AND s.match_id=%s AND s.player_id IN (%s,%s)""",
                                     SEASON, ours, shared[3], other).fetchall(), [(shared[3], 0.4, 3, True)])
            self.assertEqual(self.one("SELECT count(*) FROM core.players WHERE id IN (%s,%s) AND merged_into IS NULL", other, shared[3]), 2)
            self.assertNothing(self.edition)

    def test_conflicting_measurements_on_the_same_shirt_keep_both_games(self):
        ours, theirs = self.final()
        shared = self.players("Keeper A", "Keeper B", "Left", "Kevin Mier")
        other = self.players("K. Mier")[0]
        self.told(ours, shared, 12, saves=3)
        self.told(theirs, [*shared[:3], other], 12)
        self.x("UPDATE core.player_match_stats SET saves=6 WHERE match_id=%s AND player_id=%s", theirs, other)
        self.assertEqual(self.settle()["merged"], 0)
        self.assertEqual(self.x("""SELECT player_id,saves FROM core.player_match_stats WHERE season_id=%s
                               AND match_id IN (%s,%s) AND player_id IN (%s,%s) ORDER BY player_id""",
                                SEASON, ours, theirs, shared[3], other).fetchall(), [(shared[3], 3), (other, 6)])

    def test_match_details_keep_their_players_and_conflicting_actions_stay_separate(self):
        for label in ("other shirt", "other action", "changed action", "other position", "equivalent action"):
            with self.subTest(label):
                self.edition, (self.home, self.away, *_) = self.league(label)
                ours, theirs = self.final()
                shared = self.players("Keeper A", "Keeper B", "Left", "Kevin Mier")
                other = self.players("K. Mier")[0] if label.startswith("other ") and label != "other position" else shared[3]
                self.told(ours, shared, 12)
                self.told(theirs, [*shared[:3], other], 12)
                if label in ("other shirt", "other position"):
                    table = "opta_lineup_details"
                    for mid, player, position in [(theirs, other, "Keeper"), (ours, shared[3], "Striker")]:
                        self.x("""INSERT INTO core.opta_lineup_details(season_id, match_id, team_id, player_id, position)
                                  VALUES (%s, %s, %s, %s, %s)""", SEASON, mid, self.away, player, position)
                        if label == "other shirt":
                            break
                else:
                    table = "match_actions"
                    for mid, player, minute in [(theirs, other, 28), (ours, shared[3], 29 if label == "changed action" else 28)]:
                        self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, event_id, team_id, player_id, minute, type_code)
                                  VALUES (%s, %s, 1, 2001, %s, %s, %s, 1)""", SEASON, mid, self.away, player, minute)
                        if label == "other action":
                            break
                def measurements():
                    return self.x(f"""SELECT to_jsonb(d), l.shirt_number FROM core.{table} d
                                      LEFT JOIN core.lineup_players l USING (season_id, match_id, player_id)
                                      WHERE d.season_id=%s AND d.match_id IN (%s,%s) ORDER BY d.match_id, d.player_id""",
                                  SEASON, ours, theirs).fetchall()
                before = measurements()
                self.settle()
                if label == "equivalent action":
                    self.assertGone(theirs, ours)
                    self.assertEqual(measurements(), [before[0]])
                else:
                    self.assertEqual(self.ids(self.edition), {ours, theirs})
                    self.assertEqual(measurements(), before)
                self.assertEqual(self.settle()["merged"], 0)

    def _starter(self, game, team, player, number):
        self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number)
                  VALUES (%s,%s,%s,%s,true,%s)""", SEASON, game, team, player, number)

    def test_a_retired_prediction_does_not_override_another_reports_bench(self):
        def match(day, **options):
            return self.match(self.edition, self.home, self.away, date(SEASON, 12, day),
                              round="12", score=(2, 1), **options)

        report = match(2, by="opta")
        played = match(3)
        postponed = match(10, status="postponed")
        player, = self.players("Bench")
        for mid, starter in ((report, False), (postponed, True)):
            self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                      VALUES (%s,%s,%s,%s,%s)""", SEASON, mid, self.home, player, starter)
        done = self.settle()
        self.assertEqual((done["merged"], done["held"]), (2, []))
        for mid in (report, postponed):
            self.assertGone(mid, played)
        self.assertEqual(self.x("SELECT match_id, player_id, is_starter FROM core.lineup_players").fetchall(),
                         [(played, player, False)])

    def test_a_prediction_cannot_make_a_twelfth_starter(self):
        day = date(SEASON, 12, 3)
        probable = self.match(self.edition, self.home, self.away, day, status="not_started")
        played = self.match(self.edition, self.home, self.away, day, by="opta")
        for number, player in enumerate(self.players(*[f"Person {n}" for n in range(12)]), 1):
            self._starter(probable if number == 12 else played, self.home, player, number)
        self.assertNothing(self.edition)
        self.x("DELETE FROM core.lineup_players WHERE season_id=%s AND match_id=%s AND shirt_number=11", SEASON, played)
        self.assertNothing(self.edition)
        self.x("DELETE FROM core.lineup_players WHERE season_id=%s AND match_id=%s", SEASON, probable)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.count("lineup_players", probable), 10)

    def test_partial_lineups_can_complete_eleven_without_creating_a_twelfth_starter(self):
        ours, theirs = self.final()
        for number, player in enumerate(self.players(*[f"Person {n}" for n in range(12)]), 1):
            self._starter(ours if number < 7 else theirs, self.home, player, number)
        self.assertNothing(self.edition)
        self.x("DELETE FROM core.lineup_players WHERE season_id=%s AND match_id=%s AND shirt_number=12", SEASON, theirs)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.count("lineup_players", ours), 11)

    def test_the_scorer_and_the_lineup_must_agree_on_the_team(self):
        day = date(SEASON, 12, 3)
        for label, own, away, expected in (("normal", None, True, 0), ("explicit", False, True, 0),
                                           ("same side", False, False, 1), ("own goal", True, True, 1)):
            with self.subTest(label):
                ed, (a, b, *_) = self.league(label)
                ours = self.match(ed, a, b, day)
                theirs = self.match(ed, a, b, day, by="opta")
                p = self.players("Player")[0]
                self._starter(ours, b if away else a, p, 10)
                self.x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,minute,event_type,player_id,is_own_goal)
                          VALUES (%s,%s,%s,1,65,'goal',%s,%s)""", SEASON, theirs, a, p, own)
                self.assertEqual(self.settle(dry_run=True)["found"], expected)
                self.assertEqual(self.settle()["merged"], expected)
                self.assertEqual(self.ids(ed), {ours} if expected else {ours, theirs})
                self.assertNothing(ed)

    def test_calendar_player_votes_cannot_override_a_conflict(self):
        for conflict in ("other provider", "birthday", "measurement", "action", "none"):
            with self.subTest(conflict):
                self.edition, (self.home, self.away, *_) = self.league("Shirts " + conflict)
                ours, theirs = self.final()
                p, q = self.players("Ali Camara", "Ali Camara")
                self.key("player", "pitchapi", p)
                self.key("player", "opta", q)
                self._starter(ours, self.home, p, 10)
                self._starter(theirs, self.home, q, 10)
                metric = """INSERT INTO core.opta_player_xmetrics(season_id, match_id, team_id, player_id, xg)
                            VALUES (%s,%s,%s,%s,0.3)"""
                self.x(metric, SEASON, theirs, self.home, q)
                if conflict == "other provider":
                    self.key("player", "opta", p)
                elif conflict == "birthday":
                    self.x("UPDATE core.players SET birth_date='2000-01-01' WHERE id=%s", p)
                    self.x("UPDATE core.players SET birth_date='2002-01-01' WHERE id=%s", q)
                elif conflict == "measurement":
                    self.x(metric, SEASON, ours, self.home, p)
                elif conflict == "action":
                    self.x("""INSERT INTO core.match_actions(season_id, match_id, ordinal, event_id, team_id, player_id, type_code)
                              VALUES (%s,%s,1,1001,%s,%s,1)""", SEASON, theirs, self.away, q)
                self._manual_pair(ours, theirs)
                self.assertEqual(self.ids(self.edition), {ours} if conflict == "none" else {ours, theirs})

    def test_shirt_alignment_cannot_duplicate_stats_already_under_one_identity(self):
        ours, theirs = self.final()
        p, q = self.players("Ali Camara", "Ali Camara")
        self._starter(ours, self.home, p, 10)
        self._starter(theirs, self.home, q, 10)
        for mid, xg, saves in ((ours, None, 3), (theirs, 0.4, None)):
            self.x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played, xg, saves)
                      VALUES (%s,%s,%s,%s,90,%s,%s)""", SEASON, mid, self.home, q, xg, saves)
        self.assertNothing(self.edition)
        self.x("UPDATE core.player_match_stats SET player_id=%s WHERE season_id=%s AND match_id=%s", p, SEASON, ours)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.x("SELECT player_id,minutes_played,xg,saves FROM core.player_match_stats WHERE season_id=%s AND match_id=%s",
                                SEASON, ours).fetchall(), [(p, 90, 0.4, 3)])
        self.assertNothing(self.edition)

    def test_the_second_save_cannot_reuse_an_exact_pair_in_the_same_minute(self):
        ours, theirs = self.final()
        for mid, n, key, xg in ((ours, 2, "51", None), (theirs, 9, "51", None), (theirs, 10, None, 0.6)):
            self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, provider_shot_key, minute, outcome, x, y, xg)
                      VALUES (%s,%s,%s,%s,%s,68,'saved',91,50,%s)""", SEASON, mid, self.home, n, key, xg)
        self.assertNothing(self.edition)
        # Reverse the keyed and unkeyed observations. The first pair still
        # consumes the only possible partner for the second save.
        self.x("""UPDATE core.shots SET provider_shot_key=CASE WHEN shot_no=10 THEN '52' END
                  WHERE season_id=%s AND match_id IN (%s,%s)""", SEASON, ours, theirs)
        self.assertNothing(self.edition)
        self.x("""UPDATE core.shots SET provider_shot_key='51' WHERE season_id=%s
                  AND match_id IN (%s,%s) AND shot_no<>10""", SEASON, ours, theirs)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.x("SELECT provider_shot_key,xg FROM core.shots WHERE season_id=%s AND match_id=%s ORDER BY 1",
                                SEASON, ours).fetchall(), [("51", None), ("52", 0.6)])
        self.assertNothing(self.edition)

    def test_a_one_sided_family_cannot_contradict_the_fixture(self):
        day = date(SEASON, 12, 3)
        for label in ("other side", "other side's figures", "other squad", "more goals", "wrong scorer side",
                      "scored after the final", "unplayed actions", "unplayed statistics", "other side's shot"):
            with self.subTest(label):
                ed, (a, b, outsider, *_) = self.league(label, 4)
                ours = self.match(ed, a, b, day)
                theirs = self.match(ed, a, b, day, "not_started" if label.startswith("unplayed") else "finished", by="opta")
                if label in ("other side's figures", "unplayed statistics"):
                    self.x("""INSERT INTO core.team_match_stats(season_id, match_id, team_id, period, total_shots)
                              VALUES (%s, %s, %s, 'all', 9)""", SEASON, theirs, a if label.startswith("unplayed") else outsider)
                elif label == "other squad":
                    self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                              VALUES (%s,%s,%s,%s,true)""", SEASON, theirs, outsider, self.players(label)[0])
                elif label == "other side's shot":
                    self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, minute, outcome)
                              VALUES (%s,%s,%s,1,25,'saved')""", SEASON, theirs, outsider)
                elif label == "unplayed actions":
                    self.x("""INSERT INTO core.match_actions(season_id, match_id, team_id, ordinal, minute, type_code)
                              VALUES (%s,%s,%s,1,25,1)""", SEASON, theirs, a)
                else:
                    for n in range(2 if label == "more goals" else 1):
                        team = {"other side": outsider, "wrong scorer side": b}.get(label, a)
                        self.x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,minute,event_type,score_home,score_away)
                                  VALUES (%s,%s,%s,%s,%s,'goal',%s,%s)""", SEASON, theirs, team, n, 14 + n * 10,
                               2 if label == "scored after the final" else None, 0 if label == "scored after the final" else None)
                before = self.state()
                preview = self.settle(dry_run=True)
                self.assertEqual(self.state(), before)
                results = [self.settle(), self.settle()]
                self.assertEqual(self.state(), before, results)
                self.assertEqual(self.ids(ed), {ours, theirs})
                self.assertEqual([r["found"] for r in (preview, *results)], [0, 0, 0])

    def test_one_player_cannot_appear_on_both_teams_across_stat_feeds(self):
        day = date(SEASON, 12, 3)
        for label in ("same side", "stats first", "advanced first"):
            with self.subTest(label):
                edition, (home, away, *_) = self.league(label, 4)
                ours = self.match(edition, home, away, day)
                theirs = self.match(edition, home, away, day, by="opta")
                player, = self.players("One")
                stats, advanced = (theirs, ours) if label == "advanced first" else (ours, theirs)
                self.x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played)
                          VALUES (%s, %s, %s, %s, 90)""", SEASON, stats, home, player)
                self.x("""INSERT INTO core.player_match_advanced(season_id, match_id, team_id, player_id, minutes_played)
                          VALUES (%s, %s, %s, %s, 90)""", SEASON, advanced, home if label == "same side" else away, player)
                if label == "same side":
                    self.settle()
                    self.assertGone(theirs, ours)
                    self.assertEqual([self.count(t, ours) for t in ("player_match_stats", "player_match_advanced")], [1, 1])
                    continue
                self.assertEqual(self.settle(dry_run=True)["found"], 0)
                self.settle()
                self._manual_pair(ours, theirs, explicit=label == "advanced first")
                self.assertEqual(self.ids(edition), {ours, theirs})

    def test_player_and_phase_goals_must_fit_the_same_scoreline(self):
        day = date(SEASON, 12, 3)
        for label in ("player total", "two scorers", "own goal", "first half", "second half", "half stats",
                      "a shootout total", "extra time", "other side's figures", "other side's passes"):
            with self.subTest(label):
                ed, (a, b, outsider, *_) = self.league(label, 4)
                draw = label == "a shootout total"
                score = (0, 0) if draw else (1, 0)
                ht = (1, 0) if label == "second half" else (0, 0)
                ours = self.match(ed, a, b, day, score=score, ht=ht)
                theirs = self.match(ed, a, b, day, score=score, by="opta")
                player, other = self.players("One", "Two")
                if label in ("player total", "two scorers", "own goal"):
                    for who in ([player, other] if label == "two scorers" else [player]):
                        self.x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, goals, own_goals)
                                  VALUES (%s, %s, %s, %s, %s, %s)""", SEASON, theirs, a, who,
                               {"player total": 2, "two scorers": 1, "own goal": 0}[label], int(label == "own goal"))
                elif label == "half stats":
                    self.x("""INSERT INTO core.player_match_half_stats(season_id, match_id, team_id, player_id, period, goals)
                              VALUES (%s, %s, %s, %s, 'first_half', 1)""", SEASON, theirs, a, player)
                elif label == "other side's figures":
                    self.x("""INSERT INTO core.player_match_advanced(season_id, match_id, team_id, player_id, minutes_played)
                              VALUES (%s, %s, %s, %s, 90)""", SEASON, theirs, outsider, player)
                elif label == "other side's passes":
                    self.x("""INSERT INTO core.pass_network_edges(season_id, match_id, team_id, from_player_id, to_player_id, passes)
                              VALUES (%s, %s, %s, %s, %s, 8)""", SEASON, theirs, outsider, player, other)
                elif label == "first half":
                    self.x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, period, minute)
                              VALUES (%s,%s,%s,1,'goal','first_half',30)""", SEASON, theirs, a)
                else:
                    if draw:
                        self.x("UPDATE core.matches SET home_penalty_score=1,away_penalty_score=0 WHERE id=%s", ours)
                    if label == "extra time":
                        self.x("UPDATE core.matches SET home_score_90=1,away_score_90=0 WHERE id=%s", ours)
                    period, minute = {"second half": ("second_half", 70), "extra time": ("extra_time", 99),
                                      "a shootout total": ("penalties", 121)}[label]
                    self.x("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, outcome, period, minute)
                              VALUES (%s,%s,%s,1,'goal',%s,%s)""", SEASON, theirs, b if draw else a, period, minute)
                before = self.state()
                results = [self.settle(dry_run=True), self.settle(), self.settle()]
                self.assertEqual(self.ids(ed), {ours, theirs}, results)
                self.assertEqual(self.state(), before)
                self.assertEqual([r["found"] for r in results], [0, 0, 0])

    def test_cannot_join_a_scorer_to_the_wrong_team_or_an_unattributed_goal_to_a_draw(self):
        day = date(SEASON, 12, 3)
        for label in ("other side", "missing side", "scoreboard"):
            with self.subTest(label):
                ed, (a, b, *_) = self.league(label)
                score = (0, 0) if label == "missing side" else (1, 0)
                ours = self.match(ed, a, b, day, score=score, ht=(0, 0))
                theirs = self.match(ed, a, b, day, score=score, by="opta")
                if label == "other side":
                    p = self.players("Player")[0]
                    self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                              VALUES (%s, %s, %s, %s, true)""", SEASON, ours, b, p)
                    self.x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, goals)
                              VALUES (%s, %s, %s, %s, 1)""", SEASON, theirs, a, p)
                elif label == "missing side":
                    self.x("""INSERT INTO core.shots(season_id, match_id, shot_no, minute, outcome)
                              VALUES (%s, %s, 1, 61, 'goal')""", SEASON, ours)
                else:
                    self.x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,minute,event_type,period,score_home,score_away)
                              VALUES (%s,%s,%s,1,16,'yellow_card','first_half',1,0)""", SEASON, theirs, a)
                before = self.state()
                results = [self.settle(dry_run=True), self.settle(), self.settle()]
                self.assertEqual(self.ids(ed), {ours, theirs}, results)
                self.assertEqual(self.state(), before)
                self.assertEqual([r["found"] for r in results], [0, 0, 0])

    def test_player_own_goals_and_per_half_figures_are_independent_views(self):
        day = date(SEASON, 12, 3)
        ours = self.match(self.edition, self.home, self.away, day, ht=(0, 0))
        theirs = self.match(self.edition, self.home, self.away, day, by="opta")
        player = self.players("Defender")[0]
        self.x("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, goals, own_goals)
                  VALUES (%s, %s, %s, %s, 0, 1)""", SEASON, theirs, self.away, player)
        self.x("""INSERT INTO core.player_match_half_stats(season_id, match_id, team_id, player_id, period, goals, own_goals)
                  VALUES (%s, %s, %s, %s, 'second_half', 0, 1)""", SEASON, theirs, self.away, player)
        self.x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, is_own_goal, period, minute)
                  VALUES (%s,%s,%s,1,'goal',true,'second_half',61)""", SEASON, theirs, self.home)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(theirs, ours)
        self.assertEqual([self.count(t, ours) for t in ("match_events", "player_match_stats", "player_match_half_stats")], [1, 1, 1])
        self.assertNothing(self.edition)

    def test_one_sided_team_stats_and_a_real_shootout_survive(self):
        ours = self.match(self.edition, self.home, self.away, date(SEASON, 12, 2), score=(0, 0))
        theirs = self.match(self.edition, self.home, self.away, date(SEASON, 12, 2), score=(0, 0), by="opta")
        self.x("UPDATE core.matches SET home_penalty_score=4,away_penalty_score=3 WHERE id=%s", theirs)
        self.x("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,total_shots)
                  VALUES (%s,%s,%s,'all',5)""", SEASON, theirs, self.away)
        self.x("""INSERT INTO core.match_events(season_id,match_id,team_id,seq,minute,event_type,period)
                  VALUES (%s,%s,%s,1,121,'goal','penalties')""", SEASON, theirs, self.away)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(theirs, ours)
        self.assertEqual(self.one("SELECT total_shots FROM core.team_match_stats WHERE season_id=%s AND match_id=%s", SEASON, ours), 5)
        self.assertEqual(self.count("match_events", ours), 1)
        self.assertEqual(self.settle()["merged"], 0)

    def test_incompatible_final_or_status_is_not_a_duplicate(self):
        day = date(SEASON, 12, 3)
        for label, ours, theirs, changes in (
            ("half exceeds final", {}, dict(score=(None, None), ht=(2, 0)), ""),
            ("round changed", dict(round="18"), dict(round="19"), ""),
            ("suspended replay", dict(status="suspended"), {}, ""),
            ("cancelled replay", dict(status="canceled"), {}, ""),
            ("abandoned copy", {}, dict(status="canceled"), ""),
            ("different legs", {}, {}, "leg=2"),
            ("extra time", {}, {}, "home_score_90=2,away_score_90=0"),
            ("shoot-out", {}, {}, "home_penalty_score=3,away_penalty_score=2"),
            ("missing away", {}, dict(score=(1, None)), ""),
        ):
            with self.subTest(label):
                ed, (a, b, *_) = self.league(label)
                first = self.match(ed, a, b, day, **ours)
                second = self.match(ed, a, b, day, by="opta", **theirs)
                if label == "different legs":
                    self.x("UPDATE core.matches SET leg=1 WHERE id=%s", first)
                if changes:
                    self.x(f"UPDATE core.matches SET {changes} WHERE id=%s", second)
                self.assertNothing(ed)

    def test_a_leg_cannot_disappear_or_a_falsely_unplayed_copy_supply_a_phase(self):
        day = date(SEASON, 12, 3)
        for label, status, change in (
            ("leg appears on only one feed", "finished", "leg=2"),
            ("says not started with a half", "not_started", "home_score_ht=1,away_score_ht=0"),
            ("says not started after finishing", "not_started", "first_finished_at=now()"),
        ):
            with self.subTest(label):
                ed, (a, b, *_) = self.league(label)
                first = self.match(ed, a, b, day)
                second = self.match(ed, a, b, day, status, by="opta")
                self.x(f"UPDATE core.matches SET {change} WHERE id=%s", second)
                self.settle()
                self.assertEqual(self.ids(ed), {first, second})
        ed, (a, b, *_) = self.league("both feeds identify leg two")
        first = self.match(ed, a, b, day)
        second = self.match(ed, a, b, day, by="opta")
        self.x("UPDATE core.matches SET leg=2 WHERE id IN (%s,%s)", first, second)
        self.settle()
        self.assertGone(second, first)
        self.assertEqual(self.one("SELECT leg FROM core.matches WHERE id=%s", first), 2)

    def test_a_third_candidate_arriving_before_the_edition_lock_stops_a_two_source_merge(self):
        from vega.panna import fixture_doubles
        ours, theirs = self.final()
        merge = fixture_doubles._merge

        def third(*args):
            self.match(self.edition, self.home, self.away, date(SEASON, 12, 4), score=(2, 1))
            return merge(*args)

        with patch.object(fixture_doubles, "_merge", third):
            self.assertEqual(self.settle()["merged"], 0)
        self.assertTrue({ours, theirs} <= self.ids(self.edition))

    def test_phase_and_round_are_rechecked_after_planning(self):
        from vega.panna import fixture_doubles
        ours, theirs = self.final()
        merge = fixture_doubles._merge

        def change_before_lock(*args):
            self.x("UPDATE core.matches SET round_id=%s,home_score_ht=3 WHERE id=%s",
                   self.round(self.edition, "Other"), theirs)
            return merge(*args)

        with patch.object(fixture_doubles, "_merge", change_before_lock):
            self.assertEqual(self.settle()["merged"], 0)
        self.assertEqual(self.ids(self.edition), {ours, theirs})

    def test_duplicates_keep_only_one_counterpart_per_shot_in_both_tables(self):
        day = date(SEASON, 12, 3)
        ours, theirs = [self.match(self.edition, self.home, self.away, day) for _ in range(2)]
        # Matching keys at 11, a key from the retiring copy at 22 and
        # details from an unkeyed row at 33 all complete one shot each.
        kept = [(1, 11, "a", None), (2, 22, None, 0.25), (3, 33, "c", None),
                (4, 44, "d", 0.5), (5, 55, "e", 0.625),
                (6, 66, "f", 0.75), (7, 66, "g", 0.875), (32767, 77, "h", 1.0)]
        incoming = [(1, 11, "a", 0.125), (2, 22, "b", None), (3, 33, None, 0.375),
                    (4, 44, "d", 0.25), (5, 55, "e", None), (6, 55, None, None),
                    (7, 66, None, None), (8, 77, "h", 1.0)]
        for mid, shots in ((ours, kept), (theirs, incoming)):
            for no, minute, key, xg in shots:
                # The last two shots disagree only about the second / last action.
                late = minute == 77 and mid == theirs
                self.x("""INSERT INTO core.shots(season_id, match_id, shot_no, minute, provider_shot_key, xg, second, updated_at)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,'epoch')""", SEASON, mid, no, minute, key, xg, 9 if late else 6)
                self.x("""INSERT INTO core.understat_shots(season_id, match_id, shot_no, minute, understat_shot_id, xg, last_action)
                          VALUES (%s,%s,%s,%s,%s,%s,%s)""", SEASON, mid, no, minute, key, xg, "rebound" if late else "pass")

        self._manual_pair(ours, theirs)
        self.assertGone(theirs, ours)
        # 44 has conflicting xG. The keeper at 55 is reserved for its keyed
        # counterpart. Both rows at 66 could cover the unkeyed shot. The
        # conflict at 77 must survive even when the last shot slot is in use.
        expected = [(1, 11, "a", 0.125), (2, 22, "b", 0.25), (3, 33, "c", 0.375), *kept[3:-1],
                    (8, 44, "d", 0.25), (9, 55, None, None), (10, 66, None, None),
                    (11, 77, "h", 1.0), kept[-1]]
        for table, field in (("shots", "provider_shot_key"), ("understat_shots", "understat_shot_id")):
            with self.subTest(table):
                self.assertEqual(self.x(f"""SELECT shot_no, minute, {field}, xg FROM core.{table}
                                            WHERE season_id=%s AND match_id=%s ORDER BY shot_no""", SEASON, ours).fetchall(), expected)
                self.assertEqual(self.count(table, theirs), 0)
        self.assertEqual(self.x("""SELECT shot_no FROM core.shots WHERE season_id=%s AND match_id=%s
                                 AND updated_at > 'epoch' ORDER BY shot_no""", SEASON, ours).fetchall(),
                         [(1,), (2,), (3,), (5,)])

        def stamps():
            return (self.x("""SELECT shot_no, xmin::text, updated_at FROM core.shots WHERE season_id=%s AND match_id=%s
                               ORDER BY shot_no""", SEASON, ours).fetchall(),
                    self.x("""SELECT shot_no, xmin::text FROM core.understat_shots WHERE season_id=%s AND match_id=%s
                               ORDER BY shot_no""", SEASON, ours).fetchall())

        before = stamps()
        self._manual_pair(ours, theirs)
        self.assertEqual(stamps(), before)

    def test_pitch_duplicates_do_not_orphan_a_video_measurement_when_the_shot_moves(self):
        day = date(SEASON, 12, 3)
        ours, other = [self.match(self.edition, self.home, self.away, day) for _ in range(2)]
        for match, minute in ((ours, 21), (other, 47)):
            self.x("""INSERT INTO core.shots(season_id, match_id, shot_no, team_id, outcome, minute)
                      VALUES (%s, %s, 1, %s, 'saved', %s)""", SEASON, match, self.home, minute)
        self.x("""INSERT INTO agg.shot_trajectories(season_id, match_id, shot_no, curve_label, swerve_signed_m, source)
                  VALUES (%s, %s, 1, 'swerve_left', -1.6, 'video_tracking')""", SEASON, other)
        self._manual_pair(ours, other)
        self.assertEqual(self.ids(self.edition), {ours, other})
        self.assertEqual(self.x("""SELECT curve_label, swerve_signed_m FROM api.match_shots
                                   WHERE season_id=%s AND match_id=%s AND shot_no=1""",
                                SEASON, other).fetchall(), [("swerve_left", -1.6)])
        self.x("DELETE FROM agg.shot_trajectories WHERE season_id=%s AND match_id=%s", SEASON, other)
        self._manual_pair(ours, other)
        self.assertGone(other, ours)
        self.assertEqual(self.count("shots", ours), 2)

    def test_only_one_copy_has_post_shot_measurements(self):
        ours, theirs = self.final()
        players = self.players("One", "Two", "Three")
        for mid in (ours, theirs):
            self.told(mid, players, 11)
        self.x("""INSERT INTO agg.shot_trajectories(season_id, match_id, shot_no, curve_label, agonetic_xgot)
                  VALUES (%s, %s, 1, 'straight', 0.65)""", SEASON, theirs)
        before = self.state()
        for dry in (True, False, False):
            with self.subTest(dry=dry):
                done = self.settle(dry_run=dry)
                self.assertEqual((done["found"], done["merged"]), (0, 0), done)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.one("""SELECT curve_label FROM api.match_shots WHERE season_id=%s AND
                                  match_id=api.internal_id('match',%s) AND shot_no=1""", SEASON, f"m_v{theirs:07d}"), "straight")

    def test_different_regular_rounds_still_require_the_same_starters(self):
        from vega.panna.identity_cli import rotate_team_key

        other = self.teams[2]
        for home, label in ((self.home, "1"), (other, "2")):
            match = self.match(self.edition, home, self.away, date(2026, 12, 3), round=label)
            for club in (home, self.away):
                self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                          VALUES (%s, %s, %s, %s, true)""", SEASON, match, club, self.players(label + str(club))[0])
        plan = rotate_team_key(self.db, canon_id=self.home, dup_id=other, dry_run=True)
        self.assertEqual(plan["first_blocking_reason"], "CONFLICTING_SAME_DAY_STARTERS")

    def test_an_interrupted_half_time_read_does_not_duplicate_a_forecast(self):
        ours, theirs = self.final()
        self.forecast(theirs)
        execute = type(self.db).execute

        def interrupt(conn, query, params=None, **kw):
            if conn is self.db and "FROM core.match_score_selections WHERE score_phase = 'half_time'" in str(query):
                raise psycopg.errors.LockNotAvailable()
            return execute(conn, query, params, **kw)

        with patch.object(type(self.db), "execute", interrupt):
            held = self.settle()["held"]
        self.assertEqual([pair["gone"] for pair in held], [theirs])
        self.assertEqual(self.x("SELECT match_id FROM agg.match_forecast_log").fetchall(), [(theirs,)])
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.x("SELECT match_id FROM agg.match_forecast_log").fetchall(), [(ours,)])

    def test_a_postponement_cannot_keep_the_forecast_of_a_refused_result(self):
        ours = self.match(self.edition, self.home, self.away, date(2026, 12, 3), round="3")
        theirs = self.match(self.edition, self.home, self.away, date(2026, 12, 2), by="opta")
        late = self.match(self.edition, self.home, self.away, date(2026, 12, 10), status="postponed", round="3")
        self.forecast(theirs)
        self.x("""INSERT INTO core.team_side_corrections(match_id,season_id,side,from_team,to_team,from_key,to_key,
                  correction,proof_sha256) VALUES (%s,%s,'home',%s,%s,'old','new','reviewed',repeat('0',64))""",
               theirs, SEASON, self.teams[2], self.home)
        done = self.settle()
        self.assertEqual((done["found"], done["merged"]), (2, 1))
        self.assertGone(late, ours)
        self.assertEqual(self.x("SELECT match_id FROM agg.match_forecast_log").fetchall(), [(theirs,)])

    def test_conflicting_published_forecasts_are_not_discarded(self):
        ours, theirs = self.final()
        self.forecast(ours)
        self.forecast(theirs)
        self.x("UPDATE agg.match_forecast_log SET home_win = 0.30, away_win = 0.45 WHERE match_id = %s", ours)
        self.assertEqual(self.settle()["merged"], 0)
        self.assertEqual(self.x("SELECT match_id, home_win FROM agg.match_forecast_log ORDER BY 1").fetchall(), [(ours, 0.30), (theirs, 0.45)])

    def forecast(self, match):
        self.x("""INSERT INTO agg.match_forecast_log(match_id, season_id, home_win, draw, away_win, home_goals, away_goals, rho, home_elo, away_elo, home_form, away_form,
                                                     model_version, kickoff_at, first_computed_at, computed_at)
                  VALUES (%s, 2026, 0.45, 0.25, 0.30, 1.5, 1.2, -0.02, 1550, 1500, 0.1, 0.0, 'v2', '2026-12-03T02:00Z', '2026-12-02T12:00Z', '2026-12-03T01:00Z')""", match)

    def _manual_pair(self, ours, theirs, explicit=False):
        from vega.panna import identity_cli, reconcile
        with psycopg.connect(DSN, autocommit=True) as calc:
            calc.execute("SET ROLE vega_calc")
            self.x("SET ROLE vega_collect")
            try:
                if explicit:
                    return identity_cli.repair_match_pairs(self.db, pairs=[(theirs, ours)], calc_conn=calc)
                return reconcile.repair_duplicate_entities(self.db, calc_conn=calc)
            finally:
                self.x("RESET ROLE")

    def test_manual_match_cleanup_keeps_the_own_goal_figure_for_later_replays(self):
        from vega.panna.halves import credit_own_goals, uncredit_own_goals
        day = date(SEASON, 12, 3)
        ours = self.match(self.edition, self.home, self.away, day, score=(1, 2))
        theirs = self.match(self.edition, self.home, self.away, day, score=(1, 2), by="opta")
        first, second, defender = self.players("Forward", "Visitor", "Defender")
        for seq, (minute, side, player) in enumerate(((20, self.home, first), (42, self.away, second), (65, self.away, defender)), 1):
            self.x("""INSERT INTO core.match_events(season_id, match_id, seq, minute, event_type, team_id, player_id, is_own_goal)
                      VALUES (%s,%s,%s,%s,'goal',%s,%s,%s)""", SEASON, theirs, seq, minute, side, player, player == defender)
        self.x("INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s,'events','opta')", theirs)
        self.x("""INSERT INTO ops.opta_goal_figures(season_id, match_id, player_id, team_id, goals, own_goals)
                  VALUES (%s,%s,%s,%s,0,1)""", SEASON, theirs, defender, self.home)
        self._manual_pair(ours, theirs, explicit=True)
        self.assertGone(theirs, ours)
        uncredit_own_goals(self.db, SEASON, [ours])
        self.assertEqual(self.one("SELECT team_id FROM core.match_events WHERE match_id=%s AND minute=65", ours), self.home)
        self.assertEqual(credit_own_goals(self.db, [(SEASON, ours)]), {ours})
        self.assertEqual(self.one("SELECT team_id FROM core.match_events WHERE match_id=%s AND minute=65 AND is_own_goal", ours), self.away)
        self.assertEqual(credit_own_goals(self.db, [(SEASON, ours)]), set())
        self.assertEqual(self.x("SELECT match_id, player_id, team_id, own_goals FROM ops.opta_goal_figures").fetchall(),
                         [(ours, defender, self.home, 1)])

    def test_conflicting_goal_reports_hold_the_pair_until_the_files_agree(self):
        ours, theirs = self.final()
        player, = self.players("Defender")
        for match, goals, own in ((ours, 1, 0), (theirs, 0, 1)):
            self.x("""INSERT INTO ops.opta_goal_figures(season_id, match_id, player_id, team_id, goals, own_goals)
                      VALUES (%s,%s,%s,%s,%s,%s)""", SEASON, match, player, self.home, goals, own)
        with self.assertRaisesRegex(ValueError, "CONFLICTING_OPTA_GOAL_FIGURES_PAYLOAD"):
            self._manual_pair(ours, theirs, explicit=True)
        self.assertEqual(self.ids(self.edition), {ours, theirs})
        self.x("UPDATE ops.opta_goal_figures SET goals=1, own_goals=0 WHERE match_id=%s", theirs)
        self._manual_pair(ours, theirs, explicit=True)
        self.assertGone(theirs, ours)
        self.assertEqual(self.x("SELECT match_id, player_id, goals, own_goals FROM ops.opta_goal_figures").fetchall(),
                         [(ours, player, 1, 0)])

    def test_matching_shirts_do_not_transfer_an_opta_own_goal_figure(self):
        ours, theirs = self.final()
        left, right = self.players("Ali Camara", "Ali Camara")
        self._starter(ours, self.home, left, 10)
        self._starter(theirs, self.home, right, 10)
        self.x("""INSERT INTO ops.opta_goal_figures(season_id, match_id, player_id, team_id, goals, own_goals)
                  VALUES (%s,%s,%s,%s,0,1)""", SEASON, theirs, right, self.home)
        self.assertEqual(self.settle()["merged"], 0)
        self.x("DELETE FROM ops.opta_goal_figures WHERE season_id=%s AND match_id=%s", SEASON, theirs)
        self.assertEqual(self.settle()["merged"], 1)

    def test_goal_figures_follow_a_team_correction_only_on_the_selected_match(self):
        from vega.panna.reconcile import _repoint_team_on_matches
        changed, other = self.final()
        player, = self.players("Defender")
        for match in (changed, other):
            self.x("""INSERT INTO ops.opta_goal_figures(season_id, match_id, player_id, team_id, goals, own_goals)
                      VALUES (%s,%s,%s,%s,0,1)""", SEASON, match, player, self.home)
        replacement = self.teams[2]
        _repoint_team_on_matches(self.db, self.home, replacement, {SEASON: [changed]})
        self.assertEqual(dict(self.x("SELECT match_id, team_id FROM ops.opta_goal_figures")),
                         {changed: replacement, other: self.home})

    def test_manual_match_cleanup_joins_only_corroborated_goals_and_shots(self):
        ours, theirs = self.final()
        players = self.players("A", "B", "C", "D")
        self.told(ours, players, 12, saves=1)
        self.told(theirs, players, 11, xg=0.4)
        for _ in range(2):
            self._manual_pair(ours, theirs)
            self.assertGone(theirs, ours)
            self.assertEqual([self.count(t, ours) for t in ("match_events", "shots")], [3, 3])
            self.assertEqual(self.one("SELECT count(*) FROM core.player_match_stats WHERE season_id=%s AND match_id=%s AND xg IS NOT NULL AND saves=1", SEASON, ours), 4)

    def test_manual_match_cleanup_holds_conflicting_goal_times(self):
        ours, theirs = self.final()
        players = self.players("A", "B", "C", "D")
        self.told(ours, players, 12)
        self.told(theirs, players, 11)
        self.x("UPDATE core.match_events SET minute=80 WHERE season_id=%s AND match_id=%s AND minute=11", SEASON, theirs)
        self._manual_pair(ours, theirs)
        self.assertEqual(self.ids(self.edition), {ours, theirs})

    def test_manual_match_selection_does_not_publish_six_goals_for_a_two_one(self):
        ours, theirs = self.final()
        players = self.players("A", "B", "C", "D")
        self.told(ours, players, 12)
        self.told(theirs, players, 11)
        self._manual_pair(ours, theirs, explicit=True)
        self.assertGone(theirs, ours)
        self.assertEqual([self.count(t, ours) for t in ("match_events", "shots")], [3, 3])

    def _both_forecasts(self):
        keeper, other = self.final()
        self.forecast(other)
        self.x("""INSERT INTO agg.match_lineup_forecasts(match_id, season_id, home_win, draw, away_win, home_goals, away_goals,
                  likely_home, likely_away, home_elo, away_elo, home_deviation, away_deviation, elo_per_unit)
                  VALUES (%s, 2026, 0.4, 0.3, 0.3, 1.5, 1.3, 1, 1, 1500, 1490, 10, 10, 1)""", other)
        return keeper, other

    def _forecasts_at(self, match, calc=None):
        rows = calc.execute if calc is not None else self.x
        self.assertEqual(rows("SELECT match_id,home_win FROM agg.match_forecast_log").fetchall(), [(match, 0.45)])
        self.assertEqual(rows("SELECT match_id,home_win FROM agg.match_lineup_forecasts").fetchall(), [(match, 0.4)])

    def test_automatic_rollback_drops_only_new_forecasts_before_retry(self):
        from vega.panna import reconcile
        keeper, other = self._both_forecasts()
        with patch.object(reconcile, "_record_fixture_agg_pending_tx", side_effect=psycopg.errors.LockNotAvailable) as checkpoint:
            result = self.settle()
        checkpoint.assert_called_once()
        self.assertEqual(result["merged"], 0)
        self.assertEqual(self.ids(self.edition), {keeper, other})
        self._forecasts_at(other)
        self.assertEqual(self.settle()["merged"], 1)
        self._forecasts_at(keeper)

    def test_manual_failure_after_commit_keeps_both_forecasts_through_retry(self):
        from vega.panna import identity_cli, reconcile
        keeper, other = self._both_forecasts()
        drain = reconcile._drain_fixture_agg_pending

        def fail_after_redirect(*args, **kwargs):
            if self.one("SELECT count(*) FROM core.match_redirects WHERE old_match_id=%s", other):
                raise InterruptedError
            return drain(*args, **kwargs)

        with psycopg.connect(DSN, autocommit=True) as calc:
            calc.execute("SET ROLE vega_calc")
            self.x("SET ROLE vega_collect")
            try:
                def run():
                    identity_cli.repair_match_pairs(self.db, pairs=[(other, keeper)], allow_loser_forecasts=True, calc_conn=calc)
                with patch.object(reconcile, "_drain_fixture_agg_pending", fail_after_redirect), self.assertRaises(InterruptedError):
                    run()
                self.assertEqual(self.ids(self.edition), {keeper})
                self._forecasts_at(keeper, calc)
                run()
                self._forecasts_at(keeper, calc)
            finally:
                self.x("RESET ROLE")

    def test_ld2_the_row_that_stays_takes_the_families_it_lacks(self):
        ours, theirs = self.final()
        self.told(theirs, self.players("A", "B", "C", "D"), 11)
        self.x("""INSERT INTO ops.provider_games(game_key, competition_code, season_year, played_on, home_club, away_club, home_score, away_score, minutes, shoot_out, match_id)
                  VALUES ('4700001', 'MEX1', 2026, '2026-12-03', '11', '12', 2, 1, 90, false, %s)""", theirs)
        self.x("INSERT INTO ops.match_reports(match_id, season_id, game_key, home_score, away_score, minutes, shoot_out) VALUES (%s, 2026, '4700001', 2, 1, 90, false)", theirs)
        self.x("""INSERT INTO agg.match_forecast_log(match_id, season_id, home_win, draw, away_win, home_goals, away_goals, rho, home_elo, away_elo, home_form, away_form,
                                                     model_version, kickoff_at, first_computed_at, computed_at)
                  VALUES (%s, 2026, 0.45, 0.25, 0.30, 1.5, 1.2, -0.02, 1550, 1500, 0.1, 0.0, 'v2', '2026-12-03T02:00Z', '2026-12-02T12:00Z', '2026-12-03T01:00Z')""", theirs)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual([self.count(table, ours) for table in ("match_events", "shots", "lineup_players", "player_match_stats")], [3, 3, 4, 4])
        self.assertEqual([self.one("SELECT match_id FROM ops.provider_games"), self.one("SELECT match_id FROM ops.match_reports")], [ours, ours])
        self.assertEqual(self.x("SELECT match_id, home_win FROM agg.match_forecast_log").fetchall(), [(ours, 0.45)])

    def test_ld1_opta_has_the_result_first(self):
        ours = self.match(self.edition, self.home, self.away, date(2026, 12, 3), "not_started")
        self.match(self.edition, self.home, self.away, date(2026, 12, 2), score=(2, 1), by="opta")
        self.assertEqual(self.settle()["merged"], 1)
        self.assertEqual(self.x("SELECT status::text, home_score, away_score FROM core.matches WHERE id = %s", ours).fetchone(), ("finished", 2, 1))

    def test_ld1_nothing_when_it_is_not_sure(self):
        day = date(2026, 12, 3)
        for label, rows in {
            "three days apart": [(0, "pitchapi", (2, 1)), (3, "opta", (2, 1))],
            "two scores": [(0, "pitchapi", (2, 1)), (0, "opta", (1, 1))],
            "two of ours": [(0, "pitchapi", (2, 1)), (2, "pitchapi", (2, 1)), (1, "opta", (2, 1))],
            "opta has both": [(0, "both", (2, 1)), (1, "opta", (2, 1))],
        }.items():
            with self.subTest(label):
                edition, teams = self.league(label, 4)
                for days, by, score in rows:
                    self.match(edition, teams[0], teams[1], day + timedelta(days=days), score=score, by=by)
                self.assertNothing(edition)


class MatchRepairs(Base):
    def repair(self, dry_run=False, **kwargs):
        from vega.panna.reconcile import repair_duplicate_entities

        with psycopg.connect(DSN, autocommit=True) as calc, contextlib.redirect_stderr(io.StringIO()):
            calc.execute("SET ROLE vega_calc")
            self.x("SET ROLE vega_collect")
            try:
                return repair_duplicate_entities(self.db, calc_conn=calc, dry_run=dry_run, **kwargs)
            finally:
                self.x("RESET ROLE")

    def histories(self, earlier, later, *, rounds=(None, None)):
        edition, (home, away, *_) = self.league("Reports")
        mids = []
        for records, label in zip((earlier, later), rounds):
            mid = self.match(edition, home, away, date(SEASON, 10, 4), round=label)
            mids.append(mid)
            self.x("""INSERT INTO core.match_h2h(season_id, match_id, home_wins, draws, away_wins, total_matches)
                      VALUES (%s,%s,2,0,0,2)""", SEASON, mid)
            for seq, day, score in records:
                self.x("""INSERT INTO core.match_h2h_meetings(season_id,match_id,seq,kickoff_at,home_team_id,away_team_id,
                          home_score,away_score,finished) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                       SEASON, mid, seq, date(SEASON, 1, day), home, away, *(score or (None, None)), score is not None)
        return mids

    def history(self):
        return self.x("""SELECT extract(day FROM kickoff_at)::int, home_score, away_score, finished
                         FROM core.match_h2h_meetings WHERE season_id=%s ORDER BY match_id,seq""", SEASON).fetchall()

    def test_a_corrected_previous_score_needs_review_before_combining_match_histories(self):
        mids = self.histories([(0, 3, (2, 1))], [(0, 3, (3, 1))])
        before = self.history()
        for attempt in range(2):
            self.assertEqual(self.repair()["pitch_dup_matches_merged"], 0)
            self.assertEqual(self.history(), before)
            self.assertEqual(self.x("""SELECT candidate_entity_ids FROM ops.identity_review
                                       WHERE reason='CONFLICTING_MATCH_H2H_MEETINGS_PAYLOAD'""").fetchall(), [(mids,)])

    def test_different_round_labels_do_not_bypass_the_previous_score_check(self):
        mids = self.histories([(0, 3, (2, 1))], [(0, 3, (3, 1))], rounds=("1", "2"))
        # When both reports have match data the correction also requires matching starters.
        for team in self.x("SELECT home_team_id,away_team_id FROM core.matches WHERE id=%s", mids[0]).fetchone():
            for n in range(5):
                player = self.one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", f"Player {team} {n}")
                for mid in mids:
                    self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                              VALUES (%s,%s,%s,%s,true)""", SEASON, mid, team, player)
        before = self.history()
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 0)
        self.assertEqual(self.history(), before)
        self.assertEqual(self.x("""SELECT count(*) FROM ops.identity_review
                                   WHERE reason='CONFLICTING_MATCH_H2H_MEETINGS_PAYLOAD'""").fetchone()[0], 1)

    def test_match_histories_merge_in_kickoff_order_even_with_a_sparse_last_sequence(self):
        self.histories([(32767, 3, (2, 1))], [(0, 9, (1, 0)), (1, 3, (2, 1))])
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 1)
        self.assertEqual(self.history(), [(9, 1, 0, True), (3, 2, 1, True)])
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 0)
        self.assertEqual(self.history(), [(9, 1, 0, True), (3, 2, 1, True)])

    def test_a_preview_and_its_final_score_are_one_previous_match(self):
        self.histories([(0, 3, None)], [(0, 3, (2, 1))])
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 1)
        self.assertEqual(self.history(), [(3, 2, 1, True)])

    def test_an_unknown_completion_flag_cannot_erase_a_different_score(self):
        mids = self.histories([(0, 3, (3, 1))], [(0, 3, (2, 1))])
        self.x("UPDATE core.match_h2h_meetings SET finished=NULL WHERE match_id=%s AND season_id=%s", mids[0], SEASON)
        before = self.history()
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 0)
        self.assertEqual(self.history(), before)

    def test_two_undated_wins_keep_their_multiplicity(self):
        self.histories([(0, 3, (2, 1)), (1, 9, (2, 1))], [(0, 3, (2, 1))])
        self.x("UPDATE core.match_h2h_meetings SET kickoff_at=NULL WHERE season_id=%s", SEASON)
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 1)
        self.assertEqual(self.history(), [(None, 2, 1, True)] * 2)

    def postponed(self, label, later="not_started"):
        edition, (home, away, *_) = self.league(label)
        gone = self.match(edition, home, away, date(SEASON, 9, 1), "postponed", round="6")
        stays = self.match(edition, home, away, date(SEASON, 9, 13), later, score=(2, 1), round="6")
        if later == "finished":
            self.x("UPDATE core.matches SET first_finished_at=match_date WHERE id=%s", stays)
        return gone, stays

    def test_postponements_with_scores_cannot_be_discarded_as_empty_dates(self):
        for later in ("not_started", "finished"):
            for phase in ("home_score_ht=3,away_score_ht=0", "away_score_90=0",
                          "home_score_et=0", "home_penalty_score=5,away_penalty_score=4"):
                old, _ = self.postponed(f"{later} {phase}", later)
                self.x(f"UPDATE core.matches SET {phase} WHERE id=%s", old)
        before = self.state()
        self.assertEqual(self.repair(dry_run=True)["pitch_dup_matches_found"], 0)
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 0)
        self.assertEqual(self.state(), before)
        old, replacement = self.postponed("Empty date")
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 1)
        self.assertGone(old, replacement)

    def test_postponement_rechecks_scores_written_after_planning(self):
        from vega.panna import reconcile

        old, replacement = self.postponed("Late result")
        merge = reconcile._execute_match_merges

        def late_score(*args, **kwargs):
            with psycopg.connect(DSN, autocommit=True) as other:
                other.execute("SET ROLE vega_collect")
                other.execute("SET lock_timeout='2s'")
                other.execute("UPDATE core.matches SET home_score_ht=3,away_score_ht=0 WHERE id=%s", (old,))
            return merge(*args, **kwargs)

        with patch.object(reconcile, "_execute_match_merges", late_score):
            done = self.repair()
        self.assertEqual((done["pitch_dup_matches_found"], done["pitch_dup_matches_merged"]), (1, 0))
        self.assertEqual(self.one("SELECT home_score_ht FROM core.matches WHERE id=%s", old), 3)
        self.assertIsNone(self.one("SELECT home_score_ht FROM core.matches WHERE id=%s", replacement))

    def test_dual_provider_suspension_yields_to_the_later_result_and_its_points(self):
        from vega import calculator

        edition, (home, away, *_) = self.league()
        day = date(SEASON, 9, 11)
        suspended = self.match(edition, home, away, day, "suspended", by="both")
        played = self.match(edition, home, away, day, score=(2, 1))
        stamp = self.one("UPDATE core.matches SET first_finished_at=match_date WHERE id=%s RETURNING first_finished_at", played)
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 1)
        self.assertGone(played, suspended)
        self.assertEqual(self.x("SELECT status,home_score,away_score,first_finished_at FROM core.matches WHERE id=%s",
                                suspended).fetchone(), ("finished", 2, 1, stamp))
        with psycopg.connect(DSN, autocommit=True) as calc:
            calc.execute("SET ROLE vega_calc")
            calculator.process_dirty(calc)
        self.assertEqual(self.one("SELECT points FROM agg.standings WHERE competition_season_id=%s AND team_id=%s", edition, home), 3)
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 0)

    def test_non_ghost_merges_keep_the_only_leg_and_playoff_flag(self):
        keep = []
        for i, (status, later, provider) in enumerate((
            ("finished", "finished", "pitchapi"), ("not_started", "finished", "pitchapi"),
            ("not_started", "not_started", "opta"),
        )):
            edition, (home, away, *_) = self.league(f"Playoff {i}")
            day = date(SEASON, 9, 11)
            keep.append(self.match(edition, home, away, day, status, by="pitchapi" if provider == "opta" else "both"))
            old = self.match(edition, home, away, day, later, by=provider)
            self.x("UPDATE core.matches SET leg=2,has_playoff=true WHERE id=%s", old)
        self.repair()
        self.assertEqual(self.x("SELECT id,leg,has_playoff FROM core.matches ORDER BY id").fetchall(),
                         [(mid, 2, True) for mid in keep])

    def test_one_canceled_survivor_blocks_all_the_leagues_postponements(self):
        from vega.panna import reconcile

        edition, teams = self.league(kind="league")
        schedule = self.once(edition, teams)
        for sides in list(schedule)[:2]:
            self.match(edition, *sides, date(SEASON, 12, 19), "postponed")
        before = self.ids(edition)
        merge = reconcile._execute_match_merges

        def cancel(*args, **kwargs):
            with psycopg.connect(DSN, autocommit=True) as other:
                other.execute("SET ROLE vega_collect")
                other.execute("SET lock_timeout='2s'")
                other.execute("""UPDATE core.matches SET status='canceled', home_score=NULL, away_score=NULL, first_finished_at=NULL
                                 WHERE id=%s""", (next(iter(schedule.values())),))
            return merge(*args, **kwargs)

        with patch.object(reconcile, "_execute_match_merges", cancel):
            done = self.repair()
        self.assertEqual((done["pitch_dup_matches_found"], done["pitch_dup_matches_merged"]), (2, 0))
        self.assertEqual(self.ids(edition), before)
        self.assertFalse(self.one("SELECT 1 FROM core.match_redirects"))

    def test_complete_home_and_away_schedule_holds_the_whole_edition_for_one_played_date(self):
        edition, teams = self.league(kind="league")
        schedule = self.once(edition, teams, by="both")
        old = [self.match(edition, *sides, date(SEASON, 12, 19), "postponed") for sides in list(schedule)[:2]]
        self.x("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute)
                  VALUES (%s, %s, %s, 0, 'goal', 9)""", SEASON, old[0], teams[0])
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 0)
        self.x("DELETE FROM core.match_events WHERE season_id=%s AND match_id=%s", SEASON, old[0])
        self.assertEqual(self.repair(dry_run=True)["pitch_dup_matches_found"], 2)
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 2)
        self.assertEqual(self.ids(edition), set(schedule.values()))

    def test_retired_opta_keys_cannot_replace_the_results_current_identifier(self):
        from datetime import datetime, timezone
        from vega.panna import reconcile

        edition, teams = self.league()
        day = datetime.now(timezone.utc).date() - timedelta(days=8)
        old, played = [], []
        for away in teams[1:4]:
            old.append(self.match(edition, teams[0], away, day, "postponed", by="opta"))
            played.append(self.match(edition, teams[0], away, day, by="opta"))
        merge = reconcile._execute_match_merges

        def retire(*args, **kwargs):
            with psycopg.connect(DSN, autocommit=True) as other:
                other.execute("SET ROLE vega_collect")
                other.execute("SET lock_timeout='2s'")
                other.execute("""UPDATE core.provider_ids SET is_current=false
                                 WHERE entity_type='match' AND provider='opta' AND entity_id=ANY(%s)""", ([old[0], played[1]],))
            return merge(*args, **kwargs)

        with patch.object(reconcile, "_execute_match_merges", retire):
            done = self.repair()
        self.assertEqual((done["opta_vs_opta_matches_found"], done["opta_vs_opta_matches_merged"]), (3, 1))
        self.assertGone(old[2], played[2])
        self.assertEqual(self.ids(edition), set(played + old[:2]))
        self.assertFalse(self.one("""SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='opta'
                                     AND entity_id=%s AND is_current""", played[1]))

    def long_reschedule(self, label):
        edition, teams = self.league(label, kind="league")
        day = date(SEASON, 9, 1)
        changes = []
        for home in teams:
            for away in teams:
                if home == away:
                    continue
                if len(changes) < 2:
                    pitch = self.match(edition, home, away, day, "postponed")
                    opta = self.match(edition, home, away, day + timedelta(days=56), "not_started", by="opta")
                    changes.append((opta, pitch))
                else:
                    self.match(edition, home, away, day, by="both")
        return edition, teams, changes

    def before_merging(self, change):
        from vega.panna import reconcile

        merge = reconcile._execute_match_merges

        def apply(*args, **kwargs):
            with psycopg.connect(DSN, autocommit=True) as other, patch.object(self, "db", other):
                other.execute("SET ROLE vega_collect")
                other.execute("SET lock_timeout='2s'")
                change()
            return merge(*args, **kwargs)

        with patch.object(reconcile, "_execute_match_merges", apply):
            return self.repair()

    def test_second_opta_key_arriving_before_the_match_locks_stops_retirement(self):
        league, (home, away, *_) = self.league("Two providers")
        day = date(SEASON, 10, 4)
        kept = self.match(league, home, away, day, by="both")
        other = self.match(league, home, away, day)
        self.assertEqual(self.repair(dry_run=True)["pitch_dup_matches_found"], 1)
        result = self.before_merging(lambda: self.key("match", "opta", other))
        self.assertEqual(result["pitch_dup_matches_merged"], 0)
        self.assertEqual(self.ids(league), {kept, other})
        self.assertEqual(self.repair()["pitch_dup_matches_found"], 0)
        self.assertEqual(self.x("""SELECT entity_id FROM core.provider_ids WHERE entity_type='match'
                                    AND provider='opta' AND is_current ORDER BY entity_id""").fetchall(),
                         [(kept,), (other,)])

    def test_a_shared_survivor_cannot_hide_conflicting_half_times(self):
        groups = []
        for label in ("Disputed half", "Agreement"):
            league, (home, away, *_) = self.league(label)
            games = [self.match(league, home, away, date(SEASON, 10, 4), score=(3, 0)) for _ in range(3)]
            groups.append((league, games))

        def change():
            for i, (_, (_, first, second)) in enumerate(groups):
                self.x("UPDATE core.matches SET home_score_ht=1,away_score_ht=0 WHERE id=%s", first)
                self.x("UPDATE core.matches SET home_score_ht=%s,away_score_ht=0 WHERE id=%s", 2 - i, second)

        result = self.before_merging(change)
        self.assertEqual((result["pitch_dup_matches_found"], result["pitch_dup_matches_merged"]), (4, 2))
        disputed, conflict = groups[0]
        agreed, complete = groups[1]
        self.assertEqual(self.ids(disputed), set(conflict))
        self.assertEqual(self.ids(agreed), {complete[0]})
        self.assertEqual(self.one("SELECT home_score_ht FROM core.matches WHERE id=%s", complete[0]), 1)
        self.assertEqual(self.repair()["pitch_dup_matches_merged"], 0)

    def test_long_reschedule_keeps_an_isolated_away_score_in_each_phase(self):
        protected = []
        for field in ("away_score_90", "away_score_et", "away_penalty_score"):
            edition, _, changes = self.long_reschedule(field)
            old, kept = changes[0]
            self.x(f"UPDATE core.matches SET {field}=1 WHERE id=%s", kept)
            protected.append((edition, self.ids(edition), field, kept))
        control, _, accepted = self.long_reschedule("No score")
        preview = self.repair(dry_run=True)
        self.assertEqual([(row["dup_mid"], row["canon_mid"]) for row in preview["sample_matches"]], accepted)
        self.assertEqual(self.repair()["matches_merged"], 2)
        self.assertEqual(len(self.ids(control)), 30)
        for edition, before, field, kept in protected:
            self.assertEqual(self.ids(edition), before)
            self.assertEqual(self.one(f"SELECT {field} FROM core.matches WHERE id=%s", kept), 1)

    def test_an_unrelated_long_reschedule_cannot_decide_a_ten_day_tie(self):
        edition, teams = self.league("Two meetings", kind="league")
        first = date(SEASON, 10, 1)
        for home in teams:
            for away in teams:
                if home == away:
                    continue
                if (home, away) == (teams[0], teams[1]):
                    continue
                self.match(edition, home, away, first - timedelta(days=70), by="both")
                if (home, away) == (teams[2], teams[3]):
                    self.match(edition, home, away, first, "postponed")
                    self.match(edition, home, away, first + timedelta(days=56), "not_started", by="opta")
                else:
                    self.match(edition, home, away, first + timedelta(days=72), by="both")
        home, away = teams[:2]
        earlier = self.match(edition, home, away, first, "not_started", round="1")
        later = self.match(edition, home, away, first + timedelta(days=20), "not_started", round="2")
        tied = self.match(edition, home, away, first + timedelta(days=10), "not_started", by="opta", round="2")
        disputed = self.match(edition, home, away, first - timedelta(days=6), "not_started", by="opta", round="3")
        before = self.ids(edition)
        for dry in (True, False, False):
            result = self.repair(dry_run=dry)
            self.assertNotIn(tied, {row["dup_mid"] for row in result["sample_matches"]})
            self.assertEqual(result["matches_merged"], 0)
            self.assertEqual(self.ids(edition), before)
            self.assertEqual(self.one("SELECT match_date FROM core.matches WHERE id=%s", later), first + timedelta(days=20))
        self.x("UPDATE core.matches SET round_id=(SELECT round_id FROM core.matches WHERE id=%s) WHERE id=%s",
               earlier, disputed)
        self.assertEqual(self.repair()["matches_merged"], 1)
        self.assertGone(disputed, earlier)

    def test_each_repair_pass_keeps_its_published_summary_fields(self):
        from datetime import datetime, timezone

        self.postponed("New date")
        self.long_reschedule("No scores")
        season, (home, away, *_) = self.league("Superseded")
        day = datetime.now(timezone.utc).date() - timedelta(days=8)
        self.match(season, home, away, day, "postponed", by="opta")
        self.match(season, home, away, day, by="opta")
        preview = self.repair(dry_run=True)
        fields = ["dup_mid", "canon_mid", "season_id", "rule", "dup_date", "canon_date", "home_team", "away_team"]
        for key in ("sample_pitch_dup_matches", "sample_matches"):
            self.assertEqual(list(preview[key][0]), fields + ["dup_score", "canon_score", "dup_status", "canon_status"])
        self.assertEqual(list(preview["sample_opta_vs_opta_matches"][0]), fields + ["dup_status", "canon_status", "canon_score"])

    def test_long_reschedule_checks_every_row_and_all_playoff_labels(self):
        editions = []
        for label in ("Play Offs", "Play-Offs", "Finals", "Apertura", None):
            edition, teams, _ = self.long_reschedule(label or "Undated fixture")
            if label:
                self.round(edition, label)
            else:
                self.match(edition, *teams[:2], None, "not_started")
            editions.append(edition)
        control, _, changes = self.long_reschedule("Regular season")
        before = {ed: self.ids(ed) for ed in editions}
        with self.subTest(stage="preview"):
            self.assertEqual(self.repair(dry_run=True)["matches_found"], 2)
        self.assertEqual(self.repair()["matches_merged"], 2)
        self.assertEqual({ed: self.ids(ed) for ed in editions}, before)
        self.assertEqual(len(self.ids(control)), 30)
        for old, kept in changes:
            self.assertGone(old, kept)

    def test_the_whole_schedule_must_still_be_regular_and_unplayed(self):
        extra, clubs, _ = self.long_reschedule("Extra date")
        scored, _, with_score = self.long_reschedule("First half")
        ended, _, with_result = self.long_reschedule("Late result")
        unchanged, _, ok = self.long_reschedule("Regular")

        def change():
            self.match(extra, *clubs[:2], date(SEASON, 12, 8), "not_started")
            self.x("UPDATE core.matches SET home_score_ht=1,away_score_ht=0 WHERE id=%s", with_score[0][0])
            self.x("""UPDATE core.matches SET status='finished',home_score=1,away_score=0,first_finished_at=now()
                      WHERE id=%s""", with_result[1][1])

        result = self.before_merging(change)
        self.assertEqual((result["matches_found"], result["matches_merged"]), (8, 2))
        self.assertEqual([len(self.ids(ed)) for ed in (extra, scored, ended, unchanged)], [33, 32, 32, 30])
        for old, kept in ok:
            self.assertGone(old, kept)

    def test_a_late_equidistant_match_holds_a_pair_in_either_direction(self):
        edition, teams = self.league()
        day = date(SEASON, 9, 1)
        pairs = []
        for away in teams[1:4]:
            kept = self.match(edition, teams[0], away, day)
            old = self.match(edition, teams[0], away, day + timedelta(days=1), by="opta")
            pairs.append((old, kept))

        def change():
            self.match(edition, teams[0], teams[1], day + timedelta(days=2), round="Second date")
            self.match(edition, teams[0], teams[2], day - timedelta(days=1), by="opta")

        done = self.before_merging(change)
        self.assertEqual((done["matches_found"], done["matches_merged"]), (3, 1))
        self.assertGone(*pairs[-1])
        self.assertEqual(len(self.ids(edition)), 7)

    def test_extra_time_still_needs_both_lineups_and_a_unique_opposite_record(self):
        day = date(SEASON, 10, 4)
        edition, teams = self.league("National Cup", kind="cup")
        home = teams[0]
        sheets = []
        for away, sides, copies in ((teams[1], (3, 2), 1), (teams[2], (3, 3), 2), (teams[3], (3, 3), 1)):
            kept = self.match(edition, home, away, day, score=(2, 1), ht=(1, 0))
            sheets.append(kept)
            old = [self.match(edition, home, away, day, score=(1, 1), by="opta", ht=(1, 0)) for _ in range(copies)]
            for team, count in zip((home, away), sides):
                for shirt in range(1, count + 1):
                    player = self.one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", f"Player {team} {shirt}")
                    for match in [kept, *old]:
                        self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number)
                                  VALUES (%s,%s,%s,%s,true,%s)""", SEASON, match, team, player, shirt)
        self.assertEqual(self.repair(dry_run=True)["matches_found"], 0)
        self.x("""UPDATE core.matches SET home_score_90=1, away_score_90=1,
                  home_score_et=2, away_score_et=1 WHERE id=ANY(%s)""", sheets)
        done = self.repair()
        self.assertEqual([pair["rule"] for pair in done["sample_matches"]], ["knockout_aet_same_day"])
        self.assertEqual(done["matches_merged"], 1)
        self.assertGone(old[0], kept)
        self.assertEqual(self.x("SELECT home_score,away_score FROM core.matches WHERE id=%s", kept).fetchone(), (2, 1))

    def test_the_age_rule_respects_the_friendly_code_and_a_late_name_correction(self):
        from datetime import datetime, timezone

        day = datetime.now(timezone.utc).date() - timedelta(days=8)
        editions, pairs = [], []
        for label in ("Matchs amicaux", "International matches", "League"):
            ed, (home, away, *_) = self.league(label)
            old = self.match(ed, home, away, day, "postponed", by="opta")
            played = self.match(ed, home, away, day, by="opta")
            editions.append(ed)
            pairs.append((old, played))
        self.x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                  SELECT 'competition','opta','Intl_Friendlies',competition_id FROM core.competition_seasons
                  WHERE id=%s""", editions[0])

        def correction():
            self.x("""UPDATE core.competitions SET name='International Friendlies'
                      WHERE id=(SELECT competition_id FROM core.competition_seasons WHERE id=%s)""", editions[1])

        done = self.before_merging(correction)
        self.assertEqual((done["opta_vs_opta_matches_found"], done["opta_vs_opta_matches_merged"]), (2, 1))
        self.assertEqual([len(self.ids(ed)) for ed in editions], [2, 2, 1])
        self.assertGone(*pairs[-1])

    def test_short_withdrawal_window_still_requires_the_remaining_opta_calendar(self):
        from datetime import datetime, timezone
        from tempfile import TemporaryDirectory
        import pyarrow as pa
        import pyarrow.parquet as pq

        edition, (home, away, rival, *_) = self.league()
        competition = self.one("SELECT competition_id FROM core.competition_seasons WHERE id=%s", edition)
        code = self.key("competition", "opta", competition, current=False)
        day = datetime.now(timezone.utc).date() - timedelta(days=5)
        old = self.match(edition, home, away, day, "postponed", by="opta")
        keeps = [self.match(edition, home, other, day, by="opta") for other in (away, rival)]
        keys = [key for key, in self.x("""SELECT provider_key FROM core.provider_ids WHERE entity_type='match'
                                          AND provider='opta' AND entity_id=ANY(%s) ORDER BY entity_id""", keeps)]
        self.assertEqual(self.repair()["opta_vs_opta_matches_merged"], 0)
        with TemporaryDirectory() as root:
            path = Path(root) / "opta_fixtures.parquet"
            for count, expected in ((1, 0), (2, 1)):
                pq.write_table(pa.table({"match_id": keys[:count], "competition": [code] * count,
                                         "season": [f"{SEASON}/{SEASON + 1}"] * count}), path)
                self.assertEqual(self.repair(opta_fixtures_path=path)["opta_vs_opta_matches_merged"], expected)
        self.assertGone(old, keeps[0])


class Postponed(Base):
    """LD-4, LD-9 to LD-13: a postponed row and the other match of its round."""

    def setUp(self):
        super().setUp()
        self.edition, self.teams = self.league("Liga Profesional", 8)
        self.home, self.away = self.teams[:2]

    def pair(self, day, moved, round=None, new="finished", new_round=None, **more):
        """(the postponed row, the other). The other is written second, as the provider gives it a new key."""
        gone = self.match(self.edition, self.home, self.away, day, "postponed", round=round)
        return gone, self.match(self.edition, self.home, self.away, day + timedelta(days=moved), new, round=new_round or round, **more)

    def test_a_played_match_survives_the_postponement_it_confirms(self):
        day = date(SEASON, 12, 1)
        postponed, replacement = self.pair(day, 7, "8", new="not_started")
        reported = self.match(self.edition, self.home, self.away, day, by="opta", score=(2, 1), round="8")
        before = self.state()
        for dry_run in (True, False):
            done = self.settle(dry_run)
            self.assertEqual([(p["gone"], p["stays"]) for p in done["pairs"]], [(reported, postponed)])
            self.assertEqual((done["status"], done["merged"]), ("ok", int(not dry_run)))
            if dry_run:
                self.assertEqual(self.state(), before)
        self.assertGone(reported, postponed)
        self.assertEqual(self.ids(self.edition), {postponed, replacement})
        self.assertEqual(self.x("SELECT status::text,home_score,away_score FROM core.matches WHERE id=%s", postponed).fetchone(),
                         ("finished", 2, 1))
        self.assertNothing(self.edition)

    def test_several_postponements_can_still_share_one_replacement(self):
        first, played = self.pair(date(SEASON, 12, 1), 14, "8")
        second = self.match(self.edition, self.home, self.away, date(SEASON, 12, 8), "postponed", round="8")
        self.assertEqual(self.settle()["merged"], 2)
        self.assertGone(first, played)
        self.assertGone(second, played)
        self.assertNothing(self.edition)

    def test_unlabeled_edition_stays_identifiable_in_preview_and_after_merges(self):
        first = self.pair(date(SEASON, 10, 5), 14, "8")
        self.edition, (self.home, self.away, *_) = self.league("Other League")
        self.x("UPDATE core.competition_seasons SET native_label=NULL WHERE id=%s", self.edition)
        second = self.pair(date(SEASON, 10, 5), 14, "8")
        before = self.state()
        labels = {"Liga Profesional 2026/2027": 1, f"Other League (#{self.edition})": 1}
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                report = self.settle(dry_run=dry_run)
                self.assertEqual(report["leagues"], labels)
                self.assertEqual({r["league"] for r in report["pairs"]}, set(labels))
                if dry_run:
                    self.assertEqual(self.state(), before)
                else:
                    self.assertEqual(report["merged"], 2)
                    for pair in (first, second):
                        self.assertGone(*pair)

    def test_same_round_postponement_cannot_validate_an_impossible_result(self):
        for label, status, change in (
            ("half exceeds final", "finished", "home_score_ht=2,away_score_ht=0"),
            ("unplayed with score", "not_started", "home_score=1,away_score=1"),
            ("shoot-out after a win", "finished", "home_penalty_score=4,away_penalty_score=3"),
        ):
            with self.subTest(label):
                self.edition, (self.home, self.away, *_) = self.league(label)
                gone, stays = self.pair(date(SEASON, 11, 5), 10, "14", new=status)
                self.x(f"UPDATE core.matches SET {change} WHERE id=%s", stays)
                self.assertNothing(self.edition)

    def test_a_postponed_leg_is_not_an_ordinary_round_with_a_new_date(self):
        gone, stays = self.pair(date(SEASON, 11, 5), 10, "14")
        self.x("UPDATE core.matches SET leg=1 WHERE id=%s", gone)
        self.settle()
        self.assertEqual(self.ids(self.edition), {gone, stays})

    def test_ld4_the_same_round(self):
        for i, (moved, new) in enumerate(((39, "finished"), (60, "not_started"), (-3, "finished"), (30, "awarded"))):
            with self.subTest(moved=moved, new=new):
                self.edition, (self.home, self.away, *_) = self.league(f"L{i}", 6)
                gone, stays = self.pair(date(2026, 11, 5), moved, "14", new)
                before = self.x("SELECT match_date, status::text, home_score, round_id FROM core.matches WHERE id = %s", stays).fetchone()
                self.assertEqual(self.settle()["merged"], 1)
                self.assertGone(gone, stays)
                self.assertEqual(self.x("SELECT match_date, status::text, home_score, round_id FROM core.matches WHERE id = %s", stays).fetchone(), before)
                self.assertNothing(self.edition)

    def test_nothing_when_it_is_another_match(self):
        day = date(2026, 12, 5)
        cases = {
            "LD-5 only the dates are close": dict(moved=10),
            "LD-7 the second meeting": dict(moved=158, round="16", new="not_started", new_round="34"),
            "LD-7 the second meeting has no round yet": dict(moved=158, round="16", new="not_started", new_round=("?", "regular")),
            "LD-9 a best of three": dict(moved=7, round=("Round One", "playoff")),
            "LD-9 a round named a semi-final": dict(moved=7, round="Clausura - Semi-finals"),
            "LD-10 both postponed": dict(moved=30, round="14", new="postponed"),
            "LD-10 the other is cancelled": dict(moved=30, round="14", new="canceled"),
        }
        for label, case in cases.items():
            with self.subTest(label):
                self.edition, (self.home, self.away, *_) = self.league(label, 6)
                self.pair(day, **case)
                self.assertNothing(self.edition)

    def test_ld10_two_results_and_a_replay(self):
        a, b, c, d = self.teams[2:6]
        for home, away, days, status in ((a, b, 3, "finished"), (c, d, 73, "canceled"), (d, c, 60, "awarded")):
            self.match(self.edition, home, away, date(2026, 9, 20), status, score=(3, 0))
            self.match(self.edition, home, away, date(2026, 9, 20) + timedelta(days=days), score=(1, 2))
        self.assertNothing(self.edition)

    def test_ld11_the_row_says_more_than_a_date(self):
        gone, stays = self.pair(date(2026, 11, 5), 39, "14")
        self.x("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute) VALUES (%s, %s, %s, 0, 'goal', 9)", SEASON, gone, self.home)
        other = self.match(self.edition, self.teams[2], self.teams[3], date(2026, 11, 5), "postponed", round="14")
        moved = self.match(self.edition, self.teams[2], self.teams[3], date(2026, 12, 14), round="14")
        done = self.settle()
        self.assertEqual((done["found"], done["merged"], [(h["gone"], h["stays"]) for h in done["held"]]), (2, 1, [(gone, stays)]), done)
        self.assertGone(other, moved)
        self.assertIsNotNone(self.one("SELECT 1 FROM core.matches WHERE id = %s", gone))

    def test_ld12_a_night_of_our_calculations_holds_nothing(self):
        from vega import dated_players, forecast, ml_observations, power
        self.once(self.edition, self.teams)
        with contextlib.redirect_stdout(io.StringIO()):
            power.refresh_elo(self.db)
        gone = self.match(self.edition, self.home, self.away, date(2027, 1, 5), "not_started", round="60")
        with contextlib.redirect_stdout(io.StringIO()):
            forecast.refresh(self.db, SEASON)
            dated_players.start_round()
            dated_players.drain(self.db)
            ml_observations.seed_initial_schedule_observations(self.db)
        self.assertTrue(self.one("SELECT count(*) FROM ml_shadow.fixture_schedule_revisions WHERE match_id = %s", gone))
        self.x("""INSERT INTO agg.match_forecast_log(match_id, season_id, home_win, draw, away_win, home_goals, away_goals, rho, home_elo, away_elo, home_form, away_form,
                                                     model_version, kickoff_at, first_computed_at, computed_at)
                  VALUES (%s, 2026, 0.45, 0.25, 0.30, 1.5, 1.2, -0.02, 1550, 1500, 0.1, 0.0, 'v2', '2027-01-05T18:00Z', '2027-01-02T12:00Z', '2027-01-04T12:00Z')""", gone)
        self.x("INSERT INTO core.match_h2h(season_id, match_id, home_wins, draws, away_wins) VALUES (%s, %s, 1, 2, 3)", SEASON, gone)
        player = self.one("INSERT INTO core.players(name) VALUES ('Probable') RETURNING id")
        self.x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (%s, %s, %s, %s, true)", SEASON, gone, self.home, player)
        self.x("INSERT INTO ops.match_watch(match_id) VALUES (%s)", gone)
        self.x("UPDATE core.matches SET status = 'postponed' WHERE id = %s", gone)
        stays = self.match(self.edition, self.home, self.away, date(2027, 2, 9), "not_started", round="60")
        done = self.settle()
        self.assertEqual((done["merged"], done["held"]), (1, []), done)
        self.assertGone(gone, stays)
        self.assertEqual(self.one("SELECT count(*) FROM agg.match_forecast_log"), 0)  # the forecast of a date that never came
        self.assertEqual(self.one("SELECT count(*) FROM core.lineup_players WHERE match_id = %s", stays), 0)

    def test_ld13_the_next_calendar_does_not_bring_it_back(self):
        from vega.normalize import EntityRef, NormalizedFamily
        from vega.store import Store
        gone, stays = self.pair(date(2026, 11, 5), 60, "14", "not_started")
        name = lambda kind, entity: self.one("SELECT provider_key FROM core.provider_ids WHERE entity_type = %s AND provider = 'pitchapi' AND entity_id = %s AND is_current", kind, entity)  # noqa: E731
        old, new, home, away = name("match", gone), name("match", stays), name("team", self.home), name("team", self.away)
        self.assertEqual(self.settle()["merged"], 1)
        rows = [{"id": old, "home_team_id": home, "away_team_id": away, "match_date": date(2026, 11, 5), "status": "postponed"},
                {"id": new, "home_team_id": home, "away_team_id": away, "match_date": date(2027, 1, 4), "status": "not_started"}]
        found = Store(self.db).save_matches(NormalizedFamily(rows={"core.matches": rows}, references=[EntityRef("team", home, {"name": "A"}), EntityRef("team", away, {"name": "B"})]), self.edition, family="league_matches")
        self.assertEqual((found, self.ids(self.edition)), ([stays, stays], {stays}))
        self.assertEqual(self.x("SELECT match_date::text, status::text FROM core.matches WHERE id = %s", stays).fetchone(), ("2027-01-04", "not_started"))

    def test_ld16_the_cups_of_the_public_files(self):
        self.edition, (self.home, self.away, *_) = self.league("FA Cup", 6, cup_key="open-matchday:ENG_CUP_fa-cup:2026/2027")
        self.pair(date(2026, 11, 5), 30, "2")
        self.assertNothing(self.edition)


class KnownOnce(Base):
    """LD-5 to LD-8, LD-14: the provider gave a match a new key with its new date, and no round says so. Opta has it once."""

    def league_of(self, name="Saudi", clubs=6):
        """A league Opta has whole: (edition, clubs, {(host, guest): match}). The first of January's matches are to come."""
        edition, teams = self.league(name, clubs)
        held = self.once(edition, teams, date(2026, 11, 1), by="both")
        self.x("""UPDATE core.matches SET status = 'not_started', home_score = NULL, away_score = NULL, first_finished_at = NULL
                  WHERE competition_season_id = %s AND match_date > '2026-12-26'""", edition)
        self.arrived(held.values(), 60)
        self.published(0)
        return edition, teams, held

    def arrived(self, matches, days):
        """The provider gave these rows their key so many days ago."""
        self.x("UPDATE core.provider_ids SET updated_at = now() - %s * interval '1 day' WHERE entity_type = 'match' AND entity_id = ANY(%s)", days, list(matches))

    def published(self, days, status="ok"):
        """Opta's calendar the import read last was published so many days ago."""
        self.x("""INSERT INTO ops.panna_sync_state(release_tag, asset_name, asset_updated_at, status) VALUES ('opta-latest', 'opta_fixtures.parquet', now() - %s * interval '1 day', %s)
                  ON CONFLICT (release_tag, asset_name) DO UPDATE SET asset_updated_at = EXCLUDED.asset_updated_at, status = EXCLUDED.status""", days, status)

    def beside(self, edition, match, days, status="postponed", **more):
        """The date the match had, or was given, in a row of its own."""
        home, away, day = self.x("SELECT home_team_id, away_team_id, match_date FROM core.matches WHERE id = %s", match).fetchone()
        return self.match(edition, home, away, day + timedelta(days=days), status, **more)

    def moved(self, edition, match, days):
        """A match to come given another date: the provider's new row, which Opta has, and the former one, which it has no more."""
        self.x("DELETE FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'opta' AND entity_id = %s", match)
        return self.beside(edition, match, days, "not_started", by="both")

    def test_old_first_leg_of_a_playoff_and_its_published_forecast_survive(self):
        self.published(0)
        firsts = []
        for age, source in ((6, "pitchapi"), (8, "pitchapi"), (8, "both")):
            edition, (a, b) = self.league(f"Series {age} {source}", 2)
            for i, (h, v, day) in enumerate(((a, b, 16), (b, a, 19), (a, b, 23))):
                match = self.match(edition, h, v, date(2027, 1, day), "not_started",
                                   by="both" if i else source, round=("Round One", "playoff"))
                if i == 0:
                    firsts.append(match)
                    self.arrived([match], age)
                    self.x("""INSERT INTO agg.match_forecast_log(match_id, season_id, home_win, draw, away_win, home_goals, away_goals,
                                 rho, home_elo, away_elo, home_form, away_form, model_version, kickoff_at, first_computed_at, computed_at)
                              VALUES (%s, 2026, 0.45, 0.25, 0.30, 1.5, 1.2, -0.02, 1550, 1500, 0.1, 0.0, 'v2',
                                      '2027-01-16T02:00Z', '2027-01-15T12:00Z', '2027-01-16T01:00Z')""", match)
        before = self.state()
        preview, done = self.settle(dry_run=True), self.settle()
        self.assertEqual((preview["pairs"], done["merged"]), ([], 0))
        self.assertEqual(self.state(), before)
        self.assertEqual(self.x("SELECT match_id FROM agg.match_forecast_log ORDER BY 1").fetchall(), [(i,) for i in firsts])

    def test_postponement_cannot_transfer_to_a_different_round_or_fake_opta_key(self):
        day = date(2026, 11, 12)
        for i, status in enumerate(("finished", "canceled", "suspended")):
            ed, (a, b) = self.league(f"Changed round {i}", 2)
            self.match(ed, a, b, day, "postponed", round="17")
            self.match(ed, a, b, day + timedelta(days=14), status, by="both", round="19")
        ed, (a, b) = self.league("PitchAPI only", 2)
        gone = self.match(ed, a, b, day, "postponed", round="17")
        kept = self.match(ed, a, b, day + timedelta(days=14), "not_started", round="17")
        self.match(ed, a, b, day + timedelta(days=18), "postponed", round="19")
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(gone, kept)
        self.assertNothing(ed)

    def test_a_published_but_empty_or_one_sided_surrounding_calendar_is_not_proof(self):
        day = date(SEASON, 12, 3)
        self.published(0)
        for label in ("no neighbours", "one club covered"):
            with self.subTest(label):
                ed, (a, b, c, *_) = self.league(label)
                gone = self.match(ed, a, b, day, "not_started")
                stays = self.match(ed, a, b, day + timedelta(days=7), "not_started", by="both")
                self.arrived([gone], 8)
                if label == "one club covered":
                    self.match(ed, a, c, day - timedelta(days=4), by="both")
                TwoSources.forecast(self, gone)
                self.assertNothing(ed)
                self.assertTrue({gone, stays} <= self.ids(ed))
                self.assertTrue(self.one("SELECT 1 FROM agg.match_forecast_log WHERE match_id=%s", gone))

    def test_an_intervening_return_leg_published_before_the_edition_lock_preserves_both_games(self):
        from vega.panna import fixture_doubles
        edition, _, held = self.league_of()
        first = list(held.values())[26]
        last = self.beside(edition, first, 7, "not_started")
        self.arrived([last], 10)
        before = self.settle(dry_run=True)
        self.assertEqual(before["found"], 1, before)
        merge = fixture_doubles._merge

        def third(*args):
            home, away, day = self.x("SELECT home_team_id,away_team_id,match_date FROM core.matches WHERE id=%s", first).fetchone()
            self.match(edition, away, home, day + timedelta(days=3), "not_started", by="both")
            return merge(*args)

        with patch.object(fixture_doubles, "_merge", third):
            self.assertEqual(self.settle()["merged"], 0)
        self.assertTrue({first, last} <= self.ids(edition))
        self.assertNothing(edition)

    def test_ld5_ld6_a_round_given_new_dates(self):
        edition, teams, held = self.league_of()
        matches = list(held.values())
        # As in Saudi Arabia (played + postponed, to come + postponed, to come twice) and in Argentina (brought forward).
        pairs = {self.beside(edition, matches[9], -21): matches[9], self.beside(edition, matches[4], 3): matches[4],
                 self.beside(edition, matches[25], -22): matches[25], matches[26]: self.moved(edition, matches[26], -28), matches[27]: self.moved(edition, matches[27], -28)}
        self.assertEqual({(p["gone"], p["stays"]) for p in self.settle(dry_run=True)["pairs"]}, set(pairs.items()))
        done = self.settle()
        self.assertEqual((done["found"], done["merged"], done["held"], done["unsure"]), (5, 5, [], []), done)
        for gone, stays in pairs.items():
            self.assertGone(gone, stays)
        self.assertEqual(self.ids(edition), {*matches, *pairs.values()} - set(pairs))
        self.assertNothing(edition)

    def test_ld6_two_dates_that_came_in_one_import(self):
        """Saudi Arabia, 26 December: the row to leave has the higher number in 27 pairs of 27, and says nothing by it. Opta has had time to follow."""
        edition, teams, held = self.league_of()
        stays = list(held.values())[26]
        gone = self.beside(edition, stays, 28, "not_started")
        why = lambda: [(p["gone"], p["why"]) for p in self.assertNothing(edition)["unsure"]]  # noqa: E731
        doubt = [(gone, "OPTA_MAY_NOT_HAVE_FOLLOWED")]
        self.assertEqual(why(), doubt)  # it came today
        for label, row, calendar, status in (("six days before Opta's last calendar", 6, 0, "ok"), ("a month ago, and Opta's calendar is as old", 30, 29, "ok"),
                                             ("a month ago, and the import failed", 30, 0, "error")):
            with self.subTest(label):
                self.arrived([gone], row)
                self.published(calendar, status)
                self.assertEqual(why(), doubt)
        self.x("DELETE FROM ops.panna_sync_state")
        self.assertEqual(why(), doubt)  # no calendar was ever read
        self.arrived([gone], 8)
        self.published(0)
        self.assertEqual(self.settle()["merged"], 1)
        self.assertGone(gone, stays)
        self.assertEqual(self.x("SELECT match_date::text FROM core.matches WHERE id = %s", stays).fetchone(), self.x("SELECT (date '2026-11-01' + 7 * 8)::text").fetchone())

    def test_ld7_ld8_clubs_that_meet_twice_at_home(self):
        """The A-League, Croatia: Opta has the two meetings, whatever their dates and even one of them postponed."""
        edition, teams, held = self.league_of("A-League")
        matches = list(held.values())
        for match, days, status in ((matches[3], 40, "not_started"), (matches[26], 30, "not_started"), (matches[25], -40, "postponed"), (matches[8], 10, "postponed")):
            self.beside(edition, match, days, status, by="both")
        self.assertNothing(edition)

    def test_ld8_what_opta_does_not_say(self):
        """Nothing goes; what looks alike is said."""
        def unknown(edition, held):  # Opta has not the clubs' other matches around those dates
            self.x("DELETE FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'opta' AND entity_id = %s", list(held.values())[24])
        cases = {
            "Opta has the date that came first": (25, dict(days=-20, status="not_started"), None, 1),
            "a play-off entered after the season": (4, dict(days=40, status="not_started"), None, 0),
            "a play-off entered days after the match": (4, dict(days=10, status="not_started"), None, 0),
            "a play-off postponed": (4, dict(days=30), None, 0),
            "two months away": (25, dict(days=-46), None, 0),
            "both postponed": (25, dict(days=-20), lambda e, held: self.x("UPDATE core.matches SET status = 'postponed' WHERE id = %s", list(held.values())[25]), 0),
            "Opta has the former date": (25, dict(days=-20, by="opta"), None, 0),
            "Opta has neither": (25, dict(days=-20), lambda e, held: self.x("DELETE FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'opta' AND entity_id = %s", list(held.values())[25]), 0),
            "Opta's calendar has a hole": (25, dict(days=-20), unknown, 1),
        }
        for label, (index, case, change, unsure) in cases.items():
            with self.subTest(label):
                edition, teams, held = self.league_of(label)
                if change:
                    change(edition, held)
                self.arrived([self.beside(edition, list(held.values())[index], **case)], 0 if "came first" in label else 30)
                self.assertEqual(len(self.assertNothing(edition)["unsure"]), unsure)
                self.x("DELETE FROM core.provider_ids WHERE entity_type = 'match'")

    def test_a_postponed_goal_cannot_fill_a_neighbours_missing_date(self):
        from vega.panna import fixture_doubles

        edition, (a, b, c, d, e, *_) = self.league()
        first = self.match(edition, a, b, date(SEASON, 12, 1), "postponed")
        self.match(edition, a, b, date(SEASON, 12, 8), "not_started", by="both")
        held = self.match(edition, a, c, date(SEASON, 12, 4), "postponed")
        self.match(edition, b, d, date(SEASON, 11, 28), by="both")
        self.match(edition, c, e, date(SEASON, 12, 2), by="both")
        self.match(edition, a, c, date(SEASON, 12, 11), "not_started", by="both")
        self.assertEqual(self.settle(dry_run=True)["found"], 2)
        before = self.state()
        merge = fixture_doubles._merge

        def late_goal(*args):
            with psycopg.connect(DSN, autocommit=True) as other:
                other.execute("SET ROLE vega_collect")
                other.execute("SET lock_timeout='2s'")
                other.execute("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute)
                                 VALUES (%s, %s, %s, 0, 'goal', 9)""", (SEASON, held, a))
            return merge(*args)

        with patch.object(fixture_doubles, "_merge", late_goal):
            self.assertEqual(self.settle()["merged"], 0)
        self.assertEqual(self.state(), before)
        self.assertNotIn(first, [pair["gone"] for pair in self.settle(dry_run=True)["pairs"]])
        self.assertEqual(self.settle()["merged"], 0)
        self.x("DELETE FROM core.match_events WHERE season_id=%s AND match_id=%s", SEASON, held)
        self.assertEqual(self.settle()["merged"], 2)

    def test_ld14_one_pair_refused(self):
        edition, teams, held = self.league_of()
        matches = list(held.values())
        blocked, free = self.beside(edition, matches[9], -21), self.beside(edition, matches[26], -28)
        self.x("INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute) VALUES (%s, %s, %s, 0, 'goal', 9)", SEASON, blocked, teams[0])
        done = self.settle()
        self.assertEqual((done["found"], done["merged"], [h["gone"] for h in done["held"]]), (2, 1, [blocked]), done)
        self.assertGone(free, matches[26])


class Nightly(clubs.NightlyCommand, Base):
    """LD-15: after Opta's import, every night."""

    def setUp(self):
        super().setUp()
        self.edition, teams = self.league("Liga MX", 4)
        self.ours = self.match(self.edition, *teams[:2], date(2026, 12, 3), score=(2, 1))
        self.theirs = self.match(self.edition, *teams[:2], date(2026, 12, 3), score=(2, 1), by="opta")

    def test_incomplete_or_empty_sync_does_not_run_destructive_repairs(self):
        before = self.state()
        for status, errors, assets in (("partial", 1, 0), ("ok", 1, 1), ("ok", 0, 0), ("degraded", 0, 1)):
            with self.subTest(status=status, errors=errors, assets=assets):
                _, _, done = self.run_cli("--mode", "sync", result=dict(status=status, errors=errors, assets_processed=assets,
                                                                        identity_source="disabled"))
                self.assertEqual(self.state(), before)
                self.assertFalse({"fixture_doubles", "club_doubles", "replaced_ties", "player_doubles"} & done.keys())

    def test_blocked_native_precheck_leaves_the_calendar_whole(self):
        from vega.panna import __main__ as cli
        before = self.state()
        with patch("vega.panna.sync._native_guard_ok", return_value=False) as guard, \
                patch("vega.panna.sync.discover_github_assets") as discover, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["--database-url", DSN, "--calc-database-url", DSN, "--mode", "sync",
                             "--native-identity", "--report-identity-separately"])
        self.assertEqual((guard.call_count, discover.call_count, code), (1, 0, 1))
        self.assertEqual(self.state(), before)

    def test_an_unproven_calendar_does_not_authorise_cleanup(self):
        before = self.state()
        for ready in (False, None, "true", 1, "missing"):
            with self.subTest(ready=ready):
                summary = {"status": "ok", "errors": 0, "identity_source": "disabled", "assets_processed": 1}
                if ready != "missing":
                    summary["calendar_ready"] = ready
                with patch("vega.panna.fixture_doubles.after_import") as cleanup:
                    self.run_cli("--mode", "sync", result=summary)
                    cleanup.assert_not_called()
                self.assertEqual(self.state(), before)

    def test_ld15_after_the_import(self):
        code, _, result = self.run_cli("--mode", "sync")
        self.assertEqual((code, result["fixture_doubles"]["merged"], result["errors"]), (0, 1, 0))
        self.assertGone(self.theirs, self.ours)
        before = self.state()
        self.assertEqual(self.run_cli("--mode", "sync")[2]["fixture_doubles"]["merged"], 0)
        self.assertEqual(self.state(), before)

    def test_ld15_not_when_the_import_wrote_nothing(self):
        for argv, result in ((("--mode", "dry-run"), None), (("--mode", "sync"), {"status": "locked", "errors": 0, "assets_processed": 0})):
            before = self.state()
            self.run_cli(*argv, result=result)
            self.assertEqual(self.state(), before)

    def test_ld15_ld18_a_disabled_or_unauthorized_merge_changes_nothing(self):
        before = self.state()
        for why, guard in (
            ("off", patch.dict(os.environ, {"V2_FIXTURE_DOUBLES": "off"})),
            ("no_calculator_access", patch("vega.panna.fixture_doubles._can_delete_agg", return_value=False)),
        ):
            with self.subTest(why), guard:
                code, _, result = self.run_cli("--mode", "sync")
                self.assertEqual((code, result["errors"], result["fixture_doubles"], self.state()), (0, 0, {"status": why}, before))

    def test_ld17_too_many_rows_to_leave(self):
        """More than a night has ever had to take out: a wrong reading, not doubles. Nothing goes, and the alarm rings."""
        before = self.state()
        with patch("vega.panna.fixture_doubles.AT_MOST", 0):
            code, out, result = self.run_cli("--mode", "sync")
            self.assertEqual((code, result["errors"], result["status"], result["fixture_doubles"]), (1, 1, "partial", {"status": "too_many", "found": 1, "merged": 0, "held": 0, "unsure": 0}), out)
            self.assertIn('"event": "fixture_doubles", "status": "too_many", "found": 1', out)
            self.assertEqual(self.run_cli("--mode", "repair-fixture-doubles")[0], 1)
            self.assertEqual(self.state(), before)
            # The owner has read the list and says how many.
            self.assertEqual(self.run_cli("--mode", "repair-fixture-doubles", "--at-most", "1")[0], 0)
        self.assertGone(self.theirs, self.ours)

    def test_a_database_failure_counts_once_and_reports_only_committed_redirects(self):
        from vega.panna import fixture_doubles

        merge = fixture_doubles._merge
        for committed in (False, True):
            def interrupt(*args):
                if committed:
                    merge(*args)
                raise psycopg.errors.LockNotAvailable()

            with self.subTest(committed=committed), patch.object(fixture_doubles, "_merge", interrupt):
                code, out, result = self.run_cli("--mode", "sync")
                self.assertEqual((code, result["status"], result["errors"]), (1, "partial", 1), out)
                report = result["fixture_doubles"]
                self.assertEqual((report["merged"], report["held"]), (int(committed), int(not committed)))
        self.assertGone(self.theirs, self.ours)

    def test_ld15_an_error_is_counted_and_the_import_stands(self):
        with patch("vega.panna.fixture_doubles.settle_fixture_doubles", side_effect=psycopg.OperationalError("lost")):
            code, out, result = self.run_cli("--mode", "sync")
        self.assertEqual((code, result["errors"], result["status"], result["assets_processed"]), (1, 1, "partial", 1), out)

    def test_ld15_the_command(self):
        before = self.state()
        code, out, _ = self.run_cli("--mode", "repair-fixture-doubles", "--dry-run")
        plan = json.loads(out)
        self.assertEqual((code, plan["found"], plan["merged"], plan["leagues"]), (0, 1, 0, {"Liga MX 2026/2027": 1}))
        self.assertEqual((plan["pairs"][0]["gone"], plan["pairs"][0]["stays"], self.state()), (self.theirs, self.ours, before))
        code, out, _ = self.run_cli("--mode", "repair-fixture-doubles")
        self.assertEqual((code, json.loads(out)["merged"]), (0, 1))


if __name__ == "__main__":
    unittest.main()
