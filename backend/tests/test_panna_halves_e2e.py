"""The half of an Opta event or shot, end to end on PostgreSQL 18 (backend/vega/panna/FAILURE_MODES.md section 21).

Written before the implementation. The files have the columns of the release of 23 December 2026: neither
consolidated file has a period, and `opta_events.parquet` has no event id.

  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres:postgres@127.0.0.1:55517/vega_v2_pannadata_e2e \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_panna_halves_e2e
"""

from datetime import date, timedelta
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    import psycopg
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    psycopg = pa = pq = None

from template_base import fresh, is_disposable_local_dsn  # noqa: E402

DSN = os.environ.get("VEGA_V2_PANNADATA_E2E_DSN") or os.environ.get("VEGA_V2_PANNA_TEST_DSN")
H, A = "ot_h", "ot_a"
GOAL, CARD, OFF, ON, MISS, SAVED = 16, 17, 18, 19, 13, 15
TODAY = date.today()


def write(path, rows, schema):
    names = [n for n, _ in schema]
    pq.write_table(pa.table({n: pa.array([r.get(n) for r in rows], type=t) for n, t in schema}), path)
    assert pq.read_schema(path).names == names
    return path


def events_file(path, rows):
    """rows: (match, type, minute, second, team, player, player on)."""
    text, num = pa.string(), pa.float64()
    return write(path, [
        {"match_id": m, "event_type": kind, "minute": minute, "second": second, "team_id": team,
         "player_id": None if on else player, "player_off_id": player if on else None, "player_on_id": on,
         "competition": "Ligue_1", "season": "2026-2027"}
        for m, kind, minute, second, team, player, on in rows
    ], [("match_id", text), ("event_type", text), ("minute", num), ("second", num), ("team_id", text), ("player_id", text),
        ("player_name", text), ("player_on_id", text), ("player_on_name", text), ("player_off_id", text),
        ("player_off_name", text), ("assist_player_id", text), ("assist_player_name", text),
        ("competition", pa.large_string()), ("season", pa.large_string()), ("sub_reason", text)])


def shots_file(path, rows):
    """rows: (match, event id, minute, second, team, player, type), then the situation, then whether it is an own goal."""
    text, num = pa.string(), pa.float64()
    return write(path, [
        {"match_id": m, "event_id": ev, "minute": minute, "second": second, "team_id": team, "player_id": player,
         "type_id": kind, "is_goal": kind == GOAL, "x": 90.0, "y": 50.0, "xg": 0.2, "situation": how[0] if how else "OpenPlay",
         "body_part": "RightFoot", "is_own_goal": len(how) > 1 and how[1], "is_blocked": False, "competition": "Ligue_1", "season": "2026-2027"}
        for m, ev, minute, second, team, player, kind, *how in rows
    ], [("match_id", text), ("event_id", pa.int64()), ("player_id", text), ("player_name", text), ("team_id", text),
        ("minute", num), ("second", num), ("x", num), ("y", num), ("outcome", num), ("is_goal", pa.bool_()), ("type_id", num),
        ("body_part", text), ("situation", text), ("big_chance", pa.bool_()), ("competition", text), ("season", text),
        ("xg", num), ("goalmouth_y", num), ("goalmouth_z", num), ("xgot", num), ("is_own_goal", pa.bool_()),
        ("is_blocked", pa.bool_()), ("thin_feed", pa.bool_())])


def raw_file(path, rows):
    """rows: (match, event id, type, period, minute, second, team, player). Numbers are doubles, as in events_EPL.parquet."""
    text, num = pa.string(), pa.float64()
    return write(path, [
        {"match_id": m, "event_id": ev, "type_id": kind, "period_id": period, "minute": minute, "second": second,
         "team_id": team, "player_id": player, "x": 50.0, "y": 50.0, "outcome": 1, "qualifier_json": "{}",
         "competition": "Ligue_1", "season": "2026-2027"}
        for m, ev, kind, period, minute, second, team, player in rows
    ], [("match_id", text), ("event_id", num), ("type_id", num), ("player_id", text), ("player_name", text), ("team_id", text),
        ("minute", num), ("second", num), ("x", num), ("y", num), ("end_x", num), ("end_y", num), ("outcome", num),
        ("period_id", num), ("qualifier_json", text), ("competition", pa.large_string()), ("season", pa.large_string())])


def fixtures_file(path, rows):
    """rows: (match, date, home team, away team, score after 90 minutes, half-time score, competition), then the status, then
    the columns of the ground: {venue_id, venue_name, referee_id, referee_name, attendance}."""
    text = pa.string()
    names = ("match_id", "match_date", "match_status", "home_team", "away_team", "home_team_id", "away_team_id", "home_score", "away_score",
             "home_score_ht", "away_score_ht", "competition", "season")
    ground = ("venue_id", "venue_name", "referee_id", "referee_name", "attendance", "venue_neutral")
    return write(path, [
        dict(zip(names, (m, f"{day}Z", more[0] if more else "Played", home, away, home, away, *map(str, score), *(None if v is None else str(v) for v in ht), competition, "2026-2027")))
        | (dict.fromkeys(ground) | (more[1] if len(more) > 1 else {}))
        for m, day, home, away, score, ht, competition, *more in rows
    ], [(name, text) for name in (*names, *ground)])


def figures_file(path, rows):
    """rows: (match, team, player, goals, own goals), then False for a row without minutes or touches, which the import
    leaves out (PN-39). An absent figure is null, as in opta_player_stats.parquet."""
    text, num = pa.string(), pa.float64()
    return write(path, [
        {"match_id": m, "team_id": team, "player_id": player, "player_name": player, "goals": goals, "ownGoals": own,
         "minsPlayed": None if thin else 90.0, "touches": None if thin else 40.0, "position": "Defender",
         "team_formation": seen[1] if len(seen) > 1 else None, "competition": "Ligue_1", "season": "2026-2027"}
        for m, team, player, goals, own, *seen in rows for thin in [seen == [False]]
    ], [("match_id", text), ("team_id", text), ("player_id", text), ("player_name", text), ("position", text), ("minsPlayed", num),
        ("touches", num), ("goals", num), ("ownGoals", num), ("competition", text), ("season", text)]
        + ([("team_formation", text)] if any(len(r) > 6 for r in rows) else []))


def lineups_file(path, rows):
    """rows: (match, team, player, starter, place, minutes)."""
    text, num = pa.string(), pa.float64()
    return write(path, [
        {"match_id": m, "team_id": team, "player_id": player, "player_name": player, "team_position": "home" if team == H else "away",
         "position": "Defender" if starter else "Substitute", "formation_place": place, "shirt_number": 5.0, "is_starter": starter,
         "minutes_played": minutes, "captain": False, "competition": "Ligue_1", "season": "2026-2027"}
        for m, team, player, starter, place, minutes in rows
    ], [("match_id", text), ("team_id", text), ("player_id", text), ("player_name", text), ("team_position", text), ("position", text),
        ("formation_place", num), ("shirt_number", num), ("is_starter", pa.bool_()), ("minutes_played", num), ("captain", pa.bool_()),
        ("competition", text), ("season", text)])


def xmetrics_file(path, rows):
    """rows: (match, team, player, xG, xA)."""
    text, num = pa.string(), pa.float64()
    return write(path, [
        {"match_id": m, "team_id": team, "player_id": player, "player_name": player, "minutes": 90.0, "xg": xg, "npxg": xg, "xa": xa,
         "competition": "Ligue_1", "season": "2026-2027"} for m, team, player, xg, xa in rows
    ], [("match_id", text), ("team_id", text), ("player_id", text), ("player_name", text), ("minutes", num), ("xg", num), ("npxg", num),
        ("xa", num), ("competition", text), ("season", text)])


class ReviewedPeriods(unittest.TestCase):
    def test_an_unknown_side_cannot_identify_a_reviewed_attempt(self):
        from vega.panna.shot_evidence import _reviews, reviewed_period

        reviews = _reviews()
        self.assertTrue(reviews)
        for (match, key), (day, score, shot) in reviews.items():
            fixture = match, 1, 2, date.fromisoformat(day), *score
            side = 1 if shot["side"] == "home" else 2
            attempt = 3, shot["minute"], shot["outcome"], shot["x"], shot["y"], shot["second"]
            self.assertEqual(reviewed_period(fixture, key, side, *attempt), shot["period"])
            missing = list(fixture)
            missing[side] = None
            self.assertIsNone(reviewed_period(missing, key, None, *attempt))


@unittest.skipUnless(DSN and psycopg and pq, "VEGA_V2_PANNADATA_E2E_DSN not set")
class OptaFilesCase(unittest.TestCase):
    """A base with two clubs and their players, and one nightly sync of made files (also test_panna_own_goals_e2e)."""

    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError("Disposable local vega_v2_* database required")

    def setUp(self):
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir, self.run_number = Path(folder.name), 0
        one = lambda *a: self.db.execute(*a).fetchone()[0]  # noqa: E731
        self.db.execute("INSERT INTO core.countries(code) VALUES ('FRA') ON CONFLICT DO NOTHING")
        self.db.execute("INSERT INTO core.seasons(id, label) VALUES (2026, '2026/2027') ON CONFLICT DO NOTHING")
        self.db.execute("SELECT core.ensure_season_partitions(2026)")
        comp = one("INSERT INTO core.competitions(name, country_code, kind) VALUES ('Test League', 'FRA', 'league') RETURNING id")
        self.ed = one("INSERT INTO core.competition_seasons(competition_id, season_id, is_current) VALUES (%s, 2026, true) RETURNING id", (comp,))
        self.key("competition", "Ligue_1", comp)
        self.team = {k: one("INSERT INTO core.teams(name, country_code) VALUES (%s, 'FRA') RETURNING id", (k,)) for k in (H, A)}
        for k, v in self.team.items():
            self.key("team", k, v)
        self.player = {}
        for k in ("h1", "h2", "h3", "h4", "a1", "a2", "a3"):
            self.player[k] = one("INSERT INTO core.players(name, country_code) VALUES (%s, 'FRA') RETURNING id", (k,))
            self.key("player", k, self.player[k])
        self.names = {v: k for k, v in self.player.items()}

    def key(self, kind, key, entity, provider="opta"):
        self.db.execute(
            "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES (%s, %s, %s, %s, true)",
            (kind, provider, key, entity))

    def match(self, key, score=(1, 1), days=10, **extra):
        columns = {"competition_season_id": self.ed, "season_id": 2026, "home_team_id": self.team[H], "away_team_id": self.team[A],
                   "match_date": TODAY - timedelta(days=days), "status": "finished", "source": "opta",
                   "home_score": score[0], "away_score": score[1], **extra}
        mid = self.db.execute(
            f"INSERT INTO core.matches({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))}) RETURNING id",
            tuple(columns.values())).fetchone()[0]
        self.db.execute("INSERT INTO core.match_coverage(season_id, match_id) VALUES (2026, %s) ON CONFLICT DO NOTHING", (mid,))
        self.key("match", key, mid)
        return mid

    def sync(self, **files):
        """One nightly sync of the given files, through the command's own entry point."""
        from vega.panna.sync import run_sync

        self.run_number += 1
        out = self.dir / f"run{self.run_number}"
        out.mkdir()
        made = {"opta_fixtures.parquet": (fixtures_file, files.get("fixtures")), "opta_events.parquet": (events_file, files.get("events")), "opta_shot_events.parquet": (shots_file, files.get("shots")),
                "opta_player_stats.parquet": (figures_file, files.get("figures")), "events_Ligue_1.parquet": (raw_file, files.get("raw")),
                "opta_lineups.parquet": (lineups_file, files.get("lineups")), "opta_xmetrics_bymatch.parquet": (xmetrics_file, files.get("xmetrics"))}
        assets = []
        for name, (make, rows) in made.items():
            if rows is not None:
                p = make(out / name, rows)
                assets.append({"release_tag": "opta-latest", "name": name, "path": str(p), "size": p.stat().st_size,
                               "sha256": None, "updated_at": f"{date(2026, 12, 1) + timedelta(days=self.run_number - 1)}T00:00:00Z"})
        done = run_sync(self.db, assets=assets, scratch_dir=self.dir / f"scratch{self.run_number}", recent_days=60)
        self.assertEqual((done["status"], done["errors"]), ("ok", 0), done)
        return done

    def events(self, mid):
        return [(t, m, p, self.names.get(who)) for t, m, p, who in self.db.execute(
            "SELECT event_type::text, minute, period::text, player_id FROM core.match_events WHERE season_id = 2026 AND match_id = %s ORDER BY seq", (mid,))]

    def settled(self):
        """How many matches of the edition have, by the side credited, the goals of their score."""
        return self.db.execute(
            """SELECT count(*) FROM core.matches m WHERE m.competition_season_id = %s AND (m.home_score, m.away_score) = (
                 SELECT count(*) FILTER (WHERE e.team_id = m.home_team_id), count(*) FILTER (WHERE e.team_id = m.away_team_id)
                 FROM core.match_events e WHERE e.season_id = m.season_id AND e.match_id = m.id AND e.event_type = 'goal' AND e.period IS DISTINCT FROM 'penalties')""",
            (self.ed,)).fetchone()[0]

    def shots(self, mid):
        return {int(k): (n, p) for k, n, p in self.db.execute(
            "SELECT provider_shot_key, shot_no, period::text FROM core.shots WHERE season_id = 2026 AND match_id = %s", (mid,))}

    def state(self, *mids):
        """What a write that changed nothing must leave alone."""
        return self.db.execute(
            """SELECT (SELECT array_agg(xmin::text || ':' || seq ORDER BY match_id, seq) FROM core.match_events WHERE match_id = ANY(%(m)s)),
                      (SELECT array_agg(xmin::text || ':' || shot_no ORDER BY match_id, shot_no) FROM core.shots WHERE match_id = ANY(%(m)s)),
                      (SELECT array_agg(revision ORDER BY id) FROM core.matches WHERE id = ANY(%(m)s)),
                      (SELECT array_agg(v.resource_kind::text || v.resource_id || ':' || v.version ORDER BY v.resource_kind, v.resource_id) FROM ops.resource_versions v)""",
            {"m": list(mids)}).fetchone()


class LineupSides(OptaFilesCase):
    def test_inverted_reports_of_different_phases_do_not_create_an_extra_fixture(self):
        x = self.db.execute
        rows = []
        for i, flag in enumerate(("False", "True")):
            days = 2 + i * 7
            mid = self.match(f"seed{i}", score=(1, 2), home_team_id=self.team[A], away_team_id=self.team[H],
                             home_score_90=1, away_score_90=1, home_score_et=1, away_score_et=2,
                             source="pitchapi", days=days)
            x("DELETE FROM core.provider_ids WHERE provider='opta' AND entity_type='match' AND entity_id=%s", (mid,))
            self.key("match", f"m_aaaaa{i}", mid, provider="pitchapi")
            rows.append((f"remote{i}", TODAY - timedelta(days=days), H, A, (1, 1), (None, None), "Ligue_1",
                         "Played", {"venue_neutral": flag}))
        self.sync(fixtures=rows)
        self.assertEqual(x("""SELECT home_score,away_score,home_score_90,away_score_90
                              FROM core.matches WHERE competition_season_id=%s""", (self.ed,)).fetchall(),
                         [(1, 2, 1, 1)] * 2)
        self.assertEqual(x("""SELECT count(*) FROM ops.identity_review WHERE entity_type='match'
                            AND provider='opta' AND reason='MATCH_LINK_CONFLICT'""").fetchone(), (2,))

    def test_an_inverted_second_leg_does_not_replace_an_earlier_match_with_the_same_score(self):
        x = self.db.execute
        reports, fixtures = [], []
        for i, (neutral, gap) in enumerate((("False", 1), ("True", 1), ("False", 7), ("True", 7))):
            days = 2 + i * 27
            earlier = self.match(f"first{i}", score=(2, 1), source="pitchapi", days=days + gap)
            later = self.match(f"second{i}", score=(1, 2), home_team_id=self.team[A],
                               away_team_id=self.team[H], source="pitchapi", days=days)
            for rank, mid in enumerate((earlier, later)):
                x("DELETE FROM core.provider_ids WHERE provider='opta' AND entity_type='match' AND entity_id=%s", (mid,))
                self.key("match", f"m_leg0{rank}{i}", mid, provider="pitchapi")
            day = TODAY - timedelta(days=days)
            reports.append((f"remote{i}", day, H, A, (2, 1), (None, None), "Ligue_1",
                            "Played", {"venue_neutral": neutral}))
            fixtures.append((earlier, later, day, neutral, gap))
        for _ in range(2):
            self.sync(fixtures=reports)
            for i, (earlier, later, day, neutral, gap) in enumerate(fixtures):
                with self.subTest(neutral=neutral, gap=gap):
                    linked = x("""SELECT entity_id FROM core.provider_ids WHERE provider='opta' AND entity_type='match'
                                  AND provider_key=%s AND is_current""", (f"remote{i}",)).fetchall()
                    self.assertEqual(linked, [(later,)] if neutral == "True" else [])
                    self.assertEqual(x("""SELECT match_date,home_score,away_score FROM core.matches
                                          WHERE id=ANY(%s) ORDER BY match_date""", ([earlier, later],)).fetchall(),
                                     [(day - timedelta(days=gap), 2, 1), (day, 1, 2)])
            self.assertEqual(x("SELECT count(*) FROM core.matches WHERE competition_season_id=%s",
                               (self.ed,)).fetchone(), (8,))

    def test_a_merged_club_keeps_the_lineup_on_the_club_named_by_the_match(self):
        x = self.db.execute
        mid = self.match("merged")
        kept = x("INSERT INTO core.teams(name,country_code) VALUES ('Renamed','FRA') RETURNING id").fetchone()[0]
        x("UPDATE core.teams SET merged_into=%s WHERE id=%s", (kept, self.team[H]))
        self.sync(lineups=[("merged", H, "h1", True, 1, 120), ("merged", A, "a1", True, 1, 120)])
        self.assertEqual(x("""SELECT l.side::text,l.team_id,p.player_id FROM core.lineups l
                JOIN core.lineup_players p USING (season_id,match_id,team_id)
                WHERE l.season_id=2026 AND l.match_id=%s ORDER BY l.side::text""", (mid,)).fetchall(),
                         [("away", self.team[A], self.player["a1"]), ("home", self.team[H], self.player["h1"])])
        for _ in range(2):
            self.sync(figures=[("merged", H, "h1", 1, None, True, "4-3-3"), ("merged", A, "a1", 1, None, True, "4-4-2")])
            self.assertEqual(x("""SELECT l.team_id, l.formation, s.player_id FROM core.lineups l
                    JOIN core.player_match_stats s USING (season_id,match_id,team_id)
                    JOIN core.team_match_stats t USING (season_id,match_id,team_id)
                    WHERE l.season_id=2026 AND l.match_id=%s AND t.period='all' ORDER BY l.side::text""", (mid,)).fetchall(),
                             [(self.team[A], "4-4-2", self.player["a1"]), (self.team[H], "4-3-3", self.player["h1"])])

    def test_only_a_positive_neutral_venue_flag_allows_a_reversed_fixture_link(self):
        x = self.db.execute
        rows, other = [], {}
        for i, flag in enumerate(("False", "unknown", None, "True")):
            days = 5 + i * 7
            actual = self.match(f"seed{i}", score=(1, 2), home_team_id=self.team[A], away_team_id=self.team[H],
                                source="pitchapi", days=days)
            x("DELETE FROM core.provider_ids WHERE provider='opta' AND entity_type='match' AND entity_id=%s", (actual,))
            self.key("match", f"m_aaaaa{i}", actual, provider="pitchapi")
            other[flag] = actual
            rows.append((f"remote{i}", TODAY - timedelta(days=days), H, A, (2, 1), (None, None), "Ligue_1",
                         "Played", {"venue_neutral": flag}))
        self.sync(fixtures=rows)
        for i, (flag, mid) in enumerate(other.items()):
            with self.subTest(neutral=flag):
                matched = x("""SELECT entity_id FROM core.provider_ids WHERE provider='opta' AND entity_type='match'
                               AND provider_key=%s AND is_current""", (f"remote{i}",)).fetchone()
                self.assertEqual(matched == (mid,), flag == "True", (flag, matched, mid))
                self.assertEqual(x("""SELECT count(*) FROM core.matches WHERE competition_season_id=%s
                                     AND match_date=(SELECT match_date FROM core.matches WHERE id=%s)""",
                                   (self.ed, mid)).fetchone(), (1,))
                if flag != "True":
                    self.assertIsNone(matched)
                    self.assertEqual(x("""SELECT candidate_entity_ids FROM ops.identity_review
                          WHERE entity_type='match' AND provider='opta' AND provider_key=%s
                          AND reason='MATCH_LINK_CONFLICT'""", (f"remote{i}",)).fetchone(), ([mid],))

    def test_import_uses_the_two_teams_of_the_fixture_when_a_source_has_them_in_reverse_order(self):
        swapped = self.match("swapped", home_team_id=self.team[A], away_team_id=self.team[H])
        ordinary = self.match("ordinary", days=4)
        lineups = [(key, team, player, True, 1, 120)
                   for key in ("swapped", "ordinary") for team, player in [(H, "h1"), (A, "a1")]]
        self.sync(lineups=lineups)
        def sheet(mid):
            return self.db.execute("""SELECT l.side::text,l.team_id,p.player_id FROM core.lineups l
                JOIN core.lineup_players p USING (season_id,match_id,team_id)
                WHERE l.season_id=2026 AND l.match_id=%s ORDER BY l.side::text""", (mid,)).fetchall()
        self.assertEqual(sheet(ordinary), [("away", self.team[A], self.player["a1"]), ("home", self.team[H], self.player["h1"])])
        self.assertEqual(sheet(swapped), [("away", self.team[H], self.player["h1"]), ("home", self.team[A], self.player["a1"])])


class InterruptedReplay(OptaFilesCase):
    def test_incomplete_scans_never_replace_a_family(self):
        from unittest.mock import patch
        from vega.panna import ownership, sync

        mid = self.match("om")
        self.sync(events=[("om", "goal", 10, 0, H, "h1", None), ("om", "goal", 51, 0, A, "a1", None)],
                  shots=[("om", 1, 10, 0, H, "h1", GOAL), ("om", 2, 51, 0, A, "a1", GOAL)],
                  raw=[("om", 1, GOAL, 1, 10, 0, H, "h1"), ("om", 2, GOAL, 2, 51, 0, A, "a1")])
        files = self.dir / "run1"
        stream = ownership._iter_parquet_filtered_batches

        def interrupted(*args):
            for _, cols in stream(*args):
                yield 1, {key: values[:1] for key, values in cols.items()}
                raise OSError("read interrupted")

        def replay(kind, remote=False, dry=False):
            return ownership._replay_opta_match_facts_from_parquets(
                self.db, [(2026, mid, "om")], replay_actions=kind == "actions", replay_events=kind == "events",
                replay_shots=kind == "shots", allow_remote=remote, dry_run=dry,
                scratch_dir=self.dir if remote else files)

        for kind, asset in (("events", "opta_events.parquet"), ("actions", "events_Ligue_1.parquet"),
                            ("shots", "opta_shot_events.parquet")):
            for remote in (False, True):
                with self.subTest(kind=kind, remote=remote):
                    before = self.state(mid), self.events(mid), self.shots(mid)
                    visit = [{"name": asset, "release_tag": "opta-latest"}]
                    with patch.object(ownership, "discover_github_assets", return_value=visit), \
                            patch.object(sync, "_materialize_ephemeral", return_value=(files / asset, False)) as fetch, \
                            patch.object(ownership, "_iter_parquet_filtered_batches", side_effect=interrupted) as scan:
                        preview = replay(kind, remote, dry=True)
                        done = replay(kind, remote)
                    self.assertTrue(scan.called)
                    self.assertEqual(fetch.called, remote)
                    self.assertEqual((self.state(mid), self.events(mid), self.shots(mid)), before)
                    for result in (preview, done):
                        self.assertEqual(result[f"replayed_{kind}_mids"], set())
        for _ in range(2):
            self.assertEqual(replay("events")["replayed_events_mids"], {mid})
            self.assertEqual([event[1] for event in self.events(mid)], [10, 51])


class OptaHalvesTest(OptaFilesCase):
    # Modelled on Brentford-Liverpool, 17 October 2026: a red card at 52 in a first half that ran to 55.
    EVENTS = [
        ("om", "goal", 30, 5, H, "h1", None), ("om", "substitution", 45, 0, A, "a1", "a2"), ("om", "yellow_card", 45, 40, H, "h2", None),
        ("om", "goal", 47, 10, A, "a2", None), ("om", "yellow_card", 48, 0, A, "a3", None), ("om", "red_card", 52, 30, H, "h3", None),
        ("om", "yellow_card", 61, 0, H, "h4", None),
    ]
    SHOTS = [
        ("om", 101, 30, 5, H, "h1", GOAL), ("om", 102, 45, 20, A, "a2", MISS), ("om", 103, 47, 10, A, "a2", GOAL),
        ("om", 104, 48, 0, H, "h1", SAVED), ("om", 105, 52, 0, H, "h1", MISS), ("om", 106, 70, 0, A, "a2", MISS),
    ]
    RAW = [
        ("om", 101, GOAL, 1, 30, 5, H, "h1"), ("om", 1, CARD, 1, 45, 40, H, "h2"), ("om", 2, CARD, 1, 48, 0, A, "a3"),
        ("om", 104, SAVED, 1, 48, 0, H, "h1"), ("om", 105, MISS, 1, 52, 0, H, "h1"), ("om", 3, CARD, 1, 52, 30, H, "h3"),
        ("om", 4, OFF, 2, 45, 0, A, "a1"), ("om", 5, ON, 2, 45, 0, A, "a2"), ("om", 102, MISS, 2, 45, 20, A, "a2"),
        ("om", 103, GOAL, 2, 47, 10, A, "a2"), ("om", 6, CARD, 2, 61, 0, H, "h4"), ("om", 106, MISS, 2, 70, 0, A, "a2"),
    ]
    SETTLED = [
        ("goal", 30, "first_half", "h1"), ("yellow_card", 45, "first_half", "h2"), ("yellow_card", 48, "first_half", "a3"),
        ("red_card", 52, "first_half", "h3"), ("substitution", 45, "second_half", "a1"), ("goal", 47, "second_half", "a2"),
        ("yellow_card", 61, "second_half", "h4"),
    ]
    SETTLED_SHOTS = {101: (1, "first_half"), 102: (2, "second_half"), 103: (3, "second_half"), 104: (4, "first_half"),
                     105: (5, "first_half"), 106: (6, "second_half")}

    def test_one_sync_settles_both_halves_and_orders_the_events(self):
        """PN-124, PN-127: the raw file, loaded last, corrects both directions in the same sync."""
        mid = self.match("om")
        self.sync(events=self.EVENTS, shots=self.SHOTS, raw=self.RAW)
        self.assertEqual(self.events(mid), self.SETTLED)
        self.assertEqual(self.shots(mid), self.SETTLED_SHOTS)
        seqs = [r[0] for r in self.db.execute("SELECT seq FROM core.match_events WHERE match_id = %s ORDER BY seq", (mid,))]
        self.assertEqual(seqs, list(range(1, 8)))

    def test_without_the_raw_file_the_half_is_unknown_from_45_to_60(self):
        """PN-123, PN-134: NULL, never a guess, but the half-time change and the late card are certain; the raw file settles the rest."""
        mid = self.match("om")
        self.sync(events=[*self.EVENTS, ("om", "yellow_card", 60, 0, H, "h1", None)], shots=self.SHOTS)
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(mid)],
                         [(30, "first_half"), (45, None), (45, "second_half"), (47, None), (48, None), (52, None), (60, "second_half"), (61, "second_half")])
        self.assertEqual({k: p for k, (_n, p) in self.shots(mid).items()},
                         {101: "first_half", 102: None, 103: None, 104: None, 105: None, 106: "second_half"})
        self.sync(raw=self.RAW)
        self.assertEqual([e for e in self.events(mid) if e[1] != 60], self.SETTLED)
        self.assertEqual(self.shots(mid), self.SETTLED_SHOTS)

    def test_a_reload_keeps_the_settled_halves(self):
        """PN-126: the next night the consolidated files change and the raw file does not."""
        mid = self.match("om")
        self.sync(events=self.EVENTS, shots=self.SHOTS, raw=self.RAW)
        more = ("om", "yellow_card", 80, 0, A, "a1", None)
        self.sync(events=[*self.EVENTS, more], shots=self.SHOTS)
        self.assertEqual(self.events(mid), [*self.SETTLED, ("yellow_card", 80, "second_half", "a1")])
        self.assertEqual({k: p for k, (_n, p) in self.shots(mid).items()}, {k: p for k, (_n, p) in self.SETTLED_SHOTS.items()})

    def check_shot_reload(self, mid, shots):
        before = self.state(mid)
        self.sync(shots=shots)
        self.assertEqual(self.state(mid), before)

    def test_shots_arriving_after_the_raw_file_recover_only_proven_periods(self):
        """A merge or a partial reload can leave a match's actions in place before its shots arrive."""
        mid = self.match("final", score=(0, 0), home_penalty_score=2, away_penalty_score=4)
        other = self.match("other", score=(0, 0))
        shots = [
            ("final", 100, 47, 4, H, "h1", MISS), ("final", 101, 48, 7, H, "h2", SAVED),
            ("final", 102, 91, 21, A, "a1", MISS), ("final", 103, 95, 33, H, "h1", SAVED),
            ("final", 104, 100, 40, A, "a2", MISS), ("final", 105, 114, 22, H, "h1", MISS),
            ("final", 106, 121, 21, A, "a2", SAVED, "Penalty"),
            ("final", 107, 93, 34, A, "a2", MISS), ("final", 108, 94, 7, H, "h1", MISS),
            ("other", 100, 47, 4, H, "h1", MISS),
        ]
        raw = [(m, key, kind, half, minute, second, team, player)
               for (m, key, minute, second, team, player, kind, *_), half in zip(shots, (1, 2, 3, 2, 3, 4, 5))]
        self.sync(raw=raw + [
            ("final", 107, MISS, 3, 93, 34, A, "a1"),  # different shooter
            ("final", 108, MISS, 3, 94, 7, H, "h1"), ("final", 108, MISS, 2, 94, 7, H, "h1"),
        ])
        self.sync(shots=shots)
        expected = {100: "first_half", 101: "second_half", 102: "extra_time", 103: "second_half",
                    104: "extra_time", 105: "extra_time", 106: "penalties", 107: None, 108: None}
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()}, expected)
        self.assertEqual(self.shots(other)[100][1], None)
        self.db.execute("UPDATE core.shots SET period=NULL WHERE season_id=2026 AND match_id=%s AND provider_shot_key='102'", (mid,))
        self.sync(shots=shots)
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()}, expected)
        self.check_shot_reload(mid, shots)

    def test_raw_period_does_not_follow_a_reused_event_number(self):
        mid = self.match("final", score=(0, 0), home_penalty_score=2, away_penalty_score=4)
        shots = [("final", key, 93, 30, H, "h1", MISS) for key in range(1, 7)]
        raw = [
            ("final", 1, MISS, 3, 93, 30, H, "h2"),  # other player
            ("final", 2, MISS, 3, 93, 30, A, "h1"),  # other team
            ("final", 3, MISS, 3, 94, 30, H, "h1"),  # different clock
            ("final", 4, MISS, 3, 93, 30, H, "h1"), ("final", 4, MISS, 2, 93, 30, H, "h1"),
            ("final", 5, MISS, 3, 93, 30, H, "h1"),
            ("final", 6, GOAL, 3, 93, 30, H, "h1"),  # different outcome
        ]
        self.sync(shots=shots, raw=raw)
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()},
                         {1: None, 2: None, 3: None, 4: None, 5: "extra_time", 6: None})

    def test_reload_checks_the_shot_again_when_a_settled_key_is_reused(self):
        mid = self.match("final", score=(0, 0), home_penalty_score=2, away_penalty_score=4)
        shots = [("final", key, 93, key, H, "h1", MISS) for key in range(1, 6)]
        raw = [("final", key, MISS, 3, 93, key, H, "h1") for key in range(1, 6)]
        self.sync(shots=shots, raw=raw)
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()}, dict.fromkeys(range(1, 6), "extra_time"))
        changed = [("final", 1, 93, 1, H, "h2", MISS), ("final", 2, 93, 2, A, "h1", MISS),
                   ("final", 3, 94, 3, H, "h1", MISS), ("final", 4, 93, 4, H, "h1", GOAL), shots[-1]]
        self.sync(shots=changed)
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()},
                         {1: None, 2: None, 3: None, 4: None, 5: "extra_time"})
        # A later file can put the true shot back even if the raw file never changes.
        self.sync(shots=shots)
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()}, dict.fromkeys(range(1, 6), "extra_time"))
        self.check_shot_reload(mid, shots)

    def test_a_joined_match_cannot_recover_the_half_of_a_different_shot_at_the_same_minute(self):
        mid = self.match("om", score=(0, 0))
        old = self.match("old", days=11)
        self.key("match", "pitch-om", mid, provider="pitchapi")
        self.db.execute("INSERT INTO core.match_redirects(old_match_id,match_id) VALUES (%s,%s)", (old, mid))
        shots = [("om", 1, 47, 2, H, "h1", MISS)]
        self.sync(shots=shots, raw=[("om", 1, MISS, 1, 47, 2, H, "h1")])
        self.assertEqual(self.shots(mid)[1][1], "first_half")
        for key, sec in ((1, 19), (7, 2)):
            with self.subTest(key=key, second=sec):
                self.sync(shots=[("om", key, 47, sec, H, "h1", MISS)])
                self.assertIsNone(self.shots(mid)[key][1])
            self.sync(shots=shots)
            self.assertEqual(self.shots(mid)[1][1], "first_half")
        self.check_shot_reload(mid, shots)

    def test_a_reviewed_historical_shot_survives_a_full_reload_without_raw_actions(self):
        from vega.panna.ingest import load_shot_events
        import pyarrow.parquet as pq

        key = "4cw5oqbgauof9nl4rw7t50v10"
        mid = self.match(key, match_date=date(2021, 8, 14), score=(1, 3))
        path = self.dir / "opta_shot_events.parquet"
        event = 2318549551

        def replay(second, x):
            shots_file(path, [(key, event, 46, second, H, "h1", SAVED)])
            data = pq.read_table(path)
            for name, value in (("x", x), ("y", 29.6)):
                data = data.set_column(data.schema.get_field_index(name), name, pa.array([value]))
            pq.write_table(data, path)
            load_shot_events(self.db, path)
            return self.shots(mid)[event][1]

        self.assertEqual(replay(34, 94.2), "first_half")
        before = self.state(mid)
        self.assertEqual(replay(34, 94.2), "first_half")
        self.assertEqual(self.state(mid), before)
        self.assertIsNone(replay(35, 94.2))
        self.assertIsNone(replay(34, 93.0))
        self.assertEqual(replay(34, 94.2), "first_half")
        old = self.match("old", days=11)
        self.key("match", "pitch-final", mid, provider="pitchapi")
        self.db.execute("INSERT INTO core.match_redirects(old_match_id,match_id) VALUES (%s,%s)", (old, mid))
        for sec, x in ((35, 94.2), (34, 93.0)):
            with self.subTest(sec=sec, x=x):
                self.assertEqual(replay(34, 94.2), "first_half")
                self.assertIsNone(replay(sec, x))

    def test_replay_of_a_new_shot_checks_stored_nonshot_actions_with_its_key(self):
        import pyarrow.parquet as pq
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets

        key, event = "4cw5oqbgauof9nl4rw7t50v10", 2318549551
        mid = self.match(key, match_date=date(2021, 8, 14), score=(1, 3))
        from vega.panna.ingest import load_match_actions
        raw = raw_file(self.dir / "events_Ligue_1.parquet", [(key, event, 1, 1, 46, 34, H, "h1")])
        self.assertEqual(load_match_actions(self.db, raw), (1, 1))
        path = self.dir / "opta_shot_events.parquet"
        shots_file(path, [(key, event, 46, 34, H, "h1", SAVED)])
        data = pq.read_table(path)
        for name, value in (("x", 94.2), ("y", 29.6)):
            data = data.set_column(data.schema.get_field_index(name), name, pa.array([value]))
        pq.write_table(data, path)
        for _ in range(2):
            done = _replay_opta_match_facts_from_parquets(
                self.db, [(2026, mid, key)], replay_actions=False, replay_shots=True,
                opta_shot_events_path=path, allow_remote=False)
            self.assertEqual(done["replayed_shots_mids"], {mid})
            self.assertEqual(self.shots(mid), {event: (1, None)})

    def test_a_reviewed_shot_must_still_match_when_the_game_has_other_actions(self):
        from vega.panna.ingest import load_match_actions, load_shot_events
        import pyarrow.parquet as pq

        key, event = "4cw5oqbgauof9nl4rw7t50v10", 2318549551
        mid = self.match(key, match_date=date(2021, 8, 14), score=(1, 3))
        path = self.dir / "opta_shot_events.parquet"

        def replay(second, x):
            shots_file(path, [(key, event, 46, second, H, "h1", SAVED)])
            data = pq.read_table(path)
            for name, value in (("x", x), ("y", 29.6)):
                data = data.set_column(data.schema.get_field_index(name), name, pa.array([value]))
            pq.write_table(data, path)
            load_shot_events(self.db, path)
            return self.shots(mid)[event][1]

        self.sync(raw=[(key, 7, CARD, 1, 8, 2, H, "h1")])
        for sec, x in ((35, 94.2), (34, 93.0)):
            with self.subTest(sec=sec, x=x):
                self.assertEqual(replay(34, 94.2), "first_half")
                self.assertIsNone(replay(sec, x))
        # A rolling sync skips settled seasons. Use the complete historical loader.
        old = self.match("old", days=11)
        self.key("match", "pitch-final", mid, provider="pitchapi")
        self.db.execute("INSERT INTO core.match_redirects(old_match_id,match_id) VALUES (%s,%s)", (old, mid))
        self.assertEqual(replay(34, 94.2), "first_half")
        path_raw = raw_file(self.dir / "events_Ligue_1.parquet", [(key, event, 1, 1, 46, 34, H, "h1")])
        self.assertEqual(load_match_actions(self.db, path_raw), (1, 1))
        self.assertIsNone(replay(34, 94.2))

    def test_the_same_raw_action_and_shot_agree_in_any_import_order(self):
        mid = self.match("om", score=(0, 0))
        shots = [("om", k, 47, sec, H, "h1", MISS) for k, sec in enumerate((19, None, 0, 2, 2), 1)]
        raw = [("om", k, MISS, 1, 47, 2, H, "h1") for k in range(1, 6)]
        raw.append(("om", 5, 1, 2, 47, 2, H, "h1"))  # a pass shares one identifier
        expected = {1: None, 2: "first_half", 3: None, 4: "first_half", 5: None}
        for stage, files in enumerate((dict(shots=shots, raw=raw), dict(shots=shots), dict(raw=raw))):
            self.sync(**files)
            with self.subTest(stage=stage):
                self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()}, expected)

    def test_a_raw_file_cannot_use_an_id_that_also_belongs_to_a_pass(self):
        from vega.panna.halves import repair_opta_halves

        mid = self.match("om", score=(0, 0))
        self.sync(shots=[("om", i, 47, i, H, "h1", MISS) for i in range(1, 4)])
        path = raw_file(self.dir / "events_Ligue_1.parquet", [
            ("om", 1, 1, 1, 46, 1, H, "h1"), ("om", 1, MISS, 1, 47, 1, H, "h1"),
            ("om", 2, MISS, 2, 47, 2, H, "h1"), ("om", 2, 1, 2, 48, 2, H, "h1"),
            ("om", 3, MISS, 2, 47, 3, H, "h1")])
        self.assertEqual(repair_opta_halves(self.db, [path], dry_run=True)["shots"], 1)
        repair_opta_halves(self.db, [path])
        self.assertEqual(self.shots(mid), {1: (1, None), 2: (2, None), 3: (3, "second_half")})
        self.assertEqual(repair_opta_halves(self.db, [path])["shots"], 0)

    def test_a_missing_second_is_not_a_move_back_to_the_start_of_the_minute(self):
        mid = self.match("om", score=(0, 0))
        self.sync(shots=[("om", 1, 47, 42, H, "h1", MISS), ("om", 2, 47, None, A, "a1", SAVED)])
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()}, {1: None, 2: None})

    def test_a_partial_action_file_keeps_the_halves_proven_by_the_shots_file(self):
        mid = self.match("om", score=(0, 0))
        shots = [("om", 1, 49, 1, H, "h1", MISS), ("om", 2, 46, 2, A, "a1", MISS)]
        raw = [("om", 3, CARD, 1, 8, 2, H, "h1")]
        self.sync(shots=shots, raw=raw)
        expected = {1: (2, "first_half"), 2: (1, "second_half")}
        self.assertEqual(self.shots(mid), expected)
        self.sync(shots=shots)
        self.sync(raw=raw)
        self.assertEqual(self.shots(mid), expected)
        # A newer explicit action for this exact attempt still supersedes the earlier order.
        self.sync(raw=[*raw, ("om", 1, MISS, 2, 49, 1, H, "h1")])
        self.assertEqual(self.shots(mid)[1][1], "second_half")

    def test_a_stored_action_changed_by_an_ownership_replay_wins_on_reload(self):
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets

        mid = self.match("om", score=(0, 0))
        shots = [("om", 1, 47, 2, H, "h1", MISS)]
        self.sync(shots=shots, raw=[("om", 1, MISS, 1, 47, 2, H, "h1")])
        self.assertEqual(self.shots(mid)[1][1], "first_half")
        raw_file(self.dir / "events_Ligue_1.parquet", [("om", 1, MISS, 2, 47, 2, H, "h1")])
        result = _replay_opta_match_facts_from_parquets(
            self.db, [(2026, mid, "om")], replay_actions=True, replay_events=False,
            replay_shots=False, allow_remote=False, opta_actions_dir=self.dir)
        self.assertEqual(result["replayed_actions_mids"], {mid})
        self.sync(shots=shots)
        self.assertEqual(self.shots(mid)[1][1], "second_half")

    def test_shot_repairs_need_one_attempt_on_each_side_of_the_key(self):
        from vega.panna.ingest import repair_shot_coords, repair_shot_situations

        match = self.match("om", score=(0, 0))
        control = self.match("other", days=11, score=(0, 0))
        stored = [("om", key, minute, 0, H, "h1", MISS) for minute, key in enumerate((1, 1, 2, 2, 3, 4), 1)]
        self.sync(shots=[*stored, ("other", 1, 8, 0, A, "a1", MISS)])
        # 1 repeats in both places, 2 only in storage, 3 and 4 only in the file
        # (4 has equal values). The same id on another match is independent.
        penalties = [("om", key, minute, 0, H, "h1", MISS, "Penalty")
                     for minute, key in enumerate((1, 2, 3, 4, 4), 2)]
        incoming = [stored[0], stored[4], *penalties, ("other", 1, 8, 0, A, "a1", MISS, "Penalty")]
        path = shots_file(self.dir / "repair.parquet", incoming)
        data = pq.read_table(path)
        pq.write_table(data.set_column(data.schema.get_field_index("x"), "x",
                                       pa.array([90., 90.] + [88.5] * 6)), path)
        before = self.state(match)[:3]
        for repair in (repair_shot_coords, repair_shot_situations):
            held = self.state(match, control)
            preview = repair(self.db, path, calc_conn=self.db, dry_run=True)
            self.assertEqual(self.state(match, control), held)
            applied = repair(self.db, path, calc_conn=self.db)
            for result in (preview, applied):
                with self.subTest(repair=repair.__name__, preview=result["dry_run"]):
                    self.assertEqual((result["matches_updated"], result["rows_updated"]), (1, 1))
            self.assertEqual(repair(self.db, path, calc_conn=self.db)["rows_updated"], 0)
        self.assertEqual(self.state(match)[:3], before)
        self.assertEqual(self.db.execute(
            "SELECT x, situation FROM core.shots WHERE season_id=2026 AND match_id=%s", (control,)
        ).fetchall(), [(94., "penalty")])

    def test_retired_shot_aliases_must_agree_and_repair_only_the_selected_season(self):
        from vega.panna.ingest import _STORED_SHOT_DUPLICATES, repair_shot_situations

        match = self.match("old", score=(0, 0))
        shots = [("old", key, key, 0, H, "h1", MISS) for key in (1, 2)]
        self.sync(shots=shots)
        run = self.db.execute
        run("UPDATE core.provider_ids SET is_current=false WHERE entity_type='match' AND provider_key='old'")
        run("""INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
               VALUES ('match', 'opta', 'alias', %s, false)""", (match,))
        path = shots_file(self.dir / "repair.parquet", [
            (*shots[0], "Penalty"), (*shots[1], "Penalty"),
            ("alias", *shots[0][1:], "Corner"), ("alias", *shots[1][1:], "Penalty")])
        run("INSERT INTO core.seasons(id,label) VALUES (2027,'2027/2028') ON CONFLICT DO NOTHING")
        run("SELECT core.ensure_season_partitions(2027)")
        root = run("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + _STORED_SHOT_DUPLICATES, (2026, [match])).fetchone()[0][0]["Plan"]
        self.assertEqual(root["Temp Written Blocks"], 0)
        nodes = [root]
        while nodes:
            node = nodes.pop()
            nodes.extend(node.get("Plans", []))
            if node.get("Relation Name") and node["Actual Loops"]:
                self.assertTrue(node["Relation Name"].endswith("2026"), node)
                self.assertLessEqual(node["Actual Rows"], 2)
        for preview in (True, False):
            report = repair_shot_situations(self.db, path, calc_conn=self.db, dry_run=preview)
            self.assertEqual(report["rows_updated"], 1)
        self.assertEqual(run(
            "SELECT situation FROM core.shots WHERE season_id=2026 AND match_id=%s ORDER BY shot_no", (match,)
        ).fetchall(), [("regular_play",), ("penalty",)])
        self.assertEqual(run(
            "SELECT reason FROM ops.identity_review WHERE provider_key=%s", (f"retired_shot_situation_conflict:{match}",)
        ).fetchone(), ("CONFLICTING_RETIRED_SHOT_SITUATION",))

    def test_reused_attempts_cannot_inherit_a_period_or_hide_extra_time(self):
        mid = self.match("om", score=(1, 0))
        shots = [("om", 1, 47, 2, H, "h1", MISS), ("om", 2, 47, 5, H, "h2", MISS),
                 ("om", 3, 93, 2, H, "h1", MISS), ("om", 4, 48, 1, A, "a1", MISS)]
        raw = [(m, key, kind, half, minute, second, team, player)
               for (m, key, minute, second, team, player, kind), half in zip(shots, (1, 1, 3, 2))]
        self.sync(shots=shots, raw=raw)
        self.assertEqual(self.shots(mid)[3][1], "extra_time")
        # Same id and minute. Changed outcome, no player and different location, changed player, changed second.
        self.sync(shots=[("om", 1, 47, 2, H, "h1", SAVED), ("om", 2, 47, 5, H, "unknown", MISS),
                         ("om", 3, 93, 2, H, "h2", MISS), ("om", 4, 48, 19, A, "a1", MISS)])
        self.assertEqual({k: p for k, (_, p) in self.shots(mid).items()}, dict.fromkeys(range(1, 5)))

    def test_historical_order_requires_the_same_attempt_and_unique_keys_in_the_whole_file(self):
        keys = ("same", "other", "duplicate", "outcome")
        ids = [self.match(key, days=i+1, score=(0, 0)) for i, key in enumerate(keys)]
        first = [(m, 1, 49, 1, H, "h1", MISS) for m in keys]
        self.sync(shots=first)
        self.db.execute("UPDATE core.matches SET match_date=match_date-400 WHERE id=ANY(%s)", (ids,))
        self.sync(shots=[first[0], ("other", 1, 49, 1, A, "a1", GOAL), first[2],
                         ("outcome", 1, 49, 1, H, "h1", SAVED),
                         *((m, 3, 46, 3, A, "a1", MISS) for m in keys), ("duplicate", 1, 70, 2, A, "a1", MISS)])
        self.assertEqual([self.shots(mid)[1][1] for mid in ids], ["first_half", None, None, None])

    def test_archived_order_uses_available_outcome_fields_and_checks_the_clock(self):
        from vega.panna.halves import settle_shots_by_order
        import pyarrow.parquet as pq

        mid = self.match("om", score=(0, 0))
        shots = [("om", 1, 49, 1, H, "h1", MISS), ("om", 2, 49, 2, H, "h2", MISS)]
        self.sync(shots=shots)
        path = self.dir / "opta_shot_events.parquet"
        shots_file(path, [shots[0], ("om", 2, 49, 8, H, "h2", MISS), ("om", 3, 46, 1, A, "a1", MISS)])
        data = pq.read_table(path)
        pq.write_table(data.drop(["is_goal", "type_id"]), path)
        with self.subTest(outcome="unknown"):
            self.assertEqual(settle_shots_by_order(self.db, path)["shots"], 0)
        pq.write_table(data.drop(["is_goal"]), path)
        self.assertEqual(settle_shots_by_order(self.db, path)["shots"], 1)
        self.assertEqual(self.shots(mid), {1: (1, "first_half"), 2: (2, None)})
        self.assertEqual(settle_shots_by_order(self.db, path)["shots"], 0)

    def test_duplicate_shot_ids_cannot_share_one_raw_period_or_one_order_hint(self):
        one = self.match("one", score=(0, 0))
        two = self.match("two", score=(0, 0), days=11)
        three = self.match("three", score=(0, 0), days=12)
        shots = [("one", 1, 47, 2, H, "h1", MISS), ("one", 1, 47, 8, H, "h1", MISS),
                 ("two", 2, 49, 1, H, "h1", MISS), ("two", 2, 46, 21, A, "a1", MISS),
                 ("three", 1, 47, 2, H, "h1", MISS)]
        raw = [("one", 1, MISS, 1, 47, 2, H, "h1"), ("three", 1, MISS, 2, 47, 2, H, "h1")]

        def periods():
            return self.db.execute("""SELECT match_id, period::text FROM core.shots WHERE season_id=2026
                                      AND match_id=ANY(%s) ORDER BY match_id, shot_no""", ([one, two, three],)).fetchall()
        expected = [(one, None)] * 2 + [(two, None)] * 2 + [(three, "second_half")]
        self.sync(shots=shots, raw=raw)
        self.assertEqual(periods(), expected)
        self.sync(shots=shots)
        self.assertEqual(periods(), expected)
        self.db.execute("UPDATE core.matches SET match_date=match_date-400")
        # A truncated file leaves one occurrence of an ID which the stored fixture uses twice.
        self.sync(shots=[shots[2], ("two", 3, 46, 21, H, "h1", MISS)])
        self.assertEqual(periods(), expected)

    def test_archive_order_does_not_time_a_different_shot_with_the_same_number(self):
        mid = self.match("old", score=(0, 0))
        shots = [("old", 1, 46, 1, H, "h1", MISS), ("old", 2, 47, 21, A, "a1", MISS)]
        self.sync(shots=shots)
        self.assertEqual(self.shots(mid), {1: (1, None), 2: (2, None)})
        self.db.execute("UPDATE core.matches SET match_date=match_date-400 WHERE id=%s", (mid,))
        self.sync(shots=[("old", 1, 49, 1, H, "h1", MISS), shots[1]])
        self.assertEqual(self.shots(mid), {1: (1, None), 2: (2, "second_half")})

    def test_a_reload_drops_an_old_guess_when_no_raw_action_backs_it(self):
        """PN-126: before this section every row of the window held a guess."""
        mid = self.match("om")
        self.db.execute(
            """INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period, player_id)
               VALUES (2026, %s, %s, 1, 'red_card', 52, 'second_half', %s)""", (mid, self.team[H], self.player["h3"]))
        self.sync(events=[("om", "red_card", 52, 30, H, "h3", None)])
        self.assertEqual(self.events(mid), [("red_card", 52, None, "h3")])

    def test_the_same_minute_in_both_halves(self):
        """PN-125: by player first; the printed minute one above the clock; the same player twice, or a card at the break, unknown."""
        mid = self.match("om", score=(1, 1))
        self.sync(
            events=[("om", "yellow_card", 47, 0, H, "h1", None), ("om", "yellow_card", 47, 0, H, "h2", None),
                    ("om", "substitution", 46, 0, A, "a1", "a2"), ("om", "yellow_card", 50, 0, A, "a3", None),
                    ("om", "yellow_card", 49, 0, H, "h3", None)],
            raw=[("om", 1, CARD, 1, 47, 5, H, "h1"), ("om", 2, CARD, 2, 47, 9, H, "h2"), ("om", 3, OFF, 2, 45, 0, A, "a1"),
                 ("om", 4, ON, 2, 45, 0, A, "a2"), ("om", 5, CARD, 1, 50, 1, A, "a3"), ("om", 6, CARD, 2, 50, 1, A, "a3"),
                 ("om", 7, CARD, 10, 49, 0, H, "h3")])
        self.assertEqual({(who, m): p for _t, m, p, who in self.events(mid)},
                         {("h1", 47): "first_half", ("h2", 47): "second_half", ("a1", 46): "second_half", ("a3", 50): None, ("h3", 49): None})

    def test_the_shoot_out_and_extra_time(self):
        """PN-124, PN-130: a kick leaves the match's shots and its xG; extra time needs no score to be known."""
        mid = self.match("om", score=(1, 1), home_penalty_score=4, away_penalty_score=3)
        shots = [("om", 1, 50, 0, H, "h1", GOAL), ("om", 2, 104, 0, A, "a1", GOAL), ("om", 3, 120, 0, H, "h2", GOAL)]
        self.sync(shots=shots)
        self.assertEqual(self.shots(mid)[3][1], "extra_time")
        self.db.execute("DELETE FROM ops.dirty_scopes")
        self.sync(raw=[("om", 1, GOAL, 2, 50, 0, H, "h1"), ("om", 2, GOAL, 3, 104, 0, A, "a1"), ("om", 3, GOAL, 5, 120, 0, H, "h2")])
        self.assertEqual({k: p for k, (_n, p) in self.shots(mid).items()}, {1: "second_half", 2: "extra_time", 3: "penalties"})
        queued = {r[0] for r in self.db.execute("SELECT team_id FROM ops.dirty_scopes WHERE scope_kind = 'team_season'")}
        self.assertEqual(queued, set(self.team.values()))

    def test_another_source_keeps_its_own_period(self):
        """PN-128: PitchAPI's events and shots carry their own half."""
        mid = self.match("om")
        self.sync(events=self.EVENTS, shots=self.SHOTS)
        self.db.execute("UPDATE ops.family_provenance SET provider = 'pitchapi' WHERE match_id = %s", (mid,))
        before = self.state(mid)
        self.sync(raw=self.RAW)
        self.assertEqual(self.state(mid)[:2], before[:2])

    def test_the_repair_counts_then_corrects_then_writes_nothing(self):
        """PN-130, PN-131: old rows as production holds them; one match has no raw file."""
        from vega.panna.halves import repair_opta_halves

        mid, bare, clean = self.match("om"), self.match("bare", days=400), self.match("clean", days=401)
        self.sync(events=[*self.EVENTS, ("bare", "red_card", 52, 0, H, "h3", None), ("clean", "yellow_card", 20, 0, H, "h1", None)],
                  shots=self.SHOTS)
        self.db.execute("""UPDATE core.match_events SET period = CASE WHEN minute <= 45 THEN 'first_half' ELSE 'second_half' END::core.period""")
        self.db.execute("""UPDATE core.shots SET period = CASE WHEN minute <= 45 THEN 'first_half' ELSE 'second_half' END::core.period""")
        self.db.execute("DELETE FROM ops.dirty_scopes")
        raw = raw_file(self.dir / "events_Ligue_1.parquet", [*self.RAW, ("clean", 9, CARD, 1, 20, 0, H, "h1")])
        before = self.state(mid, bare, clean)
        plan = repair_opta_halves(self.db, [raw], dry_run=True)
        self.assertEqual(self.state(mid, bare, clean), before)
        self.assertEqual((plan["matches"], plan["events"], plan["shots"], plan["unknown_events"]), (2, 4, 3, 1), plan)
        done = repair_opta_halves(self.db, [raw])
        self.assertEqual({k: done[k] for k in ("matches", "events", "shots", "unknown_events")},
                         {k: plan[k] for k in ("matches", "events", "shots", "unknown_events")})
        self.assertEqual(self.events(mid), self.SETTLED)
        self.assertEqual(self.shots(mid), self.SETTLED_SHOTS)
        self.assertEqual(self.events(bare), [("red_card", 52, None, "h3")])
        revisions = dict(self.db.execute("SELECT id, revision FROM core.matches"))
        self.assertGreater(revisions[mid], before[2][0])
        self.assertEqual(revisions[clean], before[2][2])
        again = self.state(mid, bare, clean)
        self.assertEqual(repair_opta_halves(self.db, [raw])["matches"], 0)
        self.assertEqual(self.state(mid, bare, clean), again)

    def test_only_a_goal_or_the_shoot_out_queues_a_calculation(self):
        """PN-130: a card that changes half moves no total. New raw actions do: possession and PPDA read them."""
        mid = self.match("om")
        raw = [("om", 1, CARD, 1, 52, 0, H, "h3")]
        self.sync(events=[("om", "yellow_card", 52, 0, H, "h3", None)], raw=raw)
        self.db.execute("UPDATE core.match_events SET period = 'second_half'")
        self.db.execute("DELETE FROM ops.dirty_scopes")
        self.sync(raw=raw)
        self.assertEqual([p for _t, _m, p, _w in self.events(mid)], ["first_half"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.dirty_scopes").fetchone()[0], 0)
        self.sync(events=[("om", "goal", 52, 0, H, "h3", None)])
        self.sync(raw=[("om", 1, GOAL, 1, 52, 0, H, "h3")])
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.dirty_scopes WHERE scope_kind = 'team_season'").fetchone()[0], 2)

    def test_the_other_repairs_keep_the_settled_halves(self):
        """PN-126: repair-opta-events and the replay of a match's facts write from the same two files."""
        from vega.panna.ingest import repair_opta_events
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets

        mid = self.match("om")
        self.sync(events=self.EVENTS, shots=self.SHOTS, raw=self.RAW)
        events, shots = self.dir / "run1/opta_events.parquet", self.dir / "run1/opta_shot_events.parquet"
        self.assertEqual(repair_opta_events(self.db, events)["matches_repaired"], 0)
        _replay_opta_match_facts_from_parquets(
            self.db, [(2026, mid, "om")], replay_actions=False, replay_events=True, replay_shots=True, allow_remote=False,
            opta_events_path=events, opta_shot_events_path=shots)
        self.assertEqual(self.events(mid), self.SETTLED)
        self.assertEqual({k: p for k, (_n, p) in self.shots(mid).items()}, {k: p for k, (_n, p) in self.SETTLED_SHOTS.items()})

    def goals(self, mid):
        return [(m, p) for t, m, p, _w in self.events(mid) if t == "goal"]

    def test_the_official_half_time_score_settles_a_goal_without_a_raw_file(self):
        """PN-132: in both directions, for goals only, and again the next night."""
        late = self.match("late", score=(2, 1), home_score_ht=1, away_score_ht=0)
        early = self.match("early", score=(1, 1), home_score_ht=1, away_score_ht=1, days=11)
        rows = [("late", "goal", 30, 0, H, "h1", None), ("late", "goal", 47, 0, A, "a1", None), ("late", "goal", 55, 0, H, "h2", None),
                ("late", "yellow_card", 48, 0, H, "h3", None), ("early", "goal", 30, 0, H, "h1", None), ("early", "goal", 47, 0, A, "a1", None)]
        expected = [("goal", 30, "first_half", "h1"), ("goal", 47, "second_half", "a1"), ("yellow_card", 48, None, "h3"), ("goal", 55, "second_half", "h2")]
        self.sync(events=rows)
        self.assertEqual(self.events(late), expected)
        self.assertEqual(self.goals(early), [(30, "first_half"), (47, "first_half")])
        self.sync(events=[*rows, ("late", "yellow_card", 80, 0, A, "a2", None)])
        self.assertEqual(self.events(late), [*expected, ("yellow_card", 80, "second_half", "a2")])
        self.assertEqual(self.goals(early), [(30, "first_half"), (47, "first_half")])

    def test_a_score_that_does_not_settle_the_goals_leaves_them_unknown(self):
        """PN-132: never a guess."""
        cases = {
            "one of two": ((2, 0), (1, 0), [47, 52]),
            "no score at the break": ((1, 0), (None, None), [47]),
            "half a score at the break": ((1, 0), (1, None), [47]),
            "a goal of the first half may be missing": ((3, 0), (1, 0), [47, 80]),
            "more goals before 45 than at the break": ((2, 0), (0, 0), [30, 47]),
            "a goal without a minute": ((2, 0), (0, 0), [None, 47]),
        }
        ids = {k: self.match(k, score=ft, home_score_ht=ht[0], away_score_ht=ht[1], days=10 + i) for i, (k, (ft, ht, _m)) in enumerate(cases.items())}
        self.sync(events=[(k, "goal", m, 0, H, "h1", None) for k, (_ft, _ht, minutes) in cases.items() for m in minutes])
        for k, (_ft, _ht, minutes) in cases.items():
            with self.subTest(k):
                self.assertEqual({p for m, p in self.goals(ids[k]) if m is None or 45 <= m <= 57}, {None})
                self.assertEqual(len(self.goals(ids[k])), len(minutes))

    def test_the_raw_file_wins_and_the_score_fills_what_it_leaves(self):
        """PN-132: the first match's official score is wrong; the second's raw file lacks a goal."""
        wrong = self.match("wrong", score=(1, 0), home_score_ht=0, away_score_ht=0)
        lacking = self.match("lacking", score=(2, 1), home_score_ht=2, away_score_ht=0, days=11)
        self.sync(
            events=[("wrong", "goal", 47, 0, H, "h1", None), ("lacking", "goal", 30, 0, H, "h1", None), ("lacking", "goal", 47, 0, H, "h2", None),
                    ("lacking", "goal", 50, 0, A, "a1", None)],
            raw=[("wrong", 1, GOAL, 1, 47, 0, H, "h1"), ("lacking", 2, GOAL, 1, 30, 0, H, "h1"), ("lacking", 3, GOAL, 1, 47, 0, H, "h2")])
        self.assertEqual(self.goals(wrong), [(47, "first_half")])
        self.assertEqual(self.goals(lacking), [(30, "first_half"), (47, "first_half"), (50, "second_half")])

    def test_a_corrected_half_time_score_is_followed(self):
        """PN-132: the half is deduced again at each reload."""
        mid = self.match("om", score=(1, 0), home_score_ht=0, away_score_ht=0)
        self.sync(events=[("om", "goal", 47, 0, H, "h1", None)])
        self.assertEqual(self.goals(mid), [(47, "second_half")])
        self.db.execute("UPDATE core.matches SET home_score_ht = 1 WHERE id = %s", (mid,))
        self.sync(events=[("om", "goal", 47, 0, H, "h1", None), ("om", "yellow_card", 80, 0, H, "h1", None)])
        self.assertEqual(self.goals(mid), [(47, "first_half")])

    def test_the_repair_uses_the_official_score_and_every_writer_keeps_it(self):
        """PN-131, PN-132: a right guess is no change and queues nothing; a wrong one is corrected."""
        from vega.panna.halves import KeptHalves, repair_opta_halves, seat_events
        from vega.panna.ingest import repair_opta_events
        from vega.panna.ownership import _replay_opta_match_facts_from_parquets

        right = self.match("right", score=(1, 0), home_score_ht=0, away_score_ht=0, days=400)
        wrong = self.match("wrong", score=(0, 1), home_score_ht=0, away_score_ht=1, days=401)
        self.sync(events=[("right", "goal", 47, 0, H, "h1", None), ("wrong", "goal", 48, 0, A, "a1", None)])
        self.db.execute("UPDATE core.match_events SET period = 'second_half'")
        self.db.execute("DELETE FROM ops.dirty_scopes")
        raw = raw_file(self.dir / "events_Ligue_1.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        before = self.state(right, wrong)
        plan = repair_opta_halves(self.db, [raw], dry_run=True)
        self.assertEqual(self.state(right, wrong), before)
        self.assertEqual([plan[k] for k in ("matches", "events", "unknown_events", "official_goals", "calculated")], [1, 1, 0, 2, 1], plan)
        repair_opta_halves(self.db, [raw])
        self.assertEqual((self.goals(right), self.goals(wrong)), ([(47, "second_half")], [(48, "first_half")]))
        settled = self.state(right, wrong)
        self.assertEqual(settled[2][0], before[2][0])
        events = self.dir / "run1/opta_events.parquet"
        self.assertEqual(repair_opta_events(self.db, events)["matches_repaired"], 0)
        self.assertEqual(self.state(right, wrong), settled)
        # The repair of one player's events writes them one by one, then seats the match: the score speaks there.
        kept = KeptHalves(self.db, [(2026, wrong)], "match_events")
        self.assertEqual([kept.event(wrong, kind, 48, 0, None) for kind in ("goal", "yellow_card")], [None, None])
        self.db.execute("UPDATE core.match_events SET period = NULL WHERE match_id = %s", (wrong,))
        seat_events(self.db, 2026, [wrong])
        self.assertEqual(self.goals(wrong), [(48, "first_half")])
        _replay_opta_match_facts_from_parquets(
            self.db, [(2026, wrong, "wrong")], replay_actions=False, replay_events=True, replay_shots=False, allow_remote=False, opta_events_path=events)
        self.assertEqual(self.goals(wrong), [(48, "first_half")])

    def test_the_score_speaks_side_by_side_and_for_own_goals(self):
        """PN-132: the file gives an own goal to the scorer's team; a goal missing on one side does not silence the other."""
        own = self.match("own", score=(2, 0), home_score_ht=1, away_score_ht=0)
        sides = self.match("sides", score=(3, 1), home_score_ht=1, away_score_ht=1, days=11)
        self.sync(events=[
            ("own", "own_goal", 30, 0, A, "a1", None), ("own", "goal", 50, 0, H, "h1", None),
            ("sides", "goal", 20, 0, H, "h1", None), ("sides", "goal", 49, 0, H, "h2", None), ("sides", "goal", 47, 0, A, "a1", None)])
        self.assertEqual(self.goals(own), [(30, "first_half"), (50, "second_half")])
        self.assertEqual(self.goals(sides), [(20, "first_half"), (47, "first_half"), (49, "second_half")])

    def test_a_change_at_the_break_and_a_late_minute_are_certain(self):
        """PN-134: 46:00 only in a feed without seconds; the order stays the order of play."""
        bare, exact = self.match("bare", score=(0, 0)), self.match("exact", score=(0, 0), days=11)
        self.sync(events=[
            ("bare", "substitution", 46, 0, H, "h1", "h2"), ("bare", "substitution", 53, 0, H, "h3", "h4"), ("bare", "substitution", 54, 0, A, "a1", "a2"),
            ("bare", "yellow_card", 57, 0, A, "a3", None), ("bare", "red_card", 58, 0, A, "a3", None),
            ("exact", "substitution", 46, 0, H, "h1", "h2"), ("exact", "yellow_card", 20, 31, H, "h3", None), ("exact", "substitution", 45, 40, H, "h4", "h1")])
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(bare)],
                         [(46, "second_half"), (53, None), (54, "second_half"), (57, None), (58, "second_half")])
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(exact)], [(20, "first_half"), (45, None), (46, None)])

    def test_an_unknown_half_stands_at_its_minute(self):
        """PN-127: a settled goal at 47 comes before a booking at 57 whose half nobody knows; one at 46 stays with the first half."""
        mid = self.match("om", score=(1, 0), home_score_ht=0, away_score_ht=0)
        self.sync(events=[("om", "yellow_card", 57, 0, A, "a1", None), ("om", "goal", 47, 0, H, "h1", None), ("om", "yellow_card", 46, 0, A, "a2", None),
                          ("om", "substitution", 46, 0, A, "a3", "a1")])
        self.assertEqual([(t, m, p) for t, m, p, _w in self.events(mid)],
                         [("yellow_card", 46, None), ("substitution", 46, "second_half"), ("goal", 47, "second_half"), ("yellow_card", 57, None)])

    def test_extra_time_without_a_score_for_it(self):
        """PN-135: Opta stores no extra-time score; a goal at 118 is not 90+28."""
        mid = self.match("cup", score=(1, 1), home_score_ht=1, away_score_ht=0)
        league = self.match("league", score=(1, 0), home_score_ht=1, away_score_ht=0, days=11)
        long_ = self.match("long", score=(1, 1), days=12)
        self.sync(
            events=[("cup", "goal", 10, 0, H, "h1", None), ("cup", "goal", 93, 0, A, "a1", None), ("cup", "yellow_card", 92, 0, A, "a2", None),
                    ("cup", "yellow_card", 104, 0, A, "a2", None), ("cup", "goal", 118, 0, H, "h2", None),
                    ("league", "goal", 10, 0, H, "h1", None), ("league", "yellow_card", 97, 0, H, "h1", None),
                    ("long", "yellow_card", 96, 0, H, "h1", None), ("long", "red_card", 108, 0, H, "h1", None)],
            shots=[("cup", 1, 93, 0, A, "a1", GOAL), ("cup", 2, 95, 0, A, "a1", MISS), ("cup", 3, 118, 0, H, "h2", GOAL)])
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(mid)],
                         [(10, "first_half"), (93, "second_half"), (92, None), (104, "extra_time"), (118, "extra_time")])
        self.assertEqual({k: p for k, (_n, p) in self.shots(mid).items()}, {1: "second_half", 2: None, 3: "extra_time"})
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(league)], [(10, "first_half"), (97, "second_half")])
        # A league match level after 90 with a card at 108: a long stoppage or a play-off, nothing tells.
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(long_)], [(96, None), (108, None)])

    def test_the_two_periods_of_extra_time_stay_in_order(self):
        """PN-135: 105+2 comes before 106 of the second period, at once, the next night and after the repair."""
        from vega.panna.halves import repair_opta_halves

        mid = self.match("cup", score=(1, 1))
        events = [("cup", "goal", 106, 0, A, "a1", None), ("cup", "goal", 107, 0, H, "h1", None), ("cup", "yellow_card", 105, 0, A, "a2", None)]
        events += [("cup", "red_card", 105, 30, H, "h2", None)]  # 105:30 of the first period, before 105:00 of the second
        raw = [("cup", 1, GOAL, 3, 107, 0, H, "h1"), ("cup", 2, CARD, 4, 105, 0, A, "a2"), ("cup", 3, GOAL, 4, 106, 0, A, "a1"), ("cup", 4, CARD, 3, 105, 30, H, "h2")]
        played = [("h2", 105), ("h1", 107), ("a2", 105), ("a1", 106)]
        order = lambda: [(who, m) for _t, m, p, who in self.events(mid) if p == "extra_time"]  # noqa: E731
        self.sync(events=events, raw=raw)
        self.assertEqual(order(), played)
        self.sync(events=[*events, ("cup", "yellow_card", 119, 0, A, "a3", None)])
        self.assertEqual(order(), [*played, ("a3", 119)])
        path = raw_file(self.dir / "events_Ligue_1.parquet", raw)
        before = self.state(mid)
        self.assertEqual(repair_opta_halves(self.db, [path])["matches"], 0)
        self.assertEqual(self.state(mid), before)

    def test_a_shoot_out_without_a_raw_file(self):
        """PN-135: straight to penalties. The kicks are no shots of the match; the score after 90 minutes settles the late goal, nothing the late card."""
        from vega.panna.halves import repair_opta_halves

        mid = self.match("cup", score=(1, 1), home_penalty_score=3, away_penalty_score=2)
        kicks = [("cup", 10 + i, 96 + i // 2, 10 * (i % 2), (H, A)[i % 2], ("h1", "a1")[i % 2], GOAL, "Penalty") for i in range(6)]
        shots = [("cup", 1, 60, 0, H, "h1", GOAL, "Penalty"), ("cup", 2, 91, 0, A, "a1", GOAL, "Penalty"), *kicks]
        self.sync(events=[("cup", "goal", 60, 0, H, "h1", None), ("cup", "goal", 91, 0, A, "a1", None), ("cup", "yellow_card", 92, 0, A, "a2", None)], shots=shots)
        expected = {1: "second_half", 2: "second_half", **{10 + i: "penalties" for i in range(6)}}
        self.assertEqual({k: p for k, (_n, p) in self.shots(mid).items()}, expected)
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(mid)], [(60, "second_half"), (91, "second_half"), (92, None)])
        self.db.execute("UPDATE core.shots SET period = 'extra_time' WHERE minute > 90")
        raw = raw_file(self.dir / "events_Ligue_1.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        self.assertEqual(repair_opta_halves(self.db, [raw])["shoot_outs"], 1)
        self.assertEqual({k: p for k, (_n, p) in self.shots(mid).items()}, expected)

    def test_a_goal_gives_its_half_to_its_shot(self):
        """PN-132: the shot of a goal the score settles."""
        mid = self.match("om", score=(1, 0), home_score_ht=1, away_score_ht=0)
        self.sync(events=[("om", "goal", 48, 0, H, "h1", None)], shots=[("om", 1, 48, 0, H, "h1", GOAL), ("om", 2, 48, 0, A, "a1", MISS)])
        self.assertEqual({k: p for k, (_n, p) in self.shots(mid).items()}, {1: "first_half", 2: None})

    def test_unlinked_goals_in_the_same_minute_keep_the_scorers_side(self):
        from vega.panna.halves import repair_opta_halves

        match = self.match("opposite", home_score_ht=1, away_score_ht=0)
        own = self.match("own", days=11, score=(1, 0), home_score_ht=1, away_score_ht=0)
        events = [("opposite", "goal", 48, 0, H, None, None), ("opposite", "goal", 48, 0, A, None, None),
                  ("own", "goal", 48, 0, A, None, None)]
        shots = [("opposite", 11, 48, 0, H, None, GOAL), ("opposite", 12, 48, 0, A, None, GOAL),
                 ("own", 21, 48, 0, A, None, GOAL, "OpenPlay", True)]

        def verify():
            self.assertEqual(self.shots(match), {11: (1, "first_half"), 12: (2, "second_half")})
            self.assertEqual(self.shots(own), {21: (1, "first_half")})

        self.sync(events=events, shots=shots)
        self.assertEqual(self.events(match), [("goal", 48, "first_half", None), ("goal", 48, "second_half", None)])
        verify()
        raw = raw_file(self.dir / "events_Ligue_1.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        for rerun in (lambda: self.sync(shots=shots), lambda: repair_opta_halves(self.db, [raw])):
            self.db.execute("UPDATE core.shots SET period='second_half' WHERE match_id=%s AND shot_no=1", (match,))
            rerun()
            verify()
            before = self.state(match, own)
            rerun()
            self.assertEqual(self.state(match, own), before)

    def test_a_new_event_does_not_inherit_another_players_half(self):
        """PN-126."""
        mid = self.match("om", score=(0, 0))
        first = ("om", "yellow_card", 48, 5, H, "h1", None)
        self.sync(events=[first], raw=[("om", 1, CARD, 1, 48, 5, H, "h1")])
        self.sync(events=[first, ("om", "yellow_card", 48, 40, A, "a1", None)])
        self.assertEqual({who: p for _t, _m, p, who in self.events(mid)}, {"h1": "first_half", "a1": None})

    def test_the_repair_uses_the_stored_actions_and_the_changes_at_the_break(self):
        """PN-131, PN-136: one match lost its raw file, the other never had one."""
        from vega.panna.halves import repair_opta_halves

        lost, never = self.match("lost", days=400), self.match("never", days=401, score=(0, 0))
        events = [("lost", "red_card", 52, 0, H, "h3", None), ("never", "substitution", 46, 0, A, "a1", "a2"), ("never", "yellow_card", 57, 0, A, "a3", None)]
        self.sync(events=events, raw=[("lost", 1, CARD, 1, 52, 0, H, "h3")])
        self.db.execute("UPDATE core.match_events SET period = 'second_half'")
        raw = raw_file(self.dir / "events_Ligue_1.parquet", [("other", 9, CARD, 1, 20, 0, H, "h1")])
        path = events_file(self.dir / "opta_events.parquet", events)
        plan = repair_opta_halves(self.db, [raw], events_path=path, dry_run=True)
        self.assertEqual((plan["matches"], plan["events"], plan["unknown_events"], plan["from_stored_actions"]), (2, 2, 1, 1), plan)
        repair_opta_halves(self.db, [raw], events_path=path)
        self.assertEqual(self.events(lost), [("red_card", 52, "first_half", "h3")])
        self.assertEqual([(m, p) for _t, m, p, _w in self.events(never)], [(46, "second_half"), (57, None)])
        again = self.state(lost, never)
        self.assertEqual(repair_opta_halves(self.db, [raw], events_path=path)["matches"], 0)
        self.assertEqual(self.state(lost, never), again)

    def test_events_added_at_the_end_are_seated_again(self):
        """PN-137: what the separation of two players and the merge of two matches leave behind."""
        from vega.panna.halves import seat_events

        mid, other = self.match("om", score=(1, 1)), self.match("other", days=11)
        self.sync(events=[("om", "yellow_card", 20, 0, H, "h1", None), ("om", "goal", 80, 0, A, "a1", None), ("other", "goal", 80, 0, A, "a1", None)])
        self.db.execute("UPDATE ops.family_provenance SET provider = 'pitchapi' WHERE match_id = %s", (other,))
        for m in (mid, other):
            self.db.execute("""INSERT INTO core.match_events(season_id, match_id, team_id, seq, event_type, minute, period, player_id)
                               VALUES (2026, %s, %s, 9, 'goal', 12, 'first_half', %s)""", (m, self.team[H], self.player["h2"]))
        with self.db.cursor() as cur:
            seat_events(cur, 2026, [mid, other])
        self.assertEqual([(m, who) for _t, m, _p, who in self.events(mid)], [(12, "h2"), (20, "h1"), (80, "a1")])
        self.assertEqual([m for _t, m, _p, _w in self.events(other)], [80, 12])

    def test_the_repair_creates_its_scratch_folder(self):
        """PN-133: the folder of the documented command does not exist on a fresh task."""
        from unittest import mock

        from vega.panna.halves import repair_opta_halves

        with mock.patch("vega.panna.catalog.discover_github_assets", return_value=[]):
            self.assertEqual(repair_opta_halves(self.db, scratch_dir=self.dir / "not" / "there", dry_run=True)["status"], "ok")

    def test_the_sql_readers_use_the_half_not_the_minute(self):
        """PN-139: expected points, the official half-time score, the first change and each half's minutes."""
        one = lambda *a: self.db.execute(*a).fetchone()  # noqa: E731
        mid = self.match("om", score=(1, 0))
        self.sync(events=[("om", "goal", 46, 0, H, "h1", None), ("om", "substitution", 52, 5, H, "h2", "h3")],
                  shots=[("om", 1, 48, 0, H, "h1", MISS), ("om", 2, 48, 9, H, "h4", MISS), ("om", 3, 70, 0, A, "a1", MISS)],
                  raw=[("om", 1, MISS, 1, 48, 0, H, "h1"), ("om", 2, MISS, 2, 48, 9, H, "h4"), ("om", 9, OFF, 1, 52, 5, H, "h2"), ("om", 9, ON, 1, 52, 5, H, "h3")])
        self.db.execute("UPDATE core.match_events SET is_own_goal = false")
        # Two chances of 0.2, one in each half, may make two goals; one chance of 0.36 cannot.
        two = one("SELECT (agg.match_xpts_v3(2026::smallint, %s, %s, %s, 0.4, 0.2)).*", (mid, self.team[H], self.team[A]))
        expected = one("SELECT (agg.xpts_shots(ARRAY[0.2, 0.2]::double precision[], ARRAY[0.2]::double precision[])).*")
        for got, value in zip(two, expected):
            self.assertAlmostEqual(got, value, 5)
        # The goal at 46 has no half: the official 1-0 at the break is not contradicted, it is what will settle the goal.
        self.assertEqual(one("SELECT core.score_protections(%s, 1::smallint, 0::smallint, 1::smallint, 0::smallint) ->> 'reason'", (mid,)), ("CHRONOLOGY_UNCLEAR",))
        self.assertEqual(one("SELECT change_minute FROM api.team_change_matches WHERE match_key = %s AND team_key = %s", (mid, self.team[H])), (45,))
        # h3 comes on before the break and plays 60 minutes: 15 then 45. h1 starts and leaves after 60: 45 then 15.
        for player, starter in (("h3", False), ("h1", True)):
            self.db.execute("INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter) VALUES (2026, %s, %s, %s, %s)",
                            (mid, self.team[H], self.player[player], starter))
            self.db.execute("INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, minutes_played) VALUES (2026, %s, %s, %s, 60)",
                            (mid, self.team[H], self.player[player]))
            for half in (1, 2):
                self.db.execute("""INSERT INTO core.match_actions(season_id, match_id, ordinal, team_id, player_id, type_code, period_code, minute)
                                   SELECT 2026, %s, max(ordinal) + 1, %s, %s, 1, %s, 40 FROM core.match_actions WHERE match_id = %s""",
                                (mid, self.team[H], self.player[player], half, mid))
        minutes = dict(((k, p), m) for k, p, m in self.db.execute(
            "SELECT player_key, period, minutes FROM api.player_half_coverage WHERE player_key = ANY(%s)", ([self.player["h3"], self.player["h1"]],)))
        self.assertEqual([minutes[(self.player[who], half)] for who in ("h3", "h1") for half in ("first_half", "second_half")], [15, 45, 45, 15])

    def test_a_repair_cannot_turn_a_pitchapi_zero_into_an_opta_estimate(self):
        from vega.panna.reconcile import repair_zeroed_team_xmetrics

        dual = self.match("dual")
        self.key("match", "m_dual", dual, provider="pitchapi")
        protected = self.match("protected", days=9)
        owned = self.match("owned", days=8)
        for mid, provider in ((dual, "opta"), (protected, "pitchapi"), (owned, "opta")):
            self.db.execute("INSERT INTO ops.family_provenance(match_id,family,provider) VALUES (%s,'team_stats',%s)",
                            (mid, provider))
            self.db.execute("""INSERT INTO core.team_match_stats(season_id,match_id,team_id,period,xg,npxg,xgot)
                               VALUES (2026,%s,%s,'all',0,0,0)""", (mid, self.team[H]))
            self.db.execute("""INSERT INTO core.shots(season_id,match_id,team_id,shot_no,minute,xg,xgot,outcome)
                               VALUES (2026,%s,%s,1,65,0.65,0.65,'saved')""", (mid, self.team[H]))
            self.db.execute("""INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,npxg)
                               VALUES (2026,%s,%s,%s,0.5)""", (mid, self.team[H], self.player["h1"]))
            self.db.execute("""INSERT INTO core.opta_player_xmetrics(season_id,match_id,team_id,player_id)
                               VALUES (2026,%s,%s,%s)""", (mid, self.team[A], self.player["a1"]))
        counts = [repair_zeroed_team_xmetrics(self.db, dry_run=dry, chunk_size=1)["rows_repaired"] for dry in (True, False, False)]
        self.assertEqual(counts, [1, 1, 0])
        self.assertEqual(self.db.execute("SELECT match_id,xg,npxg,xgot FROM core.team_match_stats ORDER BY match_id").fetchall(),
                         [(dual, 0, 0, 0), (protected, 0, 0, 0), (owned, 0.65, 0.5, 0.65)])

        # Ownership can change after discovery while the repair waits for a row lock.
        self.db.execute("UPDATE core.team_match_stats SET xg=0 WHERE match_id=%s", (owned,))

        class ClaimBeforeLock:
            transaction = self.db.transaction

            def execute(_, query, args=None):
                if "FOR NO KEY UPDATE" in str(query):
                    with psycopg.connect(DSN, autocommit=True) as writer:
                        writer.execute("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                                          VALUES ('match','pitchapi','m_late',%s)""", (owned,))
                return self.db.execute(query, args)

        self.assertEqual(repair_zeroed_team_xmetrics(self.db, dry_run=True)["rows_repaired"], 1)
        self.assertEqual(repair_zeroed_team_xmetrics(ClaimBeforeLock())["rows_repaired"], 0)
        self.assertEqual(self.db.execute("SELECT xg FROM core.team_match_stats WHERE match_id=%s", (owned,)).fetchone(), (0,))

    def test_a_missing_team_xg_leaves_the_shoot_out_out(self):
        """PN-138."""
        from vega.panna.reconcile import repair_zeroed_team_xmetrics

        mid = self.match("om", score=(1, 1), home_penalty_score=1, away_penalty_score=0)
        self.sync(shots=[("om", 1, 70, 0, H, "h1", GOAL), ("om", 2, 120, 0, H, "h2", GOAL)],
                  raw=[("om", 1, GOAL, 2, 70, 0, H, "h1"), ("om", 2, GOAL, 5, 120, 0, H, "h2")])
        self.db.execute("""INSERT INTO core.team_match_stats(season_id, match_id, team_id, period, xg) VALUES (2026, %s, %s, 'all', 0)
                           ON CONFLICT (season_id, match_id, team_id, period) DO UPDATE SET xg = 0""", (mid, self.team[H]))
        # The repair fills only a match whose player metrics have come, here for the other side.
        self.db.execute("INSERT INTO core.opta_player_xmetrics(season_id, match_id, team_id, player_id) VALUES (2026, %s, %s, %s)", (mid, self.team[A], self.player["a1"]))
        repair_zeroed_team_xmetrics(self.db)
        self.assertAlmostEqual(self.db.execute(
            "SELECT xg FROM core.team_match_stats WHERE match_id = %s AND team_id = %s AND period = 'all'", (mid, self.team[H])).fetchone()[0], 0.2, 5)


if __name__ == "__main__":
    unittest.main()
