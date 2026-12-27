"""PostgreSQL 18.3 regression tests for the links that the retired Reep bridge left, PN-100..PN-103 (GH #385 / VI-203).

  - PN-100 (P1-11): `rebind_reep_links_on_merge()` supersedes survivor's demoted active Reep link FIRST instead of
    inverting active/superseded when loser's key becomes current, and a match it names is never removed by a snapshot.
  - PN-102 (P2): 12 FIFA/ISO-3 country mappings + `GBR`/`ENG` alignment.
  - PN-103 (P2): `transfermarkt.Reader` caches `_has_reep_links()`, avoids duplicate `player_of` lookups, mirrors
    `quarantine()` into `ops.reep_links`, and clears stale quarantined club in `move_changes()`.

Run against disposable PG 18.3:
  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres:postgres@127.0.0.1:55483/vega_v2_reep_lot3_test \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_reep_audit_lot3_e2e
"""

from datetime import date
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

try:
    import psycopg
except ImportError:
    psycopg = None

from template_base import fresh, is_disposable_local_dsn  # noqa: E402

DSN = os.environ.get("VEGA_V2_PANNADATA_E2E_DSN") or os.environ.get("VEGA_V2_PANNA_TEST_DSN")


class Lot3StaticTest(unittest.TestCase):
    """Non-DB contract checks for PN-100 (status reasons) and PN-102 (12 FIFA/ISO-3 codes)."""

    def test_pn102_twelve_missing_fifa_iso3_codes_and_uk_alignment(self):
        from vega.panna import reep

        pairs = [
            ("XKX", "KOS"), ("KVX", "KOS"), ("ROM", "ROU"),
            ("NGR", "NGA"), ("INA", "IDN"), ("IRI", "IRN"),
            ("LAT", "LVA"), ("LBA", "LBY"), ("SUD", "SDN"), ("LIB", "LBN"),
            ("ESA", "SLV"), ("MAW", "MWI"), ("BUR", "BFA"), ("BAR", "BRB"),
            ("GBR", "ENG"), ("GBR", "SCO"), ("ENG", "WAL"),
        ]
        for a, b in pairs:
            self.assertTrue(reep.countries_compatible(a, b), f"PN-102: reep.countries_compatible({a!r}, {b!r}) must be True")
        for a, b in (("FRA", "GER"), ("KVX", "FRA"), ("ROM", "FRA")):
            self.assertFalse(reep.countries_compatible(a, b), f"PN-102: {a!r} vs {b!r} must be False")

    def test_pn100_all_reep_status_reasons_match_check_constraint(self):
        """Every reason= passed to Reep ledger hooks across backend/vega MUST satisfy ops.reep_links CHECK (^[a-z_]{1,40}$)."""
        import ast
        from vega.panna import reep

        fns = {
            "rebind_reep_link_key",
            "rebind_reep_links_on_merge",
            "_rebind_reep_links_safe",
        }
        found = 0
        for pyf in (ROOT / "vega").rglob("*.py"):
            tree = ast.parse(pyf.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    fname = node.func.id if isinstance(node.func, ast.Name) else (
                        node.func.attr if isinstance(node.func, ast.Attribute) else None
                    )
                    if fname in fns:
                        for kw in node.keywords:
                            if kw.arg == "reason" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                found += 1
                                rsn = kw.value.value
                                self.assertIsNotNone(
                                    reep._RE_STATUS_REASON.fullmatch(rsn),
                                    f"Invalid ops.reep_links status_reason {rsn!r} in {pyf}",
                                )
        self.assertGreater(found, 0, "The scan found no Reep status_reason call site")

@unittest.skipUnless(
    DSN and psycopg is not None,
    "Set VEGA_V2_PANNADATA_E2E_DSN with psycopg installed to run Lot 3 PG 18.3 E2E",
)
class Lot3ReepPostgresE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not is_disposable_local_dsn(DSN):
            raise RuntimeError(f"Refusing non-disposable DSN: {DSN}")
        cls.db = fresh(DSN)
        cls.calc_db = psycopg.connect(DSN, autocommit=True)
        cls.calc_db.execute("SET ROLE vega_calc")

    @classmethod
    def tearDownClass(cls):
        for c in (cls.calc_db, cls.db):
            try:
                c.close()
            except Exception:
                pass

    def _reset(self):
        self.db.execute("RESET ROLE")
        self.db.execute(
            """TRUNCATE
                 core.match_events, core.shots, core.match_actions,
                 core.lineup_players, core.opta_lineup_details,
                 core.player_match_stats, core.player_transfers, core.player_contracts,
                 core.provider_players, core.provider_clubs,
                 core.matches, core.competition_seasons, core.competitions,
                 core.teams, core.players, core.provider_ids, core.entity_names,
                 ops.reep_links, ops.provider_links, ops.provider_link_conflicts,
                 ops.identity_review, ops.panna_sync_state, ops.transfermarkt_reads,
                 ops.family_provenance, ops.dirty_scopes, ops.resource_versions
               RESTART IDENTITY CASCADE"""
        )
        self.db.execute("INSERT INTO core.countries(code) VALUES ('FRA'), ('ENG'), ('GBR'), ('KOS'), ('XKX') ON CONFLICT DO NOTHING")
        self.db.execute("INSERT INTO core.seasons(id, label) VALUES (2025, '2025/2026') ON CONFLICT DO NOTHING")
        self.db.execute("SELECT core.ensure_season_partitions(2025)")

    def _mk_player(self, name, *, okey=None, pitch_key=None, tm_key=None, wd_key=None, dob=date(1998, 5, 10), country="FRA"):
        pid = self.db.execute(
            "INSERT INTO core.players(name, birth_date, country_code) VALUES (%s, %s, %s) RETURNING id",
            (name, dob, country),
        ).fetchone()[0]
        for prov, key in (("opta", okey), ("pitchapi", pitch_key), ("transfermarkt", tm_key), ("wikidata", wd_key)):
            if key:
                self.db.execute(
                    "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('player',%s,%s,%s,true)",
                    (prov, key, pid),
                )
        return pid

    def test_pn100_rebind_survivor_demotion_inversion_and_delete_hooks(self):
        """PN-100: rebind_reep_links_on_merge supersedes demoted survivor Reep link instead of inverting; a snapshot never removes a match ops.reep_links names."""
        from vega.panna import reep
        from vega.sources import snapshot as snap_mod

        self._reset()
        p_surv = self._mk_player("Surv Player", okey="op_old_demoted")
        p_loser = self._mk_player("Loser Player", okey="op_new_promoted")
        # Both have active ops.reep_links rows
        for eid, key, rid in ((p_surv, "op_old_demoted", "rp_old"), (p_loser, "op_new_promoted", "rp_new")):
            self.db.execute(
                """INSERT INTO ops.reep_links(entity_type, target_provider, target_key, entity_id, reep_id,
                                              release_stamp, release_sha256, direction, anchor_tier, anchor_provider, anchor_key, status)
                   VALUES ('player', 'opta', %s, %s, %s, '2026-12-04.1', %s, 'forward', 'tier0a', 'transfermarkt', 'tm_x', 'active')""",
                (key, eid, rid, "b" * 64),
            )
        # Simulate reclaim_opta / promote_opta_alias merge: demote survivor's old key, move loser's key as is_current=true onto survivor!
        with self.db.transaction():
            self.db.execute(
                "UPDATE core.provider_ids SET is_current = false WHERE entity_type='player' AND provider='opta' AND provider_key='op_old_demoted'"
            )
            self.db.execute(
                "UPDATE core.provider_ids SET entity_id = %s, is_current = true WHERE entity_type='player' AND provider='opta' AND provider_key='op_new_promoted'",
                (p_surv,),
            )
            reep.rebind_reep_links_on_merge(self.db, "player", p_loser, p_surv, reason="player_merged")

        rows = {
            r[0]: (int(r[1]), r[2])
            for r in self.db.execute(
                "SELECT target_key, entity_id, status FROM ops.reep_links WHERE entity_type='player' AND target_provider='opta'"
            ).fetchall()
        }
        self.assertEqual(
            rows["op_old_demoted"],
            (p_surv, "superseded"),
            f"PN-100: demoted survivor Reep link MUST become superseded: {rows}",
        )
        self.assertEqual(
            rows["op_new_promoted"],
            (p_surv, "active"),
            f"PN-100: promoted loser Reep link MUST stay active on survivor: {rows}",
        )

        # A match an ops.reep_links row names is never removed by a snapshot.
        cid = self.db.execute("INSERT INTO core.competitions(name, country_code, kind) VALUES ('Cup', 'FRA', 'cup') RETURNING id").fetchone()[0]
        ed = self.db.execute("INSERT INTO core.competition_seasons(competition_id, season_id, is_current) VALUES (%s, 2025, true) RETURNING id", (cid,)).fetchone()[0]
        t1 = self.db.execute("INSERT INTO core.teams(name, country_code) VALUES ('H', 'FRA') RETURNING id").fetchone()[0]
        t2 = self.db.execute("INSERT INTO core.teams(name, country_code) VALUES ('A', 'FRA') RETURNING id").fetchone()[0]
        mid = self.db.execute(
            "INSERT INTO core.matches(competition_season_id, season_id, home_team_id, away_team_id, match_date, status, source) VALUES (%s, 2025, %s, %s, %s, 'not_started', 'uefa') RETURNING id",
            (ed, t1, t2, date(2025, 11, 15)),
        ).fetchone()[0]
        self.db.execute(
            "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match', 'uefa', 'uefa_1', %s, true)",
            (mid,),
        )
        self.db.execute(
            """INSERT INTO ops.reep_links(entity_type, target_provider, target_key, entity_id, reep_id,
                                          release_stamp, release_sha256, direction, anchor_tier, anchor_provider, anchor_key, status)
               VALUES ('match', 'opta', 'om_snap1', %s, 'rm_1', '2026-12-04.1', %s, 'forward', 'tier0a', 'pitchapi', 'm_1', 'active')""",
            (mid, "c" * 64),
        )
        rv = self.db.execute("SELECT xmin::text FROM core.matches WHERE id=%s", (mid,)).fetchone()[0]
        before = {"uefa_1": {"id": mid, "season_id": 2025, "source": "uefa", "row_version": rv, "keys": [("uefa", "uefa_1", True)], "status": "not_started", "home_score": None, "away_score": None}}
        held: dict = {}
        with self.db.transaction():
            removed = snap_mod.remove(self.db, "uefa", before, keep=set(), held=held)
        # Active ops.reep_links row protects match from snapshot deletion via MATCH_HAS_DEPENDENTS!
        self.assertEqual(removed, 0)
        self.assertIn("uefa_1", held)
        self.assertEqual(held["uefa_1"][0], "MATCH_HAS_DEPENDENTS")

        # Split/detach key hook (rebind_reep_link_key): moving key updates entity_id; detaching (is_current=False) supersedes!
        p_h = self._mk_player("Hijacker Split", okey="op_split_h")
        reep.rebind_reep_link_key(self.db, "player", "opta", "op_new_promoted", p_h, is_current=True, reason="player_split")
        self.assertEqual(
            self.db.execute("SELECT entity_id, status FROM ops.reep_links WHERE entity_type='player' AND target_key='op_new_promoted'").fetchone(),
            (p_h, "active"),
        )
        reep.rebind_reep_link_key(self.db, "player", "opta", "op_new_promoted", p_h, is_current=False, reason="wrong_homonym_tm_detached")
        self.assertEqual(
            self.db.execute("SELECT entity_id, status, status_reason FROM ops.reep_links WHERE entity_type='player' AND target_key='op_new_promoted'").fetchone(),
            (p_h, "superseded", "wrong_homonym_tm_detached"),
        )

    def test_pn103_transfermarkt_cache_single_player_of_quarantine_mirror_and_move_changes(self):
        """PN-103: Reader caches _has_reep_links(), avoids duplicate player_of, mirrors quarantine() to ops.reep_links, and clears stale quarantined club in move_changes()."""
        from vega import transfermarkt as tm_mod

        self._reset()
        p1 = self._mk_player("TM Test Player", tm_key="90001", dob=date(1998, 5, 10))
        self.db.execute(
            "INSERT INTO core.provider_players(provider, provider_key, name, birth_date, read_on) VALUES ('transfermarkt', '90001', 'TM Test Player', %s, %s)",
            (date(1995, 1, 1), date(2025, 12, 1)),
        )
        self.db.execute(
            """INSERT INTO ops.reep_links(entity_type, target_provider, target_key, entity_id, reep_id,
                                          release_stamp, release_sha256, direction, anchor_tier, anchor_provider, anchor_key, status)
               VALUES ('player', 'transfermarkt', '90001', %s, 'rp_tm1', '2026-12-04.1', %s, 'reverse', 'tier0a', 'opta', 'op_tm1', 'active')""",
            (p1, "d" * 64),
        )

        regclass_calls = []

        class CountingConn:
            def __init__(self, inner):
                self._inner = inner

            def execute(self, q, *a, **kw):
                if "to_regclass('ops.reep_links')" in str(q):
                    regclass_calls.append(str(q))
                return self._inner.execute(q, *a, **kw)

            def __getattr__(self, name):
                return getattr(self._inner, name)

        reader = tm_mod.Reader(CountingConn(self.db), fetch=lambda *a, **kw: (200, {}, []))
        # 1) _has_reep_links cached after 1st call
        self.assertTrue(reader._has_reep_links())
        self.assertTrue(reader._has_reep_links())
        self.assertEqual(len(regclass_calls), 1, f"PN-103: _has_reep_links must cache to_regclass result: {regclass_calls}")

        # 2) quarantine() mirrors birth_date_differs into ops.reep_links
        q_cnt = reader.quarantine()
        self.assertEqual(q_cnt, 1)
        rl_q = self.db.execute(
            "SELECT status, status_reason FROM ops.reep_links WHERE entity_type='player' AND target_provider='transfermarkt' AND target_key='90001'"
        ).fetchone()
        self.assertEqual(rl_q, ("quarantined", "birth_date_differs"), f"PN-103: quarantine() must mirror into ops.reep_links: {rl_q}")

        # 3) write_profile calls player_of at most ONCE per key (no duplicate lookup in observe)
        pof_calls = []
        orig_pof = reader.player_of
        with patch.object(reader, "player_of", side_effect=lambda k: (pof_calls.append(k), orig_pof(k))[1]):
            reader.write_profile(
                [("90001", 1)],
                [{"id": "90001", "name": "TM Test Player", "dateOfBirth": "1998-05-10", "position": "Attack", "foot": "right", "height": 180}],
            )
        self.assertEqual(pof_calls.count("90001"), 1, f"PN-103: write_profile must call player_of once per key, got {pof_calls}")

        # 4) move_changes clears stale team_id when club is quarantined
        t_old = self.db.execute("INSERT INTO core.teams(name, country_code) VALUES ('Old Club', 'FRA') RETURNING id").fetchone()[0]
        self.db.execute(
            """INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule, quarantined_at, quarantine_reason)
               VALUES ('team', 'transfermarkt', 'tm_c_quar', %s, 'unknown', now(), 'manual_quarantine')""",
            (t_old,),
        )
        row = {
            "pending": False, "transfer_date": date(2025, 11, 1), "season_label": "25/26",
            "kind": "transfer", "fee_eur": 1000, "market_value_eur": None, "contract_until": None,
            "from_provider_club": "tm_c_quar", "from_team_id": t_old,
            "to_provider_club": None, "to_team_id": None,
            "absent_since": None, "as_of": date(2025, 1, 1),
        }
        move = {
            "pending": False, "date": date(2025, 11, 1), "season": "25/26",
            "kind": "transfer", "fee": 1000, "value": None, "contract_until": None,
            "from": "tm_c_quar", "to": None,
        }
        changes = reader.move_changes(row, move, date(2025, 12, 1))
        self.assertIn("from_team_id", changes, f"PN-103: move_changes must clear stale team_id for quarantined club: {changes}")
        self.assertIsNone(changes["from_team_id"])


if __name__ == "__main__":
    unittest.main()
