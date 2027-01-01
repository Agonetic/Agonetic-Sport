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
