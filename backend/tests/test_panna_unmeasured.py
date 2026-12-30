"""What the source never measured stays missing, at the import and in the rows written before it
(docs/audits/2026-12-30/FAILURE_MODES_UNMEASURED_FIGURES.md)."""

import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from prerequisites import required

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_PANNADATA_E2E_DSN")
MIGRATION = Path(__file__).resolve().parents[1] / "sql/306_unmeasured_figures.sql"
FIGURES = ("minutes", "xg", "npxg", "xgot", "xa", "gsaa", "xgot_faced", "goals_conceded", "passes_attempted", "chain_xg", "goals")
STORED = ("xg", "npxg", "xgot", "xa", "goals_prevented", "xgot_faced")


def line(match, team, player, **figures):
    """A row of the source's file: a 0 for each figure it does not have, as the source writes it."""
    return {"match_id": match, "team_id": team, "player_id": player} | dict.fromkeys(FIGURES, 0) | {"minutes": 90.0} | figures


def write(folder, rows, **how):
    path = Path(folder) / "opta_xmetrics_bymatch.parquet"
    reals = {"minutes", "xg", "npxg", "xgot", "xa", "gsaa", "xgot_faced", "chain_xg"}
    pq.write_table(pa.table({c: pa.array([r[c] for r in rows], pa.string() if c.endswith("_id") else pa.float64() if c in reals else pa.int32())
                             for c in rows[0]}), path, **how)
    return path


def squad(match, home, away, passes, **known):
    """The 22 players of a match: those of `known` ({key: figures}) first, then others the base does not know."""
    sides = {home: [], away: []}
    for key, (team, figures) in known.items():
        sides[team].append(line(match, team, key, **({"passes_attempted": passes} | figures)))
    for team, rows in sides.items():
        rows += [line(match, team, f"x_{match}_{team}_{i}", passes_attempted=passes) for i in range(11 - len(rows))]
    return sides[home] + sides[away]


class RuleTest(unittest.TestCase):
    """The evidence, on a file alone."""

    def found(self, rows, **how):
        from vega.panna.unmeasured import unmeasured_matches

        with tempfile.TemporaryDirectory() as folder:
            return unmeasured_matches(write(folder, rows, **how))

    def test_a_match_without_passes_was_not_measured(self):
        rows = (squad("gap", "h", "a", 0)
                + squad("goals", "h", "a", 0, scorer=("h", {"xg": .4, "npxg": .4, "goals": 1}))
                + squad("goalless", "h", "a", 30)  # 0-0 without a shot: measured, really at 0
                + squad("quiet", "h", "a", 1)  # one pass each is not fewer than they are
                + [line(None, "h", "lost")]  # a row that names no match
                + squad("late", "h", "a", 30) + [line("late", "a", f"late{i}", minutes=1.0) for i in range(7)])  # no time for a pass
        self.assertEqual(self.found(rows), {"gap", "goals"})
        # The file is sorted by minutes and read in groups: the last one holds these seven alone.
        self.assertEqual(self.found(sorted(rows, key=lambda r: -r["minutes"]), row_group_size=7), {"gap", "goals"})

    def test_a_bench_that_stayed_there_proves_nothing(self):
        bench = [line("m", "h", f"b{i}", minutes=0.0 if i else None) for i in range(9)]
        self.assertEqual(self.found(bench), frozenset())
        self.assertEqual(self.found(bench + [line("m", "h", "p", passes_attempted=12)]), frozenset())

    def test_missing_passes_say_nothing(self):
        rows = squad("m", "h", "a", None)
        self.assertEqual(self.found(rows), frozenset())
        self.assertEqual(self.found(rows[:-1] + [line("m", "a", "p", minutes=float("nan"))]), frozenset())
        for column in ("match_id", "minutes", "passes_attempted"):  # its zeros would be measures again, and stay
            with self.assertRaisesRegex(ValueError, f"MISSING_REQUIRED_COLUMNS: opta_xmetrics_bymatch missing .'{column}'"):
                self.found([{k: v for k, v in r.items() if k != column} for r in rows])

    def test_only_the_figures_of_these_matches_go(self):
        from vega.panna.unmeasured import without_unmeasured

        rows = squad("gap", "h", "a", 0) + squad("full", "h", "a", 30)
        table = pa.table({c: [r[c] for r in rows] for c in rows[0]})
        for keys in (table["match_id"], table["match_id"].dictionary_encode()):  # the source's file has had both
            batch = table.set_column(0, "match_id", keys).combine_chunks().to_batches()[0]
            out = without_unmeasured(batch, frozenset({"gap", "elsewhere"}), set(FIGURES) - {"goals"})
            self.assertEqual(out.schema, batch.schema)
            before, after = batch.to_pylist(), out.to_pylist()
            self.assertEqual(after[22:], before[22:])
            for was, now in zip(before[:22], after[:22]):
                self.assertEqual(now, was | dict.fromkeys(set(FIGURES) - {"goals"}))
            self.assertEqual(without_unmeasured(batch, frozenset(), set(FIGURES)).to_pylist(), before)


@required(DSN and psycopg, "requires a disposable local test DB (VEGA_V2_PANNADATA_E2E_DSN) and psycopg")
class StoredTest(unittest.TestCase):
    """The import, then the rows it wrote before the rule. Boyle plays all three matches of his club."""

    @classmethod
    def setUpClass(cls):
        from template_base import fresh

        cls.db = fresh(DSN)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        self.db.execute("""TRUNCATE core.matches, core.competition_seasons, core.competitions, core.teams, core.players, core.provider_ids,
                                    core.seasons, core.shots, core.opta_player_xmetrics, agg.player_season_stats, agg.team_season_stats, ops.dirty_scopes,
                                    ops.family_provenance, ops.resource_versions RESTART IDENTITY CASCADE""")
        one = lambda sql, *values: self.db.execute(sql, values).fetchone()[0]
        self.db.execute("INSERT INTO core.countries(code) VALUES ('INT-2') ON CONFLICT DO NOTHING")
        self.db.execute("INSERT INTO core.seasons(id, label) VALUES (2026, '2026/2027')")
        self.db.execute("SELECT core.ensure_season_partitions(2026)")
        cup = one("INSERT INTO core.competitions(name, country_code, kind) VALUES ('Conference League', 'INT-2', 'cup') RETURNING id")
        self.edition = one("""INSERT INTO core.competition_seasons(competition_id, season_id, native_label, is_current)
                              VALUES (%s, 2026, '2026/2027', true) RETURNING id""", cup)
        self.team, self.player, self.match = {}, {}, {}
        for key in ("hib", "beo", "dun", "stm"):
            self.team[key] = one("INSERT INTO core.teams(name, country_code) VALUES (%s, 'INT-2') RETURNING id", key)
            self.known("team", key, self.team[key])
        for key in ("boyle", "keeper", "back", "guest"):
            self.player[key] = one("INSERT INTO core.players(name) VALUES (%s) RETURNING id", key)
            self.known("player", key, self.player[key])
        # A 3-1 never measured, a 2-1 of which the source has the goals alone, a 1-0 measured whose visitors never shot, and
        # a 1-1 never measured that the main provider covers.
        self.game("gap", "hib", "beo", 3, 1, {"boyle": ("hib", 2), "keeper": ("hib", None), "guest": ("beo", None)})
        self.game("goals", "hib", "beo", 2, 1, {"boyle": ("hib", 1), "guest": ("beo", None)})
        self.game("full", "hib", "stm", 1, 0, {"boyle": ("hib", 1), "keeper": ("hib", None), "back": ("stm", None)})
        self.game("dual", "hib", "dun", 1, 1, {"boyle": ("hib", None)}, provider="pitchapi")
        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('match', 'pitchapi', 'm_dual', %s)", (self.match["dual"],))
        self.db.execute("UPDATE core.player_match_stats SET xg = .3, xa = 0, touches = 40 WHERE match_id = %s", (self.match["dual"],))
        self.db.execute("UPDATE core.team_match_stats SET xg = CASE team_id WHEN %s THEN 1.42 ELSE 0 END WHERE match_id = %s", (self.team["hib"], self.match["dual"]))
        for number, team in enumerate(("hib", "hib", "beo"), 1):
            self.db.execute("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, minute, outcome)
                               VALUES (2026, %s, %s, %s, 20, 'goal')""", (self.match["goals"], self.team[team], number))  # the source gives these no xG
        self.db.execute("DELETE FROM ops.dirty_scopes")
        self.file = (
            # One of them stayed on the bench: the source gives him his row of zeros too.
            squad("gap", "hib", "beo", 0, boyle=("hib", {}), keeper=("hib", {}), guest=("beo", {}), back=("beo", {"minutes": 0.0}))
            # The visitors' goal is that of a player the base does not know: nor does it make an xG of his team.
            + squad("goals", "hib", "beo", 0, boyle=("hib", {"xg": .8, "npxg": .8, "xgot": 1.2, "goals": 2}), guest=("beo", {}), stranger=("beo", {"xg": .4, "npxg": .4, "xgot": .3, "goals": 1}))
            + squad("full", "hib", "stm", 25, boyle=("hib", {"xg": .9, "npxg": .9, "xgot": .7, "xa": .2, "goals": 1}), keeper=("hib", {}), back=("stm", {}))
            + squad("dual", "hib", "dun", 0, boyle=("hib", {})))

    def known(self, kind, key, ident):
        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES (%s, 'opta', %s, %s)", (kind, key, ident))

    def game(self, key, home, away, *score_and_players, provider="opta"):
        home_goals, away_goals, players = score_and_players
        self.match[key] = ident = self.db.execute(
            """INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id, home_score, away_score, source)
               VALUES (%s, 2026, '2026-08-06', 'finished', %s, %s, %s, %s, %s) RETURNING id""",
            (self.edition, self.team[home], self.team[away], home_goals, away_goals, provider)).fetchone()[0]
        self.known("match", key, ident)
        for family in ("player_stats", "team_stats"):
            self.db.execute("INSERT INTO ops.family_provenance(match_id, family, provider) VALUES (%s, %s, %s)", (ident, family, provider))
        for team in (home, away):
            self.db.execute("INSERT INTO core.team_match_stats(season_id, match_id, team_id, period) VALUES (2026, %s, %s, 'all')", (ident, self.team[team]))
        for player, (team, goals) in players.items():
            self.db.execute("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, position_id, minutes_played, goals)
                               VALUES (2026, %s, %s, %s, %s, 90, %s)""", (ident, self.team[team], self.player[player], 11 if player == "keeper" else 105, goals))

    def load(self, *, before=False):
        """The import of the file; `before`, as it was: every 0 a measure."""
        from vega.panna import ingest

        with tempfile.TemporaryDirectory() as folder:
            path = write(folder, self.file, row_group_size=30)
            if not before:
                return ingest.load_xmetrics(self.db, path)
            with patch.object(ingest, "unmeasured_matches", return_value=frozenset()):
                return ingest.load_xmetrics(self.db, path)

    def repair(self):
        with self.db.transaction():
            self.db.execute(MIGRATION.read_text())

    def players(self, key):
        return {name: self.db.execute(f"SELECT {', '.join(STORED)}, goals FROM core.player_match_stats WHERE match_id = %s AND player_id = %s",
                                      (self.match[key], ident)).fetchone() for name, ident in self.player.items()}

    def teams(self, key):
        return dict(self.db.execute("SELECT c.name, ARRAY[s.xg, s.npxg, s.xgot]::numeric(6,3)[]::float8[] FROM core.team_match_stats s JOIN core.teams c ON c.id = s.team_id WHERE s.match_id = %s",
                                    (self.match[key],)).fetchall())

    def rows(self, tables=("opta_player_xmetrics", "player_match_stats", "team_match_stats")):
        """Every stored row by its key, the time it was written left out."""
        return {(table, row["match_id"], row.get("player_id"), row["team_id"]): row for table in tables
                for row, in self.db.execute(f"SELECT to_jsonb(t) - 'updated_at' FROM core.{table} t").fetchall()}

    def stamps(self):
        return self.db.execute("""SELECT 'x', xmin::text, match_id, player_id FROM core.opta_player_xmetrics UNION ALL
                                  SELECT 't', xmin::text, match_id, team_id FROM core.team_match_stats ORDER BY 1, 3, 4""").fetchall()

    def check_figures(self):
        none = (None,) * len(STORED)
        self.assertEqual(self.players("gap"), {"boyle": (*none, 2), "keeper": (*none, None), "guest": (*none, None), "back": None})
        self.assertEqual(self.players("goals")["boyle"], (*none, 1))
        self.assertEqual((self.teams("gap"), self.teams("goals")), ({"hib": [None] * 3, "beo": [None] * 3},) * 2)
        # Measured: a side without a shot is at 0, and so is a player who did not shoot.
        self.assertEqual(self.teams("full"), {"hib": [.9, .9, .7], "stm": [0, 0, 0]})
        self.assertEqual(self.players("full")["back"][:4], (0, 0, 0, 0))
        self.assertEqual(self.players("full")["keeper"][4:6], (0, 0))
        # The main provider's own figures, its 0 included.
        self.assertEqual((self.teams("dual")["hib"][0], self.teams("dual")["dun"][0]), (1.42, 0))
        self.assertAlmostEqual(self.players("dual")["boyle"][0], .3)
        self.assertEqual(self.players("dual")["boyle"][3], 0)

    def test_the_import_leaves_them_missing(self):
        self.load()
        self.check_figures()
        # Each known player keeps a row: without one, a match of an earlier season would be read again every night.
        self.assertEqual(dict(self.db.execute("""SELECT match_id, array_agg(DISTINCT num_nonnulls(xg, minutes, passes_attempted, chain_xg, goals_conceded))
                                                 FROM core.opta_player_xmetrics GROUP BY 1""").fetchall()),
                         {self.match["gap"]: [0], self.match["goals"]: [0], self.match["dual"]: [0], self.match["full"]: [5]})
        stamps = self.stamps()
        self.load()
        self.assertEqual(self.stamps(), stamps)

    def test_a_file_without_its_evidence_writes_nothing(self):
        self.file = [{k: v for k, v in row.items() if k != "passes_attempted"} for row in self.file]
        with self.assertRaisesRegex(ValueError, "MISSING_REQUIRED_COLUMNS"):
            self.load()
        self.assertEqual((self.teams("full"), self.db.execute("SELECT count(*) FROM core.opta_player_xmetrics").fetchone()[0]), ({"hib": [None] * 3, "stm": [None] * 3}, 0))

    def test_every_shot_known_the_teams_have_their_xg(self):
        """Chelsea - Villa, 1 December 2024: no pass counted, but 27 shots, each with its xG. The teams' come from them, as before."""
        self.game("shots", "hib", "beo", 1, 0, {"boyle": ("hib", 1)})
        for number, (team, xg, xgot) in enumerate((("hib", .5, .7), ("hib", .25, None), ("beo", .125, None)), 1):
            self.db.execute("""INSERT INTO core.shots(season_id, match_id, team_id, shot_no, minute, xg, xgot, outcome)
                               VALUES (2026, %s, %s, %s, 20, %s, %s, 'saved')""", (self.match["shots"], self.team[team], number, xg, xgot))
        self.file += squad("shots", "hib", "beo", 0, boyle=("hib", {}))
        self.load()
        self.assertEqual(self.teams("shots"), {"hib": [.75, None, .7], "beo": [.125, None, None]})
        self.assertEqual(self.players("shots")["boyle"], (*(None,) * len(STORED), 1))

    def test_measured_later_the_match_gets_its_figures(self):
        self.load()
        self.file = squad("gap", "hib", "beo", 25, boyle=("hib", {"xg": 1.1, "npxg": 1.1, "xgot": 1, "xa": .1, "goals": 2}), guest=("beo", {}))
        self.load()
        self.assertEqual(self.teams("gap"), {"hib": [1.1, 1.1, 1], "beo": [0, 0, 0]})
        self.assertAlmostEqual(self.players("gap")["boyle"][0], 1.1)

    def test_the_rows_written_before_read_the_same(self):
        self.load()
        expected = self.rows()
        self.setUp()
        self.load(before=True)
        self.assertEqual((self.teams("gap")["hib"], self.players("gap")["boyle"][:4]), ([0, 0, 0], (0, 0, 0, 0)))  # the defect
        self.repair()
        self.check_figures()
        now = self.rows()
        self.assertEqual(now.keys(), expected.keys())
        apart = {key: {c: (row[c], expected[key][c]) for c in row if row[c] != expected[key][c]} for key, row in now.items()}
        # A 0 stays only where the main provider left the figure out (B3): nothing tells it from the provider's own.
        filled, dual = {"npxg": (0, None), "xgot": (0, None)}, self.match["dual"]
        self.assertEqual({key: diff for key, diff in apart.items() if diff},
                         {("player_match_stats", dual, self.player["boyle"], self.team["hib"]): filled, ("team_match_stats", dual, None, self.team["hib"]): filled})

    def stored(self, key, xg, shots=(None, None), known=None):
        """A match as the base holds it: the xG and the shots of both sides, and the minutes and passes of its one known player, if any."""
        self.game(key, "beo", "stm", 2, 0, {"guest": ("beo", None)} if known else {})
        for team, figure, count in zip(("beo", "stm"), xg, shots):
            self.db.execute("UPDATE core.team_match_stats SET xg = %s, total_shots = %s WHERE match_id = %s AND team_id = %s", (figure, count, self.match[key], self.team[team]))
        if known:
            self.db.execute("UPDATE core.player_match_stats SET xg = 0 WHERE match_id = %s", (self.match[key],))
            self.db.execute("""INSERT INTO core.opta_player_xmetrics(season_id, match_id, team_id, player_id, minutes, passes_attempted, xg)
                               VALUES (2026, %s, %s, %s, %s, %s, 0)""", (self.match[key], self.team["beo"], self.player["guest"], *known))

    def emptied(self, *keys):
        """By match, whose xG the migration takes away: (the teams', the player's). Those it leaves alone keep their version."""
        read = lambda: {key: self.db.execute("""SELECT (SELECT count(xg) FROM core.team_match_stats WHERE match_id = m.id), (SELECT count(xg) FROM core.player_match_stats WHERE match_id = m.id), revision
                                                FROM core.matches m WHERE id = %s""", (self.match[key],)).fetchone() for key in keys}
        before = read()
        self.repair()
        after = read()
        self.assertEqual({k for k in keys if after[k][2] > before[k][2]}, {k for k in keys if after[k][:2] != before[k][:2]})
        return {k: tuple(a < b for a, b in zip(after[k][:2], before[k][:2])) for k in keys}

    def test_a_match_whose_players_the_base_hardly_knows(self):
        """Its teams tell it: both at 0, no count of their shots that says there were none, and no pass known."""
        self.stored("nobody", (0, 0))
        self.stored("one side", (0, None), (0, None))
        self.stored("goals for shots", (0, 0), (2, 0))
        self.stored("a few minutes", (0, 0), known=(20, 0))
        self.stored("no shot", (0, 0), (0, 0))
        self.stored("passes", (0, 0), known=(90, 31))
        self.stored("one zero", (1.3, 0), known=(20, 0))
        self.assertEqual(self.emptied("nobody", "one side", "goals for shots", "a few minutes", "no shot", "passes", "one zero"),
                         {"nobody": (True, False), "one side": (True, False), "goals for shots": (True, False), "a few minutes": (True, True),
                          "no shot": (False, False), "passes": (False, False), "one zero": (False, False)})

    def test_what_another_provider_gives_stays(self):
        for key in ("linked", "their teams", "their players"):
            self.stored(key, (0, 0), known=(90, 0))
        self.stored("their zeros", (0, 0))
        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('match', 'pitchapi', 'm_linked', %s)", (self.match["linked"],))
        for key, family in (("their teams", "team_stats"), ("their players", "player_stats"), ("their zeros", "team_stats")):
            self.db.execute("UPDATE ops.family_provenance SET provider = 'pitchapi' WHERE match_id = %s AND family = %s", (self.match[key], family))
        self.assertEqual(self.emptied("linked", "their teams", "their players", "their zeros"),
                         {"linked": (False, False), "their teams": (False, True), "their players": (True, False), "their zeros": (False, False)})

    def test_every_advanced_figure_goes_and_a_second_run_writes_nothing(self):
        self.load(before=True)
        # Its teams keep the main provider's zeros, by which a second run finds the match again.
        self.stored("linked", (0, 0), known=(90, 0))
        self.db.execute("INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id) VALUES ('match', 'pitchapi', 'm_linked', %s)", (self.match["linked"],))
        columns = [c for c, in self.db.execute("""SELECT column_name FROM information_schema.columns WHERE table_schema = 'core' AND table_name = 'opta_player_xmetrics'
                                                  AND column_name <> ALL('{season_id,match_id,team_id,player_id,updated_at}')""")]
        self.db.execute(f"UPDATE core.opta_player_xmetrics SET {', '.join(f'{c} = coalesce({c}, 0)' for c in columns)}")
        self.repair()
        self.assertEqual(dict(self.db.execute(f"SELECT match_id, max(num_nonnulls({', '.join(columns)})) FROM core.opta_player_xmetrics GROUP BY 1").fetchall()),
                         {self.match["gap"]: 0, self.match["goals"]: 0, self.match["dual"]: 0, self.match["linked"]: 0, self.match["full"]: len(columns)})
        written = """SELECT 'x', xmin::text, match_id, player_id FROM core.opta_player_xmetrics UNION ALL
                     SELECT 'p', xmin::text, match_id, player_id FROM core.player_match_stats UNION ALL
                     SELECT 't', xmin::text, match_id, team_id FROM core.team_match_stats UNION ALL
                     SELECT 'm', xmin::text, id, revision FROM core.matches UNION ALL
                     SELECT 'd', xmin::text, id::integer, revision::integer FROM ops.dirty_scopes UNION ALL
                     SELECT 'v', xmin::text, resource_id, version::integer FROM ops.resource_versions ORDER BY 1, 3, 4, 2"""
        once = self.db.execute(written).fetchall()
        self.repair()
        self.assertEqual(self.db.execute(written).fetchall(), once)

    def test_the_seasons_are_calculated_again(self):
        from vega import calculator

        season = lambda: self.db.execute("SELECT xg_sum::numeric(6,3)::float8, xg_min, xg_n, goals_sum, minutes FROM agg.player_season_stats WHERE player_id = %s", (self.player["boyle"],)).fetchone()
        self.load(before=True)
        self.db.execute("DELETE FROM ops.dirty_scopes")
        calculator.refresh_competition_season(self.db, self.edition)
        self.assertEqual(season(), (2, 360, 4, 4, 360))  # .8 of two goals, and 90 minutes at 0
        revisions = dict(self.db.execute("SELECT id, revision FROM core.matches").fetchall())
        self.repair()
        ids = lambda *keys: {self.player.get(k) or self.team[k] for k in keys}
        marks = self.db.execute("SELECT scope_kind::text, coalesce(player_id, team_id), competition_season_id FROM ops.dirty_scopes").fetchall()
        self.assertEqual({k: {i for kind, i, _ in marks if kind == k} for k in ("player_season", "team_season", "competition_season")},
                         {"player_season": ids("boyle", "keeper", "guest"), "team_season": ids("hib", "beo"), "competition_season": set()})
        self.assertEqual({e for *_, e in marks}, {self.edition})
        self.assertEqual({k: self.db.execute("SELECT revision FROM core.matches WHERE id = %s", (i,)).fetchone()[0] - revisions[i] for k, i in self.match.items()},
                         {"gap": 1, "goals": 1, "full": 0, "dual": 0})
        self.assertEqual(set(self.db.execute("SELECT resource_kind::text, resource_id FROM ops.resource_versions WHERE updated_at = (SELECT max(updated_at) FROM ops.resource_versions)").fetchall()),
                         {("home", 1), ("match", self.match["gap"]), ("match", self.match["goals"]), ("competition_season", self.edition)} | {("player", i) for i in ids("boyle", "keeper", "guest")})
        calculator.process_dirty(self.db)
        self.assertEqual(season(), (1.2, 180, 2, 4, 360))  # the two matches that were measured, and every goal

    def test_no_shot_is_no_xg_of_0_where_the_match_has_none(self):
        """The man who set up a goal of a match known by its goals: 0 shot and 1 touch in 90 minutes. He is no peer at 0 xG."""
        from vega import calculator

        self.db.execute("UPDATE core.player_match_stats SET touches = 40, total_shots = nullif(coalesce(goals, 0), 0) WHERE match_id = %s", (self.match["full"],))
        self.db.execute("UPDATE core.player_match_stats SET touches = 1, total_shots = 0, assists = 1 WHERE match_id = %s AND player_id = %s", (self.match["goals"], self.player["guest"]))
        # Without an xG: two shots, a line with no figure, no shot counted, and nothing of the shots beside other figures.
        for key, team, player, touches, shots in (("full", "stm", "guest", 30, 2), ("dual", "dun", "guest", None, None), ("dual", "dun", "back", 30, 0), ("dual", "dun", "keeper", 30, None)):
            self.db.execute("""INSERT INTO core.player_match_stats(season_id, match_id, team_id, player_id, position_id, minutes_played, touches, total_shots)
                               VALUES (2026, %s, %s, %s, 105, 90, %s, %s)""", (self.match[key], self.team[team], self.player[player], touches, shots))
        self.load(before=True)
        calculator.refresh_competition_season(self.db, self.edition)  # until the repair, that match shows an xG
        self.repair()
        calculator.process_dirty(self.db)
        # A match no calculation has read yet: nothing says that its zeros are measures, to the API nor to the peers.
        self.game("new", "hib", "stm", 0, 0, {"back": ("stm", None)})
        self.db.execute("UPDATE core.player_match_stats SET touches = 30, total_shots = 0 WHERE match_id = %s", (self.match["new"],))
        before = re.search(r"CREATE OR REPLACE VIEW agg.performance_values AS.*?;\n", (MIGRATION.parent / "203_p0_provider_contract.sql").read_text(), re.S)[0]
        self.db.execute(before.replace("agg.performance_values", "pg_temp.values_before"))
        gone, new = (self.db.execute(f"SELECT * FROM (TABLE {a} EXCEPT ALL TABLE {b}) x").fetchall() for a, b in
                     (("pg_temp.values_before", "agg.performance_values"), ("agg.performance_values", "pg_temp.values_before")))
        self.assertEqual(sorted((line[1], line[2], *line[-2:]) for line in gone),
                         sorted((self.match[match], self.player[player], "xg", 0) for match, player in (("goals", "guest"), ("new", "back"))))
        self.assertEqual(new, [])
        names = {ident: name for known in (self.match, self.player) for name, ident in known.items()}
        read = lambda sql: {(match, names[player]): value for match in self.match for player, value in self.db.execute(sql, (self.match[match],)).fetchall()}
        known = {("full", "boyle"): .9, ("full", "keeper"): 0, ("full", "back"): 0, ("dual", "boyle"): .3, ("dual", "back"): 0, ("dual", "keeper"): 0}
        self.assertEqual(read("SELECT player_id, round(value::numeric, 3)::float8 FROM agg.performance_values WHERE metric = 'xg' AND match_id = %s"), known)
        given = read("SELECT player_id, xg FROM api.player_appearances WHERE match_id = %s")
        self.assertEqual([given[line] for line in (("goals", "guest"), ("new", "back"), ("dual", "guest"), ("dual", "back"), ("dual", "keeper"))], [None, None, None, 0, 0])
        self.assertEqual(self.db.execute("SELECT sum(appearances) FROM agg.performance_distribution WHERE metric = 'xg'").fetchone()[0], len(known))
        self.assertEqual(read("SELECT player_id, value FROM agg.performance_values WHERE metric = 'shots' AND match_id = %s")["goals", "guest"], 0)

    def test_the_search_stays_small(self):
        """A season at a time, on what a season holds: nothing goes to the disk."""
        self.db.execute("INSERT INTO core.seasons(id, label) SELECT y, y || '/' || y + 1 FROM generate_series(2021, 2025) y")
        self.db.execute("SELECT core.ensure_season_partitions(y::smallint) FROM generate_series(2021, 2025) y")
        self.db.execute("""INSERT INTO core.opta_player_xmetrics(season_id, match_id, player_id, minutes, passes_attempted, xg)
                           SELECT 2021 + m % 5, 100000 + m, p, 90, CASE WHEN m % 60 = 0 THEN 0 ELSE 30 END, 0
                           FROM generate_series(1, 9000) m, generate_series(1, 6) p""")
        self.db.execute("ANALYZE core.opta_player_xmetrics")
        search = re.search(r"CREATE TEMP TABLE unmeasured.*?;", MIGRATION.read_text(), re.S)[0]
        with self.db.transaction(force_rollback=True):
            self.db.execute("SET LOCAL work_mem = '4MB'")
            plan = self.db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + search).fetchone()[0]
        plan = plan if isinstance(plan, list) else json.loads(plan)
        self.assertEqual(plan[0]["Plan"]["Temp Written Blocks"], 0)
        self.assertLess(plan[0]["Execution Time"], 2000)


if __name__ == "__main__":
    unittest.main()
