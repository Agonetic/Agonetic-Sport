# Failure modes: an old match whose attendance changes calculated its whole season again

Written with the code (27 December 2026). Tests: OM1 to OM4 in `backend/tests/test_panna_unchanged_files_e2e.py`, and
`test_panna_incremental_sync_e2e.py` for OM3.

`worker.due_seasons` calculates a past season again when one of its finished matches is dated (`core.matches.updated_at`) after the last
pass. The nightly import compares every fixture since 2021 with the base, whatever its age. A venue, a referee or an attendance that
differed dated the match, though no calculation reads them (`store.UNCALCULATED_CELLS`).

- **OM1. A venue, a referee or an attendance alone.** Written, its revision and the versions of its pages move, its date does not:
  the season is not due.
- **OM2. Anything else** (status, day, score, half-time score, score at 90 minutes, round, source): dated as before, even with a new
  attendance beside it. The season is due.
- **OM3. A new attendance with facts the other files correct.** An old match that the fixtures file changed is read again whole the same
  night (`recent_days`). That was told by its date; it is now told by its version too. A fact that really changes dates the match itself.
- **OM4. The same file again**: nothing is written, as before.
- **OM5. Another reader of the date.** The clubs' Elo (cups), the award race and the post-shot model look at it as well. The first two read none of the three; the
  third looks at the version too.

What goes with it: a past season also took, on that occasion, the clubs' Elo of the day, which European matches move slightly.
Its scores now stay until a match of it is really corrected, or an earlier season is.
