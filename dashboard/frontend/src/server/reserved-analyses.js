/**
 * The analyses and files the site makes from public figures and that a plan opens: POST /api/analyses/{kind}
 * (docs/COMPTES_SITE.md section 14). A calculation shipped to every browser cannot be refused, so these run here and
 * answer only once the account's level is known. The reserved reads of the API are refused at the edge instead
 * (infra/aws/api.yaml, EdgeGate); both follow dashboard/shared/plan-access.js. Tests: tests/reserved-analyses.test.mjs.
 *
 * With the paywall off, or in a preview (whose locks protect nothing), everyone is answered. The body is a question
 * the page can already answer for itself: nothing of it is kept or logged.
 */
import { promisify } from "node:util";
import { gunzip } from "node:zlib";
import { FEATURES } from "../../../shared/plan-access.js";
import {
  MAX_METRICS,
  MAX_PLAYERS,
  PERCENTILES,
} from "../services/similar-upload.js";
import { handleAccountRequest } from "./account-proxy.js";
import { matchPlan } from "./opposition-plan.js";
import { shotZonesFile, WORDS, ZONES } from "./shot-zones-file.js";
import { RANKINGS, rankingColumns } from "../services/similar-rankings.js";
import { similarProfiles } from "./similar-profiles.js";

export const MAX_BODY = 512 * 1024;
const JSON_TYPE = /^application\/json\s*(;.*)?$/i;
const unzip = promisify(gunzip);
const TEXT = {
  NOT_FOUND: [404, "Analyse inconnue."],
  METHOD_NOT_ALLOWED: [405, "Méthode non permise."],
  INVALID_REQUEST: [400, "Requête invalide."],
  INVALID_GZIP_REQUEST: [400, "Requête invalide."],
  SESSION_REQUIRED: [401, "Connexion requise."],
  LEVEL_REQUIRED: [403, "Offre insuffisante."],
  BODY_TOO_LARGE: [413, "Corps trop volumineux."],
  LIST_UNREACHABLE: [503, "Les données ne répondent pas."],
  ACCOUNT_UNREACHABLE: [503, "Le serveur des comptes ne répond pas."],
};
const HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "private, no-store",
  "x-content-type-options": "nosniff",
};
const refuse = (code, more = {}) =>
  new Response(
    JSON.stringify({
      ok: false,
      error: { code, message: TEXT[code][1], ...more },
    }),
    { status: TEXT[code][0], headers: HEADERS },
  );

const isId = (v) => typeof v === "string" && v.length > 0 && v.length <= 40;
const isFigure = (v) => v === null || v === undefined || Number.isFinite(v);
const listOf = (v, most, ok) =>
  Array.isArray(v) && v.length <= most && v.every(ok);

const isForm = (form) =>
  (form?.side === "home" || form?.side === "away") &&
  isId(form.match?.id) &&
  listOf(
    form.match.stats,
    200,
    (row) =>
      Array.isArray(row) &&
      typeof row[0] === "string" &&
      isFigure(row[1]) &&
      isFigure(row[2]),
  );
const isRow = (row) =>
  Array.isArray(row) &&
  isId(row[0]) &&
  isId(row[1]) &&
  row.slice(2).every(isFigure);

/**
 * Each kind: the feature of the grid that opens it, its question read and checked (null: refused), its calculation, and
 * the longest question it takes when it is not MAX_BODY.
 */
const KINDS = {
  "match-plan": {
    feature: "matchPlan",
    read({ clubs, appearances } = {}) {
      const sides = ["home", "away"];
      if (
        !sides.every(
          (side) =>
            isId(clubs?.[side]?.id) &&
            listOf(clubs[side].forms, 10, isForm) &&
            listOf(appearances?.[side], 600, isRow),
        )
      )
        return null;
      const club = ({ id, forms }) => ({
        id,
        forms: forms.map(({ side, match }) => ({
          side,
          match: {
            id: match.id,
            ...(match.flagged && { coverage: { teamStatsReliable: false } }),
            stats: match.stats.map(([key, home, away]) => ({
              key,
              home,
              away,
            })),
          },
        })),
      });
      const row = ([playerId, matchId, minutes, xg, xa, goals]) => ({
        playerId,
        matchId,
        minutes,
        xg,
        xa,
        goals,
      });
      return {
        clubs: { home: club(clubs.home), away: club(clubs.away) },
        appearances: {
          home: appearances.home.map(row),
          away: appearances.away.map(row),
        },
      };
    },
    answer: matchPlan,
  },
  "similar-profiles": {
    feature: "similar",
    // Every player of a position in all competitions: 7,274 defenders in 2025/2026, 564 KB.
    maxBody: 2 * 1024 * 1024,
    read({ keys, target, rows, rolesFor } = {}) {
      return isId(target) &&
        listOf(keys, MAX_METRICS, (key) => typeof key === "string") &&
        listOf(
          rows,
          MAX_PLAYERS,
          (row) =>
            Array.isArray(row) &&
            row.length === keys.length + 1 &&
            row.every((cell, index) =>
              index === 0 ? isId(cell) : isFigure(cell),
            ),
        )
        ? { keys, target, rows, rolesFor }
        : null;
    },
    answer: similarProfiles,
  },
  "shot-zones-file": {
    feature: "exports",
    read({ rows, words, comma } = {}) {
      const isCount = (v) => Number.isInteger(v) && v >= 0;
      return listOf(
        rows,
        2 * ZONES.length,
        (row) =>
          (row?.side === "home" || row?.side === "away") &&
          ZONES.includes(row.zone) &&
          isCount(row.shots) &&
          isCount(row.goals) &&
          isFigure(row.mean) &&
          isFigure(row.xg),
      ) &&
        (words?.xg === undefined ||
          (typeof words.xg === "string" && words.xg.length <= 80)) &&
        WORDS.every(
          (key) => typeof words?.[key] === "string" && words[key].length <= 80,
        )
        ? { rows, words, comma: comma === true }
        : null;
    },
    answer: shotZonesFile,
  },
};

/** The visitor's level and pass, asked of the account API with the session of this request, or the refusal's code. */
async function holderOf(request, account) {
  const url = new URL("/api/account/session", request.url);
  const response = await handleAccountRequest(
    new Request(url, {
      method: "POST",
      headers: {
        cookie: request.headers.get("cookie") || "",
        "content-type": "application/json",
        "sec-fetch-site": "same-origin",
      },
    }),
    account,
  );
  if (response.status === 401) return "SESSION_REQUIRED";
  if (!response.ok) return "ACCOUNT_UNREACHABLE";
  const { level, pass } = (await response.json()) || {};
  return Number.isInteger(level) ? { level, pass } : "ACCOUNT_UNREACHABLE";
}

/** What a request for a feature gets: `{ refusal }`, or `{ pass }`, the account's own for the reserved reads behind it. */
async function admit(request, feature, { mode, account } = {}) {
  if (mode !== "on") return {};
  const { level: minimumLevel } = FEATURES[feature];
  const holder = await holderOf(request, account);
  if (typeof holder === "string")
    return { refusal: refuse(holder, { minimumLevel }) };
  if (holder.level < minimumLevel)
    return { refusal: refuse("LEVEL_REQUIRED", { minimumLevel }) };
  return { pass: holder.pass };
}

/**
 * A list the site keeps for the plans that open `feature` (server/kept-list.js): `read(pass)` gives it, or null for a
 * season or a role that has none.
 */
export async function handleReservedList(request, feature, read, options) {
  const { refusal, pass } = await admit(request, feature, options);
  if (refusal) return refusal;
  const list = await read(pass).catch(() => undefined);
  if (list === undefined) return refuse("LIST_UNREACHABLE");
  return list
    ? new Response(JSON.stringify(list), { headers: HEADERS })
    : refuse("NOT_FOUND");
}

/** Cap both the upload (even with no Content-Length) and the decoder's output at the JSON limit. */
async function gzipQuestion(request, limit, packed) {
  if (!request.body) return;
  const chunks = [];
  let size = 0;
  for await (const chunk of request.body) {
    size += chunk.byteLength;
    if (size > limit) return null;
    chunks.push(chunk);
  }
  const bytes = await unzip(Buffer.concat(chunks), { maxOutputLength: limit });
  const decode = new TextDecoder("utf-8", { fatal: true });
  if (!packed) return JSON.parse(decode.decode(bytes)) ?? undefined;

  const end = bytes.indexOf(10);
  if (end < 0) return;
  const header = JSON.parse(decode.decode(bytes.subarray(0, end)));
  const { keys, target, rows: ids } = header;
  if (
    !listOf(keys, MAX_METRICS, (key) => typeof key === "string") ||
    !listOf(ids, MAX_PLAYERS, isId) ||
    !isId(target) ||
    bytes.length !== end + 1 + ids.length * keys.length
  )
    return;
  let at = end + 1;
  // Each ID gains two brackets and at most five bytes per value (",null").
  // Count an unusually wide table exactly before it can exceed the JSON cap.
  let sizeInJSON = end + 2 * ids.length;
  const count = sizeInJSON + 5 * ids.length * keys.length > limit;
  for (let r = 0; r < ids.length; r++) {
    const row = new Array(keys.length + 1);
    row[0] = ids[r];
    for (let i = 0; i < keys.length; i++) {
      const value = bytes[at++];
      if (value > 100 && value !== 255) return;
      row[i + 1] = value === 255 ? null : value;
      if (count) sizeInJSON += 1 + String(row[i + 1]).length;
    }
    if (sizeInJSON > limit) return null;
    header.rows[r] = row;
  }
  return header;
}

// A browser can request the cache's lossless representation. Short rankings
// and future scores the current layout cannot express keep their normal rows.
function sendRanking(rows, maxParts) {
  const columns = rankingColumns(rows, maxParts);
  if (!columns) return rows;
  return {
    format: RANKINGS,
    ids: columns.ids,
    scores: Array.from(columns.scores),
    keys: Buffer.from(columns.keys.buffer).toString("base64"),
  };
}

/** `mode`: paywallSetting(); `account`: the options of handleAccountRequest. */
export async function handleReservedAnalysis(
  request,
  kind,
  { mode, account } = {},
) {
  if (!Object.hasOwn(KINDS, kind)) return refuse("NOT_FOUND");
  if (request.method !== "POST") return refuse("METHOD_NOT_ALLOWED");
  const type = request.headers.get("content-type") ?? "";
  const packed =
    kind === "similar-profiles" && type.toLowerCase() === PERCENTILES;
  const gzip =
    packed ||
    (kind === "similar-profiles" && /^application\/gzip$/i.test(type));
  if (!gzip && !JSON_TYPE.test(type)) return refuse("INVALID_REQUEST");
  const { feature, read, answer, maxBody = MAX_BODY } = KINDS[kind];
  const { refusal } = await admit(request, feature, { mode, account });
  if (refusal) return refusal;
  if (Number(request.headers.get("content-length")) > maxBody)
    return refuse("BODY_TOO_LARGE");
  let question;
  if (gzip) {
    try {
      const input = await gzipQuestion(request, maxBody, packed);
      if (input === null) return refuse("BODY_TOO_LARGE");
      question = read(input);
    } catch (error) {
      return refuse(
        error?.code === "ERR_BUFFER_TOO_LARGE"
          ? "BODY_TOO_LARGE"
          : "INVALID_GZIP_REQUEST",
      );
    }
  } else {
    const text = await request.text();
    if (text.length > maxBody) return refuse("BODY_TOO_LARGE");
    try {
      question = read(JSON.parse(text) ?? undefined);
    } catch {}
  }
  // An older site returns INVALID_REQUEST for the unsupported gzip media type, before reading.
  if (!question)
    return refuse(gzip ? "INVALID_GZIP_REQUEST" : "INVALID_REQUEST");
  const data = answer(question);
  if (packed && request.headers.get("accept") === RANKINGS) {
    data.all = sendRanking(data.all, 15);
    for (const role of Object.keys(data.roles))
      data.roles[role] = sendRanking(data.roles[role], 3);
  }
  return new Response(JSON.stringify({ ok: true, data }), {
    headers: HEADERS,
  });
}
