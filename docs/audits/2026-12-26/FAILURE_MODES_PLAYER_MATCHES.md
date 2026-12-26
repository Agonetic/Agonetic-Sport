# Failure modes: a player's matches come with their page

Written on 26 December 2026. Tests: `tests/player-matches-page.test.mjs` (the numbers in the names).

`/joueurs/matchs` was one empty page for every player: its code, then the catalogue, then the season's read, one after the other. The HTML of one season (`/loc/<lang>/joueurs/matchs/e/<player>~<season>[~<club>[~<competition>]]`) now brings the season's read of the player's own page (`prepareEntityBootstrap`) and the list drawn from it.

| # | What could go wrong | What must happen |
|---|---|---|
| PM1 | The address's club or competition is lost: another list shows first | they are part of the page's own address, as the links of « Statistiques » write them; the eight languages have theirs |
| PM2 | An address asks for something the page is not made with: a career, a period, a publication, no season, a group written another way | today's page: the browser reads the list. A link followed on the site too (`RSC`) |
| PM3 | The internal address is opened or shared | it leads to the public one |
| PM4 | The API is down or late, the player unknown, the season missing from the catalogue or too long to come whole | today's page, never an error: 1.8 s of reads at most, and 0.4 s for the answers kept |
| PM5 | The crests of the whole list pass before the page's code, which then answers a tap later | their places are in the HTML, the images come with the code |
| PM6 | A season without a match | « no match », not a skeleton |
| PM7 | The hosting serves a page made days ago: matches were played since | after a day the list is hidden before the code runs, then read, as today |
| PM8 | The list's new read fails | the list stays; without one, today's message |
| PM9 | The browser's own data (a followed player, the preferred season) in a page kept for everyone | the page is made from its address alone; a season not named keeps today's page, where the browser knows the visitor's |
| PM10 | A page without its list (a career, a period, no season) pays for the one that has it: the layout waits for all the page's code before it asks for the catalogue | it starts as before; the layout leaves the page alone only for a route that brings its list, told by the route's segments (`app/providers.jsx`): the path differs between Vercel's render and the browser's |

The top bar. Before, the bar that answered first (3.9 s on a slow phone) was the waiting frame's, thrown away with whatever was open in it when the page came: the one that stays answered at 4.7 s. Now there is one bar, at 5.0 s. The list in a `Suspense` boundary of its own changed nothing (measured): React wakes both in the same pass.
