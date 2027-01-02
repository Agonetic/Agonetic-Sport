// Our forecast beside the bookmakers' odds, for a coming match. Failure modes: docs/FAILURE_MODES_TOOLS.md section 13.
import { matchForecast } from "./cup-matches.js";

export const comparableOdds = (vega, market) =>
  Boolean(matchForecast(vega) && matchForecast(market));

// Subtracting two rounded shares can leave exactly three points one bit below the threshold.
const clear = (gap) => Math.abs(gap) + Number.EPSILON >= 0.03;

/**
 * What our chances and the bookmakers' say of the favourite, the likelier winner of the two clubs: `even` when
 * neither sees one, `other` when they do not pick the same, else `more`, `less` or `same` for how much we believe in it.
 * A gap under three percentage points is no gap. `sides`: the clubs the sentence gives figures for. Null without both.
 */
export function marketReading(vega, market) {
  if (!comparableOdds(vega, market)) return null;
  const lead = (odds) => odds.home - odds.away,
    ours = lead(vega),
    theirs = lead(market),
    side = (ours || theirs) < 0 ? "away" : "home";
  if (!clear(ours) && !clear(theirs)) return { kind: "even", sides: [side] };
  if (ours * theirs < 0)
    return { kind: "other", sides: [side, side === "home" ? "away" : "home"] };
  const gap = vega[side] - market[side];
  return {
    kind: clear(gap) ? (gap > 0 ? "more" : "less") : "same",
    sides: [side],
  };
}

/** When the odds on show were read: the oldest of them, for a price can be two days old. Null when unknown. */
export function readOn(bookmakers) {
  const times = bookmakers.map((b) => Date.parse(b.readAt));
  return times.length && times.every(Number.isFinite)
    ? new Date(Math.min(...times))
    : null;
}
