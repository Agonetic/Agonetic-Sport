# Failure modes: a long saved list no longer slows the menus around it

Written on 26 December 2026. Tests: `tests/saved-rows-skipped.test.mjs`.

On « Favoris », opening or closing a menu made the browser recalculate the styles and the paint of every saved row. It now skips the rows far from the screen, from the 41st on (`favorites.css`). Only the style sheet changes.

| # | What could go wrong | What must happen |
|---|---|---|
| SK1 | A skipped row has the wrong height, and the page jumps | the height of a row with a season is written in the rule, and the browser remembers the real one once seen |
| SK2 | A skipped row cuts the ring around a focused link | `overflow-clip-margin` leaves it room |
| SK3 | Find in page or a screen reader misses a skipped row | `content-visibility: auto` keeps both: the row stays in the document |
| SK4 | A browser without `content-visibility` | the row is drawn as before |
| SK5 | A script reads the position of every row | each skipped row is laid out alone, which takes tens of seconds with 5,000 rows (seen with our own measuring script). Nothing on the page does it |
