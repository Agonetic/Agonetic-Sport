# What a finished match is still missing (the user, 28 Dec 2026)

Written before the tests. « maybe we should have a list of things that for each game we should get and if at the first
retreival some are not availble then we store for each game wahts missing and then automatically it retry for the ddata 2h
later and then 10h later and then he just stop and store those games or player or whatever data mssing into tbales ».

## 1. What was measured (28 Dec 2026)

On the public API, 904 of the season's 8,030 finished PitchAPI matches had none of the source's analytics (`advanced`,
`advanced_players`, `network`, `heatmaps`), 840 of them since 20 November. In 11 big leagues and European cups, 127 of 144
matches had them from 8 to 14 December, 2 of 110 from 17 to 28 December. The other families were there.

The same day PitchAPI had the team analytics of all the 169 matches asked, and the three other families of the 15 asked.

How long the source takes: Marítimo – Braga ended at 19:50 UTC that day. All four families answered `ANALYTICS_UNAVAILABLE`
37 minutes later and had their data 47 minutes later. One match only.

## 2. Why

1. `jobs.after_finished` asks for every family as soon as the result is final, about 20 seconds after `match.finished`.
2. The source then answers 404 `ANALYTICS_UNAVAILABLE`, written as `unavailable`.
3. Nothing asks again: a day later the details are read once more only if the summary changed (`after_summary`), and the
   backfill, off since 29 Nov, takes `unavailable` for an answer.

Not proven: why the first request found them ready on most matches until 15 December and on nearly none since the 16th. The
collection's code did not change in between. The source documents no delay and sends no event when they are ready.

## 3. The rule

- **The list**: the detail families of `jobs.EXPECTED_FAMILIES`, all but the head-to-head (two clubs may never have met).
- **The table**: `ops.missing_match_data`, one row per match and family a finished match lacks, with the reason
  (`unavailable`: the source says so; `empty`: an answer without a row; `error`: the request failed), the number of
  requests and the time of the next one. The data arrives: the row goes.
- **The requests**: at the final whistle, 2 hours later, then 10 hours after that one (`jobs.ASK_AGAIN`). Then no more: the
  row stays, `next_request_at` empty. `planner._missing` queues them, lowest priority of the details lane, 400 a round at
  most, none while 50 detail jobs are due.
- **A match read more than two days after its kick-off** is written down and not asked again: what the source lacks by then
  it does not have.
- **What was lost before the rule** (migration 286): the families answered `unavailable` within a day of the kick-off, in the
  last six months, are due once at the Deploy. Those asked later are written down only.
- **What was asked late** (migration 288): that Deploy filled 844 of the 904 matches. Asked by hand on 29 Dec, the source had
  7 of the 60 others (3. Liga, 7 and 8 November) and refused 53. The four analytics of those written down only are due once too.

A player's profile keeps its own rule: refused, it is asked again after 30 days and stays in `ops.reference_state`.

## 4. Failure modes and expected outcomes

- **D1 Not ready at the whistle, ready two hours later**: collected then, its row gone, never asked again.
- **D2 Never ready**: three requests in all (0, 2 and 12 hours), then the row stays with no next request.
- **D3 An answer without a row**: missing, as a refusal.
- **D4 The head-to-head, a match not finished**: never written down.
- **D5 A request that fails**: written down as `error`; its job keeps its own retries. A family whose rows are there is not missing.
- **D6 A match read long after its kick-off**: written down, not asked again.
- **D7 Hundreds of matches at once**: 400 requests a round, the most recent match first; nothing while 50 detail jobs are due.
- **D8 A family Opta owns meanwhile**: its row goes. A match without a PitchAPI key, or no longer finished: not asked.
- **D9 A job already there for it**, waiting or failed: not asked twice.
- **D10 The catch-up**: early refusals due at once, late ones written down, nothing for a match older than six months or an archive.
- **D11 The rule runs every minute**: with nothing due, under 20 ms with 50,000 rows written down.
- **D12 Asked late, there since**: due once with 288. Refused again, the row stays, not asked again; the other families do not move.
- **D13 What the match page says**: for 16 hours after the kick-off, a plan that opens the topics reads that the figures are on their
  way. After that, any visitor of the match's analyses reads that some advanced data is not available. Never on a failed read.

## 5. Tests

`backend/tests/test_missing_data.py` (`VEGA_V2_WORKER_TEST_DSN`): D1 to D12, the worker, its planner and its base for real,
the source played by `test_worker.FakeApi`.

`tests/match-analyses-late.test.mjs`: D13.
