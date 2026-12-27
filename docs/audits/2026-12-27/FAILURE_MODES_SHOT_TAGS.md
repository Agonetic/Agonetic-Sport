# Failure modes: the trajectories of the shots, read for the matches that changed

Written with the code (27 December 2026). Tests: `backend/tests/test_shot_trajectory_passes.py` (ST1 to ST7).

Each night, for each season due, `postshot_xgot.refresh` read all the season's Opta actions to keep its shots (one action in sixty): 39 s on average in
production (5 passes in 72 hours, 22 to 25 December), to write what had changed, often nothing.

**The rule.** A season is read whole when no whole pass is dated in the last 14 days (`ops.daily_steps`, one row a season and model version). Otherwise only
the matches changed since that whole pass, less a day, are read.

- **ST1.** No date yet, or another model version: the season is read whole, as before.
- **ST2.** A match changed: seen by the date of `core.matches` or by its version in `ops.resource_versions`. A merge of two matches writes only the second.
- **ST3.** A write begun before the whole pass and committed after it carries an earlier date: the day of overlap covers it.
- **ST4.** A write that dated nothing (by hand), or other coefficients or SQL under the same `MODEL_VERSION`: seen at the next whole pass, 14 days at most.
  A short pass does not move the date. One writer does not always date the match: `match_reports.apply_reports` gives a goal the half of its event, and dates
  the match only when an event changed too. The trajectories read a shot's `period` only to leave a shoot-out's kicks out.
- **ST5.** A shot that is gone: its row goes at each pass, for the whole season, as before.
- **ST6.** Other coefficients (a study): the season is read whole, and no date is left.
- **ST7.** An error: nothing is written, the date included.

To force a whole pass: delete the season's row `shot trajectories …` of `ops.daily_steps`.
