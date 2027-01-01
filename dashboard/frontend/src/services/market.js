// Our forecast beside the bookmakers' odds, for a coming match. Failure modes: docs/FAILURE_MODES_TOOLS.md section 13.
import { matchForecast } from "./cup-matches.js";

const SIDES = ["home", "draw", "away"];

export const comparableOdds = (vega, market) =>
  Boolean(matchForecast(vega) && matchForecast(market));

/** The outcome Agonetic rates highest above the bookmakers, or null if its lead is under three percentage points. */
export function marketGap(vega, market) {
  if (!comparableOdds(vega, market)) return null;
  const gap = (side) => vega[side] - market[side],
    side = SIDES.reduce((a, b) => (gap(b) > gap(a) ? b : a));
  // Subtracting two rounded shares can leave exactly three points one bit below the threshold.
  return gap(side) + Number.EPSILON >= 0.03
    ? { side, vega: vega[side], market: market[side] }
    : null;
}

/** When the odds on show were read: the oldest of them, for a price can be two days old. Null when unknown. */
export function readOn(bookmakers) {
  const times = bookmakers.map((b) => Date.parse(b.readAt));
  return times.length && times.every(Number.isFinite)
    ? new Date(Math.min(...times))
    : null;
}
