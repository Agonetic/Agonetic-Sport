"""PostgreSQL 18 E2E tests for incremental PannaData sync (`recent_days` window).

Verifies that nightly `panna-sync` (`VEGA_PANNA_RECENT_DAYS=60`):
1. Skips already-loaded finished historical matches (> recent_days old, untouched by load_fixtures)
   across the six settled Opta match loaders (`load_lineups`, `load_events`, `load_shot_events`,
   `load_shot_aggregates`, `load_player_stats`, `load_xmetrics`),
   preserving both existing values and `xmin`. Revisit corrected actions even on settled matches.
2. STILL loads finished historical matches (> recent_days old) that are missing Opta data.
3. STILL refreshes finished historical matches (> recent_days old) whose fixture row was updated in
   the same run (`core.matches.updated_at >= sync_started_at`).
4. ALWAYS refreshes recent matches (<= recent_days old).
5. Disables the window completely when `force=True`.
"""

from datetime import date, timedelta
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import urlparse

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

from template_base import fresh

DSN = os.environ.get("VEGA_V2_PANNADATA_E2E_DSN")


def _write_parquet(directory: Path, name: str, columns: dict) -> Path:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(columns), path)
    return path


def _asset(path: Path, *, updated_at: str) -> dict:
    return {
        "release_tag": "opta-latest",
        "name": path.name,
        "size": path.stat().st_size,
        "updated_at": updated_at,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "path": str(path),
        "url": f"file://{path}",
    }


def _season_str(d: date) -> str:
    y = d.year if d.month >= 7 else d.year - 1
    y = max(y, 2021)
    return f"{y}-{y + 1}"


def _build_catalog(
    root: Path,
    *,
    dates_by_match: dict[str, date],
    include_missing_data: bool,
    updated_attendance: float,
    v2_values: bool,
    updated_at: str,
) -> list[dict]:
    opta_dir = root / "opta-latest"
    all_mids = ["m_hist_loaded", "m_hist_missing", "m_hist_updated", "m_recent"]
    m_date = {m: dates_by_match[m].isoformat() for m in all_mids}
    m_season = {m: _season_str(dates_by_match[m]) for m in all_mids}

    fixtures = _write_parquet(opta_dir, "opta_fixtures.parquet", {
        "match_id": all_mids,
        "match_date": [m_date[m] for m in all_mids],
        "match_status": ["Played"] * 4,
        "home_team": ["Paris Saint-Germain"] * 4,
        "away_team": ["Olympique Lyonnais"] * 4,
        "home_team_id": ["opta_t_psg"] * 4,
        "away_team_id": ["opta_t_ol"] * 4,
        "home_score": ["2", "1", "3", "2"],
        "away_score": ["0", "0", "1", "1"],
        "home_score_ht": ["1", "0", "1", "1"],
        "away_score_ht": ["0", "0", "0", "0"],
        "competition": ["Ligue_1"] * 4,
        "season": [m_season[m] for m in all_mids],
        "venue_id": ["v1"] * 4,
        "venue_name": ["Parc des Princes"] * 4,
        "venue_latitude": [48.8414] * 4,
        "venue_longitude": [2.2530] * 4,
        "venue_neutral": [False] * 4,
        "referee_id": ["ref_1"] * 4,
        "referee_name": ["Clement Turpin"] * 4,
        "attendance": [45000.0, 44000.0, updated_attendance, 47000.0],
    })

    players = _write_parquet(opta_dir, "opta_players.parquet", {
        "player_id": ["opta_p_1"],
        "player_name": ["Ousmane Dembele"],
        "first_name": ["Ousmane"],
        "last_name": ["Dembele"],
        "dob": [date(1997, 5, 15)],
        "nationality": ["FRA"],
        "height_cm": [178.0],
    })

    active_mids = ["m_hist_loaded", "m_hist_updated", "m_recent"]
    if include_missing_data:
        active_mids.insert(1, "m_hist_missing")
    m_ev_base = {
        "m_hist_loaded": 1000,
        "m_hist_missing": 2000,
        "m_hist_updated": 3000,
        "m_recent": 4000,
    }

    # Mutate all 7 match-level values between Run 1 (v2_values=False) and Run 2 (v2_values=True)
    # so we distinguish a genuine skip from an identical-value no-op upsert.
    ev_minute = 25 if v2_values else 20
    lu_minutes = 85.0 if v2_values else 90.0
    lu_shirt = 11.0 if v2_values else 10.0
    shot_total = 4 if v2_values else 3
    pms_touches = 77.0 if v2_values else 65.0
    xm_xpass = 42.5 if v2_values else 35.0

    lineups = _write_parquet(opta_dir, "opta_lineups.parquet", {
        "match_id": active_mids,
        "match_date": [m_date[m] for m in active_mids],
        "player_id": ["opta_p_1"] * len(active_mids),
        "player_name": ["Ousmane Dembele"] * len(active_mids),
        "team_id": ["opta_t_psg"] * len(active_mids),
        "team_name": ["Paris Saint-Germain"] * len(active_mids),
        "team_position": ["home"] * len(active_mids),
        "position": ["Striker"] * len(active_mids),
        "position_side": ["Right"] * len(active_mids),
        "formation_place": ["9"] * len(active_mids),
        "shirt_number": [lu_shirt] * len(active_mids),
        "is_starter": [True] * len(active_mids),
        "minutes_played": [lu_minutes] * len(active_mids),
        "sub_on_minute": [float("nan")] * len(active_mids),
        "sub_off_minute": [float("nan")] * len(active_mids),
        "competition": ["Ligue_1"] * len(active_mids),
        "season": [m_season[m] for m in active_mids],
        "sub_position": [None] * len(active_mids),
        "captain": [False] * len(active_mids),
        "known_name": ["O. Dembele"] * len(active_mids),
        "short_first_name": ["O."] * len(active_mids),
        "short_last_name": ["Dembele"] * len(active_mids),
        "team_average_age": [25.0] * len(active_mids),
        "team_kit_json": [None] * len(active_mids),
        "team_official_json": [None] * len(active_mids),
    })

    events = _write_parquet(opta_dir, "opta_events.parquet", {
        "match_id": active_mids,
        "event_id": [str(m_ev_base[m] + 1) for m in active_mids],
        "event_type": ["goal"] * len(active_mids),
        "minute": [float(ev_minute)] * len(active_mids),
        "second": [5.0] * len(active_mids),
        "team_id": ["opta_t_psg"] * len(active_mids),
        "player_id": ["opta_p_1"] * len(active_mids),
        "player_name": ["Ousmane Dembele"] * len(active_mids),
        "player_on_id": [None] * len(active_mids),
        "player_off_id": [None] * len(active_mids),
        "competition": ["Ligue_1"] * len(active_mids),
        "season": [m_season[m] for m in active_mids],
    })

    shot_events = _write_parquet(opta_dir, "opta_shot_events.parquet", {
        "match_id": active_mids,
        "event_id": [m_ev_base[m] + 2 for m in active_mids],
        "player_id": ["opta_p_1"] * len(active_mids),
        "player_name": ["Ousmane Dembele"] * len(active_mids),
        "team_id": ["opta_t_psg"] * len(active_mids),
        "minute": [float(ev_minute)] * len(active_mids),
        "second": [5.0] * len(active_mids),
        "x": [89.0] * len(active_mids),
        "y": [50.0] * len(active_mids),
        "outcome": [1.0] * len(active_mids),
        "is_goal": [True] * len(active_mids),
        "type_id": [16.0] * len(active_mids),
        "body_part": ["LeftFoot"] * len(active_mids),
        "situation": ["OpenPlay"] * len(active_mids),
        "big_chance": [True] * len(active_mids),
        "competition": ["Ligue_1"] * len(active_mids),
        "season": [m_season[m] for m in active_mids],
        "xg": [0.45] * len(active_mids),
        "goalmouth_y": [50.0] * len(active_mids),
        "goalmouth_z": [12.0] * len(active_mids),
        "xgot": [0.60] * len(active_mids),
        "is_own_goal": [False] * len(active_mids),
        "is_blocked": [False] * len(active_mids),
        "thin_feed": [False] * len(active_mids),
    })

    shots_agg = _write_parquet(opta_dir, "opta_shots.parquet", {
        "match_id": active_mids,
        "player_id": ["opta_p_1"] * len(active_mids),
        "player_name": ["Ousmane Dembele"] * len(active_mids),
        "team_id": ["opta_t_psg"] * len(active_mids),
        "team_name": ["Paris Saint-Germain"] * len(active_mids),
        "position": ["Striker"] * len(active_mids),
        "minutes_played": [int(lu_minutes)] * len(active_mids),
        "total_shots": [shot_total] * len(active_mids),
        "shots_on_target": [2] * len(active_mids),
        "shots_off_target": [1] * len(active_mids),
        "shots_blocked": [0] * len(active_mids),
        "shots_inside_box": [2] * len(active_mids),
        "shots_outside_box": [1] * len(active_mids),
        "shots_box_centre": [2] * len(active_mids),
        "shots_box_left": [0] * len(active_mids),
        "shots_box_right": [1] * len(active_mids),
        "shots_right_foot": [1] * len(active_mids),
        "shots_left_foot": [2] * len(active_mids),
        "shots_header": [0] * len(active_mids),
        "goals": [1] * len(active_mids),
        "goals_inside_box": [1] * len(active_mids),
        "shots_open_play": [shot_total] * len(active_mids),
        "shots_corner": [0] * len(active_mids),
        "shots_penalty": [0] * len(active_mids),
        "big_chance_created": [1] * len(active_mids),
        "big_chance_missed": [0] * len(active_mids),
        "big_chance_scored": [1] * len(active_mids),
        "competition": ["Ligue_1"] * len(active_mids),
        "season": [m_season[m] for m in active_mids],
    })

    player_stats = _write_parquet(opta_dir, "opta_player_stats.parquet", {
        "match_id": active_mids,
        "match_date": [m_date[m] for m in active_mids],
        "match_description": ["PSG vs OL"] * len(active_mids),
        "player_id": ["opta_p_1"] * len(active_mids),
        "player_name": ["Ousmane Dembele"] * len(active_mids),
        "first_name": ["Ousmane"] * len(active_mids),
        "last_name": ["Dembele"] * len(active_mids),
        "shirt_number": [10.0] * len(active_mids),
        "position": ["Striker"] * len(active_mids),
        "position_side": ["Right"] * len(active_mids),
        "formation_place": ["9"] * len(active_mids),
        "team_id": ["opta_t_psg"] * len(active_mids),
        "team_name": ["Paris Saint-Germain"] * len(active_mids),
        "team_position": ["home"] * len(active_mids),
        "team_formation": ["433"] * len(active_mids),
        "home_score": [2.0] * len(active_mids),
        "away_score": [0.0] * len(active_mids),
        "competition": ["Ligue_1"] * len(active_mids),
        "season": [m_season[m] for m in active_mids],
        "minsPlayed": [lu_minutes] * len(active_mids),
        "goals": [1.0] * len(active_mids),
        "goalAssist": [0.0] * len(active_mids),
        "totalScoringAtt": [float(shot_total)] * len(active_mids),
        "ontargetScoringAtt": [2.0] * len(active_mids),
        "accuratePass": [40.0] * len(active_mids),
        "totalPass": [48.0] * len(active_mids),
        "touches": [pms_touches] * len(active_mids),
        "touchesInOppBox": [7.0] * len(active_mids),
        "carries": [20.0] * len(active_mids),
        "progressiveCarries": [5.0] * len(active_mids),
        "possWonAtt3rd": [2.0] * len(active_mids),
        "penAreaEntries": [4.0] * len(active_mids),
        "bigChanceCreated": [1.0] * len(active_mids),
        "totalCrossNocorner": [2.0] * len(active_mids),
        "yellowCard": [0.0] * len(active_mids),
    })

    xmetrics = _write_parquet(opta_dir, "opta_xmetrics_bymatch.parquet", {
        "player_id": ["opta_p_1"] * len(active_mids),
        "team_id": ["opta_t_psg"] * len(active_mids),
        "match_id": active_mids,
        "player_name": ["Ousmane Dembele"] * len(active_mids),
        "team_name": ["Paris Saint-Germain"] * len(active_mids),
        "competition": ["Ligue_1"] * len(active_mids),
        "league": ["Ligue_1"] * len(active_mids),
        "season": [m_season[m] for m in active_mids],
        "minutes": [lu_minutes] * len(active_mids),
        "xg": [0.45] * len(active_mids),
        "npxg": [0.45] * len(active_mids),
        "xgot": [0.60] * len(active_mids),
        "xa": [0.20] * len(active_mids),
        "gsaa": [float("nan")] * len(active_mids),
        "xgot_faced": [float("nan")] * len(active_mids),
        "sum_xpass": [xm_xpass] * len(active_mids),
        "xpass_overperformance": [1.2] * len(active_mids),
        "placement_added": [0.05] * len(active_mids),
        "chains_involved": [10] * len(active_mids),
        "chain_xg": [0.80] * len(active_mids),
        "aerial_woe": [0.01] * len(active_mids),
    })

    actions = _write_parquet(opta_dir, "events_Ligue_1.parquet", {
        "match_id": active_mids,
        "event_id": [m_ev_base[m] + 10 for m in active_mids],
        "type_id": [1] * len(active_mids),
        "player_id": ["opta_p_1"] * len(active_mids),
        "player_name": ["Ousmane Dembele"] * len(active_mids),
        "team_id": ["opta_t_psg"] * len(active_mids),
        "minute": [ev_minute] * len(active_mids),
        "second": [5] * len(active_mids),
        "x": [75.0] * len(active_mids),
        "y": [50.0] * len(active_mids),
        "end_x": [89.0] * len(active_mids),
        "end_y": [50.0] * len(active_mids),
        "outcome": [1] * len(active_mids),
        "period_id": [1] * len(active_mids),
        "qualifier_json": ['{"140":"89.0"}'] * len(active_mids),
        "competition": ["Ligue_1"] * len(active_mids),
        "season": [m_season[m] for m in active_mids],
    })

    return [
        _asset(p, updated_at=updated_at)
        for p in (fixtures, players, lineups, events, shot_events, shots_agg, player_stats, xmetrics, actions)
    ]


@unittest.skipUnless(
    DSN and psycopg is not None and pa is not None and pq is not None,
    "Set VEGA_V2_PANNADATA_E2E_DSN with psycopg+pyarrow installed to run PG 18 incremental Panna E2E",
)
class PannaIncrementalSyncE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = urlparse(DSN)
        if target.hostname not in ("localhost", "127.0.0.1", "::1") or not target.path.startswith("/vega_v2_"):
            raise RuntimeError("Disposable local vega_v2_* database required")
        cls.db = fresh(DSN)
        cls.db.execute("INSERT INTO core.countries(code) VALUES ('FRA') ON CONFLICT DO NOTHING")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "db"):
            cls.db.execute("DROP SCHEMA IF EXISTS api, ops, agg, core CASCADE")
            cls.db.close()

    def _match_snapshot(self, vmid: int) -> dict[str, tuple]:
        specs = {
            "lineup_players": "SELECT shirt_number, xmin::text FROM core.lineup_players WHERE match_id = %s",
            "opta_lineup_details": "SELECT minutes_played, xmin::text FROM core.opta_lineup_details WHERE match_id = %s",
            "match_events": "SELECT minute, xmin::text FROM core.match_events WHERE match_id = %s",
            "shots": "SELECT minute, xmin::text FROM core.shots WHERE match_id = %s",
            "opta_shot_aggregates": "SELECT total_shots, xmin::text FROM core.opta_shot_aggregates WHERE match_id = %s",
            "player_match_stats": "SELECT touches, xmin::text FROM core.player_match_stats WHERE match_id = %s",
            "opta_player_xmetrics": "SELECT round(sum_xpass::numeric, 1), xmin::text FROM core.opta_player_xmetrics WHERE match_id = %s",
            "match_actions": "SELECT minute, xmin::text FROM core.match_actions WHERE match_id = %s",
        }
        return {tbl: self.db.execute(sql, (vmid,)).fetchone() for tbl, sql in specs.items()}

    def test_recent_days_skips_loaded_history_loads_missing_and_refreshes_updated_and_recent(self):
        from vega.panna.sync import run_sync

        today = date.today()
        dates_by_match = {
            "m_hist_loaded": today - timedelta(days=200),
            "m_hist_missing": today - timedelta(days=190),
            "m_hist_updated": today - timedelta(days=180),
            "m_recent": today - timedelta(days=10),
        }

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Run 1 (full initial sync, recent_days=None): loads m_hist_loaded, m_hist_updated, m_recent;
            # m_hist_missing exists as a fixture only (no Opta match data yet).
            cat1 = _build_catalog(
                root / "run1",
                dates_by_match=dates_by_match,
                include_missing_data=False,
                updated_attendance=46000.0,
                v2_values=False,
                updated_at="2026-12-07T01:00:00Z",
            )
            res1 = run_sync(self.db, assets=cat1, scratch_dir=root / "sc1")
            self.assertEqual(res1["status"], "ok")
            self.assertEqual(res1["errors"], 0)
            self.assertIsNone(res1["recent_days"])

            mids = dict(
                self.db.execute(
                    """SELECT provider_key, entity_id FROM core.provider_ids
                       WHERE entity_type = 'match' AND provider = 'opta' AND is_current"""
                ).fetchall()
            )
            self.assertEqual(set(mids.keys()), set(dates_by_match.keys()))

            observed=dict(self.db.execute("""SELECT family::text, fingerprint FROM ops.match_observations
                WHERE provider='opta' AND match_id=%s AND provider_key='m_hist_loaded'
                AND checked_at IS NOT NULL AND good_at IS NOT NULL""",(mids["m_hist_loaded"],)))
            for family in ("summary","lineups","events","shots","player_stats"):
                with self.subTest(family=family):
                    self.assertIsNotNone(observed.get(family))
            # A pre-upgrade asset is already marked as imported, but has no game fingerprints yet.
            self.db.execute("DELETE FROM ops.action_publications")
            run_sync(self.db, assets=cat1, scratch_dir=root / "sc_index", recent_days=60)
            with self.subTest("bootstrap unchanged files exactly once"):
                # The player review flag can change. A second publication
                # would update the observation time or the match fingerprint.
                observation = "SELECT match_key,observed_at,fingerprint FROM ops.action_publications ORDER BY 1"
                indexed=self.db.execute(observation).fetchall()
                self.assertEqual(len(indexed),3)
                again=run_sync(self.db, assets=cat1, scratch_dir=root / "sc_index2", recent_days=60)
                self.assertEqual(again["status"],"ok")
                self.assertEqual(self.db.execute(observation).fetchall(),indexed)

            # Backdate prior asset started_at older than core.matches.updated_at (both before Run 2's
            # sync_started_at) to simulate downstream loaders (load_shot_events/load_xmetrics) bumping
            # core.matches.updated_at after earlier assets started in the prior run — Run 2 MUST still skip!
            self.db.execute("UPDATE ops.panna_sync_state SET started_at = now() - interval '2 hours'")
            self.db.execute("UPDATE core.matches SET updated_at = now() - interval '1 hour'")

            snap_loaded_r1 = self._match_snapshot(mids["m_hist_loaded"])
            for tbl, row in snap_loaded_r1.items():
                self.assertIsNotNone(row, f"m_hist_loaded missing initial row in core.{tbl}")
            for tbl, row in self._match_snapshot(mids["m_hist_missing"]).items():
                self.assertIsNone(row, f"m_hist_missing should start empty in core.{tbl}")

            # Run 2 (nightly incremental sync, recent_days=60):
            # All Parquet SHA-256s change AND every match has v2_values=True.
            cat2 = _build_catalog(
                root / "run2",
                dates_by_match=dates_by_match,
                include_missing_data=True,
                updated_attendance=46123.0,  # bumps core.matches.updated_at for m_hist_updated!
                v2_values=True,
                updated_at="2026-12-08T01:00:00Z",
            )
            res2 = run_sync(self.db, assets=cat2, scratch_dir=root / "sc2", recent_days=60)
            self.assertEqual(res2["status"], "ok")
            self.assertEqual(res2["errors"], 0)
            self.assertEqual(res2["recent_days"], 60)

            # Historical actions can be corrected in place. Other settled families do not move.
            historical = self._match_snapshot(mids["m_hist_loaded"])
            self.assertEqual(historical["match_actions"][0], 25)
            for table, prior in snap_loaded_r1.items():
                if table != "match_actions":
                    self.assertEqual(historical[table], prior, table)

            # 2) m_hist_missing MUST be loaded across all 7 tables despite being 190 days old!
            expected_v2 = {
                "lineup_players": 11,
                "opta_lineup_details": 85,
                "match_events": 25,
                "shots": 25,
                "opta_shot_aggregates": 4,
                "player_match_stats": 77,
                "opta_player_xmetrics": 42.5,
                "match_actions": 25,
            }
            for label in ("m_hist_missing", "m_hist_updated", "m_recent"):
                snap = self._match_snapshot(mids[label])
                for tbl, want in expected_v2.items():
                    self.assertIsNotNone(snap[tbl], f"{label} missing row in core.{tbl}")
                    self.assertEqual(float(snap[tbl][0]), float(want), f"{label} was not updated to v2 in core.{tbl}")

            # Reuse the matches already stored if the player's key has since become reliable.
            key = mids["m_hist_loaded"]
            self.db.execute("""UPDATE core.match_actions SET player_id=NULL,source_player_key='opta_p_1'
                               WHERE match_id=%s""", (key,))
            self.db.execute("""INSERT INTO ops.native_identity_conflicts(entity_type,provider,provider_key,batch,proposal)
                 VALUES ('player','opta','opta_p_1',gen_random_uuid(),'{}')""")
            run_sync(self.db, assets=cat2, scratch_dir=root / "sc_held", recent_days=60)
            self.assertIsNone(self.db.execute("SELECT player_id FROM core.match_actions WHERE match_id=%s",(key,)).fetchone()[0],
                              "a withheld identity must stay out even if it is in the current roster")
            self.db.execute("DELETE FROM ops.native_identity_conflicts WHERE provider_key='opta_p_1'")
            linked = run_sync(self.db, assets=cat2, scratch_dir=root / "sc_player", recent_days=60)
            self.assertEqual(linked["status"], "ok")
            with self.subTest("resolved passer"):
                self.assertEqual(self.db.execute("""SELECT count(*) FROM core.match_actions a JOIN core.lineup_players l
                ON l.season_id=a.season_id AND l.match_id=a.match_id AND l.team_id=a.team_id AND l.player_id=a.player_id
                WHERE a.match_id=%s""",(key,)).fetchone()[0], 1, "resolved passer, no new file")

            historical = self._match_snapshot(key)

            # 3) Run 3 simulating an interrupted/errored asset (status='error' on events_Ligue_1.parquet):
            # ONLY the interrupted asset bypasses incremental skip and reloads m_hist_loaded, while clean 'ok'
            # assets remain skipped.
            self.db.execute(
                "UPDATE ops.panna_sync_state SET status = 'error' WHERE release_tag = 'opta-latest' AND asset_name = 'events_Ligue_1.parquet'"
            )
            res_retry = run_sync(self.db, assets=cat2, scratch_dir=root / "sc_retry", recent_days=60)
            self.assertEqual(res_retry["status"], "ok")
            snap_after_retry = self._match_snapshot(mids["m_hist_loaded"])
            self.assertEqual(snap_after_retry["match_actions"], historical["match_actions"], "no rewrite on retry")
            self.db.execute("DELETE FROM core.match_actions WHERE match_id=%s", (mids["m_hist_missing"],))
            self.db.execute("UPDATE core.provider_ids SET is_current=false WHERE provider='opta' AND entity_type='match' AND provider_key='m_hist_missing'")
            run_sync(self.db, assets=cat2, scratch_dir=root / "sc_absent", recent_days=60)
            self.assertIsNone(self._match_snapshot(mids["m_hist_missing"])["match_actions"])
            self.db.execute("UPDATE core.provider_ids SET is_current=true WHERE provider='opta' AND entity_type='match' AND provider_key='m_hist_missing'")
            run_sync(self.db, assets=cat2, scratch_dir=root / "sc_link", recent_days=60)
            self.assertEqual(self._match_snapshot(mids["m_hist_missing"])["match_actions"][0], 25, "same asset, resolved link")
            # Same number of rows but a missing end coordinate: never lose the old trajectories.
            broken = pq.read_table(cat2[-1]["path"]).to_pydict()
            broken.pop("end_y")
            broken_path = _write_parquet(root / "no_end", "events_Ligue_1.parquet", broken)
            run_sync(self.db, assets=[_asset(broken_path,updated_at="2026-12-08T22:00:00Z")],
                     scratch_dir=root / "sc_no_end", recent_days=60)
            with self.subTest("missing column"):
                self.assertEqual(self.db.execute("SELECT end_y FROM core.match_actions WHERE match_id=%s", (key,)).fetchone(),(50.0,))
                self.assertEqual(self.db.execute("SELECT held FROM ops.action_publications WHERE match_id=%s",(key,)).fetchone(),(True,))

            broken["end_y"] = [None] * len(broken["match_id"])
            blank = _write_parquet(root / "null_end", "events_Ligue_1.parquet", broken)
            run_sync(self.db, assets=[_asset(blank,updated_at="2026-12-08T22:20:00Z")],
                     scratch_dir=root / "sc_null_end", recent_days=60)
            self.assertEqual(self.db.execute("SELECT end_y FROM core.match_actions WHERE match_id=%s", (key,)).fetchone(),(50.0,))

            # Two successive defective releases should never replace the validated fingerprint.
            stable = self.db.execute("SELECT fingerprint FROM ops.action_publications WHERE match_key='m_hist_loaded'").fetchone()
            rows = pq.read_table(cat2[-1]["path"]).to_pydict()
            for repeat in range(2):
                bad = _write_parquet(root / f"bad{repeat}", "events_Ligue_1.parquet", {k:v*2 for k,v in rows.items()})
                run_sync(self.db, assets=[_asset(bad, updated_at=f"2026-12-09T0{repeat}:40:00Z")],
                         scratch_dir=root / f"sc_bad{repeat}", recent_days=60)
                self.assertEqual(self.db.execute("SELECT count(*) FROM core.match_actions WHERE match_id=%s", (key,)).fetchone()[0], 1)
                self.assertEqual(self.db.execute("SELECT fingerprint,held FROM ops.action_publications WHERE match_key='m_hist_loaded'").fetchone(), (*stable,True))
            partial = pq.read_table(cat2[-1]["path"]).to_pydict()
            longer = {k: v*2 for k,v in partial.items()}
            for i in range(len(partial["event_id"]), len(longer["event_id"])):
                longer["event_id"][i] += 1000
                longer["minute"][i] += 10
            part_path = _write_parquet(root / "partial", "events_Ligue_1.parquet", longer)
            run_sync(self.db, assets=[_asset(part_path, updated_at="2026-12-09T01:00:00Z")], scratch_dir=root / "sc_long", recent_days=60)
            before = self.db.execute("SELECT count(*) FROM core.match_actions WHERE match_id=%s", (mids["m_hist_loaded"],)).fetchone()[0]
            self.assertEqual(before, 2)
            clock_query = "SELECT event_id, minute, second FROM core.match_actions WHERE match_id=%s ORDER BY event_id"
            previous_clock = self.db.execute(clock_query,(key,)).fetchall()
            for step, (field, invalid) in enumerate((("minute",-1),("second",65)), start=1):
                damaged = {name: list(values) for name,values in longer.items()}
                damaged[field][damaged["match_id"].index("m_hist_loaded")] = invalid
                bad_clock = _write_parquet(root / ("bad_"+field), "events_Ligue_1.parquet", damaged)
                run_sync(self.db, assets=[_asset(bad_clock, updated_at=f"2026-12-09T01:0{step}:00Z")],
                         scratch_dir=root / ("sc_clock_"+field), recent_days=60)
                with self.subTest(clock=field):
                    self.assertEqual(self.db.execute(clock_query,(key,)).fetchall(),previous_clock)
                    self.assertTrue(self.db.execute("SELECT held FROM ops.action_publications WHERE match_id=%s",(key,)).fetchone()[0])
            # A single broken pass among other good passes on this match.
            longer["end_y"][longer["match_id"].index("m_hist_loaded")]=None
            individual = _write_parquet(root / "incomplete_pass", "events_Ligue_1.parquet", longer)
            run_sync(self.db, assets=[_asset(individual, updated_at="2026-12-09T01:10:00Z")],
                     scratch_dir=root / "sc_individual", recent_days=60)
            with self.subTest("a single lost trajectory"):
                self.assertEqual(self.db.execute("SELECT count(end_y) FROM core.match_actions WHERE match_id=%s",(key,)).fetchone()[0],2)
                self.assertTrue(self.db.execute("SELECT held FROM ops.action_publications WHERE match_id=%s",(key,)).fetchone()[0])
            run_sync(self.db, assets=[cat2[-1]], scratch_dir=root / "sc_short", recent_days=60)
            self.assertEqual(self.db.execute("SELECT count(*) FROM core.match_actions WHERE match_id=%s", (mids["m_hist_loaded"],)).fetchone()[0], before, "truncated publication")
            self.assertEqual(float(snap_after_retry["match_actions"][0]), 25.0, "Errored asset retry must reload m_hist_loaded")
            self.assertEqual(snap_after_retry["player_match_stats"], snap_loaded_r1["player_match_stats"], "Unchanged ok assets stay skipped")

            # 4) Run 4 with force=True ignores recent_days and reloads m_hist_loaded to v2 across all tables
            res3 = run_sync(self.db, assets=cat2, scratch_dir=root / "sc3", force=True, recent_days=60)
            self.assertEqual(res3["status"], "ok")
            self.assertIsNone(res3["recent_days"])
            snap_loaded_r3 = self._match_snapshot(mids["m_hist_loaded"])
            for tbl, want in expected_v2.items():
                self.assertEqual(float(snap_loaded_r3[tbl][0]), float(want), f"force=True must reload core.{tbl}")

            # A shared 1-0 match. Only a card and a miss arrive. Do not lose the
            # published goal, its shot, or transfer ownership to the broken feed.
            mid=mids["m_hist_missing"]
            x=self.db.execute
            x("""INSERT INTO core.provider_ids(entity_type,provider,provider_key,entity_id,is_current)
                 VALUES ('match','pitchapi','m_aaaaam',%s,true)""",(mid,))
            x("UPDATE ops.family_provenance SET provider='pitchapi' WHERE match_id=%s AND family IN ('events','shots')",(mid,))
            def snapshot():
                return (x("SELECT event_type::text FROM core.match_events WHERE match_id=%s",(mid,)).fetchall(),
                        x("SELECT outcome::text FROM core.shots WHERE match_id=%s",(mid,)).fetchall(),
                        x("SELECT family,provider FROM ops.family_provenance WHERE match_id=%s AND family IN ('events','shots') ORDER BY 1",(mid,)).fetchall(),
                        x("SELECT family,fingerprint FROM ops.match_observations WHERE match_id=%s AND provider='opta' AND family IN ('events','shots') ORDER BY 1",(mid,)).fetchall())
            initial=snapshot()
            self.assertEqual(initial[:2],([("goal",)],[("goal",)]))
            damaged=[]
            for asset in cat2[3:5]:
                path=Path(asset["path"])
                data=pq.read_table(path).to_pydict()
                i=data["match_id"].index("m_hist_missing")
                if "event_type" in data:
                    data["event_type"][i]="yellow_card"
                else:
                    data["type_id"][i]=13.
                    data["is_goal"][i]=False
                    data["outcome"][i]=0.
                damaged.append(_asset(_write_parquet(root / "miscount",path.name,data),updated_at="2026-12-09T02:00:00Z"))
            result=run_sync(self.db, assets=damaged, scratch_dir=root / "sc_miscount",force=True)
            self.assertEqual(result["status"],"ok")
            self.assertEqual(snapshot(),initial)


if __name__ == "__main__":
    unittest.main()
