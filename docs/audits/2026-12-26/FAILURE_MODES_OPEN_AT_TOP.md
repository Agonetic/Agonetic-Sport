# An item opened from its list starts at its top (26 December 2026)

`/nations` and `/nations?id=…` are one page for the router, as `/archives` and `/archives?m=…`: a link from one to the other scrolled to no top, and the item opened where the list was. `useItemTop` (`hooks/useItemTop.js`) goes to the top.

- **IT-1. Back and forward.** The browser puts its own place back. `popstate` notes the page it returns to, and the hook leaves that one alone.
- **IT-2. A page opened from outside, or read again.** The hook's first reading has no page before it: nothing moves, a reload keeps its place.
- **IT-3. A filter, a tab, a season.** Same page for `pageIdentity`: nothing moves.
- **IT-4. An item left for another item of the same kind.** Not touched: the scroll stays as it did.
