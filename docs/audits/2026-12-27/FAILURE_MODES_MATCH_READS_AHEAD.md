# Failure modes: « Avant-match », asked while the page loads

27 December 2026. Code: `dashboard/frontend/src/server/match-reads-ahead.js` (the addresses, the inline script),
`services/reads-ahead.js` (the page takes the answers), their call in `server/entity-route.jsx` and `services/public-api-fetch.js`.
Tests: `tests/match-reads-ahead.test.mjs`, by the same numbers.

**Why.** « Avant-match » of a match to come is drawn at once, when five reads are in (`MatchPreviewHeld.jsx`; the strip under the teams, on
every tab, waits for four of them): the forecast, the insights
(`/api/matches/{id}/preview`), the clubs' meetings, each club's season. The page's code asked for them once it had started, and the
insights, the longest of the five (0.2 to 0.8 s on 27 December, when nobody has asked lately), ninth, behind the eight reads a page sends at once.

**The rule.** The HTML of a match to come holds the five addresses. A small inline script asks for them while the page loads. The page's
code takes an answer in place of its own request, once; anything unusual is the read as before.

| # | What could go wrong | What must happen |
|---|---|---|
| U1 | An address differs from the one the page writes | the test compares them with the page's own reads: it would be asked twice |
| U2 | A match started, over, postponed, without an hour or a club; an API that pages a club's season otherwise; a link to a publication (`?v=`) | no script |
| S1 | The HTML was kept since before the match and is opened after the kick-off | the script asks nothing |
| S2 | An address with `</script>` | it cannot close the script |
| S3 | A slow phone reads an answer after the script's limit of 15 s | the answer that is in stays whole; only a read under way is cut |
| S4 | « Back » without the browser's kept page, or a tab opened again: while such a page loads, Chrome answers a read with the last visit's copy, however old | the script asks nothing, the page's code reads as before |
| S5 | A phone on a slow line: the five answers take their bytes from the page's code (code 0.2 s later, largest paint 0.3 s later, n = 4) | up to 480 px wide, the script asks nothing |
| T1 | The same address is read again later | the answer serves once, then the read is sent |
| T2 | The early read fails, is cut, takes more than 15 s, or is a minute old | the page sends its own |
| T2 | The API refuses the early read (429, 503) | the page has that answer, and waits and asks again as it does for its own |
| T3 | The component that asked goes away | the answer stays for the next one |
| T4 | A HEAD, any other address, another page of the site | as before |

## What was not done, and why

- **`<link rel="preload" as="fetch">`.** Tried first: Chrome asked the clubs' reads twice (they carry an `Accept` header). A link would also ask on a page kept since before the match.
- **The insights' query.** 700 to 830 pages of the disk in a synthetic base, none of its parts dominant: the largest, the players
  against their opponent, holds 26 to 30 %.
- **The panel in the HTML.** It would show with the page, but needs both clubs' seasons in it.
