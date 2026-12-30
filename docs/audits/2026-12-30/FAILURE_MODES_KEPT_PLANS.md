# Failure modes: the plans a connection keeps for a match's statements

Written with the code (30 December 2026). Tests: `backend/api/test/kept-plans.test.mjs` (GP1 to GP7).

The view that describes a match (`api.match_detail_fixtures`) joins some twenty tables. PostgreSQL chose how to join them again at each request:
about 10 ms, for a read that takes 2. A match's page made live asks it for 8 of its 13 parts, so that half of the time the base spent on
that page went to planning. On the production base it was the heaviest statement of the week.

**The rule.** Four statements are named, and their connection keeps their plan, made at the first request for any value
(`PLANNER_SETTINGS.keptPlan`, `plan_cache_mode = force_generic_plan`): the match itself, its summary, its absences, its live forecast.

**Measured** on a synthetic base of 103,636 matches, PostgreSQL 18, one connection, `main` against this code:

| | before | after |
| --- | --- | --- |
| a page made live, median of 40 matches | 279 ms | 110 ms |
| one part of it, median of 72 reads | 26 ms | 9 ms |
| memory of the connection after them | 48.8 MB | 51.5 MB |

114 answers of 114 are the same, body and headers, apart from the part of a tag that changes at every release. A page the worker keeps ready
(`agg.match_pages`) was already one statement: it gains nothing.

- **GP1.** Two texts under one name, or a plan kept for a statement that did not ask for it. The name is the text's own digest, and the setting
  lasts one transaction. The other statements are sent as before.
- **GP2.** A migration gives a view a column while a connection holds a plan of `SELECT f.*`: PostgreSQL refuses that plan until the connection
  closes (0A000), at each request, on every open copy of the function. The connection is dropped, and the request is answered by the same
  statement sent without its plan. Tried with the message PostgreSQL sends, then on PostgreSQL itself (GP6).
- **GP3.** That second attempt hides another refusal: only this one, by its code and its message, is asked again.
- **GP4.** The plan is made again for each value and nothing says so but the time. `pg_prepared_statements` counts them: three reads, no plan of
  their own.
- **GP5.** A kept statement is refused or stopped by its time limit inside its transaction: its connection serves the next ones, with its plan.
- **GP6.** A view made again with the same columns, dropped, or put back: the next read gives its new rows. PostgreSQL plans a kept statement again
  when the definition or the statistics of what it reads have changed (its documentation, `PREPARE`).
- **GP7.** The kept plan reads other rows, or a fifth statement is kept without a thought for memory. Every match of the test base is read
  both ways, and the statements kept are counted. In memory a plan is 1.4 to 4.6 MB; the function opens 32 connections at most.

## Not tried

- On the production base itself: reading its plans needs a login this work did not have. What to look at after the Deploy: `server-timing` of
  `/api/matches/{id}/page` for a match whose page is not kept (no `x-vega-home`): 320 to 450 ms on 30 December, for 30 statements.
  If it does not fall, or a match's read takes longer than before, remove `KEPT_PLAN` from that statement: nothing else depends on it.

## Left as they are

- The other statements of a match, three to ten milliseconds each: a plan of theirs costs as much memory as it saves little time.
- The match read once for the whole page instead of 8 times: 12 ms more, for a page to pass between its parts.
- `FAILURE_MODES_CALENDAR_PLANS.md` (25 December) set kept plans aside for the calendar, whose statement changes with its filters. It still holds.
