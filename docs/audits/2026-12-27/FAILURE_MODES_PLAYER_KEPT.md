# Failure modes: a player's or a competition's page when a newer publication comes

27 December 2026. Code: `dashboard/frontend/src/services/resources.js` (`useResource`, option `publication`) and the reads that give it.
Tests: `tests/player-publication-kept.test.mjs`, by the same numbers.

**Why.** One publication is made every five minutes while matches are collected, and a page open asks for it every four. Many blocks keep
their read under a key that names the publication. A new one found nothing under its own key: the block went grey or lost its figures while
the same answer was asked again, most often « unchanged » (304), then came back the same to the letter. On a player's page: his nation and
playing time on every tab, his coming matches, his career, his season's table. On a competition's: the form, expected points and forecast
columns of the table.

**The rule.** What is on screen stays until the newer answer is there. The API is asked at each publication as before. The home, the lists
and a player's comparison group did so already (`useCompactRead`); the club's profile does since `FAILURE_MODES_CLUB_KEPT.md`.

| # | What could go wrong | What must happen |
|---|---|---|
| P1 | The publication changes nothing of the block | nothing goes grey; one read, as before |
| P2 | It changes the block | the old figure stays while it is read, then the new one, at the time it came before |
| P3 | Another player, season, club or competition | the grey shape, as before: only the same key but for its publication is kept |
| P4 | A second publication comes while the first is read | the figure on screen stays, then the last publication's |
| P5 | The newer read fails | the figure stays, asked again a minute later, then each minute, at the next publication, or when the page is looked at again. Before: an error in place of the block |
| P6 | The first read fails, nothing being on screen | the error and its button, as before |
| P7 | A link that names its publication (`?v=`) | its own figure or none |
| P8 | The career, which asks once it is near the screen, is off it | nothing is asked, as before; what it showed stays |
| P9 | A read whose key names no publication | as before |

For the time of the read (0.2 to 0.6 s), a block may show the publication before beside one that shows the new one. The playing time counts
the matches of the club's calendar: a match that only the player's rows have yet is left out until the calendar comes.

## What was not done, and why

- **The comparison radar.** It waits for Europe's levels, read by `club-scout.js`: the club's change (`useCachedState`) keeps it too.
- **The match page.** It holds the publication it was opened with: nothing goes grey.
- **Working out nothing when the answer is the same.** The season's rows are a new object at each publication, and every block follows them.
