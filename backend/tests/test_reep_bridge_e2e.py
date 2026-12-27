"""What the imports still owe to the links that the retired Reep bridge left (GH #347 / VI-190, PN-55..PN-62).

The bridge itself is gone. Its rows stay in `ops.reep_links` and `ops.provider_links`, so an import must still respect
their quarantines, verify them against a first line-up, and never delete them. The FBref and Understat loaders of the
same work keep their own rules here: the archive boundary, the two sides of a match, and two players with one name.

Run against a disposable local PostgreSQL 18.3 database:
  VEGA_V2_PANNADATA_E2E_DSN=postgresql://postgres@127.0.0.1:55483/vega_v2_reep_e2e \\
    PYTHONPATH=backend:backend/tests python3 -m unittest -v test_reep_bridge_e2e
"""

from datetime import date
import hashlib
import os
from pathlib import Path
import shutil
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
    psycopg = None
    pa = None
    pq = None

DSN = os.environ.get("VEGA_V2_PANNADATA_E2E_DSN")


def _write_parquet(
    directory: Path,
    name: str,
    columns: dict,
    *,
    schema=None,
    row_group_size: int | None = None,
    write_statistics: bool = True,
) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table(columns, schema=schema) if schema is not None else pa.table(columns)
    kwargs = {"write_statistics": write_statistics}
    if row_group_size is not None:
        kwargs["row_group_size"] = row_group_size
    pq.write_table(table, path, **kwargs)
    return path


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _asset_entry(tag: str, path: Path, updated_at: str = "2026-11-28T14:20:00Z") -> dict:
    return {
        "release_tag": tag,
        "name": path.name,
        "size": path.stat().st_size,
        "updated_at": updated_at,
        "sha256": _file_sha256(path),
        "path": str(path),
        "url": f"file://{path}",
    }


@unittest.skipUnless(
    DSN and psycopg and pa,
    "set VEGA_V2_PANNADATA_E2E_DSN to a disposable local PostgreSQL 18 database with psycopg + pyarrow",
)
class ReepBridgeE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from template_base import fresh, is_disposable_local_dsn

        if not is_disposable_local_dsn(
            DSN,
            exact=("vega_v2_pannadata_e2e",),
            prefixes=("vega_v2_reep_", "vega_v2_panna_", "vega_v2_tc_"),
        ):
            raise RuntimeError("Disposable local Panna/Reep test database required")
        cls.db = fresh(DSN)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "db"):
            cls.db.execute("RESET ROLE")
            for schema in ("api", "ops", "agg", "core"):
                cls.db.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
            cls.db.close()

    def setUp(self):
        from template_base import fresh

        type(self).db = fresh(DSN, self.db)
        self.tmp = Path(tempfile.mkdtemp(prefix="vega-reep-e2e-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _seed_countries_and_season(self, season_label="2025/2026"):
        from vega.store import Store

        store = Store(self.db)
        with self.db.transaction():
            store.season(season_label)
            for cc in ("ENG", "ESP", "FRA", "GER", "ITA", "NED", "EGY", "CZE", "BRA", "MLI", "BEL"):
                self.db.execute(
                    "INSERT INTO core.countries(code, name_fr) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (cc, cc),
                )
        return store

    # ------------------------------------------------------------------
    # PN-60: Migration 198 online DDL, grants, CHECKs & archive guard
    # ------------------------------------------------------------------
    def test_pn60_migration_198_schema_roles_and_open_matchday_guard(self):
        # Verify grants
        for priv in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            self.assertTrue(
                self.db.execute("SELECT has_table_privilege('vega_collect', 'ops.reep_links', %s)", (priv,)).fetchone()[0],
                f"vega_collect missing {priv} on ops.reep_links",
            )
        self.assertTrue(
            self.db.execute("SELECT has_table_privilege('vega_calc', 'ops.reep_links', 'SELECT')").fetchone()[0]
        )
        self.assertFalse(
            self.db.execute("SELECT has_table_privilege('vega_calc', 'ops.reep_links', 'INSERT')").fetchone()[0]
        )
        self.assertFalse(
            self.db.execute("SELECT has_table_privilege('vega_read', 'ops.reep_links', 'SELECT')").fetchone()[0]
        )

        # Verify archive_removed_entity_id trigger exists and blocks tombstoned archive matches
        has_trig = self.db.execute(
            """SELECT 1 FROM pg_trigger
               WHERE tgrelid = 'ops.reep_links'::regclass AND tgname LIKE 'archive_removed_%' AND NOT tgisinternal"""
        ).fetchone()
        self.assertIsNotNone(has_trig)

        self.db.execute(
            "INSERT INTO ops.archive_removals(kind, id, season_id, archive_key) VALUES ('match', 999888, 2019, 'r:test:1')"
        )
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.db.execute(
                """INSERT INTO ops.reep_links
                     (entity_type, target_provider, target_key, entity_id, reep_id, release_stamp,
                      release_sha256, direction, anchor_tier, anchor_provider, anchor_key)
                   VALUES ('match', 'fbref', 'deadbeef', 999888, 'reep_m1', '2026-11-23.1',
                           repeat('a', 64), 'forward', 'tier0a', 'opta', 'opta12345678901234567890')"""
            )

        # Verify ops.provider_links CHECK rejects 'reep_v1' (digit!) and accepts 'reep_bridge'
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.db.execute(
                """INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule)
                   VALUES ('team', 'opta', 'optacheck12345678901234', 1, 'reep_v1')"""
            )
        self.db.execute(
            """INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule)
               VALUES ('team', 'opta', 'optacheck12345678901234', 1, 'reep_bridge')"""
        )

    # ------------------------------------------------------------------
    # PN-61: a link that the bridge left meets its first PitchAPI line-up
    # ------------------------------------------------------------------
    def test_pn61_a_first_lineup_verifies_a_bridged_link_or_quarantines_it_without_deleting_it(self):
        from vega.panna.ingest import load_lineups

        store = self._seed_countries_and_season("2025/2026")
        with self.db.transaction():
            c_esp = store.entity("competition", "l_esp61", {"name": "LaLiga", "country_code": "ESP", "kind": "league", "tier": 1})
            ed_esp, _ = store.edition(c_esp, "2025/2026")
            t_celta = store.entity("team", "t_cel61", {"name": "Celta Vigo", "country_code": "ESP", "is_national": False})
            t_opp = store.entity("team", "t_bet61", {"name": "Real Betis", "country_code": "ESP", "is_national": False})
            self.db.execute(
                "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('team','opta','optatcelta00000000000001',%s,true)",
                (t_celta,),
            )
            mid = self.db.execute(
                """INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id, home_score, away_score, source)
                   VALUES (%s, 2025, '2025-11-25', 'finished', %s, %s, 1, 0, 'pitchapi') RETURNING id""",
                (ed_esp, t_celta, t_opp),
            ).fetchone()[0]
            self.db.execute(
                "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('match','opta','optamshared0000000000001',%s,true)",
                (mid,),
            )
            self.db.execute("INSERT INTO ops.family_state(match_id, family, status) VALUES (%s, 'lineups', 'ok')", (mid,))
            # The same shirt in both sources, then #7 in PitchAPI and #99 in Opta.
            players = {}
            for ref, key, name, shirt in (
                ("p_same61", "optapaspas00000000000002", "Iago Aspas", 10),
                ("p_shcf61", "optapshcf000000000000005", "Oscar Mingueza", 7),
            ):
                pid = players[key] = store.entity("player", ref, {"name": name})
                self.db.execute(
                    "INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current) VALUES ('player','opta',%s,%s,true)",
                    (key, pid),
                )
                self.db.execute(
                    "INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number) VALUES (2025, %s, %s, %s, true, %s)",
                    (mid, t_celta, pid, shirt),
                )
                self.db.execute(
                    """INSERT INTO ops.reep_links
                         (entity_type, target_provider, target_key, entity_id, reep_id, release_stamp,
                          release_sha256, direction, anchor_tier, anchor_provider, anchor_key, status)
                       VALUES ('player', 'opta', %s, %s, 'R_LEFT', '2026-11-23.1', repeat('a', 64), 'forward', 'tier0a', 'transfermarkt', %s, 'active')""",
                    (key, pid, str(pid)),
                )
                self.db.execute(
                    "INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule, evidence) VALUES ('player', 'opta', %s, %s, 'reep_bridge', 1)",
                    (key, pid),
                )

        bio_map = {
            key: {"player_id": key, "player_name": name, "full_name": name, "dob": None, "country_code": "ESP", "height_cm": height}
            for key, name, height in (("optapaspas00000000000002", "Iago Aspas", 176), ("optapshcf000000000000005", "Oscar Mingueza", 184))
        }
        lineups_path = _write_parquet(self.tmp / "opta", "opta_lineups.parquet", {
            "match_id": ["optamshared0000000000001"] * 2,
            "team_id": ["optatcelta00000000000001"] * 2,
            "team_position": ["home"] * 2,
            "player_id": ["optapaspas00000000000002", "optapshcf000000000000005"],
            "player_name": ["Iago Aspas", "Oscar Mingueza"],
            "shirt_number": [10, 99],
            "is_starter": [True] * 2,
        })
        country_cache = {r[0] for r in self.db.execute("SELECT code FROM core.countries")}
        load_lineups(self.db, lineups_path, bio_map, country_cache)

        def left(key):
            return self.db.execute(
                """SELECT r.status, r.status_reason, r.lineup_verified, l.quarantined_at IS NOT NULL, i.entity_id, p.height_cm,
                          (SELECT count(*) FROM core.opta_lineup_details o WHERE o.match_id = %s AND o.player_id = i.entity_id)
                   FROM core.provider_ids i JOIN core.players p ON p.id = i.entity_id
                   JOIN ops.reep_links r ON r.entity_type = 'player' AND r.target_provider = 'opta' AND r.target_key = i.provider_key
                   JOIN ops.provider_links l ON l.entity_type = 'player' AND l.provider = 'opta' AND l.provider_key = i.provider_key
                   WHERE i.entity_type = 'player' AND i.provider = 'opta' AND i.provider_key = %s""",
                (mid, key),
            ).fetchone()

        same, conflict = "optapaspas00000000000002", "optapshcf000000000000005"
        self.assertEqual(left(same), ("active", None, True, False, players[same], 176, 1))
        # The key stays on its player, and nothing of the match is written under it.
        self.assertEqual(left(conflict), ("quarantined", "reep_shirt_conflict", False, True, players[conflict], None, 0))
        self.assertIsNotNone(
            self.db.execute(
                "SELECT 1 FROM ops.identity_review WHERE entity_type='player' AND provider='opta' AND provider_key=%s AND reason='REEP_SHIRT_CONFLICT'",
                (conflict,),
            ).fetchone()
        )

    # ------------------------------------------------------------------
    # PN-55, PN-59, PN-61: FBref & Understat against the archive/cup
    #    boundary, Understat pool collision prevention, roster-backed
    #    Understat shots, side-strict FBref shots
    # ------------------------------------------------------------------
    def test_pn55_pn59_pn61_external_fbref_understat_archive_boundary_and_pool_collision(self):
        from vega.panna.ingest import load_fbref_asset, load_understat_asset

        store = self._seed_countries_and_season("2025/2026")
        with self.db.transaction():
            c_epl = store.entity("competition", "l_epl8", {"name": "Premier League", "country_code": "ENG", "kind": "league", "tier": 1})
            ed_epl, _ = store.edition(c_epl, "2025/2026")
            # PN-55 protected archive edition & cup edition
            c_arc = self.db.execute("INSERT INTO core.competitions(name, country_code, kind) VALUES ('Archive League', 'ENG', 'league') RETURNING id").fetchone()[0]
            ed_arc = self.db.execute(
                "INSERT INTO core.competition_seasons(competition_id, season_id, native_label, archive_key) VALUES (%s, 2025, '2025/2026', 'vega:archive:eng1:2025') RETURNING id",
                (c_arc,),
            ).fetchone()[0]

            t_ars = store.entity("team", "t_ars8", {"name": "Arsenal", "country_code": "ENG", "is_national": False})
            t_che = store.entity("team", "t_che8", {"name": "Chelsea", "country_code": "ENG", "is_national": False})
            t_arc_a = self.db.execute("INSERT INTO core.teams(name, country_code, is_national) VALUES ('Oldham', 'ENG', false) RETURNING id").fetchone()[0]
            t_arc_b = self.db.execute("INSERT INTO core.teams(name, country_code, is_national) VALUES ('Bury', 'ENG', false) RETURNING id").fetchone()[0]
            self.db.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('team','opta','optatars0000000000000008',%s,true),
                          ('team','opta','optatche0000000000000008',%s,true),
                          ('team','opta','optatarca000000000000008',%s,true),
                          ('team','opta','optatarcb000000000000008',%s,true)""",
                (t_ars, t_che, t_arc_a, t_arc_b),
            )

            # Native active match
            m_nat = self.db.execute(
                """INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id, home_score, away_score, source)
                   VALUES (%s, 2025, '2025-11-26', 'finished', %s, %s, 2, 1, 'opta') RETURNING id""",
                (ed_epl, t_ars, t_che),
            ).fetchone()[0]
            # Protected archive match (cs.archive_key IS NOT NULL)
            m_arc = self.db.execute(
                """INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id, home_score, away_score, source)
                   VALUES (%s, 2025, '2025-11-26', 'finished', %s, %s, 1, 0, 'openfootball') RETURNING id""",
                (ed_arc, t_arc_a, t_arc_b),
            ).fetchone()[0]
            # Protected open_matchday match (id = 8049 in open_matchday_restore.IDS!)
            m_omd = self.db.execute(
                """INSERT INTO core.matches(id, competition_season_id, season_id, match_date, status, home_team_id, away_team_id, home_score, away_score, source)
                   VALUES (8049, %s, 2025, '2025-11-26', 'finished', %s, %s, 0, 0, 'open_matchday') RETURNING id""",
                (ed_epl, t_arc_a, t_arc_b),
            ).fetchone()[0]
            self.db.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('match','opta','optamnat0000000000000008',%s,true),
                          ('match','opta','optamarc0000000000000008',%s,true),
                          ('match','opta','optamomd0000000000000008',%s,true)""",
                (m_nat, m_arc, m_omd),
            )

            # Players for Understat pool collision prevention & FBref shot disambiguation:
            # Home team has TWO Gabriel players (Gabriel Magalhaes holds an Understat key + Gabriel Martinelli resolved by name!)
            # AND BOTH home and away have a player named "Smith" (ambiguous FBref shot across sides!)
            p_gab_m = store.entity("player", "p_gabm8", {"name": "Gabriel Magalhaes"})
            p_gab_f = store.entity("player", "p_gabf8", {"name": "Gabriel Martinelli"})
            p_ode = store.entity("player", "p_ode8", {"name": "Martin Odegaard"})
            p_james = store.entity("player", "p_jam8", {"name": "Reece James"})
            p_h_smith = store.entity("player", "p_hs8", {"name": "Emile Smith"})
            p_a_smith = store.entity("player", "p_as8", {"name": "Adam Smith"})
            self.db.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('player','understat','5613',%s,true)""",
                (p_gab_m,),
            )
            self.db.execute(
                """INSERT INTO core.lineup_players(season_id, match_id, team_id, player_id, is_starter, shirt_number, is_captain)
                   VALUES (2025, %s, %s, %s, true, 6, false),
                          (2025, %s, %s, %s, true, 11, false),
                          (2025, %s, %s, %s, true, 8, true),
                          (2025, %s, %s, %s, true, 10, false),
                          (2025, %s, %s, %s, true, 24, true),
                          (2025, %s, %s, %s, true, 15, false)""",
                (
                    m_nat, t_ars, p_gab_m,
                    m_nat, t_ars, p_gab_f,
                    m_nat, t_ars, p_ode,
                    m_nat, t_ars, p_h_smith,
                    m_nat, t_che, p_james,
                    m_nat, t_che, p_a_smith,
                ),
            )
            self.db.execute(
                "INSERT INTO ops.family_state(match_id, family, status) VALUES (%s, 'lineups', 'ok')",
                (m_nat,),
            )

        # FBref metadata (includes native, archive, and OMD 8049)
        fb_meta = _write_parquet(self.tmp / "fbref", "metadata.parquet", {
            "fbref_id": ["fb112233", "fbarc001", "fbomd001"],
            "match_date": ["2025-11-26", "2025-11-26", "2025-11-26"],
            "league": ["EPL", "EPL", "EPL"],
            "season": ["2025-2026", "2025-2026", "2025-2026"],
            "home_team": ["Arsenal", "Oldham", "Oldham"],
            "away_team": ["Chelsea", "Bury", "Bury"],
            "home_score": [2, 1, 0],
            "away_score": [1, 0, 0],
        })
        load_fbref_asset(self.db, "metadata.parquet", fb_meta)

        # Native match linked; archive & OMD 8049 strictly skipped!
        self.assertEqual(
            self.db.execute(
                "SELECT entity_id FROM core.provider_ids WHERE entity_type='match' AND provider='fbref' AND provider_key='fb112233'"
            ).fetchone()[0],
            m_nat,
        )
        self.assertIsNone(
            self.db.execute(
                "SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='fbref' AND provider_key IN ('fbarc001', 'fbomd001')"
            ).fetchone()
        )
        # FBref shots: ambiguous "Smith" matches BOTH home (Emile Smith) and away (Adam Smith) -> MUST be NULL, NOT blindly home!
        fb_shots = _write_parquet(self.tmp / "fbref", "shots.parquet", {
            "fbref_id": ["fb112233", "fb112233"],
            "player": ["Smith", "Martin Odegaard"],
            "minute": ["12", "44"],
            "x_g": [0.15, 0.42],
        })
        load_fbref_asset(self.db, "shots.parquet", fb_shots)
        shot_rows = self.db.execute(
            "SELECT minute, team_id, player_id FROM core.fbref_shots WHERE match_id = %s ORDER BY shot_no",
            (m_nat,),
        ).fetchall()
        self.assertEqual(shot_rows[0], ("12", None, None))
        self.assertEqual(shot_rows[1], ("44", t_ars, p_ode))

        # Understat metadata + roster + shots
        us_meta = _write_parquet(self.tmp / "understat", "understat_metadata.parquet", {
            "understat_id": ["26601", "26602"],
            "match_date": ["2025-11-26", "2025-11-26"],
            "league": ["EPL", "EPL"],
            "season": ["2025-2026", "2025-2026"],
            "home_team": ["Arsenal", "Oldham"],
            "away_team": ["Chelsea", "Bury"],
            "home_team_id": ["83", "9991"],
            "away_team_id": ["80", "9992"],
            "home_xg": [2.1, 0.5],
            "away_xg": [0.9, 0.3],
        })
        load_understat_asset(self.db, "understat_metadata.parquet", us_meta)
        self.assertEqual(
            self.db.execute(
                "SELECT entity_id FROM core.provider_ids WHERE entity_type='match' AND provider='understat' AND provider_key='26601'"
            ).fetchone()[0],
            m_nat,
        )
        self.assertIsNone(
            self.db.execute(
                "SELECT 1 FROM core.provider_ids WHERE entity_type='match' AND provider='understat' AND provider_key='26602'"
            ).fetchone()
        )

        # Understat roster: "Gabriel" (player_id=5613, already linked -> Gabriel Magalhaes) AND
        # "Gabriel" (player_id=7752, unlinked -> MUST resolve to remaining pool Gabriel Martinelli without PK collision!)
        us_roster = _write_parquet(self.tmp / "understat", "understat_roster.parquet", {
            "understat_id": ["26601", "26601"],
            "is_home": [True, True],
            "player": ["Gabriel", "Gabriel"],
            "player_id": ["5613", "7752"],
            "position": ["DC", "FWL"],
            "time": [90, 82],
            "goals": [0, 1],
            "x_g": [0.12, 0.64],
        })
        load_understat_asset(self.db, "understat_roster.parquet", us_roster)
        roster_rows = dict(
            self.db.execute(
                "SELECT understat_player_id, player_id FROM core.understat_player_match_stats WHERE match_id = %s",
                (m_nat,),
            ).fetchall()
        )
        self.assertEqual(roster_rows, {"5613": p_gab_m, "7752": p_gab_f})
        # Understat shots consume verified roster mapping by player_id even when player display name is ambiguous "Gabriel"!
        us_shots = _write_parquet(self.tmp / "understat", "understat_shots.parquet", {
            "understat_id": ["26601", "26601"],
            "is_home": [True, True],
            "id": ["s101", "s102"],
            "player": ["Gabriel", "Gabriel"],
            "player_id": ["5613", "7752"],
            "minute": [20, 65],
            "x_g": [0.12, 0.64],
        })
        load_understat_asset(self.db, "understat_shots.parquet", us_shots)
        us_shot_rows = dict(
            self.db.execute(
                "SELECT understat_shot_id, player_id FROM core.understat_shots WHERE match_id = %s",
                (m_nat,),
            ).fetchall()
        )
        self.assertEqual(us_shot_rows, {"s101": p_gab_m, "s102": p_gab_f})

    # ------------------------------------------------------------------
    # PN-61: a quarantine by key or by entity holds in the Transfermarkt readers
    # ------------------------------------------------------------------
    def test_pn61_quarantine_antijoins_of_the_transfermarkt_readers(self):
        from vega.transfermarkt import Reader
        from vega.sources import tm_history

        store = self._seed_countries_and_season("2025/2026")
        with self.db.transaction():
            c_epl = store.entity("competition", "l_4WFCIZ", {"name": "Premier League", "country_code": "ENG", "kind": "league", "tier": 1})
            store.edition(c_epl, "2025/2026")
            t_q = store.entity("team", "t_qt9", {"name": "Quarantined Club", "country_code": "ENG", "is_national": False})
            p_q = store.entity("player", "p_qp9", {"name": "Quarantined Player"})
            self.db.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('team','transfermarkt','88001',%s,true), ('player','transfermarkt','88002',%s,true)""",
                (t_q, p_q),
            )
            # Quarantine by ENTITY on team (even with a different key) and by KEY on player!
            self.db.execute(
                """INSERT INTO ops.provider_links(entity_type, provider, provider_key, entity_id, rule, quarantined_at, quarantine_reason)
                   VALUES ('team','transfermarkt','88999',%s,'club_votes',now(),'reserve_side'),
                          ('player','transfermarkt','88002',%s,'snapshot',now(),'birth_date_differs')""",
                (t_q, p_q),
            )
            self.db.execute(
                """INSERT INTO core.player_market_values(player_id, valued_at, value_eur, source, as_of, provider_club, team_id)
                   VALUES (%s, '2025-09-01', 1000000, 'transfermarkt', '2025-09-01', '88001', NULL)""",
                (p_q,),
            )
            self.db.execute(
                """INSERT INTO core.league_player_seasons
                     (competition_id, season_id, player_key, player_name, club_key, club_name, matches, minutes, goals, assists, yellow_cards, red_cards, player_id, team_id)
                   VALUES (%s, 2015, '88002', 'Quarantined Player', '88001', 'Quarantined Club', 10, 900, 1, 1, 0, 0, %s, %s)""",
                (c_epl, p_q, t_q),
            )
        reader = Reader(self.db)
        with self.db.transaction():
            attached = reader.attach_teams()
            tm_history._link(self.db, {"GB1": c_epl})
        self.assertEqual(attached, 0)
        self.assertIsNone(
            self.db.execute("SELECT team_id FROM core.player_market_values WHERE player_id = %s", (p_q,)).fetchone()[0]
        )
        self.assertEqual(
            self.db.execute("SELECT player_id, team_id FROM core.league_player_seasons WHERE player_key = '88002'").fetchone(),
            (None, None),
        )

    # ------------------------------------------------------------------
    # PN-61: bio-only deferral in reconcile_players_from_bios &
    #    Understat non-lineup veto
    # ------------------------------------------------------------------
    def test_pn61_bio_deferral_and_understat_player_out_of_the_lineup(self):
        from vega.panna.ingest import load_understat_asset
        from vega.panna.reconcile import reconcile_players_from_bios

        store = self._seed_countries_and_season("2025/2026")
        with self.db.transaction():
            c_epl = store.entity("competition", "l_epl12", {"name": "Premier League", "country_code": "ENG", "kind": "league", "tier": 1})
            ed_epl, _ = store.edition(c_epl, "2025/2026")
            t_h = store.entity("team", "t_h12", {"name": "Arsenal", "country_code": "ENG", "is_national": False})
            t_a = store.entity("team", "t_a12", {"name": "Chelsea", "country_code": "ENG", "is_national": False})
            # Bio-only Reep player (0 opta_lineup_details) + quarantined Reep player
            p_bio_unv = store.entity("player", "p_bu12", {"name": "Unverified Bio Player", "birth_date": date(1999, 5, 5)})
            p_bio_quar = store.entity("player", "p_bq12", {"name": "Quarantined Bio Player", "birth_date": date(1998, 6, 6)})
            p_not_in_lu = store.entity("player", "p_nl12", {"name": "Benched Ghost", "birth_date": date(1997, 7, 7)})

            self.db.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('player','opta','optapbu00000000000000012',%s,true),
                          ('player','opta','optapbq00000000000000012',%s,true),
                          ('player','understat','77712',%s,true)""",
                (p_bio_unv, p_bio_quar, p_not_in_lu),
            )
            self.db.execute(
                """INSERT INTO ops.reep_links
                     (entity_type, target_provider, target_key, entity_id, reep_id, release_stamp, release_sha256,
                      direction, anchor_tier, anchor_provider, anchor_key, status)
                   VALUES ('player','opta','optapbu00000000000000012',%s,'R_BU12','2026-11-23.1',%s,'forward','tier0a','transfermarkt','881','active'),
                          ('player','opta','optapbq00000000000000012',%s,'R_BQ12','2026-11-23.1',%s,'forward','tier0a','transfermarkt','882','quarantined')""",
                (p_bio_unv, "a" * 64, p_bio_quar, "a" * 64),
            )
            m1 = self.db.execute(
                """INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id, home_score, away_score, source)
                   VALUES (%s, 2025, '2025-11-29', 'finished', %s, %s, 1, 1, 'opta') RETURNING id""",
                (ed_epl, t_h, t_a),
            ).fetchone()[0]
            self.db.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('match','opta','optam1200000000000000001',%s,true),
                          ('match','understat','99121',%s,true)""",
                (m1, m1),
            )

        # reconcile_players_from_bios MUST NOT enrich unverified bio-only Reep player OR quarantined Reep player!
        country_cache = {r[0] for r in self.db.execute("SELECT code FROM core.countries")}
        with self.db.transaction():
            reconcile_players_from_bios(
                self.db,
                [
                    {"player_id": "optapbu00000000000000012", "player_name": "Unverified Bio Player", "full_name": "Unverified Bio Player", "dob": date(1999, 5, 5), "country_code": "ENG", "height_cm": 182},
                    {"player_id": "optapbq00000000000000012", "player_name": "Quarantined Bio Player", "full_name": "Quarantined Bio Player", "dob": date(1998, 6, 6), "country_code": "ENG", "height_cm": 185},
                ],
                country_cache,
            )
        self.assertIsNone(self.db.execute("SELECT height_cm FROM core.players WHERE id=%s", (p_bio_unv,)).fetchone()[0])
        self.assertIsNone(self.db.execute("SELECT height_cm FROM core.players WHERE id=%s", (p_bio_quar,)).fetchone()[0])

        # An Understat key whose player is not in this match's lineup gives no row!
        us_roster = _write_parquet(self.tmp / "us12", "understat_roster.parquet", {
            "understat_id": ["99121"],
            "h_a": ["h"],
            "player_id": ["77712"],
            "player": ["Benched Ghost"],
            "position": ["Sub"],
            "time": [0],
            "goals": [0],
            "x_g": [0.0],
        })
        load_understat_asset(self.db, "understat_roster.parquet", us_roster)
        self.assertEqual(self.db.execute("SELECT count(*) FROM core.understat_player_match_stats").fetchone()[0], 0)

    # ------------------------------------------------------------------
    # PN-62: Mid-run crash on asset 2 + clean retry -> 0 dups, 0 deletions
    # ------------------------------------------------------------------
    def test_pn62_mid_run_crash_and_retry_zero_dups_zero_deletions(self):
        from vega.panna.sync import run_sync

        store = self._seed_countries_and_season("2025/2026")
        with self.db.transaction():
            c_epl = store.entity("competition", "l_epl13", {"name": "Premier League", "country_code": "ENG", "kind": "league", "tier": 1})
            ed_epl, _ = store.edition(c_epl, "2025/2026")
            t_a = store.entity("team", "t_a13", {"name": "Wolves", "country_code": "ENG", "is_national": False})
            t_b = store.entity("team", "t_b13", {"name": "Brighton", "country_code": "ENG", "is_national": False})
            self.db.execute(
                """INSERT INTO core.provider_ids(entity_type, provider, provider_key, entity_id, is_current)
                   VALUES ('team','opta','optatb000000000000000013',%s,true)""",
                (t_b,),
            )
            self.db.execute(
                """INSERT INTO core.matches(competition_season_id, season_id, match_date, status, home_team_id, away_team_id, home_score, away_score, source)
                   VALUES (%s, 2025, '2025-11-30', 'finished', %s, %s, 2, 1, 'pitchapi')""",
                (ed_epl, t_a, t_b),
            )

        fx_path = _write_parquet(self.tmp / "p13", "opta_fixtures.parquet", {
            "match_id": ["optam1300000000000000001"],
            "competition": ["EPL"],
            "season": ["2025-2026"],
            "match_date": ["2025-11-30"],
            "match_status": ["Played"],
            "home_team_id": ["optata000000000000000013"],
            "home_team": ["Wolves"],
            "away_team_id": ["optatb000000000000000013"],
            "away_team": ["Brighton"],
            "home_score": [2],
            "away_score": [1],
        })
        # Corrupt asset 2 on first run -> crashes mid-run!
        lu_path = self.tmp / "p13" / "opta_lineups.parquet"
        lu_path.write_bytes(b"NOT_A_PARQUET_FILE")

        res_crash = run_sync(
            self.db,
            assets=[_asset_entry("opta-latest", fx_path), _asset_entry("opta-latest", lu_path)],
            scratch_dir=self.tmp / "sc13_1",
        )
        self.assertEqual(res_crash["status"], "partial")
        self.assertEqual(res_crash["errors"], 1)
        self.assertEqual(res_crash["assets_processed"], 1)
        # The link that asset 1 made stayed committed cleanly!
        links = "SELECT entity_id FROM core.provider_ids WHERE provider = 'opta' AND provider_key = 'optata000000000000000013'"
        self.assertEqual(self.db.execute(links).fetchall(), [(t_a,)])

        # Repair asset 2 and retry -> asset 1 skipped cleanly, asset 2 succeeds, 0 duplicates, 0 deletions!
        _write_parquet(self.tmp / "p13", "opta_lineups.parquet", {
            "match_id": ["optam1300000000000000001"],
            "team_id": ["optata000000000000000013"],
            "team_position": ["home"],
            "player_id": ["optap1300000000000000001"],
            "player_name": ["Matheus Cunha"],
            "shirt_number": [10],
            "is_starter": [True],
        })
        res_retry = run_sync(
            self.db,
            assets=[_asset_entry("opta-latest", fx_path), _asset_entry("opta-latest", lu_path)],
            scratch_dir=self.tmp / "sc13_2",
        )
        self.assertEqual(res_retry["status"], "ok")
        self.assertEqual(res_retry["errors"], 0)
        self.assertEqual(res_retry["assets_skipped"], 1)
        self.assertEqual(res_retry["assets_processed"], 1)
        self.assertEqual(self.db.execute(links).fetchall(), [(t_a,)])
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM core.matches").fetchone()[0],
            1,
        )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM core.opta_lineup_details").fetchone()[0],
            1,
        )


if __name__ == "__main__":
    unittest.main()
