# Failure modes: a player's full name typed in the directory

Written with the code (27 December 2026). Test: PL6 in `backend/api/test/directory-search-season.test.mjs`.

« harry kane » in the directory's eleven leagues read the name, the photo and the public id of all their players (some 4,000), to keep
one. The players a field of whom can hold the words are now found first, by the indexes of the names, as over every competition since
25 December (`fieldPatterns`); the whole text still decides.

- **PL6a. Nobody lost.** A text can run over two fields: the end of a name and the start of a club, a club and a competition. The longest
  word is always inside one of them, so its players are kept, then compared on their whole text as before.
- **PL6b. Words a whole league has** (« premier league »). Nested loops made these worse: 0.1 s became 3 s in memory. The statement
  keeps the plan of a text, without them: clubs and competitions are worked out once, whatever the players found.
- **PL6c. Nothing known of the tables** (a season that begins). Same reason; PL5's bounds now include several words with a position, a
  score and a grade.
- **What does not change.** One or two letters, a text with clubs chosen, one word in fewer than four leagues.

What gets slower: with one or two leagues chosen, 40 to 50 ms more in memory (a full name in one league: 54 ms, then 91), and the name of a
competition reads up to 30 % more pages. A player's name reads fewer pages whatever the leagues: from disk, one league 2,365, then 1,336.
