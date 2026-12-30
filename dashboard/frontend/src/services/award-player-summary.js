import { overAll } from "../../../shared/named-figures.js";

// Season totals are distinct from award points. Every per-90 uses only
// the minutes for which that particular metric was actually observed: all
// of them for a goal or an assist, which the source names in every match.
export function awardPlayerSummary(appearances, playerId, season, before) {
  const games = new Map();
  for (const a of appearances) {
    if (
      a.playerId !== playerId ||
      a.season !== season ||
      (before && (!/^\d{4}-\d{2}-\d{2}$/.test(a.date) || a.date >= before)) ||
      !a.matchId ||
      !Number.isFinite(a.minutes) ||
      a.minutes <= 0
    )
      continue;
    games.set(a.matchId, a);
  }
  const played = [...games.values()];
  return {
    count: played.length,
    minutes: played.reduce((n, a) => n + a.minutes, 0),
    starts: played.every((a) => typeof a.starter === "boolean")
      ? played.filter((a) => a.starter).length
      : null,
    recent: played
      .filter((a) => a.date)
      .sort((a, b) => a.date.localeCompare(b.date))
      .slice(-5),
    metric(key) {
      const reliable = played.filter((game) => game.statsReliable !== false),
        known = reliable.filter((game) => Number.isFinite(game[key]));
      if (!known.length) return null;
      const total = known.reduce((n, game) => n + game[key], 0),
        sum = (games) => games.reduce((n, game) => n + game.minutes, 0),
        all = { matches: reliable.length, minutes: sum(reliable) },
        minutes = overAll(key, all) ? all.minutes : sum(known);
      return { total, minutes, rate: (90 * total) / minutes };
    },
  };
}
