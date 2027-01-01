import { cachedResource, useResource } from "../services/resources.js";
import { actorReadKey, actorReadParams } from "../services/actor-reads.js";
import { mayPlayAhead, playsAhead } from "../services/club-season.js";

/**
 * The season of a player's page whose address names none (`id`), from January to June: null while his reads do not say it yet, undefined
 * when there is nothing to find (no club ahead, a past season kept). `season`: the page's without it; `known`: the server's answer;
 * `read`: the page's own reader. Both reads are kept under the page's keys: the one it shows is not made again.
 */
export function usePlayerSeason(manifest, { id, season, known, read }) {
  const site = manifest?.defaultSeason,
    ahead = manifest?.clubsAhead?.season;
  const finds = Boolean(id && ahead && [site, ahead].includes(season)),
    asks = finds && !known;
  const of = (season) => {
    const params = actorReadParams(manifest, "player", { id, season });
    return [actorReadKey("player", params), (options) => read(params, options)];
  };
  const current = useResource(...of(site), asks);
  const later = of(ahead);
  const doubt =
    asks &&
    Boolean(current.value) &&
    mayPlayAhead(
      manifest,
      current.value.appearances,
      Date.now(),
      Boolean(cachedResource(later[0])?.appearances?.length),
    );
  // An internal link may have neither the server's decision nor the next season
  // cached. Check the same route index the player page already prefetches.
  const checkRoutes =
    asks &&
    Boolean(current.value) &&
    !doubt &&
    Boolean(manifest.seasons?.some((entry) => entry.id === ahead));
  const index = useResource(
    later[0] + ":routes",
    async ({ signal }) => {
      const { playerRoutes } = await import("../services/scouting-history.js");
      return playerRoutes(manifest, { players: [id] }, fetch, { signal });
    },
    checkRoutes,
  );
  const compare =
    doubt ||
    (checkRoutes && Boolean(index.value?.routes?.[id]?.[ahead]?.length));
  const next = useResource(...later, compare);
  if (!finds) return undefined;
  if (known) return known;
  if (current.error || (compare && next.error)) return site;
  if (checkRoutes && index.loading) return null;
  if (current.value && !compare) return site;
  if (!current.value || !next.value) return null;
  return playsAhead(manifest, current.value.appearances, next.value.appearances)
    ? ahead
    : site;
}
