# Failure modes: the finished seasons played in groups have no table

28 December 2026. Of 330 finished league seasons since 2021/22, the page of 160 says « Aucun classement de cette saison n'est disponible ».
The base's own table puts every club in one list, and the site does not show it for a league that ends in groups: a club of the second group
would be above one of the first. The owner asked for one table a group (« Oui, prépare-les »). Code: `backend/api/src/group-tables.mjs`,
called by `standingsBody` (`routes/reference.mjs`). Tests: `backend/api/test/group-tables.test.mjs`, `backend/api/test/reference.test.mjs`.

The formats, the points taken from a club, the letters of the European groups and the published tables were read on Wikipedia on 28 December
2026 (one page a season, by program). They are facts of finished seasons: nothing here is to be changed for a new one.

| # | What can go wrong | Expected |
|---|---|---|
| GT-1 | The league splits after its first phase, all points kept (Scotland, Denmark, Finland, Bulgaria) | One table a group, the places going on from one to the next, then the first phase |
| GT-2 | The points are halved before the groups, rounded up (Belgium, Romania, one group of Greece) or down (Austria) | Halved, and the table says so; between level clubs, the half point lost or won by the rounding comes first |
| GT-3 | Points were taken from a club, before the split or after it (Israel, Austria Wien 2022/23) | Taken, before the halving when it was before the split |
| GT-4 | Two clubs are level where the first phase is cut (Belgium 2023/24, Czechia 2024/25) | The calendar says who is in which group |
| GT-5 | The base misses one match of a phase (Romania before 2024/25, Bulgaria before 2025/26) | No group table: the answer is the one of before. One case escapes: the missing match is between two clubs that also played a play-off (80 of the 11,568 matches tried one by one) |
| GT-6 | A play-off for a European place, inside a group or between two, before or after the last group match | Not in a table |
| GT-7 | A group plays ties, not a round-robin (the four clubs in the middle in Czechia) | No table for it; the group below keeps its places, from 11 |
| GT-8 | A league changed its format: Belgium had 18 clubs, Switzerland ten and no group | Each season has its own |
| GT-9 | Two tournaments a year, each with a first phase, two groups from zero and a final (Colombia) | Each has its three tables; the final is in none |
| GT-10 | A European group stage: nothing in the matches says the letter; qualifiers and knockout ties are around it | Eight tables, from A to H |
| GT-11 | The official table is served, or the season is under way, or the league has no groups | The answer does not change by a byte |
| GT-12 | Two clubs level on points | The league's own rule: the matches between them, the wins, or the goal difference |
| GT-13 | A season has a stored table and no finished match in the base | The stored table is served as before; the first version answered with an error |

## What is shown

55 seasons, each compared with its published table, club by club: matches, wins, draws, losses, goals and points.

| League | Seasons |
|---|---|
| Scotland, Denmark, Austria, Belgium, Israel | 2021/22 to 2025/26 |
| Switzerland | 2021/22 to 2025/26 (one table before 2023/24) |
| Champions League, Europa League, Conference League | 2021/22 to 2023/24, the eight groups |
| Serbia, Greece, Slovakia, Czechia, Romania | 2024/25, 2025/26 |
| Finland, Colombia | 2024, 2025 |
| Bulgaria; Ecuador | 2025/26; 2025 |

Every group is the published one, with three differences: Israel 2025/26 counts the three goals of an awarded match, which the published
table leaves out; Belgium's relegation group counts the whole season, not its six matches alone; three pairs of clubs level on points are in
the other order (Ried and Altach in Austria 2021/22, Westerlo and Standard in Belgium 2022/23, TSC and Javor in the first phase of Serbia
2025/26).

## Not shown

- The base misses matches: Romania 2021/22 to 2023/24, Bulgaria 2021/22 to 2024/25, Czechia, Serbia, Slovakia and Greece 2021/22 to 2023/24,
  Finland 2021 to 2023, Iceland.
- Leagues without groups whose clubs meet three or four times, or that end in play-offs (Azerbaijan, Kosovo, Hungary, North Macedonia, Bosnia,
  A-League, Paulista): another rule keeps their computed table from the page.

## 29 December 2026 follow-up

The local reconstruction now checks the length of each phase, both venues of each two-leg pairing and the boundary with elimination games. The selected groups count each contributing game once, including the first stage even when its clubs have since been split into groups. Belgium 2024/25 counts 312 games, Czechia 2024/25 counts 270, and Scotland 2024/25 counts 228.

- Austria 2021/22 puts Altach ninth. The rounding adjustment separates Hartberg before Altach and Ried are compared on their [direct results and away goals](https://www.bundesliga.at/de/news/artikel/vor-dem-saisonfinale-der-admiral-bundesliga-reihung-bei-punktegleichstand).
- Belgium 2022/23 puts Standard seventh, above Westerlo by [first-stage place](https://www.rsssf.org/tablesb/belg2023.html).
- Serbia 2025/26 keeps TSC eleventh in the preliminary phase. Their direct games with Javor ended 2–2 and 0–0. [Federation articles 22 and 24](https://www.superliga.rs/wp-content/uploads/2025/06/SLS-Propozicije-25-26.pdf#page=7) use overall goal difference next (−9, −10). The next round also pairs the eleventh club with the sixteenth, TSC against Napredak. Article 26 uses the preliminary order for final ties.
- Malta 2022/23 keeps the European decider outside the league. The [federation report](https://cms.mfa.com.mt/media/13763/mfa-rappammin-2022_2023-report.pdf#page=106) puts Hibernians fourth, Balzan fifth and Mosta sixth. The [following report](https://cms.mfa.com.mt/media/15427/annual-report-2024-low.pdf#page=128) puts Naxxar sixth and Hibernians seventh, reversing the secondary reference.

The December 28 public fixture captures were replayed locally. Removing each counted game individually withheld the group reconstruction in all 12,201 trials across 55 editions and all 526 trials across three Maltese editions. The same 406 fixtures were excluded as on main over the affected calendars. The first-stage records of each group remain separate from the final standings. An archive with no scored calendar retains its stored table.

Reproduce the calendar, direct comparison and omission controls from the repository root with `node --test backend/api/test/{group-tables,split-tables,standings-history}.test.mjs`. The checked-in fixtures are a subset of the full replay.
