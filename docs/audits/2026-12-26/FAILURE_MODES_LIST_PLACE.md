# A list keeps its page on « back » (26 December 2026)

The page of the players, of the power ranking and of the nations, and the players' order, lived in the page's component: gone with it. `useEntryState` (`hooks/useEntryState.js`) also writes them in the tab's history, beside the address.

- **LP-1. The page's HTML.** Made without the history: the place is read once the page has hydrated, never before.
- **LP-2. The router.** It writes its own state in the same entry. Ours is written with everything the entry holds, and a filter that changes the address hands the places over (`keptState`).
- **LP-3. A place of another list.** The players' page carries its query, a board its scope and its season: with another filter or season, page 1.
- **LP-4. A new publication meanwhile.** The players' page is asked for with the publication it was read in. If that one has expired (409), the same page is read again in the new one, as when a visitor turns a page.
- **LP-5. The browser refuses to write** (Safari, 100 times in a row). The page on screen keeps its place; « back » shows page 1, as before.
- **LP-6. A player's detail opened in the ranking** is not reopened: only the page and the row are kept.
- **Not covered:** the clubs' list in « Toutes », a club's filter in a league's matches, a nation's own list of matches.
