# Failure modes: a club's page when a newer publication comes

27 December 2026. Code: `dashboard/frontend/src/services/club-scout.js` (`lastRead`, `fromAnswers`, `useCachedState`). Tests:
`tests/club-publication-kept.test.mjs`, by the same numbers.

**Why.** One publication is made every five minutes while matches are collected, and a page open asks for it every four. The club's
profile keeps what it works out (its league's cohort, Europe's clubs, its dossier) under the publication's name. A new one found
nothing under its own: the whole profile gave way to its grey shape while the league was read and worked out again, then was drawn
from nothing, most often the same to the letter: 0.8 to 0.9 s on a computer, 0.9 to 1.1 s on a slow phone, at each publication.

**The rule.** What is on screen stays until the newer figures are there. The API is asked at each publication as before: it alone knows
whether anything changed. Its answers carry the version of what they hold; the same versions give what was already worked out.

| # | What could go wrong | What must happen |
|---|---|---|
| K1 | The publication changes nothing of the club, its league or Europe | nothing goes grey; the reads are made (304), nothing is worked out again |
| K2 | It changes the club, its league's matches, its points taken, or Europe's levels | the old figures stay while they are read, then the new ones, at the time they came before |
| K3 | An answer without a version (an older API, a league read club by club) | worked out each time, as before |
| K4 | A second publication comes while the first is read | the figures on screen stay (they are let go only once a newer read has ended); the last publication's come |
| K5 | The newer reads fail | the figures stay, and are asked again a minute later, then each minute, or at the next publication. Before: « Lecture impossible » in place of the profile |
| K6 | The first reads fail, nothing being on screen | the error and its button, as before |
| K7 | A tab that needs the club's shots and appearances | waits for them: the summary never stands for them. The detail of the publication before does |
| K8 | A link that names its publication (`?v=`) | its own figures or none; they are given to no other publication |
| | Another club, another season | the grey shape, as before: only the same club in the same season is kept |

## What was not done, and why

- **Not asking again for what was just read.** When the page's first reads and the newer publication cross, the league is asked twice in
  half a second. The second time is a 304 without a body. Taking the first answer for the newer publication's would leave old figures on
  screen when it was made just before.
- **Keeping the dossier itself.** It is built again from the club's read and the kept cohort: its coming matches depend on the hour.
- **The player's page** also greys some blocks at a publication (0.4 s on a computer). Its reads are kept elsewhere (`resources.js`).
