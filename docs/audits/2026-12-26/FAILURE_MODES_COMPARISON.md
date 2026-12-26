# Failure modes: the players a player is compared with

Written with the code (26 December 2026). Tests: `backend/api/test/players-comparison.test.mjs` (CP1, CP2), `players-rollup.test.mjs`.

`GET /api/read/players?detail=profile&whole=1&group=…&teams=…` gives a player's page the players of his role in the thirty clubs closest to
his own in level. Asked for a season nobody read lately, it took up to 2.4 s in production; asked again for another role, 0.2 to 0.4 s.

- **CP1. Who is kept is decided on the scope, not player by player.** Minutes and role are worked out for every player of these clubs (890 in
  2024/2025) to keep 40 to 230 of them. Each one's rows were looked up by his id, on a page of their own: 1.3 s for these players alone. The rows are now
  read in the order of the competitions, from two indexes that hold every column needed (215, 217). What could go wrong:
  - The planner makes the list of players a join again, and looks each one up: `IS TRUE` keeps it a hashed list (as `prefixRows`). The test counts
    the look-ups.
  - Every competition at once (`leagues=all`): walking them reads as many pages as the players do (2,807 against 3,056). Left as it was.
  - Rows changed since the last VACUUM: the index sends the read to their page too. At most 500 rows by the setting of 275, just written, so in memory.
  - Another role of the same clubs asked just after: it reads its own players from the disk, which the first read used to bring into memory for
    every role (768 pages instead of 375; the four roles together 3,096 instead of 3,703).
  - No club asked, a text searched, a filter on the matches played: other statements, not changed.
- **CP2. A profile carries no match.** Since #686 it keeps only the club of a player's first and last lines, but the public ids of their two matches were
  still read, four look-ups a player. They are read for the lists alone, which show them.

588 answers of the old code and the new are the same bytes, tag and freshness included: four seasons, six scopes, the four roles and none, with and without
clubs, three minutes thresholds, and the lists.
