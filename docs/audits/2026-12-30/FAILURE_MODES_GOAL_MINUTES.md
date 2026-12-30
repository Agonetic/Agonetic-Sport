# Failure modes: the minute of a goal, as the press writes it

Written with the code (30 December 2026). Tests: `backend/tests/test_panna_goal_minutes_e2e.py` (GM), `backend/api/test/goal-minutes.test.mjs` (GA),
`backend/api/test/match-pages.test.mjs` (MK-D2), `tests/goal-minute-labels.test.mjs` (GL).

A goal at 16:27 is a goal of the 17th minute: the press writes it so, and so does PitchAPI. An Opta file gives 16 with its 27 seconds when the match was
timed, and 17 without a second when it was typed in. The base keeps the minute and not the second, so nothing in it says which. The site wrote 16: right on
the night of the match, one minute early once the Opta files replaced its detail.

**The rule.** A match whose rows have seconds counts the minutes gone by, and its minutes are read plus one. The nightly import, which has the file, writes
which matches do in `ops.elapsed_minutes` (`backend/vega/panna/clocks.py`), for the events and the shots apart. The views the read API reads add the minute
(migration 305). The rows of `core` keep the file's minute: the grades, the forecasts, the score at each minute and the minutes played are worked out as before.

**Measured** on the whole files of 30 December:

| | matches | minutes gone by | minutes being played |
| --- | --- | --- | --- |
| events | 259,779 | 113,930 | 145,849 |
| shots | 143,987 | 140,700 | 3,287 |

Against the press: 31 goals of 31, 9 cards of 9 and 2 changes of 2 needed the minute in matches with seconds; the four matches without seconds that were
looked up were right already. One Opta match in four of this season has none (Kazakhstan, Bulgaria, Armenia, Malta, the first rounds of cups, a part of the
friendlies): one more minute for every Opta match would have broken them.

## The import

- **GM1.** A view is left out, and one page writes two minutes for one goal. Each view of the read API that gives the minute of an event or a shot is read on
  one match; **GM13** reads the catalogue, so that a new view on these tables fails until it follows the rule.
- **GM2.** A match without seconds is moved. It is not.
- **GM3.** The two files of one match do not count alike (1,240 matches: typed events, timed shots). Each family has its own line.
- **GM4.** A match read from PitchAPI is moved. The row says it by itself as well: PitchAPI gives each event an added time, 0 included, and names its shots
  `s_…` where Opta numbers them.
- **GM5.** The rows come before the clock, and a goal is one minute early meanwhile. The clock is written first, and looked at again after the load.
- **GM6.** The import reads again only the matches of the last sixty days: the others would never be right. The clock is written for all of them, by comparing the
  rows of the base with the file. A second night writes nothing.
- **GM7, GM8.** A file changes its way of counting. A recent match has its new rows and their clock; an old one keeps the clock of the rows it has (`left` in the log).
- **GM9.** A file arrives without a second in it: it would say that all is typed in. It says nothing, and nothing moves.
- **GM10.** The kicks of a shoot-out belong to no minute of the match: 120 stays.
- **GM11.** The average minute of a club's first change mixes both sources: the 60th minute was 59 in one of them. Both count 60; a change made in the added time of
  the first half stays at 45, as before.
- **GM12.** Before the first import the table is empty: each view gives, row for row, what its former definition gives.
- **GM14.** One match is read by its key alone: one look-up in the index, no temporary file.
- **GM15.** The API reads the views, never the table; the calculator reads it only to know which kept page is due.
- **GM16.** The files are made elsewhere: a column of seconds with nothing in it comes as booleans, which stopped the load of the goals, or as NaN, which put
  every match at the minutes gone by. Only a figure other than 0 counts as a second.
- **GM17.** The clocks fail for another reason. What fails once, a lock or a connection refused, is done after the load, the same night. What fails twice leaves
  the rows to be loaded all the same, and the night says it (`clocks_error`, status `partial`). As after any failed step, the repairs that only follow a faultless
  night (clubs, fixtures, ties and players held twice) wait until it is mended. An error of the load stays one.
- **GM18, MK-D4.** The first night moves thousands of matches, and the calculator takes hours to make their kept pages again: a goal at 16 on the page, at 17 in
  the list beside it. The page of a match whose minutes moved is put at version -1: the read API reads the match live, and the calculator starts with the latest.
  Played on 12,000 pages: put aside in a second, the hundred latest made again in three minutes, the thousand latest in half an hour, all of them in seven hours.
  The one the calculator is reading at that instant does not come back: its answer is older than the row, which refuses it (MK-D3).
- **The order of the views** in the migration is the one the statements of the API name them in. Otherwise the live curve, which reads two of them, and the
  migration each waited for the other, and one of the two failed: three positions out of seven before, none out of 28 now (four statements).

Reading a file for this takes one to two seconds and 160 MB, a few rows at a time (whole, it took 450 MB of the task's 4 GB).

## The read API

- **GA1, GA3.** One match given by the two sources is told alike by its events, its shots and its live forecast; without its clock, each answer is what it was.
- **GA2.** A visitor's copy is said unchanged though the minute moved: the match has the same revision. `/events` is now tagged by its content, as `/territory` is;
  `/shots` and the live forecast follow the tables their views read (migration 182). A kept match page is due when its clock arrives (**MK-D2**, **GM18**). The answers
  of a player, a club or the home page have the day in their version: the first night only, one may stay as it was until midnight UTC. The shared caches keep
  the answer of an old match for an hour, and give it once more while they renew it.

## The site

It writes the API's minute, before the Deploy as after it. It adds one itself only where it has nothing but a position timed to the second.

- **GL1, GL2.** A goal whose scorer has no name wrote « 10′ · undefined » on the curve and « null » on the Board. The label holds without a name.
- **GL3, GL4.** Two places write a minute from the position's own clock (an attack step by step, the threat read aloud). They take the minute of the attack's shot,
  so that they follow the list beside them until the first import too; without one, 17′ at 16:27 and « 45+1 » at 45:30. The clock itself, 16:27, stays.
- **GL5.** A player's shots were labelled and sorted into quarters without added time. They follow the match page, and added time stays in its half's last quarter.

## Checked, and left as it is

- The added minute moves no event to the other half: read from the site's own API on 677 matches (10,637 events), none does, and one match tells the events of its 46th
  minute in another order.
- An own goal is found by its shot within a minute either way, so events and shots that count apart still meet.
- `core.*`, and all that is calculated from it, is the same before and after.
- **A match timed in part.** All its rows vote, and the clock is one for the match. In 12 matches since July 2021 (4 this season) the goals are timed and most
  cards and changes typed: 27 goals stay a minute early, as today. Letting the goals decide would right them, and put 9 goals and 124 cards and changes that are
  right today a minute late. Three matches have their changes at the break typed at 46, which become 47.
- **Two files, two minutes.** A goal is in the events and in the shots, and the two files do not always agree. Since July 2021, of the 205,000 goals given by both,
  2,234 are told at two minutes on the same page today and 736 will be: 1,560 come to one minute, 674 stay as they are (574 of them where neither file has a
  second), and 62 leave it, typed or judged at the minute the clock says for their shot. This season, 18 come to one minute and one leaves it (Benfica–Tondela, 70).
- In the first half of extra time, the added time of a timed match is written 106 rather than 105+1.
- A club's first changes read twice the pages they did, about 120: the added time is not in the index that answered for all of it (218). Two milliseconds in memory.

## After the Deploy

- Nothing moves until the next import (22:00 UTC). Its log then has two lines `clocks_settled`: about 113,900 matches with minutes gone by for the events and
  140,700 for the shots, less those the base does not have; `added` is large the first night, near zero the next ones. That night also compares the rows of
  every match once: four to nine seconds a file for 46,000 matches here, so less than a minute there.
- `/api/matches/m_2nz4Kg/events` gives 17, 82, 87; `m_4TD9XM` still 29. `pages` in the log is the number of kept pages put aside: they are read live until they are
  made again, the latest first.
- A match renumbered by the identity work has its clock at the next import.

**To undo it.** `TRUNCATE ops.elapsed_minutes`: each view gives what it gave, at once, and the kept pages follow in turn. The next import fills it again, so take
the two `settled_clocks` out of `sync.py` first. An older version of the service put back without emptying the table keeps the added minutes, and no longer notes
those of the new matches.
