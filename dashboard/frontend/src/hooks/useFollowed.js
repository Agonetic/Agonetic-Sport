"use client";
// The reads behind what a person follows (docs/COMPTES_SITE.md, section 12): the API's own answers, asked directly so
// that the sign-in screen does not carry the match pages' code. Each one waits and fails alone (F4).
import {
  useCallback,
  useDeferredValue,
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
  recentGrades,
  upcomingMatches,
} from "../services/followed.js";
import { searchIdentities } from "../services/global-search-client.js";
import { publicProjection } from "../services/public-half.js";
import { json, useResource } from "../services/resources.js";

const FIVE_MINUTES = 300_000;
/** Twice the matches shown: the bench is listed too. */
const READ = 12;
const TEAM = /^t_[A-Za-z0-9]+$/;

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

export const useSeason = () => {
  const f = useFootballData();
  return f.manifest?.defaultSeason || f.season || "";
};

/**
 * One answer of the API, null when it has none: { value, settled }. Nothing is asked without `asked`; what was read
 * before stays. `select` limits what the row keeps, leaving the full answer in the shared resource cache.
 */
function useAnswer(path, params, asked = true, select) {
  const url = `${path}?${new URLSearchParams(params)}`;
  const { value, error } = useResource(
    `followed:${url}`,
    ({ signal } = {}) =>
      json(url, { signal }).catch((failure) => {
        if (/\bHTTP 404\b/.test(failure?.message || "")) return null;
        throw failure;
      }),
    Boolean(asked),
  );
  const held = useRef(null);
  if (asked && value !== undefined)
    held.current = { url, value: select ? select(value, params) : value };
  return {
    value: (held.current?.url === url && held.current.value) || null,
    settled: !asked || value !== undefined || Boolean(error),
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
    settled: directory.settled && calendar.settled && half.settled,
  };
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
    { season, leagues: "all", personalTeams: teams.slice(0, 100).join(",") },
    season && teams.length,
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
  const teamId = data.appearances?.[0]?.teamId;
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
  const season = useSeason();
  const read = useAnswer(
    "/api/read/player",
    { season, player: id, leagues: "all", limit: READ },
    near && season,
    playerRow,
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

/** The best of the season, or what the words typed find: each works without the other (V6). Undefined meanwhile. */
export function useSuggestions(kind, query) {
  const season = useSeason();
  const asked = useDeferredValue(query.trim());
  const searching = asked.length > 1;
  const [path, params] = SUGGESTED[kind];
  const best = useAnswer(path, { season, ...params }, season);
  const found = useResource(
    `followed-search:${kind}:${season}:${asked}`,
    async ({ signal } = {}) => {
      await new Promise((done) => setTimeout(done, 180));
      signal?.throwIfAborted?.();
      return searchIdentities(asked, season, { signal });
    },
    searching && Boolean(season),
  );
  const answer = searching ? found.value : best.value;
  return useMemo(
    () =>
      answer &&
      (kind === "clubs" ? normalizeSuggestedClubs : normalizeSuggestedPlayers)(
        answer,
      ),
    [answer, kind],
  );
}
