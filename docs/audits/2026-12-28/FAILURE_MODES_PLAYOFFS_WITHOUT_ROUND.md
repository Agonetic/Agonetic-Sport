# Failure modes: the play-offs of a past season counted in its league table

Measured on the public API on 27 December 2026 (703 editions since 2021/22). Code: `backend/vega/playoffs.py`,
`backend/vega/calculator.py` (`playoffs_in`, `COUNTS`), `backend/vega/panna/club_doubles.py` (`tables_late`). Tests:
`backend/tests/test_playoffs_without_round.py`. It completes `docs/audits/2026-12-27/FAILURE_MODES_MATCH_WITHOUT_ROUND.md`, which tells a
match without a round by the rounds known around it: here none is known, or none that is a knockout.

## What a visitor sees

MLS 2023: thirteen to eighteen clubs have 35 to 40 matches, the others 34. The play-offs have no round, so they count as league matches
and their points are in the table. The same in League One 2021/22, Liga MX, USL Championship, Liga Profesional, Paulista A1, 1. Lig.

## The rule

The play-offs are told by their shape: ties, each of which leaves a club that does not play again, at least two of them leading to
another. One tie at most lets both clubs go on (a play-in), beside two that lead to a final and a third place. A match without a
round is left out when it belongs to such a phase, and the phase is in one of these places:

1. every league match of its clubs has a round and comes before it. There, a shorter phase that ends the season counts too: a final in
   two legs, a play-off of three clubs, unless it leaves its clubs with fewer matches than the others;
2. it ends the season, two days at least after everything else, and a quarter of the clubs at least are not in it;
3. it is played between two tournaments: the other clubs do not play for ten days from its first match, and without it every club has
   the same number of matches later.

Only a season over for thirty days is looked at, where every club has three matches at least before its play-offs. In doubt a match counts, as before. No stored match and no stored round changes.

## Failure modes

| # | What can go wrong | Expected |
|---|---|---|
| PO-1 | No round is known; the season ends with two semi-finals in two legs and a final (League One 2021/22) | Not in the table |
| PO-2 | Clubs enter one round later, some ties are won in three matches (MLS) | Not in the table: every club has the same number of matches |
| PO-3 | Play-offs between two tournaments (Liga Profesional), the first of them played on the last league day of other clubs | Not in the table; the second tournament counts |
| PO-4 | The league has its rounds, the play-offs have none (USL, 1. Lig), or a final in two legs is alone after the last round | Not in the table |
| PO-5 | The league splits in groups that go on, with or without rounds (Belgium, Israel) | Every match counts |
| PO-6 | The last league day is played over three days, or two matches of one club were put off to the end | Every match counts |
| PO-7 | The season is under way, or over for less than thirty days, and the matches to come are not in the base | As before |
| PO-8 | Most of a season's matches are missing (Greece 2022/23): what is left can look like ties | As before |
| PO-9 | After a winter break four clubs play three matches in five days, others have a match missing (Slovenia 2021/22) | Every match counts |
| PO-10 | A cup, where every match has this shape, marked as one or not | As before |
| PO-11 | The loser of a play-in plays again (Liga MX since 2023, Canada) | Not in the table |
| PO-12 | A match beside the play-offs settles who goes down (Liga Profesional 2023) | Not in the table when every club then has the same number of matches |
| PO-13 | The last league day and a play-off are played the same days, no round is known (Romania 2022/23) | Every match counts: nothing tells them apart |
| PO-14 | One league match of a season has no round | Counts |
| PO-15 | The pass by club uses another rule than the whole pass | One rule for both |
| PO-16 | A past table is made only when it is asked for | The night asks for it once; the next night asks for nothing |

## What changes

Every table of the 703 editions was made in a local base with the rule of 27 December and with this one: 42 change, the 661 others are
the same to the row. 386 matches are left out. The site shows our own table for 38 of the 42; the official one stays for USL Championship,
Canadian Premier League, Serie B and Paulista A1 2026.

| Editions | Matches a club, before | After |
|---|---|---|
| MLS 2021 to 2025 | 34 to 40 | 34 |
| Liga MX 2021/22 to 2024/25 | 34 to 41 | 34 |
| Liga Profesional 2021; 2022 to 2024 | 38 to 41; 41 to 44 | 38; 41 |
| USL Championship 2024; 2025, 2026 | 34 to 38; 30 to 34 | 34; 30 |
| League One 2021/22 | 46 to 49 | 46 |
| 1. Lig 2024/25, 2025/26 | 38 to 42 | 38 |
| Paulista A1 2024, 2025; 2026 | 12 to 16; 8 to 12 | 12; 8 |
| Canadian Premier League 2024 to 2026 | 28 to 31 | 28 |
| Veikkausliiga 2024; Serie A (Ecuador) 2024; Serie B 2026 | 27 to 31; 30, 32; 38, 40 | 27; 30; 38 |
| 1. liga (Slovakia) 2022/23; 2024/25 | 29 to 31; 32 to 34 | 29; 32 |
| 1. Liga (Czechia) 2024/25, 2025/26 | 32, 34, 35 | 30, 35: the four clubs in the middle play only ties after 30 matches |
| Liga I 2025/26 | 39, 40, 41 | 39, 40: two groups |
| Gulf Champions League, two seasons; Leagues Cup 2025, 2026; Taça da Liga 2022/23 | 6 to 10; 3 to 6; 3 to 6 | 6; 3; 3, 4 |
| League Two 2021/22, 1. liga (Slovakia) 2021/22 | 38 to 44; 30 to 33 | 38 to 42; 30, 31: the base misses matches of both |
| Primera A (Colombia) 2024, 2025 | 38 to 52; 40 to 54 | without the last final; the groups before it count |

A season under way is never looked at while the base has a match to come. When it has none, only a break of more than thirty days could
deceive the rule: 112 such breaks in 227 leagues, and one league match day left out for the length of one of them (Kosovo, winter 2022).

The night's check of every past edition takes 0.8 s for the 703 editions, where the first version took 12.6 s: the days around a match
are worked out once an edition (`weeks`), no more for each match.

## Not solved here

- A play-off alone in a season without rounds: Liga I 2021/22 to 2023/24, First League (Bulgaria) 2021/22 to 2025/26, Maltese Premier
  2022/23 and 2024/25. One or two matches too many for two to four clubs. Nothing in the matches tells them from a league match put off.
- The final of the first tournament of Primera A (Colombia) 2024 and 2025: two matches of two clubs that play a second tournament later.
- 1. Liga (Czechia) 2021/22 to 2023/24, Super League 1 (Greece) 2021/22 to 2023/24, Ekstraklasa 2021/22 to 2024/25: the base misses many
  matches, the table is wrong for that reason first.
