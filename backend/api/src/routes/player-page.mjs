/**
 * GET /api/players/{id}/page?season=[&first=1]: what a player's page reads when it opens, in one answer kept ready by the worker
 * (docs/audits/2026-12-30/FAILURE_MODES_PLAYER_PAGE.md; agg.player_pages, migration 316). Each part is the answer of its own
 * address, made by the same code: the page takes it as if it had asked that address. One light statement, whatever the crowd: once what
 * the parts are made from has moved, the row is given until the worker has read it again, half an hour at most. A player with no
 * such row has no part here: the page asks each address itself, as it did.
 */
import { createHash } from "node:crypto";
import { reject, send, validateParams } from "../http.mjs";
import { stillGiven, textOf } from "../kept.mjs";
import { KEPT_PLAN } from "../publication.mjs";
import { HOME_KEPT_HEADER } from "./home.mjs";
import { keyMatches } from "./ops.mjs";

const ID = "p_(?:[A-Za-z0-9]{6}|v\\d{7})";
const ROUTE = new RegExp(`^/api/players/(${ID})/page$`);
const KEEP = new RegExp(`^/api/ops/player-pages/(${ID})$`);
const SEASON = /^\d{4}\/\d{4}$/;
/**
 * The shape of the answer, by which a kept page is served (agg.player_pages.form). Raise it when a part gains, loses or
 * renames a field, or says another thing with the same one: the pages kept before are then served to nobody.
 * PK-6 (player-pages.test.mjs) fails when the shape moves without it.
 */
export const PLAYER_PAGE_FORM = "3";
/** The worker makes each page again within a day; one that nobody renews any more is served to nobody. */
const KEPT_MAX_HOURS = 48;
/** The freshest of its parts' own (the season's matches, actors.mjs). */
const TTL = 30;
const MAX_BYTES = 1024 * 1024;

/**
 * The addresses in it, as the site writes them, the season's matches first. Never one that a plan reserves
 * (dashboard/shared/plan-access.js): the distribution checks the address asked, and this one is everyone's.
 */
export const playerPageParts = (id, season) => {
  const s = encodeURIComponent(season);
  return [
    `/api/read/player?detail=summary&leagues=all&limit=100&page=1&player=${id}&season=${s}`,
    `/api/scouting/routes?player=${id}`,
    `/api/players/${id}`,
    `/api/players/${id}/injuries`,
    `/api/player-honours?id=${id}`,
    `/api/rankings/level/player?season=${s}&player=${id}`,
    `/api/player-market-values?id=${id}`,
  ];
};

/** The national-team competitions with matches of their own here (the site's isNationalTeamCompetition; PP-1). */
export const NATIONAL_COMPETITIONS = ["l_1XLtP0"];
/** A season before the page's is kept once nothing of his has been played in it for this long: no mark tells its corrections. */
const SETTLED_DAYS = 10;

/**
 * The addresses that depend on the answers before them, as the site writes them (player-page-reads.js): the calendar of the club
 * he played most for (his playing time, its next matches), and each season before with a national-team competition (his caps).
 * Where the site chooses another club, it asks for that one itself.
 */
export function playerPageMore(id, season, played, routes) {
  const s = encodeURIComponent(season),
    finished = new Set([...(played?.fixtures || []), ...(played?.matches || [])].filter((m) => m.status === "finished").map((m) => m.id)),
    minutes = new Map();
  for (const a of played?.appearances || [])
    if (a.teamId && finished.has(a.matchId) && !NATIONAL_COMPETITIONS.includes(a.leagueId)) minutes.set(a.teamId, (minutes.get(a.teamId) || 0) + (a.minutes || 0));
  const club = [...minutes].sort((a, b) => b[1] - a[1])[0]?.[0];
  return [
    ...(club ? [`/api/read/club?leagues=all&limit=100&page=1&season=${s}&team=${club}`] : []),
    ...Object.entries(routes?.routes?.[id] || {})
      .filter(([before, leagues]) => before < season && leagues.some((league) => NATIONAL_COMPETITIONS.includes(league)))
      .map(([before, leagues]) => `/api/read/player?detail=summary&leagues=${encodeURIComponent([...new Set(leagues)].sort().join(","))}&limit=100&page=1&player=${id}&season=${encodeURIComponent(before)}`),
  ];
}

const sha = (text) => createHash("sha256").update(text).digest("hex");
const etagOf = (digest) => `W/"player-page-v1-${digest}"`;
const heldDigests = (header) => [...(header || "").matchAll(/"player-page-v1-([a-f0-9]{64})"/g)].map((m) => m[1]).slice(0, 8);
const NONE = '{"data":{"parts":{}}}';
/** Without the parts that others tell, four fifths of its weight: the page's HTML draws nothing of them (`first=1`). */
const firstOf = (serialized, id, season) => {
  const { parts } = JSON.parse(serialized).data;
  return JSON.stringify({ data: { parts: Object.fromEntries(playerPageParts(id, season).map((address) => [address, parts[address]])) } });
};

/**
 * The page read now, part by part. Without `serialized`, it cannot be kept now: a part failed, or his season holds more than one
 * page of matches, whose next ones name the version of the first. `refused`: the answer of his season, when it is not one.
 */
async function compose(answer, url, id, season, now) {
  const parts = [],
    bodies = [];
  // One after the other: this copy of the API has one connection, and the worker is in no hurry.
  const ask = async (address) => {
    const response = await answer(new Request(new URL(address, url)));
    return { response, status: response.status, body: await response.clone().text() };
  };
  const add = (address, { status, body }) => parts.push(`${JSON.stringify(address)}:{"status":${status},"body":${body}}`);
  for (const address of playerPageParts(id, season)) {
    const part = await ask(address);
    if (!bodies.length && part.status !== 200) return { refused: part.response };
    if (part.status !== 200 && part.status !== 404) return {};
    bodies.push(JSON.parse(part.body));
    if (bodies.length === 1 && bodies[0].pagination?.pages !== 1) return {};
    add(address, part);
  }
  const since = new Date(now - SETTLED_DAYS * 86_400_000).toISOString().slice(0, 10);
  for (const address of playerPageMore(id, season, bodies[0].data, bodies[1])) {
    const part = await ask(address);
    if (part.status !== 200) return {};
    const { data, pagination } = JSON.parse(part.body);
    // Left to its own address: more than one page of it, or a season before that is not quite over.
    if (pagination?.pages !== 1 || (address.startsWith("/api/read/player?") && (data.fixtures || []).some((m) => !(m.date < since)))) continue;
    add(address, part);
  }
  return { serialized: `{"data":{"parts":{${parts.join(",")}}}}` };
}

/** How long a page is given once its player's data have moved: the worker reads it again within some minutes, the best ranked first. */
const MOVED_MINUTES = 30;
const ROW = "id=$1 AND p.season=$2 AND p.form=$3 AND p.read_at > $5::timestamptz";
/** Without comparing what the page is made from: the worker does, in turns (api.player_pages_kept, 372). */
const KEPT = `SELECT p.digest, p.given, CASE WHEN NOT p.given OR p.digest = ANY($4::text[]) THEN NULL ELSE p.body END AS body
  FROM (SELECT k.*, ${stillGiven("k", MOVED_MINUTES)} AS given FROM api.player_pages_kept k) p WHERE p.${ROW}`;
/** With it: the page is still the player's, to the row (api.player_pages gives no other). */
const COMPARED = `SELECT p.digest, CASE WHEN p.digest = ANY($4::text[]) THEN NULL ELSE p.body END AS body FROM api.player_pages p WHERE p.${ROW}`;

/**
 * The page the worker keeps ready, else null: also when the base refuses this read, or does not have the table yet (a Deploy under
 * way). What it is made from is compared here only when the worker no longer does, or has left the page moved for too long. Its
 * body is not read for a visitor who holds it.
 */
async function keptPage(read, id, season, held, now) {
  const values = [id, season, PLAYER_PAGE_FORM, held, new Date(now - KEPT_MAX_HOURS * 3_600_000).toISOString()];
  try {
    let [row] = await read(KEPT, values, KEPT_PLAN);
    if (row && !row.given) [row] = await read(COMPARED, values, KEPT_PLAN);
    return row ? { digest: row.digest, serialized: await textOf(row.body, MAX_BYTES) } : null;
  } catch (error) {
    console.error("kept player page unreadable", error.code || error.name);
    return null;
  }
}

/**
 * `answer(req)`: the handler's own, which never throws. GET /api/ops/player-pages/{id}?season=: the page read live, for the worker
 * that keeps it (backend/vega/player_pages.py), behind the status page's key as match-page.mjs. Without `body`, it cannot be
 * kept now: the worker asks again later.
 */
export function createPlayerPageRoute(answer, read, { key = null, clock = Date.now } = {}) {
  const seasonOf = (params, others = []) => {
    validateParams(params, ["season", ...others]);
    const season = params.get("season");
    if (!SEASON.test(season || "")) reject(400, "Saison invalide.");
    return season;
  };
  const toKeep = async (req, id, params) => {
    if (!key) reject(404, "Ressource introuvable.");
    if (!keyMatches(req.headers.get("x-vega-ops-key"), key)) reject(401, "Clé d'accès requise.", "UNAUTHORIZED");
    if (req.method !== "GET") reject(405, "Méthode non autorisée.");
    const season = seasonOf(params);
    const at = new Date(clock()).toISOString();
    const page = await compose(answer, req.url, id, season, clock());
    if (page.refused) return page.refused;
    const body = page.serialized && Buffer.byteLength(page.serialized) <= MAX_BYTES ? page.serialized : null;
    return send(req, { id, season, form: PLAYER_PAGE_FORM, at, ...(body && { digest: sha(body), body }) });
  };
  return async (req, path, params) => {
    const keep = KEEP.exec(path)?.[1];
    if (keep) return toKeep(req, keep, params);
    const id = ROUTE.exec(path)?.[1];
    if (!id) return null;
    const season = seasonOf(params, ["first"]), first = params.get("first");
    if (first !== null && first !== "1") reject(400, "Filtre invalide.");
    const kept = await keptPage(read, id, season, heldDigests(req.headers.get("if-none-match")), clock());
    if (!kept) return send(req, null, 200, { serialized: NONE, ttl: TTL, stale: null });
    return send(req, null, 200, {
      serialized: first && kept.serialized ? firstOf(kept.serialized, id, season) : kept.serialized, etag: etagOf(kept.digest), ttl: TTL, maxBytes: MAX_BYTES, headers: { [HOME_KEPT_HEADER]: "kept" },
    });
  };
}
