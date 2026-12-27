# Failure modes: a page kept since before a match, opened after its end

27 December 2026. Code: `dashboard/frontend/src/services/live-first.js`, `components/LiveFirst.jsx`, and their places in `MatchDetail.jsx`
and `HomeMatchday.jsx`. Tests: `tests/live-first.test.mjs`, by the same numbers.

**Why.** The site keeps each page it has made and gives the kept copy at once, whatever its age. With few visitors that age is counted in
hours. A match page made before the kick-off and opened after the end said the hour of the match and « À venir » until its code had started
and read the base again: 6 s on a slow phone. The inline script of the live score had already received the final score by then, at 1.5 s, and
refused to write it: `GET /live/scores` keeps a match for a day after its end, with the base's own score once it has it (`handoff.py`).

**The rule.** The script writes the score of a match over too, only in a place that also has the word for it, and only a score the page
itself will show. It asks nothing before the kick-off, and nothing on a page made after the end.

| # | What could go wrong | What must happen |
|---|---|---|
| F1 | The base has the score; or only the feed | « Terminé »; or « Résultat provisoire », as the page says. Never « En direct » |
| F2 | Shoot-out, abandoned, postponed, awarded, no score | nothing written: the page says it, as before |
| F3 | The page is opened long after | the match page asks for a day after the kick-off; the home for the live window (4 h 30), past which its own code takes the match off the strip |
| F3 | The feed never ended a match | not written past the live window |
| F4 | The page's code never comes, or the phone slept on the page | a final score stays; that of a match under way still goes after 60 s |
| F5 | Any other state of the feed | written only if the page would show that same score, of a match over |
| H2 | On the home, a match to come has started since | « En direct » and its score, in the place of the hour; no pre-match shares beside a score |
| M1 | The match page was made after the end | no place, no script, no read |
| M2 | The page was made before the kick-off and is opened before it | its script asks nothing; nothing changes on screen |
| S2, S5, C4 | The live is off, the read fails or does not answer | the page ends as before |
| | A match stopped while in play, on the home | the script writes nothing; the page's code, which has the feed's answer sooner, says « Arrêté » and its score until the home is read again and drops the match (0.8 s on a phone, 0.2 s on a computer). Before, it said « En direct » there |
| | Without JavaScript | the places are `hidden`: the page as before |

## What was not done, and why

- **The home the morning after.** Its code takes a match off the strip 4 h 30 after the kick-off, until the home is read again: a score
  written then would show, go, and come back.
- **The calendar and the club page.** The calendar's places take a match under way alone, as before. The club page has no place for a score:
  its last match waits for the page's code.
- **Asking for the pages again when a match ends** (the worker, or a schedule). It would give a match page true at its first frame, but the
  home is kept by the country of the visitor's address: a robot only remakes its own country's. Hundreds of pages made a day for a few visits a week.
- **`expireTime`.** It holds for every page of the site: nearly each visit would wait for its page to be made, 0.4 to 0.5 s instead of 0.1.
- **Preloading the page's own read.** It starts when the code does, and takes 0.6 s of the 6 on a phone.
