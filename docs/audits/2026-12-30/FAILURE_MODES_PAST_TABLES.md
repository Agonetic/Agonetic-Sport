# Failure modes: the matches a past season's table is worked out from

Written with the code (30 December 2026). Tests: `backend/api/test/read-10x.test.mjs` (PT1, PT2).

`GET /api/standings` (and `/api/cup-snapshot?kind=standings`) checks a finished season's table against its matches, and works out the phases of a league
that splits. On the live site each such table took 640 to 870 ms on 30 December, asked one by one with no crowd (16 seasons), the second time as the first;
the same matches took 16 to 42 ms by `/api/fixtures/season`. The statement joined the edition to `api.fixtures` by a key that PostgreSQL knew only
once the edition was read: it built every match of the base, then kept 300 of them.

**The rule.** The edition is found first (`MATERIALIZED`), and the matches are asked for by its two keys, as values. Still one statement, one snapshot.

**Measured** on a synthetic base of 103,636 matches: 190 ms before, 11 after (planning included); 9,840 blocks before, 3,850 after. 60 editions of 60 give
the same rows.

- **PT1.** A match missing or one too many, a season without a match, an unknown league, no season asked: compared with a plain statement.
- **PT2.** The base is read whole again after an edit, and only the time says so. The rows read are counted: never more than the season's.
- **PT3.** The matches come in another order. The tables sort them by day, then by id: 16 real seasons (of leagues that split, of leagues with groups, of
  round robins), 25 orders each, always the same table.
