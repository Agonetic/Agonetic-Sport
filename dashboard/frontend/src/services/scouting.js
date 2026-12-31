import { isCoreStat } from "../../../shared/core-stats.js";
import { isNumber } from "./format.js";
import { bound, percentile } from "../../../shared/player-profile.js";
import {
  MIN_SEASON_MINUTES,
  MIN_SEASON_PEERS,
  SEASON_METRICS,
  seasonMetric,
} from "./season-player.js";

export const SCOUTING_VERSION = "vega-descriptive-v1";
export const SCOUT_METRICS = Object.fromEntries(
  Object.entries(SEASON_METRICS).map(([key, value]) => [
    key,
    {
      ...value,
      // Every measure is ranked where it is observed on all of a player's matches:
      // the API gives a blank its zero where the source publishes the statistic.
      rankable: true,
    },
  ]),
);

/** A column of the directory anyone may read: a main figure, or none of a profile's figures (a score, a grade). */
export const isOpenColumn = (key, open) =>
  open || !SCOUT_METRICS[key] || isCoreStat(key);
export const METRIC_PRESETS = {
  overview: {
    label: "Vue d’ensemble",
    keys: [
      "xg",
      "chancesCreated",
      "passesAccurate",
      "recoveries",
      "duelsWon",
      "touchesBox",
    ],
  },
  attack: {
    label: "Attaque",
    keys: ["goals", "xg", "npxg", "shots", "shotsOnTarget", "touchesBox"],
  },
  creation: {
    label: "Création",
    keys: [
      "assists",
      "xa",
      "chancesCreated",
      "passesFinalThird",
      "dribbles",
      "passAccuracy",
    ],
  },
  defence: {
    label: "Défense",
    keys: [
      "tackles",
      "interceptions",
      "recoveries",
      "duelsWon",
      "duelRate",
      "clearances",
    ],
  },
  keeper: {
    label: "Gardien",
    keys: [
      "saves",
      "goalsPrevented",
      "passesAccurate",
      "passAccuracy",
      "touches",
      "recoveries",
    ],
  },
};
export const ROLE_PROFILES = [
  {
    id: "recovery",
    label: "Récupération",
    groups: ["D", "M", "O"],
    keys: ["recoveries", "interceptions", "tackles"],
  },
  {
    id: "defending",
    label: "Défense de surface",
    groups: ["D"],
    keys: ["clearances", "blocks", "duelsWon"],
  },
  {
    id: "build",
    label: "Construction",
    groups: ["D", "M", "G"],
    keys: ["passesAccurate", "passAccuracy", "touches"],
  },
  {
    id: "creation",
    label: "Création",
    groups: ["M", "O", "F"],
    keys: ["chancesCreated", "passesFinalThird", "passesAccurate"],
  },
  {
    id: "dribbling",
    label: "Percussion",
    groups: ["M", "O", "F"],
    keys: ["dribbles", "touchesBox", "chancesCreated"],
  },
  {
    id: "finishing",
    label: "Présence offensive",
    groups: ["O", "F"],
    keys: ["xg", "shots", "touchesBox"],
  },
  {
    id: "shotstopper",
    label: "Arrêts",
    groups: ["G"],
    keys: ["saves", "goalsPrevented"],
  },
];
const equalWeights = (keys) =>
  keys.map((key) => ({ key, weight: 1, direction: "max" }));

export const DEFAULT_INDEX = {
  name: "Mon indice",
  minMinutes: MIN_SEASON_MINUTES,
  weights: equalWeights(["passesAccurate", "chancesCreated", "recoveries"]),
};

export function profileValue(profile, key, basis = "per90") {
  if (!profile) return null;
  if (key === "minutes" || key === "matches" || key === "grade")
    return profile[key];
  return seasonMetric(profile, key, basis).value;
}

export function median(values) {
  return sortedMedian(values.filter(isNumber).sort((a, b) => a - b));
}

function sortedMedian(ordered) {
  const i = Math.floor(ordered.length / 2);
  return ordered.length
    ? ordered.length % 2
      ? ordered[i]
      : (ordered[i - 1] + ordered[i]) / 2
    : null;
}

// A zero measured in every match is a value. A partial measure is not.
export const completeMetric = (profile, metric) =>
  isNumber(metric.value) &&
  metric.count === profile.matches &&
  metric.minutes === profile.minutes;

/** One shared, unfiltered-by-statistical-threshold cohort for all research views. */
export function buildCohorts(profiles, minMinutes = MIN_SEASON_MINUTES) {
  const groups = new Map();
  const metrics = Object.entries(SCOUT_METRICS);
  for (const profile of profiles) {
    const group = profile.role?.group;
    if (!group || !profile.matches || profile.minutes < minMinutes) continue;
    if (!groups.has(group))
      groups.set(group, { profiles: [], distributions: {} });
    const cohort = groups.get(group);
    cohort.profiles.push(profile);
    for (const [key, definition] of metrics) {
      const metric = seasonMetric(profile, key, "per90");
      if (definition.rankable && completeMetric(profile, metric))
        (cohort.distributions[key] ||= []).push(metric.value);
    }
  }
  for (const cohort of groups.values()) {
    // Reuse a numeric sort buffer across metrics, keeping the public arrays.
    // The stable comparator also preserves the input order of -0 and +0.
    let buffer;
    for (const values of Object.values(cohort.distributions)) {
      if (values.length < 128 || values.some((v) => Object.is(v, -0))) {
        values.sort((a, b) => a - b);
        continue;
      }
      buffer ??= new Float64Array(cohort.profiles.length);
      const sorted = buffer.subarray(0, values.length);
      sorted.set(values);
      sorted.sort();
      for (let i = 0; i < values.length; i++) values[i] = sorted[i];
    }
  }
  return {
    groups,
    minMinutes,
    minPeers: MIN_SEASON_PEERS,
    version: SCOUTING_VERSION,
  };
}

const distribution = (profile, key, cohorts) =>
  cohorts.groups.get(profile.role?.group)?.distributions[key] || [];

// A comparison of a whole position only needs the percentile. Keep the
// eligibility rule shared with the detailed figures for a selected player.
export function metricPercentile(
  profile,
  key,
  cohorts,
  values = distribution(profile, key, cohorts),
  value = seasonMetric(profile, key, "per90"),
) {
  return SCOUT_METRICS[key]?.rankable &&
    profile.minutes >= cohorts.minMinutes &&
    completeMetric(profile, value) &&
    values.length >= cohorts.minPeers
    ? percentile(values, value.value)
    : null;
}

export function rankMetric(
  profile,
  key,
  cohorts,
  values = distribution(profile, key, cohorts),
) {
  const value = seasonMetric(profile, key, "per90");
  return {
    ...value,
    peers: values.length,
    percentile: metricPercentile(profile, key, cohorts, values, value),
    median: sortedMedian(values),
  };
}

const QUANTILES = [0.1, 0.25, 0.5, 0.75, 0.9];

function quantile(sorted, p) {
  const index = (sorted.length - 1) * p,
    low = Math.floor(index),
    high = Math.ceil(index);
  return sorted[low] + (sorted[high] - sorted[low]) * (index - low);
}

/** One ranked metric against the player's position cohort, or null when the
 *  coverage or the cohort size does not allow a reliable rank. */
export function advancedMetric(profile, key, cohorts) {
  const definition = SCOUT_METRICS[key];
  const values = cohorts.groups.get(profile.role?.group)?.distributions[key];
  if (!definition?.rankable || !values?.length) return null;
  const ranked = rankMetric(profile, key, cohorts, values);
  if (ranked.percentile == null) return null;
  const inverted = Boolean(definition.lowerIsBetter);
  // The same sorted bounds as the percentile, excluding all ties.
  const boundary = bound(values, ranked.value, inverted);
  const better = inverted ? boundary : values.length - boundary;
  const unit = definition.unit || "";
  return {
    key,
    label: definition.ratio ? `${definition.label} (%)` : definition.label,
    value: ranked.value,
    total: seasonMetric(profile, key, "total").value,
    percentile: inverted ? 100 - ranked.percentile : ranked.percentile,
    rank: better + 1,
    peers: values.length,
    dist: QUANTILES.map((p) => quantile(values, p)),
    decimals: unit ? 1 : 2,
    unit,
    inverted,
  };
}

/** Display percentile oriented so higher is always better (inverts `lowerIsBetter` metrics). */
export function displayMetricPercentile(key, rawPercentile) {
  if (rawPercentile == null) return null;
  return SCOUT_METRICS[key]?.lowerIsBetter
    ? 100 - rawPercentile
    : rawPercentile;
}

const totalWeight = (weights) =>
  weights.reduce((sum, item) => sum + item.weight, 0);
const indexScore = (item, centile) =>
  centile == null ? null : item.direction === "min" ? 100 - centile : centile;
const indexContribution = (item, score, total) =>
  score == null ? null : (score * item.weight) / total;

export function customIndex(profile, cohorts, config = DEFAULT_INDEX) {
  if (
    config.weights.some((w) => w.weight > 0 && !SCOUT_METRICS[w.key]?.rankable)
  )
    return {
      value: null,
      parts: [],
      reason: "Un indicateur choisi ne permet pas un classement fiable.",
    };
  const weights = config.weights.filter(
    (w) => SCOUT_METRICS[w.key]?.rankable && isNumber(w.weight) && w.weight > 0,
  );
  if (!weights.length)
    return {
      value: null,
      parts: [],
      reason: "Choisir au moins un indicateur pondéré.",
    };
  const total = totalWeight(weights);
  const parts = weights.map((item) => {
    const ranked = rankMetric(profile, item.key, cohorts);
    const score = indexScore(item, ranked.percentile);
    return {
      ...item,
      ...ranked,
      score,
      share: item.weight / total,
      contribution: indexContribution(item, score, total),
    };
  });
  return {
    value: parts.every((p) => isNumber(p.contribution))
      ? parts.reduce((sum, p) => sum + p.contribution, 0)
      : null,
    parts,
    reason:
      "Les indicateurs doivent couvrir tous les matchs joués ; 30 joueurs comparables et le minimum de minutes sont requis.",
    version: SCOUTING_VERSION,
  };
}

/** Reuse the selected role's validated weights without making a breakdown
 * for every peer. Add contributions in the same order to preserve exact ties. */
export function peerRoleScore(profile, cohorts, role) {
  const total = totalWeight(role.parts);
  let value = 0;
  for (const item of role.parts) {
    const score = indexScore(
      item,
      metricPercentile(profile, item.key, cohorts),
    );
    const contribution = indexContribution(item, score, total);
    if (!isNumber(contribution)) return null;
    value += contribution;
  }
  return value;
}

export function roleAssessments(profile, cohorts) {
  return ROLE_PROFILES.filter((role) =>
    role.groups.includes(profile.role?.group),
  )
    .map((role) => ({
      ...role,
      ...customIndex(profile, cohorts, {
        weights: equalWeights(role.keys),
      }),
    }))
    .sort((a, b) => (b.value ?? -1) - (a.value ?? -1));
}

export const STYLE_KEYS = [
  "shots",
  "touchesBox",
  "chancesCreated",
  "passesFinalThird",
  "dribbles",
  "touches",
  "passesAccurate",
  "passAccuracy",
  "duelsWon",
  "duelRate",
  "tackles",
  "interceptions",
  "recoveries",
  "clearances",
  "saves",
];
/** Players of his position on a par with him in his best role: who to set beside him first. */
export function comparablePlayers(profile, cohorts, limit = 6) {
  const best = roleAssessments(profile, cohorts)[0];
  if (best?.value == null) return [];
  return (cohorts.groups.get(profile.role?.group)?.profiles || [])
    .flatMap((peer) => {
      if (peer.id === profile.id) return [];
      const value = peerRoleScore(peer, cohorts, best);
      return value == null ? [] : [[Math.abs(value - best.value), peer]];
    })
    .sort((a, b) => a[0] - b[0] || b[1].minutes - a[1].minutes)
    .slice(0, limit)
    .map(([, peer]) => peer);
}

export function cohortTraits(profile, cohorts) {
  const values = STYLE_KEYS.map((key) => ({
    key,
    ...rankMetric(profile, key, cohorts),
  })).filter((x) => x.percentile != null);
  return {
    high: [...values].sort((a, b) => b.percentile - a.percentile).slice(0, 3),
    low: [...values].sort((a, b) => a.percentile - b.percentile).slice(0, 3),
  };
}
