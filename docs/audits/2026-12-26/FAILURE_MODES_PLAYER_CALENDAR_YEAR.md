# Failure modes: the page of a player whose club plays a calendar-year season, from January to June

Written before the code (26 December 2026). Tests: `tests/player-season.test.mjs`, `tests/e2e/player-calendar-season.e2e.mjs`.
It closes « Not covered » of `../2026-12-25/FAILURE_MODES_CLUB_CALENDAR_YEAR.md`.

From January to June the site is on 2026/2027 while Brazil, MLS, Norway… play 2027, filed under 2027/2028. Palmeiras's page opens on 2027, and so do
its players from there. From the search, the home, a list, a favourite or a search engine, the same player opened on his finished 2026.

**The rule.** A player's page whose address names no season opens on the next one when he has played there for a club that is on it (`clubsAhead`),
more often than in the site's season since 1 January: the rule of the clubs, on his own matches. The manifest cannot name thousands of players, so
his page finds out from the read it already makes. It asks for the next season only when that read leaves a doubt: he played for such a club, or
he has not played for thirty days (a transfer, a first season). No other player costs a request more.

## A. The season of a player

- **A1.** A player of Palmeiras who has played in 2027: 2027.
- **A2.** The same, who has not played there yet (injured, on the bench without a minute): 2026. His page would be empty.
- **A3.** A player who came from a European club in January and plays for Palmeiras since: 2027.
- **A4.** A player who left Palmeiras in February for Arsenal: 2027 until he has played more for Arsenal, then the site's season.
- **A5.** A player of a Mexican club with CONCACAF matches in the next season: the site's season.
- **A6.** A player of Palmeiras called by his national team in March (site's season): 2027.
- **A7.** A player without any match in the site's season, in his first one in MLS: 2027.
- **A8.** A European regular: the site's season, and no request more. A European injured for two months: one request more, the site's season.
- **A9.** From July to December: no request more, the same reads and the same links as before.
- **A10.** The read of the next season fails: the site's season, the page is shown.

## B. The page

- **B1.** The first HTML is on the right season, with its figures, and the browser does not move from it nor read the other season again.
- **B2.** A season in the address is kept, the site's included.
- **B3.** Through a link inside the site: never the finished season on screen first, then the other.
- **B4.** A past season chosen earlier in the directory is kept, as before.
- **B5.** The next season of a player is not remembered for the directory nor for the other players.

## C. The links

- **C1.** From a page on the site's season, a link to a player names no season: his page decides. The other links do not change.
- **C2.** From a page on a past season, or a list on the next season chosen by the visitor: that season, as before.
- **C3.** From a player on 2027: his own tabs and his matches on 2027, a European club on the site's season, another player on his own, the lists on
  the site's.
- **C4.** From Palmeiras: nothing changes (its players on 2027; on 2026 when the visitor chose it).
- **C5.** No named club: every link is the same as before, to the byte.

## Checked in the browser (26 December 2026)

`tests/e2e/player-calendar-season.e2e.mjs`: the built site on the live data, dated as in spring (site on 2025/2026, the clubs of Brazil's Serie A
and of MLS named on 2026/2027). 12 checks of 12. On the code before, three fail: a bare address and the search both show the finished season, and
the address does not name the other. The links' season (C) and the cost of a European regular (A8) are held by `tests/player-season.test.mjs`.

Known cost: the browser asks the next season once more for a player the server had a doubt about and left on the site's (A8, injured for two
months): the page's outer provider does not know the server's answer.
