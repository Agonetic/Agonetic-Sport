# Failure modes: a player who carries a namesake's birth date

Code: `settle_namesakes` in `backend/vega/transfermarkt.py`, `save` in `backend/vega/sources/player_facts.py`. Tests:
`backend/tests/test_namesake_birth_dates.py`.

Seen on the site on 28 December 2026: Gonzalo García (Fulham, once of Real Madrid) born in 1983 instead of 2004, Hugo Álvarez (Celta) in
1985 instead of 2003, André (Corinthians) in 1990 instead of 2006.

## The cause

The three dates are right, for somebody else: a former player of the same name who was once at the same club. The Wikidata reader links a
player inside a club, by name, to the people Wikidata lists there. It leaves out a person whose stay ended before July 2020, but keeps one
listed without an end date. Real Madrid's García of 1983 left in 2003; he was still under 45 at our player's last match, so nothing said no.

It did not stop there. The reader comes back every month and wrote the date again, over a date another source had set. The Transfermarkt
link, right all along, then said another date than ours: it was put aside, and what Transfermarkt says of the player with it. The
namesake's country and height came the same way.

## The rule

Transfermarkt gives a club's squad season by season. Our date is a namesake's when, in a club and a season our player played for, the squad
has one member of his name, our base has no other player of that name there, and that member was born on another day of the year, more than
two years apart.

| | What could go wrong | What happens |
|---|---|---|
| NB-1 | the date is put right, and what came with it stays wrong or hidden | his height, foot and the country he has played for are his own; the Wikidata person leaves him; his Transfermarkt link counts again |
| NB-2 | the player has no Transfermarkt link, because his date never matched | the date is put right before the links are made: he gets his the same day |
| NB-3 | two sources write the date of one person differently | the same day of the year, or two dates less than two years apart, is one person: nothing changes, the link stays aside as before |
| NB-4 | our date is right, and the squad's member is another player | a date that a listed squad member of any of his clubs confirms is never touched |
| NB-5 | two players of one name in the squad or in our base, or two clubs that do not say the same | nothing is written |
| NB-6 | the member of that name was there in another season, or is no longer listed | he proves nothing |
| NB-7 | the player is linked to another Transfermarkt person, or that person to another player of ours | nothing is written; the log and `left` name the player |
| NB-8 | the Wikidata person is the right one | a person whose honours were read stays: that reader checks the clubs and their days |
| NB-9 | the correction is run twice, or without writing | the second run finds nothing; `--dry-run` gives the list and writes nothing |
| NB-10 | Wikidata's namesake comes back the next month | a player dated by the base or by his Transfermarkt link never takes a date more than two years away, nor that person's link or height; the refusal is kept once (`BIRTH_DATE_CONFLICT`) |
| NB-11 | the Wikidata reader no longer gives any date | a player without a date still gets one, and a close date is still corrected |
| NB-12 | an age fits one club only | a proposed date must also fit his first and last appearances across all clubs and nations, including those with no linked squad |
| NB-13 | one club agrees to within a day with his existing date, another suggests a namesake | both claims count and his existing date stays |
| NB-14 | the existing date agrees with Wikidata but contradicts the linked player's | each date is checked independently before writing the link or the height |

It runs once a day in the Transfermarkt reader, before the players are linked: 5 s on a synthetic base of 130,000 players and 1,000,000
matches played. `--mode settle-namesakes --dry-run` (`docs/IDENTITY_CLI.md`) gives the list.

## What it does not do

- Production, read without writing on 28 December 2026: 42 players get their date back, 4 are left to a person (NB-7).
- Under two years, somebody is wrong and this rule does not know who. A first version asked only for another year and another day: it took
  24 more players, among them three whose date in the base is Wikipedia's too (Mark Marshall, Connor Brown, Sean McAllister), hence NB-3.
- The country of a player who has never played for a nation stays the one that came with the namesake (Jordan, of Zorya Luhansk).
- Some players are linked to somebody of another name at Transfermarkt: their link is the mistake, not their date.
- A club without a Transfermarkt squad proves nothing: a namesake's date stays there, and Wikidata can still give one to a new player
  whom nothing dates.
- A name spelled differently on each side is not compared.
- When the namesake's date also brought the namesake's Transfermarkt link (NB-7), his value and contract are shown too. Moving a link means
  deleting a history: a person decides.
