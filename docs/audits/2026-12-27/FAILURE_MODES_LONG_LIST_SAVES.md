# Failure modes: a save of long lists sends what changed

27 December 2026. Tests: `tests/account-changes.test.mjs` (same numbers).

One star sent the whole saved document. With 4,900 favourites that is 1.47 MB: 17 s on a slow phone line, during which closing the page lost the star, because the browser's own storage had no room left for the waiting copy either.

**The rule.** From 20,000 characters on, the browser sends the contract with its long lists shortened: a run of entries that the account's list already holds is `[first, count]`. The site's account route reads the account's document, puts the whole one back together and saves it as before, with the same `If-Match`. A fingerprint of the whole lists decides: the document saved is, character for character, the one the browser would have sent, or nothing is saved.

| # | What could go wrong | What must happen |
|---|---|---|
| C1 | One star in 4,900 | a few hundred bytes leave, and they outlive the page (`keepalive`); the account holds the whole document |
| C2 | Entries added, removed, moved, edited, lists added or deleted, at random | the account holds exactly what a whole save writes, although PostgreSQL gives the keys back in another order |
| C3 | Another device wrote meanwhile, before the route's read or between its read and its save | `409 STALE`, nothing written; the browser reads, merges star by star and sends what changed in that one |
| C4 | The answer is lost, then another star | nothing twice, nothing back, nothing lost (A18, unchanged) |
| C5 | The page and the route are of two releases, or the account's lists are not those the browser means | the route refuses (`415` or `422 CHANGES_REFUSED`; a firewall on the way counts as well), the browser sends the lists whole at once, and does so until the page is reloaded |
| C6 | A short document, or an account's first save | whole, in one request, as before |
| C7 | The account API fails at the read or at the save | its answer goes back as it is; nothing is written by halves |
| C8 | A request made by hand: ranges out of the list, repeated, not numbers | `422`, nothing written; each held entry serves once at most, so a short request cannot grow a document |

What stays as it was: the account API, the database, the documents stored, the merges, the copy kept in the browser. An old tab goes on sending the whole document, and the route takes it.

What it costs: one more read of the account by the site's server at each save of a long document (never for a short one).

## Compared at random

Three devices on one account, on the real route and the real store: two with this code, one with the former code as an old tab; connections cut, answers lost, pages reopened, one save in forty answered by the former route. Four runs of 25 seconds, 592 saves: no favourite twice, none lost. A star taken off came back once; the former code alone, given the same treatment, does the same (once in four runs): a limit of A14's rule when answers are lost and others write.
