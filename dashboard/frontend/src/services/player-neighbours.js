/**
 * The players whose whole statistical profile of a season is the closest to a player's
 * (/api/players/{id}/similar): neighbours on the axes learnt from every statistic of the
 * season's players, not on a chosen list of them.
 */
import { useSeasonRead } from "./season-read.js";

/** What the card shows of each neighbour: who and how close. */
export function neighbourRows(answer) {
  return (answer?.similar || [])
    .filter((player) => player?.id && player.name)
    .map((player) => ({
      id: player.id,
      name: player.name,
      imageUrl: player.image_url || null,
      similarity: Number.isFinite(player.similarity) ? player.similarity : null,
    }));
}

/** A player's neighbours of a season: services/season-read.js. */
export const usePlayerNeighbours = (season, id) =>
  useSeasonRead("players", "similar", season, id);
