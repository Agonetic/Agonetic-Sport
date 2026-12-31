"""The score of an Opta match that went to extra time, end to end on PostgreSQL 18 (backend/vega/panna/FAILURE_MODES.md
section 23). Written before the implementation. `opta_fixtures.parquet` gives the score after 90 minutes.

  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres:postgres@127.0.0.1:55517/vega_v2_pannadata_e2e \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_panna_extra_time_e2e
"""

import contextlib
from datetime import timedelta
import io
import json
from unittest.mock import patch

from test_panna_halves_e2e import A, CARD, DSN, GOAL, H, MISS, TODAY, OptaFilesCase, figures_file


def goal(match, minute, team, player):
    return (match, "goal", minute, 0, team, player, None)


def card(match, minute, team=H, player="h4"):
    return (match, "yellow_card", minute, 0, team, player, None)


def shot(match, event, minute, team, player, kind=GOAL, how="OpenPlay", own=False):
    return (match, event, minute, 0, team, player, kind, how, own)


class CupFilesCase(OptaFilesCase):
    """The nightly files of a cup."""

    def setUp(self):
        super().setUp()
        one = lambda *a: self.db.execute(*a).fetchone()[0]  # noqa: E731
        cup = one("INSERT INTO core.competitions(name, country_code, kind) VALUES ('Test Cup', 'FRA', 'cup') RETURNING id")
        self.league, self.ed = self.ed, one("INSERT INTO core.competition_seasons(competition_id, season_id, is_current) VALUES (%s, 2026, true) RETURNING id", (cup,))
        self.key("competition", "Coupe_de_France", cup)

    def file_row(self, key, score, days=10, ht=(None, None)):
        return (key, TODAY - timedelta(days=days), H, A, score, ht, "Coupe_de_France")

    def scores(self, mid):
        """(final, after 90 minutes, after extra time)."""
        row = self.db.execute("SELECT home_score, away_score, home_score_90, away_score_90, home_score_et, away_score_et FROM core.matches WHERE id = %s", (mid,)).fetchone()
        return row[:2], row[2:4], row[4:]

    def as_filed(self, *score):
        return score, (None, None), (None, None)


class ReconciledResults(CupFilesCase):
    def fixture(self, key, *, score=(2, 1), status="Played", days=10, home=H, away=A):
        return dict(match_id=key, competition="Coupe_de_France", season_id=2026, season_raw="2026/2027",
                    match_date=TODAY - timedelta(days=days), match_status=status,
                    home_team_id=home, away_team_id=away, home_team=home, away_team=away,
                    home_score=score[0], away_score=score[1], home_score_ht=None, away_score_ht=None, attendance=None)

    def reconcile(self, *fixtures):
        from vega.panna.reconcile import reconcile_matches
        cup, = self.db.execute("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (self.ed,)).fetchone()
        with self.db.transaction():
            self.db.execute("SET LOCAL ROLE vega_collect")
            return reconcile_matches(self.db, fixtures, {"Coupe_de_France": cup}, self.team, {2026})

    def pitch_game(self, key, **values):
        mid = self.match(key, source="pitchapi", **values)
        self.db.execute("UPDATE core.provider_ids SET provider='pitchapi' WHERE entity_type='match' AND entity_id=%s", (mid,))
        return mid

    def test_a_cancelled_old_date_cannot_claim_the_replayed_match_as_a_new_link(self):
        mid = self.pitch_game("played", score=(2, 1))
        stale = self.fixture("old", score=(None, None), days=11, status="Cancelled")
        for _ in range(2):
            links, stats = self.reconcile(stale)
            self.assertNotIn("old", links)
            self.assertEqual((stats["quarantined_match"], stats["created"]), (1, 0))
            self.assertEqual(self.db.execute("SELECT id FROM core.matches").fetchall(), [(mid,)])
            self.assertFalse(self.db.execute("SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='opta'").fetchall())
        links, _ = self.reconcile(self.fixture("real"))
        self.assertEqual(links["real"][0], mid)

    def test_grouped_opta_calendar_does_not_create_a_cancelled_duplicate_of_the_replay(self):
        mid = self.pitch_game("current", score=(2, 1))
        stale = self.fixture("old", score=(None, None), days=11, status="Cancelled")
        real = self.fixture("real")
        for batch in ((stale, real), (real, stale), (stale,)):
            links, stats = self.reconcile(*batch)
            self.assertNotIn("old", links)
            self.assertEqual((stats["quarantined_match"], stats["created"]), (1, 0))
            self.assertEqual(self.db.execute("SELECT id FROM core.matches").fetchall(), [(mid,)])
            self.assertEqual(self.db.execute("SELECT provider_key FROM core.provider_ids WHERE entity_type='match' AND provider='opta'").fetchall(),
                             [("real",)])

    def test_the_same_opta_key_can_supply_the_corrected_match_after_a_cancelled_date(self):
        mid = self.pitch_game("current", score=(2, 1))
        stale = self.fixture("replay", score=(None, None), days=11, status="Cancelled")
        links, _ = self.reconcile(stale)
        self.assertNotIn("replay", links)
        links, _ = self.reconcile(self.fixture("replay"))
        self.assertEqual(links["replay"][0], mid)

    def test_an_existing_opta_link_cannot_be_duplicated_by_a_late_cancellation(self):
        mid = self.pitch_game("current", score=(2, 1))
        real = self.fixture("real")
        stale = self.fixture("stale", score=(None, None), days=11, status="Cancelled")
        for batch in ((real,), (real, stale), (stale,)):
            links, _ = self.reconcile(*batch)
            self.assertNotIn("stale", links)
            self.assertEqual(self.db.execute("SELECT id FROM core.matches").fetchall(), [(mid,)])

    def test_a_retired_key_cannot_supply_a_new_summary(self):
        from vega.store import connect_local
        mid = self.match("old", score=(None, None), status="not_started")
        before = self.state(mid)

        def promote(*_):
            with connect_local(DSN) as other, other.transaction():
                other.execute("SET LOCAL lock_timeout='2s'")
                other.execute("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND provider_key='old'")
                other.execute("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','opta','new',%s)",
                              (mid,))

        with patch("vega.panna.native_identity.native_holds", side_effect=promote):
            self.reconcile(self.fixture("old"))
        self.assertEqual(self.db.execute("SELECT provider_key FROM core.provider_ids WHERE entity_type='match' AND is_current").fetchall(),
                         [("new",)])
        self.assertEqual(self.scores(mid), self.as_filed(None, None))
        self.assertEqual(self.state(mid), before)
        self.assertFalse(self.db.execute("SELECT 1 FROM ops.family_provenance WHERE match_id=%s", (mid,)).fetchall())
        self.reconcile(self.fixture("new"))
        self.assertEqual(self.scores(mid), self.as_filed(2, 1))

    def test_cross_competition_candidate_loses_its_only_score_evidence(self):
        from vega.store import connect_local
        mid = self.pitch_game("original", competition_season_id=self.league, score=(2, 1))

        def correct(*_):
            with connect_local(DSN) as other, other.transaction():
                other.execute("SET LOCAL lock_timeout='2s'")
                other.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"fixture_ed:{self.league}",))
                other.execute("UPDATE core.matches SET home_score=3,away_score=0 WHERE id=%s", (mid,))

        with patch("vega.panna.native_identity.native_holds", side_effect=correct):
            links, _ = self.reconcile(self.fixture("new"))
        self.assertEqual(self.scores(mid), self.as_filed(3, 0))
        self.assertNotIn("new", links)
        self.assertFalse(self.db.execute("SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='opta'").fetchall())
        links, _ = self.reconcile(self.fixture("new", score=(3, 0)))
        self.assertEqual(links["new"][0], mid)

    def test_disputed_target_cannot_take_a_new_key(self):
        mid = self.pitch_game("held", score=(None, None), status="not_started")
        self.db.execute("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
                           VALUES('match','pitchapi','held','disputed',%s,'duplicate')""", ([mid],))
        with self.db.transaction():
            self.db.execute("SET LOCAL vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
            links, stats = self.reconcile(self.fixture("new"))
        self.assertNotIn("new", links)
        self.assertEqual((stats["quarantined_match"], stats["created"]), (1, 0))
        self.assertEqual(self.scores(mid), self.as_filed(None, None))

    def test_the_next_pass_cannot_take_an_ambiguous_closest_match(self):
        closest = self.pitch_game("first", score=(2, 1))
        self.pitch_game("second", days=12, status="not_started", score=(None, None))
        rows = [self.fixture("exact"), self.fixture("later", days=9)]
        for order in (rows, rows[::-1]):
            links, stats = self.reconcile(*order)
            self.assertFalse(links)
            self.assertEqual((stats["quarantined_match"], stats["created"]), (2, 0))
            self.assertEqual(self.db.execute("SELECT match_date FROM core.matches WHERE id=%s", (closest,)).fetchone(),
                             (TODAY - timedelta(days=10),))

    def test_a_lost_claim_does_not_create_a_twin_on_retry(self):
        from vega.store import connect_local
        mid = self.pitch_game("target", score=(2, 1))

        def claim(*_):
            with connect_local(DSN) as other:
                other.execute("INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES('match','opta','winner',%s)",
                              (mid,))

        with patch("vega.panna.native_identity.native_holds", side_effect=claim):
            first, stats = self.reconcile(self.fixture("lost"))
        self.assertNotIn("lost", first)
        self.assertEqual(stats["quarantined_match"], 1)
        with self.db.transaction():
            self.db.execute("SET LOCAL vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
            retry, native = self.reconcile(self.fixture("lost"))
        self.assertNotIn("lost", retry)
        self.assertEqual((native["created"], native["quarantined_match"]), (0, 1))
        retry, again = self.reconcile(self.fixture("lost"), self.fixture("return", days=40, home=A, away=H))
        self.assertNotIn("lost", retry)
        self.assertEqual((stats["matched_existing"], again["created"], again["quarantined_match"]), (0, 1, 1))
        self.assertEqual(set(retry), {"winner", "return"})
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.matches").fetchone(), (2,))

    def test_a_partial_award_cannot_mix_scores_from_two_decisions(self):
        mid = self.match("played", score=(2, 1), home_score_90=1, away_score_90=1, home_score_et=2, away_score_et=1)
        before = self.state(mid)
        self.reconcile(self.fixture("played", status="Awarded", score=(None, 3)))
        self.assertEqual(self.scores(mid), ((2, 1), (1, 1), (2, 1)))
        self.assertEqual(self.state(mid), before)
        award = self.fixture("played", status="Awarded", score=(0, 3))
        self.reconcile(award)
        self.assertEqual(self.scores(mid), self.as_filed(0, 3))
        after = self.state(mid)
        self.reconcile(award)
        self.assertEqual(self.state(mid), after)

    def test_a_partial_played_report_cannot_mix_ninety_minutes_and_extra_time(self):
        mid = self.match("played", score=(1, 2), home_score_90=1, away_score_90=1, home_score_et=1, away_score_et=2)
        before = self.state(mid)
        for score in [(None, 1), (2, None)]:
            with self.subTest(score=score):
                self.reconcile(self.fixture("played", score=score))
                self.assertEqual(self.scores(mid), ((1, 2), (1, 1), (1, 2)))
                self.assertEqual(self.state(mid), before)
        self.reconcile(self.fixture("played", score=(2, 0)))
        self.assertEqual(self.scores(mid), self.as_filed(2, 0))

    def test_a_new_one_sided_result_waits_for_the_complete_sheet(self):
        linked, stats = self.reconcile(self.fixture("partial", score=(0, None)))
        self.assertNotIn("partial", linked)
        self.assertEqual(stats["quarantined_match"], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.matches").fetchone(), (0,))
        linked, stats = self.reconcile(self.fixture("partial", score=(0, 0)))
        self.assertEqual(self.scores(linked["partial"][0]), self.as_filed(0, 0))

    def test_an_award_survives_an_older_fixture(self):
        mid = self.match("played", score=(1, 1), attendance=501)
        self.reconcile(self.fixture("played", status="Awarded", score=(0, 3)))
        before = self.state(mid)
        self.reconcile(self.fixture("played", status="Fixture", score=(None, None), days=11) | {"attendance": 15})
        self.assertEqual(self.db.execute("SELECT status, home_score, away_score, attendance FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                         ("awarded", 0, 3, 501))
        self.assertEqual(self.state(mid), before)

    def test_dual_source_correction_drops_obsolete_kicks_and_periods(self):
        for days, status, result in [(10, "Awarded", (0, 3)), (11, "Played", (0, 0))]:
            with self.subTest(status=status):
                mid = self.match(status, days=days, score=(2, 2), home_score_90=1, away_score_90=1, home_score_et=2,
                                 away_score_et=2, home_penalty_score=5, away_penalty_score=4)
                self.key("match", "pitch-" + status, mid, "pitchapi")
                self.reconcile(self.fixture(status, days=days, score=(1, 1)))
                self.assertEqual(self.scores(mid), ((2, 2), (1, 1), (2, 2)))
                self.reconcile(self.fixture(status, days=days, score=result, status=status))
                self.assertEqual(self.scores(mid), self.as_filed(*result))
                self.assertEqual(self.db.execute("SELECT home_penalty_score, away_penalty_score FROM core.matches WHERE id=%s",
                                                 (mid,)).fetchone(), (None, None))

    def test_changed_sides_are_not_a_reversal(self):
        mid = self.match("different", score=(None, None), status="not_started")
        reverse = self.match("reverse", days=12, score=(None, None), status="not_started")
        for club in ("East", "West"):
            self.team[club] = self.db.execute("INSERT INTO core.teams(name) VALUES(%s) RETURNING id", (club,)).fetchone()[0]
        _, stats = self.reconcile(self.fixture("different", home="East", away="West"),
                                  self.fixture("reverse", home=A, away=H, days=12))
        self.assertEqual(self.scores(reverse), self.as_filed(1, 2))
        self.assertEqual(self.scores(mid), self.as_filed(None, None))
        self.assertEqual(stats["quarantined_match"], 1)

    def test_discarded_draw_cannot_cancel_a_win_on_another_day(self):
        mid = self.pitch_game("previous", score=(2, 1))
        self.team["East"] = self.db.execute("INSERT INTO core.teams(name) VALUES('East') RETURNING id").fetchone()[0]
        for _ in range(2):
            links, _ = self.reconcile(self.fixture("draw", days=11, status="Canceled", score=(None, None)),
                                      self.fixture("played", days=11, away="East"))
            self.assertNotIn("draw", links)
            self.assertEqual(self.db.execute("SELECT status, match_date FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                             ("finished", TODAY - timedelta(days=10)))


class ExtraTimeTest(CupFilesCase):
    # 1-1 after 90 minutes, 2-1 after extra time.
    EVENTS = [goal("om", 20, H, "h1"), goal("om", 80, A, "a1"), goal("om", 105, H, "h2"), card("om", 118)]
    WON = ((2, 1), (1, 1), (2, 1))
    # The scorers' figures, in rows the import leaves out of the statistics: they prove that no goal is an own goal.
    FIGURES = [("om", H, "h1", 1.0, None, False), ("om", H, "h2", 1.0, None, False), ("om", A, "a1", 1.0, None, False)]

    def test_event_replay_publishes_the_proven_extra_time_winner(self):
        from test_panna_halves_e2e import events_file
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets

        mid = self.match("om", score=(1, 1))
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=self.EVENTS[:2], figures=self.FIGURES)
        path = events_file(self.dir / "run1/opta_events.parquet", self.EVENTS)
        for _ in range(2):
            done = _replay_opta_match_facts_from_parquets(
                self.db, [(2026, mid, "om")], replay_actions=False, replay_events=True,
                opta_events_path=path, allow_remote=False)
            self.assertEqual(done["replayed_events_mids"], {mid})
            self.assertEqual(self.scores(mid), self.WON)

    def test_one_shot_cannot_confirm_two_extra_time_goals(self):
        from vega.panna.extra_time import ShootOut, after_extra_time
        from vega.panna.halves import Facts, Row
        from vega.panna.own_goals import Evidence

        rows = [Row("goal", minute, team=1, player=9, period="extra_time") for minute in (105, 106)]
        for minutes, scored, expected in (
            ([], 0, None), ([105], 0, None), ([106], 1, None), ([106, 105], 0, (2, 0)),
            ([106, 104], 0, (2, 0)), ([], 2, (2, 0)),
        ):
            with self.subTest(shots=minutes, goals=scored):
                evidence = Evidence(goal_shots=[(1, 9, m) for m in minutes], scored={9: scored})
                self.assertEqual(after_extra_time(rows, Facts(home=1, away=2, at_90=(0, 0)),
                                                 evidence, ShootOut(), True), expected)

    def test_a_corrected_draw_keeps_supplied_kicks_but_discards_computed_kicks(self):
        for day, key in enumerate(("given", "computed"), 10):
            mid = self.match(key, days=day, score=(1, 1), home_score_90=1, away_score_90=1,
                             home_score_et=1, away_score_et=1, home_penalty_score=5, away_penalty_score=4)
            if key == "computed":
                self.db.execute("UPDATE core.matches SET computed_shootout=ARRAY[5,4] WHERE id=%s", (mid,))
            for _ in range(2):
                self.sync(fixtures=[self.file_row(key, (2, 2), days=day)])
                result = self.db.execute("""SELECT home_score, away_score, home_penalty_score, away_penalty_score
                                            FROM core.matches WHERE id=%s""", (mid,)).fetchone()
                self.assertEqual(result, (2, 2, 5, 4) if key == "given" else (2, 2, None, None))

    def test_a_second_source_confirming_both_scores_takes_precedence_over_a_partial_replay(self):
        from vega.normalize import NormalizedFamily
        from vega.store import Store

        mid = self.match("om")
        self.key("match", "m_cup", mid, provider="pitchapi")
        self.key("team", "t_home", self.team[H], provider="pitchapi")
        self.key("team", "t_away", self.team[A], provider="pitchapi")
        fixtures = [self.file_row("om", (1, 1))]
        self.sync(fixtures=fixtures, events=self.EVENTS, figures=self.FIGURES)
        self.assertEqual(self.scores(mid), self.WON)
        row = dict(id="m_cup", status="finished", home_team_id="t_home", away_team_id="t_away",
                   match_date=TODAY - timedelta(days=10), home_score=2, away_score=1, home_score_90=1, away_score_90=1,
                   home_score_et=2, away_score_et=1)
        for report, expected in ((dict(row, away_score_et=None), [1, 1, 2, 1]), (row, None), (row, None)):
            with self.db.transaction():
                self.db.execute("SET LOCAL ROLE vega_collect")
                Store(self.db).save_matches(NormalizedFamily(rows={"core.matches": [report]}), self.ed)
            self.assertEqual(self.db.execute("SELECT computed_extra_time FROM core.matches WHERE id=%s", (mid,)).fetchone()[0],
                             expected)
        self.sync(fixtures=fixtures, events=self.EVENTS[:2], figures=[self.FIGURES[0], self.FIGURES[2]])
        self.assertEqual(self.scores(mid), self.WON)

    def test_a_secondary_key_does_not_freeze_a_withdrawn_extra_time_winner(self):
        for day, key in enumerate(("current", "retired"), 10):
            with self.subTest(key=key):
                mid = self.match(key, days=day, score=(1, 1))
                self.key("match", "pitch-" + key, mid, provider="pitchapi")
                if key == "retired":
                    self.db.execute("""UPDATE core.provider_ids SET is_current=false
                                       WHERE entity_type='match' AND provider='pitchapi' AND entity_id=%s""", (mid,))
                fixtures = [self.file_row(key, (1, 1), days=day)]
                events = [(key, *row[1:]) for row in self.EVENTS]
                figures = [(key, *row[1:]) for row in self.FIGURES]
                self.sync(fixtures=fixtures, events=events, figures=figures)
                self.assertEqual(self.scores(mid), self.WON)
                corrected = [(m, t, p, 0.0 if p == "h2" else g, own, starter) for m, t, p, g, own, starter in figures]
                for _ in range(2):
                    self.sync(fixtures=fixtures, events=[*events[:2], card(key, 88)], figures=corrected)
                    self.assertEqual(self.scores(mid)[0], (1, 1))

    def test_a_match_won_in_extra_time_gets_its_score_and_its_periods(self):
        """PN-150, PN-151, PN-155, through the nightly sync, fixtures first."""
        mid = self.match("om", score=(1, 1))
        self.db.execute("DELETE FROM ops.dirty_scopes")
        before = self.state(mid)[2]
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=self.EVENTS, figures=self.FIGURES)
        self.assertEqual(self.scores(mid), self.WON)
        self.assertEqual(self.settled(), 1)
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(mid)], [(20, "first_half"), (80, "second_half"), (105, "extra_time"), (118, "extra_time")])
        self.assertGreater(self.state(mid)[2], before)
        self.assertEqual({t for t, in self.db.execute("SELECT team_id FROM ops.dirty_scopes WHERE scope_kind = 'team_season'")}, set(self.team.values()))
        # A full next-night import must preserve both the inferred periods and the settled score.
        files = {"fixtures": [self.file_row("om", (1, 1))], "events": self.EVENTS,
                 "shots": [shot("om", 1, 20, H, "h1"), shot("om", 2, 80, A, "a1"), shot("om", 3, 105, H, "h2")]}
        # Adding the shots is a real change. Only compare revisions once those shots are in.
        first = self.events(mid)
        self.sync(**files)
        self.assertEqual((self.scores(mid), self.events(mid)), (self.WON, first))
        held = (self.WON, first, self.state(mid)[2])
        for replay in ({"fixtures": files["fixtures"]}, {"fixtures": files["fixtures"]}, files, {"events": files["events"]}):
            with self.subTest(files=list(replay)):
                self.sync(**replay)
                self.assertEqual((self.scores(mid), self.events(mid), self.state(mid)[2]), held)

    def test_old_fixtures_do_not_erase_the_settled_draw_at_ninety(self):
        mid = self.match("om", score=(1, 1))
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=self.EVENTS, figures=self.FIGURES)
        self.assertEqual(self.scores(mid), self.WON)
        before = self.state(mid)
        for status in ("Fixture", "In play"):
            self.sync(fixtures=[(*self.file_row("om", (None, None)), status)])
            self.assertEqual(self.scores(mid), self.WON)
            self.assertEqual(self.state(mid), before)

    def test_an_earlier_status_cannot_erase_the_played_match(self):
        # The file gives the 90-minute score. A Fixture, postponed game or live update does not
        # give a new 90-minute score, even when it still carries a running score or the old venue.
        mid = self.match("om", score=(1, 1))
        played = dict(venue_id="new-ground", venue_name="Actual ground", referee_id="new-ref", referee_name="Actual referee", attendance="15100")
        stale = dict(venue_id="old-ground", venue_name="Scheduled ground", referee_id="old-ref", referee_name="Scheduled referee", attendance="15")
        self.sync(fixtures=[(*self.file_row("om", (1, 1), ht=(1, 0)), "Played", played)], events=self.EVENTS, figures=self.FIGURES)
        self.assertEqual(self.scores(mid), self.WON)
        x = self.db.execute
        self.assertEqual(x("""SELECT v.name, r.name, m.attendance FROM core.matches m JOIN core.venues v ON m.venue_id=v.id
                              JOIN core.referees r ON r.id=m.referee_id WHERE m.id=%s""", (mid,)).fetchone(),
                         ("Actual ground", "Actual referee", 15100))
        x("DELETE FROM ops.dirty_scopes")
        row = lambda: x("SELECT xmin::text, m.* FROM core.matches m WHERE id=%s", (mid,)).fetchone()  # noqa: E731
        held = row(), self.state(mid), self.events(mid)
        for status in ("Fixture", "Postponed", "Suspended", "Playing", "Fixture"):
            with self.subTest(status=status):
                self.sync(fixtures=[(*self.file_row("om", (0, 0), days=17, ht=(0, 0)), status, stale)])
                self.assertEqual(self.scores(mid), self.WON)
                self.assertEqual((row(), self.state(mid), self.events(mid)), held)
                self.assertEqual(x("SELECT count(*) FROM ops.dirty_scopes").fetchone()[0], 0)
        # A later final report can still correct both the ground and the result.
        self.sync(fixtures=[(*self.file_row("om", (2, 1), days=9, ht=(2, 0)), "Played", stale)])
        self.assertEqual(self.scores(mid), self.as_filed(2, 1))
        self.assertEqual(x("""SELECT m.match_date,m.home_score_ht,m.away_score_ht,v.name,r.name,m.attendance
                              FROM core.matches m JOIN core.venues v ON m.venue_id=v.id JOIN core.referees r ON m.referee_id=r.id
                              WHERE m.id=%s""", (mid,)).fetchone(), (TODAY - timedelta(days=9), 2, 0, "Scheduled ground", "Scheduled referee", 15))

    def test_cancelling_the_old_date_cannot_cancel_the_replayed_cup_match(self):
        x = self.db.execute
        played = self.match("played", score=(2, 1), home_score_90=1, away_score_90=1,
                            home_score_et=2, away_score_et=1, attendance=3000)
        decided = self.match("decision", score=(0, 3), days=12, status="awarded")
        upcoming = self.match("future", days=-4, score=(None, None), status="not_started")

        def held():
            return x("SELECT m.xmin::text, m.* FROM core.matches m WHERE m.id=ANY(%s) ORDER BY m.id",
                     ([played, decided],)).fetchall()

        before = held()
        for label in ("Canceled", "Cancelled", "Abandoned"):
            with self.subTest(label=label):
                self.sync(fixtures=[
                    (*self.file_row("played", (0, 0), days=17), label, {"attendance": "25"}),
                    (*self.file_row("decision", (None, None), days=19), label),
                    (*self.file_row("future", (None, None), days=-4), "Cancelled"),
                ])
                self.assertEqual(x("SELECT status FROM core.matches WHERE id=%s", (upcoming,)).fetchone(), ("canceled",))
                self.assertEqual(held(), before)

    def test_a_correction_on_the_actual_match_date_still_applies(self):
        mid = self.match("void", score=(1, 0), days=3)
        self.sync(fixtures=[(*self.file_row("void", (None, None), days=3), "Abandoned")])
        self.assertEqual(self.db.execute("SELECT status FROM core.matches WHERE id=%s", (mid,)).fetchone(),
                         ("canceled",))

    def test_a_cancelled_old_opta_date_cannot_replace_the_only_known_kickoff(self):
        mid = self.match("played", score=(2, 1))
        self.db.execute("""UPDATE core.matches SET kickoff_at = (match_date + time '21:00') AT TIME ZONE 'UTC',
                           match_date=NULL WHERE id=%s""", (mid,))
        self.sync(fixtures=[(*self.file_row("played", (None, None), days=13), "Abandoned")])
        self.assertEqual(self.db.execute("SELECT status,match_date,home_score,away_score FROM core.matches WHERE id=%s",
                                         (mid,)).fetchone(), ("finished", None, 2, 1))

    def test_an_earlier_status_keeps_the_shootout_and_its_owner(self):
        # The final and 90-minute scores can even be identical. No stale change to the metadata
        # of a computed shootout or to a decision supplied by the other source is permitted.
        mids = []
        rows = []
        for days, key in enumerate(("computed", "reported", "amended"), start=10):
            mid = self.match(key, score=(1, 1), days=days, home_score_90=1, away_score_90=1, home_score_et=1, away_score_et=1,
                             home_penalty_score=4, away_penalty_score=3, computed_shootout=None if key == "reported" else [4, 3],
                             source="pitchapi" if key == "reported" else "opta", attendance=3010)
            mids.append(mid)
            if key == "reported":
                self.key("match", "m_ext123", mid, "pitchapi")
                self.db.execute("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'summary','pitchapi')", (mid,))
            if key == "amended":
                self.db.execute("UPDATE core.matches SET away_penalty_score=2 WHERE id=%s", (mid,))
            rows.append((*self.file_row(key, (0, 0), days=days + 8), "Interrupted", {"attendance": "700"}))

        def held():
            return self.db.execute("""SELECT m.xmin::text,m.*,p.provider FROM core.matches m
                LEFT JOIN ops.family_provenance p ON p.match_id=m.id AND p.family='summary'
                WHERE m.id=ANY(%s) ORDER BY m.id""", (mids,)).fetchall()

        before = held()
        other = self.match("other", days=25)
        self.sync(fixtures=[*rows, self.file_row("other", (3, 0), days=25)])
        self.assertEqual(held(), before)
        self.assertEqual(self.scores(other), self.as_filed(3, 0))

    def test_another_writer_finishes_while_the_fixture_is_being_imported(self):
        # The planner sees a scheduled fixture. Its UPDATE waits for another writer's final whistle.
        from concurrent.futures import ThreadPoolExecutor
        from time import monotonic

        import psycopg

        mid = self.match("race", score=(None, None), status="not_started", source="pitchapi")
        self.key("match", "m_ext123", mid, "pitchapi")
        watch = self.db.execute("INSERT INTO ops.match_watch(match_id) VALUES (%s) RETURNING *", (mid,)).fetchone()
        old = (*self.file_row("race", (0, 0), days=17, ht=(0, 0)), "Fixture", {"attendance": "75"})
        before = self.state(mid)
        pid = self.db.info.backend_pid
        with ThreadPoolExecutor(1) as pool, psycopg.connect(DSN) as final:
            final.execute("""UPDATE core.matches SET status='finished',home_score=2,away_score=1,home_score_90=1,away_score_90=1,
                        home_score_et=2,away_score_et=1,home_score_ht=1,away_score_ht=0,attendance=4200,first_finished_at=now()
                        WHERE id=%s""", (mid,))
            held = final.execute("SELECT xmin::text,m.* FROM core.matches m WHERE id=%s", (mid,)).fetchone()
            job = pool.submit(self.sync, fixtures=[old])
            try:
                deadline = monotonic() + 15
                while not job.done() and monotonic() < deadline:
                    if final.execute("SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s))", (pid,)).fetchone()[0]:
                        break
                else:
                    self.fail("the fixture import did not meet the concurrent final update")
            finally:
                final.commit()
            job.result(timeout=30)
        self.assertEqual(self.db.execute("SELECT xmin::text,m.* FROM core.matches m WHERE id=%s", (mid,)).fetchone(), held)
        self.assertEqual(self.state(mid), before)
        self.assertEqual(self.db.execute("SELECT * FROM ops.match_watch WHERE match_id=%s", (mid,)).fetchone(), watch)
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.dirty_scopes").fetchone()[0], 0)

    def test_event_repair_revisits_the_score_when_the_extra_time_winner_is_withdrawn_or_restored(self):
        from test_panna_halves_e2e import events_file
        from vega.panna.ingest import repair_opta_events

        mid = self.match("om", score=(1, 1))
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=self.EVENTS, figures=self.FIGURES)
        self.assertEqual(self.scores(mid), self.WON)
        path = self.dir / "opta_events.parquet"
        for rows, expected in (([*self.EVENTS[:2], card("om", 118)], self.as_filed(1, 1)), (self.EVENTS, self.WON)):
            events_file(path, rows)
            self.db.execute("DELETE FROM ops.dirty_scopes")
            before = self.state(mid)
            self.assertEqual(repair_opta_events(self.db, path, dry_run=True)["matches_needing_repair"], 1)
            self.assertEqual(self.state(mid), before)
            self.assertEqual(repair_opta_events(self.db, path)["matches_repaired"], 1)
            self.assertEqual(self.scores(mid), expected)
            self.assertEqual(self.state(mid)[2], [before[2][0] + 1])
            self.assertEqual({t for t, in self.db.execute(
                "SELECT team_id FROM ops.dirty_scopes WHERE scope_kind='team_season'")}, set(self.team.values()))
            self.db.execute("DELETE FROM ops.dirty_scopes")
            saved = self.state(mid)
            self.assertEqual(repair_opta_events(self.db, path)["matches_repaired"], 0)
            self.assertEqual(self.state(mid), saved)
            self.assertEqual(self.db.execute("SELECT count(*) FROM ops.dirty_scopes").fetchone()[0], 0)

    def test_event_repair_keeps_a_supplied_shoot_out_when_the_file_has_no_kicks(self):
        from test_panna_halves_e2e import events_file
        from vega.panna.ingest import repair_opta_events

        mid = self.match("om", score=(1, 1), home_score_90=1, away_score_90=1, home_score_et=1, away_score_et=1,
                         home_penalty_score=5, away_penalty_score=4)
        path = self.dir / "opta_events.parquet"
        events_file(path, self.EVENTS[:2])
        for changed in (1, 0):
            self.assertEqual(repair_opta_events(self.db, path)["matches_repaired"], changed)
            self.assertEqual(self.scores(mid), ((1, 1), (1, 1), (1, 1)))
            self.assertEqual(self.db.execute("""SELECT home_penalty_score, away_penalty_score, computed_shootout
                                                FROM core.matches WHERE id=%s""", (mid,)).fetchone(), (5, 4, None))

    def test_a_correction_of_the_source_is_followed(self):
        """PN-153: the file's score changes; then the goal of extra time disappears."""
        mid = self.match("om", score=(1, 1))
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=self.EVENTS, figures=self.FIGURES)
        self.assertEqual(self.scores(mid), self.WON)
        self.sync(fixtures=[self.file_row("om", (1, 0))], events=[*self.EVENTS[:1], card("om", 88)])
        self.assertEqual(self.scores(mid), self.as_filed(1, 0))
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=self.EVENTS, figures=self.FIGURES)
        self.assertEqual(self.scores(mid), self.WON)
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=[*self.EVENTS[:2], card("om", 118)])
        self.assertEqual(self.scores(mid), self.as_filed(1, 1))

    def test_a_corrected_score_equal_to_the_deduced_one_is_still_a_change(self):
        """PN-153, PN-155: 2-1 after 90 minutes after all. The final score does not move, the match is read again."""
        mid = self.match("om", score=(1, 1))
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=self.EVENTS, figures=self.FIGURES)
        before = self.state(mid)[2]
        self.sync(fixtures=[self.file_row("om", (2, 1))])
        self.assertEqual(self.scores(mid), self.as_filed(2, 1))
        self.assertGreater(self.state(mid)[2], before)

    def test_a_match_awarded_afterwards_keeps_the_decision_alone(self):
        """PN-153, PN-154: won 2-1 in extra time, then given 0-3. The scores of the pitch must not stay beside it."""
        mid = self.match("om", score=(1, 1))
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=self.EVENTS, figures=self.FIGURES)
        self.assertEqual(self.scores(mid), self.WON)
        self.sync(fixtures=[(*self.file_row("om", (0, 3)), "Awarded")], events=self.EVENTS)
        self.assertEqual(self.scores(mid), self.as_filed(0, 3))

    def test_own_goals_are_turned_over_on_both_sides_of_the_90th_minute(self):
        """PN-151, PN-155: a1's own goal at 30 makes the 1-1; a2's at 100 wins it for the home side."""
        mid = self.match("om", score=(1, 1))
        rows = [goal("om", 30, A, "a1"), goal("om", 60, A, "a3"), goal("om", 100, A, "a2"), card("om", 117)]
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=rows)
        self.assertEqual(self.scores(mid), self.as_filed(1, 1))
        self.sync(shots=[shot("om", 1, 30, A, "a1", own=True), shot("om", 2, 60, A, "a3"), shot("om", 3, 100, A, "a2", own=True)])
        self.assertEqual(self.scores(mid), self.WON)
        self.assertEqual(self.db.execute("SELECT array_agg((team_id = %s)::text || is_own_goal ORDER BY seq) FROM core.match_events WHERE match_id = %s AND event_type = 'goal'",
                                         (self.team[H], mid)).fetchone()[0], ["truetrue", "falsefalse", "truetrue"])

    def test_the_late_events_are_placed_again_once_extra_time_is_known(self):
        """PN-155: a second leg, 1-0 after 90 minutes. The events stop at 99; the last shot, at 118, tells extra time."""
        mid = self.match("om", score=(1, 0))
        rows = [goal("om", 20, H, "h1"), card("om", 93), goal("om", 99, A, "a1")]
        self.sync(events=rows)
        self.assertEqual((self.scores(mid), self.events(mid)[1]), (self.as_filed(1, 0), ("yellow_card", 93, "second_half", "h4")))
        shots = [shot("om", 1, 20, H, "h1"), shot("om", 2, 99, A, "a1"), shot("om", 3, 118, H, "h2", MISS)]
        self.sync(shots=shots)
        told = [("goal", 20, "first_half", "h1"), ("yellow_card", 93, None, "h4"), ("goal", 99, "extra_time", "a1")]
        self.assertEqual((self.scores(mid), self.events(mid)), (((1, 1), (1, 0), (1, 1)), told))
        self.sync(events=rows, shots=shots)
        self.assertEqual(self.events(mid), told)

    def test_one_anonymous_own_goal_shot_can_prove_the_corresponding_named_event(self):
        # Bdin–Beroe: the home player scored against his own team, the equaliser
        # came two minutes later and the winner in extra time.
        cases = {"exact": (58, None), "near": (59, None), "different": (58, "h3"),
                 "different-unlinked": (58, "other-actor"),
                 "second-shot": (58, None), "same-clock": (58, None)}
        ids = {k: self.match(k, score=(1, 1), days=5+i) for i, k in enumerate(cases)}
        events, shots = [], []
        for key, (tick, actor) in cases.items():
            minute = 58 if key == "same-clock" else 60
            events.extend([goal(key, 58, H, "h1"), goal(key, minute, H, "h2"), goal(key, 107, A, "a1"), card(key, 118)])
            shots.extend([shot(key, 1, tick, H, actor, own=True), shot(key, 2, minute, H, "h2"),
                          shot(key, 3, 107, A, "a1")])
            if key == "second-shot":
                shots.append(shot(key, 4, tick, H, None))
        self.sync(events=events, shots=shots)
        for key, mid in ids.items():
            with self.subTest(key=key):
                goals = self.db.execute("""SELECT team_id,is_own_goal,period::text FROM core.match_events
                             WHERE season_id=2026 AND match_id=%s AND event_type='goal' ORDER BY seq""", (mid,)).fetchall()
                if key == "exact":
                    self.assertEqual(self.scores(mid), ((1, 2), (1, 1), (1, 2)))
                    self.assertEqual(goals, [(self.team[A], True, "second_half"), (self.team[H], False, "second_half"),
                                             (self.team[A], False, "extra_time")])
                else:
                    self.assertEqual(self.scores(mid), self.as_filed(1, 1))
                    self.assertFalse(any(own for _, own, _ in goals))
        before = self.state(*ids.values())
        self.sync(events=events, shots=shots)
        self.assertEqual(before, self.state(*ids.values()))

    def test_two_missing_actors_are_not_proof_of_two_distinct_extra_time_goals(self):
        mid = self.match("anon", score=(0, 0))
        self.sync(events=[goal("anon", 113, H, None), goal("anon", 113, H, None), card("anon", 119)],
                  shots=[shot("anon", 1, 113, H, None)])
        self.assertEqual(self.scores(mid), self.as_filed(0, 0))

    def test_what_proves_nothing_changes_nothing(self):
        """PN-151, PN-154."""
        end = lambda key, minute=118: card(key, minute)  # noqa: E731
        cases = {
            "stoppage": ((1, 0), [goal("stoppage", 20, H, "h1"), goal("stoppage", 94, A, "a1"), end("stoppage", 96)], {}),
            "perhaps": ((1, 1), [goal("perhaps", 20, H, "h1"), goal("perhaps", 30, A, "a1"), goal("perhaps", 95, A, "a1"), end("perhaps", 99)], {}),
            "early": ((1, 0), [goal("early", 20, H, "h1"), goal("early", 60, A, "a1"), goal("early", 104, H, "h2"), end("early")], {}),
            "twice": ((1, 1), [goal("twice", 20, H, "h1"), goal("twice", 80, A, "a1"), goal("twice", 105, H, "h2"), goal("twice", 105, H, "h2"), end("twice")], {}),
            "sides": ((1, 1), [goal("sides", 20, H, "h1"), goal("sides", 30, H, "h2"), goal("sides", 104, A, "a1"), end("sides")], {}),
            "awarded": ((1, 1), [goal("awarded", 20, H, "h1"), goal("awarded", 80, A, "a1"), goal("awarded", 105, H, "h2"), end("awarded")], {"status": "awarded"}),
        }
        mids = {key: self.match(key, score=score, days=10 + i, **more) for i, (key, (score, _e, more)) in enumerate(cases.items())}
        self.sync(events=[row for _score, rows, _more in cases.values() for row in rows],
                  figures=[(key, side, who, float(sum(r[1] == "goal" and r[5] == who for r in rows)), None, False)
                           for key, (_s, rows, _m) in cases.items() for side, who in ((H, "h1"), (H, "h2"), (A, "a1"))])
        for key, mid in mids.items():
            self.assertEqual(self.scores(mid), self.as_filed(*cases[key][0]), key)

    def test_a_goal_that_only_the_player_figures_know_refuses_the_score(self):
        """PN-151: the players of a side have more goals than the events. Fewer say nothing: figures are often missing."""
        mid, fewer = self.match("om", score=(1, 1)), self.match("fewer", score=(1, 1), days=11)
        events = [*self.EVENTS, *[("fewer", *row[1:]) for row in self.EVENTS]]
        self.sync(events=events, figures=[*self.FIGURES, *[("fewer", *row[1:]) for row in self.FIGURES]])
        self.assertEqual((self.scores(mid), self.scores(fewer)), (self.WON, self.WON))
        self.sync(figures=[("om", H, "h1", 2.0, None), ("om", H, "h2", 1.0, None), ("om", A, "a1", 1.0, None), ("fewer", H, "h2", 1.0, None)])
        self.assertEqual((self.scores(mid), self.scores(fewer)), (self.as_filed(1, 1), self.WON))
        self.sync(events=events)
        self.assertEqual((self.scores(mid), self.scores(fewer)), (self.as_filed(1, 1), self.WON))

    def test_a_goal_of_extra_time_without_proof_of_its_side_keeps_the_file_score(self):
        """PN-157: nothing says whether h2 scored for his side at 105. His figures then do, or say the contrary."""
        mid, own = self.match("om", score=(1, 1)), self.match("own", score=(1, 1), days=11)
        events = [*self.EVENTS, *[("own", *row[1:]) for row in self.EVENTS]]
        self.sync(events=events)
        self.assertEqual((self.scores(mid), self.scores(own)), (self.as_filed(1, 1), self.as_filed(1, 1)))
        figures = [*self.FIGURES, ("own", H, "h1", 1.0, None, False), ("own", H, "h2", None, 1.0, False)]
        self.sync(figures=figures)
        lost = ((1, 2), (1, 1), (1, 2))
        self.assertEqual((self.scores(mid), self.scores(own)), (self.WON, lost))
        # Neither row is among the statistics of the match, and the next nights know it all the same.
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.player_match_stats").fetchone()[0], 0)
        revisions = self.state(mid, own)[2]
        self.sync(events=events)
        self.sync(figures=figures)
        self.assertEqual((self.scores(mid), self.scores(own), self.state(mid, own)[2]), (self.WON, lost, revisions))

    def test_a_player_who_scored_on_both_sides(self):
        """PN-157: h2 has a goal and an own goal, both in extra time: only a shot tells them apart (Sheffield Wednesday, 18 May 2023)."""
        mid = self.match("om", score=(1, 1))
        events = [goal("om", 20, H, "h1"), goal("om", 80, A, "a1"), goal("om", 97, H, "h2"), goal("om", 111, H, "h2"), card("om", 118)]
        self.sync(events=events, figures=[("om", H, "h2", 1.0, 1.0, False)])
        self.assertEqual(self.scores(mid), self.as_filed(1, 1))
        self.sync(shots=[shot("om", 1, 111, H, "h2", own=True)])
        self.assertEqual(self.scores(mid), ((2, 2), (1, 1), (2, 2)))

    def test_the_repair_corrects_a_score_deduced_without_proof(self):
        """PN-157, PN-158: what production holds since 24 December 2026, once the figures of old matches are loaded."""
        from vega.panna.__main__ import main

        mid = self.match("om", score=(1, 1), days=400)
        self.sync(events=self.EVENTS)
        self.db.execute("""UPDATE core.matches SET home_score = 2, away_score = 1, home_score_90 = 1, away_score_90 = 1, home_score_et = 2, away_score_et = 1""")
        path = figures_file(self.dir / "opta_player_stats.parquet", [("om", H, "h1", 1.0, None, False), ("om", H, "h2", None, 1.0, False)])

        def run(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["--database-url", DSN, *argv]), 0)
            return json.loads(out.getvalue())

        load = ("--mode", "load-opta-goal-figures", "--opta-player-stats", str(path))
        plan = run(*load, "--dry-run")
        self.assertEqual((plan["written"], plan["removed"], self.db.execute("SELECT count(*) FROM ops.opta_goal_figures").fetchone()[0]), (2, 0, 0), plan)
        self.assertEqual({**run(*load), "dry_run": True}, plan)
        self.assertEqual(self.scores(mid), self.WON)  # loading alone settles no old match
        self.assertEqual(run("--mode", "repair-opta-extra-time")["matches"], 1)
        self.assertEqual(self.scores(mid), ((1, 2), (1, 1), (1, 2)))
        self.assertEqual((run(*load)["written"], run("--mode", "repair-opta-extra-time")["matches"]), (0, 0))

    def test_the_figures_follow_the_file(self):
        """PN-158: a corrected figure, one that vanished, another match left alone; a second night writes nothing."""
        self.match("om", score=(1, 1)), self.match("other", score=(1, 0), days=400)
        held = lambda: self.db.execute("SELECT array_agg(match_id || ':' || player_id || ':' || goals || ':' || own_goals || ':' || xmin ORDER BY 1) FROM ops.opta_goal_figures").fetchone()[0]  # noqa: E731
        plain = lambda: {(self.names[p], g, o) for p, g, o in self.db.execute("SELECT player_id, goals, own_goals FROM ops.opta_goal_figures")}  # noqa: E731
        old = ("other", H, "h3", 1.0, None, False)
        self.sync(figures=[*self.FIGURES, old])
        first = held()
        self.assertEqual(plain(), {("h1", 1, 0), ("h2", 1, 0), ("a1", 1, 0), ("h3", 1, 0)})
        self.sync(figures=[*self.FIGURES, old])
        self.assertEqual(held(), first)
        self.sync(figures=[("om", H, "h1", 1.0, None, False), ("om", H, "h2", None, 1.0, False), ("om", A, "a1", None, None, False)])
        self.assertEqual(plain(), {("h1", 1, 0), ("h2", 0, 1), ("h3", 1, 0)})

    def test_the_nightly_import_leaves_old_matches_to_the_repair(self):
        """PN-158: their figures are kept, their scores wait."""
        old, recent = self.match("om", score=(1, 1), days=400), self.match("new", score=(1, 1))
        self.sync(events=[*self.EVENTS, *[("new", *row[1:]) for row in self.EVENTS]], figures=[("om", H, "h1", 1.0, None, False)])
        self.sync(figures=[*self.FIGURES, *[("new", *row[1:]) for row in self.FIGURES]])
        self.assertEqual((self.scores(old), self.scores(recent)), (self.as_filed(1, 1), self.WON))
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.opta_goal_figures WHERE match_id = %s", (old,)).fetchone()[0], 3)

    def test_the_score_of_another_source_is_not_judged(self):
        """PN-154: a cup's own source gave 2-1 after extra time; Opta's goals prove nothing here."""
        mid = self.match("om", score=(2, 1), home_score_90=1, away_score_90=1, home_score_et=2, away_score_et=1, source="openligadb")
        self.sync(events=self.EVENTS)
        self.assertEqual(self.scores(mid), self.WON)

    def test_the_first_source_keeps_its_score(self):
        """PN-154: it says 1-1 and is not contradicted; and where it gave the final score, nothing is left to deduce."""
        ours, told = self.match("om", score=(1, 1)), self.match("told", score=(2, 1), days=11, home_score_90=1, away_score_90=1)
        for mid, key in ((ours, "p1"), (told, "p2")):
            self.key("match", key, mid, provider="pitchapi")
        self.db.execute("INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s, 'summary', 'pitchapi')", (ours,))
        self.sync(events=[*self.EVENTS, *[("told", *row[1:]) for row in self.EVENTS]], figures=self.FIGURES)
        self.assertEqual(self.scores(ours), self.as_filed(1, 1))
        self.assertEqual(self.scores(told), ((2, 1), (1, 1), (None, None)))

    def test_a_shoot_out_kick_filed_as_a_goal_is_no_goal(self):
        """PN-152, PN-194: 1-1, the goals of extra time level it at 2-2 or there are none; the kicks come after."""
        kicks = lambda key, first: [shot(key, first + i, 120 + i // 4, side, who, kind, "Penalty") for i, (side, who, kind) in enumerate((  # noqa: E731
            (H, "h1", GOAL), (A, "a1", GOAL), (H, "h2", GOAL), (A, "a2", MISS), (H, "h3", GOAL), (A, "a3", MISS)))]
        final, real = self.match("om", score=(1, 1)), self.match("real", score=(1, 1), days=11)
        base = lambda key: [goal(key, 20, H, "h1"), goal(key, 80, A, "a1"), card(key, 115)]  # noqa: E731
        self.sync(events=[*base("om"), goal("om", 120, H, "h1"), goal("om", 120, A, "a1"), goal("om", 120, H, "h2"),
                          *base("real"), goal("real", 100, H, "h2"), goal("real", 119, A, "a3")],
                  shots=[shot("om", 1, 20, H, "h1"), shot("om", 2, 80, A, "a1"), *kicks("om", 10),
                         shot("real", 31, 20, H, "h1"), shot("real", 32, 80, A, "a1"), shot("real", 33, 100, H, "h2"), shot("real", 34, 119, A, "a3"), *kicks("real", 40)])
        self.assertEqual(self.scores(final), ((1, 1), (1, 1), (1, 1)))
        self.assertEqual(self.scores(real), ((2, 2), (1, 1), (2, 2)))

    def test_the_raw_file_says_which_goals_are_in_extra_time(self):
        """PN-151: 95 is second-half stoppage time and 94 extra time (Genemuiden-Willem II, 30 October 2024)."""
        mid = self.match("om", score=(1, 1))
        rows = [goal("om", 20, H, "h1"), goal("om", 95, A, "a1"), goal("om", 94, A, "a2"), card("om", 116)]
        raw = [("om", 1, GOAL, 1, 20, 0, H, "h1"), ("om", 2, GOAL, 2, 95, 0, A, "a1"), ("om", 3, GOAL, 3, 94, 0, A, "a2"), ("om", 4, CARD, 4, 116, 0, H, "h4")]
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=rows, raw=raw, figures=[("om", A, "a1", 1.0, None, False), ("om", A, "a2", 1.0, None, False)])
        self.sync(fixtures=[self.file_row("om", (1, 1))], events=rows)
        self.assertEqual(self.scores(mid), ((1, 2), (1, 1), (1, 2)))
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(mid)], [(20, "first_half"), (95, "second_half"), (94, "extra_time"), (116, "extra_time")])

    def test_the_repair_counts_then_corrects_then_writes_nothing(self):
        """PN-156, by the documented command."""
        from vega.panna.__main__ import main

        mids = {k: self.match(k, score=s, days=d) for k, s, d in (("om", (1, 1), 400), ("clean", (1, 0), 401), ("sides", (1, 1), 402))}
        self.sync(events=[*self.EVENTS, goal("clean", 20, H, "h1"), goal("sides", 20, H, "h1"), goal("sides", 30, H, "h2"), goal("sides", 104, A, "a1"), card("sides", 118)], figures=self.FIGURES)
        self.db.execute("""UPDATE core.matches SET home_score = coalesce(home_score_90, home_score), away_score = coalesce(away_score_90, away_score),
                             home_score_90 = NULL, away_score_90 = NULL, home_score_et = NULL, away_score_et = NULL""")
        self.db.execute("DELETE FROM ops.dirty_scopes")
        everything = list(mids.values())

        def run(*argv):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["--mode", "repair-opta-extra-time", "--database-url", DSN, *argv]), 0)
            return json.loads(out.getvalue())

        before = self.state(*everything)
        plan = run("--dry-run")
        self.assertEqual((self.state(*everything), self.scores(mids["om"])), (before, self.as_filed(1, 1)))
        self.assertEqual({k: plan[k] for k in ("matches_read", "matches", "goals", "unproven")}, {"matches_read": 3, "matches": 1, "goals": 1, "unproven": 1}, plan)
        self.assertEqual({**run(), "dry_run": True}, plan)
        self.assertEqual([self.scores(m) for m in everything], [self.WON, self.as_filed(1, 0), self.as_filed(1, 1)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.dirty_scopes WHERE scope_kind = 'team_season'").fetchone()[0], 2)
        after = self.state(*everything)
        self.assertEqual((run()["matches"], self.state(*everything)), (0, after))
        self.assertEqual(self.settled(), 2)
