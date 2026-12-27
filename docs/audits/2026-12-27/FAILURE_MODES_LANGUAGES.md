# Failure modes: the longer texts of a page in another language than French come late, or not at all

Written with the code (27 December 2026). Tests: `tests/details-ahead.test.mjs` (DA-1 to DA-5).

A match's, a player's and a club's pages read their labels from a file of 48 to 60 KB compressed (`public/i18n/details/<lang>.json`). Opened by its
address, a page carries it. Opened inside the site it does not: the file was asked for only once the page's code had come, and the page was drawn in
French until it was there.

- **DA-1.** The file is asked for at the tap, with the page's code. Asked for twice, it is read once.
- **DA-2.** The page being left does not read these texts: it is not told that they came, so it does not draw itself again under the finger. A list
  that does read them asks through `loadDetails`, which tells it at once, even if the file came earlier.
- **DA-3.** French asks for nothing; nor do a link to a list, to another site, or one opened in a new tab.
- **DA-4.** A lost file was never asked again: the page stayed in French for the rest of the visit. It is asked again after 1, 3, 9 and 27 seconds.
- **DA-5.** After the last try, the line's return (`online`) asks again. A page that is closed, or has its texts, asks nothing.
