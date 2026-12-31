/**
 * The store's commands for the match dossiers (sql/013): kept when Agon has written one, found again for whoever asks
 * for the same match, opened by anyone who has the link. None names an account: a dossier belongs to nobody, and holds
 * nothing of who asked for it. Failure modes: FAILURE_MODES.md, section 21.
 */
import { LANGUAGES } from "../../../dashboard/shared/dossiers.js";
import { MATCH_ID } from "./pass.mjs";

/** Hours a dossier serves whoever asks for the same match again: its figures move once a night. */
export const FRESH_HOURS = 24;
/** The longest dossier kept, in characters of JSON: four times the largest known. */
const CONTENT_MAX = 80_000;

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const HASH = /^[a-f0-9]{64}$/;
export const isDossierId = (value) => typeof value === "string" && UUID.test(value);
const isMatter = (c) => typeof c.matchId === "string" && MATCH_ID.test(c.matchId) && LANGUAGES.includes(c.lang) && typeof c.madeFrom === "string" && HASH.test(c.madeFrom);
function isContent(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) return false;
  const text = JSON.stringify(value);
  // jsonb holds no NUL and no half of a character.
  return text.length <= CONTENT_MAX && !text.includes("\\u0000") && !/\\ud[89a-f]/i.test(text);
}

/** `keyed`: no account is given (store.mjs). */
export const DOSSIER_COMMANDS = {
  findDossier: { required: ["matchId", "lang", "madeFrom"], optional: [], keyed: true, isValid: isMatter },
  keepDossier: { required: ["dossierId", "matchId", "lang", "madeFrom", "content"], optional: [], keyed: true, isValid: (c) => isDossierId(c.dossierId) && isMatter(c) && isContent(c.content) },
  openDossier: { required: ["dossierId"], optional: [], keyed: true, isValid: (c) => isDossierId(c.dossierId) },
};

/** `withRetry` and `refuse` are the store's own (store.mjs). One statement each. */
export function dossierCommands({ withRetry, refuse }) {
  return {
    findDossier: (_, { matchId, lang, madeFrom }) =>
      withRetry(async (client) => {
        const { rows } = await client.query(
          `SELECT dossier_id, content FROM account.match_dossiers
           WHERE match_id = $1 AND lang = $2 AND made_from = $3 AND made_at > now() - make_interval(hours => $4) ORDER BY made_at DESC LIMIT 1`,
          [matchId, lang, madeFrom, FRESH_HOURS],
        );
        return { ok: true, value: { id: rows[0]?.dossier_id ?? null, content: rows[0]?.content ?? null } };
      }),
    // Sent again after a lost reply, it is there already: the first one stays, since its link may be out.
    keepDossier: (_, { dossierId, matchId, lang, madeFrom, content }) =>
      withRetry(async (client) => {
        await client.query("INSERT INTO account.match_dossiers (dossier_id, match_id, lang, made_from, content) VALUES ($1, $2, $3, $4, $5::jsonb) ON CONFLICT (dossier_id) DO NOTHING", [dossierId, matchId, lang, madeFrom, JSON.stringify(content)]);
        return { ok: true, value: { id: dossierId } };
      }),
    openDossier: (_, { dossierId }) =>
      withRetry(async (client) => {
        const row = (await client.query("SELECT match_id, lang, made_at, content FROM account.match_dossiers WHERE dossier_id = $1", [dossierId])).rows[0];
        if (!row) return refuse("DOSSIER_GONE", "no such dossier");
        return { ok: true, value: { id: dossierId, match: row.match_id, lang: row.lang, madeAt: row.made_at.toISOString(), content: row.content } };
      }),
  };
}
