# The clubs page of a reader who saved clubs keeps still

The HTML of `/clubs` holds the directory, the same for everyone. A reader who saved a club gets their own list in its place once the page's code runs. On a phone, a list of a few clubs is shorter than the screen: the footer came up into it (layout shift 0.46 with one club; good is under 0.1). The page now keeps the height of the screen there, as the pages that load do, and the footer waits below.

- **CS-1. The footer comes up.** The page opened from its HTML that shows the reader's own list (`clubs-kept`) is at least as tall as the screen, on a screen up to 600 px wide.
- **CS-2. A blank space for someone else.** The directory, another view, a club's page, and the list reached from another page of the site are as before: there, nothing was drawn in its place.
- **CS-6. A tablet, a phone on its side.** Nothing jumps there: the footer is low (105 px, 445 on a phone) and already stands at the bottom of the screen, or below it. Held on a tablet (820 × 1106), the footer left the screen for nothing, and the shift went from 0.008 to 0.025: no hold beyond 600 px.
- **CS-7. A club opened from a table** (`clubLeague`, `clubSeason`, `clubTeam`) by a reader with saved clubs is a club's page, not their list: no hold.
- **CS-3. A long list** is taller than the screen, and on a computer the directory's first rows already end where the footer stands: nothing to hold.
- **CS-4. The mark of the page's script is not needed** (`data-own-clubs`): a page made without its first rows has none, and moved all the same.
- **CS-5. The reader takes their last club away**, or opens another view: the page takes that view's own height.

Test: `tests/clubs-steady.test.mjs`. What a test cannot see without a browser, the shift itself, was measured: the pull request gives the figures.
