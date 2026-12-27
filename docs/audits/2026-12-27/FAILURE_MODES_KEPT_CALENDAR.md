# Failure modes: the calendar kept since before a match

27 December 2026. Code: `dashboard/frontend/src/components/CalendarPage.jsx` (`EarlyScore`) and `calendar.css`; the script is that of
`FAILURE_MODES_STALE_MATCH.md`, unchanged. Tests: `tests/calendar-early-score.test.mjs`, by the same numbers.

**Why.** The site gives the copy it kept of the calendar at once, whatever its age. A copy made before a kick-off and opened after the end
showed the match as still to come, with its chances, until the page's code had started (4.7 s on a slow phone), then « En direct » for the
time of a read (0.3 s), then its score. The inline script of the live score had its answer at 1.4 s, but no place to write it.

| # | What could go wrong | What must happen |
|---|---|---|
| K1 | The match is over | its score and « Fin », the words the page's code writes itself, whether the base has the score or only the feed |
| K2 | The match is under way | « En direct » and its score, in the place of the dash |
| K3 | Shoot-out, abandoned, postponed, awarded, no score, live off, read refused | nothing written: the row ends as before |
| K4 | Nothing has started, or a day has passed since the last kick-off, or every match was over when the page was made | nothing asked. Without a match to wait for, no script either |
| K5 | The copy was made during the match | the final score replaces « En direct »; a live score is written once |
| K6 | The page's code starts and does not have the score yet | the score written stays in the row until the row draws it itself |
| K7 | A place not written yet | takes no room: its class gives it a `display`, which the browser's own rule for `hidden` does not beat |
| | The day has changed since the copy was made | the scores of the day drawn, then the page's code opens today |
| | Without JavaScript | the places are `hidden`: the page as before |

## What was not done, and why

- **The club page.** A copy kept past the end of the club's next match already shows its figures in grey (`server/shown-until.js`), so nothing
  on it is false: only the last result is missing from « Derniers matchs », below the first screen, for 6.3 s on a slow phone and 0.5 s on
  a computer. A row written by the script would need its crest, its letter and its expected goals.
- **Reading the club's league and Europe's clubs ahead, from the HTML.** 135 KB beside the code that shares the line: the code would come later
  by as much.
- **The home more than 4 h 30 after a kick-off.** Its code takes the match off the strip until the home is read again: a score written before would
  show, go and come back.
- **« Les matchs du moment ».** Below the first screen, and its code takes a match away at its kick-off: a score there would only be shown to
  disappear.
