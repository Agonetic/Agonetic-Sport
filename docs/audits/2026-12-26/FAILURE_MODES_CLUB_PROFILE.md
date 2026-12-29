# Failure modes: a club's page comes with its rank, its tabs and its first card

Written on 26 December 2026. Tests: `tests/club-first-view.test.mjs` and `tests/club-first-steady.test.mjs` (the numbers in the names).

The HTML of `/clubs?id=…` had the name and six figures. The league rank, the tabs and the first card waited for the page's code, then for four reads. The server now ranks the league and Europe's clubs with the page's own code (`server/club-first.js`, `services/club-scout.js`) and sends only what the first tab draws (`clubFirst`, 1 to 2 KB compressed), under `club-first:<season>:<club>`.

| # | What could go wrong | What must happen |
|---|---|---|
| CP-1 | The HTML says another figure than the page does once it has read | same text and same elements, points taken off included |
| CP-2 | The tabs or the card are drawn again when the reads come | the profile is drawn once, on what was sent, and keeps its elements |
| CP-3 | A league, Europe or the points taken off are refused, or not kept from an earlier page | today's page, in time. The read ends behind the page, the next making has it |
| CP-4 | The page's one deadline (1.8 s) comes near | the page is made without the first card, 0.2 s before the deadline |
| CP-5 | The hosting serves a page made before a match of the league | past the end of any match of the league, or 12 h, the rank and the card are grey before they are drawn; the club's own figures stay until its own next match |
| CP-6 | The address asks for another tab (`clubView=`) or for the values (`#values`) | the tabs or the card are grey before they are drawn, in the same room; the visitor never sees the first tab |
| CP-7 | Europe's clubs are read before the league, for a club that is not one of them | what was sent stays until the club itself is read |
| CP-8 | A women's club: Europe's list is men's | read against its own league, in the HTML too |
| CP-9 | The visitor's season is another, or the read is another club's | nothing of it is shown |
| CP-10 | The country of every club (45 KB, 13 KB compressed) was in the page, for nothing | not sent; the clubs' list reads it when it is opened |
| CP-11 | The visitor opens another tab before Europe's clubs are read: « Statistiques » showed the league's figures under « Europe » | « Lecture de l'Europe… » as before, until they are read |
| CP-12 | A page kept too long: « Compare with » went « Europe », « Lecture de l'Europe… », « Europe » while all was grey | the name stays |
| CP-13 | The API publishes again while the page is open: what the server sent came back over newer figures | what was sent is shown once, never after a read |
| CP-14 | A ranking asked for by a tap before the reads | it opens with them; not over another tab chosen since |
| CP-15 | The first view must be taken away without a new version of the code | `VEGA_CLUB_FIRST=off` in the site's settings, then the same version published again: the page is made as before |
| CP-16 | After each publication of the site, a club's first visitor got a page without its rank or its card, which came once the page's code had started and read the same addresses: 5.3 s on a slow phone, 2.2 s on a computer (29 December, 250 ms a read) | the page waits for them, 1.2 s at most, once per page and publication: 2.1 s and 1.5 s. Later than that, today's page |
| CP-17 | What is kept was used only once the API had been late | used at once, an hour old at most (CP-20: longer while nobody has played) |
| CP-18 | « Made again » was read from the club's own answer, which outlives a publication of the site | a mark per page and per publication (`madeBefore`, `VERCEL_DEPLOYMENT_ID`): made again, a page prefers the API's answer to the one kept; without this variable, what is kept comes first |
| CP-19 | The league kept is older than the club's own read: a place that lacks its last match, beside figures that count it | today's page |
| CP-20 | A club not opened for hours: what is kept was over an hour old, so refused, and the API's first answers come too late: the page went without its rank and its card (29 December in the evening, on the site in service, a club and a player out of six pages) | what is kept is used up to six hours, as long as no match of the league has ended or been counted since it was read; past a match, an hour as before. The place is shown twelve hours at most from that reading, not from the page's making. An API at 1.5 s a read still leaves today's page |

A league or Europe's clubs that the API answers too late, or refuses, give today's page for a minute or more, until the page is made again.
