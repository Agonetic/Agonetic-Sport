/**
 * The players a player is ranked among on his page: which are asked for, which are kept, and what the first view shows
 * of them. The page's own code and the server's (server/player-first.js) both read it: one question, the same ranks.
 */
import { isCoreStat } from "../../../shared/core-stats.js";
import { nationalFlagCode } from "./national-flags.js";
import {
  cohortGroupParams,
  compactScope,
  playerReadParams,
} from "./compact-reads.js";
import { advancedMetric, SCOUT_METRICS } from "./scouting.js";
import { MIN_SEASON_MINUTES, seasonMetric } from "./season-player.js";

/** The club he played most for in `rows`; `includeSelection`: else his national team. */
export function profileTeam(rows, teams, season, includeSelection = false) {
  const minutes = new Map();
  for (const row of rows)
    if (row.teamId)
      minutes.set(
        row.teamId,
        (minutes.get(row.teamId) || 0) + (row.minutes || 0),
      );
  const known = new Map((teams || []).map((item) => [item.id, item]));
  let selection = null;
  for (const [teamId] of [...minutes].sort((a, b) => b[1] - a[1])) {
    const info = known.get(teamId);
    const name = info?.name || rows.find((row) => row.teamId === teamId)?.team;
    if (!name) continue;
    const team = { id: teamId, name, imageUrl: info?.imageUrl };
    if (!nationalFlagCode(name, season)) return team;
    if (includeSelection) selection ||= team;
  }
  return selection;
}

const LEAGUE_ID = /^l_(?:[A-Za-z0-9]{6}|v\d{7})$/;

/**
 * The read of the players he is ranked among. `subject`: his season, finished matches only; `hints`: what the profile
 * says of them (minutes, clubs of his level, a women's club). `eligible`: enough of him is known for the overview to rank him.
 */
export function playerCohort(f, filters, { id, subject, overview, hints }) {
  const leagues = subject?.rows.every(
    ({ leagueId }) => leagueId && (!f.compactMode || LEAGUE_ID.test(leagueId)),
  )
    ? subject.leagueIds
    : undefined;
  // Overview, Stats avancées and similar profiles rank against one cohort:
  // the whole position group in the selected competitions.
  const group = cohortGroupParams(
    f.manifest,
    subject?.minutes >= MIN_SEASON_MINUTES ? subject.role?.group : undefined,
  );
  const params = playerReadParams(id ? { ...f, filters } : f, {
    cohort: true,
    limit: 100,
    ...(id && f.manifest?.capabilities?.playerCohortFilters === true
      ? { minTotalMinutes: hints.minTotalMinutes, teams: hints.teams }
      : {}),
  });
  // A women's club player's peers play in her competitions, none of them the men's the directory opens on.
  if (hints.apart && leagues?.length) params.leagues = compactScope(leagues);
  // Always scope player detail cohorts (including Comparaison) to the actor's
  // position group: PlayerScoutCompare only ranks peers in cohorts.groups.get(group).
  if (overview) Object.assign(params, group);
  else if (id)
    Object.assign(params, cohortGroupParams(f.manifest, subject?.role?.group));
  return {
    params,
    eligible: Boolean(Object.keys(group).length && leagues?.length),
    // The player, the scope and the group, whatever the minutes and the clubs: toggling « niveau comparable » or
    // lowering the minutes reads again at once.
    key: `${id || "directory"}:${f.season}:${params.leagues}:${params.group || params.pos || ""}:${params.match}:${params.from}:${params.to}`,
  };
}

/** Himself and the players of the clubs of his club's level (`peers`: levelPeerClubs), or all. */
export function profilesOfLevel(profiles, peers, id) {
  if (!peers) return profiles;
  const kept = profiles.filter(
    (peer) =>
      peer.id === id ||
      (peer.teamIds || []).some((teamId) => peers.ids.has(teamId)),
  );
  // When the server already filtered the list, keep its identity. Expanding
  // the scope can then reuse its ranks until the larger group arrives.
  return kept.length === profiles.length ? profiles : kept;
}

/** Pizza axes per position line, ordered by phase of play. */
export const PIZZA_KEYS = {
  G: [
    "saves",
    "goalsPrevented",
    "passesAccurate",
    "passAccuracy",
    "touches",
    "recoveries",
    "clearances",
  ],
  D: [
    "chancesCreated",
    "passesFinalThird",
    "passesAccurate",
    "passAccuracy",
    "touches",
    "duelsWon",
    "duelRate",
    "tackles",
    "interceptions",
    "recoveries",
    "clearances",
    "blocks",
  ],
  M: [
    "goals",
    "xg",
    "chancesCreated",
    "passesFinalThird",
    "dribbles",
    "passesAccurate",
    "passAccuracy",
    "touches",
    "duelsWon",
    "tackles",
    "interceptions",
    "recoveries",
  ],
  O: [
    "goals",
    "xg",
    "shots",
    "shotsOnTarget",
    "touchesBox",
    "assists",
    "chancesCreated",
    "bigChancesCreated",
    "passesFinalThird",
    "dribbles",
    "duelsWon",
    "recoveries",
  ],
};
PIZZA_KEYS.F = PIZZA_KEYS.O;

/** His ranks on the axes of his position; without a reliable one, his figure alone. */
export function percentileRanks(profile, cohorts) {
  return (PIZZA_KEYS[profile.role?.group] || PIZZA_KEYS.O)
    .filter(
      (key) =>
        SCOUT_METRICS[key]?.rankable &&
        // Left out of what everyone reads, a figure of the plan is no gap in his season (public-half.js).
        (isCoreStat(key) || profile.stats[key] || profile.ratios?.[key]),
    )
    .map((key) => {
      const ranked = advancedMetric(profile, key, cohorts);
      return {
        key,
        value: ranked?.value ?? seasonMetric(profile, key, "per90").value,
        percentile: ranked?.percentile ?? null,
        rank: ranked?.rank,
        peers: ranked?.peers,
      };
    });
}
