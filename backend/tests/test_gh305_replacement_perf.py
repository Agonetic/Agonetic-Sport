"""GH #305 / VI-182: SQL indexes, set-based age/value filter views, EXPLAIN buffer bounds,
and exact parity with api.player_replacement_facts (written before migration 190).
"""

import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from prerequisites import required  # noqa: E402
from template_base import fresh  # noqa: E402

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_AGG_TEST_DSN") or os.environ.get("VEGA_V2_TEST_DSN")


@required(DSN and psycopg, "requires a local test DB (VEGA_V2_AGG_TEST_DSN / VEGA_V2_TEST_DSN) and psycopg")
class ReplacementPerformanceMigrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from vega.store import Store

        cls.db = fresh(DSN)
        with cls.db.transaction():
            Store(cls.db).season("2026/2027")
            cls.db.execute(
                """INSERT INTO core.seasons(id, label)
                   SELECT y, y::text || '/' || (y + 1)::text FROM generate_series(1850, 2020) y
                   ON CONFLICT DO NOTHING"""
            )
            for i in range(1, 31):
                cls.db.execute("INSERT INTO core.competitions(id, name, kind) VALUES (%s, %s, 'league') ON CONFLICT DO NOTHING", (i, f"L{i}"))
                cls.db.execute("INSERT INTO core.competition_seasons(id, competition_id, season_id, native_label) VALUES (%s, %s, 2026, '2026/2027') ON CONFLICT DO NOTHING", (i, i))
            cls.db.execute(
                """INSERT INTO core.players(id, name, birth_date)
                   SELECT g, 'P' || g, CASE WHEN g % 3 = 0 THEN NULL ELSE date '1990-01-01' + (g % 5000) END
                   FROM generate_series(1, 5000) g"""
            )
            cls.db.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id)
                   SELECT 'player', 'transfermarkt', (100000 + g)::text, g FROM generate_series(1, 3500) g"""
            )
            cls.db.execute(
                """INSERT INTO core.provider_players(provider, provider_key, birth_date, read_on)
                   SELECT 'transfermarkt', (100000 + g)::text, date '1996-01-01' + (g % 4000), current_date
                   FROM generate_series(1, 3500) g"""
            )
            cls.db.execute(
                """INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule, quarantined_at, quarantine_reason)
                   SELECT 'player', 'transfermarkt', (100000 + g)::text, g, 'exact',
                          CASE WHEN g % 250 = 0 THEN now() END,
                          CASE WHEN g % 250 = 0 THEN 'conflict' END
                   FROM generate_series(1, 3500) g"""
            )
            cls.db.execute(
                """INSERT INTO core.player_market_values(player_id, valued_at, value_eur, source, as_of, absent_since)
                   SELECT g, date '2025-01-01' + (k * 90), (1000000 * ((g + k) % 100 + 1))::bigint, 'transfermarkt', current_date,
                          CASE WHEN k = 4 AND g % 10 = 0 THEN date '2026-02-01' END
                   FROM generate_series(1, 3500) g, generate_series(1, 4) k"""
            )
            cls.db.execute("INSERT INTO agg.embedding_models(season_id, version, players, statistics, variance_kept) VALUES (2026, 'v1', 5000, 30, 0.85)")
            cls.db.execute(
                """INSERT INTO agg.player_embeddings(season_id, player_id, minutes, women, e1,e2,e3,e4,e5,e6,e7,e8,e9,e10)
                   SELECT 2026, g, 900, false, (g%97)/10.0, (g%89)/10.0, (g%83)/10.0, (g%79)/10.0, (g%73)/10.0,
                          (g%71)/10.0, (g%67)/10.0, (g%61)/10.0, (g%59)/10.0, (g%53)/10.0
                   FROM generate_series(1, 5000) g"""
            )
            cls.db.execute(
                """INSERT INTO agg.player_grade_editions(season_id, competition_season_id, player_id, grade_count, grade_minutes, zm_sum)
                   SELECT 2026, ((g + k) % 30) + 1, g, 8, 720, 400.0
                   FROM generate_series(1, 5000) g, generate_series(0, 2) k"""
            )
        cls.db.execute("VACUUM ANALYZE")

    @classmethod
    def tearDownClass(cls):
        for schema in ("api", "ops", "agg", "core"):
            cls.db.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        cls.db.close()

    def test_dispute_on_previous_owner_follows_only_the_current_key(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("INSERT INTO core.teams(id, name) VALUES (7101, 'Current Club')")
            x("""INSERT INTO core.player_contracts(player_id,team_id,start_date,end_date,source,as_of)
                 VALUES (1,7101,current_date-300,current_date+300,'transfermarkt',current_date)""")
            x("UPDATE core.players SET merged_into=1 WHERE id=4001")
            x("UPDATE ops.provider_links SET entity_id=4001 WHERE provider_key='100001'")
            x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                 VALUES ('player','transfermarkt','901100',2,false)""")
            x("""INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at,quarantine_reason)
                 VALUES ('player','transfermarkt','901100',4002,'exact',now(),'conflict')""")
            before = x("""SELECT xmin::text,* FROM core.player_market_values
                          WHERE player_id IN (1,2) ORDER BY player_id,valued_at""").fetchall()
            self.assertEqual(len(before), 8)
            def profile():
                return x("""SELECT contract_until IS NOT NULL, market_value_eur IS NOT NULL FROM api.player_profiles
                            WHERE player_id=1""").fetchone()
            self.assertEqual(profile(), (True, True))
            x("UPDATE ops.provider_links SET quarantined_at=now(),quarantine_reason='conflict' WHERE provider_key='100001'")
            x("SET LOCAL ROLE vega_read")
            with self.subTest("same rule as contract"):
                self.assertEqual(profile(), (False, False))
            for table, field, extra, expected in [
                    ("player_market_values", "player_id", "", [2] * 4),
                    ("player_replacement_facts", "player_key", "AND season_id=2026", [2]),
                    ("player_replacement_values", "player_key", "AND season_id=2026", [2])]:
                with self.subTest(table=table):
                    query = f"SELECT {field} FROM api.{table} WHERE {field} IN (1,2,250) AND value_eur IS NOT NULL {extra}"
                    self.assertEqual([r[0] for r in x(query)], expected)
            x("RESET ROLE")
            x("UPDATE ops.provider_links SET quarantined_at=NULL,quarantine_reason=NULL WHERE provider_key='100001'")
            self.assertEqual(profile(), (True, True))
            self.assertEqual(x("""SELECT xmin::text,* FROM core.player_market_values
                                  WHERE player_id IN (1,2) ORDER BY player_id,valued_at""").fetchall(), before)

    def test_retired_quarantine_changes_linked_facts_and_their_versions_only(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            x("INSERT INTO core.teams(id, name) VALUES (7101, 'Current Club')")
            x("""INSERT INTO core.player_contracts(player_id,team_id,start_date,end_date,source,as_of)
                 VALUES (3,7101,current_date-300,current_date+300,'transfermarkt',current_date)""")
            def facts():
                return x("""SELECT p.contract_until IS NOT NULL, p.market_value_eur IS NOT NULL,
                                   f.age IS NOT NULL, f.value_eur IS NOT NULL, a.age IS NOT NULL
                            FROM api.player_profiles p
                            JOIN api.player_replacement_facts f ON f.player_key=p.player_id
                            JOIN api.player_replacement_ages a USING (season_id, player_key)
                            WHERE p.player_id=3 AND f.season_id=2026""").fetchone()
            version = "SELECT api.data_version(ARRAY['api.player_replacement_ages','api.player_replacement_facts'], NULL)"
            before = x(version).fetchone()[0]
            self.assertIsNotNone(before)
            self.assertEqual(facts(), (True,) * 5)
            x("""INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                     release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
                 VALUES ('player','transfermarkt','old-key',3,'r1','v1',repeat('a',64),'forward','tier0a','pitchapi','p_aaaab3','quarantined')""")
            x("SET LOCAL ROLE vega_read")
            self.assertNotEqual(x(version).fetchone()[0], before)
            self.assertEqual(facts(), (False,) * 5)
            x("RESET ROLE")
            x("UPDATE ops.reep_links SET status='superseded' WHERE target_provider='transfermarkt' AND target_key='old-key'")
            self.assertEqual(facts(), (True,) * 5)

    def test_undisputed_values_except_all_and_bounded_read_plan(self):
        x = self.db.execute
        for scope in ("", "AND v.player_id=2"):
            expected = """SELECT v.player_id,v.valued_at,v.value_eur::float8,v.absent_since
                          FROM core.player_market_values v WHERE v.source='transfermarkt' AND v.value_eur>=0
                          AND NOT EXISTS (SELECT 1 FROM ops.provider_links l WHERE l.entity_type='player'
                            AND l.provider='transfermarkt' AND l.entity_id=v.player_id AND l.quarantined_at IS NOT NULL) """ + scope
            actual = """SELECT v.player_id,v.valued_at,v.value_eur,v.absent_since FROM api.player_market_values v
                        WHERE true """ + scope
            self.assertEqual(x(f"({expected} EXCEPT ALL {actual}) UNION ALL ({actual} EXCEPT ALL {expected})").fetchall(), [])
            plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + actual).fetchone()[0][0]["Plan"]
            self.assertEqual(plan["Temp Written Blocks"], 0)
            if scope:
                self.assertLess(plan["Shared Hit Blocks"] + plan["Shared Read Blocks"], 100)
                self.assertEqual(plan["Actual Rows"], 4)

    def test_gh305_f_indexes_views_grants_and_data_version_tracking(self):
        indexes = {
            r[0]
            for r in self.db.execute(
                """SELECT indexname FROM pg_indexes
                   WHERE (schemaname = 'agg' AND tablename = 'player_grade_editions')
                      OR (schemaname = 'ops' AND tablename = 'provider_links')
                      OR (schemaname = 'core' AND tablename = 'player_market_values')"""
            ).fetchall()
        }
        for name in (
            "player_grade_editions_season_player",
            "provider_links_quarantined_key",
            "provider_links_quarantined_entity",
            "player_market_values_tm_active",
        ):
            self.assertIn(name, indexes, f"missing index {name}")

        # Both set-based views exist, are readable by vega_read (not writable), and tracked by ops.data_relations.
        for view in ("api.player_replacement_ages", "api.player_replacement_values"):
            self.assertTrue(self.db.execute("SELECT has_table_privilege('vega_read', %s, 'SELECT')", (view,)).fetchone()[0], view)
            self.assertFalse(self.db.execute("SELECT has_table_privilege('vega_read', %s, 'INSERT')", (view,)).fetchone()[0], view)
            self.assertIsNotNone(self.db.execute("SELECT relation FROM ops.data_relations WHERE relation = %s", (view,)).fetchone(), view)

    def test_gh305_e_exact_parity_with_player_replacement_facts(self):
        age_diffs = self.db.execute(
            """SELECT count(*) FROM api.player_replacement_facts f
               FULL JOIN api.player_replacement_ages a USING (season_id, player_key)
               WHERE f.season_id = 2026 AND (f.age IS DISTINCT FROM a.age)"""
        ).fetchone()[0]
        self.assertEqual(age_diffs, 0)

        val_diffs = self.db.execute(
            """SELECT count(*) FROM api.player_replacement_facts f
               LEFT JOIN api.player_replacement_values v
                 ON v.season_id = f.season_id AND v.player_key = f.player_key
               WHERE f.season_id = 2026 AND (f.value_eur IS DISTINCT FROM v.value_eur)"""
        ).fetchone()[0]
        self.assertEqual(val_diffs, 0)

    def test_gh305_e_and_f_explain_plans_use_new_index_and_bounded_buffers(self):
        # 1. Lookup of 40 players in api.player_replacement_facts must use player_grade_editions_season_player.
        plan = "\n".join(
            line for (line,) in self.db.execute(
                """EXPLAIN (ANALYZE, BUFFERS)
                   SELECT n.player_key, x.grade
                   FROM (SELECT 2026::smallint AS season_id, k AS player_key FROM unnest(%s::int[]) k) n
                   CROSS JOIN LATERAL (
                     SELECT * FROM api.player_replacement_facts v
                     WHERE v.season_id = n.season_id AND v.player_key = n.player_key OFFSET 0
                   ) x""",
                (list(range(2, 42)),),
            ).fetchall()
        )
        self.assertIn("player_grade_editions_season_player", plan)

        # 2. Filtered replacement gate on 5,000 players + 170 seasons stays well under 5,000 buffers.
        squares = "+".join(f"power(o.e{i}-me.e{i},2)" for i in range(1, 11))
        plan_both = self.db.execute(
            f"""EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
                WITH me AS (SELECT * FROM api.player_embedding_vectors WHERE season_id = 2026::smallint AND player_key = 1),
                     d AS (SELECT o.season_id, o.player_key, sqrt({squares}) AS distance
                           FROM api.player_embedding_vectors o
                           JOIN me ON o.season_id = me.season_id AND o.women = me.women AND o.player_key <> me.player_key),
                     m AS (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY distance) AS median, count(*)::int AS players FROM d),
                     c AS MATERIALIZED (SELECT d.season_id, d.player_key, d.distance FROM d CROSS JOIN m WHERE d.distance < m.median),
                     f AS MATERIALIZED (
                       SELECT c.season_id, c.player_key, c.distance FROM c
                       JOIN api.player_replacement_ages a ON a.season_id = 2026::smallint AND a.player_key = c.player_key AND a.age <= 25
                       JOIN api.player_replacement_values v ON v.season_id = 2026::smallint AND v.player_key = c.player_key AND v.value_eur <= 50000000
                     ),
                     n AS (SELECT * FROM f ORDER BY distance, player_key LIMIT 300)
                SELECT n.player_key, n.distance, m.median, m.players, (SELECT count(*)::int FROM f) AS matched
                FROM m LEFT JOIN n ON true ORDER BY n.distance, n.player_key"""
        ).fetchone()[0][0]["Plan"]
        buffers = plan_both.get("Shared Hit Blocks", 0) + plan_both.get("Shared Read Blocks", 0)
        self.assertLess(buffers, 5000, f"expected bounded buffers (<5000), got {buffers}")


if __name__ == "__main__":
    unittest.main()
