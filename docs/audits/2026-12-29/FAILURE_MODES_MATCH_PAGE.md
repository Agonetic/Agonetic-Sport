# Failure modes: a finished match's page, made once instead of at each visit

Written with the code (29 December 2026). Tests: `backend/api/test/match-page.test.mjs` (MP-…), `match-pages.test.mjs` (MK-C…, MK-D…),
`backend/tests/test_match_pages.py` (MK-E…), `tests/match-page-reads.test.mjs` (PR-…).

A finished match's page read thirteen addresses once its code had started: 0.6 s of the base in all for a match nobody had opened. The read API
answers 32 reads at a time. On 29 December, 2,270 visitors in ten seconds had one read in five refused, and parts of their pages stayed empty.

**The rule.** One address gives the thirteen answers (A). The page asks it before anything else, and the site's server puts it in the HTML (B). The
calculator has that answer made once, when the match's data arrive or change, and keeps it (C to E). Each step falls back on the one before: without
the row, the answer is read live; without the answer, each part is asked at its own address, as before.

## A. One answer for the page (`/api/matches/{id}/page`)

- **A1.** Paid data in an answer that everyone can read. The parts are the free addresses alone; a test asks each one's plan (MP-1). What a plan
  reserves is still asked at its own address, where the distribution checks the visitor.
- **A2.** A part that differs from its own address. Each one is made by the handler's own answer to that address, and a test compares them on every
  match of the test base (MP-2, MP-5).
- **A3.** A part that fails. It is left out, the page asks it itself, and the answer is kept 15 s only (MP-3). A 404 is a fact and is kept as one.
- **A4.** A match to come or being played. Its parts change each at its own pace: 404, after one read (MP-4).

## B. The page and its server

- **B1.** The answer is late, refused, or not JSON: each reader stops waiting and asks its own address (PR tests).
- **B2.** A reader who leaves the page waits for nothing more: its signal is looked at first.
- **B3.** An API or a site older than the other. The site asks the address only when the manifest says the API has it (`matchPage`).
- **B4.** The HTML waits for the answer 300 ms at most, 1 s when it has nothing else to show. Past that it goes without it, and the browser asks.
- **B5.** The HTML grows by the match's data: 281 to about 365 KB, 48 to about 68 KB on the wire.
- **B6.** A browser can hand the HTML a stale copy while checking it in the background. At first use, validate an expired public match once
  for all its readers, including the ones queued before the answer. If the check fails or takes more than a second, the individual addresses
  take over. A later correction, a private answer and a player changing season keep their own freshness rules (PR-11, PR-12).

## C. What is kept, and when it is served

- **C1.** Anyone could ask for a page past the distribution's copy. The worker's address is behind the status page's key, and reads nothing without
  it (MK-C1).
- **C2.** The kept answer differs from the live one. It is the live one: same bytes, tag and lifetime, one statement; a visitor who holds it makes
  the base read no body (MK-C2). `X-Vega-Home: kept`, and `kept` in the logs, tell it apart.
- **C3.** A correction that a kept page hides. The view gives a row only while the match's revision and version are those read before the page was
  made: a score, an event or a statistic corrected is read live at once (MK-C3), and the page is made again within a minute or so.
- **C4.** The base refuses the row, has no such table (the API can be deployed first), or the body does not open: the read is live (MK-C4).
- **C5.** A page made while the match's data are still arriving, or without one of its parts, is not kept (MK-C5).
- **C6.** The API's code changes what a part holds. The row carries its shape's number, `MATCH_PAGE_FORM`, and another number is read live. A test
  takes the names of every field of the test base's pages and fails when they move without it (MK-C6). **It does not see a value computed
  otherwise under the same name**: raise the number by hand then, or the old value stays up to 30 days.

## D. What makes a page due

- **D1.** No row, another revision, version or shape, or an age: a quarter of its match's, six hours at least, thirty days at most (MK-D1).
- **D2.** What no revision counts: names, crests, photos, grades, own xG, videos. The worker reads their digest again, the last three days' matches
  every minute and the others in turn, all of them in about half an hour. **Until then the page shows the former value.** The grades count as they are
  shown: the night's computation moves nearly all of them, by less than what is read (MK-D2).
- **D3.** What nothing tells: an absence learnt after the match, a stadium's name. The page shows it when its age makes it due.
- **D4.** Matches older than two years, and those without a kick-off time, have no row: they are read live. The rows of matches that leave the two
  years go by themselves.
- **D5.** Two workers cross during a Deploy: a row never goes back in time (MK-D3).

## E. What it costs, and what a failure costs

- **E1.** The first time, and after each new shape, every page is made: one every two or three seconds, about ten hours, a fifth of one of the base's two
  processors. The latest matches come first (MK-E1), and a match that ends or changes passes before the rest (MK-E2).
- **E2.** Afterwards, one short look a minute, and one page every ten minutes when nothing is due, to learn of a new shape (MK-E3).
- **E3.** A small league whose events never come: asked after 10, 20, 40 minutes and so on, and within a minute when they do (MK-E4).
- **E4.** The API fails: two minutes without a question, then four, up to thirty; four refusals in fifteen minutes at most, of the 25 that raise the alarm
  (MK-E5). One match that always fails is set aside alone (MK-E6, MK-E7).
- **E5.** The calculator is busy for minutes on a season: a match that just ended is read live meanwhile, behind the distribution's copy.
- **E6.** The room: 23 KB a match, about 140 MB a season.
- **E7.** Off without the worker's two settings, which it already has (MK-E10). To stop it: `TRUNCATE agg.match_pages` after the worker is off; every page is
  then read live.

## F. What still changed after the first view

On the site in service, 29 December 2026, on a slowed phone: the page was whole at 1.2 to 2.1 s, and its text still changed at 4 to 6 s, once the code
was there. All of it was in the page already. Tests: `tests/match-first-view.test.mjs`.

- **LD-1. The round.** It was read from the season's list. The match says it itself: it is written at once, by the function that names the list's
  rounds, and the list only adds the picker. Where a league phase's rows are named in two ways, « 3ᵉ journée » can still become « Phase de ligue ·
  3ᵉ journée ». A match without a round's name keeps the list's week.
- **LD-2. Field tilt, entries in the box, xT.** Public, and in the page, but asked for only once the visitor's plan was known. They are drawn from
  the page's own data meanwhile, and until a plan's own read is there; nothing reserved is in them.
- **LD-3. The block under the summary** went away for 0.1 to 0.3 s, then came back: its code was in a file of its own, and React drops what the
  server drew when the page is drawn again before that file has come. It is with the page's code now, 4 KB more for a match to come or in play.

## What is not covered

- The load itself: no production load was run on this version. The figures of the crowd come from a simulation with the measured cost of a kept read.
- The clubs', players' and competitions' pages, still made at each visit.
