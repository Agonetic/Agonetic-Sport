/**
 * GET /api/matches/{id}/page: what a finished match's page reads when it opens, in one answer
 * (docs/audits/2026-12-29/FAILURE_MODES_MATCH_PAGE.md). Each part is the answer of its own address, made by the same
 * code: the page takes it as if it had asked that address. A part that fails is left out, and the page asks it itself.
 */
import { createHash } from "node:crypto";
import { reject, send, validateParams } from "../http.mjs";

const ROUTE = /^\/api\/matches\/(m_(?:[A-Za-z0-9]{6}|v\d{7}))\/page$/;
const MAX_BYTES = 2 * 1024 * 1024;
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

/** `answer(req)`: the handler's own, which never throws. */
export function createMatchPageRoute(answer) {
  return async (req, path, params) => {
    const id = ROUTE.exec(path)?.[1];
    if (!id) return null;
    validateParams(params, []);
    const ask = (address) => answer(new Request(new URL(address, req.url)));
    const [first, ...others] = matchPageParts(id);
    const summary = await ask(first);
    if (summary.status !== 200) return summary;
    const opening = await summary.text();
    // Before and during the match, its parts change each at its own pace: the page asks them one by one.
    if (JSON.parse(opening).data?.match?.status !== "finished") reject(404, "Match non terminé.");
    const parts = [`${JSON.stringify(first)}:{"status":200,"body":${opening}}`];
    let whole = true;
    for (const [address, response] of await Promise.all(others.map(async (address) => [address, await ask(address)]))) {
      if (response.status === 200 || response.status === 404) parts.push(`${JSON.stringify(address)}:{"status":${response.status},"body":${await response.text()}}`);
      else whole = false;
    }
    const serialized = `{"data":{"parts":{${parts.join(",")}}}}`;
    const ttl = sharedTtl(summary);
    return send(req, null, 200, {
      serialized,
      etag: `W/"match-page-v1-${createHash("sha256").update(serialized).digest("hex")}"`,
      ttl: whole ? ttl : Math.min(ttl, PARTIAL_TTL),
      maxBytes: MAX_BYTES,
    });
  };
}
