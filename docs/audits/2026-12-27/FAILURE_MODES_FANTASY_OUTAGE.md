# Failure modes: a fantasy team read while the site's search is down

27 December 2026. Code: `dashboard/frontend/src/server/fantasy-sync.js` (`searchHealth`, `searchVega`, `matchRoster`,
`searchUnavailable`). Tests: `tests/fantasy-search-down.test.mjs`, by the same numbers.

**Why.** An import asks the site's own search for each player, up to four times, then for each club: 26 searches for a team of 15, 62
for a pasted list of 30, four at once. A search that failed counted as « nobody by that name ». With the search silent, each of these
questions waited its 10 s: two minutes for a team of 15, then « 0 of 15 » in place of the team the visitor had. « Refresh » also took
the team's list out of the account; the refresh in the background, every 6 hours, kept the empty team until the next one.

**The rule.** « Not found » is said only by a search that answered. Four failures in a row, and more than 5 s lost: the roster stops
asking, those still waiting included. When it stopped, when the last four failed, or when none answered, the import says
`UPSTREAM_UNAVAILABLE`, as it does when the game itself is down: the page keeps the team, shows its usual message, and the background
refresh tries again after 15 minutes.

| # | What could go wrong | What must happen |
|---|---|---|
| 1 | The search never answers | one wait of 10 s and at most 7 searches, for any game and any list. Before: 96 to 160 s, 46 to 59 searches |
| 2 | It refuses at once (503, 429) | the same error, never a team without its players; the next import, once it is back, is whole |
| 3 | It goes down half way | the same error: what was found so far is not the whole team |
| 4 | One name fails, or the API refuses one (400) | the others as before, to the byte: that name alone is not found |
| 4b | Neither the page nor the API gives the season | the same error: no name can be looked up. Before: « 0 of 15 » in place of the team |
| 5 | A club's search fails | the club is left empty this time, as before, and asked again by the next import. Before: kept empty for 15 minutes |
| 6 | A rival is opened while the search is down | his team is shown, as before: it is compared by the game's own ids. It is not kept: the next opening reads it again |
| 7 | Fantrax: its lists of players cannot be read | the same error. Before: an empty team, « 0 of 0 », in place of the saved one |
| | A search answers slowly, but answers | nothing changes: any answer puts the count of failures back to zero |

## What was not done, and why

- **Asking more than four at once.** An import would be shorter, but the searches fall on the small database together.
- **Asking the three Fantrax lists together**, and the rounds of Cartola: a silent game still costs 10 s for each question in a row (20 s
  for Premier League, 30 s for Fantrax, 40 s for Cartola). It would triple what is downloaded from Fantrax when all is well.
- **A team in which one or two searches failed** still loses these players until the next refresh, as before.
