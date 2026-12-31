/**
 * The leagues with an official table: the ids of sportscore-standings.js alone. That file also has the addresses the
 * tables are read at, two thirds of its weight, and the club's, the competition's and the schedule's pages ask only
 * whether a league has one. A test holds the two together (tests/sportscore-standings.test.mjs).
 */
export const OFFICIAL_LEAGUES = new Set(
  `l_0275VP l_0aEfof l_0ahLw8 l_0ALvwF l_0bfbkO l_0eg6C9 l_0ErfuF l_0F4I4F l_0jy5yE l_0kSJLz l_0Lpz1f l_0S1uaf
l_0uqFK8 l_16Sq13 l_1BFfna l_1D8Xrl l_1dmt9H l_1eJSA7 l_1Isor4 l_1LMdEO l_1pQOHK l_1TTHxD l_1W6idJ l_1XLtP0
l_1xXulJ l_214sqK l_2L6d1F l_2Mh0jT l_2tFk9k l_2WZ2tt l_2xBPKk l_38d9HA l_3Ci5Cg l_3FJFUl l_3hvsne l_3kyHLd
l_3qUkB8 l_3UiOcj l_3v84VE l_3wr44B l_3xwVF2 l_3yVUAO l_3zsMpo l_45VZuL l_47077Y l_49KZaB l_49Zmno l_4auCPk
l_4d6Bwl l_4DWyTT l_4H43wr l_4MPd7x l_4MU9Yh l_4QexZg l_4V6jPs l_4WFCIZ l_MLS27S l_v0000260 l_v0000265
l_v0000267 l_v0000270 l_v0000308 l_v0000312 l_v0000332 l_v0000344`.split(/\s/),
);
