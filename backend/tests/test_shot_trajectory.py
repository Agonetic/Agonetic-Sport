"""The SQL that keeps a season's shot trajectories and post-shot xGOT: pruned partitions, parameters, qualifier keys."""

import re
import unittest

from vega import postshot_xgot as psx


class ShotTrajectorySqlTest(unittest.TestCase):
    def test_the_refresh_is_pruned_and_reads_the_keys_alone(self):
        sql = psx.REFRESH_SEASON_TRAJECTORIES_SQL
        self.assertIn("a.season_id = %(sid)s::smallint", sql)
        self.assertIn("s.season_id = %(sid)s::smallint", sql)
        self.assertIn("IS DISTINCT FROM", sql)
        self.assertIn("agonetic_xgot", sql)

        # Every SQL parameter placeholder matches sql_params_for_season() 1-to-1.
        placeholders = set(re.findall(r"%\(([a-z0-9_]+)\)s", sql))
        params = psx.sql_params_for_season(2025)
        self.assertEqual(placeholders, set(params))

        # Key-only regex must match Opta keys in JSON & delimited strings, NEVER values after `:`.
        pat_120 = re.compile(psx._qkey_pattern("120"))
        for positive in (
            '{"120": null, "20": null}',
            '{"20": null, "120": "1"}',
            "20:1,120:1",
            "120,20",
            "20,120",
        ):
            self.assertIsNotNone(pat_120.search(positive), f"Expected match for {positive!r}")
        for negative in (
            '{"55": "120", "20": null}',
            '{"233": 120, "20": null}',
            "55:120,20:1",
            '{"1201": null}',
        ):
            self.assertIsNone(pat_120.search(negative), f"Unexpected false positive on {negative!r}")

        # Orphan cleanup query must constrain season_id on both sides (W3 partition pruning).
        prune_sql = psx.PRUNE_SEASON_ORPHAN_TRAJECTORIES_SQL
        self.assertIn("t.season_id = %(sid)s::smallint", prune_sql)
        self.assertIn("s.season_id = %(sid)s::smallint", prune_sql)


if __name__ == "__main__":
    unittest.main()
