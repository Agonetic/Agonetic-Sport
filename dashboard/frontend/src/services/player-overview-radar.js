import { completeMetric, rankMetric, SCOUT_METRICS } from "./scouting.js";
import { percentile } from "./player-profile.js";

const OUTFIELD = [
  "goals",
  "assists",
  "chancesCreated",
  "shotsOnTarget",
  "duelsWon",
  "recoveries",
];
const KEEPER = [
  "saves",
  "goalsPrevented",
  "passesAccurate",
  "recoveries",
  "clearances",
  "touches",
];
export function overviewRadarValues(profile, cohorts) {
  const group = profile.role?.group;
  const axes = group === "G" ? KEEPER : OUTFIELD;
  const distributions = cohorts.groups.get(group)?.distributions;
  return axes.map((key) => {
    const values = distributions?.[key] || [];
    const rank = rankMetric(profile, key, cohorts, values);
    const value =
      profile.minutes >= cohorts.minMinutes && completeMetric(profile, rank)
        ? rank.value
        : null;
    const peers = values.length;
    const mean = peers
      ? values.reduce((sum, item) => sum + item, 0) / peers
      : null;
    return {
      key,
      label: SCOUT_METRICS[key].label,
      value,
      mean,
      percentile: rank.percentile,
      meanPercentile:
        peers >= cohorts.minPeers ? percentile(values, mean) : null,
      minimum: peers ? Math.min(0, values[0], value ?? 0) : null,
      maximum: peers ? Math.max(0, values[peers - 1], value ?? 0) : null,
      peers,
    };
  });
}
