# Failure modes: the big clubs of a season that is over, worked out for each first visitor

Written with the code (27 December 2026). Tests: `backend/api/test/home-snapshots.test.mjs` (EU-A1 to EU-B2). It completes
[`FAILURE_MODES_EUROPE_SUMMARY.md`](../2026-12-25/FAILURE_MODES_EUROPE_SUMMARY.md), whose sections A, C and D hold.

`GET /api/clubs/europe/summary` was kept ready for the season the site opens on alone. On 27 December, the read API answered for it in 34 ms; for
2022/2023, 2023/2024 and 2025/2026, in 1.7 s, and 0.9 to 1.1 s once the pages were in memory. `/clubs` and the club pages wait for it when another season is
chosen.

**The rule.** The seasons before are kept too, at the same rank (`/api/ops/home-snapshots/4`). The season the site opens on comes first. When it is not to be
read, one season before it has its turn (A). No new table, right, rank or setting; the worker does not change.

## A. Whose turn it is

- **A1.** The seasons are those of the read API's manifest, before the one it opens on, of the same form (`2025/2026`). When the site opens the next season, the
  one it leaves joins them (EU-A1).
- **A2.** The turn is the clock's: one season for each five minutes, the time between two rounds of the worker. The worker keeps nothing of it, and two workers
  that cross (a Deploy) agree. A round that is late may skip a season: it has its next turn 25 minutes later (five seasons). Rounds that would all last a
  multiple of 25 minutes would always look at the same one; the others would be read live, as before.
- **A3.** The answer names the summary it holds (`key`), and the worker writes under that name (`home_snapshots.py`, `write`): a season is never written in the
  place of another (EU-A2).
- **A4.** After a Deploy, whose rows are its own, the seasons are kept one after the other, half an hour for all. After midnight UTC, a correction or a run of the
  Elo, each is read again two hours after its last reading, or at its next turn. Live meanwhile.

## B. What could go wrong

- **B1.** A past season is corrected: its version moves, it is read live at once, and kept again two hours after its last reading at the soonest (EU-B1).
- **B2.** Its reading fails or is past 1 MiB: one line in the log, the answer for the season in progress goes, and the next season has its turn. The worker does
  not see a failure, which would make it wait before it asks for the season in progress again (EU-B2).
- **B3.** The numbers of the publication in the answer (`generation`, its date) are those of its reading: C5 of the first document. The site reads none of them.

On 27 December, 680 answers were each compared with a live one in the same instant of the base, between random matches corrected, Elo runs, publications,
hours gone by and rounds of the worker's own code: no other difference than B3.

## C. What it costs

- One light statement more a round when nothing is due (some 160 pages, in memory).
- A reading per season after midnight UTC, each Deploy and each run of the Elo, two hours apart at the soonest: 60 a day at worst, a few in practice. One asks
  for 27,000 pages, 3,200 different ones (25 MB), on the test base.
- 0.1 to 0.2 MB a season in `agg.home_snapshots`.

## Not covered

- The season in progress on a match day: its version moves with each match, and it is read again two hours after its last reading (E1 of the first document).
