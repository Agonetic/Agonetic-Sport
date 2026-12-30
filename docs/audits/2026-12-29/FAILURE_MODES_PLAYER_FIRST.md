# Failure modes: a player's page, whole at its first view

Written with the code (29 December 2026). Tests: `tests/player-first-view.test.mjs` (PF-…).

A player's page showed his figures at once, and grey lines for his ranks among the players of his position. The browser asked for the levels of Europe's
clubs once the page's code had started, then for the profiles of the players of the thirty nearest clubs: 5.2 s after the tap on a slow phone, 2.2 s on a
computer (a copy of the production's answers, 250 ms each). The site's server now makes the same ranks and puts them in the HTML (`server/player-first.js`):
1.7 s and 1.1 s, for 2 KB.

- **P1.** The ranks move under the reader's eyes when the browser's own come in. Both are made by the same functions from the same question
  (`services/player-cohort.js`), and a test compares the two drawings (PF-1, PF-7).
- **P2.** A visitor asked for other competitions: the ranks would be another question's. They carry its key, and the page drops them as soon as
  its code runs when its own differs (PF-6): the HTML is one for all, so such a visitor sees the usual ranks for a moment.
- **P3.** Under 450 minutes the page ranks nobody. Nothing is read for it, and it says so without waiting for the others (PF-2).
- **P4.** A read is late or refused: the page is made without the ranks, in its 1.8 s, and the browser asks as before (PF-3). A late answer is kept for
  the next making.
- **P5.** The HTML is kept while he plays: his ranks hold until his next match ends, twelve hours at most (PF-5).
- **P8.** Nobody has opened his page for hours, and the API is slow: what is kept is used up to six hours while his club has not played, an hour
  otherwise, and shown twelve hours at most from its reading (PF-8).
- **P6.** His club has no level, or plays among women: the same rules as the page's (PF-4).
- **P7.** Something fails here in production: `VEGA_PLAYER_FIRST=off` in the site's settings gives back the former page.

**What it does not do.** The browser still reads the profiles when the ranks come on screen: the other views need them. His nation's
pill still comes with his career, read by the browser: 5.2 s on a slow phone, as before.
