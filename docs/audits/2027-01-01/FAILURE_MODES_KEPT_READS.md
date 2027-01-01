# Failure modes: a crowd on the players' and the clubs' pages

Written with the code (1 January 2027). Tests: `backend/api/test/kept-reads.test.mjs` (KR-1 to KR-9), `backend/api/test/player-pages.test.mjs` (PK-3, PK-4, PK-8),
`backend/tests/test_kept_reads.py` (KR-E…), `backend/tests/test_player_pages.py` (PK-E…), `tests/kept-addresses.test.mjs` (KA-…).

On 1 January at 20:05 UTC, 4,100 visitors came in ten seconds on one live match, 60 clubs and 400 players. The live match held: nothing missing. 40 % of the
players' pages and 27 % of the clubs' opened with a hole. The base had 28 to 32 statements at once on two processors for sixteen seconds, and the read
API refused 13,937 reads. Its time went to: reads of players' pages refused once, which the site then asked for one by one, 38 %; clubs' seasons, 27 %; the
players' kept pages themselves, 20 %, because each read compared what the page was made from; the lists of the players of one position, 9 %.

**The rule.** What a crowd opens is a row read by its key. The calculator compares what each row was made from, in turns, writes down which moved and has it read
again. Until then the former one is given, for some minutes at most. A replay of the same crowd on measured costs gives no page with a hole, for 4,100 visitors and
for 8,200; with the players' pages alone made light, 19 % of them still had one, and without the lists 2 %.

**What it costs:** after a goal or a whistle, a club's season may be a minute late, fifteen at most; a player's page some minutes, thirty at most. Before, each was of now.

## A. What is kept

- **A1. Another's answer.** A row's key is the digest of the whole address. Another club, season, page, limit or depth has another key (KR-3).
- **A2. Paid data in an answer everyone can read.** Every address kept is free; a test asks each one's plan (KR-2).
- **A3. An answer that differs from its own address.** Each is made by the handler's own answer, then compared on the test base (KR-3). The worker's question is
  never answered from a kept row, or a row would be renewed from itself for ever (KR-3).
- **A4. Anyone could have them made at once.** Only the worker's address makes them, behind the status page's key, and only those of the list (KR-1).
- **A5. Too heavy, of several pages, or refused by the base:** not kept, and set aside half an hour (KR-E6, KR-E15).

## B. The site asks for what is kept

- **B1.** A letter of difference between the site's address and the kept one, and nothing is ever given, without any error. The site's own modules write the
  address in the test, for every position of every club, clubs of equal level included (KA-1, KA-2). It found one on 1 January: a club's page names no page in
  its HTML, and the first one in the browser. Both are one read now.
- **B2.** The night's levels change who is compared with whom. What there is to keep is asked every ten minutes, and at once after a 404 (KR-E7). The lists nobody
  asks for any more stay a day: the site holds the levels of Europe's clubs for some time (KR-7).

## C. When a kept answer is given

- **C1. Data that moved under a club's season.** Compared every 30 seconds: its name and crest, its matches, their revisions and versions, the forecasts of those to
  come. Six kinds of change are made one by one: each makes it due, first of all (KR-4). Of two that moved, the one that waits since longer.
- **C2.** One that moved is given ten minutes more at most, then the read is made as before (KR-4). A player's page: thirty minutes, then its marks are compared at the
  read itself, as before (PK-4). The minutes count from the last time the answer was known to be right, not from when it is seen to have moved.
- **C3. The worker no longer compares** (off, stuck, a Deploy that lasts): after fifteen minutes without a whole turn nobody knows what moved. The clubs' seasons are read
  live and the players' pages compared at the read (KR-5, PK-8). **So fifteen minutes, not ten, is the oldest a club's season can be.** When the comparisons start again, an answer that
  moved during the stop is not given again, even for a minute (KR-9, PK-8; found by a reviewer: counted from its discovery, hours-old data came back).
- **C4. What no mark tells:** an opponent's name or crest, read again within six hours. A list: its ranks move a little with every match, and it is read again every three
  hours. **Until then a player is ranked among figures up to three hours old; twelve if the worker stops, or for a list that the night's levels have replaced and that
  an open page still asks for.**
- **C5. The answer's shape moves with the code:** the row carries `KEPT_READ_FORM`; a test takes the names of every field and fails when they move without it (KR-6).
  **It does not see a value computed otherwise under the same name**: raise the number by hand then, or the old value stays up to six hours.
- **C6. The base has no such table yet, or the body does not open:** the read is made, never an error. A base that does not answer in time is not asked for the same thing
  worked out: 503, which the distribution replaces by the copy it holds (KR-5).
- **C7. Two workers cross during a Deploy:** a row never goes back in time (KR-7). The turn neither.
- **C8. A player who is another one since** (merged, renumbered), **or a club no longer listed:** the comparison says so, as for an answer that moved (PK-8, KR-9).

## D. What makes one due, and what it costs

The times below are those of a calculator with little else to do: one step of each keeper a second. See « What is not covered » for the others.

- **D1.** One answer every two seconds, 0.1 to 0.15 s of the base each: under a tenth of one processor. The 132 clubs are ready five minutes after a start, the
  244 lists eight minutes later (KR-E1, with twice as many lists; several clubs of one level share theirs).
- **D2.** A goal while the lists are read: both clubs are read again within a minute (KR-E2). Forty clubs that move together: two minutes (KR-E3).
- **D3.** The comparison of all the clubs: 20 ms every 30 seconds (a base of 103,636 matches). Of the 3,000 players: 300 every 20 seconds, 0.4 s each, a turn in
  three and a half minutes.
- **D4.** The API fails: two minutes without a question, then four, up to thirty; four refusals in fifteen minutes at most, of the 25 that raise the alarm (KR-E5).
  The keepers of the homes, the matches and the players count theirs beside.
- **D5.** July: the season before is kept until a main competition of the new one has players (KR-E9).
- **D6.** The room: 376 rows, some 10 MB (on 1 January: 9 to 15 KB for a club, 10 to 45 KB for a list, where the table takes 512). Off without the worker's two settings (KR-E12). To stop it: `TRUNCATE agg.kept_reads` after the worker is off.
- **D7.** The migration is applied while the worker runs (`-- vega:online`): three new tables, no table that exists is altered. The worker before the API in a Deploy: the address is unknown, a pause, then all is asked. The API before the worker: no row, the reads are made.
- **D8.** What the worker asks must reach the API: `season` is the one parameter the distribution hands on, and the two routes are named in its list
  (`test_api_cache_behaviors.py`, `edge-logs.test.mjs`).

- **D9. Nothing is ready any more, and nothing says so:** every read is then made as before, and only the next crowd shows it. The worker writes one line every ten minutes,
  `kept reads ready clubs=… lists=… players=…` (KR-E16). No alarm is set on it.

## What is not covered

- **A calculator held by something else.** Each keeper does one step between two of its passes. On 1 January a pass took 0.2 s (4.8 s at most): nothing is late. While an import rewrites matches
  a pass can take ten seconds and more: 132 clubs that move together are then ready after 22 minutes, and from some 47 seconds a pass the players' pages are at times
  compared at the read again. What is late is read as before.
- **A Saturday of 25 matches at once.** Each goal, kick-off and whistle moves some fifty players, and one page is made every two seconds: the best ranked stay ready, those
  ranked lower may pass the thirty minutes and be read as before until the evening.
- Clubs outside the seven leagues, players of clubs without a level among them, past seasons, a visitor's own filters: read as before.
- On a phone: nothing here changes what the browser does.
- The crowd itself: a replay with measured costs. The same crowd is to be sent again once this is online.
