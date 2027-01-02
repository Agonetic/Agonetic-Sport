/**
 * The absence a player is coming back from (/api/players/{id}/return), with what the base
 * shows of such returns: playing time comes back over a few matches, the level per 90
 * minutes does not fall.
 */
import { useResource, json } from "./resources.js";
import { nullOn404 } from "./resource-cache.js";

/** A player's return in progress: null without one, undefined while it loads. */
export function usePlayerReturn(id) {
  const enabled = /^p_(?:[A-Za-z0-9]{6}|v\d{7})$/.test(id || "");
  const resource = useResource(
    `player-return:${id || "none"}`,
    ({ signal } = {}) =>
      json(`/api/players/${encodeURIComponent(id)}/return`, { signal })
        .then((body) => body.data || null)
        .catch(nullOn404),
    enabled,
  );
  if (!enabled || resource.error) return null;
  return resource.value;
}
