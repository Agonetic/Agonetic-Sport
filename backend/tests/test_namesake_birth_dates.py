"""A player never keeps the birth date of a namesake (docs/audits/2026-12-28/FAILURE_MODES_NAMESAKE_BIRTH_DATES.md):
the correction in vega/transfermarkt.py, and the Wikidata reader that wrote those dates (vega/sources/player_facts.py)."""
from datetime import date, datetime, timezone
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from prerequisites import available, required
from template_base import fresh

HAS_PSYCOPG = available("psycopg")
if HAS_PSYCOPG:
    from vega import transfermarkt as tm
    from vega.sources import player_facts

DSN = os.environ.get("VEGA_V2_SOURCES_TEST_DSN")
FORMER, HIS = date(1983, 10, 13), date(2004, 3, 24)


@required(DSN and HAS_PSYCOPG, "requires VEGA_V2_SOURCES_TEST_DSN and psycopg")
class NamesakeFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = fresh(DSN)
        x = cls.db.execute
        x("INSERT INTO core.countries(code) VALUES ('ESP'), ('URU')")
        x("INSERT INTO core.seasons(id, label) VALUES (2023, '2023/2024'), (2024, '2024/2025') ON CONFLICT DO NOTHING")
        x("INSERT INTO core.competitions(id, name, country_code, kind) VALUES (1, 'LaLiga', 'ESP', 'league')")
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label) VALUES (23, 1, 2023, '2023'), (24, 1, 2024, '2024')")
        x("""INSERT INTO core.teams(id, name, country_code, is_national) VALUES (1, 'Real Madrid', 'ESP', false), (2, 'Fulham', 'ESP', false),
             (3, 'Celta', 'ESP', false), (9, 'Spain', 'ESP', true)""")
        x("SELECT core.ensure_season_partitions(2023), core.ensure_season_partitions(2024)")
        x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, match_date) VALUES
             (230, 23, 2023, 'pitchapi', 'finished', 1, 3, '2023-11-11'), (240, 24, 2024, 'pitchapi', 'finished', 2, 3, '2024-11-11'),
             (241, 24, 2024, 'pitchapi', 'finished', 9, 3, '2025-06-04')""")
        x("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES
             ('team', 'transfermarkt', '418', 1), ('team', 'transfermarkt', '931', 2), ('team', 'wikidata', 'Q8682', 1)""")

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def player(self, ident, birth=FORMER, name="Gonzalo García", matches=((230, 2023, 1),), key=None, wikidata=None):
        x = self.db.execute
        x("INSERT INTO core.players(id, name, birth_date, country_code, height_cm) VALUES (%s, %s, %s, 'URU', 185)", (ident, name, birth))
        for match, season, team in matches:
            x("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played) VALUES (%s, %s, %s, %s, 90)", (season, match, team, ident))
            x("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id) VALUES (%s, %s, %s, %s)", (season, match, team, ident))
        for provider, value in (("transfermarkt", key), ("wikidata", wikidata)):
            if value:
                x("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('player', %s, %s, %s)", (provider, value, ident))

    def member(self, key, birth=HIS, name="Gonzalo García", club="418", year=2023, height=182, foot="right"):
        x = self.db.execute
        x("""INSERT INTO core.provider_players(provider, provider_key, name, birth_date, height_cm, preferred_foot, read_on)
             VALUES ('transfermarkt', %s, %s, %s, %s, %s, current_date) ON CONFLICT DO NOTHING""", (key, name, birth, height, foot))
        if club:
            x("INSERT INTO core.provider_squads(provider, club_key, season_year, player_key, read_on) VALUES ('transfermarkt', %s, %s, %s, current_date)", (club, year, key))

    def birth(self, ident=10):
        return self.db.execute("SELECT birth_date FROM core.players WHERE id = %s", (ident,)).fetchone()[0]

    def links(self, provider="transfermarkt"):
        return self.db.execute("SELECT entity_id, provider_key FROM core.provider_ids WHERE entity_type = 'player' AND provider = %s ORDER BY 1", (provider,)).fetchall()


class OverlappingPlayerFactsTest(NamesakeFixture):
    def test_an_overlapping_wikidata_save_cannot_restore_the_namesake(self):
        from concurrent.futures import ThreadPoolExecutor
        from time import monotonic
        from vega.store import connect_local

        # Both sessions must see the original, unlinked player before the correction.
        self.player(10)
        self.member("935230")
        self.db.execute("UPDATE core.players SET height_cm=184 WHERE id=10")
        self.player(11, None, "Other Player", ((240, 2024, 2),))
        reader = tm.Reader(self.db, lambda *a: self.fail("a request"), log=lambda *a, **k: None)
        fetched = [(2, {"Q11": ({"otherplayer"}, HIS, 180)}), (1, {"Q259002": ({"gonzalogarcia"}, FORMER, 185)})]
        with connect_local(DSN) as other, ThreadPoolExecutor(1) as pool:
            other.execute("SET ROLE vega_collect")
            other_pid = other.info.backend_pid

            def wikidata_save():
                with other.transaction():
                    return player_facts.run(other, None, datetime.now(timezone.utc), prepared={"fetched": fetched, "failed_teams": {}})

            with self.db.transaction():
                reader.plan(link=True)
                self.assertEqual(self.birth(), HIS)
                pending = pool.submit(wikidata_save)
                deadline = monotonic() + 10
                while not pending.done() and monotonic() < deadline:
                    if self.db.execute("SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s))", (other_pid,)).fetchone()[0]:
                        break
                else:
                    self.fail("Wikidata never waited for the pending correction")
                # The higher ID belongs to the first club read, but must be locked after player 10.
                available = self.db.execute("SELECT id FROM core.players WHERE id=11 FOR NO KEY UPDATE SKIP LOCKED").fetchone()
            result = pending.result()
        self.assertEqual(self.db.execute("SELECT birth_date, height_cm, birth_date_source_url FROM core.players WHERE id=10").fetchone(),
                         (HIS, 182, "https://www.transfermarkt.com/-/profil/spieler/935230"))
        self.assertEqual(available, (11,))
        self.assertEqual((self.links(), self.links("wikidata"), result), ([(10, "935230")], [(11, "Q11")], (1, 1)))


class NamesakeBirthDatesTest(NamesakeFixture):
    def setUp(self):
        self.enterContext(self.db.transaction(force_rollback=True))
        self.said = []
        self.reader = tm.Reader(self.db, lambda *a: self.fail("a request"), log=lambda line, **k: self.said.append(line))

    def test_his_own_date_comes_back_with_what_the_namesake_had_hidden(self):  # NB-1
        x = self.db.execute
        self.player(10, key="935230", wikidata="Q259002", matches=((230, 2023, 1), (241, 2024, 9)))
        self.member("935230")
        x("""INSERT INTO core.player_fact_observations(source, source_player_id, player_id, source_url, observed_on)
             VALUES ('transfermarkt_snapshot', '33108', 10, 'https://www.transfermarkt.com/-/profil/spieler/33108', '2026-07-06')""")
        x("""INSERT INTO ops.reep_links(entity_type, target_provider, target_key, entity_id, reep_id, release_stamp, release_sha256, direction,
               anchor_tier, anchor_provider, anchor_key) VALUES ('player', 'transfermarkt', '935230', 10, 'r1', 's', repeat('0', 64), 'forward', 'tier0a', 'opta', 'k')""")
        self.reader.quarantine()
        doubted = "SELECT (SELECT quarantined_at IS NOT NULL FROM ops.provider_links WHERE provider_key = '935230'), (SELECT status FROM ops.reep_links)"
        self.assertEqual(x(doubted).fetchone(), (True, "quarantined"))
        self.reader.plan(link=True)
        self.assertEqual(x("SELECT birth_date, birth_date_source_url, height_cm, preferred_foot::text, country_code FROM core.players WHERE id = 10").fetchone(),
                         (HIS, "https://www.transfermarkt.com/-/profil/spieler/935230", 182, "right", "ESP"))
        self.assertEqual(x(doubted).fetchone(), (False, "active"))
        self.assertEqual((self.links(), self.links("wikidata")), ([(10, "935230")], []))
        self.assertEqual(x("SELECT count(*) FROM core.player_fact_observations").fetchone(), (0,))
        self.assertIn("transfermarkt namesake's birth date player=10 was=1983-10-13 is=2004-03-24 key=935230", self.said)
        self.assertEqual(self.reader.settle_namesakes(), {"settled": [], "left": []})  # NB-9

    def test_a_player_without_a_link_gets_it_the_same_day(self):  # NB-2
        self.player(10)
        self.member("935230")
        self.reader.plan(link=True)
        self.assertEqual((self.birth(), self.links()), (HIS, [(10, "935230")]))

    def test_what_two_sources_say_of_one_man_stays(self):  # NB-3
        for birth in (date(2004, 3, 25), date(1994, 3, 24), date(2005, 3, 30), date(2002, 3, 26)):
            with self.subTest(birth), self.db.transaction(force_rollback=True):
                self.player(10, birth, key="935230")
                self.member("935230")
                self.assertEqual(self.reader.settle_namesakes(), {"settled": [], "left": []})
                self.assertEqual(self.birth(), birth)

    def test_a_date_that_one_of_his_clubs_confirms_stays(self):  # NB-4
        self.player(10, matches=((230, 2023, 1), (240, 2024, 2)))
        self.member("935230")
        self.member("33108", FORMER, "G. García García", club="931", year=2024)
        self.reader.settle_namesakes()
        self.assertEqual(self.birth(), FORMER)

    def test_two_of_that_name_on_either_side_prove_nothing(self):  # NB-5
        for second in ("theirs", "ours"):
            with self.subTest(second), self.db.transaction(force_rollback=True):
                self.player(10)
                self.member("935230")
                if second == "theirs":
                    self.member("777", date(2001, 1, 2))
                else:
                    self.player(11, None)
                self.reader.settle_namesakes()
                self.assertEqual(self.birth(), FORMER)

    def test_two_clubs_that_do_not_agree_prove_nothing(self):  # NB-5
        for twice in ("the member", "the player"):
            with self.subTest(twice), self.db.transaction(force_rollback=True):
                self.member("935230")
                if twice == "the member":
                    self.player(10, matches=((230, 2023, 1), (240, 2024, 2)))
                    self.member("777", date(2001, 1, 2), club="931", year=2024)
                else:
                    self.player(10)
                    self.player(11, matches=((240, 2024, 2),))
                    self.member("935230", club="931", year=2024)
                self.assertEqual(self.reader.settle_namesakes(), {"settled": [], "left": []})

    def test_the_squad_of_another_time_proves_nothing(self):  # NB-6
        self.player(10)
        self.member("935230", year=2025)
        self.reader.settle_namesakes()
        self.assertEqual(self.birth(), FORMER)

    def test_a_member_no_longer_listed_proves_nothing(self):  # NB-6
        self.player(10)
        self.member("935230")
        self.db.execute("UPDATE core.provider_squads SET absent_since = current_date")
        self.reader.settle_namesakes()
        self.assertEqual(self.birth(), FORMER)

    def test_a_withdrawn_member_cannot_confirm_the_namesakes_date(self):
        self.player(10)
        self.member("935230")
        self.member("33108", FORMER)
        self.db.execute("UPDATE core.provider_squads SET absent_since = current_date WHERE player_key = '33108'")
        self.reader.settle_namesakes()
        self.assertEqual(self.birth(), HIS)

    def test_a_second_clubs_near_match_still_disputes_the_first_clubs_claim(self):
        self.player(10, matches=((230, 2023, 1), (240, 2024, 2)))
        self.member("935230")
        self.member("777", date(1983, 10, 14), club="931", year=2024)
        self.assertEqual(self.reader.settle_namesakes(), {"settled": [], "left": []})
        self.assertEqual(self.birth(), FORMER)

    def test_his_age_must_be_possible_at_other_clubs_too(self):
        self.player(10, matches=((230, 2023, 1), (240, 2024, 2)))
        # A match for another club, even one whose squad we cannot read, places him on the pitch at 14.
        self.db.execute("DELETE FROM core.provider_ids WHERE provider_key='418'")
        self.member("777", date(2009, 3, 24), club="931", year=2024)
        self.assertEqual(self.reader.settle_namesakes(), {"settled": [], "left": []})
        self.assertEqual(self.birth(), FORMER)

    def test_full_and_short_names_cannot_choose_between_two_people(self):
        for birth in (FORMER, None):
            with self.subTest(birth=birth), self.db.transaction(force_rollback=True):
                self.player(10, birth, name="Lucas Paz", wikidata="Q259002")
                self.db.execute("UPDATE core.players SET short_name='L. Paz' WHERE id=10")
                self.member("935230", name="Lucas Paz")
                self.member("777", date(2001, 1, 2), name="L. Paz")
                self.reader.plan(link=True)
                self.assertEqual((self.birth(), self.links(), self.links("wikidata")), (birth, [], [(10, "Q259002")]))

    def test_another_clubs_short_name_disputes_the_correction_without_a_teammate(self):
        self.player(10, matches=((230, 2023, 1), (240, 2024, 2)))
        self.db.execute("UPDATE core.players SET short_name='G. García' WHERE id=10")
        self.member("935230")
        self.member("777", date(2001, 1, 2), "G. García", club="931", year=2024)
        self.assertEqual(self.reader.settle_namesakes(dry_run=True)["settled"], [])
        self.reader.plan(link=True)
        self.assertEqual((self.birth(), self.links()), (FORMER, []))

    def test_a_member_with_an_exact_claim_in_another_club_cannot_lend_his_birth_date(self):
        self.player(10, wikidata="Q259002")
        self.player(11, HIS, matches=((240, 2024, 2),))
        self.member("935230")
        self.member("935230", club="931", year=2024)
        self.reader.plan(link=True)
        self.assertEqual((self.birth(), self.links(), self.links("wikidata")),
                         (FORMER, [(11, "935230")], [(10, "Q259002")]))

    def test_disputed_profiles_cannot_supply_replacement_facts(self):
        x = self.db.execute
        for ledger in ("provider", "reep"):
            for key, player in (("935230", 10), ("935230", 11), ("777", 10)):
                with self.subTest(ledger=ledger, key=key, player=player), self.db.transaction(force_rollback=True):
                    self.player(10, wikidata="Q259002")
                    self.player(11, None, "Other", ())
                    self.member("935230")
                    if ledger == "provider":
                        x("""INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule, quarantined_at, quarantine_reason)
                             VALUES ('player', 'transfermarkt', %s, %s, 'snapshot', now(), 'manual')""", (key, player))
                    else:
                        x("""INSERT INTO ops.reep_links(entity_type, target_provider, target_key, entity_id, reep_id, release_stamp, release_sha256,
                               direction, anchor_tier, anchor_provider, anchor_key, status, status_reason)
                             VALUES ('player', 'transfermarkt', %s, %s, 'r1', 's', repeat('0',64), 'forward', 'tier0a', 'opta', 'k',
                                     'quarantined', 'manual')""", (key, player))
                    self.reader.plan(link=True)
                    facts = x("SELECT birth_date, height_cm, preferred_foot FROM core.players WHERE id=10").fetchone()
                    self.assertEqual((facts, self.links("wikidata")), ((FORMER, 185, None), [(10, "Q259002")]))

    def test_a_previous_season_can_help_an_undated_link_but_cannot_replace_a_date(self):
        self.player(10)
        self.member("935230", year=2022)
        self.assertEqual(self.reader.settle_namesakes()["settled"], [])
        self.db.execute("UPDATE core.players SET birth_date=NULL WHERE id=10")
        self.assertEqual(self.reader.link_players(), 1)

    def test_an_undated_player_must_also_be_old_enough_at_an_unlinked_club(self):
        self.player(10, None, matches=((230, 2023, 1), (240, 2024, 2)))
        self.db.execute("DELETE FROM core.provider_ids WHERE provider_key='418'")
        self.member("777", date(2009, 3, 24), club="931", year=2024)
        self.assertEqual(self.reader.link_players(), 0)
        self.assertEqual(self.links(), [])

    def test_a_known_birth_conflict_cannot_vote_for_a_club_before_quarantine(self):
        x = self.db.execute
        x("INSERT INTO core.provider_clubs(provider, provider_key, name, read_on) VALUES ('transfermarkt','244','Celta',current_date)")
        for player in (10, 11, 12):
            key, name = str(player), f"Player {player}"
            self.player(player, HIS, name, ((230, 2023, 3),), key=key)
            self.member(key, FORMER if player == 12 else HIS, name, club=None)
        x("UPDATE core.provider_players SET provider_club='244', read_on='2023-11-11'")
        self.assertEqual(self.reader.link_clubs(), 0)
        x("UPDATE core.provider_players SET birth_date=%s WHERE provider_key='12'", (HIS,))
        self.assertEqual(self.reader.link_clubs(), 1)

    def test_a_link_to_somebody_else_is_left_for_a_person(self):  # NB-7
        for whose in ("his link", "the member's link"):
            with self.subTest(whose), self.db.transaction(force_rollback=True):
                self.player(10, key="33108" if whose == "his link" else None)
                self.member("935230")
                self.member("33108", FORMER, club=None)
                if whose != "his link":
                    self.player(12, None, "Somebody Else", (), key="935230")
                said = self.reader.settle_namesakes()
                self.assertEqual((said["settled"], [row["player"] for row in said["left"]], self.birth()), ([], [10], FORMER))
                self.assertIn("transfermarkt namesakes left for a person: [10]", self.said)

    def test_a_wikidata_person_whose_honours_were_read_stays(self):  # NB-8
        self.player(10, wikidata="Q118869601")
        self.member("935230")
        self.db.execute("UPDATE core.players SET honours_fetched_at = now()")
        self.reader.settle_namesakes()
        self.assertEqual((self.birth(), self.links("wikidata")), (HIS, [(10, "Q118869601")]))

    def test_a_dry_run_says_what_it_would_write(self):  # NB-9
        self.player(10)
        self.member("935230")
        said = self.reader.settle_namesakes(dry_run=True)
        self.assertEqual(said["settled"], [{"player": 10, "was": "1983-10-13", "is": "2004-03-24", "key": "935230"}])
        self.assertEqual((self.birth(), self.said), (FORMER, []))

    def wikidata(self, birth=FORMER):
        found = {"Q259002": ({"gonzalogarcia"}, birth, 185)}
        return player_facts.save(self.db, player_facts.squad_of(self.db, 1), found)

    def test_wikidata_does_not_give_a_namesakes_date_to_a_player_already_dated(self):  # NB-10
        for known in ("base", "transfermarkt", "a link kept"):
            with self.subTest(known), self.db.transaction(force_rollback=True):
                self.player(10, None if known == "transfermarkt" else HIS, key="935230" if known == "transfermarkt" else None,
                            wikidata="Q259002" if known == "a link kept" else None)
                self.member("935230")
                self.db.execute("UPDATE core.players SET height_cm = 182")
                self.wikidata()
                self.assertEqual(self.db.execute("SELECT birth_date, height_cm FROM core.players").fetchone(), (None if known == "transfermarkt" else HIS, 182))
                self.assertEqual(self.links("wikidata"), [(10, "Q259002")] if known == "a link kept" else [])
                self.assertEqual(self.db.execute("SELECT error_code FROM ops.parse_failures").fetchall(), [("BIRTH_DATE_CONFLICT",)])

    def test_the_base_cannot_mask_a_conflicting_linked_date(self):
        self.player(10, birth=FORMER, key="935230")
        self.member("935230")
        self.db.execute("UPDATE core.players SET height_cm = 182")
        self.wikidata()
        self.wikidata()
        self.assertEqual(self.links("wikidata"), [])
        self.assertEqual(self.db.execute("SELECT height_cm FROM core.players").fetchone(), (182,))
        self.assertEqual(self.db.execute("SELECT error_code FROM ops.parse_failures").fetchall(), [("BIRTH_DATE_CONFLICT",)])

    def test_a_wikidata_date_at_the_new_club_must_fit_the_earlier_lineups(self):
        self.player(10, None, matches=((230, 2023, 1), (240, 2024, 2)))
        found = {"Q259002": ({"gonzalogarcia"}, date(2009, 3, 24), 182)}
        player_facts.save(self.db, player_facts.squad_of(self.db, 2), found)
        self.assertEqual((self.birth(), self.links("wikidata")), (None, []))

    def test_wikidata_still_dates_a_player_and_corrects_a_close_date(self):  # NB-11
        for held in (None, date(2004, 3, 25), date(2003, 1, 30)):
            with self.subTest(held), self.db.transaction(force_rollback=True):
                self.player(10, held)
                self.wikidata(HIS)
                self.assertEqual((self.birth(), self.links("wikidata")), (HIS, [(10, "Q259002")]))


if __name__ == "__main__":
    unittest.main()
