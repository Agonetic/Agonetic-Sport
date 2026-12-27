# Failure modes: a knockout match counted as a league match

Measured on the public API on 27 December 2026: 145 competitions, 703 editions since 2021/22, 123,287 matches, 55,718 of them without
a round. Code: `backend/vega/calculator.py` (`weeks`, `COUNTS`), `backend/vega/panna/club_doubles.py` (`tables_late`). Tests:
`backend/tests/test_match_without_round.py`.

## What a visitor sees

Conference League 2021/22: Feyenoord has 7 matches and 17 points for 6 and 14, Partizan 7 matches for 6. The return leg of their last
16, 17 March 2022 (3-1), has no round, and a match without a round counted as one of the league.

## The rule

A match says by its round whether it counts in the table. When it has none, the week around it says it: the match is **left out when
the rounds the edition plays from seven days before to seven days after it are known and none is a league round**. In any other case it
counts, as before. A round that names a final or a third place (« bronze », « Clausura - 8th Finals ») is no league round, whatever its
stored stage. No stored match and no stored round changes.

Every table of the 703 editions was made with both rules in a local base: eight change, the 695 others are the same to the row. The rule
leaves out 22 finished matches, each one a knockout match:

| Edition | Matches left out | Matches a club, before | After |
|---|---|---|---|
| Conference League 2021/22 | 1 | 6 (30 clubs), 7 (2) | 6 (32) |
| World Cup 2022 | 1, the third place | 3 (30), 4 (2) | 3 (32) |
| Liga MX 2025/26 | 3 | 34 (14), 35 (2), 36 (2) | 34 (18) |
| Liga MX 2023/24 | 3 | 34 to 40 | 34 to 40, still wrong: see below |
| Liga MX 2024/25 | 3 | 34 to 41 | 34 to 40, still wrong: see below |
| World Cup 2026, Liga MX 2026/27, Liga Profesional 2026 | 1, 2, 8 | not shown: the official table is | not shown |

## Failure modes

| # | What can go wrong | Expected |
|---|---|---|
| NR-1 | The return leg of a knockout tie has no round | Not in the table |
| NR-2 | A match of the last league day has no round, and the knockout starts six days later | Counts: league rounds are played that week |
| NR-3 | No round is known in the edition (most past leagues) | Every match counts, as before, even two months late; the play-offs are told since by their shape and by who met whom (`docs/audits/2026-12-28`) |
| NR-4 | Two tournaments in a season (Liga MX): the second, without rounds, comes after the knockout of the first | Its matches count: a date after the first knockout match proves nothing |
| NR-5 | A round named « bronze » or « 8th Finals » is stored as a league round | Not in the table; « Clausura - Round 10 » counts |
| NR-6 | A league match put off to a knockout week, with its round | Counts, and so does a match without a round that week |
| NR-7 | A qualifier without a round, in August | Not in the table |
| NR-8 | The table of a past season is made only when it is asked for | The night asks for it once, when the matches left out explain every match too many; the next night asks for nothing |
| NR-9 | A club whose only match in the edition is left out | Its row leaves the table |
| NR-10 | The pass by club, minutes after a match, uses another rule than the whole pass | One rule for both: the table does not move |
| NR-11 | An older table holds clubs whose matches the base no longer has | Left as it is (CD-13) |

## Not solved here

A phase whose rounds are **all** unknown gives nothing to compare with. Play-off matches still count in the shown table of at least twenty
past editions: MLS 2021 to 2025, League One 2021/22, Liga MX 2021/22 to 2024/25 (Clausura), USL Championship 2024 and 2025, Liga
Profesional 2021 to 2024, Paulista A1 2024 and 2025, 1. Lig 2024/25 and 2025/26. In other leagues clubs do play different numbers of
matches (Belgium, Israel, Finland, Romania), so the number of matches alone is no proof.

The current season's checks of the official tables (`sources/sportscore.py`, `api.standings`) keep the older rule: there a match without
a round only makes the official table read again.
