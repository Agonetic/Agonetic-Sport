import { coversSeason, seasonTotal } from "./duel-coverage.js";

export function technicalRates(profile) {
  const { ratios } = profile;
  const total = (key) => seasonTotal(profile, key);
  const rate = (numerator, denominator, scale = 100) =>
    Number.isFinite(numerator) &&
    Number.isFinite(denominator) &&
    denominator > 0
      ? { numerator, denominator, value: (scale * numerator) / denominator }
      : null;
  const paired = (entry) =>
    coversSeason(profile, entry)
      ? rate(entry.numerator, entry.denominator)
      : null;
  // The API skips games with zero attempts in the ratio accumulator.
  // Complete event totals still cover those appearances.
  const won = total("duelsWon");
  const lost = total("duelsLost");
  return {
    xgPerShot: rate(total("xg"), total("shots"), 1),
    shotAccuracy: rate(total("shotsOnTarget"), total("shots")),
    xgotPerTarget: rate(total("xgot"), total("shotsOnTarget"), 1),
    conversion: rate(total("goals"), total("shots")),
    passAccuracy:
      paired(ratios?.passAccuracy) ??
      rate(total("passesAccurate"), total("passesAttempted")),
    xaPer100: rate(total("xa"), total("passesAttempted")),
    dribblesPer100: rate(total("dribbles"), total("touches")),
    duelRate:
      paired(ratios?.duelRate) ??
      (Number.isFinite(lost) ? rate(won, won + lost) : null),
  };
}
