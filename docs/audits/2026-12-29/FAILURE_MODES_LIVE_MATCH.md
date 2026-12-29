# Failure modes: the page of a match in play comes with « Direct »

Written on 29 December 2026. Tests: `tests/live-view-first.test.mjs` (the numbers in the names) and M3 in `tests/live-first.test.mjs`.

On the site in service, on a slow phone, the score of a match in play was there at 1.4 s, written by the script of `services/live-first.js`.
Its statistics, its events and its chances came at 5.1 to 6.4 s: the page's code, then the live settings, then the state. Until then the page
said « Chargement ». The server now reads the state as it makes the page and draws « Direct » with it (`server/live-match.js`). On a build
of the site used on a computer, against real answers at 150 ms a read, the view is there at 1.1 s on the same phone and at 0.3 s on a computer.

- **LV-1. HTML that is not of this minute.** The hosting makes the page again a minute after the last time, when somebody opens it: during a crowd
  the figures are a minute old, until the page's code has read the feed (5 s on a slow phone). They say the minute they are from. Two minutes
  after their reading they are not shown: a small script in the HTML puts the skeleton in their place before anything is drawn
  (`components/IfOld.jsx`), and the page goes on as before. The first visitor after a quiet moment is in that case. The score still comes from
  the script, never from the HTML: for a moment it can be ahead of the list of goals.
- **LV-2. No match in play, a live that is off, no answer, a match over.** Nothing is asked before the kick-off or after the match. Otherwise the page
  is made without the view, as before.
- **LV-3. A late feed.** The page waits 0.9 s at most, within its own 1.8 s.
- **LV-4. The view that goes away.** React sends a part whose code is not there yet back to its skeleton at the first change around it (LD-3), and a
  live page changes at once. In the page's own code, the view made the heaviest page go past its limit. Its code stays in a file of its own;
  until it has come, React holds the HTML's view as an element that it does not look into, then draws its own in its place.
- **LV-5. An address that asks for another tab.** The HTML is one for all: such a visitor sees « Direct » until the page's code runs, where the
  page said « Chargement ».
- **LV-6. The feed is told that the match is open.** `GET /live/matches/{id}` says so, and its polling follows. The page's making says it now, once a
  minute at most and only for a page that somebody asked for; a visitor who leaves before the page works, or a robot, counts then too.
- **LV-7. Something fails here in production.** `VEGA_LIVE_VIEW=off` in the site's settings, then the same version published again: the page is made
  as before.
