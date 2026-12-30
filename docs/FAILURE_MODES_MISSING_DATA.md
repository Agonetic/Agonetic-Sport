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

## 5. A sheet of zeros is a missing sheet (30 Dec 2026)

### 5.1 What was measured (public API, 30 Dec 2026)

Since 9 October 2026 the German 3. Liga's matches had 0 shots, 0 passes and 0 % of the ball for both teams, on a sheet marked
reliable: 110 of its 180 finished matches, with 340 goals. The last measured one is of 25 September. Of the 103,707 finished
matches since 2021/2022 (22,318 have neither shots nor possession), 118 sheets are like that: those 110, four of Ecuador's
Serie A and four of Brazil's Serie B. A single side without a shot happens too, 5 to 11 times a season (a 0–9, 0 shots to 28,
20 % of the ball): that zero is true.

The zeros are the source's. A zero is written only when the answer says `0`, never for a missing field. From 20 November these
sheets hold the pressing figures at zero too, which we read since 12 November only. The source's own page of the league counts
22,727 shots in 940 matches; we had 22,641 without these 110. Its documentation says that a figure it lacks is left out.

What is true in such a sheet: the cards, zeros included. They are the match events': the red ones in 118 sheets of 118, the yellow
ones in 104 (in the 14 others, two yellows are missing beside a red: a player sent off for his second one). On the players' side,
the minutes, the goals and the assists. Nobody touched the ball in any of the players' rows. Three of the 118 also give expected
goals, but their list of shots stops during the match (after 7 minutes in a 1–1): a part, not the match's.

Two more sheets have 0–0 of possession beside shots. Hradec Králové – Teplice (20 September) has real ones, with every percentage
at 0 and both halves empty. OFK Beograd – Napredak (9 February 2025) was not followed: its « 0–2 shots » are the two goals, and
stay, as only what is at zero for both teams goes.

What cannot be seen from outside: what the source answers today for each match, and why its feed lost the league.

### 5.2 The rule

- **A period without a shot and without possession for both teams was not followed.** The cards, which come from the match's
  events, stay as they are. Everything else is blank.
- **A possession of 0–0 beside shots**: one of the two teams had the ball, so the sheet has false zeros. What it gives at zero for
  both teams is blank, the rest stays.
- **A side whose players never touched the ball was not followed.** Their minutes, goals, assists and own goals stay as they are.
  Everything else is blank.
- **A zero on one side only is a zero.** So is a player's without a touch, in a side that was followed.
- The rule reads PitchAPI's answer alone (`normalize.py`), for every league and season. open-matchday gives no possession, so the
  rule would not see its zeros: none of its matches has 0–0 shots today.
- **An answer nobody was followed in is missing** (`empty`): written down, asked again 2 hours then 10 hours later. It never
  replaces figures the match has.
- **What was stored before** (migration 307): the same figures become blanks, the clubs and players are computed again, and each of
  these matches is asked once more.

### 5.3 Failure modes and expected outcomes

- **D14 The whole sheet at zero**: blanks, the cards kept. The club's averages and ranks stand on its other matches, on its page, in
  comparisons and in its report. The league's page asks more: D33.
- **D15 A true zero** (one side without a shot, a player who came on for a minute): unchanged.
- **D16 Expected goals beside the zeros**: blank too, a part of the match is not its total. Nor are its big chances and its xG by kind,
  which the clubs' calculation reads in the list of shots when the sheet lacks them: not for a sheet without shots nor xG.
- **D17 A possession of 0–0 beside real shots, halves at zero in a match that was followed, one side's players at zero**: only
  those are blanks.
- **D18 A sheet that says nothing of shots nor possession** (cards alone): unchanged.
- **D19 The source sends zeros at the whistle, the figures two hours later**: asked again, written, no longer missing.
- **D20 Zeros after real figures** (a later read): refused, the figures stay. As after any refused answer, the family is asked again
  once a day (`planner._revive_failed`). One side's zeros alone (never seen after figures) are not refused: they become blanks.
- **D21 The matches stored before**: healed by the Deploy, without waiting for the source. The German season collected again from
  nothing gives the same rows as the migration. It reads the players of these matches only: a side's players at zero beside a real
  team sheet (none in 198 matches) wait for their next reading.
- **D22 Any other match**: the migration touches none of its rows. Run twice, it changes nothing more.
- **D23 What the match page says**: that the team statistics are unavailable, above the cards that are left. Never a zero, no
  « inconsistent » warning.
- **D24 A club's style**: an unknown rank is neither high nor low, so it gives no label. Real last places keep theirs.
- **D25 A club's list of matches**: « xG not published » for such a match, never « xG — – — » over empty bars. The image to share gives it
  « — », and says that they are unavailable when none of the last ten matches has any. The cards still count in the club's averages.
- **D26 The report to share**: a player's shots, passes or duels are divided by the minutes of the matches that were followed; his
  goals and assists by all of them. A match nobody followed reads « — », and so does a figure his league never gives: 3. Liga has no
  shots on target by player, so its scorer of six goals reads « 16 (—) », not « 16 (0) ». His figures and a club's expected goals
  say how many matches they cover when some have none. A match left with its cards says that its statistics are unavailable.
  The image of a player's page gives both counts, « 1,3 xG (7 m.) · 18 m. »: under the goals, « 7 m. » alone would read as theirs.
- **D27 During the match**: the same rule on the live answer, so its page says that the statistics did not come. Whether the source
  sends zeros there too could not be seen: the league plays again on 15 January 2027.
- **D28 A player's percentiles**: he is ranked on a figure only when it covers all of his matches
  ([docs/calculs/05-joueurs/02](calculs/05-joueurs/02-centiles-et-cohortes.md)), so one sheet nobody followed takes his season's
  percentiles away, goals and assists excepted. That is 313 players of 3. Liga, whose percentiles were wrong: for the 136 with 450
  followed minutes, half were 16 points or more away on touches. It is also 116 others, 78 in Ecuador and 38 in Brazil's Serie B,
  for one such match (74 of them) or two (42), and theirs were nearly right: nine in ten within 9 points. Ranking a player on his
  followed matches alone would give them back, and change every league's percentiles: not done here.
- **D29 The style of two clubs before their match**: « 7 matches », not « established · 18 »: the cards, known everywhere, do not say on
  how many matches a style was measured.
- **D30 A radar**: an axis nobody knows has no point. At the centre it would read as the worst.
- **D31 A goalkeeper's clean sheets**: out of the matches that say how many he conceded, « 2 / 2 » and not « 2 / 5 ».
- **D32 A player's performance in such a match**: the line that names the missing figures, even when there is no other.
- **D33 The league's page**: a club has an axis (possession, shots…) only when every match of its standings row has the figure
  (`league-axes.js`), so one sheet nobody followed takes it away: the 20 clubs of 3. Liga, 6 of Brazil's 20, 5 of Ecuador's 16.
  Its expected goals and points ask the same (`league-outlook.js`): Independiente del Valle, Universidad Católica and Náutico lose
  theirs, each for one match whose list of shots stopped on the way.
  It is already so elsewhere: 16 of Portugal's 18 clubs have no possession there. The averages and ranks of its chart are then
  those of the clubs left. Reading the followed matches alone there is the same decision as D28's: not taken here.
- **D34 The Team of the Round and the players' grades**: a side nobody followed has not been graded since 23 December
  ([docs/calculs/09-audit-2026-11/FAILURE_MODES.md](calculs/09-audit-2026-11/FAILURE_MODES.md), §93), and its blanks are read as
  its zeros were. The German matchdays 8 to 18 closed before that, on grades that knew the goals alone: the lowest of each team is
  20 to 29, against 71 on matchday 7. A closed round is never rewritten (`rounds.py`): they stay, another decision to take.
- **D35 Penalties taken off goals that do not hold them** (« S'il signe là », [S15](FAILURE_MODES_SIGNING.md)): the goals of the
  followed matches less the penalties of all of them. Ten scorers of 3. Liga would have lost goals. Both come from the followed ones.
  Seventeen of its players leave that page, under 450 followed minutes in twelve months, and it says that these are needed.
- **D36 A list of shots that stopped on the way** (three of the eight other matches), in a player's Scouting tab: his own count is
  blank and no longer contradicts it. Without that count, a list whose goals do not make the final score is not his match.

## 6. Tests

`backend/tests/test_missing_data.py` (`VEGA_V2_WORKER_TEST_DSN`): D1 to D12, the worker, its planner and its base for real,
the source played by `test_worker.FakeApi`.

`tests/match-analyses-late.test.mjs`: D13.

`backend/tests/test_normalize.py`: D14 to D18, on a real match emptied the way the source does it. `backend/tests/test_missing_data.py`:
D19 to D22. `backend/tests/test_live_pitchapi_e2e.py`: D27.

`backend/tests/test_audit_club_aggregates.py`: D16, the clubs' calculation. `backend/api/test/match-preview.test.mjs`: D29.

`tests/match-final-page.test.mjs`: D23. `tests/club-page.test.mjs`: D24 and D25. `tests/report-data.test.mjs`: D25's image and D26.
`tests/lot1c-ssr-seo.test.mjs`: D26's player image. `tests/radar-axis-tap.test.mjs`: D30. `tests/player-recent.test.mjs`: D31. `tests/player-match-sections.test.mjs`: D32.
`backend/tests/test_signing.py`: D35. `tests/player-scouting.test.mjs`: D36.
