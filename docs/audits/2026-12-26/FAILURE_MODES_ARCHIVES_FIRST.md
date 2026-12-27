# Failure modes: the archives come with their first list

Written on 26 December 2026. Tests: `tests/archives-first-list.test.mjs` (the numbers in the names).

The HTML of `/archives` had the seasons and a grey block: the first list waited for the page's code. It now holds the list the page opens on, the first page of the latest season (`readOpeningArchive`, `server/directory-bootstrap.js`), under the key the browser reads (`services/archive-read.js`).

| # | What could go wrong | What must happen |
|---|---|---|
| AF1 | The server and the browser name the list differently: it is in the HTML and read again, or another season shows first | one place writes the address and the key; the season is the first of the same list of seasons |
| AF2 | The hosting serves a page made days ago | after a day the list is hidden before it is drawn, then read, as before. It does not come back when the code runs, not even if that read fails (`previous` leaves out what only the hydration saw). Younger than that, it is read again behind it as soon as the code runs, once it is five minutes old |
| AF3 | The API is down or late when the page is made, or the list is empty | the page as it was before: the seasons, the grey block, the browser reads. The list never costs the page its seasons: the page's one deadline (1.6 s) cuts it alone |
| AF4 | No seasons either | nothing more is asked |
| AF5 | The address asks for another season, competition, search, page, match or publication | the list is hidden before it is drawn (`IfOld`, `asks`): the visitor sees the grey block, then theirs, as before |
| AF6 | Once the code runs, that visitor sees the HTML's list for the quarter of a second a search waits to settle | the address's own list starts afresh |

These addresses also raised React's error 418 on `main` (the HTML was made without the query, the browser drew with it) and the page was drawn twice. It now hydrates as its HTML was made, like the other static pages (GH #439).
