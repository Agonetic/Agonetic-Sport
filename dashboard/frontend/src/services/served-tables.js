/**
 * The leagues whose table /api/standings serves: the keys of sportscore-standings.js, which also holds the source's own
 * names for them. A page only asks whether a league has one, so the names stay out of the browser's chunks.
 * Test: tests/sportscore-standings.test.mjs.
 */
const LEAGUES = new Set(
  "0275VP 0aEfof 0ahLw8 0ALvwF 0bfbkO 0eg6C9 0ErfuF 0F4I4F 0jy5yE 0kSJLz 0Lpz1f 0S1uaf 0uqFK8 16Sq13 1BFfna 1D8Xrl 1dmt9H 1eJSA7 1Isor4 1LMdEO 1pQOHK 1TTHxD 1W6idJ 1XLtP0 1xXulJ 214sqK 2L6d1F 2Mh0jT 2tFk9k 2WZ2tt 2xBPKk 38d9HA 3Ci5Cg 3FJFUl 3hvsne 3kyHLd 3qUkB8 3UiOcj 3v84VE 3wr44B 3xwVF2 3yVUAO 3zsMpo 45VZuL 47077Y 49KZaB 49Zmno 4auCPk 4d6Bwl 4DWyTT 4H43wr 4MPd7x 4MU9Yh 4QexZg 4V6jPs 4WFCIZ MLS27S v0000260 v0000265 v0000267 v0000270 v0000308 v0000312 v0000332 v0000344".split(
    " ",
  ),
);
export const hasServedTable = (league) => LEAGUES.has(league?.slice(2));
