"""MLS plays two seasons that start in 2027: the Sprint Season, then 2027-28.

Failure modes, written first: docs/audits/2026-12-24/FAILURE_MODES_MLS_SPRINT_SEASON.md (the numbers in the names).

Needs VEGA_V2_WORKER_TEST_DSN (A, C) and VEGA_V2_SOURCES_TEST_DSN (B) on disposable local bases.
"""

from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

try:
    import psycopg
except ImportError:
    psycopg = None

import test_standings_season_change as standings  # noqa: E402
from vega import worker as worker_mod  # noqa: E402
from vega.normalize import normalize_family  # noqa: E402

DSN = os.environ.get("VEGA_V2_WORKER_TEST_DSN")
MLS, SPRINT, NORWAY = "l_0eg6C9", "l_MLS27S", "l_0uqFK8"
CLUBS = [{"id": f"t_mls00{n}", "name": name} for n, name in enumerate(("Inter Miami CF", "FC Cincinnati", "Seattle Sounders FC", "Real Salt Lake"), 1)]
# (key, day, the season it belongs to)
GAMES = (
    ("m_mls260", "2026-10-18", "2026"), ("m_mls271", "2027-02-20", "sprint"), ("m_mls272", "2027-04-24", "sprint"), ("m_mls273", "2027-05-29", "sprint"),
    ("m_mls281", "2027-07-17", "2027/2028"), ("m_mls282", "2027-11-20", "2027/2028"), ("m_mls283", "2028-05-20", "2027/2028"),
)
LABELS = {  # how the provider may label them
    "split": lambda day: "2026" if day < "2027" else "2027" if day < "2027-07" else "2027/2028",
    "calendar year": lambda day: day[:4],
    "one label": lambda day: "2026" if day < "2027" else "2027/2028",
}
HOME_OF = {"2026": (MLS, "2026"), "sprint": (SPRINT, "2027"), "2027/2028": (MLS, "2027/2028")}


def item(key, day, label, league=MLS, name="MLS", country="USA"):
    n = int(key[-1]) % 2
    return {"id": key, "home_team": CLUBS[n], "away_team": CLUBS[n + 2], "league": {"id": league, "name": name, "country_code": country},
            "season": label, "status": "finished" if day < "2027-03" else "not_started", "score_home": 2 if day < "2027-03" else None,
            "score_away": 1 if day < "2027-03" else None, "time_utc": f"{day}T20:00:00Z", "date": day}


class Provider:
    """The provider's league and calendar endpoints, by label."""

    def __init__(self, label):
        self.label, self.calls = label, []
        self.empty = set()
        self.items = [item(key, day, label(day)) for key, day, _ in GAMES]

    def __call__(self, request, timeout):
        url = urlparse(request.full_url)
        path, season = url.path.removeprefix("/v1"), parse_qs(url.query).get("season", [None])[0]
        self.calls.append((path, season))
        seasons = sorted({i["season"] for i in self.items})
        league = {"id": MLS, "name": "MLS", "country_code": "USA"}
        if path == "/leagues":
            data = {"leagues": [dict(league, seasons=seasons)]}
        elif path == f"/leagues/{MLS}":
            data = dict(league, season=seasons[-1])
        elif path == f"/leagues/{MLS}/matches" and season in seasons:
            data = {"league": dict(league, season=season), "matches": [] if season in self.empty else [i for i in self.items if i["season"] == season]}
        else:
            return 404, {}, json.dumps({"error": {"code": "RESOURCE_NOT_FOUND"}}).encode()
        return 200, {}, json.dumps({"data": data}).encode()


@unittest.skipUnless(DSN and psycopg, "requires dedicated local vega_v2_worker_test DB")
class CollectionTest(unittest.TestCase):
    def collect(self, label, now=datetime(2027, 3, 10, 12, tzinfo=timezone.utc)):
        from template_base import fresh
        from vega.pitchapi import PitchClient
        from vega.store import Store

        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.provider = Provider(label)
        client = PitchClient("pk_test_synthetic", interval=0, retries=0, transport=self.provider, sleep=lambda _: None)
        self.worker = worker_mod.Worker(Store(self.db), client, clock=lambda: now, cohort_delay=0)
        for target, value in ((worker_mod.Worker, "_own"), (worker_mod, "ack")):
            patcher = patch.object(target, value, lambda *a, **k: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        # The day of the catalogue: what it names as current is read then.
        patcher = patch("vega.seasons.today", lambda: now.date(), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.read_catalogue()

    def job(self, **target):
        return dict(id=1, lease_token="t", lane="reference", target_date=None, competition_season_id=None, entity_id=None, global_key=None, **target)

    def read_catalogue(self):
        self.worker.league(dict(self.job(), global_key="catalogue"))

    def read_days(self):
        """The calendar of each day, as /date gives it."""
        for one in self.provider.items:
            batch = normalize_family("date", {"date": one["date"], "matches": [one]})
            self.worker._save_calendar([batch], dict(self.job(), target_date=one["date"]), family="calendar")

    def read_seasons(self):
        """The calendar of each edition, as the weekly plan asks for it."""
        for (edition,) in self.db.execute("SELECT id FROM core.competition_seasons ORDER BY id").fetchall():
            self.worker.league_matches(dict(self.job(), competition_season_id=edition))

    def held(self):
        """{match key: (competition key, label)}."""
        return {key: (league, label) for key, league, label in self.db.execute(
            """SELECT pm.provider_key, pc.provider_key, cs.native_label FROM core.matches m
               JOIN core.provider_ids pm ON pm.entity_type = 'match' AND pm.provider = 'pitchapi' AND pm.entity_id = m.id
               JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
               JOIN core.provider_ids pc ON pc.entity_type = 'competition' AND pc.provider = 'pitchapi' AND pc.entity_id = cs.competition_id""")}

    EXPECTED = {key: HOME_OF[season] for key, _, season in GAMES}

    def test_a1_each_match_goes_to_its_season_whatever_the_label(self):
        for name, label in LABELS.items():
            with self.subTest(labels=name):
                self.collect(label)
                self.read_days()
                self.assertEqual(self.held(), self.EXPECTED)
                counts = Counter(season for _, _, season in GAMES)
                self.assertEqual(dict(self.db.execute("""SELECT p.provider_key || ' ' || cs.native_label, count(*) FROM core.matches m
                        JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                        JOIN core.provider_ids p ON p.entity_type = 'competition' AND p.provider = 'pitchapi' AND p.entity_id = cs.competition_id GROUP BY 1""").fetchall()),
                    {" ".join(HOME_OF[season]): n for season, n in counts.items()})

    def test_a2_a_match_without_a_date_follows_its_label(self):
        self.collect(LABELS["split"])
        undated = dict(item("m_mls274", "2027-03-20", "2027"), time_utc=None, date=None)
        batch = normalize_family("date", {"date": "2027-03-20", "matches": [undated]})
        row = batch.rows["core.matches"][0]
        self.assertEqual((row["provider_competition_id"], row["provider_season"]), (SPRINT, "2027"))

    def test_july_cutover_uses_the_utc_kickoff(self):
        self.collect(LABELS["calendar year"])
        game = item("m_mls281", "2027-07-01", "2027")
        self.provider.items = [game]
        for kickoff in ("2027-07-01T00:30:00Z", "2027-06-30T20:30:00-04:00"):
            game["time_utc"] = kickoff
            self.read_days()
            self.assertEqual(self.held(), {"m_mls281": (MLS, "2027/2028")})

    def test_a3_the_other_leagues_and_the_seasons_before_are_untouched(self):
        for league, day, label in ((NORWAY, "2027-04-10", "2027"), (NORWAY, "2027-08-10", "2027"), (MLS, "2026-12-19", "2026"), (MLS, "2025-05-10", "2025")):
            row = normalize_family("date", {"date": day, "matches": [item("m_other1", day, label, league, "Other", "NOR")]}).rows["core.matches"][0]
            self.assertEqual((row["provider_competition_id"], row["provider_season"]), (league, label))

    def editions(self):
        return {(key, label): current for key, label, current in self.db.execute(
            """SELECT p.provider_key, cs.native_label, coalesce(cs.is_current, false) FROM core.competition_seasons cs
               JOIN core.provider_ids p ON p.entity_type = 'competition' AND p.provider = 'pitchapi' AND p.entity_id = cs.competition_id""")}

    def test_a4_the_catalogue_opens_each_season_under_its_competition(self):
        for name, day, current in (("split", datetime(2027, 3, 10), (SPRINT, "2027")), ("split", datetime(2027, 9, 10), (MLS, "2027/2028")),
                                   ("calendar year", datetime(2027, 3, 10), (SPRINT, "2027")), ("calendar year", datetime(2027, 9, 10), (MLS, "2027/2028"))):
            with self.subTest(labels=name, day=day):
                label = LABELS[name]
                self.collect(label, day.replace(tzinfo=timezone.utc))
                # The provider's current season on that day.
                self.provider.items = [i for i in self.provider.items if i["date"] <= f"{day:%Y-%m}-31" or label(i["date"]) == label(f"{day:%Y-%m-%d}")]
                self.db.execute("DELETE FROM core.competition_seasons")
                self.read_catalogue()
                got = self.editions()
                self.assertNotIn((MLS, "2027"), got)
                self.assertIn((MLS, "2026"), got)
                self.assertIn((SPRINT, "2027"), got)
                self.assertTrue(got[current], got)
        names = dict(self.db.execute("SELECT name, country_code FROM core.competitions").fetchall())
        self.assertEqual(names, {"MLS": "USA", "MLS Sprint Season": "USA"})

    def test_a5_the_calendar_and_the_profile_are_asked_under_mls_s_key(self):
        for name in ("calendar year", "split"):
            with self.subTest(labels=name):
                self.collect(LABELS[name], datetime(2027, 8, 10, 12, tzinfo=timezone.utc))
                self.read_seasons()
                self.assertEqual(self.held(), self.EXPECTED)
        sprint = self.db.execute("SELECT entity_id FROM core.provider_ids WHERE entity_type = 'competition' AND provider_key = %s", (SPRINT,)).fetchone()[0]
        self.worker.league(dict(self.job(), entity_id=sprint))
        self.assertIn((f"/leagues/{MLS}/matches", "2027"), self.provider.calls)
        self.assertFalse([path for path, _ in self.provider.calls if SPRINT in path])

    def test_a6_read_twice_and_by_both_ways_nothing_moves(self):
        self.collect(LABELS["split"])
        for read in (self.read_days, self.read_seasons, self.read_catalogue, self.read_days, self.read_seasons):
            read()
            self.assertEqual(self.held(), self.EXPECTED)
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.matches").fetchone()[0], len(GAMES))
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.parse_failures").fetchone()[0], 0)

    def read_label(self, label):
        edition, = self.db.execute("SELECT id FROM core.competition_seasons WHERE native_label=%s", (label,)).fetchone()
        self.worker.league_matches(dict(self.job(), competition_season_id=edition))

    def test_sprint_job_recovers_the_shared_season_label(self):
        self.collect(LABELS["one label"])
        self.read_label("2027")
        self.assertEqual(self.held(), {k: v for k, v in self.EXPECTED.items() if k != "m_mls260"})
        self.assertEqual(self.provider.calls[-2:], [(f"/leagues/{MLS}/matches", label) for label in ("2027", "2027/2028")])
        with patch.object(self.worker, "fetch", side_effect=worker_mod.PitchError("RATE_LIMIT_EXCEEDED")) as fetch:
            with self.assertRaises(worker_mod.PitchError):
                self.read_label("2027")
            fetch.assert_called_once()

    def test_empty_first_year_still_saves_the_second_year(self):
        self.collect(LABELS["calendar year"])
        self.provider.empty.add("2027")
        self.read_label("2027/2028")
        self.assertEqual(self.held(), {"m_mls283": (MLS, "2027/2028")})

    def test_overlapping_years_keep_one_result_at_the_latest_matching_receipt(self):
        now = datetime(2028, 6, 1, tzinfo=timezone.utc)
        older = now - timedelta(seconds=20)
        for first, second in ((older, now), (now, older), (now, now)):
            with self.subTest(first=first, second=second):
                self.collect(LABELS["calendar year"])
                receipts = {"2027": first, "2028": second}
                for game in self.provider.items:
                    game.update(status="finished", score_home=2, score_away=1)
                final = self.provider.items[-1]
                # The finished May fixture is included at both ends of a
                # provider page boundary. Its normalized edition is identical.
                self.provider.items.append(dict(final, season="2027"))
                # A third agreeing copy must not undo the veto. A second,
                # incomplete report must also fail the independent check.
                source = next(g for g in self.provider.items if g["id"] == "m_mls282")
                incomplete = next(g for g in self.provider.items if g["id"] == "m_mls273")
                self.provider.items.extend([dict(source, season="2028", score_away=2),
                                            dict(source, season="2028"),
                                            dict(incomplete, season="2028", score_away=None)])
                fetch = self.worker.fetch

                def dated(family, path, params, **kwargs):
                    result = fetch(family, path, params, **kwargs)
                    return replace(result, collector_received_at=receipts[params["season"]])

                with patch.object(self.worker, "fetch", dated), patch.object(worker_mod.fixture_results, "datetime") as clock:
                    clock.now.return_value = now
                    self.read_label("2027/2028")
                    query = """SELECT match_key,observed_at,home_score,away_score,season_label,xmin::text
                               FROM ops.independent_fixture_results
                               WHERE match_key IN ('m_mls273','m_mls281','m_mls282','m_mls283')
                               ORDER BY match_key"""
                    saved = self.db.execute(query).fetchall()
                    self.assertEqual([row[:-1] for row in saved], [
                        ("m_mls281", first, 2, 1, "2027/2028"),
                        ("m_mls283", now, 2, 1, "2027/2028")])
                    self.read_label("2027/2028")
                    self.assertEqual(self.db.execute(query).fetchall(), saved)

    def test_split_receipts_and_unrecognized_fields_reach_their_own_matches(self):
        self.collect(LABELS["calendar year"])
        now = datetime(2028, 6, 1, tzinfo=timezone.utc)
        receipts = {"2027": now - timedelta(seconds=20), "2028": now}
        self.provider.items[-1]["new_second_year_field"] = 1
        for game in self.provider.items:
            game.update(status="finished", score_home=2, score_away=1)
        fetch = self.worker.fetch

        def dated(family, path, params, **kwargs):
            result = fetch(family, path, params, **kwargs)
            return replace(result, collector_received_at=receipts[params["season"]])

        store = self.worker.store
        with patch.object(self.worker, "fetch", dated), patch.object(worker_mod.fixture_results, "datetime") as clock, \
                patch.object(store, "save_matches", wraps=store.save_matches) as save:
            clock.now.return_value = now
            self.read_label("2027/2028")
        expected = {key: receipts[day[:4]] for key, day, _ in GAMES if day >= "2027"}
        self.assertEqual(dict(self.db.execute("SELECT match_key, observed_at FROM ops.independent_fixture_results")), expected)
        self.assertEqual({row["id"]: call.args[0].collector_received_at for call in save.call_args_list
                          for row in call.args[0].rows["core.matches"]}, expected)
        self.assertIn(("match.new_second_year_field",), self.db.execute(
            "SELECT field_path FROM ops.unknown_fields WHERE family='league_matches'").fetchall())

    def test_c1_the_second_source_never_opens_the_next_season_early(self):
        from datetime import date
        from vega.panna.reconcile import reconcile_matches

        def opta(key, day, raw="2027"):
            return dict({k: None for k in ("home_score", "away_score", "home_score_ht", "away_score_ht", "attendance")}, match_id=key, competition="MLS", season_id=2027,
                        season_raw=raw, match_date=day, match_status="Fixture", home_team_id="o_mia", away_team_id="o_sea", home_team="Inter Miami CF", away_team="Seattle Sounders FC")

        def where():
            return dict(self.db.execute(
                """SELECT pm.provider_key, pc.provider_key || ' ' || cs.native_label FROM core.provider_ids pm JOIN core.matches m ON m.id = pm.entity_id
                   JOIN core.competition_seasons cs ON cs.id = m.competition_season_id
                   JOIN core.provider_ids pc ON pc.entity_type = 'competition' AND pc.provider = 'pitchapi' AND pc.entity_id = cs.competition_id
                   WHERE pm.entity_type = 'match' AND pm.provider = 'opta'""").fetchall())

        self.collect(LABELS["split"])
        self.read_days()
        ids = dict(self.db.execute("SELECT provider_key, entity_id FROM core.provider_ids WHERE provider = 'pitchapi' AND entity_type IN ('team', 'competition')").fetchall())
        teams = {"o_mia": ids[CLUBS[0]["id"]], "o_sea": ids[CLUBS[2]["id"]]}
        fixtures = [opta("o_sprint", date(2027, 5, 8)), opta("o_next", date(2027, 9, 4), "2027-2028")]
        with self.db.transaction():
            reconcile_matches(self.db, fixtures, {"MLS": ids[MLS]}, teams, {2027})
        self.assertEqual(where(), {"o_sprint": f"{SPRINT} 2027", "o_next": f"{MLS} 2027/2028"})
        # Before the provider has opened the Sprint Season, its matches wait.
        self.collect(LABELS["split"])
        self.db.execute("DELETE FROM core.competition_seasons")
        self.db.execute("DELETE FROM core.provider_ids WHERE entity_type = 'competition' AND provider_key = %s", (SPRINT,))
        ids = dict(self.db.execute("SELECT provider_key, entity_id FROM core.provider_ids WHERE provider = 'pitchapi' AND entity_type = 'competition'").fetchall())
        clubs = {key: self.db.execute("INSERT INTO core.teams(name) VALUES (%s) RETURNING id", (key,)).fetchone()[0] for key in teams}
        with self.db.transaction():
            _, stats = reconcile_matches(self.db, fixtures[:1], {"MLS": ids[MLS]}, clubs, {2027})
        self.assertEqual((where(), stats["created"], stats["sprint_not_open"]), ({}, 0, 1))
        self.assertEqual(self.editions(), {})


class SprintTableTest(standings.SeasonChangeBase):
    """SportScore's one address for MLS, read for two competitions."""

    def open_sprint(self):
        self.real_league(MLS)
        self.play(OLD := standings.OLD, standings.OPENING)
        self.db.execute("UPDATE core.standings_official o SET basis = (SELECT results FROM core.table_results(%s) r WHERE r.team_id = o.team_id)", (OLD,))
        self.db.execute("INSERT INTO core.competitions(id, name, country_code, kind) VALUES (8950, 'MLS Sprint Season', 'USA', 'league')")
        self.db.execute("INSERT INTO core.provider_ids(entity_type, entity_id, provider, provider_key, is_current) VALUES ('competition', 8950, 'pitchapi', %s, true)", (SPRINT,))
        self.db.execute("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label, is_current) VALUES (8902, 8950, 2027, '2027', true)")
        for clubs in self.conferences.values():
            for club in clubs:
                self.db.execute("INSERT INTO core.team_seasons(competition_season_id, team_id) VALUES (8902, %s)", (club,))
            for n, pairs in enumerate(standings.once_each(clubs)):
                for home, away in pairs:
                    self.fixture(standings.NEW, home, away, standings.KICKOFF + timedelta(days=7 * n))

    def table(self, scope, body, at):
        from vega.sources import sportscore
        with self.db.transaction():
            return sportscore.run(self.db, lambda _url: body, "standings:" + scope, at)

    def seed_widgets(self, at):
        from vega import sources

        result = sources.run_due(self.db, None, at, names={"vega"}, scopes={"sportscore_ids": timedelta(days=1)})
        return result[("vega", "sportscore_ids")]

    def widgets(self):
        return self.db.execute("""SELECT provider_key,entity_id,is_current,xmin::text FROM core.provider_ids
                                  WHERE entity_type='competition' AND provider='sportscore' ORDER BY entity_id""").fetchall()

    def test_shared_widget_belongs_to_mls_before_and_after_reading_the_sprint_table(self):
        from vega.sources import sportscore

        self.open_sprint()
        final = self.served(standings.OLD)
        self.assertEqual(self.seed_widgets(standings.OPENING), "ok")
        seeded = self.widgets()
        self.assertEqual([r[:3] for r in seeded], [(sportscore.LEAGUES[MLS], 8900, True)])
        self.table(SPRINT, self.single(), standings.OPENING)
        self.assertConferences(self.stored())
        self.assertEqual(self.seed_widgets(standings.OPENING + timedelta(days=2)), "ok")
        self.assertEqual(self.widgets(), seeded)
        self.assertEqual(self.served(standings.OLD), final)

    def test_even_a_shared_widget_cannot_be_taken_from_the_wrong_owner(self):
        from vega.sources import sportscore

        self.open_sprint()
        self.db.execute("""INSERT INTO core.provider_ids(entity_type,entity_id,provider,provider_key)
                           VALUES ('competition',8950,'sportscore',%s)""", (sportscore.LEAGUES[MLS],))
        before = self.widgets()
        self.assertEqual(self.seed_widgets(standings.OPENING), "SPORTSCORE_ID_CONFLICT")
        self.assertEqual(self.widgets(), before)

    def test_separate_sprint_widget_gets_its_own_identity(self):
        from vega.sources import sportscore

        self.open_sprint()
        with patch.dict(sportscore.LEAGUES, {SPRINT: "distinct-sprint"}):
            self.assertEqual(self.seed_widgets(standings.OPENING), "ok")
            self.assertEqual([r[:3] for r in self.widgets()],
                             [(sportscore.LEAGUES[MLS], 8900, True), ("distinct-sprint", 8950, True)])

    def test_b1_b2_the_sprint_has_its_conferences_and_mls_2026_keeps_its_final_table(self):
        from vega.sources import SourceError
        self.open_sprint()
        final = self.served(standings.OLD)
        later = standings.KICKOFF + timedelta(days=20)
        for at in (standings.OPENING, later):
            if at == later:
                self.play(standings.NEW, later)
            self.table(SPRINT, self.single(), at)
            self.assertConferences(self.stored())
            with self.assertRaises(SourceError):
                self.table(MLS, self.single(), at)
            self.assertEqual(self.served(standings.OLD), final)
        self.assertEqual({row[4] for row in self.served()}, {2, 3})

    def test_b3_from_july_each_season_has_its_own_table(self):
        self.open_sprint()
        end = datetime(2027, 6, 5, tzinfo=timezone.utc)
        self.play(standings.NEW, end)
        self.table(SPRINT, self.single(), end)
        sprint = self.served()
        clubs = [club for members in self.conferences.values() for club in members]
        self.db.execute("UPDATE core.competition_seasons SET is_current = false WHERE competition_id = 8900")
        self.db.execute("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label, is_current) VALUES (8903, 8900, 2027, '2027/2028', true)")
        kickoff = datetime(2027, 7, 17, 20, tzinfo=timezone.utc)
        for club in clubs:
            self.db.execute("INSERT INTO core.team_seasons(competition_season_id, team_id) VALUES (8903, %s)", (club,))
        for n, pairs in enumerate(standings.once_each(clubs)):
            for home, away in pairs:
                self.db.execute(
                    """INSERT INTO core.matches(season_id, competition_season_id, home_team_id, away_team_id, status, kickoff_at, match_date, source)
                       VALUES (2027, 8903, %s, %s, 'not_started', %s, %s, 'pitchapi')""", (home, away, kickoff + timedelta(days=7 * n), (kickoff + timedelta(days=7 * n)).date()))
        self.play_edition(8903, kickoff + timedelta(days=15))
        body = self.answer(("2027/2028", self.rows(8903, clubs)))
        self.table(MLS, body, kickoff + timedelta(days=15))
        self.assertEqual({(row[0], row[1]) for row in self.served(8903)}, {("sportscore", None)})
        self.assertEqual(len(self.served(8903)), 30)
        # The sprint's own reading meets the new season's table: refused, its two tables stay.
        from vega.sources import SourceError
        with self.assertRaises(SourceError):
            self.table(SPRINT, body, kickoff + timedelta(days=15))
        self.assertEqual(self.served(), sprint)

    def play_edition(self, edition, until):
        self.play(edition, until)


if __name__ == "__main__":
    unittest.main()
