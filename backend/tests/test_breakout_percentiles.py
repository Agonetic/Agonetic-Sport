"""PostgreSQL 18: placing a player among regulars must not scan them again per player."""

import os
import unittest
from unittest.mock import patch

from template_base import fresh, is_disposable_local_dsn
from vega import breakout

DSN = os.getenv("VEGA_V2_SOURCES_TEST_DSN")
PARAMS = dict(season=2030, minutes=breakout.MIN_MINUTES, top=breakout.TOP_SHARE,
              regulars=breakout.MIN_REGULARS, age=breakout.MAX_AGE)

# Original strict comparison, on a fixture where everyone is young and has no past season.
REFERENCE = f"""
WITH {breakout._SOURCE_CTE},
regular AS (
  SELECT universe, role, rate FROM pool WHERE eligible AND linked AND rate IS NOT NULL),
cut AS (
  SELECT universe, role, percentile_cont(%(top)s) WITHIN GROUP (ORDER BY rate) AS threshold,
    count(*) AS regulars, greatest(stddev_pop(rate), 1e-6) AS role_sd
  FROM regular GROUP BY universe, role)
SELECT p.player_id, p.role, p.team_id, p.universe, p.minutes, p.rate,
  (SELECT count(*) FILTER (WHERE r.rate < p.rate) * 100.0 / count(*)
   FROM regular r WHERE r.universe = p.universe AND r.role = p.role) AS percentile,
  c.regulars, c.threshold, c.role_sd
FROM pool p JOIN cut c USING (universe, role)
WHERE {breakout._CANDIDATES} AND p.rate >= c.threshold AND c.regulars >= %(regulars)s
"""


def nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from nodes(child)


@unittest.skipUnless(DSN, "requires a disposable PostgreSQL 18 database")
class BreakoutPercentiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN, exact=("vega_v2_sources_test",)):
            raise RuntimeError("local disposable database required")
        cls.db = fresh(DSN)
        cls.addClassCleanup(cls.db.close)
        cls.db.execute("""
            INSERT INTO core.seasons(id,label) VALUES (2029,'2029/2030'), (2030,'2030/2031');
            SELECT core.ensure_season_partitions(2030);
            INSERT INTO core.players(id,name,birth_date)
              SELECT i,'Player '||i,'2007-08-02' FROM generate_series(1,3200) i;
            INSERT INTO agg.level_runs(id,season_id,version,status,settings)
              VALUES (1,2030,'fixture','published','{}');
            INSERT INTO agg.player_level(season_id,player_id,position,universe,eligible,linked,minutes,
                   level,own,blocks,starts,club,start_share,club_level,score,rank,position_rank,run_id)
              SELECT 2030,800*c+i,CASE WHEN c%2=0 THEN 'FW' ELSE 'CB' END,
                     CASE WHEN c<2 THEN 'men' ELSE 'women' END,i<=600,i NOT IN (100,601),
                     CASE WHEN i<=600 THEN 900 WHEN i=602 THEN 269 ELSE 270 END,
                     0,CASE WHEN c=3 THEN 5 WHEN i<=600 THEN i%100-50*c ELSE 80+i%25-50*c END,
                     0,0,0,0,0,0,800*c+i,i,1
              FROM generate_series(0,3) c CROSS JOIN generate_series(1,800) i;
            ANALYZE core.players;
            ANALYZE agg.player_level""")

    def setUp(self):
        self.x = self.db.execute
        self.enterContext(self.db.transaction(force_rollback=True))
        self.x("SET LOCAL work_mem='32MB'")

    def test_strict_percentiles_and_bounded_scans(self):
        self.x("SET LOCAL ROLE vega_calc")
        versions = "SELECT id, xmin, updated_at FROM core.players ORDER BY id"
        before = self.x(versions).fetchall()
        delta = self.x(f"""WITH expected AS ({REFERENCE}), actual AS ({breakout.FLAG})
            (TABLE actual EXCEPT ALL TABLE expected)
            UNION ALL (TABLE expected EXCEPT ALL TABLE actual)""", PARAMS).fetchall()
        self.assertEqual(delta, [])
        rows = self.x(breakout.FLAG, PARAMS).fetchall()
        self.assertEqual(len(rows), 4 * 198)
        self.assertEqual(rows, sorted(rows, key=lambda x: (-x[6], -x[5], x[0])))
        self.assertEqual({r[6] for r in rows if r[0] > 2400}, {0})  # Every rate tied.
        self.assertEqual(self.x(versions).fetchall(), before)

        plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + breakout.FLAG, PARAMS).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Temp Written Blocks"], 0)
        partitions = {r[0] for r in self.x("SELECT relname FROM pg_class WHERE relispartition")}
        self.assertFalse(partitions.intersection(n.get("Relation Name") for n in nodes(plan)))
        # Count even the rows rejected by the role/universe filter on a rescan.
        visits = sum((n["Actual Rows"] + n.get("Rows Removed by Filter", 0)) * n["Actual Loops"]
                     for n in nodes(plan) if "Scan" in n["Node Type"])
        self.assertLess(visits, 12 * 3200)

    def test_no_candidates_skips_placement(self):
        self.x("UPDATE agg.player_level SET eligible=true")
        self.x("SET LOCAL ROLE vega_calc")
        plan = self.x("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + breakout.FLAG, PARAMS).fetchone()[0][0]["Plan"]
        self.assertEqual(plan["Actual Rows"], 0)
        self.assertFalse(any(n["Actual Rows"] for n in nodes(plan) if n["Node Type"] == "WindowAgg"))

    def test_tied_cut_and_minimum_role_size(self):
        # 23 of 30 regulars below the cut, seven tied at it. The other role has only 29.
        self.x("""
            DELETE FROM agg.player_level
              WHERE player_id>30 AND player_id NOT BETWEEN 801 AND 829 AND player_id NOT IN (603,604,605,1403);
            UPDATE agg.player_level SET own=CASE WHEN player_id<=23 THEN -1
              WHEN player_id IN (604,1403) THEN 101 WHEN player_id=605 THEN 99 ELSE 100 END""")
        self.x("SET LOCAL ROLE vega_calc")
        rows = self.x(breakout.FLAG, PARAMS).fetchall()
        self.assertEqual([(r[0], r[7], r[8]) for r in rows], [(604, 30, 100), (603, 30, 100)])
        self.assertEqual(rows[0][6], 100)
        self.assertAlmostEqual(float(rows[1][6]), 23 * 100 / 30)

    def test_only_undisputed_birth_dates_can_put_players_on_the_breakout_list(self):
        self.x("""
            UPDATE core.players SET birth_date=NULL WHERE id>600;
            INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
              ('player','transfermarkt','603',603), ('player','opta','604',604),
              ('player','transfermarkt','605',605), ('player','transfermarkt','606',606);
            INSERT INTO core.provider_players(provider,provider_key,birth_date,read_on)
              SELECT provider,provider_key,'2007-08-02','2030-01-01' FROM core.provider_ids WHERE entity_type='player';
            INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
              VALUES ('player','transfermarkt','retired',606,'fixture',now());
            INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                    release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
              VALUES ('player','transfermarkt','old',603,'a','s',repeat('0',64),'forward','tier0a','opta','o','quarantined'),
                     ('player','transfermarkt','605',501,'b','s',repeat('0',64),'forward','tier0a','opta','p','quarantined')""")
        for held in (True, False):
            with self.subTest(held=held):
                if not held:
                    self.x("UPDATE ops.reep_links SET status='superseded'")
                self.x("SET LOCAL ROLE vega_calc")
                breakout.refresh(self.db, 2030)
                self.x("RESET ROLE")
                self.assertEqual({p for p, in self.x("SELECT player_id FROM agg.player_breakouts WHERE season_id=2030")},
                                 {604} if held else {603, 604, 605})

    def test_published_season_follows_birth_evidence_without_rebuilding_it(self):
        x = self.x
        x("""
            UPDATE core.players SET birth_date=NULL WHERE id>600 AND id<>607;
            INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
              ('player','transfermarkt','603',603), ('player','opta','604',604),
              ('player','transfermarkt','605',605), ('player','opta','1605',605),
              ('player','transfermarkt','606',606), ('player','transfermarkt','607',607);
            INSERT INTO core.provider_players(provider,provider_key,birth_date,read_on)
              SELECT provider,provider_key,'2007-08-02','2030-01-01' FROM core.provider_ids WHERE entity_type='player'""")
        x("SET LOCAL ROLE vega_calc")
        breakout.refresh(self.db, 2030)
        x("RESET ROLE")
        def published():
            x("SET LOCAL ROLE vega_read")
            rows = x("SELECT player_key,rank FROM api.player_breakouts WHERE season_id=2030 ORDER BY rank").fetchall()
            total = x("SELECT flagged FROM api.breakout_runs WHERE season_id=2030").fetchone()[0]
            x("RESET ROLE")
            self.assertEqual(total, len(rows))
            self.assertEqual([r for _, r in rows], list(range(1, total+1)))
            return [p for p, _ in rows]
        initial = published()
        self.assertEqual(set(initial), {603, 604, 605, 606, 607})
        x("""
            INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
              VALUES ('player','transfermarkt','retired',603,'fixture',now()),
                     ('player','opta','604',604,'fixture',now()),
                     ('player','transfermarkt','605',501,'fixture',now()),
                     ('player','transfermarkt','607',607,'fixture',now());
            INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                    release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
              VALUES ('player','transfermarkt','606',502,'b','s',repeat('0',64),'forward','tier0a','opta','p','quarantined')""")
        self.assertEqual(published(), [p for p in initial if p in (605, 607)])
        x("UPDATE ops.provider_links SET quarantined_at=NULL; UPDATE ops.reep_links SET status='superseded'")
        self.assertEqual(published(), initial)

    def test_saved_list_and_fresh_calculation_pick_the_same_verified_birth(self):
        x = self.x
        x("""
            UPDATE core.players SET birth_date=NULL WHERE id>600;
            INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
              ('player','transfermarkt','603',603), ('player','opta','604',604),
              ('player','transfermarkt','605',605), ('player','opta','1605',605),
              ('player','opta','606',606), ('player','opta','607',607);
            INSERT INTO core.provider_players(provider,provider_key,birth_date,read_on)
              SELECT provider,provider_key,'2007-08-02','2030-01-01' FROM core.provider_ids WHERE entity_type='player'""")
        x("SET LOCAL ROLE vega_calc")
        breakout.refresh(self.db, 2030)
        x("RESET ROLE")
        def verify(wanted):
            x("SET LOCAL ROLE vega_read")
            visible = {p for p, in x("SELECT player_key FROM api.player_breakouts WHERE season_id=2030")}
            x("RESET ROLE")
            x("SET LOCAL ROLE vega_calc")
            recalculated = {r[0] for r in x(breakout.FLAG, PARAMS)}
            x("RESET ROLE")
            self.assertEqual((visible, recalculated), (wanted, wanted))
        verify({603, 604, 605, 606, 607})
        x("""
            UPDATE core.players SET birth_date='2007-08-01' WHERE id=603;
            UPDATE core.provider_players SET birth_date='2007-08-01' WHERE provider_key='605';
            INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
              VALUES ('player','transfermarkt','605',605,'fixture',now()),
                     ('player','opta','former',607,'fixture',now());
            INSERT INTO ops.reep_links(entity_type,target_provider,target_key,entity_id,reep_id,release_stamp,
                    release_sha256,direction,anchor_tier,anchor_provider,anchor_key,status)
              SELECT 'player','opta',k,p,k,'s',repeat('0',64),'forward','tier0a','transfermarkt','a','quarantined'
              FROM (VALUES ('604',500),('1605',605),('old',606)) AS d(k,p)""")
        with self.subTest(state="both sources on hold or date at the cutoff"):
            verify(set())
        x("UPDATE ops.reep_links SET status='superseded'")
        with self.subTest(state="the supporting date is safe again"):
            verify({604, 605, 606})
        x("UPDATE ops.provider_links SET quarantined_at=NULL")
        with self.subTest(state="the preferred date is now at the cutoff"):
            verify({604, 606, 607})

    def test_linked_birth_dates_and_rollback(self):
        self.x("""
            UPDATE core.players SET birth_date=NULL WHERE id>600;
            UPDATE core.players SET birth_date='2007-08-01' WHERE id=605;
            INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id) VALUES
              ('player','transfermarkt','603',603), ('player','opta','604',604),
              ('player','opta','605',605), ('player','transfermarkt','606',606);
            INSERT INTO core.provider_players(provider,provider_key,birth_date,read_on)
              SELECT provider,provider_key,'2007-08-02','2030-01-01' FROM core.provider_ids WHERE entity_type='player';
            INSERT INTO ops.provider_links(entity_type,provider,provider_key,entity_id,rule,quarantined_at)
              VALUES ('player','transfermarkt','606',606,'fixture',now());
            INSERT INTO agg.breakout_runs(season_id,version,candidates,flagged) VALUES (2029,'prior',1,1);
            INSERT INTO agg.player_breakouts(season_id,player_id,role,minutes,rate,percentile,regulars,rank)
              VALUES (2029,603,'FW',270,90,90,600,1)""")
        self.x("SET LOCAL ROLE vega_calc")
        players = "SELECT season_id, player_id, xmin, rank FROM agg.player_breakouts ORDER BY season_id, rank"
        prior = self.x(players).fetchone()
        self.assertEqual(breakout.refresh(self.db, 2030), (4 * 198, 2))
        saved = self.x(players).fetchall()
        self.assertEqual(saved[0], prior)
        self.assertEqual([r[1] for r in saved[1:]], [604, 603])
        runs = "SELECT xmin, * FROM agg.breakout_runs ORDER BY season_id"
        before = self.x(runs).fetchall()
        with patch.object(breakout, "exceedance_probability", side_effect=[0.5, RuntimeError("second player")]):
            with self.assertRaisesRegex(RuntimeError, "second player"):
                breakout.refresh(self.db, 2030)
        self.assertEqual(self.x(players).fetchall(), saved)
        self.assertEqual(self.x(runs).fetchall(), before)
