# Failure modes: one league's players, filtered by venue, role or result

Written with the code (27 December 2026). Test: « only broad reads use the projection » in `backend/api/test/dated-player-inputs.test.mjs`.

One league's season, filtered without a date, read `api.player_appearances` row by row (253,000 pages asked for). It now reads the prepared
appearances (`api.dated_player_facts`), as several leagues do (`broadPeriod`): 3,100 pages, 210 ms then 50.

- **OL1. Nested loops.** The planner expects one prepared match and finds 18,260. With the usual plan it compares them all with each of the
  league's 334 matches: 0.36 s, slower than before. The statement is planned without nested loops, by the same condition (`readSelection`).
- **OL2. A match not prepared, or corrected since.** It is read live in the same statement. With nothing prepared: 1.4 to 2 times faster.
- **OL3. A date.** `from` or `to` with one league keeps the live read: a few matches, found by their ids.
- **OL4. A small competition** (about 20 finished matches or fewer, or no player in the season). 10 to 50 ms more: the season's prepared
  matches are listed whole, whatever the league. Above about 25 matches it is faster.
- **OL5. Nothing in memory.** The database makes from 7 times fewer disk reads to about as many (large league: 2,404 then 1,200 on one
  base, 1,025 then 1,035 on another), and a few hundred more for a league without players.

This replaces « One league named keeps its present plan » (C3 of `docs/audits/2026-12-22/FAILURE_MODES_READ_API_10X.md`): that choice
was made for a few days between two dates, which still read live.
