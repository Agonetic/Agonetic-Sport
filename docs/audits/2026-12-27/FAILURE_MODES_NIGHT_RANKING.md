# The player ranking's read of a season

Written with the code (27 December 2026). Tests: `backend/tests/test_grades_on_arrival.py`.

`power.refresh_players` read its season with the query made for one match (`PLAYER_MATCHES`): some fifteen lookups a row, each row's events
asked three times. `SEASON_MATCHES` gives the same rows, each table's season read once.

- **RN1. A row more, less or different.** Same columns, types and rows as `PLAYER_MATCHES`, on tables with holes: no coverage, no line-up, no Elo, events
  without a player, a period or a flag, penalties of a shoot-out, a match dated in another award year, a team that is not in its match.
- **RN2. The order of the rows** gives the last digit of the sums (RK6). They are sorted by season, day, match and player: the order the read by match gave
  here, and no longer the plan's.
- **RN3. A lookup a row.** The planner expects a hundred rows where there are 179,000, and goes back to loops. `enable_nestloop` is off for this read.
- **RN4. The other seasons read too.** A condition through `s.season_id` does not reach the other tables' partitions: the seasons are named for each.
- **RN5. The settings left on.** They last the opening of the cursor: the reads after it keep the planner's own.
- **RN6. Memory.** The joins hold about 80 MB in the base for a season in progress and 150 MB for a whole one, for a few seconds, 20 MB before. Each stays under
  the 64 MB the worker's login may use before a temporary file. In another order of joins it was the whole season at each of eight joins: they are made as written.
- **RN7. A pass cut** during the read has written nothing, as before.
