/**
 * The players of a position who play most like one of them (Plus, dashboard/shared/plan-access.js), over his whole
 * profile and for each role he is read in. Worked out here, never in the browser (reserved-analyses.js): the page sends
 * the position's percentiles, which every visitor sees, and gets the ranking back.
 */
import { ROLE_PROFILES, STYLE_KEYS } from "../services/scouting.js";

/** `keys` and `rows`: [id, percentile of each key or null]. The answer's `parts` are indices of `keys`, closest first. */
export function similarProfiles({ keys, target, rows, rolesFor }) {
  const own = rows.find((row) => row[0] === target)?.slice(1);
  if (!own) return { all: [], roles: {} };
  // Missing or unfamiliar position hints keep the complete answer.
  const roles = ROLE_PROFILES.filter((role) => role.groups.includes(rolesFor));
  const rank = (wanted, least) => {
    const at = wanted.map((key) => keys.indexOf(key));
    const known = at.filter((i) => i >= 0 && own[i] != null);
    const required = least(known.length);
    const out = [];
    // A role has very few metrics. Insert their indices in distance order,
    // keeping ties in the original order and summing in the same order as before.
    const distances = new Float64Array(keys.length);
    for (const row of rows) {
      if (row[0] === target) continue;
      const parts = [];
      let sum = 0;
      for (const i of known) {
        const value = row[i + 1];
        if (value == null) continue;
        const gap = Math.abs(own[i] - value);
        sum += gap;
        distances[i] = gap;
        let j = parts.length;
        while (j && distances[parts[j - 1]] > gap) {
          parts[j] = parts[j - 1];
          j--;
        }
        parts[j] = i;
      }
      if (!parts.length || parts.length < required) continue;
      out.push([
        row[0],
        Math.round((100 - sum / parts.length) * 1e4) / 1e4,
        parts,
      ]);
    }
    return out.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  };
  return {
    // A handful of shared indicators must not pass for a full profile.
    all: rank(STYLE_KEYS, (known) => Math.max(5, Math.ceil(known * 0.75))),
    // A role asks for every one of its figures.
    roles: Object.fromEntries(
      (roles.length ? roles : ROLE_PROFILES).map((role) => [
        role.id,
        rank(role.keys, () => role.keys.length),
      ]),
    ),
  };
}
