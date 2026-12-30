# Failure modes: goals and assists per 90 minutes

Written with the change (30 December 2026). Tests: `backend/api/test/players-goal-rates.test.mjs` (the list), `tests/goals-per-90.test.mjs` (the
site), `backend/tests/test_embedding.py` (the similar players).

In a match the source does not follow, it names the scorers and the passers and gives nobody else any number. Read on the public API that day: these
matches have all of their goals (171 of 173 in 2026/2027, 104 of 104 in 2025/2026, all but 2 at most of the 220 read in each season since
2021/2022), and as many assists a goal as the matches it follows (0.68 and 0.69 in the last two seasons, for 0.70; some older cups have none, see the
end). The empty number of the others is a match without a goal, but the rates divided by the matches that carry a number: one goal in 937 minutes was
shown as 7.50 per 90 minutes, over the twelve minutes of the match he scored in, and led the season's list of the players with 900 minutes or more.
His report to share, which divides by all of his minutes, said 0.10.

**The rule** (`dashboard/shared/named-figures.js`). Goals and assists, per 90 minutes and per match, are over every minute and every match he has
played. Every other figure keeps the matches that gave it: an xG left empty is not a zero.

- A player with no number of goals at all keeps « — » and comes last: 205 of those with 450 minutes or more in 2026/2027. Nothing says that a
  source which never gave him a number would have named him.
- The totals, the matches that gave the number and their minutes are what they were. They decide a percentile or a rank, « 12 matchs renseignés
  sur 15 », and the minutes per goal or assist, which wait for both numbers in every match (audit of 17 November 2026, N8 and N9).
- Not done: writing the zeros in the base, as `agg.match_zeros` does for the followed matches. It would also give a rank back to the players who have
  such a match, 19 % of those with 450 minutes or more, and it needs a migration and every season computed again.

**Measured** on the 36,521 public profiles of 2026/2027, loaded in a throwaway base and read by the statement of `main` and by this one. How many of
the first hundred leave, and the head of the list:

| ordered by | minimum | leave the first hundred | first before | first after |
| --- | --- | --- | --- | --- |
| goals per 90 | 270 | 83 | 22.50 (1 in 591 minutes) | 2.04 (12 in 529) |
| goals per 90 | 450 | 68 | 22.50 (1 in 591 minutes) | 2.04 (12 in 529) |
| goals per 90 | 900 | 56 | 7.50 (1 in 937 minutes) | 1.52 (30 in 1,774) |
| goals per match | 900 | 54 | 2.00 (2 in 13 matches) | 1.22 (22 in 18) |
| assists per 90 | 270 | 91 | 11.25 (1 in 671 minutes) | 1.88 (7 in 335) |
| assists per 90 | 450 | 98 | 11.25 (1 in 671 minutes) | 0.91 (8 in 793) |
| assists per 90 | 900 | 50 | 3.38 (3 in 988 minutes) | 0.84 (28 in 2,987) |
| assists per match | 900 | 46 | 3.00 (3 in 16 matches) | 0.78 (28 in 36) |

Nobody enters or leaves a list for its minimum. Of the 17,485 players with 450 minutes or more, 931 had a rate of goals more than 10 % too high, 182
of them more than twice their own; 908 and 177 for the assists. The five seasons before are alike: 38 to 97 of the first hundred leave the lists per
90 minutes, with 450 or with 900 minutes.

The rule, worked out a second time outside SQL, gives the same count and the same first hundred values for 20 requests, and the same count for 2
with a condition. Fifteen lists by another figure and six totals answer as `main` does, to the last digit. `EXPLAIN` on five requests gives the same
plan before and after, no temporary block, and 86 to 109 ms before for 88 to 122 after. Over the whole of 2025/2026 and of 2026/2027, 96,000 figures
of the lists are those a player's page works out.

- **GP1.** A goal is divided by the minutes, or the matches, that carry a number: 7.50 per 90 minutes and 1 a match, for 0.10 and 0.07.
- **GP2.** A player followed everywhere changes, or one the source never named is given a zero.
- **GP3.** Another figure takes all the minutes: his 0.20 xG over one followed match becomes 0.10.
- **GP4.** A condition (« 0.5 goal or more »), a ranking (« Buteurs », « Passeurs ») or the order reads another figure than the one shown.
- **GP5.** A total changes, or the list ordered by it.
- **GP6.** One match of fifteen with a number is enough for a rank. In the Ukrainian league and the two Scottish cups, most of those who have not scored
  have no number at all: the scorers would be ranked among themselves, up to 43 points off with 450 minutes or more.
- **GP7.** The page, its « Fiabilité », the duel, the comparison of two contexts or the panel of an award says another figure than the list. The
  contexts name the minutes they divide by: « 0,50 » beside « 1/3 · 10 min » is an error for whoever counts again, « — » beside « 0/3 · 180 min »
  another. A goal in a match of unknown minutes makes his other matches matches without a goal.
- **GP8.** The model of the similar players keeps the old rate. On the 15 public figures of 13,044 outfield players, 176 are moved by 0.1 per 90
  minutes or more, and keep 4 of their 10 neighbours (9.4 for the others); the model has more of them (76 on 12 November 2026), so less is
  moved. The version stays: the season under way is calculated every night, and a new one would have 2025/2026 calculated again for this alone. That
  season keeps its old neighbours until something else has it calculated.
- **GP9.** One match, asked by its id, is divided by the season's minutes.
- **GP10.** The statement reads more rows than the same list by touches, or writes to the disk.
- **GP11.** A copy kept by a browser is said unchanged after the Deploy, with the old order: the list's shape has a new number. A link that names its
  publication (`?v=`) keeps its copy until the next publication, as at every new shape.
- **GP12.** Impossible minutes. Three matches of the Austrian Cup of 25 July 2025 give their starters from 8,307 to 23,707 minutes each: over all of
  them, 7 goals in 27 matches fall from 0.46 to 0.03 per 90 minutes. A season of more than 120 minutes a match on average keeps the matches that gave
  the number, as on `main`: 36 players, all in 2025/2026. Their minutes stay as wrong on the site as they were.

## Left as they are

- In 2021/2022 and 2022/2023 the source lists nobody but the scorers in part of the Hungarian and Israeli leagues. The minutes of a forward are then
  those of the matches he scored in, and no division mends them: 26 goals in 1,472 minutes lead 2022/2023.
- Some competitions have goals without their passers: the Turkish, Portuguese, Swiss, Austrian, Belgian and Danish cups and part of the Conference
  League until 2024/2025, the Swiss, Austrian, Greek and Romanian cups and part of the Danish one in 2025/2026, none in 2026/2027. The totals of
  assists already lack them; the rates now divide by those minutes too, and are a little low there (0.28 for 0.34 in one player's 2024/2025). Counted
  over the six seasons on the public figures of each competition, with 450 minutes or more: 1,705 rates of assists were off by more than 0.05, 101 at
  most still are; 2 to 32 of the first hundred were the right ones, 94 to 100 now are.
- The gap between goals and xG keeps the matches that know both, so a line of the list does not always add up: 1.21 goals, 0.94 xG and +0.37. Of the
  16,476 players of 2026/2027 with the three figures and 450 minutes or more, 1,598 were already 0.05 or more apart, 1,630 are.
