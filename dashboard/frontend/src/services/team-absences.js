/**
 * A team's absent players today (/api/teams/{id}/absences, backend/api/src/routes/profiles.mjs): the injured, the ill
 * and the suspended, with when they went out and when they are expected back. A club or a national side the base
 * does not know answers 404: no absences known (null), never « nobody is out ». A national side is asked with its
 * own id (its injuries and illnesses only).
 *
 * Answer (`data`): { id, asOf, squad: { players, read }, absences: [{ player: { id, name, imageUrl, role },
 * kind: "injury"|"illness"|"suspension"|null, label, start, expectedReturn, matchesMissed, matchesRemaining,
 * competition: { code, id, name }|null, readAt }] }. `role` is a role key (agg.player_power.role) or null; a
 * suspension's competition has `id` and `name` null while it is not linked; kind, return and match counts may be
 * null and stay unknown here (never « injury », a date or 0). A player may be out twice (suspended and injured).
 */
import { useResource, primeResource, json } from "./resources.js";
import { ROLE_LABEL } from "./power-ranking.js";

export {
  absenceApplies,
  absenceCompetition,
  absenceKind,
  absenceView,
} from "./absence-rules.js";

const missing = (error) =>
  /\bHTTP 404\b/.test(error?.message || "") ? null : Promise.reject(error);
const key = (id) => `team-absences:${id || "none"}`;
const load =
  (id) =>
  ({ signal } = {}) =>
    json(`/api/teams/${encodeURIComponent(id)}/absences`, { signal })
      .then((body) => body?.data ?? null)
      .catch(missing);

export function useTeamAbsences(id) {
  return useResource(key(id), load(id), Boolean(id));
}

/**
 * A match's absent players on its day, once it has kicked off (/api/matches/{id}/absences, FAILURE_MODES.md § 79):
 * { id, on, home, away }, each side { team, asOf, squad, absences } in the shape above, read as of the match day
 * (`matchesRemaining` null). 404 (an unknown match, or one not started): null.
 */
export function useMatchAbsences(id, enabled = true) {
  return useResource(
    `match-absences:${id || "none"}`,
    ({ signal } = {}) =>
      json(`/api/matches/${encodeURIComponent(id)}/absences`, { signal })
        .then((body) => body?.data ?? null)
        .catch(missing),
    Boolean(id) && enabled,
  );
}

/** Starts the read before its tab is open, so that the squad tab's card is there when the tab is. */
export function primeTeamAbsences(id) {
  if (id) Promise.resolve(primeResource(key(id), load(id))).catch(() => {});
}

/** The player's role as the site names it; a key it does not know, or none, is « Poste non renseigné ». */
export const absenceRole = (absence) =>
  ROLE_LABEL[absence?.player?.role] || "Poste non renseigné";
