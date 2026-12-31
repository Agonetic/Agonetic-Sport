/**
 * The players of his position who play most like a player, worked out by the site's server for the plans that open it
 * (server/similar-profiles.js). Here: the question, and the answer joined to the players on the page.
 */
import { useMemo } from "react";
import { useReservedAnalysis } from "./reserved-analysis.js";
import { ROLE_PROFILES, STYLE_KEYS, metricPercentile } from "./scouting.js";

const PLAYER = /^p_(?:[A-Za-z0-9]{6}|v\d{7})$/;
const KEYS = [
  ...new Set([...STYLE_KEYS, ...ROLE_PROFILES.flatMap((role) => role.keys)]),
];

export function similarQuestion(profile, cohorts) {
  const group = cohorts.groups.get(profile.role?.group);
  const peers = group?.profiles || [];
  const columns = KEYS.map((key) => group?.distributions[key] || []);
  const row = (player) => [
    player.id,
    ...KEYS.map((key, i) => metricPercentile(player, key, cohorts, columns[i])),
  ];
  return {
    keys: KEYS,
    target: profile.id,
    rows: [profile, ...peers.filter((peer) => peer.id !== profile.id)].map(row),
  };
}

/** Rank among players in this cohort. Global neighbours also show their local figures below the cutoff. */
export function similarShown(
  answer,
  role,
  profile,
  cohorts,
  limit = Infinity,
  extraIds = [],
) {
  const rows = role ? answer?.roles[role] : answer?.all;
  if (!rows?.length) return [];
  const players = new Map();
  for (const player of cohorts.groups.get(profile.role?.group)?.profiles || [])
    players.set(player.id, player);
  const visible = new Set(extraIds);
  const shown = [];
  let rank = 0;
  for (const [id, similarity, parts] of rows) {
    const peer = players.get(id);
    if (!peer) continue;
    rank++;
    if (rank <= limit) visible.add(id);
    if (visible.has(id))
      shown.push({
        profile: peer,
        rank,
        similarity,
        parts: parts.map((i) => KEYS[i]),
      });
  }
  return shown;
}

export function useSimilarProfiles(profile, cohorts) {
  const request = useMemo(() => {
    const question = similarQuestion(profile, cohorts);
    const group = profile.role?.group;
    // The page can only pick roles of this position. With site IDs even
    // 15,000 rows leave room for the hint under the 2 MiB question limit.
    if (
      ROLE_PROFILES.some((role) => role.groups.includes(group)) &&
      question.rows.every(([id]) => PLAYER.test(id))
    )
      question.rolesFor = group;
    return question;
  }, [profile, cohorts]);
  return useReservedAnalysis("similar-profiles", request);
}
