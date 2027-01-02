# Failure modes: the page is there, and its skeleton stays 300 ms

27 December 2026. Code: `pageShownScript` in `dashboard/frontend/src/services/route-skeleton.js`, in the head of every page. Tests:
`tests/home-first.test.mjs`, in the same order.

**Why.** React's server sends a finished `<Suspense>` boundary apart when it weighs more than 500 bytes and the page more than 12.8 KB
(`isEligibleForOutlining`, `progressiveChunkSize`): the skeleton in the page, the content after it in `<div hidden id="S:1">`, and a script
(`$RC`) that swaps them. If a frame was drawn before that script ran, the swap waits until 300 ms after that frame, whose time it keeps in
`$RT`. Every page of ours is sent so, by two boundaries one inside the other: the layout's, around `Providers`, and the router's
(`loading.jsx`). What decides is where the browser stops to draw: the script comes 119 KB after the end of the skeleton on the home, 41 to
78 KB elsewhere. So the home was held in nearly every load on a computer, the others now and then.

**The rule.** On the wide home, the match and the player share the first screen. A timer due immediately may run
after the browser has drawn the skeleton. Let React see an unset frame time before the first visible frame so its
own animation callback can show both cards there. At 979 px or narrower the grid stacks the player below the match.
Keep the immediate task in that layout to avoid adding work to the first phone frame. Other routes, hidden tabs
and data arriving after the first frame also keep skipping the fallback delay.

A tab hidden after scheduling the frame can stop receiving animation callbacks. While that first frame is pending,
the visibility listener lets React finish the queued pairs. Its own release function empties the queue in place.
If the release function or queue is unavailable, keep the immediate timer path. Recheck these private React hooks
when upgrading the renderer. The production browser exercise is in
`tests/e2e/home-first-frame.e2e.mjs`.

| # | What could go wrong | What must happen |
|---|---|---|
| HF-1 | The page is read after a frame of its skeleton | it takes its place at once, not 300 ms later |
| HF-2 | The first frame precedes the timer | a ready match and player appear in that frame |
| HF-3 | Another React keeps that time elsewhere | nothing changes: the 300 ms come back, HF-1 is red |
| HF-4 | A page in another language | the same script in its head |
| HF-5 | The tab is hidden at the start | the document can finish without drawing a frame |
| HF-6 | The tab becomes hidden before painting | the page is ready in the background and the original nodes survive the return |
| HF-7 | The player stacks below the match | the immediate task still works at 390 and 979 px, the wide frame applies above 979 px |
| HF-8 | A different page opens on a wide screen | the calendar and its strip still appear with the immediate task |
| HF-9 | The header arrives before the player of the week on a saved wide home | the browser can wait for the end of the adjacent cards |
| HF-10 | The stream stalls in the header | the header still paints, with and without scripts |
| HF-11 | A phone or a visitor applying filters opens the home | no wait for the adjacent cards |
| HF-12 | A phone opens the home or calendar without the application bundles | the five links remain readable with solid outlines, then regain the glass effect at the same size |

A page read by pieces (a line that stalls, a server that still reads) keeps its skeleton until its hidden part is read to its end, as before.

## When the cards arrive in separate packets

The ready week points to the start of the strip in the following server segment.
A marker inside the hidden player card can arrive before the script that reveals it.
Without a strip there is no hint.
It applies only when scripts run and the columns sit side by side. The head script
releases a pending hint after 100 ms if the stream has not yet reached that marker.
This leaves the existing streaming fallback available on stalled connections.
The checks in `home-stream-release.e2e.mjs` stop the response after the header.
`mobile-navigation-paint.e2e.mjs` holds the application bundles instead.

## Other approaches considered

- **No boundary on the server.** `loading.jsx` stands above every page: it gives the skeleton of every tap. The layout's cannot go either: a
  static page that reads its address needs one above it.
- **A smaller boundary.** 12.8 KB is less than the skeleton alone.
- **An unbounded render hint.** A stalled connection could leave the reader with a blank screen.
- **Sending every card as one server segment.** The document was smaller but the phone had more to draw on its first frame.
- **The hidden part shown over the skeleton by a script of ours**, until React moves it: the same gain on a computer, but a field that had the
  focus lost it at the move, and Safari's engine drew its first frame 0.17 s later.
