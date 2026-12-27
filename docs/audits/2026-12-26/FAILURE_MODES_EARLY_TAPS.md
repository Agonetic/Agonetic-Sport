# Failure modes: a tap made before the page's code runs

Written with the code (26 December 2026). Script: `dashboard/frontend/src/services/early-tap.js`, in the head of every page
(`app/(locale)/loc/[lang]/layout.jsx`). Tests: `tests/early-tap.test.mjs` (ET-1 to ET-11).

The server draws a page's tabs, options and pickers 3 to 4.5 s before a slow phone has their code. Links answer meanwhile, for the browser
follows them. A button did not, and never did: the tap was lost, not late.

**What React does with such a click** (19.3, read in its code and seen in the tests). Before it starts, it hears nothing. Once started, a
click on a part still waiting for its code makes it try that part at once; if the code is not there it stops the click on its way down and
keeps nothing. It gives back only the pointer's and the focus's moves, and a form's `action`. Never a click.

**What the script does.** It keeps the last tap, looks at the button every 50 ms, and makes the same click on it once React has it. React has it
when the tag carries React's props **and** the click comes down to it: a click that React stops on the way was not taken, and is made again later,
less and less often.

- **ET-1.** The tap is answered once, as it was made (a finger, a mouse, or a key: the same `detail`). A tap on a live button is the button's
  alone: nothing is kept.
- **ET-2.** Only a part of the page is late: the tap waits for that part.
- **ET-3.** An impatient visitor taps twice: one click, so that a fold does not open and close. Two buttons one after the other: the last one.
- **ET-4.** The visitor taps again once the button is live: that tap is the answer, the kept one is dropped.
- **ET-5.** The button is no longer the one tapped. The home and a player's page draw parts of theirs anew at the start (14 of 23 and 22 of 39
  buttons on a phone): the tap goes to the button with the same name in the same group, if there was one alone in the whole page before and
  there is one alone after. Two of them, one out of sight, or none, or the same tag under another name: the tap is lost. What follows « : » in a picker's
  name, or a number in brackets at the end (« Live (5) »), is its value, not its name.
- **ET-6.** What was asked is there already (a remembered choice was put back at the start), the visitor scrolled the button away or moved by a
  quarter of the window (a page's tabs stay stuck to the top while it is read far below: the page changed under the reader), tapped or
  typed elsewhere, went back, left the page (a browser may keep it whole for the back button), a link led to another page or another club
  meanwhile, a window opened over the page, or ten seconds went by: nothing.
- **ET-7.** Never replayed: a link and a field (the browser's own), a form's button (the browser sends the form: the clubs' first rows), a
  favourite, a button that shows no state (`aria-selected`, `-pressed`, `-expanded`, `-haspopup`). The favourite and « Compare » are also drawn
  off by the server: a tap on them makes no click. On the real site the server draws no button of its own for signing in, the account or the cookie
  bar; of the plans page, only the month / year switch; of the withdrawal page, its form's button.
- **ET-8.** The code never comes: some two hundred looks at one tag, then nothing.
- **ET-9.** A click made by the page's own code is not a tap.
- **ET-11.** An impatient visitor taps every half second. The kept tap is answered, and the next one, made before the answer was seen, would
  close what it opened, or fall on what opened under the finger. A tap at the same place (24 pixels), made before the next picture and a quarter
  of a second, is that same wish: it does nothing. A key, or a tap elsewhere, is never held back.
- **ET-10.** `VEGA_EARLY_TAPS=off` in the site's settings, at the next build, takes the script away.

## To know before changing something

- **A new button that writes and shows a state** (`aria-pressed`) and is drawn by the server, enabled, would be replayed once: give it
  `data-no-early-tap`.
- **React's mark on a tag** (`__reactProps$…`) is not a promise of React's. If it changes its name, taps are lost again, as before, and ET-1 fails.
- A replayed click is not the visitor's own for the browser: it opens no window, copies nothing, shares nothing. No button with a state does.

## What stays

- Letters typed in the search field before the code are erased when it comes: 6 of 6 on a slow connection, 4 of 6 on an ordinary one. The field is
  drawn on computers only, where the wait is a third of a second on a good line.
- Buttons without a state (next page, sort a column, « All the matches ») are lost as before.
- Nothing shows that the tap was heard until it is answered.
