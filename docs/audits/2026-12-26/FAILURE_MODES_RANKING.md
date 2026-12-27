# The player ranking of a season, computed on whole columns

Written with the code (26 December 2026). Tests: `backend/tests/test_season_columns.py` (RK1 to RK5).

`power.refresh_players` computes a season's scores, match grades and Ballon d'Or race from its player-matches (368,559 in the season measured). Each indicator was
fitted, then read again, one Python row at a time: 126 s of processor. `power.Columns` holds a group's rows a field at a time, and the same
formulas run on whole columns. Published scores must not move, so the rule is the same bits, not close figures.

- **RK1. A sum in another order.** `numpy.sum` adds by blocks and gives another last digit. A total built by `+=` is accumulated in the rows' order
  (`numpy.add.accumulate`, `numpy.bincount`). A Python `sum()` stays one: since 3.12 it carries a correction that `+=` has not.
- **RK2. `numpy.exp`** differs in the last digit between processors (with or without AVX-512), and `numpy` squares where Python's `**` calls `pow`. `exp`, `log`
  and `**` are Python's, `exp` once per distinct gap or context.
- **RK3. A blank read as a value.** `None` becomes nan in a column, and each field keeps apart which rows have it. A nan the source would send is a value,
  as before. An indicator under 30 values has no reference, as before.
- **RK4. A reference nobody reads.** The level fitted the Poisson references of every indicator, half of that work, to use them only where the context gave no
  expectation. They are fitted there alone (`wanted`): none in the seasons measured.
- **RK5. The order of the players and of the positions.** Later sums follow it. The cells are made in the same loop, in the same order: the tables are
  the same row by row, in their stored order.
- **RK6. The rows' own order** is the database's: `PLAYER_MATCHES` has no `ORDER BY`. Another plan moves the last digit of a few values, before and after this
  change alike. The query is not touched.
- **RK7. Memory.** The columns and the block scores are held beside the rows: 1.86 GB at the peak instead of 1.64 (the task has 4).
- **RK8. A match graded on its arrival** (`arrival_grades.py`) still uses the row formulas `_block_scores` and `match_contribution`: the test compares
  the two ways, `==`.
