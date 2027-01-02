"""The cups open-matchday brings, on the reads that follow Opta's import and the source's new club names.

Failure modes, written first: docs/audits/2026-12-25/FAILURE_MODES_FROZEN_CUPS.md (the numbers in the names).

Needs VEGA_V2_SOURCES_TEST_DSN on a disposable local base.
"""

import contextlib
from datetime import date, datetime, timedelta, timezone
import io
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

from template_base import fresh  # noqa: E402
from vega.sources import SourceError, open_matchday, open_matchday_history, same_match, snapshot  # noqa: E402
from vega.store import Store  # noqa: E402

DSN = os.environ.get("VEGA_V2_SOURCES_TEST_DSN")
SEASON, NOW = "2026/2027", datetime(2026, 12, 25, 1, tzinfo=timezone.utc)
CUP, LEAGUE = "SCO_CUP_scottish-cup", "NIR_1_premiership"
COMPUTED = ("agg.team_elo", "agg.dated_player_state", "ml_shadow.fixture_schedule_revisions")  # ours, on every match
# (day, home, away, score or None, round)
FIRST = [("2026-11-06", "Bristol Rovers", "Cambridge Utd", (1, 0), "1"), ("2026-11-07", "Accrington", "Wycombe", (0, 2), "1"),
         ("2026-11-07", "Barnet", "Tranmere", (3, 0), "1"), ("2026-11-07", "Boreham Wood", "Wigan", (0, 3), "1"),
         ("2026-11-08", "Oldham", "Sheffield Wed", (2, 1), "1"), ("2026-11-08", "Stafford", "Grimsby", (3, 3), "1")]
SECOND = [("2026-12-05", "Bristol Rovers", "Wycombe", None, "2"), ("2026-12-05", "Barnet", "Wigan", None, "2"), ("2026-12-06", "Oldham", "Grimsby", None, "2")]
PLAYED = [(*g[:3], s, "2") for g, s in zip(SECOND, ((2, 0), (0, 1), (1, 1)))]
NEW_NAMES = {"Cambridge Utd": "Cambridge United", "Accrington": "Accrington Stanley", "Wycombe": "Wycombe Wanderers", "Tranmere": "Tranmere Rovers",
             "Wigan": "Wigan Athletic", "Oldham": "Oldham Athletic", "Sheffield Wed": "Sheffield Wednesday", "Stafford": "Stafford Rangers", "Grimsby": "Grimsby Town"}
# Twelve rounds of six matches of a Welsh league, a week apart.
CLUBS = [f"{a} {b}" for a, b in zip(("Bala", "Barry", "Caernarfon", "Cefn", "Colwyn", "Flint", "Haverfordwest", "Llanelli", "Newtown", "Penybont", "Rhyl", "Trefelin"), ("Town",) * 12)]


def rounds(played):
    out, n = [], len(CLUBS)
    for r in range(played + 2):
        order = [CLUBS[0], *(CLUBS[1:][(i + r) % (n - 1)] for i in range(n - 1))]
        day = str(date(2026, 9, 5) + timedelta(days=7 * r))
        for i in range(n // 2):
            pair = (order[i], order[n - 1 - i]) if (i + r) % 2 else (order[n - 1 - i], order[i])
            out.append((day, *pair, ((i + r) % 4, i % 3) if r < played else None, str(r + 1)))
    return out


WALES = rounds(10)


def renamed(games):
    return [(g[0], NEW_NAMES.get(g[1], g[1]), NEW_NAMES.get(g[2], g[2]), *g[3:]) for g in games]


def files(games):
    row = lambda g: {"date": g[0], "home": g[1], "away": g[2], "ft_home": str(g[3][0]) if g[3] else "", "ft_away": str(g[3][1]) if g[3] else "", "gw": g[4]}  # noqa: E731
    return [row(g) for g in games if g[3]], [row(g) for g in games if not g[3]]


class Names(unittest.TestCase):
    """No base: when two names are alike."""

    def test_02_alike(self):
        for one, other in (("Cambridge Utd", "Cambridge United"), ("Accrington", "Accrington Stanley"), ("1. FC Kaiserslautern", "Kaiserslautern"), ("CD Fátima", "Fatima"),
                           ("SV Waldhof Mannheim 07", "SV Waldhof Mannheim"), ("Sao Joao Ver", "SC São João de Ver"), ("Turriff Utd", "Turriff United FC"), ("Juv. Evora", "Juventude SC Évora"),
                           ("Czechia", "Czech Republic"), ("Ireland", "Republic of Ireland"), ("Aston Villa", "Aston Villa FC"), ("RKVV Zwalu VFC", "RKVV Zwaluw VFC")):
            self.assertTrue(same_match.alike(one, other), (one, other))
        for one, other in (("Barnet", "Wigan"), ("FC United", "Leeds United"), ("Real Madrid", "Real Betis"), ("Sporting CP", "Sporting Gijón"), ("Exeter City", "Bradford City"),
                           ("Club Portugalete", "Club Brugge"), ("AC Milan", "AC Ajaccio"), ("1860", "1904"), ("Al Ain", "Al Hilal"), ("", "Barnet")):
            self.assertFalse(same_match.alike(one, other), (one, other))

    def test_24_initials(self):
        for one, other in (("TEC", "sv Tielse Eendracht Combinatie"), ("HFC", "Koninklijke Haarlemsche FC"), ("Longa", "sv Lichamelijke Ontspanning Na Gedane Arbeid '30"), ("VV DOVO", "Door Ons Vrienden Opgericht"),
                           ("Longa '30", "sv Lichamelijke Ontspanning Na Gedane Arbeid '30"), ("TOGB", "Tot Ons Genoegen Berkel"), ("NEC", "Nijmegen Eendracht Combinatie")):
            self.assertTrue(same_match.initials(one, other) and same_match.initials(other, one), (one, other))
        for one, other in (("AFC '34", "Amsterdamsche FC"), ("TEC", "Tielse Eendracht"), ("TEC", "Tielse Eendracht Combinatie Zuid"), ("TEC", "Eendracht Tielse Combinatie"), ("Ajax", "Alkmaar Jong Ajax Xerxes FC Oss"),
                           ("FC", "Fortuna Cuijk"), ("UD", "Union Douala"), ("Barnet", "Wigan"), ("", "Tielse Eendracht Combinatie"), ("HFC", "Haarlem"), ("HFC Haarlem", "Haarlemsche Football Club")):
            self.assertFalse(same_match.initials(one, other) or same_match.initials(other, one), (one, other))

    def test_02_numbers_count(self):
        self.assertTrue(same_match.holds("1. FC Kaiserslautern", "Kaiserslautern"))
        for other in ("Home 4", "Home 1"):
            self.assertFalse(same_match.holds("Home 3", other), other)


class Finding(unittest.TestCase):
    """The shortlist for a busy matchday must keep every way of recognising a tie."""

    @staticmethod
    def game(home, away, shift=0, ids=(None, None)):
        return {"day": date(2028, 2, 29) + timedelta(days=shift), "score": (1, 0),
                "clubs": [(set(names) if isinstance(names, tuple) else {names}, ident) for names, ident in zip((home, away), ids)]}

    def test_only_rank_related_ties_in_a_full_round(self):
        games = {i: self.game(f"FC {1000 + i}", f"SV {2000 + i}") for i in range(32)}
        stored = {i + 32: self.game(str(1000 + i), str(2000 + i)) for i in games}
        with patch.object(same_match, "_rank", wraps=same_match._rank) as rank:
            self.assertEqual(same_match.find(games, stored), {i: i + 32 for i in games})
        self.assertEqual(rank.call_count, len(games))

    def test_one_side_can_be_enough_even_without_a_word_in_common(self):
        games = {1: self.game("東京", "East"), 2: self.game("North", "South", ids=(None, 0)),
                 3: self.game(("Old", "Łódź"), "West"), 4: self.game("", "Unknown")}
        stored = {5: self.game("東京", "Uno", 1), 6: self.game("Dos", "Tres", -1, ids=(None, 0)),
                  7: self.game("Łódź FC", "Cuatro"), 8: self.game("", "Cinco"),
                  9: self.game("Seis", "Siete", 1), 10: self.game("Ocho", "Nueve", -1)}
        self.assertEqual(same_match.find(games, stored), {1: 5, 2: 6, 3: 7, 4: 8})

    def test_two_clubs_by_their_initials_share_no_word(self):
        files = {1: self.game("TEC", "HFC"), 2: self.game("Sparta", "Quick")}
        base = {3: self.game("sv Tielse Eendracht Combinatie", "Koninklijke Haarlemsche FC"), 4: self.game("Barnet", "Wigan")}
        self.assertEqual(same_match.find(files, base), {1: 3})
        self.assertEqual(same_match.find(base, files), {3: 1})

    def test_weak_names_need_one_unclaimed_choice_on_both_sides(self):
        file = self.game("Czechia", "Bristol Utd")
        base = self.game("Czech Republic", "Bristol United")
        stored = {3: base, 4: self.game("Wales", "Barnet"), 5: self.game("Czech Republic", "Bristol United", 2)}
        self.assertEqual(same_match.find({1: file}, stored), {1: 3})
        self.assertEqual(same_match.find({1: file}, stored, {3}), {})
        self.assertEqual(same_match.find({1: file, 2: file}, stored), {})
        self.assertEqual(same_match.find({1: file, 2: base}, stored), {2: 3})
        stored[6] = self.game("Czech Republic", "Bristol United", -1)
        self.assertEqual(same_match.find({1: file}, stored), {})

    def test_shared_and_opta_only_matches_compete_by_name_then_day(self):
        source = self.game("Accrington", "Wycombe")
        same = self.game("Accrington FC", "Wycombe FC")
        later = self.game("Accrington FC", "Wycombe FC", 1)
        weaker = self.game("Accrington", "Other")
        for shared, lone, expected in ((same, same, {}), (same, later, {1: 2}), (later, same, {1: 3}),
                                       (weaker, later, {1: 3}), (later, weaker, {1: 2})):
            self.assertEqual(same_match.find({1: source}, {2: shared, 3: lone}, shared={2}), expected)
        # A known rival cannot change in the files' own pending fixture.
        pending = {1: dict(source, score=None)}
        self.assertEqual(same_match.find(pending, {2: weaker}, shared={2}), {})
        self.assertEqual(same_match.find(pending, {2: weaker}), {1: 2})

    def test_shortlist_keeps_every_ranked_pair_even_the_runners_up(self):
        labels = ("", "東京", "FC", "FC FC", "123", "123 FC", "Bodø", "Bodo", "ACV", "ACV Assen",
                  ("Other", "HFC"), "Koninklijke HFC", "Zwal", "Zwaluw", "Home 1", "Home 2",
                  "TEC", "sv Tielse Eendracht Combinatie", "Koninklijke Haarlemsche FC")
        # Repeat the label on both sides so an unrelated opponent can't mask a missing hint.
        games = [self.game(label, label) for label in labels]
        games.extend([self.game("ACV", "Czechia", -1), self.game("ACV", "Czech Republic"),
                      self.game((), "Away", ids=(0, None)), self.game("Home", (), 1, ids=(0, None)),
                      self.game("Czechia", "東京", -1), dict(self.game("Czech Republic", "東京"), score=None),
                      dict(self.game("Zwal", "ACV", 1), score=(2, 1)), dict(self.game("Zwaluw", "ACV Assen"), score=(1, 1)),
                      self.game("", "Spare", 1)])
        rows = {i: dict(game, key=i) for i, game in enumerate(games)}
        rank = same_match._rank

        def record(one, other, strangers):
            value = rank(one, other, strangers)
            if value is not None:
                seen.append((one["key"], other["key"], value))
            return value

        for strangers in (None, set(), {"Czech Republic"}):
            expected = [(i, j, value) for i, a in rows.items() for j, b in rows.items()
                        if i != j and abs((a["day"] - b["day"]).days) <= 1 and (value := rank(a, b, strangers)) is not None]
            self.assertEqual({value for _, _, value in expected}, set(range(5)))
            seen = []
            with patch.object(same_match, "_rank", record):
                same_match.find(rows, rows, set(rows), strangers)
            self.assertCountEqual(seen, expected)


@unittest.skipUnless(DSN and psycopg, "requires disposable local sources DB and psycopg")
class Base(unittest.TestCase):
    STATE = "SELECT id, revision, xmin::text FROM core.matches ORDER BY id"
    FOLDER = CUP

    def setUp(self):
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        with self.db.transaction():
            Store(self.db).season(SEASON)

    def one(self, sql, *args):
        found = self.db.execute(sql, args).fetchone()
        return found and found[0]

    def read(self, games, folder=None, declared=None):
        report, (results, fixtures) = [], files(games)
        with self.db.transaction():
            self.db.execute("SET LOCAL ROLE vega_collect")  # the collector's own rights
            open_matchday.save(self.db, folder or self.FOLDER, "Cup", SEASON, results, fixtures, NOW, declared_results=len(results) if declared is None else declared, report=report)
        return report

    def seal(self):
        self.db.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
        self.db.execute("SELECT ops.freeze_identity()")
        self.db.execute("COMMIT")

    def edition(self):
        return self.one("SELECT id FROM core.competition_seasons WHERE cup_key = %s", f"open-matchday:{self.FOLDER}:{SEASON}")

    def club(self, name):
        return self.one("SELECT entity_id FROM core.provider_ids WHERE entity_type = 'team' AND provider = 'open_matchday' AND provider_key = %s", "name:" + name)

    def stored(self, day, home, away, *_):
        return self.one("SELECT entity_id FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'open_matchday' AND provider_key = %s", f"{self.FOLDER}:{SEASON}:{day}|{home}|{away}")

    def shown(self):
        """[(day, home, away, score, round)] the page shows."""
        return sorted((str(d), h, a, (hs, as_) if s == "finished" else None, r) for d, h, a, s, hs, as_, r in self.db.execute(
            "SELECT date, home, away, status, home_score, away_score, gw FROM api.cup_table_rows WHERE competition = %s", (self.FOLDER,)))

    def bind(self, match, key):
        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('match', 'opta', %s, %s)", (key, match))

    def link(self, game, score=None, day=None):
        """Opta recognises the source's match, and writes on it."""
        found = self.stored(*game)
        self.bind(found, f"opta-{found}")
        self.db.execute("""UPDATE core.matches SET source = 'opta', match_date = coalesce(%s, match_date), revision = revision + 1,
                             status = CASE WHEN %s::int IS NULL THEN status ELSE 'finished' END, home_score = coalesce(%s, home_score), away_score = coalesce(%s, away_score) WHERE id = %s""",
                        (day, score and score[0], *(score or (None, None)), found))
        return found

    def beside(self, game, home, away, score=None):
        """Opta adds its own match: `home` and `away` are its clubs, a name of its own or the id of the club it knows."""
        clubs = [c if isinstance(c, int) else self.one("INSERT INTO core.teams(name) VALUES (%s) RETURNING id", c) for c in (home, away)]
        found = self.one("""INSERT INTO core.matches(season_id, competition_season_id, home_team_id, away_team_id, status, home_score, away_score, match_date, source)
                            VALUES (2026, %s, %s, %s, %s, %s, %s, %s, 'opta') RETURNING id""", self.edition(), *clubs, "finished" if score else "not_started", *(score or (None, None)), game[0])
        self.bind(found, f"opta-{found}")
        return found

    def under(self, game):
        """The source's match `game`, stored as its former reads did: its own clubs, its own key."""
        day, home, away, score, _ = game
        clubs = [self.club(c) or self.one("INSERT INTO core.teams(name) VALUES (%s) RETURNING id", c) for c in (home, away)]
        found = self.one("""INSERT INTO core.matches(season_id, competition_season_id, home_team_id, away_team_id, home_team_name, away_team_name, status, home_score, away_score, match_date, source)
                            VALUES (2026, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'open_matchday') RETURNING id""", self.edition(), *clubs, home, away, "finished" if score else "not_started", *(score or (None, None)), day)
        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('match', 'open_matchday', %s, %s)", (f"{self.FOLDER}:{SEASON}:{day}|{home}|{away}", found))
        return found

    def row(self, found):
        return self.db.execute("SELECT match_date::text, status::text, home_score, away_score, source::text FROM core.matches WHERE id = %s", (found,)).fetchone()

    def again(self, games, codes=()):
        state = self.db.execute(self.STATE).fetchall()
        self.assertEqual([code for code, _ in self.read(games)], list(codes))
        self.assertEqual(self.db.execute(self.STATE).fetchall(), state)

    def night(self):
        """What a night of ours writes about every match, by the calculations themselves: its forecast, the strength of its clubs, its players' figures (none), its place in the calendar."""
        from vega import dated_players, forecast, ml_observations, power
        with contextlib.redirect_stdout(io.StringIO()):
            power.refresh_elo(self.db)
            forecast.refresh(self.db, 2026)
            dated_players.start_round()
            dated_players.drain(self.db)
            ml_observations.seed_initial_schedule_observations(self.db)
        return {table: {match for (match,) in self.db.execute(f"SELECT match_id FROM {table}")} for table in COMPUTED}

    def refused(self, code, games):
        state = self.db.execute(self.STATE).fetchall()
        with self.assertRaises(SourceError) as caught:
            self.read(games)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.db.execute(self.STATE).fetchall(), state)


class Reconciliation(Base):
    def test_transliteration_keeps_the_match_and_opponent(self):
        old = ("2026-12-14", "Nordsjaelland", "Aarhus", None, "4")
        self.read([*FIRST, old])
        self.seal()
        owner = self.stored(*old)
        games = [*FIRST, (old[0], "Nordsjælland", *old[2:])]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.stored(*old), owner)
        self.assertEqual(self.shown(), sorted([*FIRST, old]))
        self.again(games)
        # Another opponent is still another match.
        other = ("2026-12-21", "Nordsjælland", "Copenhagen", None, "5")
        self.read([*games, other])
        self.assertIn((other[0], old[1], *other[2:]), self.shown())

    def test_transliteration_across_sources(self):
        game = ("2026-12-14", "Nordsjælland", "Aarhus", None, "4")
        self.read([*FIRST, game])
        old = self.stored(*game)
        opta = self.beside(game, "Nordsjaelland", self.club("Aarhus"))
        self.read([*FIRST, game])
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id=%s", old), opta)
        self.again([*FIRST, game])

    def assert_final_replaces_fixture(self, planned, played):
        self.read([*FIRST, planned])
        self.seal()
        owner = self.stored(*planned)
        expected = (played[0], *planned[1:3], *played[3:])
        for games in ([*FIRST, played, planned], [*FIRST, played]):
            self.assertEqual(self.read(games), [])
            self.assertEqual(self.shown(), sorted([*FIRST, expected]))
            self.assertEqual(self.stored(*planned), owner)
            self.assertEqual(self.stored(*expected), owner)
            self.again(games)

    def test_final_beside_yesterdays_fixture_keeps_the_link(self):
        self.assert_final_replaces_fixture(("2026-12-14", "Chaves", "FC Porto B", None, "14"),
                                           ("2026-12-15", "Chaves", "FC Porto B", (0, 1), "14"))

    def test_a_respelt_final_beside_yesterdays_fixture_keeps_the_link(self):
        self.assert_final_replaces_fixture(("2026-12-14", "Nordsjaelland", "Aarhus", None, "4"),
                                           ("2026-12-15", "Nordsjælland", "Aarhus", (1, 2), "4"))

    def test_a_missing_round_cannot_discard_a_final_or_claim_the_fixture(self):
        planned = ("2026-12-14", "Nordsjaelland", "Aarhus", None, "4")
        self.read([*FIRST, planned])
        self.seal()
        owner = self.stored(*planned)
        for old, new in (("4", None), (None, "4"), (None, None)):
            with self.subTest(old=old, new=new):
                final = ("2026-12-15", "Nordsjælland", "Aarhus", (1, 2), new)
                games = [*FIRST, final, (*planned[:4], old)]
                self.refused("AMBIGUOUS_RESCHEDULE", games)
                self.assertEqual(self.stored(*planned), owner)
        self.assertEqual(self.shown(), sorted([*FIRST, planned]))

    def test_distinct_rounds_are_not_duplicate_scores(self):
        games = [*FIRST, ("2026-12-14", "Bala", "Cefn", (1, 1), "2"),
                 ("2026-12-15", "Bala", "Cefn", (1, 1), "3")]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted(games))
        self.again(games)

    def test_a_shared_opta_match_keeps_its_round_when_compared_with_another_target(self):
        first = ("2026-12-14", "Bala", "Cefn", (1, 1), "2")
        second = ("2026-12-15", "Bala", "Cefn", (1, 1), "3")
        games = [*FIRST, first, second]
        self.read(games)
        self.link(second)
        self.beside(first, "Bala", "Cefn Druids", (1, 1))
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted(games))
        self.again(games)

    def test_an_existing_redirect_follows_a_proven_duplicate(self):
        self.read(FIRST)
        old = self.stored(*FIRST[1])
        self.db.execute("INSERT INTO core.match_redirects(old_match_id, match_id) VALUES (999981, %s)", (old,))
        target = self.beside(FIRST[1], "Accrington Stanley FC", self.club("Wycombe"), (0, 2))
        self.assertEqual(self.read(FIRST), [])
        for former in (old, 999981):
            self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id=%s", former), target)
        self.again(FIRST)

    def test_indistinguishable_targets_do_not_pick_the_lowest_key(self):
        self.read(FIRST)
        old = self.stored(*FIRST[1])
        choices = [self.beside(FIRST[1], "Accrington Stanley FC", self.club("Wycombe"), (0, 2)) for _ in range(2)]
        self.read(FIRST)
        self.assertEqual(self.stored(*FIRST[1]), old)
        self.assertIsNone(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id=%s", old))
        self.assertEqual(self.one("SELECT count(*) FROM core.matches WHERE id=ANY(%s)", choices), 2)
        self.again(FIRST)

    def test_tied_opta_targets_with_and_without_a_source_key_do_not_redirect(self):
        self.read(FIRST)
        old = self.stored(*FIRST[1])
        shared = (FIRST[1][0], "Accrington FC", "Wycombe FC", *FIRST[1][3:])
        self.under(shared)
        choices = [self.link(shared), self.beside(shared, *shared[1:4])]
        self.read(FIRST)
        self.assertEqual(self.stored(*FIRST[1]), old)
        self.assertIsNone(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id=%s", old))
        self.assertEqual(self.one("SELECT count(*) FROM core.matches WHERE id=ANY(%s)", choices), 2)
        self.again(FIRST)

    def test_a_held_row_keeps_its_incoming_redirect(self):
        self.read(FIRST)
        old = self.stored(*FIRST[1])
        self.db.execute("UPDATE core.matches SET attendance=4000 WHERE id=%s", (old,))
        self.db.execute("INSERT INTO core.match_redirects(old_match_id, match_id) VALUES (999981, %s)", (old,))
        self.beside(FIRST[1], "Accrington Stanley FC", self.club("Wycombe"), (0, 2))
        self.assertEqual([code for code, _ in self.read(FIRST)], ["MATCH_HAS_DEPENDENTS"])
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id=999981"), old)
        self.again(FIRST, ["MATCH_HAS_DEPENDENTS"])

    def test_brechin_review_does_not_count_the_shootout_as_a_goal(self):
        game = ("2026-10-03", "Brechin", "Buckie Thistle", (3, 2), "1")
        games = [game, *FIRST]
        self.read(games)
        old = self.stored(*game)
        opta = self.beside(game, "Brechin City", self.club("Buckie Thistle"), (2, 2))
        self.seal()
        self.night()
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id=%s", old), opta)
        self.assertEqual(self.db.execute("""SELECT home_score, away_score, home_penalty_score, away_penalty_score
                                             FROM core.matches WHERE id=%s""", (opta,)).fetchone(), (2, 2, 4, 2))
        self.assertNotIn(old, self.night()["agg.team_elo"])
        self.again(games)

    def test_welsh_abandonment_and_replay_are_separate(self):
        self.FOLDER = "WAL_1_cymru-premier"
        old = ("2026-12-05", "Caernarfon", "Haverfordwest", (1, 2), "17")
        later = ("2026-12-22", "Caernarfon", "Haverfordwest", (0, 0), "17")
        self.read([*WALES, old])
        expected = [g for g in self.shown() if g != old]
        self.assertIn(old, self.shown())
        self.seal()
        self.night()
        games = [*WALES, later]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted([*expected, later]))
        self.again(games)


class Rows(Base):
    """A. The rows of the files."""

    def setUp(self):
        super().setUp()
        self.read([*FIRST, *SECOND])
        self.seal()

    def test_01_a_club_the_source_renamed_is_the_same_club(self):
        clubs, ids = self.one("SELECT count(*) FROM core.teams"), self.db.execute("SELECT id FROM core.matches ORDER BY 1").fetchall()
        third = [("2027-01-09", "Cambridge United", "Arsenal", None, "3"), ("2027-01-10", "Everton", "Wycombe Wanderers", None, "3")]
        games = [*renamed(FIRST), *renamed(PLAYED), *third]
        self.assertEqual(self.read(games), [])
        expected = sorted([*FIRST, *PLAYED, ("2027-01-09", "Cambridge Utd", "Arsenal", None, "3"), ("2027-01-10", "Everton", "Wycombe", None, "3")])
        self.assertEqual(self.shown(), expected)
        self.assertEqual([i for i in self.db.execute("SELECT id FROM core.matches ORDER BY 1").fetchall() if i in ids], ids)
        self.assertEqual(self.one("SELECT count(*) FROM core.teams"), clubs + 2)
        self.again(games)
        # The first round leaves the window; the new names are still told by the second.
        self.assertEqual(self.read(renamed([*PLAYED, *third])), [])
        self.assertEqual(self.shown(), expected)

    def test_same_fixture_after_source_transliterates_a_club(self):
        old = ("2027-01-21", "Nordsjælland", "Bodø", None, "3")
        new = (old[0], "Nordsjaelland", "Bodo", None, "3")
        self.read([*FIRST, *SECOND, old])
        key = self.stored(*old)
        self.read([*FIRST, *SECOND, new])
        self.assertIn(old, self.shown())
        self.assertEqual(self.stored(*old), key)
        self.again([*FIRST, *SECOND, new])

    def test_02_two_clubs_of_one_word_keep_their_matches(self):
        others = [("2026-11-06", "Bristol City", "Cambridge City", (1, 0), "1"), ("2026-11-07", "Sheffield Utd", "Oldham Boro", (2, 1), "1")]
        games = [*FIRST, *SECOND, *others]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted(games))
        self.again(games)

    def test_02_another_match_the_same_day(self):
        """The same names with another score, and a tie whose opponent changes for a club the cup did not have."""
        other = (FIRST[1][0], "Accrington Stanley", "Wycombe Wanderers", (4, 0), "1")
        twice = ("2026-11-07", "Barnet", "Leeds", (1, 1), "1")  # the files have Barnet play twice that day: both are written
        games = [*FIRST, other, twice, SECOND[0], (*SECOND[1][:2], "Leeds", None, "2"), SECOND[2]]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted(games))

    def test_02_a_fixture_moves_and_another_takes_its_day(self):
        """In one league, "Warrington" and "Warrington Rylands"; and a day taken over by another club altogether."""
        later = [("2027-01-16", "Hyde", "Warrington", None, "9"), ("2027-01-16", "Chester", "Leek", None, "9"), ("2027-01-23", "Hyde", "Warrington Rylands", None, "10"), ("2027-01-23", "Telford", "Leek", None, "10")]
        self.read([*FIRST, *SECOND, *later])
        ids = {g[1:3]: self.stored(*g) for g in later}
        swapped = [(later[2][0], *later[0][1:]), (later[3][0], *later[1][1:]), (later[0][0], *later[2][1:]), (later[1][0], *later[3][1:])]
        games = [*FIRST, *SECOND, *swapped]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted(games))
        self.assertEqual({g[1:3]: self.one(
            "SELECT id FROM core.matches WHERE home_team_name = %s AND away_team_name = %s AND status = 'not_started'", *g[1:3]) for g in later}, ids)
        self.again(games)
        # Only one of the two moves: the day it leaves goes to a club the edition has.
        games = [*FIRST, *SECOND, ("2027-02-06", *swapped[0][1:]), swapped[1], ("2027-01-23", "Hyde", "Leek", None, "11"), *swapped[2:]]
        self.read(games)
        self.assertEqual(self.shown(), sorted(games))

    def test_03_one_match_given_twice_by_the_files(self):
        fresh_tie = ("2026-12-01", "Bradford City", "Wimborne", (4, 0), "2")
        twice = [*renamed([FIRST[1]]), fresh_tie, ("2026-12-01", "Bradford City", "Wimborne Town", (4, 0), "2")]
        coming = ("2027-01-09", "Nottingham", "Liverpool", None, "3")
        games = [*FIRST, *SECOND, *twice, coming, ("2027-01-09", "Nottingham Forest", "Liverpool", None, "8")]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *SECOND, fresh_tie, coming]))
        self.again(games)
        # The first day leaves the window: the files are still that whole window.
        self.assertEqual(self.read(games[1:]), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *SECOND, fresh_tie, coming]))

    def test_03_one_match_stored_twice_by_the_source(self):
        """The Dutch cup: each read before this rule stored the source's two spellings as two matches."""
        other = [("2026-11-07", "Accrington Stanley", "Wycombe Wanderers", (0, 2), "1"), ("2026-12-05", "Barnet FC", "Wigan", None, "2")]
        for game in other:
            self.under(game)
        kept, gone = [self.stored(*FIRST[1]), self.stored(*SECOND[1])], [self.stored(*g) for g in other]
        games = [*FIRST, *PLAYED, *other]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *PLAYED]))
        self.assertEqual([self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", i) for i in gone], kept)
        self.again(games)


class Opta(Base):
    """B. Opta's matches."""

    def setUp(self):
        super().setUp()
        self.read([*FIRST, *SECOND])

    def test_05_a_match_opta_holds_is_not_written(self):
        first = self.link(FIRST[0])
        second = self.link(SECOND[0], (2, 0))
        moved = self.link(SECOND[1], (0, 1), "2026-12-06")
        self.seal()
        differ = ["SCORES_DIFFER"] * 2  # 9-9 and 3-0: more goals than Opta's 1-0 and 2-0 (FAILURE_MODES_EXTRA_TIME_DOUBLES.md, 11)
        third = ("2027-01-09", "Barnet", "Arsenal", None, "3")
        games = [(*FIRST[0][:3], (9, 9), "1"), *FIRST[1:], (*SECOND[0][:3], (3, 0), "2"), ("2026-12-06", *PLAYED[1][1:]), PLAYED[2], third]
        self.assertEqual([code for code, _ in self.read(games)], differ)
        self.assertEqual([self.row(i) for i in (first, second, moved)], [("2026-11-06", "finished", 1, 0, "opta"), ("2026-12-05", "finished", 2, 0, "opta"), ("2026-12-06", "finished", 0, 1, "opta")])
        self.assertEqual(self.shown(), sorted([*FIRST, PLAYED[0], ("2026-12-06", *PLAYED[1][1:]), PLAYED[2], third]))
        self.again(games, differ)
        # The source gives the second round another number: Opta's matches follow, and nothing else of them.
        rows, games = [self.row(i) for i in (first, second, moved)], [(*g[:4], "5") if g[4] == "2" else g for g in games]
        self.assertEqual([code for code, _ in self.read(games)], differ)
        self.assertEqual({g[4] for g in self.shown() if g[0] in ("2026-12-05", "2026-12-06")}, {"5"})
        self.assertEqual([self.row(i) for i in (first, second, moved)], rows)
        self.again(games, differ)

    def test_an_opta_match_keeps_the_place_of_an_earlier_result_free(self):
        self.link(FIRST[1])
        self.seal()
        # The file no longer starts with Bristol Rovers, but that result still holds place zero.
        games = FIRST[1:] + PLAYED
        self.assertEqual(self.read(games), [])
        rows = self.db.execute(
            "SELECT position, home FROM api.cup_table_rows WHERE competition=%s ORDER BY position",
            (self.FOLDER,),
        ).fetchall()
        self.assertEqual(rows, [(i, g[1]) for i, g in enumerate(FIRST + PLAYED)])
        self.assertEqual(self.shown(), sorted(FIRST + PLAYED))
        self.again(games)

    def test_06_a_match_opta_added_is_the_file_s_row(self):
        tie = ("2026-12-12", "Bristol Rovers", "Arsenal", (1, 2), "3")
        other = ("2027-01-09", "Leeds", "Everton", None, "3")
        mine = self.beside(tie, self.club("Bristol Rovers"), "Arsenal Football Club", (1, 1))
        coming = self.beside(other, "Leeds United FC", "Everton FC 1878")
        self.seal()
        games = [*FIRST, *PLAYED, tie, other]
        self.assertEqual([code for code, _ in self.read(games)], ["SCORES_DIFFER"])
        self.assertEqual(self.shown(), sorted([*FIRST, *PLAYED, (*tie[:3], (1, 1), "3"), other]))  # its names and round, Opta's score
        self.assertEqual((self.row(mine), self.row(coming)), (("2026-12-12", "finished", 1, 1, "opta"), ("2027-01-09", "not_started", None, None, "opta")))
        self.again(games, ["SCORES_DIFFER"])

    def test_07_three_names_for_one_club(self):
        """Deportivo: the source writes it two ways, Opta a third. What the first read decides, the next one repeats."""
        self.beside(FIRST[4], "Oldham Athletic AFC", "The Wednesday", (2, 1))
        self.db.execute("UPDATE core.matches SET home_team_id = %s WHERE source = 'opta'", (self.club("Oldham"),))
        games = [*FIRST, *PLAYED, (*FIRST[4][:2], "Sheff W", (2, 1), "4"), ("2026-12-12", "Sheff W", "Arsenal", (0, 1), "3"), ("2026-12-12", "Sheffield Wed", "Arsenal", (0, 1), "3")]
        self.assertEqual(self.read(games), [])
        shown = self.shown()
        self.assertEqual(len(shown), len(FIRST) + len(PLAYED) + 1)
        self.again(games)
        self.assertEqual(self.shown(), shown)

    def test_07_the_row_under_the_match_s_own_key_first(self):
        """Mierlo-Hout: the files give a match of Opta's twice, first under the name the base held beside it."""
        self.link(FIRST[1])
        other = (FIRST[1][0], "Accrington Stanley", "Wycombe Wanderers", (0, 2), "1")
        self.under(other)
        games = [FIRST[0], other, *FIRST[2:], FIRST[1], *SECOND]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *SECOND]))
        self.again(games)

    def test_07_the_files_say_it_is_played(self):
        """Portugalete - Deportivo: not played when it was stored, played in the files read now, as Opta already has it."""
        self.link(SECOND[0], (2, 0))
        other = self.under(("2026-12-05", "Bristol Rovers", "Wanderers of High Wycombe", None, "2"))
        games = [*FIRST, PLAYED[0], ("2026-12-05", "Bristol Rovers", "Wanderers of High Wycombe", (2, 0), "2"), *PLAYED[1:]]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *PLAYED]))
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", other), self.stored(*SECOND[0]))
        self.again(games)

    def test_07_two_of_the_source_and_one_of_opta(self):
        """Both addresses lead to the match that stays."""
        own = [self.stored(*FIRST[1]), self.under((FIRST[1][0], "Accrington Stanley", "Wycombe Wanderers", (0, 2), "1"))]
        opta = self.beside(FIRST[1], self.club("Accrington"), "Wycombe Wanderers FC", (0, 2))
        self.assertEqual(self.read([*FIRST, *SECOND]), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *SECOND]))
        self.assertEqual([self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", i) for i in own], [opta, opta])

    def test_07_a_night_of_our_calculations_holds_nothing(self):
        """The night of 26 December: 219 matches to take out, none went. Each was held by what our calculations had written about it, as they do about every match."""
        own, coming = self.stored(*FIRST[1]), self.stored(*SECOND[0])
        kept = [self.beside(FIRST[1], "Accrington Stanley FC", "Wycombe Wanderers Football", (0, 2)), self.beside(SECOND[0], self.club("Bristol Rovers"), "Wycombe Wanderers FC", (2, 0))]
        self.seal()
        elo, players, calendar = self.night().values()
        self.assertEqual((own in elo, own in players, coming in calendar), (True, True, True))
        games = [*FIRST, *PLAYED]
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted(games))
        self.assertEqual([self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", i) for i in (own, coming)], kept)
        # Only the two Opta rows remain, with the frozen identities intact.
        self.assertEqual([self.one("SELECT count(*) FROM core.matches WHERE id = %s", i) for i in (own, coming, *kept)], [0, 0, 1, 1])
        from vega.panna.identity_guard import check_snapshot
        with self.db.transaction():
            self.db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            self.assertTrue(check_snapshot(self.db)["ok"])
        from vega.worker import elo_due
        self.assertTrue(elo_due(self.db))  # the strengths are worked out again without it
        elo, players, _ = self.night().values()
        self.assertFalse({own, coming} & (elo | players))
        self.assertFalse(elo_due(self.db))
        self.again(games)

    def accrington(self):
        own = self.stored(*FIRST[1])
        opta = self.beside(FIRST[1], "Accrington Stanley FC", "Wycombe Wanderers Football", (0, 2))
        return own, opta

    def test_07_a_cup_whose_strengths_another_source_gives(self):
        """The DFB-Pokal: no strength is worked out from its rows, its six matches stayed all the same."""
        self.FOLDER = "GER_CUP_dfb-pokal"
        self.read([*FIRST, *SECOND])
        own, _ = self.accrington()
        self.seal()
        elo, players, _ = self.night().values()
        self.assertEqual((own in elo, own in players), (False, True))
        self.assertEqual(self.read([*FIRST, *SECOND]), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *SECOND]))

    def report(self, match, key="4700001", score=(0, 2)):
        """The reader linked the provider's game to this row, and read its report."""
        self.db.execute("""INSERT INTO ops.provider_games(game_key, competition_code, season_year, played_on, home_club, away_club, home_score, away_score, minutes, shoot_out, match_id)
                           VALUES (%s, 'SFA', 2026, '2026-11-07', '11', '12', %s, %s, 90, false, %s)""", (key, *score, match))
        self.db.execute("""INSERT INTO ops.match_reports(match_id, season_id, game_key, home_score, away_score, minutes, shoot_out, applied_at)
                           VALUES (%s, 2026, %s, %s, %s, 90, false, now())""", (match, key, *score))
        for n, minute in enumerate((12, 70)):
            self.db.execute("INSERT INTO ops.match_report_actions(season_id, match_id, n, kind, home, minute, added) VALUES (2026, %s, %s, 'goal', false, %s, 0)", (match, n, minute))

    def reported(self):
        return [self.db.execute(q).fetchall() for q in ("SELECT game_key, match_id FROM ops.provider_games ORDER BY 1", "SELECT match_id, game_key, applied_at IS NULL FROM ops.match_reports ORDER BY 1",
                                                        "SELECT match_id, count(*) FROM ops.match_report_actions GROUP BY 1 ORDER BY 1")]

    def test_20_a_match_report_follows(self):
        """KNVB Beker, 27 December: six ties stayed twice, the provider's game linked to the source's row."""
        own, opta = self.accrington()
        self.report(own)
        self.assertEqual(self.read([*FIRST, *SECOND]), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *SECOND]))
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", own), opta)
        self.assertEqual(self.reported(), [[("4700001", opta)], [(opta, "4700001", True)], [(opta, 2)]])
        self.again([*FIRST, *SECOND])

    def test_20_the_match_that_stays_has_its_own(self):
        own, opta = self.accrington()
        self.report(own)
        self.report(opta, "4700002")
        self.assertEqual(self.read([*FIRST, *SECOND]), [])
        self.assertEqual(self.reported(), [[("4700001", None), ("4700002", opta)], [(opta, "4700002", False)], [(opta, 2)]])

    def test_report_and_its_game_beat_a_link_without_a_report(self):
        own, opta = self.accrington()
        self.report(own)
        self.db.execute("""INSERT INTO ops.provider_games(game_key, competition_code, season_year, played_on, home_club,
                          away_club, home_score, away_score, minutes, shoot_out, match_id)
                          VALUES ('4700002', 'SFA', 2026, '2026-11-07', '11', '12', 0, 2, 90, false, %s)""", (opta,))
        self.assertEqual(self.read([*FIRST, *SECOND]), [])
        expected = [[("4700001", opta), ("4700002", None)], [(opta, "4700001", True)], [(opta, 2)]]
        self.assertEqual(self.reported(), expected)
        self.again([*FIRST, *SECOND])
        self.assertEqual(self.reported(), expected)

    def test_repair_a_report_orphaned_by_an_earlier_redirect(self):
        from vega import match_reports
        own, opta = self.accrington()
        self.report(own)
        self.assertEqual(self.read([*FIRST, *SECOND]), [])
        self.db.execute("UPDATE ops.provider_games SET match_id = NULL WHERE game_key = '4700001'")
        for _ in range(2):
            match_reports.follow(self.db)
            self.assertEqual(self.reported(), [[("4700001", opta)], [(opta, "4700001", True)], [(opta, 2)]])

    def test_21_a_report_holds_a_match_withdrawn_alone(self):
        coming = self.stored(*SECOND[0])
        self.report(coming)
        self.assertEqual([code for code, _ in self.read([*FIRST, *SECOND[1:]])], ["MATCH_HAS_DEPENDENTS"])
        self.assertIsNotNone(self.one("SELECT 1 FROM core.matches WHERE id = %s", coming))

    def test_19_a_game_is_linked_to_the_match_opta_has(self):
        """By the reader's own code: the source's club is the one it knows."""
        from vega import match_reports
        own, opta = self.accrington()
        self.db.execute("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id)
                           SELECT 'competition', 'opta', 'Scottish_Cup', competition_id FROM core.competition_seasons WHERE id = %s""", (self.edition(),))
        for side, club in (("home", "11"), ("away", "12")):
            for match, key in ((own, club), (opta, "9" + club)):
                self.db.execute(f"INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) SELECT 'team', 'transfermarkt', %s, {side}_team_id FROM core.matches WHERE id = %s", (key, match))
        games = [match_reports.Game("4700001", date(2026, 11, 7), "11", "12", 0, 2, 90, False, None, "SFA")]
        match_reports.write_games(self.db, "SFA", 2026, games, NOW, 2026)
        self.assertNotIn(("4700001", own), self.reported()[0])
        self.db.execute("DELETE FROM core.provider_ids WHERE entity_type = 'team' AND provider = 'transfermarkt'")
        for side, club in (("home", "11"), ("away", "12")):
            self.db.execute(f"INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) SELECT 'team', 'transfermarkt', %s, {side}_team_id FROM core.matches WHERE id = %s", (club, opta))
        match_reports.write_games(self.db, "SFA", 2026, games, NOW, 2026)
        self.assertEqual(self.reported()[0], [("4700001", opta)])

    def test_22_the_names_are_still_known_when_the_source_s_rows_are_gone(self):
        """The files give each match under two names, and only Opta's rows are left to say that they are one club."""
        ours = [("2026-11-09", "Groene Ster", "Amsterdam", (0, 4), "1"), ("2026-12-01", "Amsterdam", "G.A. Eagles", (0, 5), "2")]
        again = [("2026-11-09", "RKSV Groene Ster", "Koninklijke Amsterdam", (0, 4), "1"), ("2026-12-01", "Koninklijke Amsterdam", "Go Ahead Eagles", (0, 5), "2")]
        self.read([*FIRST, *SECOND, *ours])
        club = "Amsterdamsche FC"
        self.beside(("2026-11-09",), "RKSV Groene Ster Heerlerheide", club, (0, 4))
        self.beside(("2026-12-01",), self.one("SELECT id FROM core.teams WHERE name = %s", club), "Deventer Eagles", (0, 5))
        games = [*FIRST, *SECOND, *ours, *again]
        for _ in range(3):
            self.assertEqual(self.read(games), [])
            self.assertEqual(self.shown(), sorted([*FIRST, *SECOND, *ours]))
        self.again(games)

    def test_24_two_names_without_a_word_in_common(self):
        """Longa - HFC, in full at Opta; the other's score is the one after 90 minutes."""
        games = [*FIRST, *SECOND, ("2026-11-09", "Longa", "HFC", (0, 4), "1"), ("2026-11-09", "Barry", "TEC", (1, 0), "1")]
        self.read(games)
        own = self.stored("2026-11-09", "Longa", "HFC")
        opta = self.beside(("2026-11-09",), "sv Lichamelijke Ontspanning Na Gedane Arbeid '30", "Koninklijke Haarlemsche FC", (0, 4))
        self.assertEqual(self.read(games), [])
        self.assertEqual(self.shown(), sorted(games))
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", own), opta)
        self.again(games)

    def test_initials_alone_do_not_join_matches_on_adjacent_days(self):
        game = ("2026-11-09", "NEC", "TEC", (0, 4), "1")
        games = [*FIRST, *SECOND, game]
        self.read(games)
        old = self.stored(*game)
        new = self.beside(("2026-11-10",), "Northern East Club", "Town East College", game[3])
        for _ in range(2):
            self.read(games)
            self.assertEqual(self.one("SELECT count(*) FROM core.matches WHERE id = ANY(%s)", [old, new]), 2)
            self.assertIsNone(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", old))

    def test_25_a_note_about_the_row_that_leaves(self):
        """PitchAPI has the same two clubs within a day: the row is noted (identity.duplicates), and the note is about that row alone."""
        own, opta = self.accrington()
        self.db.execute("INSERT INTO ops.data_warnings(match_id, kind, detail) VALUES (%s, 'duplicate_match', 'm_1')", (own,))
        self.assertEqual(self.read([*FIRST, *SECOND]), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *SECOND]))
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", own), opta)
        self.assertIsNone(self.one("SELECT 1 FROM ops.data_warnings WHERE match_id = %s", own))
        self.again([*FIRST, *SECOND])

    def test_26_a_match_whose_day_had_moved(self):
        """Its other day is a key of the row that leaves, recorded by the source's own reads (fixture_identity)."""
        own, opta = self.accrington()
        moved = f"{self.FOLDER}:{SEASON}:2026-11-21|{FIRST[1][1]}|{FIRST[1][2]}"
        self.db.execute("INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule) VALUES ('match', 'open_matchday', %s, %s, 'fixture_reschedule')", (moved, own))
        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match', 'open_matchday', %s, %s, false)", (moved, own))
        self.assertEqual(self.read([*FIRST, *SECOND]), [])
        self.assertEqual(self.shown(), sorted([*FIRST, *SECOND]))
        self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", own), opta)
        self.assertEqual(self.db.execute("SELECT entity_id FROM ops.provider_links WHERE provider_key = %s UNION ALL SELECT entity_id FROM core.provider_ids WHERE provider_key = %s", (moved, moved)).fetchall(), [])
        self.again([*FIRST, *SECOND])

    def test_26_a_manual_link_still_holds_a_copy_that_would_be_redirected(self):
        own, _ = self.accrington()
        self.db.execute("""INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule)
                           VALUES ('match', 'open_matchday', 'reviewed', %s, 'manual')""", (own,))
        report = self.read([*FIRST, *SECOND])
        self.assertIn("MATCH_HAS_DEPENDENTS", [code for code, _ in report])
        self.assertEqual(self.one("SELECT entity_id FROM ops.provider_links WHERE provider_key='reviewed'"), own)
        self.assertEqual(self.one("SELECT id FROM core.matches WHERE id=%s", own), own)
        self.assertIsNone(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id=%s", own))

    def test_23_the_log_says_what_holds_a_row(self):
        own, _ = self.accrington()
        self.db.execute("UPDATE core.matches SET attendance = 4000 WHERE id = %s", (own,))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            open_matchday.run(self.db, None, "europe", NOW, prepared=({"season": "2627"}, [({"league": "Cup"}, CUP, files([*FIRST, *SECOND]))], None))
        self.assertIn(f"source=open_matchday scope=europe folder={CUP} outcome=left MATCH_HAS_DEPENDENTS=1 held_by=core.matches.attendance", out.getvalue())
        self.assertEqual(self.row(own), ("2026-11-07", "finished", 0, 2, "open_matchday"))
        self.assertIsNone(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", own))
        self.again([*FIRST, *SECOND], ["MATCH_HAS_DEPENDENTS"])

    def test_08_two_scores_stay(self):
        own = self.stored(*FIRST[5])
        opta = self.beside(FIRST[5], "Stafford Rangers FC", self.club("Grimsby"), (2, 2))
        self.read([*FIRST, *SECOND])
        self.assertEqual((self.row(own)[2:4], self.row(opta)[2:4]), ((3, 3), (2, 2)))
        self.again([*FIRST, *SECOND], ["SCORES_DIFFER"])

    def test_08_a_result_opta_has_not_yet_stays(self):
        own = self.stored(*FIRST[5])
        self.beside(FIRST[5], "Stafford Rangers FC", self.club("Grimsby"))
        self.read([*FIRST, *SECOND])
        self.assertEqual(self.row(own)[1:4], ("finished", 3, 3))


class ExtraTime(Base):
    """Opta's score after 90 minutes, the source's final one: docs/audits/2026-12-25/FAILURE_MODES_EXTRA_TIME_DOUBLES.md."""

    TIE = FIRST[5]  # Stafford - Grimsby, 3-3 for the source

    def setUp(self):
        super().setUp()
        self.read([*FIRST, *SECOND])
        self.own = self.stored(*self.TIE)
        self.opta = self.beside(self.TIE, "Stafford Rangers FC", self.club("Grimsby"), (2, 2))
        self.seal()

    def review(self, at_90=(2, 2), score=(3, 3), shoot_out=(4, 5), tie=None):
        key = f"{self.FOLDER}:{SEASON}:{'|'.join((tie or self.TIE)[:3])}"
        return patch.dict(open_matchday_history.FINALS, {key: {"at_90": list(at_90), "after_extra_time": list(score), "shoot_out": shoot_out and list(shoot_out)}})

    def scores(self, found=None):
        return self.db.execute("""SELECT home_score, away_score, home_score_90, away_score_90, home_score_et, away_score_et, home_penalty_score, away_penalty_score
                                  FROM core.matches WHERE id = %s""", (found or self.opta,)).fetchone()

    def test_01_neither_club_is_known(self):
        grimsby = self.one("INSERT INTO core.teams(name) VALUES ('Grimsby Town FC') RETURNING id")
        self.db.execute("UPDATE core.matches SET away_team_id = %s WHERE id = %s", (grimsby, self.opta))
        for score, twice in (((2, 2), 0), ((3, 1), 1), ((4, 4), 1)):  # level and fewer goals: one tie. Decided, or more goals: two
            with self.subTest(score=score), self.db.transaction(force_rollback=True):
                self.db.execute("UPDATE core.matches SET home_score = %s, away_score = %s WHERE id = %s", (*score, self.opta))
                with self.review():
                    self.read([*FIRST, *SECOND])
                self.db.execute("RESET ROLE")
                self.assertEqual(len(self.shown()), 9 + twice)

    def test_01_two_decided_scores_are_not_one_tie(self):
        tie = ("2026-12-12", "Leeds", "Everton", (3, 1), "3")
        self.beside(tie, "Leeds United FC", "Everton FC 1878", (0, 2))
        with self.review():
            self.read([*FIRST, *PLAYED, tie])
        self.assertIn(tie, self.shown())

    def test_02_a_shoot_out_is_not_a_goal(self):
        """Brechin - Buckie Thistle: 3-2 in the source."""
        with self.db.transaction():
            self.db.execute("UPDATE core.matches SET away_score = 2 WHERE id = %s", (self.own,))
        games = [*FIRST[:5], (*self.TIE[:3], (3, 2), "1"), *SECOND]
        with self.review(score=(2, 2), shoot_out=(4, 2)):
            self.assertEqual(self.read(games), [])
            self.assertEqual(self.scores(), (2, 2, 2, 2, 2, 2, 4, 2))
            self.assertEqual(self.shown(), sorted([*FIRST[:5], (*self.TIE[:3], (2, 2), "1"), *SECOND]))
            self.again(games)

    def test_02_without_a_shoot_out(self):
        with self.review(score=(3, 2), shoot_out=None):
            self.read([*FIRST, *SECOND])
            self.assertEqual(self.scores(), (3, 2, 2, 2, 3, 2, None, None))

    def test_03_the_files_no_longer_have_it(self):
        # The source's match left the window before this read; then the whole round does.
        with self.review():
            games = [g for g in (*FIRST, *PLAYED) if g[0] > FIRST[0][0]]
            self.read(games)
            self.assertEqual(self.scores()[:2], (3, 3))
            self.assertEqual(self.read(PLAYED), [])
            self.assertEqual((self.scores()[:2], len(self.shown())), ((3, 3), 9))
            self.again(PLAYED)

    def test_04_opta_s_import_puts_its_score_back(self):
        # The second review has no matching Opta row. It cannot change that match.
        with self.review(), self.review(tie=FIRST[0], at_90=(0, 0), score=(9, 9)):
            self.assertEqual(self.read([*FIRST, *SECOND]), [])
            self.assertEqual(self.shown(), sorted([*FIRST, *SECOND]))
            self.assertEqual(self.scores(), (3, 3, 2, 2, 3, 3, 4, 5))
            self.assertEqual(self.one("SELECT match_id FROM core.match_redirects WHERE old_match_id = %s", self.own), self.opta)
            self.again([*FIRST, *SECOND])
            self.assertEqual(self.row(self.stored(*FIRST[0]))[2:4], (1, 0))
            for games in ([*FIRST, *PLAYED], PLAYED):  # with the tie in the files, then without it
                self.db.execute("""UPDATE core.matches SET home_score = 2, away_score = 2, home_score_90 = NULL, away_score_90 = NULL, home_score_et = NULL, away_score_et = NULL,
                                     home_penalty_score = NULL, away_penalty_score = NULL, revision = revision + 1 WHERE id = %s""", (self.opta,))
                self.read(games)
                self.assertEqual(self.scores(), (3, 3, 2, 2, 3, 3, 4, 5))

    def test_05_opta_corrects_its_score(self):
        self.db.execute("UPDATE core.matches SET home_score = 1 WHERE id = %s", (self.opta,))
        with self.review():
            self.assertEqual([code for code, _ in self.read([*FIRST, *SECOND])], ["SCORES_DIFFER"])
            self.assertEqual((self.scores()[:4], self.row(self.own)[2:4]), ((1, 2, None, None), (3, 3)))

    def test_06_nobody_has_reviewed_it(self):
        report = self.read([*FIRST, *SECOND])
        self.assertEqual([code for code, _ in report], ["SCORES_DIFFER"])
        self.assertIn("3-3", report[0][1])
        self.assertIn("2-2", report[0][1])
        self.assertEqual((self.scores()[:4], self.row(self.own)[2:4]), ((2, 2, None, None), (3, 3)))
        self.again([*FIRST, *SECOND], ["SCORES_DIFFER"])

    def test_08_the_initials_of_a_club(self):
        tie, other = ("2026-12-01", "TOGB", "Katwijk", (3, 2), "2"), ("2026-12-01", "Quick Boys", "AFC", (1, 6), "2")
        self.read([*FIRST, *SECOND, tie, other], declared=8)
        for game, home, away in ((tie, "Tot Ons Genoegen Berkel", "vv Katwijk Elf"), (other, "RKSV Groene Quick", "Amsterdamsche FC")):
            self.beside(game, home, away, game[3])
        with self.review():
            self.assertEqual(self.read([*FIRST, *SECOND, tie, other]), [])
            self.assertEqual(self.shown(), sorted([*FIRST, *SECOND, tie, other]))
            self.again([*FIRST, *SECOND, tie, other])

    def alone(self, score=(2, 2)):
        """Opta took the source's row: one match under both keys, with the score after 90 minutes."""
        for match in (self.opta, self.own):
            self.db.execute("DELETE FROM core.provider_ids WHERE entity_type = 'match' AND provider = 'opta' AND entity_id = %s", (match,))
        self.db.execute("DELETE FROM core.matches WHERE id = %s", (self.opta,))
        self.link(self.TIE, score)
        self.seal()

    def test_09_on_another_day_in_the_files(self):
        self.alone()
        moved = (str(date.fromisoformat(self.TIE[0]) + timedelta(days=1)), *self.TIE[1:])
        games = [*FIRST[:5], moved, *SECOND]
        with self.review(tie=moved):
            self.assertEqual(self.read(games), [])
            self.assertEqual(self.scores(self.own), (3, 3, 2, 2, 3, 3, 4, 5))
            self.again(games)

    def test_09_the_files_no_longer_have_it(self):
        self.alone()
        with self.review():
            for games in ([g for g in (*FIRST, *PLAYED) if g[0] > FIRST[0][0]], PLAYED):
                self.assertEqual(self.read(games), [])
                self.assertEqual(self.scores(self.own), (3, 3, 2, 2, 3, 3, 4, 5))
            self.again(PLAYED)

    def test_09_opta_had_it_first(self):
        tie = ("2026-12-12", "Stafford", "Everton", (2, 2), "3")
        found = self.beside(tie, self.club("Stafford"), "Everton FC", (1, 1))
        with self.review(at_90=(1, 1), score=(2, 2), shoot_out=(4, 3), tie=tie), self.review():
            self.assertEqual(self.read([*FIRST, *PLAYED, tie]), [])
            self.assertEqual(self.scores(found), (2, 2, 1, 1, 2, 2, 4, 3))
            self.again([*FIRST, *PLAYED, tie])

    def test_10_opta_writes_again(self):
        self.alone()
        with self.review():
            self.assertEqual(self.read([*FIRST, *SECOND]), [])
            self.assertEqual(self.scores(self.own), (3, 3, 2, 2, 3, 3, 4, 5))
            self.assertEqual(self.shown(), sorted([*FIRST, *SECOND]))
            self.again([*FIRST, *SECOND])
            for score, shown, codes in (((2, 2), (3, 3), []), ((2, 1), (2, 1), ["SCORES_DIFFER"])):  # its score put back, then corrected
                self.db.execute("""UPDATE core.matches SET home_score = %s, away_score = %s, home_score_90 = NULL, away_score_90 = NULL, home_score_et = NULL, away_score_et = NULL,
                                     home_penalty_score = NULL, away_penalty_score = NULL, revision = revision + 1 WHERE id = %s""", (*score, self.own))
                self.assertEqual([code for code, _ in self.read([*FIRST, *SECOND])], codes)
                self.assertEqual(self.scores(self.own)[:2], shown)

    def test_11_nobody_has_reviewed_it(self):
        self.alone()
        for score, codes in (((2, 2), ["SCORES_DIFFER"]), ((3, 2), ["SCORES_DIFFER"]), ((3, 3), []), ((4, 4), []), ((4, 2), [])):
            with self.subTest(score=score):
                self.db.execute("UPDATE core.matches SET home_score = %s, away_score = %s, revision = revision + 1 WHERE id = %s", (*score, self.own))
                report = self.read([*FIRST, *SECOND])
                self.assertEqual([code for code, _ in report], codes)
                self.assertEqual(self.scores(self.own)[:4], (*score, None, None))
                if codes:
                    self.assertIn("3-3", report[0][1])
                    self.assertIn("-".join(map(str, score)), report[0][1])

    def test_11_the_goal_more_is_the_shoot_out(self):
        self.alone()
        games = [*FIRST[:5], (*self.TIE[:3], (3, 2), "1"), *SECOND]
        for shoot_out, codes in (((4, 2), []), ((2, 4), ["SCORES_DIFFER"]), ((None, None), ["SCORES_DIFFER"])):
            with self.subTest(shoot_out=shoot_out):
                self.db.execute("UPDATE core.matches SET home_penalty_score = %s, away_penalty_score = %s, revision = revision + 1 WHERE id = %s", (*shoot_out, self.own))
                self.assertEqual([code for code, _ in self.read(games)], codes)
                self.assertEqual(self.scores(self.own)[:2], (2, 2))

    def test_the_twenty_three_reviewed(self):
        reviewed = {id(v): v for v in open_matchday_history.FINALS.values()}.values()
        self.assertEqual(len(reviewed), 23)
        second_leg = open_matchday_history.FINALS["ESP_CUP_copa-del-rey:2026/2027:2026-10-11|Atlético Unión Güímar|Sporting Hortaleza"]
        for final in reviewed:
            self.assertTrue(final["evidence"], final)
            self.assertEqual(final["at_90"][0] == final["at_90"][1], final is not second_leg, final)  # extra time follows a level score
            self.assertNotEqual(final["at_90"] if final["shoot_out"] is None else None, final["after_extra_time"], final)
            self.assertTrue(all(a >= b for a, b in zip(final["after_extra_time"], final["at_90"])), final)
            self.assertEqual(final["shoot_out"] is not None, final["after_extra_time"][0] == final["after_extra_time"][1] and final is not second_leg, final)


class Withdrawn(Base):
    """C. The results a source withdraws, in a league Opta does not bring: only a reviewed one is let go, or kept."""

    FOLDER = LEAGUE
    GONE = WALES[33]  # a result of the sixth round

    def setUp(self):
        super().setUp()
        self.read(WALES)
        self.seal()
        self.match_id = self.stored(*self.GONE)
        self.key = f"{self.FOLDER}:{SEASON}:{'|'.join(self.GONE[:3])}"

    def without(self, *games):
        return [g for g in WALES if g not in games]

    def test_09_a_result_withdrawn_is_refused_until_it_is_reviewed(self):
        later = str(date.fromisoformat(self.GONE[0]) + timedelta(days=17))
        self.refused("SNAPSHOT_DROPS_RESULT", self.without(self.GONE))
        for score in (None, (0, 0)):
            self.refused("SNAPSHOT_DROPS_RESULT", [*self.without(self.GONE), (later, *self.GONE[1:3], score, self.GONE[4])])

    def test_10_after_a_night_of_our_calculations(self):
        """Caernarfon - Haverfordwest was still shown on 26 December: they held it too."""
        games = [*self.without(self.GONE), (str(date.fromisoformat(self.GONE[0]) + timedelta(days=17)), *self.GONE[1:3], (0, 0), self.GONE[4])]
        elo, players, _ = self.night().values()
        self.assertEqual((self.match_id in elo, self.match_id in players), (True, True))
        with patch.dict(snapshot.RETRACTIONS, {("open_matchday", self.key): "test: reviewed"}):
            self.assertEqual(self.read(games), [])
            self.assertEqual(self.shown(), sorted(games))
            self.again(games)
            self.refused("SNAPSHOT_DROPS_RESULT", [g for g in games if g != WALES[40]])  # that match alone

    def test_10_and_the_window_slides(self):
        games = [*(g for g in self.without(self.GONE) if g[0] > WALES[5][0]), (str(date.fromisoformat(self.GONE[0]) + timedelta(days=17)), *self.GONE[1:3], (0, 0), self.GONE[4])]
        self.refused("SNAPSHOT_DROPS_RESULT", games)
        with patch.dict(snapshot.RETRACTIONS, {("open_matchday", self.key): "test: reviewed"}):
            self.assertEqual(self.read(games), [])
            self.assertEqual(self.shown(), sorted([*WALES[:6], *games]))
            self.again(games)

    def test_11_a_result_the_source_forgot(self):
        """Cleethorpes - Quorn: attested, it stays; the rest is written."""
        coming = next(g for g in WALES if not g[3])
        games = [(*g[:3], (5, 0), g[4]) if g == coming else g for g in self.without(self.GONE)]
        with patch.dict(open_matchday_history.RESULTS, {self.key: {"provider_key": self.key, "score": list(self.GONE[3]), "round": self.GONE[4]}}):
            self.assertEqual(self.read(games), [])
            self.assertEqual(self.shown(), sorted((*g[:3], (5, 0), g[4]) if g == coming else g for g in WALES))
            self.again(games)
            self.refused("SNAPSHOT_DROPS_RESULT", [])

    def test_12_a_file_that_is_not_the_edition_is_refused(self):
        self.refused("SNAPSHOT_DROPS_RESULT", [])
        self.refused("SNAPSHOT_DROPS_RESULT", [g for g in WALES if not g[3]])
        self.refused("SNAPSHOT_DROPS_RESULT", [g for g in WALES if not g[3] or g[0] < "2026-10-01"])
        self.refused("SNAPSHOT_DROPS_RESULT", [(str(date.fromisoformat(g[0]) + timedelta(days=364)), g[1], g[2], None, g[4]) for g in WALES])

    def test_13_a_result_given_as_unplayed_is_refused(self):
        self.refused("RESULT_DOWNGRADED", [(*g[:3], None, g[4]) if g == self.GONE else g for g in WALES])

    def test_14_a_match_of_another_source_is_refused(self):
        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('match', 'pitchapi', 'm_wales', %s)", (self.match_id,))
        self.refused("SHARED_MATCH", [(*g[:3], (7, 7), g[4]) if g == self.GONE else g for g in WALES])


class Truncated(Base):
    """C12 on a cup Opta holds: its matches no longer reach the guard."""

    def test_12_with_opta_s_matches(self):
        self.read([*FIRST, *SECOND])
        for game in FIRST:
            self.link(game)
        self.refused("SNAPSHOT_DROPS_RESULT", [])
        self.refused("SNAPSHOT_DROPS_RESULT", SECOND)
        self.refused("SNAPSHOT_DROPS_RESULT", [*FIRST[:2], *SECOND])


if __name__ == "__main__":
    unittest.main()
