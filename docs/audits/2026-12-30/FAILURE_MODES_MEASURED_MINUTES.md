# Failure modes: the minutes a list's minimum is asked of

Written before the change (30 December 2026). Tests: `backend/api/test/players-support.test.mjs` (MM1 to MM8, MM13), `players-rollup.test.mjs` (MM9),
`tests/audit-player-support.test.mjs` (MM10).

A figure per 90 minutes, or per match, divides by the matches that gave it: a source does not follow them all. The minimum of play a visitor asks
for was compared with every minute played. On 30 December 2026 the players of 2026/2027 with 900 minutes or more, by touches per 90 minutes, opened
on one the source had followed for a single minute of his 1,470: six touches, 540 per 90 minutes. The second had 117.6.

**The rule.** The minimum in total is asked of every minute played, and half of it of the minutes behind each figure the list is ordered or filtered
by (`measuredFigures` in `backend/api/src/routes/players.mjs`): 900 minutes ask for 450 with that figure. An average per match is asked of both in full.

- A percentage and the season's grade are rates on every basis. The finishing gap is one per 90 minutes and per match, « Efficaces » and
  « Maladroits » included.
- A percentage has the minutes of the matches that give its two numbers, passes completed and attempted, duels won and lost. Its own leave out the
  matches without a pass or a duel: a player followed for all of his 904 minutes, with 149 duels, would leave at 900. One number without the other
  gives no percentage: he stays, as one it was never measured for.
- The season's grade has the minutes of the matches graded. An appearance of less than 20 minutes never is: half leaves room for them.
- Totals, goals and assists keep every minute played.
- A player the figure was never measured for stays, after the others: nothing false is shown of him.
- Without a minimum nothing changes, the average of one minute a match that the directory opens on included.

**Why half.** The whole minimum empties the lists of a competition the source follows for part of the season. In Germany's 3. Liga it had followed 7
matchdays of 18, 630 minutes at most: of the 190 players with 900 minutes or more by expected goals, one was left, without a figure, and none of the
forwards. Half keeps 119, 16 of them forwards of 31. Over ten figures, the lists of one competition where 20 players or more have the figure, and how many
of them lose more than half of these players:

| minimum | lists | asked in full | half | a third |
| --- | --- | --- | --- | --- |
| 270 minutes | 690 | 12 | 5 (Scottish League Cup) | 0 |
| 450 minutes | 615 | 4 | 0 | 0 |
| 900 minutes | 511 | 11 | 0 | 0 |

Saves are not among the ten: outfield players are given a zero in a few matches, and leave that list. A third of the smallest minimum the page offers, 270
minutes, is one match: touches open on 139 over 90 minutes. Half is 135, more than a match with its extra time. The site already asks this of a signing's
chance: 900 minutes, 450 of them with statistics (`backend/vega/signing.py`).

**Measured** on the 36,521 public profiles of 2026/2027, loaded in a throwaway base and read by the statement of `main` and by this one, per 90
minutes: who leaves with 450 minutes or more (of 17,485 players) and with 900 or more (of 11,245), and the head of the list with 450:

| ordered by | leave, 450 | leave, 900 | of the first hundred | first before (minutes measured) | first after |
| --- | --- | --- | --- | --- | --- |
| touches | 88 | 34 | 4 | 540.00 (1) | 119.61 (456) |
| accurate passes | 88 | 34 | 4 | 127.00 (90) | 101.84 (456) |
| pass accuracy | 88 | 34 | 8 | 100 % (14) | the same (see below) |
| duels won, in % | 88 | 34 | 2 | 100 % (1,015) | the same (see below) |
| shots | 122 | 34 | 4 | 9.64 (28) | 7.58 (819) |
| expected goals | 250 | 190 | 9 | 1.57 (29) | 1.37 (407) |
| expected assists | 743 | 749 | 19 | 28.16 (1) | 0.62 (2,477) |
| finishing gap | 293 | 178 | 41 | +22.50 (4) | +1.10 (468) |
| saves (12 and 2 of them goalkeepers) | 1,964 | 1,815 | 5 | 7.50 (180) | 7.28 (618) |
| season's grade (graded minutes estimated) | 403 | 168 | 13 | 83.7 (178) | 75.6 (1,558) |
| goals, assists | 0 | 0 | 0 | the same | the same |

With 900 minutes or more, pass accuracy opened on 100 % over one minute and opens on 95.8 % over 1,081. With 450, it still opens on two players of
Germany's 3. Liga, at 100 % on 2 and 7 passes in 745 and 643 minutes: the matches the source did not follow are stored there as zeros. Pull request #982
empties them, and the two players leave. The other figures of that league then lose as many players as its expected goals: 61 of 313 with 450 minutes, 71
of 190 with 900.

The public profiles give the graded matches, not their minutes. On the exact ones of 50 clubs, none of the graded players leaves, of 932 with 270 minutes,
802 with 450 and 546 with 900.

The rule, worked out a second time outside SQL, gives the same count and the same first hundred values for 56 requests, and the same count for 10 more on
each of 98 competitions. `EXPLAIN` on six requests gives the same plan before and after, no temporary block, and 103 to 210 ms before for 106 to 223 after.

A list with a date or a venue is read from the appearances. On a base of the season's size (252,000 appearances, 37,000 players), twelve of them keep
the plan and the memory of `main`, and none writes more temporary blocks: 778 to 4,260 before and after.

- **MM1.** A player measured on less than half of the minutes asked is ordered by the figure, per 90 minutes or per match, in either direction.
- **MM2.** A percentage escapes the rule because the page is on totals: it has no total. Or a match without a pass or a duel counts as one nobody
  measured, and a player followed everywhere leaves. Or his attempted passes, known alone, count as a measure of his percentage.
- **MM3.** A condition on a figure (« 50 touches or more ») is not the order: each one asks for its own minutes.
- **MM4.** « Efficaces » and « Maladroits » read the gap on the matches that know both goals and xG, fewer than those of either.
- **MM5.** The season's grade is of the matches of 20 minutes or more that were graded: a first place with 2 graded matches of 6. Or a player graded in
  all of those leaves for his short appearances. Or a match nobody graded counts as a short one, and 2 graded matches of 23 are enough.
- **MM6.** A total, a list by goals or assists, or by name, loses a player: they are compared with the same list before.
- **MM7.** The average per match asks for 60 minutes: two matches of 90 without a figure and one minute measured make 60.3. An average of 89.5
  is not 90, and a minimum of 89.5 keeps its decimals on every path.
- **MM8.** A text, a club, a position or the whole selection takes another path in the statement, and the count of the list stays the old one.
- **MM9.** The statement on the season's rows, the one on the appearances and the one of a match stop answering alike.
- **MM10.** The one list the page cuts itself, a fantasy squad, keeps the old rule. It has no graded minutes to compare for the season's grade.
- **MM11.** The planner takes the added condition for one more filter, expects a third of the players and changes its plan. The figure's minutes go
  in the comparison that was there (`least`): the plan and the pages read are the same. Or a list with a date sums the two numbers of a percentage
  for their minutes, and writes twice as many temporary blocks (2,034 for 1,053): the count and the minutes read with the percentage take in the
  matches where he tried nothing, and nothing is added.
- **MM12.** A copy kept by a browser is said unchanged after the Deploy: the list's shape has a new number (K3). A selection of profiles
  keeps its own: the site reads them by name and on totals, which nothing here changes. A list that names its generation has none.
- **MM13.** A source follows a competition for part of the season. Nobody has the minimum in measured minutes, and the page says that no player matches.

## Left as they are

- Goals and assists per 90 minutes. Where a source follows no player, only the scorer of a match is known to have a number of goals, on purpose (a line
  not measured, `docs/calculs/01-sources-et-conventions/02-valeurs-absentes-et-fiabilite.md`): one goal in 937 minutes is shown as 7.5 per 90, over the
  twelve minutes of that match. The minimum would take scorers out for a denominator that is wrong; the denominator is what to correct.
- Duels won in % open on goalkeepers at 100 % on some twenty duels, all of their minutes measured. A minimum of duels is another rule.
- No minimum: the list per 90 minutes still opens on players of one minute. The minimum the page proposes first is the owner's to choose.
- The similar players' model (`backend/vega/embedding.py`) places whoever has played 450 minutes. On the public figures, 331 of the 13,971 placed are
  measured on fewer, 103 of them on fewer than 270. Half of the 450 minutes for each statistic takes 866 out, most of them well measured; asking for one
  statistic measured for 450 leaves half of the 331. The model reads 76 statistics, of which 17 are public: choose the rule on its own table.
- The five best grades of a club's report ask for 270 minutes played, or 30 % of the most used player's, and nothing of the graded minutes. The rule above
  changes none of the reports of 50 clubs the source follows well. Two open pull requests hold that file (#981, #982): to do after them.
