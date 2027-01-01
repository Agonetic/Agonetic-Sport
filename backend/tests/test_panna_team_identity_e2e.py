"""Fixture, review and profile reconciliation against the same team and player records."""

from datetime import date, timedelta

from test_panna_halves_e2e import A, H, TODAY, OptaFilesCase
from vega.panna.identity_cli import resolve_identity_review
from vega.panna.reconcile import (
    apply_resolved_reviews,
    reconcile_players_for_appearances,
    reconcile_players_from_bios,
    reconcile_teams,
    resolve_pending_team_reviews,
)


def fixture(code, key, name, day=TODAY):
    return dict(competition=code, match_date=day, home_team_id=key, away_team_id=A,
                home_team=name, away_team=A, home_score=1, away_score=1)


class TeamIdentity(OptaFilesCase):
    def team_for(self, key):
        return self.db.execute(
            """SELECT t.id, t.is_national, t.is_women, t.gender FROM core.provider_ids p
               JOIN core.teams t ON t.id=p.entity_id WHERE p.entity_type='team' AND p.provider='opta'
               AND p.provider_key=%s AND p.is_current""", (key,)).fetchone()

    def test_short_names_and_schedules_respect_existing_team_gender(self):
        sql = self.db.execute
        alba, city, villa, east = [tid for tid, in sql(
            """INSERT INTO core.teams(name, is_women, gender)
               VALUES ('Alba',true,'men'),('City',false,'women'),('Villa',true,'women'),('East',false,'men') RETURNING id""")]
        games = [self.match(str(n), days=n, home_team_id=city) for n in (3, 10)]
        rows = [fixture("WSL", "alba", "Alba"), fixture("WSL", "east", "East"),
                fixture("Premier_League", "villa", "Villa"), fixture("WSL", "new", "West Town")]
        rows.extend(fixture("WSL", "city", "West City", day) for day, in sql(
            "SELECT match_date FROM core.matches WHERE id=ANY(%s)", (games,)))
        linked, _ = reconcile_teams(self.db, rows, set())
        with self.subTest("short name"):
            self.assertEqual(linked["alba"], alba)
        with self.subTest("schedule"):
            self.assertEqual(linked["city"], city)
        with self.subTest("separate men's and women's clubs"):
            self.assertNotEqual(linked["villa"], villa)
            self.assertNotEqual(linked["east"], east)
        for key in ("new", "east"):
            with self.subTest(key=key):
                self.assertEqual(self.team_for(key)[2:], (True, "women"))
        self.assertEqual(reconcile_teams(self.db, rows, set())[1]["auto_created"], 0)

    def test_team_reviews_match_and_create_with_the_competitions_identity(self):
        sql = self.db.execute
        alba, villa = [tid for tid, in sql(
            "INSERT INTO core.teams(name, is_women) VALUES ('Alba',true),('Villa',true) RETURNING id")]
        sql("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason,context,status)
               VALUES ('team','opta','alba','Alba',%s,'NO_MATCH','comps=WSL','pending'),
                      ('team','opta','villa','Villa',%s,'NO_MATCH','comps=Premier_League','pending'),
                      ('team','opta','west','West','{}','NO_MATCH','comps=WSL','pending'),
                      ('team','opta','cli','Lake','{}','NO_MATCH','comps=WSL; country=FRA','pending'),
                      ('team','opta','manual','Town','{}','NO_MATCH','comps=WSL','created')""",
            ([alba], [villa]))
        for dry_run in (True, False):
            result = resolve_identity_review(self.db, entity_type="team", provider="opta", provider_key="cli", action="create", dry_run=dry_run)
            self.assertEqual(result["country_code"], "FRA")
            if dry_run:
                self.assertIsNone(self.team_for("cli"))
        self.assertEqual(sql("SELECT country_code FROM core.teams WHERE name='Lake'").fetchone(), ("FRA",))
        resolve_pending_team_reviews(self.db)
        apply_resolved_reviews(self.db)
        with self.subTest("short name"):
            self.assertEqual(self.team_for("alba")[0], alba)
        with self.subTest("separate men's club"):
            self.assertNotEqual(self.team_for("villa")[0], villa)
        for key in ("west", "manual", "cli"):
            with self.subTest(key=key):
                self.assertEqual(self.team_for(key)[2:], (True, "women"))
        self.assertEqual(apply_resolved_reviews(self.db), 0)

    def test_equal_frequency_spellings_do_not_depend_on_the_first_fixture(self):
        amber = self.db.execute("INSERT INTO core.teams(name) VALUES ('Amber') RETURNING id").fetchone()[0]
        rows = [fixture("Ligue_1", "same", "Amber", TODAY - timedelta(days=3)), fixture("Ligue_1", "same", "Zircon")]
        for order in (rows, rows[::-1]):
            with self.subTest(first=order[0]["home_team"]), self.db.transaction(force_rollback=True):
                mapped, _ = reconcile_teams(self.db, order, set())
                self.assertEqual(mapped["same"], amber)
                self.assertEqual(self.team_for("same")[0], amber)

    def test_continental_namesakes_and_the_africa_cup_alias(self):
        sql = self.db.execute
        comoros = sql("INSERT INTO core.teams(name,is_national) VALUES ('Comoros',true) RETURNING id").fetchone()[0]
        with self.subTest("national side"):
            linked, _ = reconcile_teams(self.db, [fixture("Africa_Cup", "comoros", "Comoros")], set())
            self.assertEqual(linked["comoros"], comoros)
        for code in ("CRO", "BUL", "HRV", "BGR", "RSA"):
            with self.subTest(code=code), self.db.transaction(force_rollback=True):
                sql("INSERT INTO core.countries(code) VALUES (%s) ON CONFLICT DO NOTHING", (code,))
                club = sql("INSERT INTO core.teams(name,country_code) VALUES ('United',%s) RETURNING id", (code,)).fetchone()[0]
                linked, _ = reconcile_teams(self.db, [fixture("CAF_CL", "united", "United")], set())
                self.assertEqual(linked["united"] == club, code == "RSA")

    def test_only_exact_non_latin_spellings_enrich_an_existing_profile(self):
        sql = self.db.execute
        born = date(1997, 1, 1)
        for mode in ("batch", "appearance"):
            with self.subTest(mode=mode), self.db.transaction(force_rollback=True):
                names = {"h1": "田中健", "h2": "김정우", "h3": "Иван Петров", "h4": "田中健"}
                for key, name in names.items():
                    sql("UPDATE core.players SET name=%s, birth_date=%s WHERE id=%s", (name, born, self.player[key]))
                bios = {key: dict(player_id=key, player_name="田中武" if key == "h4" else name, height_cm=180,
                                  dob=date(2000, 1, 1) if key == "h3" else born) for key, name in names.items()}
                if mode == "batch":
                    reconcile_players_from_bios(self.db, list(bios.values()), set())
                else:
                    reconcile_players_for_appearances(self.db, [dict(player_id=k) for k in bios], bios, set())
                self.assertEqual(dict(sql("SELECT id,height_cm FROM core.players WHERE height_cm IS NOT NULL")),
                                 {self.player[k]: 180 for k in ("h1", "h2")})
                self.assertCountEqual([key for key, in sql("SELECT provider_key FROM ops.identity_review WHERE reason='PLAYER_BIO_CONFLICT'")],
                                      ["h3", "h4"])

    def test_lineup_review_lists_every_joint_leader_and_no_weaker_player(self):
        mid = self.match("tie")
        sql = self.db.execute
        sql("INSERT INTO ops.family_state(match_id,family,status) VALUES (%s,'lineups','ok')", (mid,))
        born = date(1997, 1, 1)
        candidates = [pid for pid, in sql(
            """INSERT INTO core.players(name,birth_date)
               SELECT 'Alice First', CASE WHEN n<=6 THEN %s::date END FROM generate_series(1,7) n RETURNING id""", (born,))]
        sql("""INSERT INTO core.lineup_players(season_id,match_id,team_id,player_id)
               SELECT 2026,%s,%s,unnest(%s::integer[])""", (mid, self.team[H], candidates))
        app = dict(player_id="new", player_name="Alice First", vega_match_id=mid, vega_team_id=self.team[H])
        linked = reconcile_players_for_appearances(self.db, [app], {"new": dict(app, dob=born)}, set())
        self.assertNotIn("new", linked)
        self.assertEqual(sql("SELECT reason,candidate_entity_ids FROM ops.identity_review WHERE provider_key='new'").fetchall(),
                         [("AMBIGUOUS_PLAYER_LINEUP", sorted(candidates[:6]))])


class FixtureEvidence(OptaFilesCase):
    def report(self, key, day, status="Played"):
        return dict(fixture("Ligue_1", H, H, day), match_id=key, season_id=2026, season_raw="2026-2027",
                    home_score_ht=None, away_score_ht=None, match_status=status, attendance=None)

    def accept(self, *rows):
        from vega.panna.reconcile import reconcile_matches

        league = self.db.execute("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (self.ed,)).fetchone()[0]
        with self.db.transaction():
            self.db.execute("SET LOCAL ROLE vega_collect")
            return reconcile_matches(self.db, rows, {"Ligue_1": league}, self.team, {2026})[1]

    def test_conflicting_reports_never_publish_the_first_score(self):
        from test_panna_halves_e2e import fixtures_file
        from vega.panna.ingest import load_fixtures

        sql = self.db.execute
        day = TODAY - timedelta(days=10)
        mid = self.match("disputed", (0, 0))
        reports = [("disputed", day, H, A, score, (0, 0), "Ligue_1") for score in [(2, 1), (4, 3)]]
        good = ("certain", day - timedelta(days=14), H, A, (3, 0), (1, 0), "Ligue_1")
        for rows in (reports, reports[::-1]):
            with self.subTest(first=rows[0][4]), self.db.transaction(force_rollback=True):
                path = fixtures_file(self.dir / "report.parquet", [*rows, good, good])
                result = load_fixtures(self.db, path, set(), set())[2]
                self.assertEqual(sql("SELECT home_score,away_score FROM core.matches WHERE id=%s", (mid,)).fetchone(), (0, 0))
                self.assertEqual(result["matches"]["quarantined_match"], 1)
                self.assertFalse(result["calendar_covered"])
                self.assertEqual(sql("SELECT count(*) FROM core.matches WHERE home_score=3 AND away_score=0").fetchone()[0], 1)
                self.assertEqual(sql("SELECT provider_key FROM ops.identity_review WHERE entity_type='match'").fetchall(), [("disputed",)])

    def test_earlier_play_does_not_move_a_postponed_match_back(self):
        day = TODAY - timedelta(days=10)
        mid = self.match("later", (None, None), status="postponed", source="pitchapi")
        self.key("match", "m_Later", mid, "pitchapi")
        for status in ("Playing", "Played"):
            for when in (day - timedelta(days=5), None, day, day + timedelta(days=5)):
                with self.subTest(when=when, status=status), self.db.transaction(force_rollback=True):
                    self.accept(self.report("later", when, status))
                    actual = self.db.execute("SELECT match_date,status,home_score FROM core.matches WHERE id=%s", (mid,)).fetchone()
                    if when is None or when < day:
                        self.assertEqual(actual, (day, "postponed", None))
                    else:
                        self.assertEqual(actual, (when, "in_play" if status == "Playing" else "finished", 1))

    def test_match_collision_follows_both_team_redirects(self):
        sql = self.db.execute
        root = self.team[H]
        for name in ("former", "earliest"):
            root = sql("INSERT INTO core.teams(name,merged_into) VALUES (%s,%s) RETURNING id", (name, root)).fetchone()[0]
        first = self.match("first")
        twin = self.match("remove", source="pitchapi", home_team_id=root)
        sql("DELETE FROM core.provider_ids WHERE entity_type='match' AND entity_id=%s", (twin,))
        self.key("match", "m_Twin", twin, "pitchapi")
        self.accept(self.report("first", TODAY - timedelta(days=10)))
        self.assertEqual(sql("""SELECT candidate_entity_ids FROM ops.identity_review
                                WHERE provider_key='first' AND reason='CROSS_PROVIDER_DUPLICATE_MATCH'""").fetchall(),
                         [(sorted((first, twin)),)])

    def test_unfreeze_rechecks_ownership_after_the_preview(self):
        from unittest.mock import Mock
        from vega.panna.reconcile import unfreeze_unplayed_dual_matches

        mid = self.match("live", status="in_play")
        self.key("match", "m_Live", mid, "pitchapi")
        sql = self.db.execute
        sql("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'summary','opta')", (mid,))
        sql("INSERT INTO ops.family_state(match_id,family,fingerprint,status) VALUES (%s,'summary',decode(repeat('ab',32),'hex'),'ok')", (mid,))

        def handoff():
            sql("UPDATE core.matches SET source='pitchapi' WHERE id=%s", (mid,))
            sql("UPDATE ops.family_provenance SET provider='pitchapi' WHERE match_id=%s AND family='summary'", (mid,))
            return self.db.transaction()

        self.assertEqual(unfreeze_unplayed_dual_matches(self.db, dry_run=True)["unfrozen"], 1)
        db = Mock(wraps=self.db)
        db.transaction.side_effect = handoff
        result = unfreeze_unplayed_dual_matches(db)
        self.assertEqual((result["unfrozen"], result["scored_requeued"]), (0, 0))
        self.assertTrue(sql("SELECT fingerprint IS NOT NULL FROM ops.family_state WHERE match_id=%s AND family='summary'", (mid,)).fetchone()[0])
        self.assertFalse(sql("SELECT 1 FROM ops.fetch_jobs WHERE entity_id=%s AND family='summary'", (mid,)).fetchall())

    def test_count_quarantined_teams_alongside_pending_claims(self):
        sql = self.db.execute
        sql("""INSERT INTO ops.identity_review(entity_type,provider,provider_key,provider_name,candidate_entity_ids,reason)
               VALUES ('team','opta','blocked','Blocked','{}','REEP_NAME_CONFLICT')""")
        with self.db.transaction():
            sql("SET LOCAL vega.native_identity_batch='27897dd9-bfcd-4fe9-9aa4-a956e19041c8'")
            rows = [fixture("Ligue_1", key, key) for key in ("blocked", "stranger")]
            for group in ([rows[0]], [rows[1]], rows):
                self.assertEqual(reconcile_teams(self.db, group, set(), dry_run=True)[1]["ambiguous"], len(group))

    def test_an_incomplete_result_can_protect_a_draw_but_cannot_replace_it(self):
        from vega.panna.replaced_ties import replaced

        tie = dict(fx={"competition": "FA_Cup"}, ed_id=self.ed, mday=TODAY - timedelta(days=10),
                   opta_mid="old", status="canceled", htid=1, atid=2, hs=None, as_=None, hs_ht=None, as_ht=None)
        award = dict(tie, opta_mid="award", status="awarded", atid=3, hs=3, as_=0)
        self.assertEqual(replaced([tie, award]), {"old"})
        for home, away in [(None, None), (1, None), (None, 2), (2, 1)]:
            reverse = dict(tie, opta_mid="return", htid=2, atid=1, status="finished", hs=home, as_=away)
            self.assertFalse(replaced([tie, award, reverse]))
            if None in (home, away):
                self.assertFalse(replaced([tie, dict(reverse, atid=3)]))

    def test_partial_return_leg_blocks_a_different_opponent_in_the_importer(self):
        from vega.panna.reconcile import FixtureCoverage, reconcile_matches

        league = self.db.execute("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (self.ed,)).fetchone()[0]
        third = self.db.execute("INSERT INTO core.teams(name) VALUES ('Other') RETURNING id").fetchone()[0]
        day = TODAY - timedelta(days=10)
        draw = dict(self.report("draw", day, "Cancelled"), competition="FA_Cup", home_score=None, away_score=None)
        award = dict(draw, match_id="award", match_status="Awarded", away_team_id="other", home_score=3, away_score=0)
        for status, score in (("Played", (2, None)), ("Played", (None, 1)), ("Awarded", (None, None))):
            with self.subTest(status=status, score=score), self.db.transaction(force_rollback=True):
                reverse = dict(draw, match_id="reverse", match_status=status, home_team_id=A, away_team_id=H,
                               home_score=score[0], away_score=score[1])
                coverage = FixtureCoverage()
                linked, stats = reconcile_matches(self.db, [draw, award, reverse], {"FA_Cup": league},
                                                  {**self.team, "other": third}, {2026}, coverage=coverage)
                self.assertTrue(coverage.unresolved_draw)
                self.assertEqual(stats["quarantined_match"], 1)
                self.assertEqual(set(linked), {"draw", "award"})

    def test_a_broken_draw_list_is_counted_across_chunks_but_not_across_approved_withdrawals(self):
        from vega.panna.reconcile import FixtureCoverage, reconcile_matches
        from vega.panna.replaced_ties import AT_MOST

        sql = self.db.execute
        league = sql("SELECT competition_id FROM core.competition_seasons WHERE id=%s", (self.ed,)).fetchone()[0]
        third = sql("INSERT INTO core.teams(name) VALUES ('Other') RETURNING id").fetchone()[0]
        coverage = FixtureCoverage()

        def apply(indices):
            rows = []
            for i in indices:
                day = TODAY - timedelta(days=10 + i)
                draw = dict(self.report(f"draw-{i}", day, "Cancelled"), competition="FA_Cup", home_score=None, away_score=None)
                rows.extend([draw, dict(draw, match_id=f"award-{i}", match_status="Awarded", away_team_id="other",
                                        home_score=3, away_score=0)])
            with self.db.transaction():
                return reconcile_matches(self.db, rows, {"FA_Cup": league}, {**self.team, "other": third}, {2026},
                                         coverage=coverage)

        sql("""INSERT INTO ops.identity_corrections(entity_type,provider,provider_key,entity_id,is_current,actor)
               VALUES ('match','opta','draw-0',NULL,NULL,'test')""")
        apply(range(AT_MOST))
        apply([AT_MOST - 1, AT_MOST])
        with self.assertRaisesRegex(ValueError, "replaced cup ties"):
            apply([AT_MOST + 1])
        self.assertIsNone(sql("SELECT 1 FROM core.provider_ids WHERE provider_key=%s", (f"award-{AT_MOST + 1}",)).fetchone())
