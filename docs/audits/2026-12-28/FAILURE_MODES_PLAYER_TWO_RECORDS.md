# Failure modes: a player stored under two records, joined at night

Code: `backend/vega/panna/player_doubles.py`, called after the import by `backend/vega/panna/__main__.py`. Tests: `backend/tests/test_player_doubles.py`.

PitchAPI has a club's league, Opta its cups too. When the import does not recognise a player of a cup match, he gets a second record: the
search shows him twice, with the league on one page and the cup on the other. 233 such players were joined on 28 December 2026, after each
was checked by hand; 51 of them had appeared in December. The night joins clubs and matches held twice, not players.

## The rule

Two records are one player when one is PitchAPI's alone and the other Opta's alone, and in one season of one club both wore the same number,
under names that agree. Among the 234 pairs checked by hand, no pair with the same number was wrong. The wrong one, « M. Demir » (79) and
Muhammet Doğukan Demir (67) at Esenler Erokspor, had the same club and names that agree.

`reconcile.repair_duplicate_players` joins them, given these pairs and no other: it looks for its own proof again, moves the matches and asks
for the sums of every season again.

| | What could go wrong | What happens |
|---|---|---|
| PD-1 | the club, the season or the number differs, the number is missing or 0, or the names do not agree | no proof: nothing is joined, and nothing is said |
| PD-2 | another player of the club that season answers the name too | left, counted in `unsure` |
| PD-3 | the two birth dates are more than a day apart | two players |
| PD-4 | the two records played two matches on one day | left, `unsure`; one match stored twice (same day, same home club, same away club) is one match when both rows give the same club and the same number |
| PD-5 | one match gives them two numbers or two clubs (a match stored twice: when both came on), or Opta names both in one match | left, `unsure`, as when a match stored twice gives one of them no number |
| PD-6 | one record answers two others | all of them left, `unsure` |
| PD-7 | the repair does not find the pair itself | it is not joined, and `held` names it |
| PD-8 | the import goes wrong and hundreds of players look double | above 120, `too_many`: nothing is written and the night ends `partial` |
| PD-9 | the repair's search takes over two minutes in production, every night | it runs only when a pair is proved; the proof reads the seasons with a match in the last 60 days |
| PD-10 | the step fails, or the import has no access to the calculator's tables | the error is counted and the import stays; without the access nothing is joined. `V2_FIXTURE_DOUBLES=off` leaves the three steps out |
| PD-11 | someone wants to see the list first | `--mode repair-player-doubles --dry-run` |

## What it does not do

- It leaves the pairs that only the name and the club bring together, and the nicknames. Replayed on the 234 real pairs, it joins 186, all
  right, and leaves 48, the wrong one among them. A person checks those, and joins them with `--mode repair-duplicate-players --pair`.
- It leaves a player whose PitchAPI record already has an Opta key.
- The import still makes the second record; it goes the same night if PitchAPI knows the player's number that season, or on the first night it does.
