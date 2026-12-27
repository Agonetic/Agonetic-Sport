# Failure modes: a live message draws one match, in a competition's round and in the match page's strip

27 December 2026. Code: `ScheduleRow` in `dashboard/frontend/src/components/MatchdaySchedule.jsx`, `Tile` and `Step` in
`dashboard/frontend/src/components/MatchNav.jsx`. Same idea as the calendar's rows (`docs/FAILURE_MODES_SITE_SPEED.md`, RD-6).
Tests: `tests/live-rows-one-match.test.mjs`.

**Why.** On an evening of 32 matches, a competition has up to 12 in play at once: about 18 messages a minute. Each one drew the 24 rows of
« Matchs » again, and on the match page the 13 tiles of the strip, which a phone does not even show. One row changes.

| # | What could go wrong | What must happen |
|---|---|---|
| L1 | A message for one match | that match alone is drawn again, with its new score, minute and chances |
| L2 | Several messages at once (kick-off, final whistle, return after a cut) | each match that changed is drawn, together |
| L3 | A goal taken back, the final whistle, a match that leaves the feed | the row follows: its `live` entry is another one, or none |
| L4 | The clock (every 30 s) | every row, as before: a window that closes, a feed that went silent |
| L5 | The language, the time zone, the site's data or its in-play model change | every row: they come from the site's contexts, which a kept row still reads |
| L6 | The filters of the address change | the links change: the site's data is renewed with them (`FootballContext.jsx`) |
| L7 | Another match is opened from the strip | the strip has other matches, or another current one: both are what a tile is given |

## What was not done, and why

- **Drawing no strip on a phone.** It would need the width in the code, wrong in the server's HTML. A tile kept costs nothing.
- **The rows of the round picker** (opened by a tap): 12 rows, while it is open.
