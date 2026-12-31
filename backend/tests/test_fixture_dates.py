"""A first leg with the same score cannot take the return's date, keys or extra time."""

from datetime import date, timedelta
from unittest.mock import patch

from test_league_match_doubles import Base, SEASON
from vega.normalize import normalize_family
from vega.panna import reconcile
from vega.panna.reconcile import reconcile_matches, repair_duplicate_entities
from vega.store import Store

DAY = date(SEASON, 10, 15)
AFTER = dict(home_score_90=1, away_score_90=1, home_score_et=2, away_score_et=2,
             home_penalty_score=4, away_penalty_score=3)


class CupDates(Base):
    def cup(self):
        self.ed, self.clubs = self.league(f"Knockout Cup {self.keys}", 2, kind="cup")
        self.comp = self.one("SELECT competition_id FROM core.competition_seasons WHERE id=%s", self.ed)
        self.competition = self.key("competition", "opta", self.comp)
        self.opta = [self.key("team", "opta", team) for team in self.clubs]
        self.pitch = [
            {"id": self.one("""SELECT provider_key FROM core.provider_ids WHERE provider='pitchapi'
                               AND entity_type='team' AND entity_id=%s""", team), "name": f"Team {team}"}
            for team in self.clubs
        ]

    def played(self, provider, score, delta=0, reverse=False, extra=False):
        mid = self.match(self.ed, *(self.clubs[::-1] if reverse else self.clubs),
                         DAY + timedelta(days=delta), score=score, by=provider, ht=(0, 0))
        if provider == "opta":
            self.x("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'summary','opta')", mid)
        if extra:
            self.x("""UPDATE core.matches SET leg=2, home_score_90=1, away_score_90=1, home_score_et=2,
                      away_score_et=2, home_penalty_score=4, away_penalty_score=3 WHERE id=%s""", mid)
        elif delta:
            self.x("UPDATE core.matches SET leg=1 WHERE id=%s", mid)
        return mid

    def snapshot(self, mid):
        return self.x("""SELECT match_date,home_score,away_score,home_score_90,away_score_90,
                                home_score_et,away_score_et,home_penalty_score,away_penalty_score,
                                leg,source,revision,updated_at,xmin
                         FROM core.matches WHERE id=%s""", mid).fetchone()

    def target(self, provider, key):
        return self.one("""SELECT entity_id FROM core.provider_ids WHERE entity_type='match'
                           AND provider=%s AND provider_key=%s""", provider, key)

    def opta_row(self, key, score=(1, 1), delta=0):
        return dict(match_id=key, competition=self.competition, season_id=SEASON, season_raw="2026/2027",
                    match_date=DAY + timedelta(days=delta), match_status="Played", venue_neutral=True,
                    home_team_id=self.opta[0], away_team_id=self.opta[1], home_team="A", away_team="B",
                    home_score=score[0], away_score=score[1], home_score_ht=0, away_score_ht=0, attendance=None)

    def pitch_row(self, key, score=(2, 2), delta=0, extra=False):
        payload = dict(id=key, home_team=self.pitch[0], away_team=self.pitch[1], status="finished",
                       date=str(DAY + timedelta(days=delta)), score_home=score[0], score_away=score[1])
        batch = normalize_family("summary", payload)
        if extra:
            batch.rows["core.matches"][0].update(AFTER)
        return batch

    def read(self, provider, *rows):
        with self.db.transaction():
            self.x("SET LOCAL ROLE vega_collect")
            if provider == "opta":
                reconcile_matches(self.db, list(rows), {self.competition: self.comp}, dict(zip(self.opta, self.clubs)), {SEASON})
            else:
                batch = rows[0]
                for other in rows[1:]:
                    batch.rows["core.matches"].extend(other.rows["core.matches"])
                Store(self.db).save_matches(batch, self.ed)

    def test_return_is_linked_even_with_an_equal_score_on_a_different_date(self):
        for provider in ("pitchapi", "opta"):
            for delta, reverse in ((-7, False), (14, False), (-2, False), (-2, True), (-7, True), (-15, False)):
                with self.subTest(provider=provider, delta=delta, reverse=reverse):
                    self.cup()
                    key = f"m_9{self.ed:05d}"
                    if provider == "opta":
                        same = self.played("pitchapi", (2, 2), extra=True)
                        other = self.played("pitchapi", (1, 1), delta, reverse)
                        row = self.opta_row(key)
                    else:
                        same = self.played("opta", (1, 1))
                        other = self.played("opta", (2, 2), delta, reverse)
                        row = self.pitch_row(key, extra=True)
                    before = self.snapshot(other)
                    for _ in range(2):
                        self.read(provider, row)
                        self.assertEqual(self.target(provider, key), same)
                        self.assertEqual(self.snapshot(other), before)
                        self.assertEqual(self.snapshot(same)[:9], (DAY, 2, 2, 1, 1, 2, 2, 4, 3))
                        self.assertEqual(self.ids(self.ed), {same, other})

    def test_unexplained_result_is_held_without_stealing_or_inserting(self):
        for provider, stored in (("pitchapi", "opta"), ("opta", "pitchapi")):
            for owner in (stored, "both", provider):
                with self.subTest(provider=provider, owner=owner):
                    self.cup()
                    key = f"m_9{self.ed:05d}"
                    same = self.played(owner, (1, 2))
                    other = self.played(stored, (2, 1), -7)
                    row = self.pitch_row(key, (2, 1)) if provider == "pitchapi" else self.opta_row(key, (2, 1))
                    before = [self.snapshot(m) for m in (same, other)]
                    for _ in range(2):
                        self.read(provider, row)
                        self.assertIsNone(self.target(provider, key))
                        self.assertEqual(self.ids(self.ed), {same, other})
                        self.assertEqual([self.snapshot(m) for m in (same, other)], before)
                        self.assertEqual(self.one("""SELECT candidate_entity_ids FROM ops.identity_review
                                                    WHERE provider=%s AND provider_key=%s AND reason='MATCH_LINK_CONFLICT'""",
                                                  provider, key), [same])

    def test_a_second_same_day_sheet_prevents_a_guess(self):
        for provider, stored in (("pitchapi", "opta"), ("opta", "pitchapi")):
            with self.subTest(provider=provider):
                self.cup()
                key = f"m_9{self.ed:05d}"
                first = self.played(stored, (1, 1))
                second = self.played(stored, (1, 2))
                before = self.snapshot(first), self.snapshot(second)
                self.read(provider, self.pitch_row(key, (1, 1)) if provider == "pitchapi" else self.opta_row(key))
                self.assertIsNone(self.target(provider, key))
                self.assertEqual(self.ids(self.ed), {first, second})
                self.assertEqual((self.snapshot(first), self.snapshot(second)), before)

    def test_another_key_in_the_same_page_cannot_take_a_reserved_day(self):
        for provider in ("pitchapi", "opta"):
            for reverse in (False, True):
                with self.subTest(provider=provider, reverse=reverse):
                    self.cup()
                    key, earlier = f"m_9{self.ed:05d}", f"m_8{self.ed:05d}"
                    if provider == "opta":
                        same = self.played("pitchapi", (2, 2), extra=True)
                        rows = [self.opta_row(key), self.opta_row(earlier, (2, 2), -7)]
                    else:
                        same = self.played("opta", (1, 1))
                        rows = [self.pitch_row(key, extra=True), self.pitch_row(earlier, (1, 1), -7)]
                    self.read(provider, *(rows[::-1] if reverse else rows))
                    self.assertEqual(self.target(provider, key), same)
                    self.assertNotEqual(self.target(provider, earlier), same)
                    self.assertEqual(self.snapshot(same)[:9], (DAY, 2, 2, 1, 1, 2, 2, 4, 3))

    def test_a_larger_score_alone_does_not_prove_extra_time(self):
        for provider in ("pitchapi", "opta"):
            with self.subTest(provider=provider):
                self.cup()
                key = f"m_9{self.ed:05d}"
                if provider == "opta":
                    same = self.played("pitchapi", (2, 2))
                    row = self.opta_row(key)
                else:
                    same = self.played("opta", (1, 1))
                    row = self.pitch_row(key)
                before = self.snapshot(same)
                self.read(provider, row)
                self.assertIsNone(self.target(provider, key))
                self.assertEqual(self.ids(self.ed), {same})
                self.assertEqual(self.snapshot(same), before)

    def test_two_keys_claiming_the_same_return_cannot_redistribute_the_legs(self):
        self.cup()
        same = self.played("pitchapi", (2, 2), extra=True)
        other = self.played("pitchapi", (2, 2), -7)
        before = self.snapshot(same), self.snapshot(other)
        rows = [self.opta_row("ninety"), self.opta_row("final", (2, 2))]
        for order in (rows, rows[::-1]):
            self.read("opta", *order)
            self.assertNotEqual(self.target("opta", "final"), other)
            self.assertEqual((self.snapshot(same), self.snapshot(other)), before)
            self.assertIsNone(self.target("opta", "ninety"))
            self.assertIsNone(self.target("opta", "final"))
            self.assertEqual(self.ids(self.ed), {same, other})

    def test_repair_rechecks_a_return_that_arrives_after_planning(self):
        self.cup()
        other = self.played("pitchapi", (1, 1), -7)
        duplicate = self.played("opta", (1, 1))
        before = self.snapshot(other), self.snapshot(duplicate)
        execute = reconcile._execute_match_merges
        arrived = []

        def late_return(*args, **kwargs):
            arrived.append(self.played("pitchapi", (2, 2), extra=True))
            return execute(*args, **kwargs)

        with patch.object(reconcile, "_execute_match_merges", late_return):
            repair_duplicate_entities(self.db, dry_run=False)
        self.assertEqual(len(arrived), 1)
        self.assertEqual(self.ids(self.ed), {duplicate, other, arrived[0]})
        self.assertEqual((self.snapshot(other), self.snapshot(duplicate)), before)

    def test_shift_without_an_incumbent_is_still_accepted(self):
        for provider, stored in (("pitchapi", "opta"), ("opta", "pitchapi")):
            with self.subTest(provider=provider):
                self.cup()
                key = f"m_9{self.ed:05d}"
                original = self.played(stored, (1, 1), -7)
                self.read(provider, self.pitch_row(key, (1, 1)) if provider == "pitchapi" else self.opta_row(key))
                self.assertEqual(self.target(provider, key), original)
                self.assertEqual(self.ids(self.ed), {original})

    def lineups(self, clubs, first, second):
        for team in clubs:
            for i in range(3):
                player = self.one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", f"Player {team} {i}")
                for mid in (first, second):
                    self.x("""INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter)
                              VALUES (%s,%s,%s,%s,true)""", SEASON, mid, team, player)

    def test_lineups_alone_cannot_resolve_a_score_conflict_on_the_return(self):
        self.cup()
        other = self.played("pitchapi", (1, 1), -7)
        same = self.played("pitchapi", (3, 2))
        self.x("UPDATE core.matches SET home_penalty_score=4, away_penalty_score=3 WHERE id=%s", same)
        duplicate = self.played("opta", (1, 1))
        self.lineups(self.clubs, same, duplicate)
        before = {m: self.snapshot(m) for m in (other, same, duplicate)}
        self.assertEqual(repair_duplicate_entities(self.db, dry_run=True)["matches_found"], 0)
        repair_duplicate_entities(self.db, dry_run=False)
        self.assertEqual({m: self.snapshot(m) for m in before}, before)

    def test_return_losing_its_period_evidence_after_planning_stays_separate(self):
        self.cup()
        other = self.played("pitchapi", (1, 1), -7)
        same = self.played("pitchapi", (2, 2), extra=True)
        duplicate = self.played("opta", (1, 1))
        self.lineups(self.clubs, same, duplicate)
        execute = reconcile._execute_match_merges

        def correction(*args, **kwargs):
            self.x("UPDATE core.matches SET home_score_90=NULL, away_score_90=NULL WHERE id=%s", same)
            return execute(*args, **kwargs)

        with patch.object(reconcile, "_execute_match_merges", correction):
            result = repair_duplicate_entities(self.db, dry_run=False)
        self.assertEqual((result["matches_found"], result["matches_merged"]), (1, 0))
        self.assertEqual(self.ids(self.ed), {other, same, duplicate})

    def test_a_known_different_leg_blocks_the_shift_even_with_the_same_score(self):
        self.cup()
        moved = self.played("pitchapi", (1, 1), -7)
        shifted = self.played("opta", (1, 1))
        self.x("UPDATE core.matches SET leg=2 WHERE id=%s", shifted)
        before = [self.snapshot(mid) for mid in (moved, shifted)]
        for preview in (True, False):
            result = repair_duplicate_entities(self.db, dry_run=preview)
            self.assertEqual(result["sample_matches"], [])
            self.assertEqual([self.snapshot(mid) for mid in (moved, shifted)], before)

    def test_repair_reserves_both_ends_even_without_lineup_proof(self):
        self.cup()
        clubs = self.clubs
        same = self.played("pitchapi", (2, 2), extra=True)
        other = self.played("pitchapi", (1, 1), -14)
        duplicate = self.played("opta", (1, 1))
        competing = self.played("opta", (2, 2), -7)
        self.cup()
        moved = self.played("pitchapi", (1, 1), -7)
        shifted = self.played("opta", (1, 1))
        original = {m: self.snapshot(m) for m in (same, other, duplicate, competing)}
        dry = repair_duplicate_entities(self.db, dry_run=True)
        self.assertEqual([(x["dup_mid"], x["canon_mid"]) for x in dry["sample_matches"]], [(shifted, moved)])
        repair_duplicate_entities(self.db, dry_run=False)
        self.assertGone(shifted, moved)
        self.assertEqual({m: self.snapshot(m) for m in original}, original)
        self.lineups(clubs, same, duplicate)
        dry = repair_duplicate_entities(self.db, dry_run=True)
        self.assertEqual([(x["dup_mid"], x["canon_mid"], x["rule"]) for x in dry["sample_matches"]],
                         [(duplicate, same, "knockout_aet_same_day")])
        self.assertEqual({m: self.snapshot(m) for m in original}, original)
        for _ in range(2):
            repair_duplicate_entities(self.db, dry_run=False)
            self.assertGone(duplicate, same)
            self.assertEqual(self.snapshot(same)[:9], (DAY, 2, 2, 1, 1, 2, 2, 4, 3))
            for mid in (other, competing):
                self.assertEqual(self.snapshot(mid), original[mid])
