// A forecast's three chances: what the pages that show one need, without the cups' own rules (cup-matches.js).
export function lineupForecast(answer) {
  const teams = answer?.lineups;
  return teams?.home && teams.away ? teams.forecast : null;
}

/** A match's forecast as the API gives it (VI-19): three shares (home, draw, away) that make a law, else null. */
export function matchForecast(value) {
  if (!value || typeof value !== "object") return null;
  const parts = [value.home, value.draw, value.away];
  if (
    !parts.every(
      (v) => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 1,
    )
  )
    return null;
  const total = parts[0] + parts[1] + parts[2];
  return total > 0.98 && total < 1.02
    ? { home: value.home, draw: value.draw, away: value.away }
    : null;
}

export const above99 = (value) => value >= 0.995 && value < 1;

/** A preview left below one percent did not get a whole point in the split. */
export function percentageLabel(value) {
  if (value > 0 && value < 0.01) return "< 1";
  if (above99(value)) return "> 99";
  return Math.round(value * 100);
}

function normalized({ home, draw, away }) {
  const total = home + draw + away;
  return [home, draw, away].map((p) => p / total);
}

function largestRemainder(chances) {
  const exact = chances.map((p) => p * 100);
  const whole = exact.map(Math.floor);
  let left = 100 - (whole[0] + whole[1] + whole[2]);
  for (const i of [0, 1, 2].sort(
    (a, b) => exact[b] - whole[b] - (exact[a] - whole[a]) || a - b,
  )) {
    if (left-- > 0) whole[i] += 1;
  }
  return whole;
}

/** The preview and its historical comparisons use the same three chances.
 * Keep the unrounded tails for the < 1 % and > 99 % labels. */
export function previewChances(forecast) {
  const shares = normalized(forecast);
  const whole = largestRemainder(shares);
  if (
    shares.some(
      (p, i) => above99(p) || (p > 0 && (p < 0.005 || whole[i] === 0)),
    )
  )
    return shares;
  return whole.map((p) => p / 100);
}

/** The finite live model can give exactly 1, but only the final whistle
 * warrants displaying a certain outcome. */
export function forecastPercentages(forecast, live = false) {
  if (!live) {
    const [home, draw, away] = previewChances(forecast).map(percentageLabel);
    return { home, draw, away };
  }
  const shares = normalized(forecast);
  const [home, draw, away] = largestRemainder(shares).map((whole, i) =>
    shares[i] > 0.99
      ? "> 99"
      : shares[i] > 0 && shares[i] < 0.01
        ? "< 1"
        : whole,
  );
  return { home, draw, away };
}
