import { navMatch } from "../../dashboard/frontend/src/services/match-nav.js";

const DAY = 86_400_000;

/** A round robin (circle method), one round per week. Reverse the venues on alternate legs. */
export function roundRobin(clubs, start, matchesPerDay, legs = 2) {
  const rounds = [];
  let ring = Array.from({ length: clubs - 1 }, (_, i) => i + 1);
  for (let r = 0; r < clubs - 1; r++) {
    const order = [0, ...ring], pairs = [];
    for (let i = 0; i < clubs / 2; i++) {
      const left = order[i], right = order[clubs - 1 - i];
      pairs.push(r % 2 ? [right, left] : [left, right]);
    }
    rounds.push(pairs);
    ring = [ring.at(-1), ...ring.slice(0, -1)];
  }
  const all = Array.from({ length: legs }, (_, leg) =>
    leg % 2 ? rounds.map((pairs) => pairs.map(([h, a]) => [a, h])) : rounds,
  ).flat();
  return all.flatMap((pairs, r) =>
    pairs.map(([h, a], i) => ({
      round: r + 1,
      h,
      a,
      t: start + r * 7 * DAY + Math.floor(i / matchesPerDay) * DAY + (i % matchesPerDay) * 7_200_000,
    })),
  );
}

export const toNav = (list) => ({
  matches: list.map(navMatch),
  rounds: Object.fromEntries(list.filter((r) => r.round_name).map((r) => [r.id, { name: r.round_name, playoff: false }])),
});
export const placed = (groups) => Object.fromEntries(groups.flatMap((g) => g.matches.map((m) => [m.id, g.name])));
export const truth = (list) => Object.fromEntries(list.map((r) => [r.id, String(r._round)]));
