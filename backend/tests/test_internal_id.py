"""Public links must keep their meaning when a read resolves many of them together."""

import json
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from prerequisites import required
from template_base import fresh, is_disposable_local_dsn

try:
    import psycopg
except ImportError:
    psycopg = None

DSN = os.environ.get("VEGA_V2_SOURCES_TEST_DSN")


@required(DSN and psycopg, "requires a disposable local sources DB and psycopg")
class InternalId(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_sources_test",)):
            raise RuntimeError("dedicated local sources DB required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)
        x = cls.db.execute
        with cls.db.transaction():
            x("""INSERT INTO core.seasons(id,label) VALUES (2030,'2030/2031'),(2031,'2031/2032');
                 INSERT INTO core.competitions(id,name,kind) VALUES (1,'League','league');
                 INSERT INTO core.competition_seasons(id,competition_id,season_id,native_label)
                   VALUES (1,1,2030,'2030'), (2,1,2031,'2031');
                 INSERT INTO core.teams(id,name) SELECT i,'Team '||i FROM generate_series(1,1000) i;
                 INSERT INTO core.players(id,name) SELECT i,'Player '||i FROM generate_series(1,1000) i;
                 UPDATE core.players SET merged_into=1 WHERE id IN (2,3);
                 UPDATE core.teams SET merged_into=1 WHERE id IN (2,3);
                 INSERT INTO core.player_native_aliases(player_id) VALUES (2),(4);
                 INSERT INTO core.matches(id,competition_season_id,season_id,source,status,home_team_id,away_team_id)
                   SELECT i,1+i%2,2030+i%2,'pitchapi','not_started',1,5 FROM generate_series(1,2000) i;
                 INSERT INTO core.match_redirects(old_match_id,match_id)
                   SELECT i+2019,i FROM generate_series(1,500) i;
                 INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id)
                   SELECT 'match','pitchapi','m_'||lpad(i::text,6,'0'),i FROM generate_series(1,2000) i;
                 INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current) VALUES
                   ('match','pitchapi','m_ABCdef',1,false), ('player','pitchapi','p_ABCdef',1,true),
                   ('team','pitchapi','t_ABCdef',1,true), ('player','pitchapi','p_former',3,false),
                   ('team','pitchapi','t_merged',2,true), ('player','pitchapi','p_merged',2,true),
                   ('match','pitchapi','m_v0002021',2000,false), ('player','pitchapi','p_v0000007',6,true),
                   ('team','pitchapi','t_former',3,false), ('player','pitchapi','p_later1',4,true),
                   ('player','pitchapi','p_orphan',9999,true), ('team','pitchapi','t_orphan',9999,false),
                   ('competition','pitchapi','l_former',1,false), ('competition','pitchapi','l_ABCdef',1,true),
                   ('coach','pitchapi','c_ABCdef',1,true), ('venue','pitchapi','v_ABCdef',1,true),
                   ('referee','pitchapi','r_ABCdef',1,true), ('asset','pitchapi','a_ABCdef',1,true),
                   ('player','other','p_other1',1,true);
                 -- A dangling key after the target disappeared.
                 DELETE FROM core.matches WHERE id=2000;
                 ANALYZE core.match_redirects; ANALYZE core.matches; ANALYZE core.teams; ANALYZE core.players; ANALYZE core.provider_ids""")

    def test_current_batch_skips_per_key_planning(self):
        # A presence read receives up to 200 match keys. Count plans on a new
        # connection, scoped to this disposable database's inner match lookups.
        with psycopg.connect(DSN) as conn:
            x = conn.execute
            x("SET LOCAL pg_stat_statements.track = 'all'")
            x("SET LOCAL pg_stat_statements.track_planning = on")

            def totals():
                return x("""SELECT coalesce(sum(calls), 0), coalesce(sum(plans), 0)
                              FROM public.pg_stat_statements
                             WHERE dbid = (SELECT oid FROM pg_database WHERE datname=current_database())
                               AND NOT toplevel AND query LIKE '%core.match_redirects%'""").fetchone()

            before = totals()
            x("SET LOCAL ROLE vega_read")
            for _ in range(2):
                rows = x("SELECT id FROM api.batch_internal_ids('match',%s)",
                         ([f"m_{n:06}" for n in range(1, 201)],)).fetchall()
                self.assertEqual(rows, [(n,) for n in range(1, 201)])
            x("RESET ROLE")
            self.assertEqual(totals(), before)
            # A mixed batch still calls 197 once per old link, with a shared plan.
            x("SET LOCAL ROLE vega_read")
            keys = ["m_000101"] + [f"m_v{n:07}" for n in range(2020, 2219)]
            rows = x("SELECT id FROM api.batch_internal_ids('match',%s)", (keys,)).fetchall()
            self.assertEqual(rows, [(101,)] + [(n,) for n in range(1, 200)])
            x("RESET ROLE")
            calls, plans = totals()
            self.assertEqual(calls - before[0], 199)
            self.assertEqual(plans - before[1], 1)

    def test_cold_keys(self):
        for mode in ("auto", "force_custom_plan", "force_generic_plan"):
            for key, expected in (("m_v9999X99", None), ("m_ABCdef", 1), ("m_v0002020", 1), (None, None)):
                with self.subTest(mode=mode, key=key), psycopg.connect(DSN) as conn:
                    conn.execute(f"SET LOCAL plan_cache_mode = {mode}")
                    conn.execute("SET LOCAL ROLE vega_read")
                    for _ in range(7):
                        rows = conn.execute("SELECT public_id, id FROM api.batch_internal_ids('match', %s::text[])",
                                            ([key, "m_000101", key],)).fetchall()
                        self.assertEqual(rows, [(key, expected), ("m_000101", 101), (key, expected)])
                    self.assertEqual(conn.execute("SHOW plan_cache_mode").fetchone(), (mode,))

    def test_matches_the_published_lookup(self):
        x = self.db.execute
        with self.db.transaction(force_rollback=True):
            for keys in (None, []):
                self.assertEqual(x("SELECT * FROM api.batch_internal_ids('match',%s::text[])", (keys,)).fetchall(), [])
            x("""CREATE TEMP TABLE examples AS
                 SELECT entity_type AS kind, provider_key AS key FROM core.provider_ids
                 UNION ALL
                 SELECT k, v FROM unnest(enum_range(NULL::core.entity_type) || ARRAY[NULL::core.entity_type]) k
                 CROSS JOIN unnest(ARRAY[NULL,'','x','m_v0002020','m_v0000001','m_v9999999','m_vabcdefgh',
                      'm_v99999999999999999','p_v0000001','p_v0000002','p_v0000003','p_v0000004',
                      'p_v0000005','t_v0000001','t_v0000002','t_v0000005','l_v0000001','c_v0000002',
                      'v_v0000002','r_v0000002','a_v0000002','p_ABCdef','p_ABCdef','p_abcDEF']) v""")

            def state():
                return [x(f"SELECT xmin::text, t.* FROM core.{name} t ORDER BY t.ctid").fetchall()
                        for name in ("provider_ids", "matches", "players", "teams", "player_native_aliases", "match_redirects")]

            before = state()
            x("CREATE TEMP TABLE expected AS SELECT kind,key,api.internal_id(kind,key) AS id FROM examples")
            for _ in range(2):
                self.assertEqual(x("""WITH batches AS (SELECT kind,array_agg(key) keys FROM examples GROUP BY kind),
                                      actual AS MATERIALIZED (
                                        SELECT kind, public_id, id FROM batches
                                        CROSS JOIN LATERAL api.batch_internal_ids(kind,keys))
                                      (TABLE expected EXCEPT ALL TABLE actual)
                                      UNION ALL
                                      (TABLE actual EXCEPT ALL TABLE expected)""").fetchall(), [])
                self.assertEqual(state(), before)

    def test_reuses_plans_but_sees_new_owners(self):
        with self.db.transaction(force_rollback=True):
            x = self.db.execute
            lookup = "SELECT id FROM api.batch_internal_ids('player', ARRAY['p_ABCdef'])"
            for _ in range(8):
                self.assertEqual(x(lookup).fetchone(), (1,))
            x("UPDATE core.provider_ids SET entity_id=5 WHERE provider_key='p_ABCdef'")
            self.assertEqual(x(lookup).fetchone(), (5,))
            x("UPDATE core.players SET merged_into=1 WHERE id=5")
            self.assertEqual(x(lookup).fetchone(), (1,))

    def test_role_boundary(self):
        with self.db.transaction(force_rollback=True):
            x = self.db.execute
            row = x("""SELECT p.proowner = n.nspowner, prosecdef, provolatile, proisstrict, proparallel, proconfig,
                              EXISTS (SELECT FROM aclexplode(coalesce(proacl, acldefault('f', proowner))) WHERE grantee = 0)
                         FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                        WHERE p.oid='api.batch_internal_ids(core.entity_type,text[])'::regprocedure""").fetchone()
            self.assertEqual(row, (True, True, "s", False, "u", ["search_path=pg_catalog", "plan_cache_mode=force_generic_plan"], False))
            for role in ("vega_read", "vega_collect", "vega_calc"):
                grants = x("SELECT has_function_privilege(%s, 'api.batch_internal_ids(core.entity_type,text[])', 'execute')",
                           (role,)).fetchone()
                self.assertEqual(grants, (role == "vega_read",))

    def test_data_tracking_keeps_all_scalar_sources(self):
        def sources(name):
            return {r[0] for r in self.db.execute("SELECT source FROM ops.data_sources WHERE relation=%s", (name,))}
        original = sources("api.internal_id")
        self.assertIn("core.provider_ids", original)
        self.assertEqual(sources("api.batch_internal_ids"), original)

    def test_plans_touch_only_the_requested_keys(self):
        # EXPLAIN of a SECURITY DEFINER call hides its inner queries. Ask the
        # server for those plans as well, through notices on this connection.
        with psycopg.connect(DSN) as conn:
            x = conn.execute
            notices = []
            conn.add_notice_handler(lambda diag: notices.append(diag.message_primary))
            x("LOAD 'auto_explain'")
            x("""SET LOCAL auto_explain.log_nested_statements = on;
                 SET LOCAL auto_explain.log_format = json;
                 SET LOCAL auto_explain.log_analyze = on;
                 SET LOCAL auto_explain.log_buffers = on;
                 SET LOCAL auto_explain.log_level = notice;
                 SET LOCAL auto_explain.log_min_duration = 0;
                 SET LOCAL ROLE vega_read""")
            for kind, keys in (("match", [f"m_{n:06}" for n in range(1, 201)]), ("match", ["m_v0002020"]),
                               ("player", ["p_ABCdef", "p_v0000002"]), ("team", ["t_ABCdef", "t_former"]),
                               ("competition", ["l_ABCdef"])):
                with self.subTest(kind=kind, first=keys[0]):
                    notices.clear()
                    plan = x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * FROM api.batch_internal_ids(%s,%s)",
                             (kind, keys)).fetchone()[0][0]
                    self.assertEqual(plan["Plan"]["Temp Written Blocks"], 0)
                    self.assertEqual(plan["Plan"]["Actual Rows"], len(keys))
                    nested = [json.loads(msg[msg.index("{"):])["Plan"] for msg in notices if "{" in msg]
                    scans = []
                    while nested:
                        node = nested.pop()
                        self.assertEqual(node.get("Temp Written Blocks", 0), 0)
                        nested.extend(node.get("Plans", []))
                        if node.get("Actual Loops") and "Relation Name" in node:
                            scans.append(node)
                            self.assertIn(node["Relation Name"], {"matches", "provider_ids", "match_redirects",
                                                                  "players", "player_native_aliases", "teams"})
                            self.assertLessEqual(node["Actual Rows"] * node["Actual Loops"], len(keys))
                            self.assertIn("Index Cond", node)
                    self.assertTrue(scans, notices)
