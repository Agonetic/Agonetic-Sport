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

A play-off that makes no such phase is told by who met whom (added on 28 December, PO-17 to PO-23):

4. it is the last match of the season, between two groups that no longer play each other (each club's last five opponents tell its
   group), or between two clubs that then met once more than any other two, three times at least. The match before it of each of its
   clubs goes too when its two clubs met once more than any other two of their group;
5. it is a tie in two legs, less than ten days apart, while no other club plays for ten days: a final between two tournaments.

When every club has the same number of matches before it, a phase can start the day after the last league match, and can be two
semi-finals, a third place and a final.

Only a season over for thirty days is looked at, where every club played three matches at least. In doubt a match counts, as before. No
stored match and no stored round changes.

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
| PO-17 | The league splits in groups; a final between two groups ends the season, after a semi-final inside one (Romania, Bulgaria) | Neither is in the table |
| PO-18 | A match of a group, put off, ends the season | Counts |
| PO-19 | Two clubs level on points meet a third time, when every other two met twice (Malta 2022/23) | Not in the table, unless a league round says that it counts |
| PO-20 | The base stops at the start of the second half: its last match is the first return match | Counts |
| PO-21 | A final in two legs between two tournaments (Colombia) | Not in the table |
| PO-22 | The same two clubs play the last match before the winter and the first after it (Armenia 2024/25), or two weeks in a row; a tie of a cup | They count |
| PO-23 | Two semi-finals, a third place and a final, the day after the last league match (Malta 2024/25) | Not in the table |

## What changed on 27 December

Every table of the 703 editions was made in a local base with the rule of 27 December and with this one: 42 change, the 661 others are
the same to the row. 386 matches are left out. The API serves our own table for 38 of the 42, but the page of a competition shows a
computed table for plain leagues only: a visitor saw the change for Liga MX, League One, League Two, 1. Lig and Serie A (Ecuador), and
« Aucun classement » for the others, before as after. MLS, USL, Canada and Argentina are shown since `FAILURE_MODES_PAST_OVERALL_TABLES.md`.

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

## The play-offs of one or two matches (28 December)

The same 703 editions, with the rule of the day before and with points 4 and 5: 12 change, 691 are the same to the row. 20 more matches
are left out. Each one was looked up and is a play-off by the press, a club or a results site, among them
[Hibernians - Balzan](https://www.maltafootball.com/2023/05/01/balzan-secure-europa-conference-league-spot-after-extra-time),
[Melita - Naxxar](https://www.maltafootball.com/2025/05/09/naxxar-lions-condemn-melita-to-challenge-league/),
[Botev Plovdiv - Beroe](https://www.worldfootball.net/report/parva-liga-2021-2022-ecl-playoff-finale-botev-plovdiv-pfc-beroe/liveticker/),
[Levski - Arda](https://en.bulgarian-football.com/season-2022-2023/stats/acfl.html),
[CSKA - CSKA 1948](https://en.bulgarian-football.com/season-2023-2024/stats/acfl.html),
[Ludogorets - Lokomotiv Plovdiv](https://www.ludogorets.com/en/news/?i=7547) and
[U Cluj - Universitatea Craiova](https://global.espn.com/football/match/_/gameId/702644/universitatea-cluj-universitatea-craiova).

| Editions | Matches left out |
|---|---|
| Liga I 2021/22, 2022/23, 2023/24 | the European final; from 2022/23 with the semi-final the base has |
| First League (Bulgaria) 2021/22 to 2025/26 | the European final, one a season |
| Maltese Premier 2022/23 | Hibernians - Balzan, for fourth place: both are at 46 points again |
| Maltese Premier 2024/25 | two semi-finals, the third place, the final and a relegation match |
| Primera A (Colombia) 2024, 2025 | the final of the first tournament |

## Not solved here

- 1. Liga (Czechia) 2021/22 to 2023/24, Super League 1 (Greece) 2021/22 to 2023/24, Ekstraklasa 2021/22 to 2024/25: the base misses many
  matches, the table is wrong for that reason first.
