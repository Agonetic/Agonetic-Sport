# Failure modes: one league's players, filtered by venue, role or result

Written with the code (27 December 2026). Test: « only broad reads use the projection » in `backend/api/test/dated-player-inputs.test.mjs`.

One league's season, filtered without a date, read `api.player_appearances` row by row (253,000 pages asked for). It now reads the prepared
appearances (`api.dated_player_facts`), as several leagues do (`broadPeriod`): 3,100 pages, 210 ms then 50.

- **OL1. Nested loops.** The planner expects one prepared match and finds 18,260. With the usual plan it compares them all with each of the
  league's 334 matches: 0.36 s, slower than before. The statement is planned without nested loops, by the same condition (`readSelection`).
- **OL2. A match not prepared, or corrected since.** It is read live in the same statement. With nothing prepared: 1.4 to 2 times faster.
- **OL3. A date.** `from` or `to` with one league keeps the live read: a few matches, found by their ids.
- **OL4. A league without players in the season.** 53 ms instead of 27: the prepared matches are listed for nothing.
