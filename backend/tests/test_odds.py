"""Bookmakers' odds of the coming matches (vega/sources/odds.py), against small synthetic
responses: reading them, naming the match, keeping the latest and the opening prices; and the
model's private reading (262), which the site must never show."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from threading import Barrier
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vega import sources, worker
from vega.sources import http, odds, snapshot
from template_base import fresh

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_SOURCES_TEST_DSN")
NOW = datetime(2026, 11, 15, 8, tzinfo=timezone.utc)


def event(ident, home, away, kickoff, books):
    return {"id": ident, "sport_key": "soccer_france_ligue_one", "commence_time": kickoff, "home_team": home, "away_team": away,
            "bookmakers": [{"key": key, "title": title, "last_update": "2026-11-15T07:00:00Z",
                            "markets": [{"key": "h2h", "outcomes": [{"name": home, "price": h}, {"name": away, "price": a}, {"name": "Draw", "price": d}]}]}
                           for key, title, h, d, a in books]}


def book(result=None, goals=(), key="b"):
    """A bookmaker as sent: its result's prices (Lens, Draw, Nice) and its goals', [(line, over, under)]."""
    markets = [{"key": "h2h", "outcomes": [{"name": n, "price": p} for n, p in zip(("Lens", "Draw", "Nice"), result)]}] if result else []
    markets += [{"key": "totals", "outcomes": [{"name": "Over", "price": o, "point": line}, {"name": "Under", "price": u, "point": line}]}
                for line, o, u in goals]
    return {"key": key, "title": key, "markets": markets}


class PureTest(unittest.TestCase):
    def test_no_key_nothing_due(self):
        with patch.dict(os.environ, {"V2_ODDS_SHOWN": "true"}):
            os.environ.pop("V2_ODDS_API_KEY", None)
            self.assertEqual(odds.scopes(NOW), {})

    def test_a_key_alone_reads_for_the_model_and_nothing_for_the_site(self):
        with patch.dict(os.environ, {"V2_ODDS_API_KEY": "test"}):
            os.environ.pop("V2_ODDS_SHOWN", None)
            due = odds.scopes(NOW)
            self.assertEqual(set(due), {f"market:{sport}" for sport in odds.MARKET})
            # Every other night: due at the first pass of the second night, whatever the hour of the last one, and not before.
            [period] = set(due.values())
            self.assertTrue(timedelta(hours=28) < period <= timedelta(hours=44))
            # The site shows the model's leagues from the model's own reading; it adds the reading of the others alone.
            os.environ["V2_ODDS_SHOWN"] = "true"
            shown = odds.scopes(NOW)
            self.assertEqual(shown, dict.fromkeys([*due, *(f"odds:{sport}" for sport in odds.LEAGUES)], period))
            self.assertFalse(set(odds.LEAGUES) & set(odds.MARKET))

    def test_the_median_prices_of_a_match(self):
        read = lambda *books: odds.middle_prices(books, "Lens", "Nice")  # noqa: E731
        # A betting exchange nobody plays on yet moves nothing; a bookmaker without the three prices is left out.
        self.assertEqual(read(book((2.0, 3.4, 3.5)), book((2.1, 3.5, 3.6)), book((1.01, 1000, 1000)), book((2.0, None, 3.5))),
                         (2.0, 3.5, 3.6, 3, None, None, None, 0))
        # The goals on the half line most quote, 2.5 when tied; never a whole or a quarter line, which may give the stake back.
        self.assertEqual(read(book((2, 3, 4), [(2.5, 1.9, 1.9)]), book((2, 3, 4), [(3.5, 3.0, 1.4)]), book(None, [(3.5, 3.2, 1.3)]))[4:],
                         (3.5, 3.1, 1.35, 2))
        self.assertEqual(read(book((2, 3, 4), [(3.5, 3.0, 1.4)]), book((2, 3, 4), [(2.5, 1.9, 1.8)]))[4:], (2.5, 1.9, 1.8, 1))
        self.assertEqual(read(book((2, 3, 4), [(2.25, 1.9, 1.9), (3, 2.2, 1.7)]))[4:], (None, None, None, 0))
        self.assertIsNone(read(book(None, [(2.5, 1.9, 1.9)])))

    def test_the_clubs_the_sources_names_designate(self):
        # The base keeps the official names; the source sends short English ones.
        clubs = {1: {"FC Internazionale Milano"}, 2: {"AC Milan", "Milan"}, 3: {"Bologna FC 1909"}, 4: {"AS Roma"}}
        self.assertEqual(odds.designated({"Inter Milan", "AC Milan", "Bologna", "AS Roma"}, clubs), {"Bologna": 3, "AS Roma": 4})
        clubs[1].add("Inter")  # « Milan » alone would have made both the same club: neither is, rather than the wrong one
        self.assertEqual(odds.designated({"Inter Milan", "AC Milan", "Bologna", "AS Roma"}, clubs),
                         {"Inter Milan": 1, "AC Milan": 2, "Bologna": 3, "AS Roma": 4})
        clubs = {1: {"Stade Rennais FC"}, 2: {"Racing Club de Lens"}, 3: {"Association Jeunesse Auxerroise"}, 4: {"Athletic Club"}}
        self.assertEqual(odds.designated({"Rennes", "RC Lens", "Auxerre", "Athletic Bilbao"}, clubs), {"Rennes": 1, "RC Lens": 2, "Auxerre": 3})

    def test_the_match_an_event_is(self):
        at = NOW + timedelta(days=5)
        matches = [(1, 2026, at, 10, 20), (2, 2026, at + timedelta(hours=2), 30, 40), (3, 2026, at + timedelta(days=7), 20, 10)]
        self.assertEqual(odds.match_of(matches, at + timedelta(minutes=30), 10, 20), (1, 2026))
        self.assertEqual(odds.match_of(matches, at, None, 20), (1, 2026))  # one name is enough
        self.assertEqual(odds.match_of(matches, at, 30, None), (2, 2026))
        self.assertIsNone(odds.match_of(matches, at, None, None))
        self.assertIsNone(odds.match_of(matches, at, 20, 10))  # the return match, a week later
        self.assertIsNone(odds.match_of(matches, at, 30, 20))  # two known clubs that do not meet: no match, rather than one of theirs
        self.assertIsNone(odds.match_of([*matches, (4, 2026, at, 10, 20)], at, 10, 20))  # one match stored twice

    def test_a_shared_city_requires_more_than_a_partial_alias(self):
        clubs = {1: {"Paris Saint-Germain", "Paris"}, 2: {"Paris Football Club", "PFC"}}
        self.assertEqual(odds.designated({"Paris"}, clubs), {"Paris": 1})
        for spelling in ("Paris FC", "Paris F.C.", "Paris f.c", "F.C. Paris", "Paris A.F.C.", "Paris F. C.", "Paris F.C. B", "F . C . Paris"):
            with self.subTest(spelling=spelling):
                self.assertEqual(odds.designated({spelling}, clubs), {})
        self.assertEqual(odds.designated({"P.F.C."}, clubs), {"P.F.C.": 2})
        self.assertEqual(odds.designated({"Lens FC"}, {1: {"Lens"}, 2: {"Lens U19"}}), {"Lens FC": 1})
        self.assertEqual(odds.designated({"Paris FC", "PFC"}, clubs), {"PFC": 2})
        clubs[2].add("Paris FC")
        self.assertEqual(odds.designated({"Paris Saint-Germain", "Paris FC"}, clubs), {"Paris Saint-Germain": 1, "Paris FC": 2})
        self.assertEqual(odds.designated({"Paris F.C."}, clubs), {"Paris F.C.": 2})

    def test_the_bookmakers_a_page_may_show(self):
        [sent] = [event("e1", "Troyes", "Le Havre", "2026-11-20T19:45:00Z",
                        [("betclic_fr", "Betclic (FR)", 2.0, 3.4, 3.5), ("pinnacle", "Pinnacle", 2.1, 3.5, 3.6), ("winamax_de", "Winamax (DE)", 2.1, 3.5, 3.6)])]
        sent["bookmakers"].append({"key": "unibet_fr", "markets": [{"key": "h2h", "outcomes": [{"name": "Troyes", "price": 2.0}]}]})
        # Licensed in France, with its three prices, read by the outcomes' names.
        self.assertEqual(odds.licensed(sent["bookmakers"], "Troyes", "Le Havre"),
                         [("betclic_fr", "Betclic", datetime(2026, 11, 15, 7, tzinfo=timezone.utc), 2.0, 3.4, 3.5)])

    def test_two_spellings_of_one_club(self):
        self.assertTrue(odds.same_club("Paris Saint Germain", "Paris Saint-Germain"))
        self.assertTrue(odds.same_club("Troyes", "ESTAC Troyes"))
        self.assertFalse(odds.same_club("Paris FC", "Paris Saint-Germain"))
        self.assertFalse(odds.same_club("", "Lens"))


class OddsFixture:
    def setUp(self):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or target.path != "/vega_v2_sources_test":
            raise RuntimeError("dedicated local sources DB required")
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        x = self.db.execute
        x("INSERT INTO core.countries(code) VALUES ('FRA')")
        x("INSERT INTO core.seasons(id, label) VALUES (2026, '2026/2027') ON CONFLICT DO NOTHING")
        x("INSERT INTO core.competitions(id, name, country_code, kind) VALUES (30, 'Ligue 1', 'FRA', 'league')")
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label) VALUES (30, 30, 2026, '2026/2027')")
        x("INSERT INTO core.teams(id, name, country_code) VALUES (1, 'Troyes', 'FRA'), (2, 'Le Havre', 'FRA'), (3, 'Lens', 'FRA'), (4, 'Nice', 'FRA')")
        x("SELECT core.ensure_season_partitions(2026)")
        x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, kickoff_at, match_date)
             VALUES (500, 30, 2026, 'pitchapi', 'not_started', 1, 2, '2026-11-20T19:45:00Z', '2026-11-20'),
                    (501, 30, 2026, 'pitchapi', 'not_started', 3, 4, '2026-11-21T16:00:00Z', '2026-11-21')""")


@unittest.skipUnless(DSN and psycopg, "requires disposable local sources DB and psycopg")
class OddsTest(OddsFixture, unittest.TestCase):
    def test_the_models_reading_is_private(self):
        sent, asked = [
            {"id": "m1", "commence_time": "2026-11-21T16:00:00Z", "home_team": "RC Lens", "away_team": "OGC Nice", "bookmakers": [
                {"key": "pinnacle", "markets": [
                    {"key": "h2h", "outcomes": [{"name": "RC Lens", "price": 2.0}, {"name": "OGC Nice", "price": 3.6}, {"name": "Draw", "price": 3.5}]},
                    {"key": "totals", "outcomes": [{"name": "Over", "price": 1.8, "point": 2.5}, {"name": "Under", "price": 2.0, "point": 2.5}]}]}]},
            event("m2", "Troyes", "Le Havre", "2026-11-15T07:30:00Z", [("pinnacle", "Pinnacle", 1.1, 9.0, 21.0)]),  # under way
            event("m3", "Monaco", "Lille", "2026-11-22T20:00:00Z", [("pinnacle", "Pinnacle", 2.1, 3.3, 3.2)]),  # no such match
        ], []

        def get(url, headers=None):
            self.assertEqual(self.db.info.transaction_status, psycopg.pq.TransactionStatus.IDLE)  # a slow answer must not cost the session
            asked.append((urlparse(url), headers))
            return sent if "/soccer_france_ligue_one/" in url else []

        def read(now, get=get):
            """The nightly pass's own path, as its role: what became of each scope."""
            self.db.execute("SET ROLE vega_collect")
            try:
                return {scope: code for (_, scope), code in sources.run_due(self.db, get, now, names={"oddsapi"}).items()}
            finally:
                self.db.execute("RESET ROLE")

        table = lambda name: self.db.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()  # noqa: E731
        run = lambda: self.db.execute(  # noqa: E731
            "SELECT status::text, error_code, rows_written, unmatched FROM ops.source_runs WHERE scope = 'market:soccer_france_ligue_one'").fetchone()
        shown, links = table("core.match_odds"), table("core.provider_ids")
        with patch.dict(os.environ, {"V2_ODDS_API_KEY": "secret-key"}):
            os.environ.pop("V2_ODDS_SHOWN", None)
            self.assertEqual(read(NOW), {f"market:{sport}": "ok" for sport in odds.MARKET})
            self.assertEqual(run(), ("ok", None, 1, 1))
            [(url, headers)] = [call for call in asked if "ligue_one" in call[0].path]
            query = parse_qs(url.query)
            self.assertEqual((url.path, query["regions"], query["markets"], query["commenceTimeFrom"]),
                             ("/v4/sports/soccer_france_ligue_one/odds/", ["eu"], ["h2h,totals"], ["2026-11-15T08:00:00Z"]))
            self.assertEqual(headers, {"x-api-key": "secret-key"})
            self.assertNotIn("secret-key", url.geturl())  # an address may be logged
            [(match, season, _, *prices, fetched, edition, home_team, away_team, kickoff, updated, earliest)] = table("core.market_odds")
            self.assertEqual((edition, home_team, away_team, kickoff, updated), (30, 3, 4, datetime(2026, 11, 21, 16, tzinfo=timezone.utc), None))
            self.assertEqual((match, season, fetched, earliest), (501, 2026, NOW, NOW))
            self.assertEqual([round(p, 2) for p in prices], [2.0, 3.5, 3.6, 1, 2.5, 1.8, 2.0, 1])
            # Nothing the night after; two nights later the row is replaced, its goals included when nobody quotes them any more.
            self.assertEqual(read(NOW + timedelta(hours=28)), {})
            sent[0]["bookmakers"][0]["markets"].pop()
            sent[0]["bookmakers"][0]["markets"][0]["outcomes"][0]["price"] = 1.9
            read(NOW + timedelta(hours=44))
            [(home, line, over, under, books)] = self.db.execute("SELECT home, goals_line, goals_over, goals_under, goals_bookmakers FROM core.market_odds")
            self.assertEqual((round(home, 2), line, over, under, books), (1.9, None, None, None, 0))
            # An answer that is not one costs its league the night, never the other leagues nor the sources after them.
            kept = table("core.market_odds")
            for night, broken in enumerate(({"message": "quota"}, [{**sent[0], "bookmakers": ["?"]}], [{**sent[0], "bookmakers": [{"markets": 3}]}]), 2):
                outcomes = read(NOW + timedelta(hours=44 * night), lambda url, headers: broken if "/soccer_france_ligue_one/" in url else [])
                self.assertEqual((len(outcomes), [scope for scope, code in outcomes.items() if code != "ok"]),
                                 (len(odds.MARKET), ["market:soccer_france_ligue_one"]))
                self.assertEqual(run()[:2], ("error", "INVALID_RESPONSE"))
            self.assertEqual(table("core.market_odds"), kept)
        # The site and the shadow models see none of it: not the odds a page shows, not a link, not a right to read.
        self.assertEqual((table("core.match_odds"), table("core.provider_ids")), (shown, links))
        readers = {role for (role,) in self.db.execute(
            """SELECT rolname FROM pg_roles WHERE rolname LIKE 'vega%' AND NOT rolsuper
                 AND has_table_privilege(rolname, 'core.market_odds', 'SELECT')""").fetchall()}
        self.assertEqual(readers & {"vega_read", "vega_ml_writer", "vega_ml_inference", "vega_ml_evaluator", "vega_ml_release_admin"}, set())
        self.assertLessEqual({"vega_collect", "vega_calc"}, readers)
        self.assertEqual(self.db.execute(
            """SELECT count(*) FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid
               WHERE d.classid = 'pg_rewrite'::regclass AND d.refobjid = 'core.market_odds'::regclass""").fetchone(), (0,))
        # Nor does it keep on the site a match its source withdraws.
        self.assertEqual(snapshot._guard_dependents(self.db, "pitchapi", [501], []), {501: "core.matches.kickoff_at"})
        self.db.execute("UPDATE core.matches SET kickoff_at = NULL WHERE id = 501")
        self.assertEqual(snapshot._guard_dependents(self.db, "pitchapi", [501], []), {})

    def test_the_sites_odds_come_with_the_models_reading(self):
        def books(home, away, *prices):
            return event("e1", home, away, "2026-11-20T19:45:00Z", prices)

        answers = {
            # The base has a club's official name, the source a short one: neither holds the other.
            "soccer_france_ligue_one": [books("ESTAC Troyes", "Le Havre AC", ("betclic_fr", "Betclic (FR)", 2.0, 3.4, 3.5), ("winamax_fr", "Winamax (FR)", 1.95, 3.35, 3.6),
                                              ("pinnacle", "Pinnacle", 2.1, 3.5, 3.7)),
                                        event("e9", "Monaco", "Lille", "2026-11-22T20:00:00Z", [("betclic_fr", "Betclic (FR)", 2.1, 3.3, 3.2)])],  # no such match
            "soccer_belgium_first_div": [{**event("e2", "Club Brugge", "Genk", "2026-11-21T19:45:00Z", [("netbet_fr", "NetBet", 1.7, 3.8, 4.5)]),
                                          "sport_key": "soccer_belgium_first_div"}],
        }
        asked = []

        def get(url, headers=None):
            self.assertEqual(self.db.info.transaction_status, psycopg.pq.TransactionStatus.IDLE)
            self.assertEqual(headers, {"x-api-key": "secret-key"})
            sport, query = urlparse(url).path.split("/")[3], parse_qs(urlparse(url).query)
            asked.append((sport, query["regions"][0], query["markets"][0]))
            return answers.get(sport, [])

        def read(now):
            self.db.execute("SET ROLE vega_collect")
            try:
                return sources.run_due(self.db, get, now, names={"oddsapi"})
            finally:
                self.db.execute("RESET ROLE")

        x = self.db.execute
        x("UPDATE core.teams SET name = 'Espérance Sportive Troyes Aube Champagne' WHERE id = 1")
        x("INSERT INTO core.countries(code) VALUES ('BEL')")
        x("INSERT INTO core.competitions(id, name, country_code, kind) VALUES (31, 'First Division A', 'BEL', 'league')")
        x("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label) VALUES (31, 31, 2026, '2026/2027')")
        x("INSERT INTO core.teams(id, name, country_code) VALUES (5, 'Club Brugge KV', 'BEL'), (6, 'KRC Genk', 'BEL')")
        x("""INSERT INTO core.matches(id, competition_season_id, season_id, source, status, home_team_id, away_team_id, kickoff_at, match_date)
             VALUES (502, 31, 2026, 'pitchapi', 'not_started', 5, 6, '2026-11-21T19:45:00Z', '2026-11-21')""")
        shown = lambda: x(  # noqa: E731
            "SELECT match_id, bookmaker, title, home, draw, away, first_home, first_away, fetched_at FROM core.match_odds ORDER BY 1, 2").fetchall()
        rounded = lambda row: (*row[:3], *(round(v, 2) for v in row[3:8]), row[8])  # noqa: E731
        with patch.dict(os.environ, {"V2_ODDS_API_KEY": "secret-key", "V2_ODDS_SHOWN": "true"}):
            self.assertEqual(set(read(NOW).values()), {"ok"})
            # One reading of a league for the two uses, and one more for a league the site alone shows.
            self.assertEqual([call for call in asked if "france_ligue_one" in call[0]], [("soccer_france_ligue_one", "eu", "h2h,totals")])
            self.assertEqual([call for call in asked if "belgium" in call[0]], [("soccer_belgium_first_div", "fr", "h2h")])
            self.assertEqual([rounded(row) for row in shown()], [
                (500, "betclic_fr", "Betclic", 2.0, 3.4, 3.5, 2.0, 3.5, NOW), (500, "winamax_fr", "Winamax", 1.95, 3.35, 3.6, 1.95, 3.6, NOW),
                (502, "netbet_fr", "NetBet", 1.7, 3.8, 4.5, 1.7, 4.5, NOW)])
            # The model's row holds every bookmaker's median, of its own leagues alone.
            self.assertEqual(x("SELECT match_id, round(home::numeric, 2)::float8, bookmakers FROM core.market_odds").fetchall(), [(500, 2.0, 3)])
            self.assertEqual(x("SELECT rows_written, unmatched FROM ops.source_runs WHERE scope = 'market:soccer_france_ligue_one'").fetchone(), (3, 1))
            # Two nights later the latest prices move; the opening ones stay, those of a bookmaker no longer quoted too.
            answers["soccer_france_ligue_one"] = [books("ESTAC Troyes", "Le Havre AC", ("betclic_fr", "Betclic (FR)", 1.9, 3.5, 3.8))]
            later = NOW + timedelta(hours=44)
            read(later)
            self.assertEqual([rounded(row) for row in shown()][:2], [
                (500, "betclic_fr", "Betclic", 1.9, 3.5, 3.8, 2.0, 3.5, later), (500, "winamax_fr", "Winamax", 1.95, 3.35, 3.6, 1.95, 3.6, NOW)])
        chances = x("SELECT home_chance + draw_chance + away_chance FROM api.match_odds WHERE match_key = 500").fetchall()
        self.assertTrue(chances and all(abs(c - 1) < 1e-9 for (c,) in chances))
        self.assertEqual(x("SELECT count(*) FROM core.provider_ids WHERE provider = 'oddsapi'").fetchone(), (0,))


@unittest.skipUnless(DSN and psycopg, "requires disposable local sources DB and psycopg")
class BillingTest(OddsFixture, unittest.TestCase):
    market = "market:soccer_france_ligue_one"
    site = "odds:soccer_belgium_first_div"

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"V2_ODDS_API_KEY": "example", "V2_ODDS_SHOWN": "true", "V2_DATABASE_URL": DSN}))
        self.when = datetime(2031, 12, 1, 1, tzinfo=timezone.utc)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return self.when.astimezone(tz)

        self.enterContext(patch.object(odds, "datetime", Clock))
        self.enterContext(patch.object(sources, "datetime", Clock))
        self.attempts = []
        self.request = http.json_getter(interval=0, sleep=lambda _: None)
        self.enterContext(patch.object(self.request.pool, "request", side_effect=self.respond))
        self.enterContext(patch.object(http, "json_getter", return_value=self.request))
        self.enterContext(patch.object(worker, "connect", side_effect=lambda _: psycopg.connect(DSN, autocommit=True)))
        self.responses = []

    def respond(self, method, url, **kwargs):
        query = parse_qs(urlparse(url).query)
        self.attempts.append(len(query["regions"][0].split(",")) * len(query["markets"][0].split(",")))
        response = self.responses.pop(0) if self.responses else 200
        if isinstance(response, Exception):
            raise response
        reply = Mock(status=response, headers={"Location": url} if response == 302 else {}, _connection=None)
        reply.read.return_value = b"[]"
        return reply

    def nightly(self):
        self.db.execute("SET ROLE vega_collect")
        try:
            return sources.run_due(self.db, self.request, self.when, names={"oddsapi"})
        finally:
            self.db.execute("RESET ROLE")

    def force(self, scope):
        return worker.read_source(["--read-source", "oddsapi:" + scope])["outcomes"][scope]

    def full_month(self):
        for day in range(1, 32):
            self.when = self.when.replace(day=day)
            self.assertEqual(list(self.nightly().values()), ["ok"] * (17 if day % 2 else 0))
        self.assertEqual(sum(self.attempts), 496)

    def test_nightly_manual_reread_redirect_and_http_retry_share_one_month(self):
        self.full_month()
        self.responses = [302, 503, 200]
        result = self.force(self.market)
        self.assertEqual(sum(self.attempts), 500)
        self.assertEqual(result, "ODDS_BUDGET_EXHAUSTED")
        self.assertEqual(self.force(self.site), "ODDS_BUDGET_EXHAUSTED")
        self.when = self.when.replace(year=2032, month=1, day=1, hour=0)
        self.assertEqual(self.force(self.market), "ok")
        self.assertEqual(sum(self.attempts), 502)

    def test_unmetered_upgrade_waits_for_confirmed_balance_only_this_month(self):
        sources.record_run(self.db, "oddsapi", self.market, self.when, None, 1, 0)
        self.assertEqual(self.force(self.site), "ODDS_USAGE_UNKNOWN")
        self.assertEqual(self.attempts, [])
        self.db.execute("UPDATE ops.odds_credits SET spent=499 WHERE spent IS NULL")
        self.assertEqual(self.force(self.site), "ok")
        self.assertEqual(self.force(self.market), "ODDS_BUDGET_EXHAUSTED")
        self.assertEqual(self.attempts, [1])

    def test_silent_provider_hourly_retries_stay_bounded(self):
        self.responses = [TimeoutError()] * 1200
        for _ in range(25):
            self.nightly()
            self.when += timedelta(hours=1)
        self.assertLessEqual(sum(self.attempts), 500)
        self.assertEqual(self.force(self.market), "ODDS_BUDGET_EXHAUSTED")
        self.assertEqual(sum(self.attempts), 500)

    def test_last_credit_cannot_be_spent_twice(self):
        self.full_month()
        self.responses = [401]
        self.assertEqual(self.force(self.market), "HTTP_401")
        self.assertEqual(self.force(self.site), "ok")
        self.assertEqual(self.force(self.market), "ODDS_BUDGET_EXHAUSTED")
        barrier = Barrier(2, timeout=10)

        def compete(scope):
            with psycopg.connect(DSN, autocommit=True) as db:
                barrier.wait()
                return sources.run_due(db, self.request, self.when, names={"oddsapi"}, scopes={scope: timedelta(0)})[("oddsapi", scope)]

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(compete, [self.site, "odds:soccer_saudi_arabia_pro_league"]), ["ok", "ODDS_BUDGET_EXHAUSTED"])
        self.assertEqual(sum(self.attempts), 500)

    def test_read_cannot_run_in_a_transaction_that_can_refund_the_request(self):
        with self.db.transaction(force_rollback=True):
            self.nightly()
        self.assertEqual(self.attempts, [])


@unittest.skipUnless(DSN and psycopg, "requires disposable local sources DB and psycopg")
class SnapshotTest(OddsFixture, unittest.TestCase):
    scope = "market:soccer_france_ligue_one"

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"V2_ODDS_API_KEY": "example", "V2_ODDS_SHOWN": "true"}))

    def quote(self, *, home="Troyes", away="Le Havre", price=2.0, kickoff="2026-11-20T19:45Z", key="betclic_fr"):
        return event("a", home, away, kickoff, [(key, "Betclic (FR)", price, 3.25, 4.0)])

    def read(self, answer, now=NOW):
        get = answer if callable(answer) else lambda url, headers: answer
        result = sources.run_due(self.db, get, now, names={"oddsapi"}, scopes={self.scope: timedelta(0)})
        return result[("oddsapi", self.scope)]

    def visible(self):
        return self.db.execute("""SELECT bookmaker, home, first_home FROM api.match_odds WHERE match_key=500 ORDER BY 1""").fetchall()

    def model(self):
        return self.db.execute("SELECT home, bookmakers FROM core.market_odds WHERE match_id=500").fetchall()

    def receipts(self):
        return self.db.execute("SELECT earliest_retained_at, fetched_at, updated_at, xmin FROM core.market_odds WHERE match_id=500").fetchone()

    def test_require_the_right_league_both_clubs_and_a_unique_event(self):
        for bad in ([self.quote(away="Lille")], [self.quote(home="Lens")], [self.quote(home="Troyes U19")],
                    [self.quote(home="Troyes Women")], [self.quote(home="Troyes B")], [self.quote(home="Troyesville")],
                    [{**self.quote(), "sport_key": "soccer_epl"}], [self.quote(), {**self.quote(price=2.5), "id": "b"}]):
            with self.subTest(home=bad[0]["home_team"], away=bad[0]["away_team"], count=len(bad), league=bad[0]["sport_key"]):
                self.db.execute("DELETE FROM core.match_odds")
                self.db.execute("DELETE FROM core.market_odds")
                self.read(bad)
                self.assertEqual((self.visible(), self.model()), ([], []))
        self.assertEqual(self.read([self.quote()]), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 2, 2)])
        self.assertEqual(self.model(), [(2, 1)])

    def test_owner_and_update_are_the_result_markets_not_the_label_or_another_market(self):
        body = self.quote(key="winamax_fr")
        body["bookmakers"][0]["markets"][0]["last_update"] = "2026-11-15T07:15Z"
        self.assertEqual(self.read([body]), "ok")
        self.assertEqual(self.db.execute("SELECT title, updated_at FROM api.match_odds WHERE match_key=500").fetchone(),
                         ("Winamax", NOW - timedelta(minutes=45)))

    def test_the_same_provider_event_cannot_quote_two_fixtures(self):
        body = [self.quote(), self.quote(home="Lens", away="Nice", kickoff="2026-11-21T16:00Z")]
        self.read(body)
        self.assertFalse(self.db.execute("SELECT match_key FROM api.match_odds").fetchall())
        self.assertFalse(self.db.execute("SELECT match_id FROM core.market_odds").fetchall())

    def test_an_empty_competing_event_also_blocks_a_private_reading(self):
        body = [self.quote(), {**self.quote(), "id": "b", "bookmakers": []}]
        for hour, shown in enumerate(("true", "false")):
            with self.subTest(shown=shown), patch.dict(os.environ, {"V2_ODDS_SHOWN": shown}):
                self.assertEqual(self.read(body, NOW + timedelta(hours=hour)), "ok")
                self.assertEqual((self.visible(), self.model()), ([], []))

    def test_a_city_alone_cannot_reassign_odds_to_a_different_club(self):
        x = self.db.execute
        x("UPDATE core.teams SET name='Manchester City' WHERE id=1")
        self.read([self.quote(home="Manchester United")])
        self.assertEqual((self.visible(), self.model()), ([], []))

    def test_a_league_club_with_no_upcoming_games_still_owns_its_name(self):
        x = self.db.execute
        x("INSERT INTO core.teams(id, name, country_code) VALUES (19, 'Troyes Athletic', 'FRA')")
        x("INSERT INTO core.team_seasons(team_id, competition_season_id) VALUES (19, 30)")
        self.read([self.quote(home="Troyes Athletic")])
        self.assertEqual((self.visible(), self.model()), ([], []))

    def paris_clubs(self):
        x = self.db.execute
        x("UPDATE core.teams SET name='Paris Saint-Germain', short_name='Paris' WHERE id=1")
        x("INSERT INTO core.teams(id, name, short_name, country_code) VALUES (19, 'Paris Football Club', 'PFC', 'FRA')")
        x("INSERT INTO core.team_seasons(team_id, competition_season_id) VALUES (19, 30)")

    def test_a_shared_city_alias_cannot_put_a_price_on_another_clubs_match(self):
        self.paris_clubs()
        self.assertEqual(self.read([self.quote(home="Paris FC")]), "ok")
        self.assertEqual((self.visible(), self.model()), ([], []))
        self.assertEqual(self.read([self.quote(home="Paris F.C.")], NOW + timedelta(minutes=30)), "ok")
        self.assertEqual((self.visible(), self.model()), ([], []))
        self.assertEqual(self.read([self.quote(home="Paris Saint-Germain")], NOW + timedelta(hours=1)), "ok")
        self.assertEqual((self.visible(), self.model()), ([("betclic_fr", 2, 2)], [(2, 1)]))

    def test_a_shared_city_alias_cannot_withdraw_another_clubs_price(self):
        self.paris_clubs()
        self.assertEqual(self.read([self.quote(home="Paris Saint-Germain")]), "ok")
        missing = {**self.quote(home="Paris F.C."), "bookmakers": []}
        self.assertEqual(self.read([missing], NOW + timedelta(hours=1)), "ok")
        self.assertEqual((self.visible(), self.model()), ([("betclic_fr", 2, 2)], [(2, 1)]))

    def test_only_unambiguous_pre_match_prices_contribute_to_either_reading(self):
        good = self.quote()
        correct = good["bookmakers"][0]
        books = good["bookmakers"]
        books.append({**correct, "key": "netbet_fr", "last_update": "2026-11-16T00:00Z"})
        books.append({**correct, "key": "winamax_fr", "last_update": "2026-11-15T07:10"})
        books += [self.quote(key="pmu_fr", price=p)["bookmakers"][0] for p in (1.25, 3.25)]
        market = correct["markets"][0]
        books.append({**correct, "key": "unibet_fr", "markets": [{**market, "outcomes": [*market["outcomes"], {"name": "Draw", "price": 7}]}]})
        books.append({**correct, "key": "other", "markets": [{**market, "last_update": "2026-11-16T00:00Z"}]})
        books += [self.quote(key=str(index), price=p)["bookmakers"][0] for index, p in enumerate((float("inf"), 1e100, 1.000000001))]
        self.assertEqual(self.read([good]), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 2, 2)])
        self.assertEqual(self.model(), [(2, 1)])

    def test_bad_kickoffs_do_not_hide_an_independent_valid_event(self):
        invalid = self.quote(kickoff="2026-11-20T19:45")
        self.assertEqual(self.read([{**invalid, "id": "bad"}, self.quote()]), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 2, 2)])

    def test_the_source_is_read_at_receipt_not_at_the_scheduled_start_of_the_job(self):
        get = http.json_getter(retries=0)
        response = Mock(status=200, headers={})
        response.read.return_value = json.dumps([self.quote()]).encode()
        with patch.object(get.pool, "request", return_value=response), patch.object(odds, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 11, 20, 19, 46, tzinfo=timezone.utc)
            self.assertEqual(self.read(get), "ok")
        self.assertEqual((self.visible(), self.model()), ([], []))

    def test_every_newer_snapshot_supersedes_the_previous_eligible_books_only(self):
        first = self.quote()
        first["bookmakers"].append(self.quote(key="winamax_fr")["bookmakers"][0])
        self.assertEqual(self.read([first]), "ok")
        self.assertEqual(len(self.visible()), 2)
        second = self.quote(price=2.5)
        second["bookmakers"][0]["last_update"] = "2026-11-15T08:30Z"
        self.assertEqual(self.read([second], NOW + timedelta(hours=1)), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 2.5, 2)])
        latest = self.receipts()
        self.assertEqual(latest[:3], (NOW, NOW + timedelta(hours=1), NOW + timedelta(minutes=30)))
        self.assertEqual(self.read([self.quote(price=3.0)], NOW + timedelta(hours=2)), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 2.5, 2)])
        self.assertEqual(self.model(), [(2.5, 1)])
        self.assertEqual(self.receipts(), latest)
        self.assertEqual(self.read([self.quote(key="pinnacle")], NOW + timedelta(hours=3)), "ok")
        self.assertEqual(self.visible(), [])
        third = self.quote(price=3.5, key="winamax_fr")
        third["bookmakers"][0]["last_update"] = "2026-11-15T11:30Z"
        self.assertEqual(self.read([third], NOW + timedelta(hours=4)), "ok")
        self.assertEqual(self.visible(), [("winamax_fr", 3.5, 2)])

    def test_only_an_explicit_empty_snapshot_withdraws_all_displayed_prices(self):
        self.assertEqual(self.read([self.quote()]), "ok")
        missing = self.quote()
        del missing["bookmakers"]
        empty = {**missing, "bookmakers": []}
        for hour, answer in enumerate(([missing], [{**missing, "bookmakers": [{"key": "betclic_fr", "markets": []}]}]), 1):
            self.assertEqual(self.read(answer, NOW + timedelta(hours=hour)), "ok")
            self.assertEqual((self.visible(), self.model()), ([("betclic_fr", 2, 2)], [(2, 1)]))
        withdrawn = NOW + timedelta(hours=4)
        self.assertEqual(self.read([empty], withdrawn), "ok")
        self.assertEqual(self.visible(), [])
        self.assertEqual(self.read([empty], NOW + timedelta(hours=5)), "ok")
        self.assertEqual(self.db.execute("SELECT withdrawn_at FROM core.match_odds WHERE match_id=500").fetchone(), (withdrawn,))
        self.assertEqual(self.db.execute("SELECT home, fetched_at FROM core.market_odds WHERE match_id=500").fetchone(), (2, NOW))
        self.assertEqual(self.read([self.quote(price=2.5)], NOW + timedelta(hours=6)), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 2.5, 2)])
        self.assertEqual(self.read([empty, {**self.quote(price=3), "id": "b"}], NOW + timedelta(hours=7)), "ok")
        self.assertEqual((self.visible(), self.model()), ([("betclic_fr", 2.5, 2)], [(2.5, 1)]))

    def test_out_of_order_league_response_cannot_rewind_prices_or_the_schedule(self):
        later = NOW + timedelta(hours=1)

        def delayed(url, headers):
            self.assertEqual(self.read([self.quote(price=2.5)], later), "ok")
            return [self.quote()]

        self.read(delayed)
        self.assertEqual((self.visible(), self.model()), ([("betclic_fr", 2.5, 2.5)], [(2.5, 1)]))
        self.assertEqual(self.db.execute("SELECT last_success_at FROM ops.source_runs WHERE source='oddsapi'").fetchone(), (later,))

    def test_reassignment_and_rescheduling_hide_prior_prices_and_reset_the_opening(self):
        self.assertEqual(self.read([self.quote()]), "ok")
        self.assertTrue(self.visible())
        self.db.execute("UPDATE core.matches SET status='postponed' WHERE id=500")
        self.assertEqual(self.visible(), [])
        self.db.execute("UPDATE core.matches SET status='not_started', home_team_id=3 WHERE id=500")
        self.assertEqual(self.visible(), [])
        self.assertEqual(self.read([self.quote(home="Lens", price=2.5)], NOW + timedelta(hours=1)), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 2.5, 2.5)])
        self.assertEqual(self.receipts()[0], NOW + timedelta(hours=1))
        self.db.execute("UPDATE core.matches SET kickoff_at = kickoff_at + interval '30 minutes' WHERE id=500")
        self.assertEqual(self.visible(), [])
        self.assertEqual(self.read([self.quote(home="Lens", price=3, kickoff="2026-11-20T20:15Z")], NOW + timedelta(hours=2)), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 3, 3)])
        self.assertEqual(self.receipts()[0], NOW + timedelta(hours=2))

    def test_unverified_legacy_rows_are_not_claimed_by_a_new_fixture(self):
        self.db.execute("""INSERT INTO core.market_odds(season_id, match_id, kickoff_at, home, draw, away, bookmakers, goals_bookmakers, fetched_at)
                           VALUES (2026, 500, '2026-11-20T19:45Z', 4, 3, 2, 1, 0, '2026-11-14T07:00Z')""")
        self.assertIsNone(self.receipts()[0])
        self.db.execute("""INSERT INTO core.match_odds(season_id, match_id, bookmaker, title, home, draw, away, first_home, first_draw, first_away, fetched_at)
                           VALUES (2026, 500, 'betclic_fr', 'Betclic', 4, 3, 2, 4, 3, 2, '2026-11-14T07:00Z')""")
        self.assertEqual(self.visible(), [])
        self.assertEqual(self.read([self.quote()]), "ok")
        self.assertEqual(self.visible(), [("betclic_fr", 2, 2)])
        self.assertEqual(self.receipts()[0], NOW)


if __name__ == "__main__":
    unittest.main()
