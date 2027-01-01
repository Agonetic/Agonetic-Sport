/**
 * Which of a club's competitions is its league, and which of its matches count there. Apart from club-scout.js, which
 * reads and ranks that whole league: what names a club or sums it up (entity-bootstrap.js, report-data.js) needs these
 * rules alone.
 */
import { EUROPE_FOCUS } from "../../../shared/competition-scope.js";
import { clubCompetitions } from "./club-competitions.js";

export const INTERNATIONAL = new Set([
  "INT",
  "INT-2",
  "UEFA",
  "FIFA",
  "EUR",
  "WORLD",
]);

/**
 * A club's competitions of the season, and the league it is ranked in.
 * Prefer a known domestic league. Older answers may only identify the country.
 * `data` holds the club's matches and their competitions.
 */
export function clubLeagues(data, id) {
  const competitionById = new Map(
    (data.competitions || []).map((c) => [c.id, c]),
  );
  const competitions = clubCompetitions(data, id).map((c) => ({
    ...c,
    country: competitionById.get(c.id)?.country,
    imageUrl: competitionById.get(c.id)?.imageUrl,
  }));
  const domestic = competitions.filter(
    (c) => c.country && !INTERNATIONAL.has(c.country),
  );
  return {
    competitions,
    league:
      domestic.find((c) => competitionById.get(c.id)?.kind === "league") ||
      domestic.find((c) => !competitionById.get(c.id)?.kind) ||
      competitions.find(
        (c) => !c.country && competitionById.get(c.id)?.kind === "league",
      ) ||
      domestic[0] ||
      competitions[0],
  };
}

export const UEFA_LEAGUE_PHASE_IDS = new Set(
  EUROPE_FOCUS.filter((c) => c.country === "UEFA").map((c) => c.id),
);
const LEAGUE_PHASE_ROUND = /^(?:league stage - round )?[0-9]+$/i;
const hasRoundMeta = (match) =>
  match?.roundName != null || match?.hasPlayoff != null;

/**
 * Whether a match belongs to the league/group phase of a UEFA club competition
 * (Champions League, Europa League, Conference League). Mirrors the backend
 * standings predicate (`NOT has_playoff AND round_name ~* '^(league stage - round )?[0-9]+$'`)
 * so summer qualifying rounds and knock-out ties are excluded from single-competition
 * UEFA cohorts and expected standings tables. Non-UEFA competitions pass through.
 */
export function isUefaLeaguePhaseMatch(match) {
  if (!match || !UEFA_LEAGUE_PHASE_IDS.has(match.leagueId)) return true;
  if (match.hasPlayoff === true) return false;
  return LEAGUE_PHASE_ROUND.test(String(match.roundName ?? "").trim());
}

/**
 * Apply the UEFA league-phase filter only when the match set carries round
 * metadata (`roundName` / `hasPlayoff`), matching published API payloads while
 * preserving minimal synthetic fixtures that omit round fields.
 */
export function shouldFilterUefaLeaguePhase(leagueId, matches) {
  if (!leagueId || !UEFA_LEAGUE_PHASE_IDS.has(leagueId)) return false;
  for (const match of matches) {
    if (match?.leagueId === leagueId && hasRoundMeta(match)) return true;
  }
  return false;
}

/** The matches that count in the table of the competition `id`. */
export function leagueMatches(matches, id) {
  const own = matches.filter((match) => match.leagueId === id);
  return shouldFilterUefaLeaguePhase(id, own)
    ? own.filter(isUefaLeaguePhaseMatch)
    : own;
}
