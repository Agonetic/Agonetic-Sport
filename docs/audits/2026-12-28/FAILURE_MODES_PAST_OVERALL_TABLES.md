# Failure modes: the finished seasons of MLS, USL, Canada and Argentina have no table

28 December 2026. The API serves a table worked out from the matches for MLS 2021 to 2025, USL Championship 2024 and 2025, Canadian Premier
League 2024 and 2025 and Liga Profesional 2021 to 2024, and their page says « Aucun classement de cette saison n'est disponible »: a computed
table is kept to plain leagues, because the play-offs were in it. They have left it (`FAILURE_MODES_PLAYOFFS_WITHOUT_ROUND.md`), and the
owner asked to show these seasons (« Oui, affiche-les »). Code: `wholeSeasonTable`, `dashboard/frontend/src/services/competition-standings.js`.

Before any change, the points of every club of the 13 seasons were compared with the published tables (Supporters' Shield, the two
conferences of USL, Canada's table, Argentina's aggregate table of the year; Wikipedia, read on 28 December): no difference.

| # | What can go wrong | Expected |
|---|---|---|
| WT-1 | MLS 2025 is finished, every club has 34 matches | One table of the 30 clubs, marked as computed |
| WT-2 | A club has more or fewer matches than another: a play-off counted, a match missing | No table, as before |
| WT-3 | The season in play has no official table for a moment | As before: a level table of a season under way is not its conferences |
| WT-4 | A league that ends in groups, where every club can have as many matches (Finland 2024) | No table, as before: one list would put a club of the second group above one of the first |
| WT-5 | The official table is served | Shown as it is, in its own order |
| WT-6 | Two clubs level on points | MLS and USL put the one with more wins first (Los Angeles FC in 2022, Cincinnati before Miami in 2025), the others the goal difference |

Checked on the built site with the public API, in a browser: the 13 seasons are shown, at 1280 and 390 px, and the order of the clubs is the
published one, but for Colón and Gimnasia (45 points each in 2023), whose match settled who went down. MLS, USL, Canada and Argentina 2026
keep their official tables; Finland 2024 and Liga I 2023/24 still have none.

## Correction on 29 December 2026

The wins-first rule in WT-6 applies to MLS. A USL aggregate also needs to preserve the published order within each conference. The API verifies two complete sets of home-and-away meetings, with at most one meeting between teams in different sets. It applies [direct points, direct goal difference and conference points per game](https://www.uslchampionship.com/race-to-the-playoffs) within each conference. Teams from different conferences have no official aggregate seed. Their slots use wins, goal difference and goals scored.

The [2024](https://www.uslchampionship.com/news_article/show/1322010) and [2025](https://www.uslchampionship.com/news_article/show/1349183) conference pairs now agree with those publications. The local component replay checked the order on both the competition and fallback club pages for 317 club-seasons. All agreed. An official table keeps its existing order.

A historical table from results in a plain league also needs a complete calendar. League Two 2021/22 has 481 league results where 552 are needed. The missing fixtures cannot establish the winner. The API marks such a table incomplete and the page offers no final ranking. The [2024/25](https://www.tff.org/default.aspx?pageID=1731) and [2025/26](https://www.tff.org/default.aspx?pageID=1772) Turkish First League schedules have 380 league results each. Comparing all 40 clubs with the federation gives the expected positions and points, including the published deductions of 21 and 63.

Run `node --test tests/{competition-standings,match-standings-served,club-publication-kept,club-first-view}.test.mjs` for the served standings, fallback and club refresh cases.
