"""A supplier order number can have gaps. Only the complete stream may replace it."""
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest

from test_panna_incremental_sync_e2e import DSN, _asset, _build_catalog, _write_parquet, fresh, pq
from template_base import is_disposable_local_dsn


@unittest.skipUnless(DSN and pq and is_disposable_local_dsn(DSN), "disposable local PannaData database required")
class ActionOrder(unittest.TestCase):
    def setUp(self):
        from vega.panna.sync import run_sync
        self.db = fresh(DSN)
        self.addCleanup(self.db.close)
        self.x = self.db.execute
        self.x("INSERT INTO core.countries(code) VALUES ('FRA') ON CONFLICT DO NOTHING")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        days = dict(m_hist_loaded=320, m_hist_missing=300, m_hist_updated=280, m_recent=5)
        catalogue = _build_catalog(
            self.root / "files", dates_by_match={k: date.today()-timedelta(days=d) for k,d in days.items()},
            include_missing_data=True, updated_attendance=46000, v2_values=False, updated_at="2026-12-01T10:00:00Z",
        )
        self.source = "m_hist_loaded"
        self.path = self.root / "scratch"
        rows = pq.read_table(catalogue[-1]["path"]).to_pydict()
        self.event = i = rows["match_id"].index(self.source)
        self.rows = {k: v+[v[i]] for k, v in rows.items()}
        self.rows["event_id"][-1] += 5000
        self.rows["minute"][-1] += 3
        self.asset = self.write(self.rows)
        result = run_sync(self.db, assets=[*catalogue[:-1], self.asset], scratch_dir=self.path, recent_days=60)
        self.assertEqual(result["status"], "ok", result)
        self.mid, self.sid = self.x("SELECT match_id,season_id FROM ops.action_publications WHERE match_key=%s",
                                    (self.source,)).fetchone()
        self.assertEqual(len(self.actions()), 2)

    def write(self, rows):
        path = _write_parquet(self.root / "incoming", "events_Ligue_1.parquet", rows)
        return _asset(path, updated_at="2026-12-02T10:00:00Z")

    def sync(self, asset):
        from vega.panna.sync import run_sync
        result = run_sync(self.db, assets=[asset], scratch_dir=self.path, recent_days=60)
        self.assertEqual((result["status"], result["errors"]), ("ok", 0), result)
        return result

    def sparse(self, first, last):
        # The old numbering also puts the first event of the new file last.
        self.x("""UPDATE core.match_actions SET ordinal=CASE WHEN ordinal=0 THEN %s ELSE %s END
                  WHERE match_id=%s AND season_id=%s""", (last, first, self.mid, self.sid))

    def actions(self):
        return self.x("""SELECT event_id, ordinal, end_y, xmin::text FROM core.match_actions
                         WHERE season_id=%s AND match_id=%s ORDER BY ordinal""", (self.sid, self.mid)).fetchall()

    def held(self):
        return self.x("SELECT held FROM ops.action_publications WHERE match_key=%s", (self.source,)).fetchone()[0]

    def test_old_hold_rechecked_once_without_republishing_other_matches(self):
        self.sparse(1, 2)
        self.x("UPDATE ops.action_publications SET held=true WHERE match_key=%s", (self.source,))
        self.x("UPDATE ops.panna_sync_state SET checkpoint='complete' WHERE asset_name=%s", (self.asset["name"],))
        other = "SELECT match_id,event_id,ordinal,xmin::text FROM core.match_actions WHERE match_id<>%s ORDER BY 1,2"
        before = self.x(other,(self.mid,)).fetchall()
        self.assertEqual(self.sync(self.asset)["assets_processed"], 1)
        self.assertFalse(self.held())
        self.assertEqual([r[:2] for r in self.actions()], [(self.rows["event_id"][self.event],0),(self.rows["event_id"][-1],1)])
        self.assertEqual(before, self.x(other,(self.mid,)).fetchall())
        settled = self.actions()
        self.assertEqual(self.sync(self.asset)["assets_skipped"], 1)
        self.assertEqual(settled, self.actions())

    def test_missing_numbers_do_not_block_a_verified_correction(self):
        self.sparse(0, 29)
        self.rows["end_y"][self.event] = 67.0
        self.sync(self.write(self.rows))
        self.assertFalse(self.held())
        self.assertEqual([r[2] for r in self.actions()], [67,50])

    def test_missing_event_unknown_id_and_invalid_pass_stay_out(self):
        self.sparse(0, 18)
        before = self.actions()
        for change in ("shorter", "replacement", "unknown", "broken"):
            data = {k: list(v) for k,v in self.rows.items()}
            if change == "shorter":
                for col in data.values():
                    del col[self.event]
            elif change == "replacement":
                data["event_id"][self.event] += 333
            elif change == "unknown":
                data["event_id"][self.event] = None
            else:
                data["end_y"][-1] = None
            with self.subTest(change=change):
                asset = self.write(data)
                self.sync(asset)
                self.assertTrue(self.held())
                self.assertEqual(self.actions(), before)
                self.assertEqual(self.sync(asset)["assets_skipped"], 1)

    def test_gaps_cannot_hide_a_repeated_block(self):
        self.x("UPDATE core.match_actions SET ordinal=17 WHERE ordinal=1 AND match_id=%s AND season_id=%s",
               (self.mid, self.sid))
        before = self.actions()
        self.sync(self.write({k: v*2 for k,v in self.rows.items()}))
        self.assertTrue(self.held())
        self.assertEqual(before,self.actions())

    def _upgrade(self, asset):
        self.x("UPDATE ops.panna_sync_state SET checkpoint='complete' WHERE asset_name=%s", (asset["name"],))
        self.assertEqual(self.sync(asset)["assets_processed"], 1)

    def test_first_observation_of_a_broken_pass_is_not_proof_on_replay(self):
        before = self.actions()
        self.x("DELETE FROM ops.action_publications WHERE match_id=%s", (self.mid,))
        self.rows["end_y"][self.event] = None
        bad = self.write(self.rows)
        self.sync(bad)
        self.assertTrue(self.held())
        self._upgrade(bad)
        self.assertTrue(self.held())
        self.assertEqual(self.actions(), before)
        self.assertEqual(self.sync(bad)["assets_skipped"], 1)

    def test_same_last_id_does_not_clear_a_missing_event_or_an_unrelated_duplicate(self):
        self.x("UPDATE core.match_actions SET ordinal=7 WHERE ordinal=1 AND match_id=%s AND season_id=%s",
               (self.mid, self.sid))
        before = self.actions()
        data = {k: list(v) for k,v in self.rows.items()}
        data["event_id"][self.event] = data["event_id"][-1]
        bad = self.write(data)
        self.sync(bad)
        self.assertTrue(self.held())
        self.assertEqual(before, self.actions())

    def test_repeated_reordered_stream_is_not_a_longer_publication(self):
        self.sparse(1, 2)
        before = self.actions()
        bad = self.write({k: list(reversed(v))*2 for k,v in self.rows.items()})
        self.sync(bad)
        self.assertTrue(self.held())
        self.assertEqual(before, self.actions())

    def test_a_new_action_can_reuse_a_number_at_another_time_in_a_sparse_file(self):
        self.sparse(0, 18)
        before = self.actions()
        more = {k: v + [v[self.event]] for k, v in self.rows.items()}
        self.sync(self.write(more))
        self.assertTrue(self.held())
        self.assertEqual(self.actions(), before)
        more["minute"][-1] += 1
        self.sync(self.write(more))
        self.assertFalse(self.held())
        self.assertEqual([r[0] for r in self.actions()], [more["event_id"][i] for i in (self.event, -2, -1)])
