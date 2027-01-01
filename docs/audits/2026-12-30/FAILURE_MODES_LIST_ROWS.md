# Failure modes: the rows of the players' lists, kept in the base's memory

Written with the code (30 December 2026). Tests: `backend/tests/test_list_rows.py` (LR1 to LR7).

A list of players sorts a whole season, then names the players it shows. The base holds 57 GB of data in 4 GB of memory: some hours without a visitor, or the
night's computations, push those rows out, and the first list opened afterwards waits for the disk. The calculator now reads them every five minutes
(`vega/list_rows.py`): the two latest seasons of the lists and of the levels, and the name, photo and public id of the players of the ten main competitions.

**Measured in production** on 30 December, one read at a time from the cloud, answers no copy held:

| | first read after a pause | read again |
| --- | --- | --- |
| scorers of the main leagues | 1.7 s | 0.2 s |
| scorers of every competition | 1.0 s | 0.3 s |
| every midfielder of the main leagues (a comparison group) | 2.5 s | 1.0 to 1.5 s |
| the same, last season | 2.7 s | 1.4 to 1.5 s |
| every midfielder of every competition | 3.1 s | 1.9 to 2.3 s |

**Measured on a synthetic base** (20,160 players a season, 1 GB of shared memory, emptied before each read), 8 KB pages a list asks of the disk:

| | without a pass | after one |
| --- | --- | --- |
| scorers of the main leagues | 1,578 | 56 |
| scorers of every competition | 7,370 | 144 |
| midfielders of the main leagues | 3,767 | 36 |
| the same, last season | 3,953 | 36 |

A pass holds 115 MB there, and takes 0.4 s from the disk, 0.3 s from memory.

- **LR1.** The pass reads an index and not the rows, or a third season: the list still waits, or the memory of other pages is taken for nothing. The pages held
  after one pass are compared with those of the rows, table by table.
- **LR2.** The names of all the season's players, some 40,000, each on a page of its own: hundreds of MB. Only those of the competitions a list holds when nobody chose one.
- **LR3.** It writes, or leaves its settings on the calculator's connection. It runs in a read-only session under the calculator's role, and the settings are read again after it.
- **LR4.** A season named by hand, to edit next summer. The two latest that have a list; none on a new base.
- **LR5.** It holds the calculator. Once at its start, then every five minutes, one short transaction a statement, ten seconds each at most.
- **LR6.** The base or a statement fails: one line in the log, the lists are as slow as before, the next pass tries again. A pass over two seconds also says so: it met
  rows that were no longer in memory.
- **LR7.** A fourth table joins the lists and nobody adds it here: the wait returns without a sign. The test compares with the tables named in `routes/players.mjs`.

## Sorting a group by name

The order needs the folded name, the displayed name and the current public ID. A photo URL is only needed when the
page is formatted. Carrying it through the total and both sorts let large position groups spill to disk, even with
the list rows already in memory. Look it up in the same statement, on the selected players, after the last sort.
Putting it just after LIMIT still made the last sort spill with long URLs.

On local PostgreSQL 18 with five competitions, 36,000 players and 120,000 photos, one group of 24,685 players went
from 1,077 temporary blocks to zero for a page of 3,000. This is a reproduction of unnecessary work. The production
timeout log identifies the query shape and does not establish that its execution used the same plan.

Run `python3 backend/ci/run_suites.py backend/api/test/players-comparison.test.mjs` to check the plan with long
URLs and verify the identity and photo of every player through the last page, including ties and missing photos.

## Not covered

- What a big group costs once its rows are in memory (1 to 2 s): 2,600 to 12,000 players, of whom the base writes one record each. Rewriting the
  per-player reads was weighed and left: they are less than half of that time.
- Lists by place, role or result, which read `agg.dated_player_facts`, and the seasons before the last two.
- The production base itself was not read: what to look at after the Deploy is the first list after a quiet hour, and `list rows` in the worker's log.
