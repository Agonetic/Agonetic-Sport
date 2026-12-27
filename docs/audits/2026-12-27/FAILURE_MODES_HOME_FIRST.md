# Failure modes: the page is there, and its skeleton stays 300 ms

27 December 2026. Code: `pageShownScript` in `dashboard/frontend/src/services/route-skeleton.js`, in the head of every page. Tests:
`tests/home-first.test.mjs`, in the same order.

**Why.** React's server sends a finished `<Suspense>` boundary apart when it weighs more than 500 bytes and the page more than 12.8 KB
(`isEligibleForOutlining`, `progressiveChunkSize`): the skeleton in the page, the content after it in `<div hidden id="S:1">`, and a script
(`$RC`) that swaps them. If a frame was drawn before that script ran, the swap waits until 300 ms after that frame, whose time it keeps in
`$RT`. Every page of ours is sent so, by two boundaries one inside the other: the layout's, around `Providers`, and the router's
(`loading.jsx`). What decides is where the browser stops to draw: the script comes 119 KB after the end of the skeleton on the home, 41 to
78 KB elsewhere. So the home was held in nearly every load on a computer, the others now and then.

**The rule.** `$RT` always answers a time long past: React's script swaps as soon as it has something to swap. The swap is React's own.

| # | What could go wrong | What must happen |
|---|---|---|
| HF-1 | The page is read after a frame of its skeleton | it takes its place at once, not 300 ms later |
| HF-2 | No frame was drawn yet | it takes its place before the first frame |
| HF-3 | Another React keeps that time elsewhere | nothing changes: the 300 ms come back, HF-1 is red |
| HF-4 | A page in another language | the same script in its head |

A page read by pieces (a line that stalls, a server that still reads) keeps its skeleton until its hidden part is read to its end, as before.

## What was not done, and why

- **No boundary on the server.** `loading.jsx` stands above every page: it gives the skeleton of every tap. The layout's cannot go either: a
  static page that reads its address needs one above it.
- **A smaller boundary.** 12.8 KB is less than the skeleton alone.
- **`<link rel="expect" blocking="render">`.** As good, but nothing at all is drawn until the page is read, for ever if the line stalls there.
- **The hidden part shown over the skeleton by a script of ours**, until React moves it: the same gain on a computer, but a field that had the
  focus lost it at the move, and Safari's engine drew its first frame 0.17 s later.
