# A settled match costs its key, not its rows (26 Dec 2026)

Written before the tests. It completes `docs/FAILURE_MODES_NIGHTLY_COLLECTION.md` (N1 to N19), whose rules stay.

The files hold every match since 2021. A match older than 60 days and already stored is skipped, but its key was still turned
into a Python string, cleaned and looked up for each of its rows, twice: about 1,600 rows a match in a file of actions, 40 in
the consolidated ones. Each batch of 50,000 rows now gives its keys once.

- **N20 Hundreds of rows of a settled match, then a recent match that moved**: the settled one keeps its rows and costs a few
  lookups; the recent one is written as before.
- **N21 The players the figures name and we do not know**: those of the matches to load, at a club of ours, and no other. A
  night that looks for identities again gives every match, and reads every row as before.
- **N22 An empty key, a key with spaces, a dictionary column**: the same keys, cleaned by the same function (N15).
- **N23 A settled match with no stored row in the table**: still loaded; its key is asked of the base once.
- **N24 A match cut between two batches**: its key comes in both; the batches, their transactions and the row counts are the same.

Not changed: which matches are skipped, the size of a batch, the columns read, what is written or published.
