# Failure modes: a club's page comes with its rank, its tabs and its first card

Written on 26 December 2026. Tests: `tests/club-first-view.test.mjs` (the numbers in the names).

The HTML of `/clubs?id=…` had the name and six figures. The league rank, the tabs and the first card waited for the page's code, then for four reads. The server now ranks the league and Europe's clubs with the page's own code (`server/club-first.js`, `services/club-scout.js`) and sends only what the first tab draws (`clubFirst`, 1 to 2 KB compressed), under `club-first:<season>:<club>`.

| # | What could go wrong | What must happen |
|---|---|---|
| CP-1 | The HTML says another figure than the page does once it has read | same text and same elements, points taken off included |
| CP-2 | The tabs or the card are drawn again when the reads come | the profile is drawn once, on what was sent, and keeps its elements |
| CP-3 | A league, Europe or the points taken off are read late or refused | today's page, in time: 0.3 s are waited for at most when somebody may be waiting. The read ends behind the page, the next making has it |
| CP-4 | The page's one deadline (1.8 s) comes near | the page is made without the first card, 0.2 s before the deadline |
| CP-5 | The hosting serves a page made before a match of the league | past the end of any match of the league, or 12 h, the rank and the card are grey before they are drawn; the club's own figures stay until its own next match |
| CP-6 | The address asks for another tab (`clubView=`) or for the values (`#values`) | the tabs or the card are grey before they are drawn, in the same room; the visitor never sees the first tab |
| CP-7 | Europe's clubs are read before the league, for a club that is not one of them | what was sent stays until the club itself is read |
| CP-8 | A women's club: Europe's list is men's | read against its own league, in the HTML too |
| CP-9 | The visitor's season is another, or the read is another club's | nothing of it is shown |
| CP-10 | The country of every club (45 KB, 13 KB compressed) was in the page, for nothing | not sent; the clubs' list reads it when it is opened |

A page made for a club whose league nobody has read yet may be today's page once: its first visitor waits as before.
