# Failure modes: joining only the doubles a person has checked

Code: `repair_duplicate_players` and `repair_duplicate_entities` in `backend/vega/panna/reconcile.py`, `--pair` in
`backend/vega/panna/__main__.py`. Tests: `backend/tests/test_checked_pairs.py`.

Read in production on 27 December 2026, without writing: 234 players and three leagues (Iceland, Ireland, United Arab Emirates) have two
records, one from PitchAPI and one from Opta. Each case was checked one by one. The three leagues are right, and 233 of the 234 players.
The last one is wrong: at Esenler Erokspor, « M. Demir » with the number 79 is a defender, and Muhammet Doğukan Demir with the number 67
is the goalkeeper. The repairs took everything they found, or nothing.

## The rule

`--pair <leaves>:<stays>`, once for each case checked, with `--mode repair-duplicate-players` or `--mode repair-entities`. Without it the
two repairs do what they did.

| | What could go wrong | What happens |
|---|---|---|
| CP-1 | a double nobody checked is joined with the others | only the pairs given are written; the phantom bench rows and the records that hold two persons are left too |
| CP-2 | a pair is given that the search does not find, or whose record holds two persons | it is not joined, and `not_found` names it |
| CP-3 | a pair is badly written | the command stops before it opens the base |
| CP-4 | the sums of a past season leave with the record that goes: only the seasons from 2025 were asked for again | each player, club and edition of the record that leaves is asked for again, for the player who stays |
| CP-5 | a whole pass over a past edition removes from its table a club whose matches the base no longer has | a past edition is asked for player by player; its table is not touched |
| CP-6 | the past tables of a league that leaves are lost | they are made again under the league that stays, where the base has all the matches of the table (`filter_safe_rebuild_editions`) |
| CP-7 | joining a league also joins the clubs and matches that the next stages find | with `--pair` the repair ends after the leagues |
| CP-8 | the command is run twice | the second run joins nothing and asks for no sum |
| CP-9 | the next Opta import stops: a league that leaves is deleted, and its Opta key is found on another league with nothing to say why | the repair records the key's new owner (`ops.identity_corrections`); a later move of that key without a command still stops the import |

CP-4, CP-6 and CP-9 hold without `--pair` too.

Five league matches are held by the record that leaves alone: one in Iceland in 2024 and three in 2025, one in Ireland in 2025. Their tables
miss them today (six Icelandic clubs show 26 matches of 27 in 2025); they count once the leagues are joined.

CP-9 was seen on 28 December 2026 at 14:50 UTC: the three leagues had been joined at 00:47, and the first import after that wrote nothing
(`opta_keys_lost: 3`). The night's import would have stopped too. Migration 284 records the three.

## What it does not do

- The old address of a league that leaves answers 404: a league has no redirect. A player's old address leads to the player who stays.
- Iceland and Ireland have no match after July in 2021, 2022 and 2023: their tables of those years stay incomplete.
- A new cup round brings new doubles. `player_doubles` joins at night those that the shirt number proves (FAILURE_MODES_PLAYER_TWO_RECORDS.md).

## The order

Players first, then leagues: joining a league changes its matches, and the worker counts a past season again twelve hours after such a
change. Dry run first, outside the matches, the night import and the night calculations.
