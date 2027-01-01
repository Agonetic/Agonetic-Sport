/**
 * GET /api/matches/{id}/page: what a finished match's page reads when it opens, in one answer
 * (docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md). Each part is the answer of its own address, made by the same
 * code: the page takes it as if it had asked that address. A part that fails is left out, and the page asks it itself.
 * The worker keeps the answer ready (agg.match_pages, migration 302): then one statement, whatever the crowd.
 */
import { createHash } from "node:crypto";
import { promisify } from "node:util";
import { gunzip } from "node:zlib";
import { entityTags, reject, send, validateParams } from "../http.mjs";
import { finishedMatchTtl } from "./matches.mjs";
import { HOME_KEPT_HEADER } from "./home.mjs";
import { keyMatches } from "./ops.mjs";

const ROUTE = /^\/api\/matches\/(m_(?:[A-Za-z0-9]{6}|v\d{7}))\/page$/;
const KEEP = /^\/api\/ops\/match-pages\/(m_(?:[A-Za-z0-9]{6}|v\d{7}))$/;
/**
 * The shape of the answer, by which a kept page is served (agg.match_pages.form). Raise it when a part gains, loses or
 * renames a field, or says another thing with the same one: the kept pages are then read again, live until they are.
 * MK-B6 (match-pages.test.mjs) fails when the shape moves without it.
 */
export const MATCH_PAGE_FORM = "6";
/** A page nobody renews any more (the worker reads one again at 30 days at most) is read live. */
const KEPT_MAX_DAYS = 45;
/** An answer the edge would keep less than this is still being filled: the worker does not keep it either. */
const SETTLED_TTL = 120;
const MAX_BYTES = 2 * 1024 * 1024;
const open = promisify(gunzip);
/** How long an answer that misses a part is kept: the next one may have it. */
const PARTIAL_TTL = 15;

/**
 * The addresses in it, as the site writes them. Never one that a plan reserves (dashboard/shared/plan-access.js): the
 * distribution checks the address asked, and this one is everyone's.
 */
export const matchPageParts = (id) => [
  ...["summary", "momentum", "events", "stats", "shots", "players/display", "highlights", "lineups", "absences", "heatmaps", "territory"].map(
    (family) => `/api/matches/${id}/${family}`,
  ),
  `/api/rankings/match?match=${id}`,
  `/api/forecasts/live?match=${id}`,
];

const sharedTtl = (response) => Number(/(?:^|[ ,])s-maxage=(\d+)/.exec(response.headers.get("cache-control") || "")?.[1] || 0);

const etagOf = (digest) => `W/"match-page-v1-${digest}"`;
const heldDigests = (header) => (entityTags(header)?.tags ?? [])
  .map((tag) => /^"match-page-v1-([a-f0-9]{64})"$/.exec(tag)?.[1]).filter(Boolean).slice(0, 8);

/** The page read now, part by part; or the summary's own answer when there is none to make. */
async function compose(answer, url, id) {
  const ask = (address) => answer(new Request(new URL(address, url)));
  const [first, ...others] = matchPageParts(id);
  const summary = await ask(first);
  if (summary.status !== 200) return { refused: summary };
  const opening = await summary.text();
  // Before and during the match, its parts change each at its own pace: the page asks them one by one.
  const match = JSON.parse(opening).data?.match;
  if (match?.status !== "finished") reject(404, "Match non terminé.");
  const parts = [`${JSON.stringify(first)}:{"status":200,"body":${opening}}`];
  let whole = true;
  for (const [address, response] of await Promise.all(others.map(async (address) => [address, await ask(address)]))) {
    if (response.status === 200 || response.status === 404) parts.push(`${JSON.stringify(address)}:{"status":${response.status},"body":${await response.text()}}`);
    else whole = false;
  }
  const serialized = `{"data":{"parts":{${parts.join(",")}}}}`;
  const ttl = match.coverage?.notice === "updating" ? PARTIAL_TTL : sharedTtl(summary);
  return { serialized, digest: createHash("sha256").update(serialized).digest("hex"), whole, ttl: whole ? ttl : Math.min(ttl, PARTIAL_TTL) };
}

/**
 * The page the worker keeps ready, when it is still the match's (api.match_pages gives no other), else null: also when the
 * base refuses this read, or does not have the table yet (a Deploy under way). Its body is not read for a visitor who holds it.
 */
async function keptPage(read, id, held, now) {
  try {
    const [row] = await read(
      `SELECT p.digest, p.kickoff_at, p.day, CASE WHEN p.digest = ANY($3::text[]) THEN NULL ELSE p.body END AS body
       FROM api.match_pages p WHERE p.id=$1 AND p.form=$2 AND p.read_at > $4::timestamptz`,
      [id, MATCH_PAGE_FORM, held, new Date(now - KEPT_MAX_DAYS * 86_400_000).toISOString()],
    );
    if (!row) return null;
    const serialized = row.body && (await open(row.body, { maxOutputLength: MAX_BYTES })).toString("utf8");
    return { serialized, digest: row.digest, ttl: finishedMatchTtl("finished", row.kickoff_at, row.day, now) };
  } catch (error) {
    console.error("kept match page unreadable", error.code || error.name);
    return null;
  }
}

/**
 * `answer(req)`: the handler's own, which never throws. GET /api/ops/match-pages/{id}: the same page read live, for the worker
 * that keeps it (backend/vega/match_pages.py), behind the status page's key as home-snapshots.mjs. Without `body`, the match's
 * data are still arriving: the worker asks again later.
 */
export function createMatchPageRoute(answer, read, { key = null, clock = Date.now } = {}) {
  const toKeep = async (req, id, params) => {
    if (!key) reject(404, "Ressource introuvable.");
    if (!keyMatches(req.headers.get("x-vega-ops-key"), key)) reject(401, "Clé d'accès requise.", "UNAUTHORIZED");
    if (req.method !== "GET") reject(405, "Méthode non autorisée.");
    validateParams(params, []);
    const at = new Date(clock()).toISOString();
    const page = await compose(answer, req.url, id);
    if (page.refused) return page.refused;
    if (Buffer.byteLength(page.serialized) > MAX_BYTES) reject(413, "Page trop volumineuse.");
    const settled = page.whole && page.ttl >= SETTLED_TTL;
    return send(req, { id, form: MATCH_PAGE_FORM, at, ...(settled && { digest: page.digest, body: page.serialized }) });
  };
  return async (req, path, params) => {
    const keep = KEEP.exec(path)?.[1];
    if (keep) return toKeep(req, keep, params);
    const id = ROUTE.exec(path)?.[1];
    if (!id) return null;
    validateParams(params, []);
    const kept = await keptPage(read, id, heldDigests(req.headers.get("if-none-match")), clock()),
      page = kept ?? (await compose(answer, req.url, id));
    if (page.refused) return page.refused;
    const headers = kept ? { [HOME_KEPT_HEADER]: "kept" } : {};
    return send(req, null, 200, { serialized: page.serialized, etag: etagOf(page.digest), ttl: page.ttl, maxBytes: MAX_BYTES, headers });
  };
}
