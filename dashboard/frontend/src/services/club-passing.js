/**
 * A club's most used passing triangle and its most linked pair
 * (/api/teams/{id}/passing), from the season's pass networks. The source's network covers
 * a match up to its first substitution.
 */
import { useSeasonRead } from "./season-read.js";

function passingFact(group, size, label) {
  const names = (group?.players || [])
    .map((player) => player.name)
    .filter(Boolean);
  return names.length === size
    ? { label, passes: group.passes, players: names.join(" · ") }
    : null;
}

/** Show each complete group, or null if neither is available. */
export function passingFacts(answer) {
  const facts = [
    passingFact(answer?.triangle, 3, "Triangle le plus utilisé"),
    passingFact(answer?.pair, 2, "Duo le plus lié"),
  ].filter(Boolean);
  return facts.length ? facts : null;
}

/** A club's passing circuits of a season: services/season-read.js. */
export const useClubPassing = (season, id) =>
  useSeasonRead("teams", "passing", season, id);
