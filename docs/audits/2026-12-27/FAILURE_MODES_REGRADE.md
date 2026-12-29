# Failure modes: the prepared appearances, when a season is graded again

Written with the code (27 December 2026). Tests: `backend/tests/test_dated_players.py` (RG1 to RG5) and `backend/tests/test_grades_on_arrival.py` (RG6).

A season's run (`power.refresh_players`) measures each match against the season's own matches: a few matches more move nearly every grade. On a local season of
5,466 matches (173,976 grades), five matches more move 112,531 grades by over 0.0001, in every match; 342 of them print another tenth. A run with nothing new moves none.
Each grade written marked its match (`ops.dated_player_pending`), so the whole season waited to be prepared again, for a column the run had just computed, and the
players' lists by venue, role, result or period read the full tables meanwhile.

**The rule.** In its own transaction, the run writes its grades into the rows already prepared (`dated_players.carry_grades`) and takes its marks off their
matches. The grades are the same as before; a reader sees the grades and the prepared rows change together.

- **RG1.** A grade that moves, comes or goes: the prepared rows are those a whole preparation would write, and the match stays ready.
- **RG2.** The match is also marked by another transaction (a correction arriving), was never prepared, or was prepared from tables stored anew since: it waits, as before.
- **RG3.** A calculator is preparing the season: nothing is carried, the matches wait. The run never waits for it. The run holds the same lock until it
  commits, so nobody prepares a match from the grades of before.
- **RG4.** An error (a right, a lock, a time limit): undone in a savepoint, said in one line (`dated_player_grades error=`). The run is published and the matches wait.
- **RG5.** The transaction had already marked matches for another reason, or the queue does not exist: nothing is carried.
- **RG6.** A real run after a corrected match: every match stays ready but the corrected one.

## Not covered

- A match graded on its arrival (`arrival_grades`) still waits for the calculator's next pass: its statistics had marked it anyway.
- The run writes as many rows as before. Its transaction lasts a second or two longer.
