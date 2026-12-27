# Failure modes: a club stored under two records

Measured on the public API on 27 December 2026: 145 competitions, 703 editions since 2021/22, 123,400 matches. Code:
`backend/vega/panna/club_doubles.py`. Tests: `backend/tests/test_club_doubles.py`. The matches held twice under **one** record of
each club are another case: `docs/audits/2026-12-26/FAILURE_MODES_LEAGUE_MATCH_DOUBLES.md`.

## What a visitor sees

| Edition | Clubs with two records | Matches twice | Table |
|---|---|---|---|
| Süper Lig 2021/22 | Çaykur Rizespor, İstanbul Başakşehir | 68 | 22 clubs for 20; Trabzonspor 41 matches and 84 points for 38 and 81 |
| Conference League 2022/23 | Shamrock Rovers | 6 | 33 clubs for 32 |
| Conference League 2023/24 | Breidablik | 6 | 33 for 32 |
| Conference League 2024/25 | Shamrock Rovers, Víkingur Reykjavík | 16 | 38 for 36 |
| Conference League 2025/26 | Shamrock Rovers, Breidablik, Shelbourne | 17 | 39 for 36 |

113 matches, six clubs. Nobody else: over every edition, 11 pairs of records share an opponent, a day and a side. These six share 6 to
33 matches. The five others share one, and are two clubs.

## Why

1. **One provider, two keys.** PitchAPI gives an Irish or Icelandic club one key in its league and another in the Conference League.
   Opta has one. Opta's matches enter under the club of the league, PitchAPI's under the other.
2. **An archive.** Süper Lig 2021/22 came first from the archive of goals (no goalless match in it: 357 rows of 380). Opta completed the
   289 rows whose clubs it knew. The archive's « Çaykur Rizespor » and « İstanbul Başakşehir » are « Çaykur Rize Spor Kulübü » and
   « İstanbul Başakşehir Futbol Kulübü » at PitchAPI: no rule of names joins them, and Opta's 68 matches entered beside.
3. The nightly merge asks for the same two clubs. `--mode rotate-team-key` joins two keys by hand, and refuses these: two rows played,
   or a record without a PitchAPI key.

## What must hold

- **CD-1** Proof is the matches, never the name. Three days at least on which the two records have the same opponent, the same side and
  the same score, in one edition: a club does not play two matches a day. One or two: nothing.
- **CD-2** Nothing when the two records meet, or when one day has them against two opponents or on two sides: two clubs. One opponent and
  two scores are one match told badly: left whole and said (CD-8).
- **CD-3** The record that stays is the one PitchAPI's key names; of two keys, the record with more matches. Its name, its key and its
  address stay. The other key and address lead to it, and the next calendar that uses that key creates no club.
- **CD-4** Clubs and matches go together, or nothing: joined clubs with their matches still twice would count each match twice in the
  table.
- **CD-5** Of PitchAPI's row and Opta's, PitchAPI's stays, as in LD-1 to LD-3. Of an archive's row and Opta's, Opta's stays: the other has
  a score and its scorers. The archive's key goes to the row that stays, or the next load of the archives would create the match again.
- **CD-6** Two clubs of one edition in the same case, with their own two matches: both are joined, those matches too.
- **CD-7** Two rows of PitchAPI for one match (a key changed in mid-season, PN-110): left to the operator, who knows which key lives on. Said.
- **CD-8** Two countries, a national team and a club, a row that holds an attestation, more than one match in the same slot: that pair is
  left whole and said (`held`). The others go on.
- **CD-9** The table is computed again, for a past season too: every club of it has fewer matches, not only the two records.
- **CD-10** Every night after Opta's import, before the matches held twice. Under the collector's and the calculator's own roles. An error is
  counted and the import stands. A second night writes nothing. `V2_FIXTURE_DOUBLES=off` leaves it out too.
- **CD-11** More than ten clubs in one run: the reading is wrong, or a provider changed its keys. Nothing goes and the alarm rings.
- **CD-13** A table still late is asked for again, every night. In production, on 27 December, the 113 rows left and four of the five tables
  followed; Conference League 2023/24 kept its six matches too many (Maccabi Tel Aviv 8 matches and 21 points for 6 and 15). The
  request for a past table was made once, after the clean-up and only if that one ended well; the calculator worked on the same rows
  then. Which of the two failed was not seen: the clean-up run again found nothing left. So the state decides, not the memory of a
  request: a table is late when a club has more matches there than the base, and never more than the rows that left explain. Any other
  gap is left as it is: an older table can hold clubs whose matches the base no longer has. `tables` says them, a dry run too.
- **CD-12** `--mode repair-club-doubles --dry-run` says the same pairs and writes nothing.

## Measured

The 703 editions rebuilt in a local base, row by row as the site showed them on 27 December (123,400 matches, 8,040 clubs), under the
collector's and the calculator's own roles. The five editions above have their real scores. Everywhere else every match is 0–0, so no
score can tell two clubs apart.

| | Before | After |
|---|---|---|
| Records joined | | 6, the six above and no other; the right one stays each time |
| Matches | 123,400 | 123,287: 113 rows left, 113 addresses lead on |
| Süper Lig 2021/22 | 448 rows, 22 clubs, 35 to 42 matches each; Trabzonspor 84 points | 380 rows, 20 clubs, 38 matches each; Trabzonspor 81, Fenerbahçe 73, Konyaspor 68 |
| Keys of the archive | 357 | 357 |

With every request for a table then thrown away, the next run finds the five late tables and no other, and asks for them again; one more
run finds none.

The search takes 0.2 s and the whole step 3.3 s. A second run writes nothing, and the next step of the night finds nothing left.

Not known from here: the countries, the reviews and the statistics these rows have in production. `--mode repair-club-doubles --dry-run`
says, before anything is written, which pairs would be refused.
