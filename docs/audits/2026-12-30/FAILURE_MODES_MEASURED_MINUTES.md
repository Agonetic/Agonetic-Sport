# Failure modes: the minutes a list's minimum is asked of

Written before the change (30 December 2026). Tests: `backend/api/test/players-support.test.mjs` (MM1 to MM8), `players-rollup.test.mjs` (MM9),
`tests/audit-player-support.test.mjs` (MM10).

A figure per 90 minutes, or per match, divides by the matches that gave it: a source does not follow them all. The minimum of play a visitor asks
for was compared with every minute played. On 30 December 2026 the players of 2026/2027 with 900 minutes or more, by touches per 90 minutes, opened
on one the source had followed for a single minute of his 1,470: six touches, 540 per 90 minutes. The second had 117.6.

**The rule.** The minimum is also asked of the minutes behind each figure the list is ordered or filtered by (`measuredFigures` in
`backend/api/src/routes/players.mjs`), in total as on average per match.

- A percentage and the season's grade are rates on every basis. The finishing gap is one per 90 minutes and per match, « Efficaces » and
  « Maladroits » included.
- A percentage has the minutes of the matches that give its two numbers, passes completed and attempted, duels won and lost. Its own leave out the
  matches without a pass or a duel: a player followed for all of his 904 minutes, with 149 duels, would leave at 900. One number without the other
  gives no percentage: he stays, as one it was never measured for.
- An appearance of less than 20 minutes is never graded. In total, each match without a grade counts for 20 minutes.
- Totals, goals and assists keep every minute played.
- A player the figure was never measured for stays, after the others: nothing false is shown of him.
- Without a minimum nothing changes, the average of one minute a match that the directory opens on included.

**Measured** on the 36,521 public profiles of 2026/2027, loaded in a throwaway base and read by the statement of `main` and by this one, per 90
minutes, 450 minutes or more (17,485 players):

| ordered by | players who leave | of the first hundred | first before (minutes measured) | first after |
| --- | --- | --- | --- | --- |
| touches | 359 | 7 | 540.00 (1) | 119.61 (456) |
| accurate passes | 360 | 6 | 127.00 (90) | 101.84 (456) |
| pass accuracy | 360 | 9 | 100 % (14) | the same (see below) |
| duels won, in % | 359 | 4 | 100 % (1,015) | the same (see below) |
| shots | 392 | 10 | 9.64 (28) | 7.58 (819) |
| expected goals | 1,000 | 17 | 1.57 (29) | 1.11 (1,118) |
| expected assists | 1,643 | 29 | 28.16 (1) | 0.62 (2,477) |
| finishing gap | 1,112 | 60 | +22.50 (4) | +1.10 (468) |
| season's grade (graded minutes estimated) | 1,369 | 16 | 83.7 (178) | 75.6 (1,558) |
| goals, assists | 0 | 0 | the same | the same |

With 900 minutes or more (11,245 players), pass accuracy opened on 100 % over one minute and opens on 95.8 % over 1,081. With 450, it still opens on two
players of Germany's 3. Liga, at 100 % on 2 and 7 passes in 745 and 643 minutes: the matches the source did not follow are stored there as zeros.
Pull request #982 empties them, and the two players leave.

The public profiles give the graded matches, not their minutes. On the exact ones of 50 clubs, 4 of 802 graded players leave at 450 minutes, all with
longer matches left without a grade, and none of 546 at 900. Asking the graded minutes alone took out 31 and 15.

The rule, worked out a second time outside SQL, gives the same count and the same first hundred values for 40 requests. `EXPLAIN` on six requests gives
the same plan before and after, no temporary block, and 103 to 148 ms before for 108 to 133 after.

A list with a date or a venue is read from the appearances. On a base of the season's size (252,000 appearances, 37,000 players), twelve of them keep
the plan and the memory of `main`, and none writes more temporary blocks: 778 to 4,260 before, 778 to 3,187 after.

- **MM1.** A player measured on fewer minutes than asked is ordered by the figure, per 90 minutes or per match, in either direction.
- **MM2.** A percentage escapes the rule because the page is on totals: it has no total. Or a match without a pass or a duel counts as one nobody
  measured, and a player followed everywhere leaves. Or his attempted passes, known alone, count as a measure of his percentage.
- **MM3.** A condition on a figure (« 50 touches or more ») is not the order: each one asks for its own minutes.
- **MM4.** « Efficaces » and « Maladroits » read the gap on the matches that know both goals and xG, fewer than those of either.
- **MM5.** The season's grade is of the matches of 20 minutes or more that were graded: a first place with 2 graded matches of 6. Or a player graded in
  all of those leaves for his short appearances.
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

## Left as they are

- Goals and assists per 90 minutes. Where a source follows no player, only the scorer of a match is known to have a number of goals, on purpose (a line
  not measured, `docs/calculs/01-sources-et-conventions/02-valeurs-absentes-et-fiabilite.md`): one goal in 937 minutes is shown as 7.5 per 90, over the
  twelve minutes of that match. The minimum would take scorers out for a denominator that is wrong; the denominator is what to correct.
- Duels won in % open on goalkeepers at 100 % on some twenty duels, all of their minutes measured. A minimum of duels is another rule.
- No minimum: the list per 90 minutes still opens on players of one minute. The minimum the page proposes first is the owner's to choose.
- The similar players' model (`backend/vega/embedding.py`) places whoever has played 450 minutes. On the public figures, 331 of the 13,971 placed are
  measured on fewer. A floor for each statistic takes 1,735 out, most of them well measured; asking for one statistic measured that long leaves half
  of the 331. The model reads 76 statistics, of which 17 are public: choose the rule on its own table.
- The five best grades of a club's report ask for 270 minutes played, or 30 % of the most used player's. The rule above changes 2 reports of 50, each
  for a player with longer matches left without a grade. Two open pull requests hold that file (#981, #982): to do after them.
