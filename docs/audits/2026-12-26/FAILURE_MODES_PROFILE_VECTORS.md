# The players' playing profiles are computed on columns

Each time a season is recalculated, `embedding.refresh` places its players on 16 axes learnt from their statistics. On 11,260 players and 112 statistics, two loops made nearly all of its 7 s: 57 million products added one by one for the covariance, then 85,000 turns of its matrix, one number at a time. numpy now does both on whole columns. The vectors keep every digit: the players shown as similar do not change.

- **PV-1. Another last digit.** numpy's own `sum()` adds in another order than Python's, and that order changes with the processor. `_sums` makes the additions of Python's `sum()`, in its order, with the correction it has kept since Python 3.12, on every column at once. The test compares it with `sum()`, and `embed` with the old loops, kept in the test.
- **PV-2. Another processor.** Only additions, subtractions, products, divisions and square roots are used: they give the same result everywhere. No matrix product (BLAS), whose digits depend on the processor.
- **PV-3. A Python that adds otherwise.** If `sum()` changes again, the test says so. The vectors would then keep today's digits.
- **PV-4. A value not measured, NaN or infinite** counts as absent, as before: 0 once standardised, and it does not count towards the 9 statistics in 10 a player needs.
- **PV-5. A column that overflows, does not vary or is measured for too few players** is left out, as before. numpy's warnings are silenced there only, where dividing by zero is expected.
- **PV-6. The edge of a block.** The rows are added 256 at a time; the total and its correction pass from one block to the next. The test takes sizes on the edge and one past it.
- **PV-7. The collector must not carry numpy.** It reads this file's constants: numpy is imported inside the functions, as in the other calculations.
- **PV-8. A true/false value** was refused by name. It would now count as 1 or 0. None can arrive: the columns are the sums of the season's statistics.

Test: `backend/tests/test_embedding.py`.
