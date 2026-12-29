# Failure modes: a page that is there and waits 300 ms behind its skeleton

27 December 2026. Tests: `tests/page-draw.test.mjs`, in the same order.

A page opened from another shows its skeleton (`loading.jsx`) until its code is there. React then prepares the page at once, but keeps it behind the skeleton until that one has been on screen for 300 ms (`FALLBACK_THROTTLE_MS`). It keeps what a `<Suspense>` draws again by itself, not a draw that is asked for.

**The rule.** That boundary is the router's: neither Next nor React says when the page behind it has come. The page does: `Layout.jsx`, the frame of the pages, is prepared only once their code is there. It tells `components/PageDraw.jsx`, above the router, which asks for the page once, with a new element of the same page, in a transition. Without a skeleton, or behind one older than 300 ms, nothing happens and React does as before.

| # | What could go wrong | What must happen |
|---|---|---|
| PD-1 | The page's code comes 100 ms after its skeleton | drawn then, once |
| PD-2 | It takes longer than 300 ms | nothing is asked; React as before, and the skeleton is not drawn again |
| PD-3 | The page is long to draw, the phone slow | a tap or a letter goes first (a transition), and the draw begins again once at most |
| PD-4 | Another page is opened during the skeleton | that one is drawn; the first never |
| PD-5 | A page is open | neither drawn again nor its effects run again |
| PD-6 | The page fails | the site's error, once |
| PD-7 | The pages are not one element | drawn as they came; nothing is asked |
| PD-8 | A skeleton outside of the pages (first load) | asks for nothing |
| PD-9 | The skeleton is left before its page came | nothing goes on |
| PD-10 | The page still misses something (code, styles) once it is prepared | asked for once for each skeleton, then left to React: no loop |
| PD-11 | A page without that frame (terms, sign-in, plans) | React as before |

## The calendar's skeleton

It is drawn before the calendar's styles are there, and it moved by 28 pixels in the frame where they came, just before the matches: today on about one opening in three from the home. Its thirty-six lines now come with the site's common styles, beside the other skeletons (`skeletons.css`): it has its place from the start.

The skeleton of a club and of a nation has the same fault, with a hundred lines and more in `team-pages.css`. It is left as it is: it is not more frequent with this change (16 openings out of 20 before, 2 out of 6 after).

## What was looked at and not taken

- Asking again every 32 ms while the skeleton is young (the first version of this change): eight or nine draws of the router for each change of section on a slow phone, 36 to 59 ms of its processor, for nothing: the code never comes that soon there.
- The router's own promise of the page (`LayoutRouterContext`, `InnerLayoutRouter`): not public, it changes with Next.
- `useLinkStatus`: says that the address has changed, which happens when the skeleton comes, not when it goes.
- A draw that is not a transition: the whole page in one task, during which a tap waits.
