# Failure modes: what is typed, and buttons without a state, before the page's code runs

Written with the code (26 December 2026). Script: `dashboard/frontend/src/services/early-tap.js`, the one of
`FAILURE_MODES_EARLY_TAPS.md`, whose rules (ET-1 to ET-11) hold for every button. Tests: `tests/early-input.test.mjs` (EI-1 to EI-8).

**What React does with letters typed early** (19.3, read in its code and seen in the tests). It takes the field over with its letters and says
nothing; then, as soon as the component is drawn again (all of ours are, at the start), it writes its own idea of the field: empty.

**What the script does.** From the first early letter, the page's writings into that field are held off as long as they are what the server drew.
When React has the field, the script sets React's own last known value back to the server's (the same held-off writing) and sends an `input`
event: React hears the letters as typed now. The field itself is never written, so a word being composed by a phone's keyboard goes on.

- **EI-1.** Letters typed before, or across, the take-over are all there, once, with the caret where it was. Nothing is written in the field.
- **EI-2.** React stops the event on its way (the part is not ready): told again every 50 ms, for ten seconds. Code that comes later: its own writing,
  held off, is what tells. Code that never comes: the letters stay, nothing runs.
- **EI-3.** The field drawn anew: the only one of its name gets the letters. Two of them, or one already typed in: none.
- **EI-4.** Another page or another club meanwhile; a field that opens a list (`role=combobox`, the site's search) that the visitor left; letters taken
  back; the page writes something else in it (a remembered filter): the letters go, as before.
- **EI-5.** Only `text`, `search` and `email` fields. No password. Not in a window, nor under `data-no-early-tap`. A form is not sent.
- **EI-6.** A button without a state (next page, sort, « All the matches ») follows ET-1 to ET-11. What is written around it stands for its state: if
  that changed, nothing. Not its numbers: a taller window shows « 1–13 / 200 » where the server wrote « 1–12 / 200 ».
- **EI-7.** On the pages where one pays, signs in or out, or sends a statement (`/offres`, `/compte`, `/connexion`, `/retractation`, `/rapport`), a button
  without a state is never kept.
- **EI-8.** Every file that pays, signs out, sends, copies or opens another site is listed in the test with the reason why an early tap cannot do it. A new
  one fails the test until it says so. Copying needs the visitor's own click: the two buttons that copy a link carry `data-no-early-tap`.

## What stays

- A button the server draws disabled (favourite, « Compare », some filters) hears no tap: lost as before.
- A match's time in the calendar is a link: tapped early, the browser opens the match; later, a window with its card.
- Enter in the page number of a ranking, before the code: the browser sends that small form itself and the page is read again, as before.
