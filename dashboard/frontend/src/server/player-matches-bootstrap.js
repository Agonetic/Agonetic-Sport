import { playerMatchesKey } from "../services/player-matches-page.js";
import { prepareEntityBootstrap } from "./entity-bootstrap.js";

/** A page the hosting kept longer shows its list once it is read again: matches were played since. */
const SHOWN_FOR_MS = 24 * 60 * 60_000;

/**
 * What the page of a player's matches is made with: the season's read of the player's own page and the catalogue. Null
 * without the whole of it, or when the season is not one of the catalogue's.
 */
export async function preparePlayerMatches(
  query,
  prepare = prepareEntityBootstrap,
) {
  const id = query.get("id");
  const season =
    JSON.parse(query.get("matchGroup"))?.[0] || query.get("season");
  const made = await prepare("player", new URLSearchParams({ id, season }));
  const read = Object.keys(made?.resources || {}).find((name) =>
    name.startsWith("compact-actor:player:"),
  );
  if (!read || made.state.season !== season) return null;
  const { manifest, [read]: data } = made.resources;
  const key = playerMatchesKey(id, season);
  const at = Math.min(
    made.now,
    made.resourceTimes?.[read] ?? made.createdAt ?? made.now,
  );
  return {
    resources: { manifest, [key]: data },
    resourceTimes: { [key]: at },
    resourceUntil: { [key]: at + SHOWN_FOR_MS },
    now: made.now,
    createdAt: made.createdAt,
  };
}
