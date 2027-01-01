import { useMemo } from "react";
import { useFootball } from "./FootballContext.jsx";
import { useDepth } from "./useAccess.js";
import {
  anchored,
  leaguePhaseMatches,
  leagueStakesSteps,
  stakeOf,
} from "../services/analysis-models.js";
import {
  seasonProjectionResource,
  winProbabilityResource,
} from "../services/forecasts.js";
import { loadMatchNav } from "../services/match-nav.js";
import { inSlices, pool } from "../services/pool.js";
import { json, primeHeldResource, useResource } from "../services/resources.js";
import { projectionZones } from "../services/standings-zones.js";

// A busy Saturday has 145 matches in 35 competitions: the first ones in the page's order.
const LEAGUES = 14,
  MATCHES = 80;
/** Fewer replays than the club's page: several leagues are played at once. */
const RUNS = 2000;

// A partial response must not replace the match page's curve. An explicit null means a 404.
const answered = (id, value) =>
  value === null ||
  (value?.match === id &&
    value.model &&
    value.inplay &&
    value.rates &&
    Array.isArray(value.events) &&
    Array.isArray(value.points) &&
    (value.status === "in_play" ||
      (value.status === "not_started" && value.points.length === 1) ||
      (value.status === "finished" &&
        value.points.length === (value.extraTime ? 121 : 91))) &&
    value.points.every((point, minute) => point?.minute === minute));

/**
 * Two reads at once, each for at most sixteen played matches. Only the cache's loaders
 * join a group: fresh values and pending reads already have an answer. Keep each whole
 * curve under its usual key for the card and the match page.
 */
function playedMatches(ids, signal, before) {
  // Split small days too, so one refused request cannot take every forecast away.
  const size = Math.min(16, Math.ceil(ids.length / 2));
  let legacy = false,
    down = false;
  async function together(misses) {
    const needed = misses.filter(
      (m) => !m.signal.aborted && /^m_(?:[A-Za-z0-9]{6}|v\d{7})$/.test(m.id),
    );
    if (legacy || needed.length < 2) return;
    // A card on another page may still hold a member of this group.
    const controller = new AbortController();
    const leave = () => {
      if (needed.every((m) => m.signal.aborted)) controller.abort();
    };
    for (const m of needed) m.signal.addEventListener("abort", leave);
    const ask = () =>
      json(
        "/api/forecasts/live?" +
          new URLSearchParams({ matches: needed.map((m) => m.id).join() }),
        { signal: controller.signal },
      );
    try {
      // One failure would take up to sixteen forecasts out of the day's figures: the group is
      // asked once more. Never after a refusal or a throttle, nor once the API failed twice.
      const result = await ask().catch((error) => {
        if (down || error.throttled || !(error.status >= 500)) throw error;
        return ask().catch((again) => {
          down = true;
          throw again;
        });
      });
      if (result?.matches) return result.matches;
    } catch (error) {
      // An older API refuses the parameter. Never multiply a throttle or a server failure.
      if (![400, 404].includes(error.status)) throw error;
    } finally {
      for (const m of needed) m.signal.removeEventListener("abort", leave);
    }
    legacy = true;
  }
  return async () => {
    while (ids.length && !signal.aborted) {
      const misses = [];
      let group;
      // On an older API, four concurrent single reads per group at most.
      const slots = Array(4).fill(Promise.resolve());
      await Promise.all(
        ids.splice(0, size).map(async (id) => {
          const [key, single] = winProbabilityResource(id);
          const load = async ({ signal }) => {
            misses.push({ id, signal });
            // All loaders started in this turn join before the request leaves.
            group ??= Promise.resolve().then(() => together(misses));
            const value = (await group)?.[id];
            if (answered(id, value)) return value;
            const answer = slots.shift().then(() => {
              signal.throwIfAborted();
              return single({ signal });
            });
            slots.push(answer.catch(() => {}));
            return answer;
          };
          const answer = await primeHeldResource(key, load, { signal }).catch(
            () => null,
          );
          const first = answer?.points?.[0];
          if (first && !(first.minute > 1)) before.set(id, first);
        }),
      );
    }
  };
}

/** What the day's coming matches of one league change for their clubs: Map(match → [stake]).
 * In steps, as leagueStakesSteps. */
function* stakes(league, matches, projection, targets) {
  if (!projection?.teams?.length || !targets.length) return new Map();
  const zones = projectionZones(league, projection.teams);
  const goals = new Map(
    projection.teams.map((team) => [team.id, stakeOf(team.places, zones)]),
  );
  const phase = zones.includes("ko") ? leaguePhaseMatches(matches) : matches;
  const odds = yield* leagueStakesSteps(phase, {
    targets,
    reaches: (place, club) => goals.get(club)?.reaches(place) ?? false,
    official: projection.teams,
    runs: RUNS,
  });
  return new Map(
    [...(odds || [])].map(([id, clubs]) => [
      id,
      [...clubs]
        .filter(([club]) => goals.get(club))
        .map(([club, values]) => {
          const goal = goals.get(club),
            moved = anchored(values, goal.share);
          return {
            club,
            key: goal.key,
            now: goal.share,
            odds: moved,
            gap: moved.win - moved.loss,
          };
        })
        .sort((a, b) => b.gap - a.gap),
    ]),
  );
}

/**
 * groups: the day's competitions in the page's order, [{id, entries: [{fixture, kickoff}]}].
 * Each match with its forecast before kick-off, its expected goals and what it changes in the
 * season. { matches, total, loading, error, retry }.
 */
export default function useDayAnalysis(groups) {
  const f = useFootball();
  const { open: places, depth } = useDepth("finalPlaces", f.manifest);
  const version = f.manifest?.publicationVersion || "";
  const kept = useMemo(() => {
    let room = MATCHES;
    return groups
      .filter((group) => group.id)
      .slice(0, LEAGUES)
      .flatMap((group) => {
        const list = group.entries.slice(0, room);
        room -= list.length;
        return list.length ? [{ id: group.id, entries: list }] : [];
      });
  }, [groups]);
  const key = kept
    .flatMap((group) =>
      group.entries.map((e) => e.fixture.id + e.fixture.status[0]),
    )
    .join();
  const resource = useResource(
    `day-analysis:${version}:${places ? depth || "legacy" : "public"}:${key}`,
    async ({ signal }) => {
      const seasons = new Map(),
        projections = new Map(),
        before = new Map(),
        changes = new Map();
      const season = (group) => group.entries[0].fixture.season || f.season;
      const open = (group) =>
        group.entries.filter((e) => e.fixture.rates).map((e) => e.fixture.id);
      const missed = () => null;
      const played = playedMatches(
        kept
          .flatMap((group) => group.entries)
          .filter((e) => e.fixture.status === "finished")
          .map((e) => e.fixture.id),
        signal,
        before,
      );
      await pool(
        [
          ...kept.map((group) => async () => {
            const read = await primeHeldResource(
              `match-nav:${group.id}:${season(group)}:${version}`,
              ({ signal } = {}) =>
                loadMatchNav(
                  f,
                  { league: group.id, season: season(group) },
                  { signal },
                ),
              { signal },
            ).catch(missed);
            seasons.set(group.id, read?.matches || []);
          }),
          ...kept
            .filter((group) => places && open(group).length)
            .map((group) => async () => {
              projections.set(
                group.id,
                await primeHeldResource(
                  ...seasonProjectionResource(group.id, season(group), depth),
                  { signal },
                ).catch(missed),
              );
            }),
          ...Array(2).fill(played),
        ],
        // A day already left asks for nothing more, and is not calculated.
        (read) => signal.aborted || read(),
      );
      const leagues = function* () {
        for (const group of kept)
          for (const [id, list] of yield* stakes(
            group.id,
            seasons.get(group.id),
            projections.get(group.id),
            open(group),
          ))
            changes.set(id, list);
      };
      await inSlices(leagues(), signal);
      const side = (team, score, xg) => ({
        id: team?.id,
        name: team?.name || "",
        imageUrl: team?.image_url ?? team?.imageUrl,
        score: score ?? null,
        xg: xg ?? null,
      });
      return kept.flatMap((group) => {
        const known = new Map(seasons.get(group.id).map((m) => [m.id, m]));
        return group.entries.map(({ fixture, kickoff }) => {
          const row = known.get(fixture.id);
          return {
            id: fixture.id,
            league: group.id,
            season: fixture.season || f.season,
            kickoff,
            finished: fixture.status === "finished",
            home: side(fixture.home_team, fixture.score_home, row?.home.xg),
            away: side(fixture.away_team, fixture.score_away, row?.away.xg),
            outcome: row?.outcome,
            before: before.get(fixture.id) || null,
            forecast: fixture.forecast || null,
            rates: fixture.rates || null,
            stakes: changes.get(fixture.id) || [],
          };
        });
      });
    },
    Boolean(kept.length && f.statusKnown),
  );
  return {
    matches: resource.value || null,
    total: groups.reduce((sum, group) => sum + group.entries.length, 0),
    error: resource.error,
    retry: resource.retry,
  };
}
