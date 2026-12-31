/**
 * GET /api/standings and GET /api/matchdays — the support and catalogue reads of
 * aws-app.js on main (relational-support.js, relational-catalog.js), same parameters
 * and same bodies, read from api.standing_rows (022) and api.matchday_rounds (180: the
 * rows of 022's api.match_rounds for one league and season, read from its editions).
 *
 * Differences with the legacy read, by construction: standings come from the
 * official table when a source publishes one (SportScore), otherwise from Agonetic's own
 * table (`source: "Vega"`), where the legacy read answered 404 and the site computed
 * the table from the fixtures. Rows carry the team's id and its own name (legacy:
 * SportScore's spelling), and `season` is always given. Validators are content hashes.
 */
import { createHash } from "node:crypto";
import { matchesEtag, reject, send, validateParams } from "../http.mjs";
import { playedInGroups, groupTables, ongoingCalendar, checksRoster } from "../group-tables.mjs";
import { SPLIT_LEAGUES, clubsOf, settled, splitTables } from "../split-tables.mjs";
import { checkedGoals, historicalTable } from "../standings-history.mjs";

const LEAGUE = /^l_(?:[A-Za-z0-9]{6}|v\d{7})$/,
  // Accept canonical seasons and bounded native edition labels matching api.standing_rows / api.matchday_rounds while rejecting truncated years like "2025-26" (GH #417 R1).
  YEAR = /^(?:\d{4}(?:[/-]\d{4})?(?: +[A-Za-z][A-Za-z0-9'/ -]{0,60})?|[A-Za-z][A-Za-z0-9_' -]{0,40}\d{4}(?:[/-]\d{4})?)$/;
const SHARE_TTL = 60;
// Provider names as the legacy bodies spell them.
const SOURCE_NAMES = { sportscore: "SportScore", vega: "Vega", uefa: "UEFA" };

function validate(p, spec, required = false) {
  validateParams(p, Object.keys(spec));
  for (const [k, v] of p) if (!spec[k].test(v)) reject(400, "Paramètre invalide.");
  if (required && Object.keys(spec).some((k) => !p.has(k))) reject(400, "Paramètre manquant.");
  return Object.fromEntries(p);
}
const missing = () => reject(404, "Donnée indisponible.");

function respond(req, body, family) {
  const etag = `W/"${family}-v1-${createHash("sha256").update(JSON.stringify(body)).digest("hex")}"`;
  if (req.method === "HEAD" || matchesEtag(req.headers.get("if-none-match"), etag)) return send(req, null, 200, { etag, ttl: SHARE_TTL });
  return send(req, body, 200, { etag, ttl: SHARE_TTL });
}

const iso = (value) => (value instanceof Date ? value.toISOString() : value ?? null);

export async function standings(req, p, read) {
  const { competition, season } = validate(p, { competition: LEAGUE, season: YEAR });
  if (!competition) reject(400, "Paramètre manquant.");
  return respond(req, await standingsBody(read, competition, season), "support");
}

/** The matches of a season of a league, else of its last one with a result, and what the season is called. The edition is found
 * first, and the matches asked for by its two keys, as values: joined to it, the base built every match it holds to keep one
 * season's (docs/audits/2026-12-30/FAILURE_MODES_PAST_TABLES.md). */
export async function seasonMatches(read, competition, season) {
  // Registered clubs include those for which no fixture has been received yet.
  const roster = competition === "l_214sqK" ? "e.has_archive_matches,e.team_count," :
    checksRoster(competition) ? "e.team_count," : "";
  const played = await read(
    `WITH edition AS MATERIALIZED (
       SELECT e.season,e.native_label,e.league_name,e.competition_season_id,${roster}
         (SELECT k.season_id FROM api.edition_keys k WHERE k.competition_season_id=e.competition_season_id) AS season_id
       FROM api.editions e
       WHERE e.league_id=$1 AND e.finished_count>0 AND ($2::text IS NULL OR e.season=$2 OR e.native_label=$2)
       ORDER BY e.season DESC LIMIT 1)
     SELECT e.season,e.native_label,e.league_name,${roster}f.id,f.day::text AS day,f.status,f.home_team_id,f.home_internal_id,f.home_name,f.home_image_url,f.score_home,
       f.away_team_id,f.away_internal_id,f.away_name,f.away_image_url,f.score_away,f.round_name,f.has_playoff
     FROM api.fixtures f CROSS JOIN edition e
     WHERE f.season_id=(SELECT season_id FROM edition) AND f.competition_season_id=(SELECT competition_season_id FROM edition)
       AND f.day IS NOT NULL AND f.home_team_id IS NOT NULL AND f.away_team_id IS NOT NULL`,
    [competition, season ?? null],
  );
  const side = (r, at) => ({ id: r[`${at}_team_id`], internalId: r[`${at}_internal_id`], name: r[`${at}_name`],
    imageUrl: r[`${at}_image_url`], score: r[`score_${at}`] == null ? null : Number(r[`score_${at}`]) });
  return { label: played[0], matches: played.map((r) => ({ id: r.id, day: r.day, status: r.status, round: r.round_name,
    playoff: r.has_playoff, home: side(r, "home"), away: side(r, "away") })) };
}

/** The tables of a league that splits (split-tables.mjs). */
async function splitBody(read, competition, season) {
  const { label, matches } = await seasonMatches(read, competition, season);
  const tables = splitTables(competition, matches, new Date().toISOString().slice(0, 10), label?.season);
  if (!tables) missing();
  // `format`: worked out phase by phase, so the site shows it as it is.
  return { competition: label.league_name, season: season ?? label.native_label ?? label.season, source: "Vega", format: "split", fetchedAt: null, tables };
}

/** The standings body of a competition (and season), or a 404. */
export async function standingsBody(read, competition, season) {
  if (SPLIT_LEAGUES[competition]) return splitBody(read, competition, season);
  // Without a season: the current edition (else the latest one), as the legacy projection.
  // Keep a withheld edition in the selection so it cannot fall through to history: J1's reviewed one (147, 150) and
  // one whose stored ranks contradict themselves (159, FAILURE_MODES.md §43.1).
  // The league's editions by their key, then the rows of the one kept: named by the
  // league's public id, which the view computes for each row, the tables of every edition
  // of the base were built before one was kept (0.15 s on 11 November 2026). The season is asked of the key:
  // the row says the same, but once its edition's whole table is built, and the league's other seasons were built for that.
  const rows = await read(
    `WITH edition AS (
       SELECT k.competition_season_id FROM api.edition_keys k
       CROSS JOIN LATERAL (
         SELECT r.season,r.native_label,r.is_current FROM api.standing_rows r
         WHERE r.competition_season_id=k.competition_season_id
         UNION ALL
         SELECT x.season,x.native_label,x.is_current FROM api.standings_withheld(k.competition_season_id) x
         LIMIT 1) s
       WHERE k.league_id=$1 AND ($2::text IS NULL OR k.season=$2 OR k.native_label=$2)
       ORDER BY coalesce(s.is_current,false) DESC,s.season DESC LIMIT 1)
     SELECT r.* FROM api.standing_rows r WHERE r.competition_season_id=(SELECT competition_season_id FROM edition)
     ORDER BY CASE r.stage WHEN 'playoffs' THEN 0 WHEN 'clausura' THEN 1 WHEN 'regular' THEN 2 WHEN 'apertura' THEN 3 ELSE 4 END,
       r.stage NULLS FIRST,
       CASE WHEN r.stage = 'playoffs' THEN
         CASE
           WHEN r.group_name ~* '(?:title|championship|champions)' THEN 0
           WHEN r.group_name ~* '(?:europe|conference|uefa|qualification)' THEN 1
           WHEN r.group_name ~* '(?:relegation|play-?out)' THEN 2
           ELSE 3
         END
       ELSE 0 END,
       r.group_name NULLS FIRST,r.position,r.name`,
    [competition, season ?? null],
  );
  if (!rows.length) missing();
  const tables = new Map();
  for (const r of rows) {
    const key = `${r.stage ?? ""}\u0000${r.group_name ?? ""}`;
    // An official table is named by its group, "" without one (legacy); Agonetic's own by the league.
    // Include `stage` only on multi-phase rows so single-phase responses keep their exact legacy shape.
    if (!tables.has(key)) {
      const table = { name: r.group_name ?? (r.source === "vega" ? r.league_name : ""), rows: [] };
      if (r.stage != null) table.stage = r.stage;
      tables.set(key, table);
    }
    tables.get(key).rows.push({
      id: r.id, uefaId: r.uefa_id, imageUrl: r.image_url, name: r.name, wins: r.wins, draws: r.draws,
      losses: r.losses, played: r.played, points: r.points, goalsFor: r.goals_for, goalsAgainst: r.goals_against,
      difference: r.difference, position: r.position,
    });
  }
  const sources = [...new Set(rows.map((r) => SOURCE_NAMES[r.source] ?? r.source))];
  const fetched = rows.map((r) => iso(r.as_of)).filter(Boolean).sort();
  const body = {
    competition: rows[0].league_name,
    season: season ?? rows[0].native_label ?? rows[0].season,
    source: sources.length === 1 ? sources[0] : sources.join(","),
    fetchedAt: fetched.at(-1) ?? null,
    tables: [...tables.values()],
  };
  const edition = rows[0].season;
  let calendar;
  const loadCalendar = () => calendar ??= seasonMatches(read, competition, edition);
  const fixtures = async () => (await loadCalendar()).matches;
  if (body.source !== SOURCE_NAMES.vega) {
    body.tables = await checkedGoals(body.tables, fixtures);
    if (!body.tables.length) missing();
    return body;
  }
  if (rows[0].is_current) return body;
  if (playedInGroups(competition, edition)) {
    const { matches, label } = await loadCalendar();
    // Older archives can carry a table alone. No scored calendar is not a partial group.
    if (!matches.some(settled)) return body;
    // A withdrawn club may only have canceled fixtures and no standing.
    if (checksRoster(competition) && Number(label?.team_count) !== clubsOf(matches).size) {
      for (const table of body.tables) table.incomplete = true;
      return body;
    }
    if (rows[0].is_current === null && body.tables.length === 1 &&
        ongoingCalendar(competition, edition, matches, body.tables[0].rows)) return body;
    const grouped = groupTables(competition, edition, matches, new Set(rows.map((r) => r.id)));
    if (grouped) return { ...body, format: "split", tables: grouped };
    // Ecuador formerly played two single round-robins without the present groups.
    if (competition !== "l_1dmt9H" || Number(String(edition).slice(0, 4)) >= 2025)
      for (const table of body.tables) table.incomplete = true;
  } else if (body.tables.length === 1) {
    // A native aggregate can omit entire clubs when a match remained in the archive.
    if (competition === "l_214sqK") {
      const calendar = await seasonMatches(read, competition, edition);
      body.tables[0] = await historicalTable(competition, edition, body.tables[0], () => calendar.matches,
        calendar.label?.has_archive_matches ? Number(calendar.label.team_count) : null);
    } else {
      body.tables[0] = await historicalTable(competition, edition, body.tables[0], fixtures, null, rows[0].is_current === null);
    }
  }
  return body;
}

export async function matchdays(req, p, read) {
  const { competition, season } = validate(p, { competition: LEAGUE, season: YEAR }, true);
  // The league's editions of that season first, then their matches by index (FAILURE_MODES_OPTIMISATIONS.md GH137M):
  // api.match_rounds' rows and order, without building every match of the base. One statement: the answer and its
  // validator (the hash of every field) come from one snapshot.
  const rows = await read("SELECT id,name,playoff FROM api.matchday_rounds($1,$2) ORDER BY id", [competition, season]);
  if (!rows.length) missing();
  return respond(req, { matches: Object.fromEntries(rows.map((r) => [r.id, { name: r.name, playoff: r.playoff }])) }, "catalog");
}

export function createReferenceRoute(read) {
  return async (req, path, params) => {
    if (path === "/api/standings") return standings(req, params, read);
    if (path === "/api/matchdays") return matchdays(req, params, read);
    return null;
  };
}
