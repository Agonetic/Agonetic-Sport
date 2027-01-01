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

/** Display one rounded share without turning a non-zero chance into an impossibility or a certainty. */
export function percentageLabel(value) {
  if (value > 0 && value < 0.005) return "< 1";
  if (value > 0.995 && value < 1) return "> 99";
  return Math.round(value * 100);
}

/** The preview and its historical comparisons use the same three chances.
 * Keep the unrounded tails for the < 1 % and > 99 % labels. */
export function previewChances({ home, draw, away }) {
  const total = home + draw + away;
  const norm = [home, draw, away].map((p) => p / total);
  if (norm.some((p) => (p > 0 && p < 0.005) || (p > 0.995 && p < 1)))
    return norm;
  const pct = forecastPercentages({ home, draw, away });
  return [pct.home, pct.draw, pct.away].map((p) => p / 100);
}

/** Largest remainder for 1X2 labels. The finite live model can give exactly 1,
 * but only the final whistle warrants displaying a certain outcome. */
export function forecastPercentages({ home, draw, away }, live = false) {
  const total = home + draw + away;
  const exact = [home, draw, away].map((v) => (v / total) * 100);
  const whole = exact.map(Math.floor);
  let left = 100 - (whole[0] + whole[1] + whole[2]);
  for (const i of [0, 1, 2].sort(
    (a, b) => exact[b] - whole[b] - (exact[a] - whole[a]) || a - b,
  )) {
    if (left-- > 0) whole[i] += 1;
  }
  const label = (i) => {
    if (live && exact[i] > 99) return "> 99";
    if (live && exact[i] > 0 && exact[i] < 1) return "< 1";
    return whole[i];
  };
  return { home: label(0), draw: label(1), away: label(2) };
}
