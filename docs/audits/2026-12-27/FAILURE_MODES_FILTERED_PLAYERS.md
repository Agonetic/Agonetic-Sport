# Failure modes: the players' lists by venue, role or result, after a season is graded again

Written with the code (27 December 2026). Tests: `backend/tests/test_dated_players.py` (FP1 to FP3, D1 to D9).

These lists read prepared appearances (`agg.dated_player_facts`). A match whose grades moved is no longer ready: until the calculator has prepared it again, its
four source tables are read. The season's run (`power.refresh_players`) measures each match against the season's own matches, so five matches more move a grade in
every match of the season (local rows of a season: 187,866 grades of 332,576, in 10,393 matches of 10,393). All of them wait at once. The calculator prepared 64 every
fifteen seconds: forty minutes (10,398 matches), for eight seconds of work, during which the list took four times longer, and more than its limit of 8 s when the disk had to answer.

**The rule.** A pass of the calculator takes the pages of the queue one after the other for `DRAIN_SECONDS` (2 s), no longer a single one.

- **FP1.** A whole season waits: the pages follow each other until the queue is empty. The rows are the live ones, to the last digit.
- **FP2.** The time is over: the pass ends with the page it is on, and the next pass goes on. A page is a transaction of its own, so what is prepared stays so.
- **FP3.** A page with nothing prepared (another calculator holds the season, a lock, a time limit) ends the pass: the same page is not asked again and again.
- A match that is refused: its neighbours are prepared, it waits a minute, and the pass goes on to the next page (D4).
- The matches nobody queued (the round, D1 and D3): one page a pass, as before, and only when no correction waited in that pass (D2).
- The other calculations of the process start up to two seconds later while something waits. Nothing changes when nothing does.

## Not covered

- While the season is being prepared again (a minute or so), the list still reads the source tables, and its first read may still end at the limit.
- A run still moves nearly every grade of its season: as many rows are written as before, in less time.
