import { compactGeneration, compactQuery } from "./compact-reads.js";
import { isExplicitPublication } from "./publication-change.js";
import { aggregateSeason, finishedAppearances } from "./season-player.js";

export function actorReadParams(
  manifest,
  kind,
  { id, season, leagues = "all", include = "", preview = false },
) {
  const generation = compactGeneration(manifest);
  const pinned =
    manifest?.explicitPublication ?? isExplicitPublication(generation);
  const summary = manifest?.capabilities?.actorSummary === true && !include;
  const clubPreview =
    kind === "club" && preview && manifest?.capabilities?.clubPreview === true;
  const playedClub =
    kind === "club" && preview && manifest?.capabilities?.playedClub === true;
  return {
    season,
    [kind === "player" ? "player" : "team"]: id,
    leagues,
    include,
    ...(clubPreview
      ? { detail: "preview", limit: 100 }
      : summary
        ? { detail: "summary", limit: 100 }
        : playedClub
          ? { limit: 100 }
          : {}),
    ...(playedClub ? { played: 1 } : {}),
    generation,
    ...(manifest?.depth && { depth: manifest.depth }),
    // versioned is local to the cache key. A link names its publication in
    // the request and never shares an ordinary read that could have recovered.
    ...(pinned
      ? { versioned: 0 }
      : manifest?.capabilities?.versionedReads?.[kind] === true
        ? { versioned: 1 }
        : {}),
  };
}

export const actorReadKey = (kind, params) =>
  `compact-actor:${kind}:${compactQuery(params)}`;

/**
 * Reuse only a complete, same-generation season covering every competition. Its summary counts
 * finished matches (finishedAppearances); the read is returned as it is (VI-23 stage 5, §14.2).
 * During a change of season the page still holds the season before: it is not the one asked for.
 */
export function currentPlayerSeason(context, id, season) {
  const data = context?.data;
  if (
    context?.season !== season ||
    data?.meta?.currentSeason !== season ||
    data.meta.actor?.kind !== "player" ||
    data.meta.actor.id !== id ||
    data.meta.actorScope !== "all" ||
    data.meta.complete !== true ||
    data.meta.generation !== compactGeneration(context.manifest)
  )
    return undefined;
  return {
    season,
    data,
    profile: aggregateSeason(finishedAppearances(data), id),
  };
}
