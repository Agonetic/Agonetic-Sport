/**
 * What a player's page reads when it opens comes in one answer, kept ready for the players of the main competitions
 * (backend/api/src/routes/player-page.mjs). Each read of the page takes its part (reads-ahead.js), and is sent as before
 * when it has none: another season, a player with no kept page, data that has just moved.
 */
import { compactGeneration } from "./compact-reads.js";
import { expectPage } from "./match-page-reads.js";
import { apiUrl } from "../data-url.js";

/** The addresses in it, those of the API's list (tests/player-page-reads.test.mjs). */
export const playerPageParts = (id, season) => {
  const s = encodeURIComponent(season);
  return [
    `/api/read/player?detail=summary&leagues=all&limit=100&page=1&player=${id}&season=${s}`,
    `/api/scouting/routes?player=${id}`,
    `/api/players/${id}`,
    `/api/players/${id}/injuries`,
    `/api/player-honours?id=${id}`,
    `/api/rankings/level/player?season=${s}&player=${id}`,
    `/api/player-market-values?id=${id}`,
  ];
};

/** And those that one of them tells: his club's calendar, his seasons with a national team (playerPageMore of the API). */
export const playerPageMore = (id, season) =>
  new RegExp(
    `/api/read/(club\\?leagues=all&limit=100&page=1&season=${encodeURIComponent(season)}&team=t_\\w+|player\\?detail=summary&leagues=[^&]+&limit=100&page=1&player=${id}&season=[^&]+)$`,
  );

export const playerPagePath = (id, season) =>
  `/api/players/${id}/page?season=${encodeURIComponent(season)}`;

/** Says that this player's page opens: its reads take their parts. Asks nothing by itself. A season that is over is in no
 * kept page. */
export function expectPlayerPage(manifest, id, season) {
  if (
    manifest?.capabilities?.playerPage &&
    season &&
    season >= manifest.defaultSeason
  )
    expectPage(
      apiUrl(playerPagePath(id, season)),
      playerPageParts(id, season),
      playerPageMore(id, season),
      compactGeneration(manifest) || manifest.retrievedAt || manifest,
    );
  else if (globalThis.window?.__vegaMatchPage?.generation)
    delete window.__vegaMatchPage;
}
