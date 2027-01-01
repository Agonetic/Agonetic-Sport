# « Fiabilité » in a player's « Analyse » tab (24 December 2026)

Failure modes: `docs/FAILURE_MODES_RELIABILITY.md`. Data: the site's public API, read on 24 December 2026.

## What a figure is worth (`rel.py`, `rel2.py`, `prev.py`)

Five leagues, 2025/2026, match by match: 2,122 outfield players with 5 matches or more. For each measure and role: the average, the spread between players (DerSimonian–Laird) and the noise of one unit of play. `rel.json` holds the result. The play that gives a player's own figure half the weight:

| Measure, forwards | Minutes |
|---|---:|
| Shots | 704 |
| xG | 917 |
| Goals | 2,872 |
| Assists | 11,992 |
| Goals minus xG per shot | never: no spread between players is found |

Against the second half of the season, the belief's squared error is 57 to 95 % of the raw figure's, whatever the measure and the role. Against the next season, 60 to 100 %. Goals minus xG correlate at 0.02 from one season to the next (272 forwards).

## Previous-season weight (replayed on 1 January 2027)

The original comparison in `prev.py` skipped the 60 % weight used on the site. Adding it to the six original values gives the following results with the saved `rel.json` parameters. The other six results were unchanged on the same inputs.

| Share of previous season | 0 % | 15 % | 30 % | 50 % | 60 % | 70 % | 100 % |
|---|---:|---:|---:|---:|---:|---:|---:|
| Mean relative squared error | 1.000 | 0.939 | 0.913 | 0.901 | 0.899 | 0.900 | 0.907 |

At 60 %, the mean fell by about 10 % compared with using this season alone. Before rounding, 60 % and 70 % differed by only 0.04 percentage points. This comparison cannot establish a best weight for future seasons. The roles and model parameters use full-season data. The study also treats missing counts as zero, whereas the site checks coverage by measure.

For each player with the same main outfield role in both seasons, sort reliable appearances with positive minutes by date. Take the first half of 2025/26 (rounded down, at least six matches) and add a share of the 2024/25 totals and exposure. Compare the resulting estimate with the rest of 2025/26. Each measure requires positive exposure last season and at least 450 minutes or 40 attempts in the held-out matches. Each of the ten per-90 measures included 1,031 players. Duels included 1,082 and passes 1,215. Divide each squared error by the role's between-player variance, sum over players, then divide by the sum at 0 % for that measure. The table averages the twelve ratios equally.

To replay, use the public `/api/seasons/partition` pages for each league, passing `season`, `league` and the matching source digest as `v`. Follow each next cursor with the same page size. Keep one copy of each page, with its `data.appearances`, in this directory under `ap/old24-*.json` for 2024/25 and `ap/old-*.json` for 2025/26. Run `python3 prev.py` here with NumPy installed. The inputs below identify the replay, separate from the December data collection. A later publication may no longer serve these versions.

| League ID | 2024/25 digest | 2025/26 digest |
|---|---|---|
| `l_3FJFUl` | `b8d2cd2c04a1565b` | `2c66665ca3e4168f` |
| `l_4WFCIZ` | `660b7d0b46a999bd` | `e1d23d3b04bcc149` |
| `l_1Isor4` | `61a55ffb81d18ef8` | `bb8b81c03d8bbb0b` |
| `l_0ErfuF` | `2f99d80889e24e05` | `d9543a9fc641b71f` |
| `l_0ALvwF` | `2bf7444f3b8a11d9` | `cc6f2b99e8873606` |

Publication 32959256 included 1,751 collected matches in 2024/25 and 1,752 in 2025/26. The first season included 305 collected matches for `l_1Isor4` out of 306 scheduled.

## Checks (24 December 2026)

- `node --test tests/*.test.mjs`: 1,533 pass.
- `tests/e2e/player-reliability.e2e.mjs`, on the production build and real data, an outfield player and a goalkeeper: Chromium 1440 (French, German) and 1100 (English), WebKit 390 (French, Russian) and 320.
- JavaScript: 1,439,057 bytes for a budget of 1,441,792.
- Not tried: a physical iPhone; Spanish, Italian, Dutch and Portuguese in the journey.
