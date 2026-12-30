# Failure modes: a match to come, whole at its first view

Written with the code (29 December 2026). Tests: `tests/coming-match.test.mjs` (CM-…), `tests/match-reads-ahead.test.mjs`, `tests/page-read.test.mjs`.

« Avant-match » waited for nine reads, that the page's code asked for once it had started. At the first visit after a publication, on a slow phone,
the forecast came 5.5 s after the tap; it now comes at 1.9 s (a copy of the production's answers, 250 ms each). The site's server now makes the same reads and puts their answers in the HTML (`server/coming-match.js`).

- **A1.** The HTML holds something else than what the page would have read: a number would change under the reader's eyes. Each value is made by the
  page's own code, under the key of the hook that shows it (CM-1).
- **A2.** An answer « none » (404) and a missing answer are two things. The first is kept as the hook keeps it, the second is left to the hook (CM-1, CM-3).
- **A3.** A read is late or refused: the page goes without it, and the browser asks it as before (CM-3). Late means 300 ms when an answer less than
  ten minutes old is kept, 1.2 s when there is none.
- **A4.** The match's own reads took most of the page's 1.8 s: the page was given up whole. The others now get the time that is left, less 0.2 s, for a
  finished match and a club too (CM-4).
- **A5.** The HTML is kept and opened after the kick-off: its forecast would pass for the live one. The values stand until the kick-off (CM-5).
- **A6.** The browser asked again for what the HTML holds: the small script that asks early now leaves it out (CM-6). A visitor makes two reads instead of
  eleven, and what the distribution keeps serves both.
- **A7.** Another match, or an API that pages a club's season otherwise: nothing more is read (CM-2).
- **A8.** The HTML grows by the two clubs' season, 36 to 101 KB on the wire. The reads it replaces weighed 55 KB, and came after the code.

**What it does not do.** Nothing here is made ahead by the calculator: the first visit after a publication still reads the base. The distribution and the
kept page answer the next visitors.
