"use client";
// The reads behind what a person follows (docs/COMPTES_SITE.md, section 12): the API's own answers, asked directly so
// that the sign-in screen does not carry the match pages' code. Each one waits and fails alone (F4).
import {
  createContext,
  useCallback,
  useContext,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useFootballData } from "./FootballContext.jsx";
import { useDepth } from "./useAccess.js";
import {
  normalizeSuggestedClubs,
  normalizeSuggestedPlayers,
} from "../services/account-onboarding.js";
import {
  clubFigures,
  FOLLOWED_MATCHES,
  recentGrades,
  upcomingMatches,
} from "../services/followed.js";
import { searchIdentities } from "../services/global-search-client.js";
import { RECENT_READ, readPlayerPages } from "../services/player-pages.js";
import { publicProjection } from "../services/public-half.js";
import {
  cachedResource,
  json,
  observers,
  recent,
  resourceTime,
  useRead,
  useResource,
} from "../services/resources.js";

// A session refresh can switch accounts without leaving this tab. The
// public results stay displayed but a new account starts with no row times.
export const FollowedOwner = createContext(null);
const TEAM_LIMIT = 100;
const TEAM = /^t_(?:[A-Za-z0-9]{6}|v\d{7})$/;

/** [ref, near]: whether the row is on screen or about to be, true at once for the rows that need no look (F14). */
export function useNear(always = false) {
  const [near, setNear] = useState(false);
  // Attaching the observer to the node does not need another render of every row.
  const ref = useCallback(
    (node) => {
      if (always || !node) return;
      if (typeof IntersectionObserver === "undefined") {
        setNear(true);
        return;
      }
      let live = true;
      const watch = new IntersectionObserver(
        (seen) => {
          if (live) setNear(seen.at(-1).isIntersecting);
        },
        { rootMargin: "200px 0px" },
      );
      watch.observe(node);
      return () => {
        // A callback already queued can arrive after this row leaves the list.
        live = false;
        watch.disconnect();
      };
    },
    [always],
  );
  return [ref, always || near];
}

const followedSeason = (f) => f.manifest?.defaultSeason || f.season || "";
export const useSeason = () => followedSeason(useFootballData());

// These reads can change between publications. Only reuse them after eviction
// for the same 30 seconds the profile endpoint allows its shared HTTP caches.
class Stamp {
  fresh() {
    return this.seen && recent(this.updatedAt, 30_000);
  }
}

// A replacement or an explicit invalidation retires every previous answer.
class RowStamps extends Set {
  update(snapshot, at) {
    for (const stamp of this) {
      stamp.updatedAt =
        snapshot?.value != null &&
        !snapshot.refreshing &&
        !snapshot.refreshError
          ? at
          : -Infinity;
      stamp.seen = false;
    }
  }
}

/**
 * A followed row keeps the last answer it displayed. While mounted, its own
 * successful read can still be fresh after the shared cache evicts the body.
 * The row continues to receive replacements, forced reads and focus events.
 */
function useRowResource(key, loader, enabled, revision, owner) {
  const stamp = useMemo(
    () => (revision == null ? null : new Stamp()),
    [key, revision, owner],
  );
  const track = stamp && (enabled || stamp.seen);
  useEffect(() => {
    if (!track) return;
    const held = observers.get(key) || new RowStamps();
    observers.set(key, held);
    held.add(stamp);
    return () => {
      held.delete(stamp);
      if (!held.size) observers.delete(key);
    };
  }, [key, stamp, track]);
  // Once settled, even by an error, keep the row settled during a refresh.
  // Otherwise a retry on focus cancels and restarts its two other reads.
  const reused = Boolean(enabled && stamp && (stamp.settled || stamp.fresh()));
  const { value, error } = useRead(key, loader, enabled, stamp);
  // A replacement may arrive as a row leaves the screen. Only reuse the
  // answer the row committed at its own original time. The shared cache
  // alone decides when to repeat a missing answer (404, mapped to null).
  useEffect(() => {
    if (!stamp) return;
    stamp.settled =
      enabled && (reused || value !== undefined || Boolean(error));
    if (value != null && cachedResource(key) === value)
      stamp.seen = stamp.updatedAt === resourceTime(key);
  });
  return { value, error, reused };
}

/**
 * One answer of the API, null when it has none: { value, settled }. Nothing is asked without `asked`; what was read
 * before stays. `select` limits what the row keeps, leaving the full answer in the shared resource cache.
 */
function useAnswer(path, params, asked = true, select, load) {
  const urlFor = (query) => `${path}?${new URLSearchParams(query)}`;
  const url = urlFor(params);
  const read = (query, { signal } = {}) =>
    json(urlFor(query), { signal }).catch((error) => {
      if (error.status === 404) return null;
      throw error;
    });
  // F14: only player rows keep their own answer while outside the viewport.
  // Never reuse it for another season or publication, even for an unversioned URL.
  const { manifest, season } = useFootballData();
  const owner = useContext(FollowedOwner);
  const player = Boolean(params?.player || path.startsWith("/api/players/"));
  const revision = player
    ? `${manifest?.defaultSeason || season}:${manifest?.publicationVersion || ""}`
    : null;
  const { value, error, reused } = useRowResource(
    `followed:${url}`,
    (options) => (load ? load(read, params, options) : read(params, options)),
    Boolean(asked),
    revision,
    owner,
  );
  const held = useRef(null);
  if (asked && value !== undefined)
    held.current = { url, value: select ? select(value, params) : value };
  return {
    value: (held.current?.url === url && held.current.value) || null,
    settled: !asked || value !== undefined || Boolean(error || reused),
  };
}

/** One club's season: { figures, settled }; figures null outside the seven projected leagues (F3). */
export function useClubSeason(id) {
  const season = useSeason();
  const directory = useAnswer("/api/clubs/europe", { season }, season && id);
  const league =
    directory.value?.data?.clubs?.find((club) => club.id === id)?.leagueId ??
    null;
  const calendar = useAnswer(
    "/api/fixtures/season",
    { league, season, detail: "nav" },
    league,
  );
  // The public half, then the plan's once it is known (public-half.js).
  const { open, depth } = useDepth("finalPlaces");
  const half = useAnswer(
    "/api/forecasts/season",
    { competition: league, season },
    league,
  );
  const whole = useAnswer(
    "/api/forecasts/season",
    { competition: league, season, depth: "full" },
    league && depth,
  );
  const projection = whole.value || half.value;
  const official = useAnswer(
    "/api/standings",
    { competition: league, season },
    league,
  );
  const matches = calendar.value?.data?.matches;
  const figures = useMemo(
    () =>
      clubFigures(id, {
        matches,
        table: official.value?.tables?.flatMap((table) => table.rows),
        projection: open ? projection : publicProjection(projection),
      }),
    [id, matches, official.value, projection, open],
  );
  return {
    figures,
    settled:
      directory.settled && calendar.settled && half.settled && official.settled,
  };
}

async function readUpcoming(read, params, options) {
  const { personalTeams } = params;
  if (personalTeams.length <= TEAM_LIMIT) return read(params, options);
  const upcoming = [];
  for (let i = 0; i < personalTeams.length; i += TEAM_LIMIT) {
    options?.signal?.throwIfAborted?.();
    const part = await read(
      { ...params, personalTeams: personalTeams.slice(i, i + TEAM_LIMIT) },
      options,
    );
    upcoming.push(...((part?.data ?? part)?.upcoming || []));
  }
  return { upcoming };
}

/** The next matches of followed teams: { matches, settled }. */
export function useUpcoming(ids) {
  const season = useSeason();
  const teams = useMemo(
    () => [...new Set(ids)].filter((id) => TEAM.test(id)).sort(),
    [ids],
  );
  const { value, settled } = useAnswer(
    "/api/read/home-favourites",
    { season, leagues: "all", personalTeams: teams },
    season && teams.length,
    null,
    readUpcoming,
  );
  const matches = useMemo(
    () => upcomingMatches(value?.data ?? value, new Set(teams)),
    [value, teams],
  );
  return { matches, settled };
}

// Only the grades and current club need to outlive a sheet evicted by the shared cache.
// Reusing the same grades on a warm return keeps the top from redrawing (F8, F14).
const playerRows = new WeakMap();
const EMPTY_GRADES = [];
function playerRow(answer, { player }) {
  const data = answer?.data;
  if (!data || typeof data !== "object") return null;
  const previous = playerRows.get(data);
  if (previous && previous.player === player) return previous;
  // Within a page the API orders by match key, not date.
  let latest;
  for (const a of data.appearances || [])
    if (
      a.playerId === player &&
      (!latest || (a.date || "") > (latest.date || ""))
    )
      latest = a;
  const teamId = latest?.teamId;
  const row = {
    player,
    grades: recentGrades(data, player),
    team: data.teams?.find((team) => team.id === teamId) ?? null,
  };
  playerRows.set(data, row);
  return row;
}

/** A player's last grades, his Score Agonetic and his absences, asked while his row is `near` (F14). */
export function usePlayerNotes(id, near) {
  const f = useFootballData();
  const season = followedSeason(f);
  // A summary keeps the appearances, fixtures and teams used by this row.
  const read = useAnswer(
    "/api/read/player",
    {
      season,
      player: id,
      leagues: "all",
      limit: RECENT_READ,
      ...(f.manifest?.capabilities?.actorSummary === true
        ? { detail: "summary" }
        : {}),
    },
    near && season,
    playerRow,
    (read, params, options) =>
      readPlayerPages(read, params, { ...options, count: FOLLOWED_MATCHES }),
  );
  // The grades of every row on screen first, then what stands under the names.
  const rest = near && read.settled;
  const power = useAnswer(
    "/api/rankings/level/player",
    { season, player: id },
    rest && season,
  );
  const injuries = useAnswer(
    `/api/players/${encodeURIComponent(id)}/injuries`,
    undefined,
    rest,
  );
  return {
    grades: read.value?.grades ?? EMPTY_GRADES,
    settled: near && read.settled,
    score: power.value?.player?.score ?? null,
    team: read.value?.team ?? null,
    injuries: injuries.value?.data?.injuries,
  };
}

const SUGGESTED = {
  clubs: ["/api/rankings/power", { kind: "clubs", limit: "24" }],
  players: ["/api/rankings/level", { universe: "men", limit: "24" }],
};

/** The best of the season, or what the words typed find. Each can be retried independently (V6). */
export function useSuggestions(kind, query) {
  const season = useSeason();
  const asked = useDeferredValue(query.trim());
  const searching = asked.length > 1;
  const [path, params] = SUGGESTED[kind];
  const url = `${path}?${new URLSearchParams({ season, ...params })}`;
  const best = useResource(
    `followed:${url}`,
    (options) => json(url, options),
    Boolean(season),
  );
  const found = useResource(
    `followed-search:${kind}:${season}:${asked}`,
    async ({ signal } = {}) => {
      await new Promise((done) => setTimeout(done, 180));
      signal?.throwIfAborted?.();
      return searchIdentities(asked, season, { signal });
    },
    searching && Boolean(season),
  );
  const { value: answer, error, retry } = searching ? found : best;
  const value = useMemo(
    () =>
      answer &&
      (kind === "clubs" ? normalizeSuggestedClubs : normalizeSuggestedPlayers)(
        answer,
      ),
    [answer, kind],
  );
  return { value, error, retry };
}
