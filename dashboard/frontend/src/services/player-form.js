/**
 * « En forme » on /joueurs (VI-39): rises, falls and playing time on the page's season and
 * competitions, read from /api/player-form (backend/api/src/routes/player-form.mjs).
 */
import { json, useResource } from "./resources.js";

export const FORM_TRENDS = [
  ["up", "En hausse"],
  ["down", "En baisse"],
  ["minutes", "Temps de jeu en hausse"],
];
/** The « Forme » filter of Performances: `forme` in the URL; the old « En forme » tab's link
 *  (playersView=form) opens it on the rises. */
export const FORM_FILTERS = [["all", "Toutes"], ...FORM_TRENDS];
export function formFilter(params) {
  const value = params.get("forme");
  if (FORM_TRENDS.some(([key]) => key === value)) return value;
  return params.get("playersView") === "form" ? "up" : "all";
}

/** The part of the answer that holds a trend: rises and falls come together, playing time on its own. */
export const formList = (trend) => (trend === "minutes" ? "minutes" : "grades");

export function formUrl(season, leagues = "all", list = null) {
  const params = new URLSearchParams({ season });
  if (leagues && leagues !== "all") params.set("leagues", leagues);
  if (list) params.set("list", list);
  return `/api/player-form?${params}`;
}

/** One list's answer. The site can be online before the API that knows `list`, which refuses it: all the lists then. */
export async function readPlayerForm(season, leagues, list, read = json) {
  const answer = await read(formUrl(season, leagues, list)).catch((error) => {
    if (error?.status !== 400) throw error;
    return read(formUrl(season, leagues));
  });
  return answer.data || null;
}

export function usePlayerForm(season, leagues, trend, wanted = true) {
  const enabled = wanted && /^\d{4}(?:\/\d{4})?$/.test(season || "");
  const list = formList(trend);
  return useResource(
    `player-form:${enabled ? formUrl(season, leagues, list) : ""}`,
    ({ signal } = {}) =>
      readPlayerForm(season, leagues, list, (url) => json(url, { signal })),
    enabled,
  );
}
