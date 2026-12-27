# Failure modes: the « Forme » filter of the players page

Written with the code (26 December 2026). Tests: `backend/api/test/player-form.test.mjs`, `tests/player-form-lists.test.mjs`.

- **PF1. Playing time, one reading** (`/api/player-form`, list `minutes`). Every appearance of 150 days was kept aside, sorted for each player's
  latest club, then ten rows were made for each player, played or not, and sorted again (27 MB of temporary files over every competition). The
  appearances are now added up by player and club as they come; the ten matches are written out for the players of the page alone. What could go wrong:
  - A player who changed clubs: left out as before when he played for another club since the first of his club's ten matches. A player kept has thus
    no later club, so his latest club is no longer looked for.
  - Two clubs on the same day: both sums exist, each one rules the other out, as before.
  - A match missed: 0 in the ten, from the look-up that finds no row. A match with 0 minutes: the same 0.
  - A club with fewer than ten finished matches: left out, as before.
- **PF2. Rises and falls** (list `grades`). The ten marks were sorted again for each player, in the reverse order of the window. They are now taken in
  the window's own order and turned round in the code. The return from an injury is asked for the players of the page, not for all who qualify.
- **PF3. One list at a time** (`list=grades` or `list=minutes`). The page shows one list and waited for both, read one after the other on the API's
  single connection. It now asks for the one it shows, then for the other once the first is there. What could go wrong:
  - The site online before the API: `list` is refused (400), and the former address is asked, which gives everything. One short request more.
  - A page still open from before: the former address answers as it did, byte for byte.
  - The first list refused or lost: its message and its retry as before; the other list is not asked for until the first is there.
  - The second list refused: nothing shows; it is asked for again when the reader chooses it.
  - An unknown value, or an empty one: 400.
