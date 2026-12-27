import { apiUrl } from "../data-url.js";
import { publicApiFetch } from "./public-api-fetch.js";
import { loadSeason, readPages } from "../season_data.js";
import { aggregateSeason, finishedAppearances } from "./season-player.js";
import { isNationalTeamCompetition } from "./player-team-seasons.js";
import { actorReadParams } from "./actor-reads.js";
import { createResourceCache } from "./resource-cache.js";
import {
  compactGeneration,
  compactScope,
  mergeActorPages,
  readCompactPages,
  supportsCompactRead,
} from "./compact-reads.js";
import {
  addUefaNationsSnapshot,
  UEFA_NATIONS_ID,
  uefaSnapshotSeasons,
} from "./uefa-nations-snapshot.js";
const routeCaches = new WeakMap();
function historyCache(fetcher) {
  if (!routeCaches.has(fetcher))
    routeCaches.set(fetcher, createResourceCache({ maxEntries: 64 }));
  return routeCaches.get(fetcher);
}
export async function playerRoutes(
  manifest,
  { players = [], teams = [] } = {},
  fetcher = fetch,
  { signal } = {},
) {
  const params = new URLSearchParams();
  for (const [key, ids] of [
    ["player", players],
    ["team", teams],
  ]) {
    const unique = [...new Set(ids)].sort();
    if (unique.length > 8) throw new Error("Trop de profils demandés.");
    if (unique.length) params.set(key, unique.join(","));
  }
  if (!params.size) return { routes: {}, clubRoutes: {} };
  const key = `${compactGeneration(manifest) || manifest?.retrievedAt || "legacy"}:${params}`;
  return historyCache(fetcher).read(
    key,
    async ({ signal: sharedSignal }) => {
      const response = await publicApiFetch(
        apiUrl("/api/scouting/routes?" + params),
        {
          signal: sharedSignal,
        },
        fetcher,
      );
      if (!response.ok)
        throw new Error("L’index des saisons est indisponible.");
      return response.json();
    },
    { signal },
  );
}

// A season entry of loadPlayerSeason and loadPlayerHistory: the raw read (`data`) and its summary
// (`profile`), which counts finished matches only (finishedAppearances). The match logs read the
// raw observations (playerSeasonLog). VI-23 stage 5, FAILURE_MODES §14.2.
export async function loadPlayerSeason(
  manifest,
  id,
  season,
  competition = "all",
  routing = null,
  { signal, fetcher = fetch } = {},
) {
  if (
    supportsCompactRead(manifest, "player") &&
    !routing &&
    (competition === "all" || /^l_(?:[A-Za-z0-9]{6}|v\d{7})$/.test(competition))
  ) {
    if (!manifest.seasons?.some((entry) => entry.id === season))
      return { season, data: null, profile: aggregateSeason([], id) };
    const leagues = competition === "all" ? "all" : competition;
    const data = mergeActorPages(
      await readCompactPages(
        "player",
        actorReadParams(manifest, "player", { id, season, leagues }),
        { signal, fetcher },
      ),
      manifest,
      season,
    );
    data.meta.actorScope = leagues;
    return {
      season,
      data,
      profile: aggregateSeason(finishedAppearances(data), id),
    };
  }
  const index =
    routing ||
    (await playerRoutes(manifest, { players: [id] }, fetcher, { signal }));
  const ids = (index.routes[id]?.[season] || []).filter(
    (value) => competition === "all" || value === competition,
  );
  if (!ids.length)
    return { season, data: null, profile: aggregateSeason([], id) };
  const data = supportsCompactRead(manifest, "player")
    ? mergeActorPages(
        await readCompactPages(
          "player",
          actorReadParams(manifest, "player", {
            id,
            season,
            leagues: compactScope(ids),
          }),
          { signal, fetcher },
        ),
        manifest,
        season,
      )
    : await loadSeason(manifest, season, fetcher, new Set(ids), { signal });
  return {
    season,
    data,
    profile: aggregateSeason(finishedAppearances(data), id),
  };
}
export function playerHistorySeasons(index, id, competition = "all") {
  const routes = index.routes[id] || {};
  const supplemental = uefaSnapshotSeasons(id);
  return [...new Set([...Object.keys(routes), ...supplemental])]
    .filter(
      (season) =>
        competition === "all" ||
        routes[season]?.includes(competition) ||
        (competition === UEFA_NATIONS_ID && supplemental.includes(season)),
    )
    .sort()
    .reverse();
}

export function playerHistoryKey(manifest, id, season, competition = "all") {
  const key = `player-history:${id}:${compactGeneration(manifest)}`;
  const edition = season && season !== "all" ? `${key}:${season}` : key;
  return competition === "all"
    ? edition
    : `${edition}:competition:${competition}`;
}

function selectPlayerCompetition(entry, id, competition) {
  if (competition === "all" || !entry.data) return entry;
  const inCompetition = (row) =>
    (row.leagueId || row.league?.id) === competition;
  const data = {
    ...entry.data,
    meta: { ...entry.data.meta, actorScope: competition },
    appearances: (entry.data.appearances || []).filter(inCompetition),
    matches: (entry.data.matches || []).filter(inCompetition),
    fixtures: (entry.data.fixtures || []).filter(inCompetition),
    competitions: (entry.data.competitions || []).filter(
      (item) => item.id === competition,
    ),
  };
  return {
    ...entry,
    data,
    profile: aggregateSeason(finishedAppearances(data), id),
  };
}

export async function loadPlayerHistory(
  manifest,
  id,
  {
    signal,
    fetcher = fetch,
    season: selectedSeason = null,
    selectionOnly = false,
    competition = "all",
    routing,
    cachedSeason,
  } = {},
) {
  const requestedSeason = selectedSeason === "all" ? null : selectedSeason;
  const directSeason =
    requestedSeason &&
    supportsCompactRead(manifest, "player") &&
    (competition === "all" ||
      /^l_(?:[A-Za-z0-9]{6}|v\d{7})$/.test(competition));
  const index =
    routing ||
    (directSeason
      ? null
      : await playerRoutes(manifest, { players: [id] }, fetcher, { signal }));
  // A selection total needs the complete seasons containing a national match,
  // including the UEFA supplement, but no club-only seasons.
  const seasons = directSeason
    ? [requestedSeason]
    : playerHistorySeasons(index, id, competition).filter(
        (season) => !requestedSeason || season === requestedSeason,
      );
  const supplemental = selectionOnly ? uefaSnapshotSeasons(id) : [];
  const results = new Array(seasons.length);
  let cursor = 0;
  await Promise.all(
    Array.from({ length: Math.min(3, seasons.length) }, async () => {
      while (cursor < seasons.length) {
        signal?.throwIfAborted();
        const position = cursor++,
          season = seasons[position];
        const cached = cachedSeason?.(season);
        if (
          selectionOnly &&
          !directSeason &&
          cached?.season !== season &&
          !supplemental.includes(season) &&
          !index.routes[id]?.[season]?.some(isNationalTeamCompetition)
        )
          continue;
        const load = ({ signal }) =>
          loadPlayerSeason(manifest, id, season, competition, index, {
            signal,
            fetcher,
          });
        // The header and the full career can request the same edition concurrently.
        const entry =
          cached?.season === season
            ? cached
            : !requestedSeason &&
                competition === "all" &&
                compactGeneration(manifest)
              ? await historyCache(fetcher).read(
                  `${playerHistoryKey(manifest, id, season)}:${compactScope(index.routes[id]?.[season])}`,
                  load,
                  { signal },
                )
              : await load({ signal });
        const data = addUefaNationsSnapshot(entry.data, id, season);
        const combined =
          data === entry.data
            ? entry
            : {
                season,
                data,
                profile: aggregateSeason(finishedAppearances(data), id),
              };
        results[position] = selectPlayerCompetition(combined, id, competition);
      }
    }),
  );
  return selectionOnly ? results.filter(Boolean) : results;
}
/**
 * A club's season with what a match preview needs: every match of the club with its
 * statistics, and its players' appearances. One club read, not its leagues' seasons.
 */
export async function loadClubSeasonDetail(
  manifest,
  id,
  season,
  { signal, fetcher = fetch, preview = false } = {},
) {
  const result = await readCompactPages(
    "club",
    actorReadParams(manifest, "club", {
      id,
      season,
      include: "appearances",
      preview,
    }),
    { signal, fetcher, parallelPages: true },
  );
  return mergeActorPages(result, manifest, season);
}

/** Several season documents as one: each match, fixture, appearance and team once. */
export function mergeSeasonData(parts) {
  const names = [
    "matches",
    "fixtures",
    "appearances",
    "teams",
    "competitions",
    "metrics",
  ];
  const playerScores = Object.assign(
    {},
    ...parts.map((part) => part?.playerScores || {}),
  );
  return {
    ...parts[0],
    ...(Object.keys(playerScores).length ? { playerScores } : {}),
    ...Object.fromEntries(
      names.map((name) => [
        name,
        [
          ...new Map(
            parts
              .flatMap((part) => part?.[name] || [])
              .map((row) => [row.id || row.key, row]),
          ).values(),
        ],
      ]),
    ),
  };
}

/**
 * The meetings of two clubs, whatever the competition and the season: one
 * filtered read of the fixtures, not each competition's whole history.
 */
export async function headToHeadFixtures(
  home,
  away,
  { signal, fetcher = fetch } = {},
) {
  const pages = await readPages(
    "/api/fixtures",
    {
      teams: [home, away].sort().join(","),
      status: "all",
    },
    fetcher,
    { signal },
  );
  return [
    ...new Map(
      pages
        .flatMap((page) => {
          if (!Array.isArray(page.matches))
            throw new Error("Page de rencontres invalide.");
          return page.matches;
        })
        .map((match) => [match.id, match]),
    ).values(),
  ];
}

// A comparison keeps its own result for a return to it. When only an opponent
// changes, its thousands of peers need not be kept again. Neither this index
// nor the pages it names can keep a departed comparison's profiles alive.
const comparisons = new WeakMap();
const comparisonPages = new WeakMap();

async function profileDigest(bytes) {
  try {
    const hash = await crypto.subtle.digest("SHA-256", bytes);
    return String.fromCharCode(...new Uint8Array(hash));
  } catch {
    return null;
  }
}

const profilesOf = (pages) =>
  pages.flatMap((page) => page.players.map((row) => row.profile));

export async function readComparisonProfiles(
  { client, manifest },
  params,
  query,
  signal,
) {
  const generation = compactGeneration(manifest);
  if (
    typeof window === "undefined" ||
    !client ||
    typeof client !== "object" ||
    !generation ||
    params.detail !== "profile" ||
    typeof WeakRef !== "function" ||
    !globalThis.crypto?.subtle ||
    typeof TextDecoder !== "function" ||
    typeof ArrayBuffer.prototype.transfer !== "function"
  ) {
    return profilesOf(
      (await readCompactPages("players", params, { signal })).pages,
    );
  }
  const key = generation + ":" + query;
  const index = comparisons.get(client) || new Map();
  comparisons.set(client, index);
  const previous = index.get(key)?.deref();
  const prior = comparisonPages.get(previous);
  const pages = [];

  // A name or an image can change within one version. Read every byte again,
  // including media. The compact reader still checks each page and registers
  // its media even when the bytes let us reuse the parsed answer.
  async function decode(response, address, page) {
    if (!response.arrayBuffer) return response.json();
    if (page === 1) pages.length = 0; // includes a restart after a 409
    const bytes = await response.arrayBuffer();
    const digest = profileDigest(bytes);
    const last = prior?.[page - 1];
    const body =
      last?.address === address && last.digest === (await digest)
        ? last.body
        : JSON.parse(new TextDecoder().decode(bytes));
    // Release the temporary copy now: a single page can reach 16 MB.
    try {
      bytes.transfer(0);
    } catch {
      // A buffer that cannot be detached will be collected as usual.
    }
    pages.push({ address, digest: await digest, body });
    return body;
  }
  const value = await readCompactPages("players", params, { signal, decode });
  if (
    previous &&
    prior.length === value.pages.length &&
    value.pages.every((page, i) => page === prior[i].body.data)
  )
    return previous;

  const profiles = profilesOf(value.pages);
  if (
    pages.length === value.pages.length &&
    profiles.length &&
    pages.every(
      ({ digest, body }, i) =>
        digest &&
        body.data === value.pages[i] &&
        typeof body.meta?.version === "string" &&
        /^[a-f0-9]{16}$/.test(body.meta.version) &&
        body.meta.generation === body.pagination.generation &&
        body.meta.generation === value.meta.generation &&
        body.data.players.every((row) => row.id && row.id === row.profile?.id),
    )
  ) {
    Object.freeze(profiles);
    comparisonPages.set(profiles, pages);
    index.set(key, new WeakRef(profiles));
    if (index.size > 4) index.delete(index.keys().next().value);
  }
  return profiles;
}
