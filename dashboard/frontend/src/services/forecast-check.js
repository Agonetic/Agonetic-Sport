// What a played match's forecast said, beside what happened. Failure modes: docs/FAILURE_MODES_TOOLS.md section 13.
import { MAX_GOALS, scoreGrid } from "../../../shared/inplay.js";
import { matchForecast } from "./cup-matches.js";
import { probabilityLines } from "./forecasts.js";

const SIDES = ["home", "draw", "away"];

/** How a result stood in its forecast: below one in five a surprise; a favourite starts at 45 %. */
function rankOf(p, top) {
  if (p < 0.2) return "surprise";
  if (top < 0.45) return "open";
  return p === top ? "expected" : "against";
}

function goalFigures(rates, rho, [home, away]) {
  if (!(rates?.home > 0 && rates.away > 0))
    return { rates: null, over: null, both: null, likely: null, exact: null };
  // Keep the Poisson modes and the final score before the pooled last cells.
  // Bound the grid even for implausible scores and withhold a mode beyond it.
  const peak = Math.floor(Math.max(rates.home, rates.away)),
    top = Math.min(64, Math.max(MAX_GOALS, 1 + Math.max(peak, home, away))),
    grid = scoreGrid(rates.home, rates.away, rho ?? 0, top),
    likely = { score: [0, 0], p: -1 };
  let over = 0,
    both = 0;
  grid.forEach((row, i) =>
    row.forEach((p, j) => {
      if (i + j > 2) over += p;
      if (i && j) both += p;
      if (i < top && j < top && p > likely.p)
        Object.assign(likely, { score: [i, j], p });
    }),
  );
  return {
    rates: [rates.home, rates.away],
    over: { p: over, hit: home + away > 2 },
    both: { p: both, hit: home > 0 && away > 0 },
    likely: peak < top ? likely : null,
    exact: home < top && away < top ? grid[home][away] : null,
  };
}

/**
 * `past`: the live model's answer for a finished match (/api/forecasts/live). After extra time the
 * forecast is judged on the score of the 90th minute, the one it spoke of. Null without a forecast or a score.
 */
export function forecastCheck(past, match, chart = probabilityLines(past)) {
  const chances = past?.points?.[0];
  if (!chart || chances?.minute !== 0 || !matchForecast(chances)) return null;
  const at = new Map(past.points.map((p) => [p.minute, p])),
    final = chart.extra
      ? at.get(90)?.score
      : [match.home?.score, match.away?.score];
  if (
    !Array.isArray(final) ||
    final.length !== 2 ||
    !final.every((score) => Number.isInteger(score) && score >= 0)
  )
    return null;
  const actual =
    final[0] === final[1] ? "draw" : final[0] > final[1] ? "home" : "away";
  const top = Math.max(...SIDES.map((side) => chances[side]));
  // The model's original minutes govern both the cutoff and the lookup.
  const goals = chart.goals
    .filter((goal) => (goal.modelMinute ?? goal.minute) <= 90)
    .map((goal) => {
      const { home, draw, away } =
        at.get(goal.modelMinute ?? goal.minute) || {};
      return {
        ...goal,
        after: goal.to === null ? null : { home, draw, away },
      };
    });
  let turning = -1,
    most = 0;
  goals.forEach(({ from, to }, i) => {
    if (to - from > most) [turning, most] = [i, to - from];
  });
  return {
    chances: Object.fromEntries(SIDES.map((side) => [side, chances[side]])),
    actual,
    chance: chances[actual],
    leaders: SIDES.filter((side) => chances[side] === top),
    rank: rankOf(chances[actual], top),
    final,
    extra: chart.extra,
    goals,
    turning,
    ...goalFigures(past.rates, past.rho, final),
  };
}

/** A chance as [times, out of]: 64 % is 6 in 10, 15 % is 1 in 7. Never certain, never impossible. */
export function odds10(p) {
  if (p < 0.195) return [1, Math.round(1 / Math.max(p, 0.001))];
  return p >= 0.95 ? [19, 20] : [Math.round(10 * p), 10];
}
