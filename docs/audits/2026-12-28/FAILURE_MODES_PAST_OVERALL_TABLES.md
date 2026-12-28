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
