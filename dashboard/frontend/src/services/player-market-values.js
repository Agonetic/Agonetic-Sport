import { json } from "./resources.js";

export const playerMarketValuesKey = (id) => `player-market-values:${id}`;

/** Whether the backing API serves market value history. */
export const servesMarketValues = (manifest) =>
  manifest?.capabilities?.marketValues === true;
/** What the page holds without the read: what its 404 gave, an unavailable history. */
export const MARKET_VALUES_UNSERVED = Object.freeze({
  error: "Historique de valeur indisponible.",
});

export async function loadPlayerMarketValues(id, { signal } = {}) {
  const body = await json(
    `/api/player-market-values?id=${encodeURIComponent(id)}`,
    { signal },
  );
  const data = body?.data;
  if (
    data?.currency !== "EUR" ||
    data?.source !== "Transfermarkt" ||
    !Array.isArray(data.history)
  )
    throw new Error("Historique de valeur indisponible.");
  const history = data.history
    .filter(
      (row) =>
        /^\d{4}-\d{2}-\d{2}$/.test(row?.date || "") &&
        !Number.isNaN(Date.parse(`${row.date}T00:00:00Z`)) &&
        new Date(`${row.date}T00:00:00Z`).toISOString().slice(0, 10) ===
          row.date &&
        typeof row.valueEur === "number" &&
        Number.isFinite(row.valueEur) &&
        row.valueEur >= 0,
    )
    .sort((a, b) => a.date.localeCompare(b.date));
  return { ...data, history };
}
