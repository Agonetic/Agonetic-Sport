/**
 * Two reads the base worked out again for each page a crowd opened, kept ready by the worker (backend/vega/kept_reads.py,
 * agg.kept_reads, migration 372, docs/audits/2027-01-01/FAILURE_MODES_KEPT_READS.md):
 * - a club's season, which its page opens with (/api/read/club, 0.15 s of the base);
 * - the players of one position in the clubs of a club's level, which a player's page ranks him among (/api/read/players, 0.1 s).
 * Their addresses stay as they were, and each answer is the one its own route gives. An address nothing is kept for, or whose
 * answer is too old, goes on to that route.
 */
import { createHash } from "node:crypto";
import { europeFocusIds } from "../../../../dashboard/shared/competition-scope.js";
import { entityTags, reject, send, validateParams } from "../http.mjs";
import { stillGiven, textOf } from "../kept.mjs";
import { KEPT_PLAN } from "../publication.mjs";
import { HOME_KEPT_HEADER } from "./home.mjs";
import { keyMatches } from "./ops.mjs";

/**
 * The shape of the answers, by which a kept one is served. Raise it when one of them gains, loses or renames a field, or says another
 * thing with the same one: those kept before are then served to nobody. KR-6 (kept-reads.test.mjs) fails when the shape moves without it.
 */
export const KEPT_READ_FORM = "1";
const SEASON = /^\d{4}\/\d{4}$/;
const ONE = /^\/api\/ops\/kept-reads\/([a-f0-9]{64})$/;
const MAX_BYTES = 2 * 1024 * 1024;

/**
 * By kind: how old an answer may be, how long it is still given once what it is made from has moved, and how long the distribution
 * keeps it: as its own route says (readResponse; players.mjs for the profiles).
 */
const KINDS = {
  club: { hours: 24, moved: 10, ttl: 30 },
  // Nothing tells that a list moved: it is read again every three hours (kept_reads.py), and ranks a player in the meantime.
  peers: { hours: 12, moved: 0, ttl: 300 },
};

const address = (path, values) => `${path}?${new URLSearchParams(values)}`;
/** A club's season, as its page asks for it (club-scout.js; KA-1). */
export const clubRead = (id, season) => address("/api/read/club", { detail: "summary", leagues: "all", limit: 100, page: 1, season, team: id });

/** The clubs compared with one (club-scout.js, LEVEL_PEERS), and the fewest minutes of a player ranked (season-player.js). */
const LEVEL_PEERS = 30, MIN_SEASON_MINUTES = 450;
const GROUPS = ["O", "M", "D", "G"];
/** The players of `group` a player of the club `id` is ranked among, as his page asks for them (player-cohort.js; KA-2). */
export const peersRead = ({ id, level }, clubs, group, leagues, season) =>
  address("/api/read/players", {
    basis: "total", detail: "profile", direction: "asc", group, leagues, limit: 100, minTotalMinutes: MIN_SEASON_MINUTES, minutes: 0, page: 1, season, sort: "name",
    teams: [id, ...clubs.filter((club) => club.id !== id).sort((a, b) => Math.abs(a.level - level) - Math.abs(b.level - level)).slice(0, LEVEL_PEERS).map((club) => club.id)].sort().join(","),
    whole: 1,
  });

/** What is kept of a season, the most asked first: each club of the seven leagues, the strongest first, then the lists of each. */
export function keptAddresses(manifest, europe, season) {
  const known = new Set(europe.leagues.map((league) => league.id)),
    clubs = europe.clubs.filter((club) => known.has(club.leagueId) && club.level != null),
    focus = europeFocusIds(manifest),
    published = new Set(manifest.seasons?.find((item) => item.id === season)?.chunks?.map((chunk) => chunk.leagueId) || []),
    leagues = [...published].filter((id) => focus.has(id)).sort().join(",");
  const strongest = [...clubs].sort((a, b) => b.level - a.level);
  const reads = new Map();
  const add = (kind, club, read) => reads.has(keyOf(read)) || reads.set(keyOf(read), { kind, club: club.id, address: read });
  for (const club of strongest) add("club", club, clubRead(club.id, season));
  if (leagues) for (const club of strongest) for (const group of GROUPS) add("peers", club, peersRead(club, clubs, group, leagues, season));
  return reads;
}

const sha = (text) => createHash("sha256").update(text).digest("hex");
/** An address by its path and its parameters, in the order of their names, whatever a proxy did of it. A club's page names no page in its
 * HTML and the first one in the browser: one read. */
const keyOf = (read) => {
  const { pathname, searchParams } = new URL(read, "http://api");
  return keyOfRead(pathname, searchParams);
};
const keyOfRead = (path, params) => sha(`${path}?${new URLSearchParams([["page", "1"], ...[...params].filter(([name]) => name !== "page")].sort(([a], [b]) => (a < b ? -1 : 1)))}`);

const SHAPES = {
  "/api/read/club": "detail,leagues,limit,season,team",
  "/api/read/players": "basis,detail,direction,group,leagues,limit,minTotalMinutes,minutes,season,sort,teams,whole",
};
/** Whether an answer may be kept for this request, by the names of its parameters: every other read costs no statement more. */
const mayBeKept = (path, params) =>
  Object.hasOwn(SHAPES, path) && (params.get("page") ?? "1") === "1" && params.getAll("page").length < 2 &&
  [...params.keys()].filter((name) => name !== "page").sort().join(",") === SHAPES[path];

const etagOf = (digest) => `W/"kept-read-v1-${digest}"`;
const heldDigests = (header) => (entityTags(header)?.tags ?? []).map((tag) => /^"kept-read-v1-([a-f0-9]{64})"$/.exec(tag)?.[1]).filter(Boolean).slice(0, 8);

const HELD = `SELECT r.kind, r.digest, CASE WHEN r.digest = ANY($4::text[]) THEN NULL ELSE r.body END AS body
  FROM api.kept_reads r WHERE r.key=$1 AND r.form=$2
    AND CASE r.kind WHEN 'club' THEN r.read_at > $3::timestamptz - interval '${KINDS.club.hours} hours' AND ${stillGiven("r", KINDS.club.moved)}
      ELSE r.read_at > $3::timestamptz - interval '${KINDS.peers.hours} hours' END`;

/**
 * `answer(req)`: the handler's own, which never throws. GET /api/ops/kept-reads?season=: what there is to keep, for the worker, and
 * GET /api/ops/kept-reads/{key}?season=: one of them read live, behind the status page's key as match-page.mjs. Without `body`, it
 * cannot be kept now: the worker asks again later.
 */
export function createKeptReadRoute(answer, read, { key = null, clock = Date.now } = {}) {
  // The questions asked here on the worker's behalf: read live, never from what is kept.
  const live = new WeakSet();
  const ask = async (address, url) => {
    const request = new Request(new URL(address, url));
    live.add(request);
    const response = await answer(request);
    return { response, status: response.status, text: await response.clone().text() };
  };
  // What there is to keep, worked out once a minute: the worker asks for one answer every two seconds.
  let last = null;
  const addresses = async (url, season) => {
    if (last?.season === season && clock() - last.at < 60_000) return last;
    const bodies = [];
    for (const address of ["/api/dashboard/manifest", `/api/clubs/europe?season=${encodeURIComponent(season)}`]) {
      const { response, status, text } = await ask(address, url);
      if (status !== 200) return { refused: response };
      bodies.push(JSON.parse(text));
    }
    return (last = { season, at: clock(), reads: keptAddresses(bodies[0], bodies[1].data, season) });
  };
  const toKeep = async (req, path, params) => {
    if (!key) reject(404, "Ressource introuvable.");
    if (!keyMatches(req.headers.get("x-vega-ops-key"), key)) reject(401, "Clé d'accès requise.", "UNAUTHORIZED");
    if (req.method !== "GET") reject(405, "Méthode non autorisée.");
    validateParams(params, ["season"]);
    const season = params.get("season");
    if (!SEASON.test(season || "")) reject(400, "Saison invalide.");
    const { refused, reads } = await addresses(req.url, season);
    if (refused) return refused;
    const wanted = ONE.exec(path)?.[1];
    if (!wanted) return send(req, { form: KEPT_READ_FORM, reads: [...reads].map(([key, { kind, club }]) => ({ key, kind, club })) });
    if (!reads.has(wanted)) reject(404, "Ressource introuvable.");
    const at = new Date(clock()).toISOString(), { kind } = reads.get(wanted);
    const { response, status, text } = await ask(reads.get(wanted).address, req.url);
    if (status !== 200) return response;
    const whole = JSON.parse(text).pagination?.pages === 1 && Buffer.byteLength(text) <= MAX_BYTES;
    return send(req, { key: wanted, kind, form: KEPT_READ_FORM, at, ...(whole && { digest: sha(text), body: text }) });
  };
  return async (req, path, params) => {
    if (path === "/api/ops/kept-reads" || ONE.test(path)) return toKeep(req, path, params);
    if (!mayBeKept(path, params) || live.has(req)) return null;
    // No such table yet, or not for this role: the route's own read. A base that does not answer is not asked for more: that read, worked out,
    // would wait behind all the others. 503, which the distribution replaces by the copy it holds.
    const [row] = await read(HELD, [keyOfRead(path, params), KEPT_READ_FORM, new Date(clock()).toISOString(), heldDigests(req.headers.get("if-none-match"))], KEPT_PLAN).catch((error) => {
      if (!["42P01", "42501"].includes(error.code)) throw error;
      console.error("kept reads refused", error.code);
      return [];
    });
    if (!row) return null;
    const serialized = await textOf(row.body, MAX_BYTES).catch((error) => console.error("kept read unreadable", error.code || error.name));
    if (row.body && !serialized) return null;
    return send(req, null, 200, { serialized, etag: etagOf(row.digest), ttl: KINDS[row.kind].ttl, maxBytes: MAX_BYTES, headers: { [HOME_KEPT_HEADER]: "kept" } });
  };
}
