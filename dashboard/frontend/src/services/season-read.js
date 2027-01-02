/**
 * One block of a player's or a club's season (/api/players/{id}/{block}, /api/teams/{id}/{block}):
 * { value, error, retry }. `value`: undefined while it loads, null when there is none; `error`: the read failed.
 */
import { json, useResource } from "./resources.js";
import { nullOn404Message } from "./resource-cache.js";

const IDS = {
  players: /^p_(?:[A-Za-z0-9]{6}|v\d{7})$/,
  teams: /^t_(?:[A-Za-z0-9]{6}|v\d{7})$/,
};
const NONE = { value: null };

export function useSeasonRead(entity, block, season, id) {
  const enabled =
    /^\d{4}\/\d{4}$/.test(season || "") && IDS[entity].test(id || "");
  const read = useResource(
    `${entity}-${block}:${season || "none"}:${id || "none"}`,
    ({ signal } = {}) =>
      json(
        `/api/${entity}/${encodeURIComponent(id)}/${block}?` +
          new URLSearchParams({ season }),
        { signal },
      )
        .then((body) => body.data || null)
        .catch(nullOn404Message),
    enabled,
  );
  return enabled ? read : NONE;
}
