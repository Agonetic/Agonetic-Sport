# Failure modes: goals and assists per 90 minutes

Written with the change (30 December 2026). Tests: `backend/api/test/players-goal-rates.test.mjs` (the list), `tests/goals-per-90.test.mjs` (the
site), `backend/tests/test_embedding.py` (the similar players), `backend/api/test/players-support.test.mjs` (K3).

In a match the source does not follow, it names the scorers and the passers and gives nobody else any number. Read on the public API that day: these
matches have all of their goals (171 of 173 in 2026/2027, 104 of 104 in 2025/2026, all but 2 at most of the 220 read in each season since
2021/2022), and as many assists a goal as the matches it follows (0.68 and 0.69 in the last two seasons, for 0.70). The empty number of the others is
a match without a goal, but the rates divided by the matches that carry a number: one goal in 937 minutes was shown as 7.50 per 90 minutes, over the
twelve minutes of the match he scored in, and led the season's list of the players with 900 minutes or more. His report to share, which divides by all
of his minutes, said 0.10.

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
of them more than twice their own; 908 and 177 for the assists. The five seasons before are alike: 38 to 97 of the first hundred leave, with 450 or
with 900 minutes.

The rule, worked out a second time outside SQL, gives the same count and the same first hundred values for 20 requests, and the same count for 2
with a condition. Fifteen lists by another figure and six totals answer as `main` does, to the last digit. `EXPLAIN` on five requests gives the same
plan before and after, no temporary block, and 101 to 218 ms before for 100 to 222 after.

- **GP1.** A goal is divided by the minutes, or the matches, that carry a number: 7.50 per 90 minutes and 1 a match, for 0.10 and 0.07.
- **GP2.** A player followed everywhere changes, or one the source never named is given a zero.
- **GP3.** Another figure takes all the minutes: his 0.20 xG over one followed match becomes 0.10.
- **GP4.** A condition (« 0.5 goal or more »), a ranking (« Buteurs », « Passeurs ») or the order reads another figure than the one shown.
- **GP5.** A total changes, or the list ordered by it.
- **GP6.** One match of fifteen with a number is enough for a rank among players followed everywhere.
- **GP7.** The page, its « Fiabilité », the duel, the comparison of two contexts or the panel of an award says another figure than the list. The
  contexts name the minutes they divide by: « 0,50 » beside « 1/3 · 10 min » is an error for whoever counts again.
- **GP8.** The model of the similar players keeps the old rate. On the 15 public figures of 13,044 outfield players, 176 are moved by 0.1 per 90
  minutes or more, and keep 4 of their 10 neighbours (9.4 for the others). Production reads 76 statistics: less is moved. The version stays: a new one
  would compute every season again, when the next calculation of each is enough.
- **GP9.** One match, asked by its id, is divided by the season's minutes.
- **GP10.** The statement reads more rows, or writes to the disk.
- **GP11.** A copy kept by a browser is said unchanged after the Deploy, with the old order: the list's shape has a new number (K3).

## Left as they are

- In 2021/2022 and 2022/2023 the source lists nobody but the scorers in part of the Hungarian and Israeli leagues. The minutes of a forward are then
  those of the matches he scored in, and no division mends them: 26 goals in 1,472 minutes lead 2022/2023.
- A few cups have goals without their passers (Turkey, Portugal and Switzerland, the Conference League until 2023). The totals of assists already lack
  them, and the rates with them.
- The report to share writes 0 xG, 0 xA and 0 shots for a player the source never measured, where his page has « — ».
