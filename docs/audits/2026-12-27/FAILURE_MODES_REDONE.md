# Failure modes: the line-ups of a match to come, calculated for nothing

Written with the code (27 December 2026). Tests: `backend/tests/test_final_whistle.py` (`BeforeTheMatchTest`). It completes
[`FAILURE_MODES_WORKER_REWRITES.md`](../../FAILURE_MODES_WORKER_REWRITES.md), whose section 6 (the final whistle, WR-25 to 34) holds.

The line-ups of a match are read up to nine times before its kick-off (`planner._lineups`). Each answer that differed from the one before queued the two
clubs and some 40 players. The calculator then read their season again, the edition's players' list and histogram, and its five cohorts, and moved the
versions of the edition, the clubs and the players once more. No figure counts a match before it ends: nothing it wrote was different.

**The rule.** The line-ups queue the calculator only when their match is `finished` or `awarded` (`store.COUNTED_STATUSES`), the rule `save_matches` already
has for a match's cells. The collector still moves the versions of the match, its edition, its clubs and its players: the pages show the line-ups as soon as before.

| ID | Failure mode | Expected |
|---|---|---|
| **WR-35a** | A line-up read before the match is missing from the season once it has ended. | The final whistle queues the two clubs and every player of the line-ups held at that moment (`store.PLAYED`), whatever was queued before. |
| **WR-35b** | The line-ups change after the final whistle. | Queued, as before. |
| **WR-35c** | A result is taken back, the line-ups change, the result is given again. | Taking a result back, and giving it again, take the edition whole (WR-26). |
| **WR-35d** | The final whistle is written while line-ups are being saved. | Both hold the row of the match, so one waits for the other: line-ups saved first are counted by the whistle, line-ups saved after it are queued. |
| **WR-35e** | An aggregate starts to count matches that have not ended. | Its statuses must join `COUNTED_STATUSES`; the comment there names who counts today. |
| **WR-35f** | The pages no longer learn of a line-up. | The versions of the match, the edition, the clubs and the home page move at each new line-up. |
| **WR-35g** | The rates given by the line-ups (`agg.match_lineup_forecasts`) are written after the line-ups, without a version. The club's page kept the old ones until the calculator, a pass later, happened to move its edition's version; no such pass comes now. | The club's validators read these rates themselves (`actors.mjs`, `clubForecasts`), as they do the forecast (GH139): `versioned-reads.test.mjs`. |

Statistics, shots and events saved before the end of a match still queue the calculator, as before.

120 random lives of four matches (24 steps each: line-ups, statuses, results, statistics, passes of the calculator) were followed: each time, a whole pass at
the end found nothing to change. The suite follows six (`VEGA_LIVES` sets the number).

After a rollback, the former worker queues them again: nothing to repair.
