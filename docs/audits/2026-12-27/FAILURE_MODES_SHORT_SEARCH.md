# Failure modes: the first letters of a name typed in the directory

Written with the code (27 December 2026). Tests: PL7 and PL8 in `backend/api/test/directory-search-season.test.mjs`.

The players page sends the text 180 ms after the last key, from the first letter. « ke » in the directory's eleven leagues read the name, the photo,
the public id and the clubs of all their players (some 6,000), one by one, to show twelve. « san », three letters, found its players by the
indexes, everywhere, then read the season's rows of each of them.

- **PL7a. Nobody lost.** One or two letters without a space lie in one field: a name, an alias, a club, a competition. The names of the chosen
  leagues' players are compared as before (`foldSql`); clubs and competitions as for a longer word. The club of a player who did not play is
  that of his latest match, as before.
- **PL7b. A letter everyone has.** The leagues' rows are walked once and the players found kept in a hashed list (`IS TRUE`), never joined.
- **PL7c. Nothing known of the tables** (a season that begins). Tried with nested loops first: with two leagues, « la » made a step of
  1,025,658 rows for 6,008. The statement keeps the plan of a text in chosen leagues, without them (B7, PL7).
  One league: the page's clubs are read again for each of its players (212,808 rows in the test), with or without a text, as before.
- **PL7d. The names read one by one.** The planner expects ten players from a list it has not read, and takes them from the index one after the
  other. `OR player_id=0`, which nobody has, leaves it a bitmap: pages asked for ahead, in groups. If a later PostgreSQL plans it
  otherwise, the answers stay the same and the names cost what they did.
- **PL7e. By goals or assists, a player with some and no known minutes.** With a text, he came first; he is now where the list without a
  text puts him. The calculator cannot write such a row (it sums goals, assists and their
  minutes over the matches with minutes alone); a synthetic base had some.
- **What does not change.** Every competition at once, a position, a group or clubs chosen, a whole selection, filters on the matches, several words.
- **PL8. A longer word few people have.** The walk of the chosen leagues suits « san », which 2,300 players have, 58 of them there. For « haaland »
  it read more than the players themselves, and by goals, whose numbers are out of the covering index, every row of the leagues: 0.17 s of
  disk became 0.55 s in eleven leagues. The players found are counted first: up to 10 for each league chosen (`FEW_FOUND`), they are asked for one by one, as before this change;
  for more, the leagues are walked. One of the two reads runs, never both.

What gets slower: nothing measured beyond 0.03 s, in memory or from disk.
