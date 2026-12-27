"""One calculator pass may acknowledge more scopes than its limit, always in collector order."""

import os
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from prerequisites import required  # noqa: E402
from template_base import fresh  # noqa: E402

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_AGG_TEST_DSN")


@required(psycopg and DSN, "psycopg, VEGA_V2_AGG_TEST_DSN")
class DirtyPublicationTest(unittest.TestCase):
    def setUp(self):
        from vega.store import connect_local

        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.db.execute("""
            INSERT INTO core.seasons(id,label) VALUES (2030,'2030/2031');
            SELECT core.ensure_season_partitions(2030);
            INSERT INTO core.competitions(id,name) VALUES (1,'League'),(2,'Cup');
            INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label)
                VALUES (1,1,2030,'2030/2031'),(2,2,2030,'2030/2031');
            INSERT INTO core.teams(id,name) VALUES (1,'A'),(2,'B');
            INSERT INTO core.players(id,name) SELECT g,'P'||g FROM generate_series(1,540) g;
            INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id,home_score,away_score)
                VALUES (1,1,2030,'pitchapi','finished',1,2,1,0),(2,2,2030,'pitchapi','finished',1,2,2,0);
            INSERT INTO core.player_match_stats(season_id,match_id,team_id,player_id,minutes_played,goals)
                VALUES (2030,1,1,1,90,1),(2030,2,1,1,90,2);
        """)
        self.calc = connect_local(DSN)
        self.addCleanup(self.calc.close)
        self.calc.execute("SET ROLE vega_calc")

    def queue(self, edition, players):
        self.db.execute("""
            INSERT INTO ops.dirty_scopes(scope_kind,team_id,competition_season_id) VALUES ('team_season',1,%s)
        """, (edition,))
        self.db.execute("""
            INSERT INTO ops.dirty_scopes(scope_kind,player_id,team_id,competition_season_id)
            SELECT 'player_season',g,1,%s FROM generate_series(%s,1,-1) g
        """, (edition, players))

    def versions(self):
        return {(kind, ident): version for kind, ident, version in self.db.execute("""
            SELECT resource_kind::text,resource_id,version FROM ops.resource_versions WHERE published_at IS NOT NULL
        """)}

    def test_bounded_ordered_writes_and_a_newer_revision(self):
        from vega.calculator import process_dirty

        self.queue(1, 540)
        self.db.execute("""
            INSERT INTO ops.dirty_scopes(scope_kind,player_id,team_id,competition_season_id)
            VALUES ('player_season',1,2,1),('competition_season',NULL,NULL,1)
        """)
        expected = self.db.execute("""
            SELECT id,revision FROM ops.dirty_scopes ORDER BY scope_kind::text,player_id,team_id
        """).fetchall()
        resources = [("competition_season", 1)] + [("player", p) for p in range(1, 541)] + [("team", 1)]
        cleared, published, batches = [], [], []

        class Recorder:
            def __getattr__(spy, name):
                return getattr(self.calc, name)

            @contextmanager
            def pipeline(spy):
                with self.calc.pipeline() as pipe:
                    batches.append([])
                    yield pipe

            def execute(spy, query, params=None, **kwargs):
                if query.startswith("DELETE FROM ops.dirty_scopes"):
                    if not cleared:  # Committed on another connection after the calculator read the marks.
                        self.db.execute("UPDATE ops.dirty_scopes SET revision=revision+1 WHERE player_id=540")
                    cleared.append(params)
                elif query.startswith("INSERT INTO ops.resource_versions"):
                    published.append(params)
                if self.calc.info.pipeline_status == psycopg.pq.PipelineStatus.ON:
                    batches[-1].append(query)
                return self.calc.execute(query, params, **kwargs)

        self.assertEqual(process_dirty(Recorder()), len(expected))
        self.assertEqual(cleared, expected)
        self.assertEqual(published, resources)  # two clubs for one player, one publication
        self.assertEqual(self.versions(), dict.fromkeys(resources, 1))
        self.assertEqual(self.db.execute("SELECT player_id,revision FROM ops.dirty_scopes WHERE scope_kind <> 'cohort'").fetchall(), [(540, 2)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM ops.dirty_scopes WHERE scope_kind='cohort'").fetchone(), (5,))
        self.assertEqual(sum(map(len, batches)), len(expected) + len(resources))
        self.assertEqual(len(batches), 10)  # five groups per phase
        for group in batches:
            self.assertLessEqual(len(group), 128)
            self.assertEqual(len(set(group)), 1, "sync before switching from one kind of write to the next")

    def test_failure_during_publication_rolls_back_just_that_edition(self):
        from vega import calculator

        self.queue(1, 150)
        self.queue(2, 1)  # player 1 and club 1 play in both
        # Fail in the second group, after some versions have already succeeded in the first.
        self.db.execute("""
            ALTER TABLE ops.resource_versions ADD CONSTRAINT refuse_player
            CHECK (resource_kind <> 'player' OR resource_id <> 137)
        """)
        deferred = {}
        with self.assertRaises(psycopg.errors.CheckViolation):
            calculator.process_dirty(self.calc, deferred_rollups=deferred, now=100)
        self.assertEqual(deferred, {2: (100, 100)})
        self.assertEqual(self.db.execute("SELECT competition_season_id FROM ops.deferred_edition_rollups").fetchall(), [(2,)])
        self.assertEqual(self.db.execute("SELECT competition_season_id,count(*) FROM ops.dirty_scopes GROUP BY 1 ORDER BY 1").fetchall(),
                         [(1, 151), (None, 5)])
        self.assertEqual(self.db.execute("SELECT competition_season_id FROM agg.player_season_stats").fetchall(), [(2,)])
        self.assertEqual(self.versions(), {("competition_season", 2): 1, ("player", 1): 1, ("team", 1): 1})
        self.db.execute("ALTER TABLE ops.resource_versions DROP CONSTRAINT refuse_player")
        self.assertEqual(calculator.process_dirty(self.calc, deferred_rollups=deferred, now=101), 151)
        self.assertEqual(deferred, {1: (101, 101), 2: (100, 100)})
        self.assertEqual(calculator.flush_deferred_rollups(self.calc, deferred, force=True), 2)
        self.assertEqual(deferred, {})
        self.assertEqual(self.versions(), {
            ("competition_season", 1): 2, ("competition_season", 2): 2, ("team", 1): 2, ("player", 1): 2,
            **{("player", p): 1 for p in range(2, 151)},
        })
