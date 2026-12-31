/**
 * What the page of a match dossier reads, on the server: the dossier itself, kept by the assistant and the same for ever
 * (backend/assistant/README.md, « A match dossier »), then what changes until the match and after it, asked at each visit:
 * the final score and the absent players. A dossier is written from figures that are open to everyone, so whoever has its
 * link reads all of it. Tests: tests/dossier-page.test.mjs.
 */
import { API_ORIGIN } from "../api-origin.js";
import { absenceReason } from "../services/absence-reasons.js";
import {
  absenceApplies,
  absenceCompetition,
  absenceKind,
  absenceView,
} from "../services/absence-rules.js";
import { localizeAbsenceReason } from "../i18n/absence-reason.js";
import { edgeKeyHeaders } from "./api-edge-key.js";

const apiOrigin = process.env.NEXT_PUBLIC_API_ORIGIN || API_ORIGIN;
const ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
/** A dossier never changes: the site's server keeps its copy a day. */
const KEPT_S = 86_400;
const DOSSIER_MS = 10_000;
/** The page does not wait longer for what it can do without. */
const NOW_MS = 2500;

/**
 * { id, match, lang, madeAt, content }, or null when no dossier has this name. Any other failure throws: the reader is
 * told to try again, never that the dossier does not exist.
 */
export async function readDossier(id, { origin, fetch: ask = fetch }) {
  if (!ID.test(id) || !origin) return null;
  const response = await ask(`${origin}/assistant/dossiers/${id}`, {
    headers: { accept: "application/json" },
    signal: AbortSignal.timeout(DOSSIER_MS),
    next: { revalidate: KEPT_S },
  });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Dossier: HTTP ${response.status}`);
  return (await response.json()).data ?? null;
}

const whole = (value) => (Number.isInteger(value) ? value : null);

/** Whether the match has kicked off, by its clock when it could not be read: its absent players are then those of its day. */
const hasStarted = (now, kickoff) =>
  now
    ? ["in_play", "finished"].includes(now.status)
    : Date.parse(kickoff ?? "") <= Date.now();

/** A suspension the source gives without its competition may count here: it is shown, and says so. */
const isUnplaced = (absence) =>
  absenceKind(absence) === "suspension" &&
  !absence.competition &&
  absence.matchesRemaining !== 0;

function rowsOf(answer, { match, isPast, lang, td }) {
  const view = absenceView(answer, { past: isPast });
  if (!view) return null;
  const seen = new Set();
  return view.rows
    .filter((a) => isPast || absenceApplies(a, match) || isUnplaced(a))
    .filter((a) => !seen.has(a.player.id) && seen.add(a.player.id))
    .map((a) => ({
      id: a.player.id,
      name: a.player.name,
      imageUrl: a.player.imageUrl,
      reason:
        localizeAbsenceReason(a, td, lang, absenceReason(a)) ||
        absenceReason(a),
      isSuspension: absenceKind(a) === "suspension",
      isUnplaced: isUnplaced(a),
      competition: absenceCompetition(a),
      left: a.matchesRemaining ?? null,
      back: a.expectedReturn ?? null,
    }));
}

/**
 * { score: { home, away } | null, day, absent: { home, away } }: `day` is the one the absent players are given for, each
 * side its rows, or null when its list could not be read (never « nobody is out »). `td`: the texts of public/i18n/details
 * in the dossier's language.
 */
export async function dossierNow(content, { lang, td, fetch: ask = fetch }) {
  const { match } = content;
  const read = (path) =>
    ask(new URL(path, apiOrigin), {
      headers: { accept: "application/json", ...edgeKeyHeaders() },
      signal: AbortSignal.timeout(NOW_MS),
      cache: "no-store",
    })
      .then((response) => (response.ok ? response.json() : null))
      .then((body) => body?.data ?? null)
      .catch(() => null);
  const absences = (id) =>
    read(`/api/teams/${encodeURIComponent(id)}/absences`);
  const [now, home, away] = await Promise.all([
    read(`/api/matches/${encodeURIComponent(match.id)}`),
    absences(match.home.id),
    absences(match.away.id),
  ]);
  const isPast = hasStarted(now, match.kickoff);
  const then = isPast
    ? await read(`/api/matches/${encodeURIComponent(match.id)}/absences`)
    : null;
  const options = {
    match: { competitionId: match.competition?.id, kickoff: match.kickoff },
    isPast,
    lang,
    td,
  };
  const score = { home: whole(now?.score_home), away: whole(now?.score_away) };
  return {
    score:
      now?.status === "finished" && score.home != null && score.away != null
        ? score
        : null,
    day: isPast ? match.date : new Date().toISOString().slice(0, 10),
    absent: {
      home: rowsOf(isPast ? then?.home : home, options),
      away: rowsOf(isPast ? then?.away : away, options),
    },
  };
}
