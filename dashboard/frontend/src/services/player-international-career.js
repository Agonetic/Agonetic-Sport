import { validDay } from "./fixtures.js";

/** Facts from played, observed international appearances only. */
export function internationalCareerDetails(rows = []) {
  let firstMatchDate = null;
  const numbers = new Set();
  let numberedMatches = 0;
  for (const row of rows) {
    if (!row || !Number.isFinite(row.minutes) || row.minutes <= 0) continue;
    if (validDay(row.date) && (!firstMatchDate || row.date < firstMatchDate))
      firstMatchDate = row.date;
    const raw = row.shirtNumber;
    if (!(
      typeof raw === "number" ||
      (typeof raw === "string" && /^\d+$/.test(raw))
    ))
      continue;
    const number = Number(raw);
    if (!Number.isSafeInteger(number) || number < 1 || number > 99) continue;
    numbers.add(number);
    numberedMatches++;
  }
  return {
    firstMatchDate,
    shirtNumbers: [...numbers].sort((a, b) => a - b),
    numberedMatches,
  };
}
