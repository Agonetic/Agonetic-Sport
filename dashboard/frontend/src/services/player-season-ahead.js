/**
 * A player's season asked before his page draws it (docs/audits/2026-12-26/FAILURE_MODES_PLAYER_SEASON.md), under the
 * names the page reads it by: it finds the answer, or joins the read. At the tap on a season, where the page asked once
 * redrawn; and when the menu opens, for the season before the one shown.
 */
import { startEuropeLevels } from "./club-scout.js";
import { actorIntent, prefetchActor } from "./navigation-prefetch.js";

/** The season before `season`, "" without one. `seasons`: the catalogue's, the newest first. */
export const seasonBefore = (seasons, season) =>
  seasons.includes(season) ? seasons[seasons.indexOf(season) + 1] || "" : "";

/** `levels`: the view compares him with the clubs of his club's level, and waits for them too. */
export function readSeasonAhead(f, id, season, { levels = false } = {}) {
  if (!season || season === f.season) return;
  const here = window.location.href,
    address = new URL(here);
  address.searchParams.set("id", id);
  address.searchParams.set("season", season);
  const intent = actorIntent(address.href, here, f);
  if (!intent) return;
  // A failure is the page's to meet: it asks again and says so.
  void prefetchActor(intent).catch(() => {});
  if (levels) startEuropeLevels({ manifest: f.manifest, season });
}
