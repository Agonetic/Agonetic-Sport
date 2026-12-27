# Failure modes: a match or a tab that is there and waits 300 ms

27 December 2026. Tests: `tests/match-reveal.test.mjs`, in the same order.

React keeps a skeleton for 300 ms once it is shown, even when what it stands for is there (`FALLBACK_THROTTLE_MS`). It holds what a `<Suspense>` draws again by itself, not a draw that is asked for. Two more things made it common here: `lazy` shows its skeleton even when the file came long ago, and a part whose stylesheet is not there goes back behind its skeleton. The part's own reads start only once it is drawn, so they were 300 ms late too.

**The rule.** A part whose code comes in a file of its own is made with `codeOf` and `part` (`services/part-code.js`) and drawn in `<Apart code>` (`components/Apart.jsx`). With its code there, it is drawn at once. Otherwise a component beside the skeleton, so there only while something is waited for, asks for one draw when the code comes.

| # | What could go wrong | What must happen |
|---|---|---|
| MR-1 | The match's code is there before its figures | drawn with its figures |
| MR-2 | The code comes after the figures | drawn when it comes, once: same place in the tree, its state is kept |
| MR-3 | The code never comes | the page's error, as before; `lazy` keeps it until the page is loaded again, as before |
| MR-4 | The code was read ahead | drawn at once, without a second skeleton |
| MR-5 | A tab's code comes 60 ms after the tap | drawn then; the next time, at once |
| MR-6 | The part is locked (a plan does not open it) | its code is not asked for: only the part itself asks |
| MR-7 | The part asks for a stylesheet | read with the code, not after it; there already, read by someone else, refused: no wait; late: 300 ms at most, then React does as before |
| MR-8 | The part is long to draw | the draw is a transition, as React's own was: a tap goes first |
| MR-9 | Another tab is opened while the code is on its way | only that one is drawn |
| MR-10 | The page is left while the code is on its way | nothing is drawn, nothing fails |
| MR-11 | The code was lost while read ahead | the part asks for it again |
| MR-12 | Strict Mode; the server | drawn without the skeleton, without a warning: React's `lazy` takes a `then` that answers at once |

A part that is in the page's HTML is left to React's hydration: its boundary shows no skeleton, so nothing asks for a draw.

## What stays

- `loadPlayerProfile` in `PlayersPage.jsx` (a player opened from the players' list) and the two lines of the club's profile in `ClubsPage.jsx` keep `lazy`: #798 rewrites them. Once merged, `part` there too.
- The page opened by a change of section waits behind the router's skeleton, which is not one of these: `FAILURE_MODES_PAGE_DRAW.md`, in a pull request of its own.
- The first load of the home. Its HTML comes in pieces, and React's inline script (`$RC`) holds the second one for the same 300 ms: figures there at 0.21 s, shown at 0.51 s on a computer, 19 loads out of 20.
