# Failure modes: a player's page, kept ready instead of read at each visit

Written with the code (30 December 2026). Tests: `backend/api/test/player-pages.test.mjs` (PK-1 to PK-7), `backend/tests/test_player_pages.py`
(PK-E…), `tests/player-page-reads.test.mjs` (PP-…). The same idea as a finished match's page (`../2026-12-29/FAILURE_MODES_MATCH_PAGE.md`), with
one difference: a match no longer moves, a player does.

A player's page reads eight to ten addresses, 0.8 to 2 s of the read API in all (16 of the 400 best ranked, 30 December): seven that name him alone, 0.4 s;
the calendar of his club, 0.35 s; and each season before in which he played for his country, 0.3 to 0.4 s (four of those players in ten have one or two). In
a simulation of 4,100 visitors in ten seconds, a third of them on 400 players, more than one player's page in two kept a hole.

**The rule.** One address gives all these answers (A). The page takes each of its reads from it, and so does the site's server (B). The calculator has
the answer made once and keeps it with its marks, what it was made from (C, D).

**Since 1 January 2027** (`../2027-01-01/FAILURE_MODES_KEPT_READS.md`): a visitor's read no longer compares the marks, which cost the base more than the page under a crowd.
The calculator compares them in turns, and a page whose player's data moved is given until it is made again, thirty minutes at most. Before, it was given to
nobody from the first second.

## A. One answer (`/api/players/{id}/page?season=`)

- **A1.** Paid data in an answer that everyone can read. The parts are the free addresses alone; a test asks each one's plan (PK-2, PP-1). A visitor
  with a plan reads his season with the plan's figures at its own address, which is not a part.
- **A2.** A part that differs from its own address. Each one is made by the handler's own answer to that address, and compared on the test base (PK-3).
- **A3.** A part that fails, or a season of more than a hundred matches: nothing is kept for him, and he is asked again an hour later (PK-5b).
- **A4.** Nothing kept: 200 without parts, 30 s in the distribution's copy. One read more than before for the players outside the ten main competitions,
  a light one, then the others.
- **A5.** Anyone could have all the reads made at once past the distribution's copy. The visitor's address never makes them; the worker's does, behind
  the status page's key (PK-1).

- **A6.** Two addresses are told by the answers before them. The API works them out as the site does: the club he played most for, his national team's
  competition aside, and the seasons whose competitions hold a national one (PK-5c, PP-1, PP-8). Where the site chooses otherwise (a filter, a club whose
  name is a nation's), it asks for its own.
- **A7.** The weight: 65 KB of JSON for the seven, 130 to 490 KB with the others (15 to 53 KB compressed, what the browser took before in several answers).
  The site's server draws nothing of the others: it asks for the seven alone (`first=1`).

## B. The page and its server

- **B1.** The answer late, refused, empty or without a part: each read goes to its own address, once (PP-4, PP-6). The site's server waits for it 0.3 s
  at most, then makes its own reads.
- **B2.** An API or a site older than the other. The browser asks only when the manifest says the API has it (`playerPage`). The server asks beside the
  manifest, so as not to wait for it: an older API says 404, and the reads follow.
- **B3.** A season that is over is in no kept page: it is not asked for (PP-3, PP-7).
- **B4.** The page drawn from the parts is the page drawn from the addresses: same data, same dates (PP-2, PP-5).
- **B5.** The code of a player's page not there yet when he is opened from another page: his season is read by itself, the six others from the one answer.
- **B6.** Read again while the page is open (a match that ends, « Réessayer »): at its own address, for the answer of now.
- **B7.** A block asks for the club's calendar or a season before while the one answer is on its way: it waits for it (PP-8).
- **B8.** The block that asks before the page's code has said that the answer is expected: it would ask by itself. The page says so as it is drawn, before
  any of its blocks reads (seen in a browser on 30 December: without that, the six reads of a page opened by its address were made).
- **B9.** A slow phone asks for the last blocks seconds after the answer has come, which no browser may keep (max-age=0): they take their parts for thirty
  seconds, those of the same opening (PP-9; seen on 31 December: his seasons with a national team were asked for again, two reads of 0.4 s).

## C. When a kept page is served

- **C1.** Data that moved under a kept page. The marks tell it, compared by the calculator in turns of three and a half minutes, or at the read when it no longer does: his record, honours, values, injuries, level and
  breakout are the rows themselves; for his season's matches, their revisions, versions, blanks that are zeros and his grades; for his clubs' matches, played or to come, their
  revisions and versions. Twenty-three kinds of change are made one by one: each makes the page due, and none leaves it served once its thirty minutes are over (PK-4).
- **C2. What no mark tells:** a club's or a competition's name, a crest; the forecasts of his club's next matches, which a player's page does not show; and
  a match of a season before corrected later (his caps). A season before is in the answer only once ten days have passed since its last match (PK-5c). Made again
  within a day, whatever the marks say. **Until then the page shows the former value.** Adding a source to one of the addresses asks for its mark in
  `agg.player_page_marks`.
- **C3.** The answer's shape moves with the code. The row carries `PLAYER_PAGE_FORM`; a test takes the names of every field and fails when they move without
  it (PK-6). **It does not see a value computed otherwise under the same name**: raise the number by hand then, or the old value stays up to a day.
- **C4.** The worker no longer runs: a row older than two days is served to nobody (PK-5). The base refuses it, has no such table yet, or the body does not
  open: no part, and the reads are made (PK-5).
- **C5.** Two workers cross during a Deploy: a row never goes back in time (PK-7).

## D. What makes a page due, and what it costs

- **D1.** Every night the levels move everyone's marks. All the pages are made again, one every two seconds, the best ranked first: the first 400 in a
  quarter of an hour, all of them in under two hours, 40 % of one of the base's two processors at most. **Until his turn, a player's page is the one of the day before for thirty
  minutes, then read as before.**
  Kept for the 3,000 best ranked of the ten main competitions' 7,000 or so: the pages nobody opens would cost as much as the others.
- **D2.** Who is due is looked up again every minute while pages are made, by rank: a night that ends in the middle of a turn sends the best ranked first again (PK-E2).
- **D3.** A match's players are ready again within some minutes of what it changes (PK-E3). On a day of many matches the best ranked go before the others (PK-E15).
- **D4.** Whatever there is to make: some 15 marks compared a second, half a millisecond to a millisecond and a half each, and one question an hour to learn the API's shape (PK-E4).
- **D5.** The API fails: two minutes without a question, then four, up to thirty; four refusals in fifteen minutes at most, of the 25 that raise the alarm
  (PK-E5). One player who always fails, or whom the API does not know, is set aside alone (PK-E6, PK-E7).
- **D6.** July: as on the site, the season before is kept until a main competition of the new one has players; then the former one's pages go (PK-E8).
- **D7.** The room: some 25 KB a player, about 75 MB. Off without the worker's two settings, which it already has (PK-E11). To stop it: `TRUNCATE agg.player_pages`
  after the worker is off.
- **D8.** A match of his club under way: its row moves at the kick-off, at each goal and at each whistle, and the page is the former one until it is made again,
  within some minutes (D3).
- **D9.** The worker is put online some minutes before the API, which knows no such address yet: a pause, and nobody is set aside for an hour (PK-E14).
- **D10.** What the worker asks must reach the API. The distribution hands on to `/api/ops/*` the parameters it names and no other: without `season` among
  them, every question would be refused and no page ever kept. A test compares the two (`test_api_cache_behaviors.py`); found by a reviewer, no test of either
  side alone could see it.

## What is not covered

- The list of the players of his position, by which his ranks are worked out: kept since 1 January 2027, on its own (`../2027-01-01/FAILURE_MODES_KEPT_READS.md`).
- Players outside the ten main competitions or below the 3,000th rank, and past seasons: read as before.
- The load: 4,100 visitors in ten seconds were sent on 1 January 2027. 40 % of the players' pages had a hole; what was done of it is in the same file.
